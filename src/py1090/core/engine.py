"""Main async/threaded execution engine connecting SDR/Sim/Net -> Decoder -> Tracker -> Outputs."""

from __future__ import annotations

import asyncio
import signal
import sys
import threading
import time

from ..config import Config
from ..net.json_writer import JsonStateWriter
from ..net.protocols import format_avr
from ..net.tcp_server import ModeSTCPHub
from ..net.web_server import RadarWebServer
from ..protocol.modes import decode_mode_s
from ..sdr.demod import ModeSDemodulator
from ..sdr.source import BaseIQSource, create_iq_source
from ..tui.terminal import TacticalTerminalUI
from .tracker import AircraftTracker


class Py1090Engine:
    """Coordinates IQ/frame ingestion, decoding, tracking, TCP/JSON/Web/TUI outputs."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

        self.tracker = AircraftTracker(
            site_lat=cfg.lat,
            site_lon=cfg.lon,
            max_range_nm=cfg.max_range_nm,
            ttl_sec=cfg.interactive_ttl,
            cpa_horiz_nm=cfg.cpa_horiz_nm,
            cpa_vert_ft=cfg.cpa_vert_ft,
            prefer_gnss=cfg.gnss,
            aircraft_db=cfg.aircraft_db,
        )
        self.demod = ModeSDemodulator(
            sample_rate=cfg.sample_rate,
            iformat=cfg.iformat,  # type: ignore[arg-type]
            dcfilter=cfg.dcfilter,
            modeac=cfg.modeac,
        )
        self.tcp_hub: ModeSTCPHub | None = None
        self.web_server: RadarWebServer | None = None
        self.json_writer: JsonStateWriter | None = None
        self.tui: TacticalTerminalUI | None = None

        self._iq_source: BaseIQSource | None = None
        self._stop_event = threading.Event()
        self._source_desc = "NET-ONLY"

    def ingest_raw_frame(
        self,
        raw_bytes: bytes,
        rssi_dbfs: float = -25.0,
        is_mlat: bool = False,
        is_modeac: bool = False,
    ) -> None:
        """Decode and track a single raw Mode-S or Mode-A/C frame."""
        if is_modeac:
            self.tracker.stats.modeac_frames += 1
            return

        now = time.time()
        msg = decode_mode_s(
            raw_bytes,
            fix_crc=self.cfg.fix_crc,
            fix_two_bits=self.cfg.fix_two_bits,
            no_crc_check=self.cfg.no_crc_check,
            rssi_dbfs=rssi_dbfs,
            timestamp=now,
            is_mlat=is_mlat,
            known_icaos=self.tracker.known_icaos,
        )
        if msg is None:
            self.tracker.stats.bad_crc += 1
            return

        if self.cfg.show_only and msg.icao.lstrip("~") != self.cfg.show_only:
            return

        ac = self.tracker.update(msg)

        if self.tcp_hub is not None:
            self.tcp_hub.broadcast_decoded(msg, ac)

        if not self.cfg.interactive and not self.cfg.quiet:
            if self.cfg.raw:
                sys.stdout.write(format_avr(msg.raw_bytes, is_mlat=msg.is_mlat).decode("ascii"))
                sys.stdout.flush()
            elif self.cfg.onlyaddr:
                print(msg.icao)
            elif "D" in self.cfg.debug or ("d" in self.cfg.debug and msg.bits_fixed > 0):
                print(
                    f"DF{msg.df:02d} ICAO={msg.icao} RSSI={msg.rssi_dbfs:.1f} "
                    f"CALL={ac.callsign or '-'} ALT={ac.display_altitude} HEX={msg.hex_frame}"
                )

    def _run_iq_worker(self, source: BaseIQSource) -> None:
        try:
            for chunk in source.chunks():
                if self._stop_event.is_set():
                    break
                res = self.demod.feed(chunk)
                self.tracker.stats.preambles_detected += res.preambles_detected
                self.tracker.stats.noise_floor_dbfs = res.noise_floor_dbfs
                for df_frame in res.frames:
                    self.ingest_raw_frame(
                        df_frame.raw_bytes,
                        rssi_dbfs=df_frame.rssi_dbfs,
                        is_modeac=df_frame.is_modeac,
                    )
        except Exception as exc:
            if not self._stop_event.is_set() and not self.cfg.quiet:
                print(f"[py1090] IQ worker stopped: {exc}", file=sys.stderr)
        finally:
            source.close()
            # If reading from finite IQ file without web/net, allow graceful exit
            if self.cfg.ifile and not self.cfg.net and not self.cfg.web:
                self._stop_event.set()

    async def run(self) -> int:
        """Start configured input, networking, web, JSON, and TUI subsystems."""
        loop = asyncio.get_running_loop()

        def _req_stop() -> None:
            self._stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _req_stop)
            except NotImplementedError:  # pragma: no cover
                pass

        worker_thread: threading.Thread | None = None

        if not self.cfg.net_only:
            self._iq_source = create_iq_source(self.cfg)
            self._source_desc = self._iq_source.description
            worker_thread = threading.Thread(
                target=self._run_iq_worker,
                args=(self._iq_source,),
                name="py1090-iq-reader",
                daemon=True,
            )

        if self.cfg.net:
            self.tcp_hub = ModeSTCPHub(
                self.cfg,
                on_inbound_frame=lambda payload, rssi, is_mlat: self.ingest_raw_frame(
                    payload, rssi_dbfs=rssi, is_mlat=is_mlat
                ),
            )
            bound = await self.tcp_hub.start()
            if not self.cfg.interactive and not self.cfg.quiet:
                print(f"[py1090] TCP listeners: {', '.join(bound)}")

        web_url: str | None = None
        if self.cfg.web:
            self.web_server = RadarWebServer(self.cfg, self.tracker, source_desc=self._source_desc)
            host, port = await self.web_server.start()
            disp_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
            web_url = f"http://{disp_host}:{port}"
            if not self.cfg.interactive and not self.cfg.quiet:
                print(f"[py1090] Military Radar Web UI: {web_url}")

        if self.cfg.write_json:
            self.json_writer = JsonStateWriter(self.cfg, self.tracker)

        if worker_thread is not None:
            worker_thread.start()

        if self.cfg.interactive:
            self.tui = TacticalTerminalUI(
                self.cfg,
                self.tracker,
                source_desc=self._source_desc,
                web_url=web_url,
            )
            self.tui.start()
        elif not self.cfg.quiet and not self.cfg.raw:
            print(f"[py1090] Active source: {self._source_desc}. Press Ctrl+C to stop.")

        last_json = 0.0
        last_stats = time.monotonic()
        try:
            while not self._stop_event.is_set():
                now_mono = time.monotonic()
                if self.json_writer and (now_mono - last_json) >= max(0.2, self.cfg.write_json_every):
                    self.json_writer.write_once()
                    last_json = now_mono

                if (
                    self.cfg.stats_every > 0
                    and not self.cfg.interactive
                    and (now_mono - last_stats) >= self.cfg.stats_every
                ):
                    st = self.tracker.stats.to_dict()
                    print(
                        f"[stats] frames={st['total_frames']} ok={st['valid_crc']} "
                        f"1bit={st['fixed_1bit']} bad={st['bad_crc']} rate={st['msg_rate']}/s"
                    )
                    last_stats = now_mono

                if self.tui:
                    self.tui.refresh()

                await asyncio.sleep(0.25)
        finally:
            self._stop_event.set()
            if self._iq_source is not None:
                self._iq_source.close()
            if self.tui is not None:
                self.tui.stop()
            if self.web_server is not None:
                await self.web_server.stop()
            if self.tcp_hub is not None:
                await self.tcp_hub.stop()
            if worker_thread is not None and worker_thread.is_alive():
                worker_thread.join(timeout=1.5)
            if self.cfg.stats:
                self._print_exit_stats()

        return 0

    def _print_exit_stats(self) -> None:
        st = self.tracker.stats.to_dict()
        print("\n--- Py1090 Receiver Statistics ---")
        print(f"Uptime          : {st['uptime_sec']}s")
        print(f"Preambles       : {st['preambles_detected']}")
        print(f"Total Decoded   : {st['total_frames']}")
        print(f"CRC Valid       : {st['valid_crc']} (1-bit fixed: {st['fixed_1bit']}, 2-bit: {st['fixed_2bit']})")
        print(f"CRC Bad         : {st['bad_crc']}")
        print(f"CPR Global/Local: {st['cpr_global_ok']}/{st['cpr_local_ok']} (rejected: {st['cpr_rejected']})")
        print(f"Max Range       : {st['max_range_nm']} NM")
        print(f"DF Counts       : {st['df_counts']}")
