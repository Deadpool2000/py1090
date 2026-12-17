"""Main async/threaded execution engine connecting SDR/File/Net -> Air & Sea Decoders -> Tracker -> Outputs."""

from __future__ import annotations

import asyncio
from collections import deque
from pathlib import Path
import signal
import sys
import threading
import time
from typing import Any

from ..config import Config
from ..net.json_writer import JsonStateWriter
from ..net.protocols import format_avr
from ..net.tcp_server import ModeSTCPHub
from ..net.web_server import RadarWebServer
from ..protocol.ais import AIVDMAssembler, DecodedAISMessage
from ..protocol.modes import decode_mode_s
from ..sdr.ais_demod import DualChannelAISDemodulator
from ..sdr.demod import ModeSDemodulator
from ..sdr.diagnostics import detect_dvb_kernel_conflicts
from ..sdr.rtlsdr_ctypes import list_rtlsdr_devices
from ..sdr.source import BaseIQSource, RTLSDRSource, create_iq_source
from ..tui.terminal import TacticalTerminalUI
from .tracker import AircraftTracker


class Py1090Engine:
    """Coordinates IQ/frame ingestion, ADS-B + AIS decoding, tracking, TCP/JSON/Web/TUI outputs."""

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
            ais_ttl_sec=cfg.ais_ttl,
        )
        self.demod = ModeSDemodulator(
            sample_rate=cfg.sample_rate,
            iformat=cfg.iformat,  # type: ignore[arg-type]
            dcfilter=cfg.dcfilter,
            modeac=cfg.modeac,
        )
        self.ais_demod = DualChannelAISDemodulator(sample_rate=cfg.ais_sample_rate)
        self.nmea_assembler = AIVDMAssembler()

        self.tcp_hub: ModeSTCPHub | None = None
        self.web_server: RadarWebServer | None = None
        self.json_writer: JsonStateWriter | None = None
        self.tui: TacticalTerminalUI | None = None

        self._iq_sources: list[BaseIQSource] = []
        self._stop_event = threading.Event()
        self._mode_lock = threading.Lock()
        self._mode_dirty = threading.Event()
        self._source_desc = "NET-ONLY"
        self._dev_lock = threading.Lock()
        self._iq_rate_window: deque[tuple[float, int]] = deque(maxlen=64)
        self._dev_state: dict[str, Any] = {
            "state": "STARTING",
            "backend": "none",
            "device_index": cfg.device_index,
            "device_name": "",
            "serial": "",
            "band": "AIR 1090MHz" if cfg.mode != "sea" else "SEA 162MHz",
            "freq_mhz": round((cfg.ais_freq if cfg.mode == "sea" else cfg.freq) / 1e6, 3),
            "sample_rate_mhz": round((cfg.ais_sample_rate if cfg.mode == "sea" else cfg.sample_rate) / 1e6, 3),
            "gain_db": "AUTO" if cfg.gain <= -10.0 else cfg.gain,
            "iq_bytes": 0,
            "iq_mbps": 0.0,
            "last_iq_ts": 0.0,
            "started_ts": 0.0,
            "reconnects": 0,
            "devices_found": 0,
            "kernel_conflicts": detect_dvb_kernel_conflicts(),
            "error": None,
        }

    def set_mode(self, new_mode: str) -> str:
        """Dynamically switch tracking mode ('air', 'sea', or 'both') at runtime."""
        norm = {
            "flight": "air",
            "flights": "air",
            "ship": "sea",
            "ships": "sea",
            "ais": "sea",
            "all": "both",
        }.get(new_mode.strip().lower(), new_mode.strip().lower())
        if norm not in ("air", "sea", "both"):
            raise ValueError(f"Invalid mode: {new_mode}")
        with self._mode_lock:
            self.cfg.mode = norm
            self._mode_dirty.set()
            if self.cfg.net_only:
                self._source_desc = f"NET-ONLY ({norm.upper()})"
        return norm

    def get_source_desc(self) -> str:
        with self._mode_lock:
            return self._source_desc

    def _update_device_status(self, **fields: Any) -> None:
        with self._dev_lock:
            self._dev_state.update(fields)

    def _record_iq_bytes(
        self,
        n_bytes: int,
        *,
        band: str,
        freq_hz: int,
        sample_rate_hz: int,
        gain_db: float | None,
    ) -> None:
        now = time.monotonic()
        with self._dev_lock:
            if self._dev_state["started_ts"] <= 0.0:
                self._dev_state["started_ts"] = now
            self._dev_state["state"] = "ONLINE"
            self._dev_state["error"] = None
            self._dev_state["band"] = band
            self._dev_state["freq_mhz"] = round(freq_hz / 1e6, 3)
            self._dev_state["sample_rate_mhz"] = round(sample_rate_hz / 1e6, 3)
            self._dev_state["gain_db"] = "AUTO" if (gain_db is None or gain_db <= -10.0) else round(float(gain_db), 1)
            self._dev_state["iq_bytes"] += n_bytes
            self._dev_state["last_iq_ts"] = now
            self._iq_rate_window.append((now, n_bytes))
            cutoff = now - 2.0
            while self._iq_rate_window and self._iq_rate_window[0][0] < cutoff:
                self._iq_rate_window.popleft()
            if len(self._iq_rate_window) >= 2:
                span = max(0.05, now - self._iq_rate_window[0][0])
                total_w = sum(b for _, b in self._iq_rate_window)
                self._dev_state["iq_mbps"] = round(total_w / span / 1_000_000.0, 2)

    def get_device_status(self) -> dict[str, Any]:
        """Return a thread-safe live snapshot of the SDR hardware & stream health."""
        now = time.monotonic()
        with self._dev_lock:
            snap = dict(self._dev_state)
            last_iq = float(snap.pop("last_iq_ts", 0.0))
            started = float(snap.pop("started_ts", 0.0))
        snap["uptime_sec"] = round(max(0.0, now - started), 1) if started > 0 else 0.0
        if last_iq > 0:
            age = max(0.0, now - last_iq)
            snap["last_iq_age_sec"] = round(age, 1)
            if age > 2.5 and snap["state"] == "ONLINE":
                snap["iq_mbps"] = 0.0
        else:
            snap["last_iq_age_sec"] = None
        return snap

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

    def ingest_ais_message(self, msg: DecodedAISMessage) -> None:
        """Fuse a decoded AIS vessel message and emit configured outputs."""
        if self.cfg.show_only and msg.mmsi != self.cfg.show_only:
            return
        v = self.tracker.update_ais(msg)
        if self.tcp_hub is not None and msg.raw_nmea:
            self.tcp_hub.broadcast_ais_nmea(msg.raw_nmea)
        if not self.cfg.interactive and not self.cfg.quiet:
            if self.cfg.raw and msg.raw_nmea:
                print(msg.raw_nmea)
            elif self.cfg.onlyaddr:
                print(f"MMSI:{msg.mmsi}")
            elif "D" in self.cfg.debug:
                print(
                    f"AIS{msg.msg_type:02d} CH={msg.channel} MMSI={msg.mmsi} "
                    f"NAME={v.name or '-'} SPD={v.speed_kt} POS=({v.lat},{v.lon})"
                )

    def ingest_ais_nmea_line(self, line: str) -> None:
        msg = self.nmea_assembler.feed_line(line)
        if msg is not None:
            self.ingest_ais_message(msg)

    def _run_iq_worker(self, source: BaseIQSource) -> None:
        try:
            for chunk in source.chunks():
                if self._stop_event.is_set():
                    break
                self._record_iq_bytes(
                    len(chunk),
                    band="AIR 1090MHz",
                    freq_hz=self.cfg.freq,
                    sample_rate_hz=self.cfg.sample_rate,
                    gain_db=self.cfg.gain,
                )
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
            if not self._stop_event.is_set():
                self._update_device_status(state="ERROR", iq_mbps=0.0, error=str(exc))
                if not self.cfg.quiet:
                    print(f"[py1090] ADS-B IQ worker stopped: {exc}", file=sys.stderr)
        finally:
            source.close()
            if self.cfg.ifile and self.cfg.mode == "air" and not self.cfg.net and not self.cfg.web:
                self._stop_event.set()

    def _run_ais_iq_worker(self, source: BaseIQSource) -> None:
        ais_gain = self.cfg.ais_gain if self.cfg.ais_gain is not None else self.cfg.gain
        try:
            for chunk in source.chunks(chunk_size=65_536):
                if self._stop_event.is_set():
                    break
                self._record_iq_bytes(
                    len(chunk),
                    band="SEA 162MHz",
                    freq_hz=self.cfg.ais_freq,
                    sample_rate_hz=self.cfg.ais_sample_rate,
                    gain_db=ais_gain,
                )
                res = self.ais_demod.feed(chunk)
                self.tracker.stats.noise_floor_dbfs = res.noise_floor_dbfs
                for ais_msg in res.messages:
                    self.ingest_ais_message(ais_msg)
        except Exception as exc:
            if not self._stop_event.is_set():
                self._update_device_status(state="ERROR", iq_mbps=0.0, error=str(exc))
                if not self.cfg.quiet:
                    print(f"[py1090] AIS IQ worker stopped: {exc}", file=sys.stderr)
        finally:
            source.close()
            if (self.cfg.ais_ifile or self.cfg.ifile) and self.cfg.mode == "sea" and not self.cfg.net and not self.cfg.web:
                self._stop_event.set()

    def _run_ais_nmea_file_worker(self, path: str) -> None:
        try:
            with Path(path).open("r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if self._stop_event.is_set():
                        break
                    self.ingest_ais_nmea_line(line)
                    if self.cfg.throttle:
                        time.sleep(0.05)
        finally:
            if self.cfg.mode == "sea" and not self.cfg.net and not self.cfg.web:
                self._stop_event.set()

    def _run_dynamic_sdr_worker(self, source: RTLSDRSource) -> None:
        """Run single RTL-SDR dongle supporting live switching and USB drop recovery."""
        ais_gain = self.cfg.ais_gain if self.cfg.ais_gain is not None else self.cfg.gain
        ais_ppm = self.cfg.ais_ppm if self.cfg.ais_ppm is not None else self.cfg.ppm
        dwell = max(1.5, self.cfg.hop_sec)
        active_band = "sea" if self.cfg.mode == "sea" else "air"
        hop_deadline = time.monotonic() + dwell
        active_src: RTLSDRSource | None = source

        while not self._stop_event.is_set():
            try:
                if active_src is None:
                    init_sea = self.cfg.mode == "sea"
                    active_band = "sea" if init_sea else "air"
                    new_src = create_iq_source(
                        self.cfg,
                        device_index=self.cfg.device_index,
                        freq=self.cfg.ais_freq if init_sea else self.cfg.freq,
                        sample_rate=self.cfg.ais_sample_rate if init_sea else self.cfg.sample_rate,
                        gain_db=ais_gain if init_sea else self.cfg.gain,
                        ppm=ais_ppm if init_sea else self.cfg.ppm,
                    )
                    if not isinstance(new_src, RTLSDRSource):
                        new_src.close()
                        self._stop_event.wait(2.0)
                        continue
                    active_src = new_src
                    with self._mode_lock:
                        self._iq_sources = [active_src]
                    self._mode_dirty.set()
                    devs = list_rtlsdr_devices()
                    match = next((d for d in devs if d.index == self.cfg.device_index), devs[0] if devs else None)
                    self._update_device_status(
                        state="ONLINE",
                        devices_found=len(devs),
                        device_name=match.name if match else f"RTL-SDR #{self.cfg.device_index}",
                        serial=match.serial if match else "",
                        kernel_conflicts=detect_dvb_kernel_conflicts(),
                        error=None,
                    )
                    hop_deadline = time.monotonic() + dwell

                if self._mode_dirty.is_set():
                    self._mode_dirty.clear()
                    mode = self.cfg.mode
                    target_band = "sea" if mode == "sea" else "air"
                    if target_band != active_band:
                        active_band = target_band
                        if active_band == "air":
                            self.demod.reset()
                            active_src.reconfigure(
                                freq=self.cfg.freq,
                                sample_rate=self.cfg.sample_rate,
                                gain_db=self.cfg.gain,
                                enable_agc=self.cfg.enable_agc,
                                ppm=self.cfg.ppm,
                            )
                        else:
                            self.ais_demod.reset()
                            active_src.reconfigure(
                                freq=self.cfg.ais_freq,
                                sample_rate=self.cfg.ais_sample_rate,
                                gain_db=ais_gain,
                                enable_agc=self.cfg.enable_agc,
                                ppm=ais_ppm,
                            )
                    with self._mode_lock:
                        if mode == "air":
                            self._source_desc = f"AIR (1090MHz): {active_src.description}"
                        elif mode == "sea":
                            self._source_desc = f"SEA (162MHz AIS): {active_src.description}"
                        else:
                            self._source_desc = f"AIR+SEA (1-SDR HOP {dwell:.0f}s)"
                    hop_deadline = time.monotonic() + dwell

                mode = self.cfg.mode
                if mode == "both" and time.monotonic() >= hop_deadline:
                    active_band = "sea" if active_band == "air" else "air"
                    if active_band == "air":
                        self.demod.reset()
                        active_src.reconfigure(
                            freq=self.cfg.freq,
                            sample_rate=self.cfg.sample_rate,
                            gain_db=self.cfg.gain,
                            enable_agc=self.cfg.enable_agc,
                            ppm=self.cfg.ppm,
                        )
                    else:
                        self.ais_demod.reset()
                        active_src.reconfigure(
                            freq=self.cfg.ais_freq,
                            sample_rate=self.cfg.ais_sample_rate,
                            gain_db=ais_gain,
                            enable_agc=self.cfg.enable_agc,
                            ppm=ais_ppm,
                        )
                    hop_deadline = time.monotonic() + dwell

                if active_band == "air":
                    chunk = active_src.read_chunk(262_144)
                    self._record_iq_bytes(
                        len(chunk),
                        band="AIR 1090MHz" if mode != "both" else "BOTH (HOP 1090MHz)",
                        freq_hz=self.cfg.freq,
                        sample_rate_hz=self.cfg.sample_rate,
                        gain_db=active_src._dev.applied_gain_db,
                    )
                    res = self.demod.feed(chunk)
                    self.tracker.stats.preambles_detected += res.preambles_detected
                    self.tracker.stats.noise_floor_dbfs = res.noise_floor_dbfs
                    for df_frame in res.frames:
                        self.ingest_raw_frame(
                            df_frame.raw_bytes,
                            rssi_dbfs=df_frame.rssi_dbfs,
                            is_modeac=df_frame.is_modeac,
                        )
                else:
                    chunk = active_src.read_chunk(65_536)
                    self._record_iq_bytes(
                        len(chunk),
                        band="SEA 162MHz" if mode != "both" else "BOTH (HOP 162MHz)",
                        freq_hz=self.cfg.ais_freq,
                        sample_rate_hz=self.cfg.ais_sample_rate,
                        gain_db=active_src._dev.applied_gain_db,
                    )
                    res = self.ais_demod.feed(chunk)
                    self.tracker.stats.noise_floor_dbfs = res.noise_floor_dbfs
                    for ais_msg in res.messages:
                        self.ingest_ais_message(ais_msg)
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                if active_src is not None:
                    try:
                        active_src.close()
                    except Exception:
                        pass
                    active_src = None
                try:
                    devs_now = list_rtlsdr_devices()
                except Exception:
                    devs_now = []
                cur_reconnects = self.get_device_status().get("reconnects", 0) + 1
                self._update_device_status(
                    state="RECONNECTING",
                    iq_mbps=0.0,
                    reconnects=cur_reconnects,
                    devices_found=len(devs_now),
                    kernel_conflicts=detect_dvb_kernel_conflicts(),
                    error=str(exc),
                )
                with self._mode_lock:
                    self._source_desc = f"SDR RECONNECTING (#{cur_reconnects}): {exc}"
                if not self.cfg.quiet and not self.cfg.interactive:
                    print(f"[py1090] SDR read error ({exc}); retrying USB attach...", file=sys.stderr)
                self._stop_event.wait(2.0)

        if active_src is not None:
            active_src.close()

    def _run_dual_air_worker(self, source: BaseIQSource) -> None:
        try:
            for chunk in source.chunks():
                if self._stop_event.is_set():
                    break
                if self.cfg.mode == "sea":
                    time.sleep(0.1)
                    continue
                self._record_iq_bytes(
                    len(chunk),
                    band="AIR+SEA DUAL",
                    freq_hz=self.cfg.freq,
                    sample_rate_hz=self.cfg.sample_rate,
                    gain_db=self.cfg.gain,
                )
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
            if not self._stop_event.is_set():
                self._update_device_status(state="ERROR", iq_mbps=0.0, error=str(exc))
                if not self.cfg.quiet:
                    print(f"[py1090] Dual Air worker stopped: {exc}", file=sys.stderr)
        finally:
            source.close()

    def _run_dual_sea_worker(self, source: BaseIQSource) -> None:
        ais_gain = self.cfg.ais_gain if self.cfg.ais_gain is not None else self.cfg.gain
        try:
            for chunk in source.chunks(chunk_size=65_536):
                if self._stop_event.is_set():
                    break
                if self.cfg.mode == "air":
                    time.sleep(0.1)
                    continue
                self._record_iq_bytes(
                    len(chunk),
                    band="AIR+SEA DUAL",
                    freq_hz=self.cfg.ais_freq,
                    sample_rate_hz=self.cfg.ais_sample_rate,
                    gain_db=ais_gain,
                )
                res = self.ais_demod.feed(chunk)
                self.tracker.stats.noise_floor_dbfs = res.noise_floor_dbfs
                for ais_msg in res.messages:
                    self.ingest_ais_message(ais_msg)
        except Exception as exc:
            if not self._stop_event.is_set():
                self._update_device_status(state="ERROR", iq_mbps=0.0, error=str(exc))
                if not self.cfg.quiet:
                    print(f"[py1090] Dual Sea worker stopped: {exc}", file=sys.stderr)
        finally:
            source.close()

    def _start_workers(self) -> list[threading.Thread]:
        threads: list[threading.Thread] = []
        if self.cfg.net_only:
            self._source_desc = f"NET-ONLY ({self.cfg.mode.upper()})"
            self._update_device_status(state="NET_ONLY", backend="net", band="NET")
            return threads

        mode = self.cfg.mode
        ais_gain = self.cfg.ais_gain if self.cfg.ais_gain is not None else self.cfg.gain
        ais_ppm = self.cfg.ais_ppm if self.cfg.ais_ppm is not None else self.cfg.ppm

        # File playback modes
        if self.cfg.ifile or self.cfg.ais_ifile:
            self._update_device_status(state="FILE", backend="file")
            if mode == "sea" or (not self.cfg.ifile and self.cfg.ais_ifile):
                ais_path = self.cfg.ais_ifile or self.cfg.ifile
                if ais_path and ais_path.lower().endswith((".nmea", ".ais", ".txt")):
                    self._source_desc = f"SEA: NMEA File ({ais_path})"
                    threads.append(threading.Thread(target=self._run_ais_nmea_file_worker, args=(ais_path,), daemon=True))
                elif ais_path:
                    src = create_iq_source(
                        self.cfg,
                        freq=self.cfg.ais_freq,
                        sample_rate=self.cfg.ais_sample_rate,
                        gain_db=ais_gain,
                        ppm=ais_ppm,
                        ifile=ais_path,
                    )
                    self._iq_sources.append(src)
                    self._source_desc = f"SEA (162MHz AIS): {src.description}"
                    threads.append(threading.Thread(target=self._run_ais_iq_worker, args=(src,), daemon=True))
                return threads

            if self.cfg.ifile:
                air_src = create_iq_source(self.cfg)
                self._iq_sources.append(air_src)
                threads.append(threading.Thread(target=self._run_iq_worker, args=(air_src,), daemon=True))
                self._source_desc = f"AIR: {air_src.description}"
            if self.cfg.ais_ifile:
                if self.cfg.ais_ifile.lower().endswith((".nmea", ".ais", ".txt")):
                    threads.append(threading.Thread(target=self._run_ais_nmea_file_worker, args=(self.cfg.ais_ifile,), daemon=True))
                else:
                    sea_src = create_iq_source(
                        self.cfg,
                        freq=self.cfg.ais_freq,
                        sample_rate=self.cfg.ais_sample_rate,
                        gain_db=ais_gain,
                        ppm=ais_ppm,
                        ifile=self.cfg.ais_ifile,
                    )
                    self._iq_sources.append(sea_src)
                    threads.append(threading.Thread(target=self._run_ais_iq_worker, args=(sea_src,), daemon=True))
                self._source_desc = f"AIR+SEA ({self.cfg.ifile} + {self.cfg.ais_ifile})"
            return threads

        # Hardware RTL-SDR detection: 2+ dongles -> parallel, 1 dongle -> dynamic live-switchable worker
        try:
            devs = list_rtlsdr_devices()
        except Exception:
            devs = []

        ais_idx = self.cfg.ais_device_index
        if ais_idx is None and len(devs) >= 2:
            ais_idx = 1 if self.cfg.device_index == 0 else 0

        if ais_idx is not None and ais_idx != self.cfg.device_index:
            air_src = create_iq_source(self.cfg)
            sea_src = create_iq_source(
                self.cfg,
                device_index=ais_idx,
                freq=self.cfg.ais_freq,
                sample_rate=self.cfg.ais_sample_rate,
                gain_db=ais_gain,
                ppm=ais_ppm,
            )
            self._iq_sources.extend([air_src, sea_src])
            self._source_desc = f"DUAL-SDR: #{self.cfg.device_index}(1090MHz) + #{ais_idx}(162MHz AIS)"
            self._update_device_status(
                state="ONLINE",
                backend="ctypes",
                devices_found=len(devs),
                device_name=f"DUAL RTL-SDR #{self.cfg.device_index}+#{ais_idx}",
                band="AIR+SEA DUAL",
            )
            threads.append(threading.Thread(target=self._run_dual_air_worker, args=(air_src,), daemon=True))
            threads.append(threading.Thread(target=self._run_dual_sea_worker, args=(sea_src,), daemon=True))
            return threads

        # Single RTL-SDR: open in starting mode (`air` or `sea`) and support live mode switching via Web UI
        init_sea = mode == "sea"
        src = create_iq_source(
            self.cfg,
            device_index=self.cfg.device_index,
            freq=self.cfg.ais_freq if init_sea else self.cfg.freq,
            sample_rate=self.cfg.ais_sample_rate if init_sea else self.cfg.sample_rate,
            gain_db=ais_gain if init_sea else self.cfg.gain,
            ppm=ais_ppm if init_sea else self.cfg.ppm,
        )
        self._iq_sources.append(src)
        match = next((d for d in devs if d.index == self.cfg.device_index), devs[0] if devs else None)
        if isinstance(src, RTLSDRSource):
            self._update_device_status(
                state="ONLINE",
                backend="ctypes",
                devices_found=len(devs),
                device_name=match.name if match else f"RTL-SDR #{self.cfg.device_index}",
                serial=match.serial if match else "",
                gain_db="AUTO" if src._dev.applied_gain_db is None else round(src._dev.applied_gain_db, 1),
            )
            if mode == "air":
                self._source_desc = f"AIR (1090MHz): {src.description}"
            elif mode == "sea":
                self._source_desc = f"SEA (162MHz AIS): {src.description}"
            else:
                self._source_desc = f"AIR+SEA (1-SDR HOP {self.cfg.hop_sec:.0f}s)"
            threads.append(threading.Thread(target=self._run_dynamic_sdr_worker, args=(src,), daemon=True))
        elif init_sea:
            self._update_device_status(state="ONLINE", backend="subprocess", devices_found=len(devs), device_name="rtl_sdr subprocess")
            self._source_desc = f"SEA (162MHz AIS): {src.description}"
            threads.append(threading.Thread(target=self._run_ais_iq_worker, args=(src,), daemon=True))
        else:
            self._update_device_status(state="ONLINE", backend="subprocess", devices_found=len(devs), device_name="rtl_sdr subprocess")
            self._source_desc = f"AIR: {src.description}"
            threads.append(threading.Thread(target=self._run_iq_worker, args=(src,), daemon=True))
        return threads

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

        worker_threads = self._start_workers()

        if self.cfg.net:
            self.tcp_hub = ModeSTCPHub(
                self.cfg,
                on_inbound_frame=lambda payload, rssi, is_mlat: self.ingest_raw_frame(
                    payload, rssi_dbfs=rssi, is_mlat=is_mlat
                ),
                on_inbound_ais_line=self.ingest_ais_nmea_line,
            )
            bound = await self.tcp_hub.start()
            if not self.cfg.interactive and not self.cfg.quiet:
                print(f"[py1090] TCP listeners: {', '.join(bound)}")

        web_url: str | None = None
        if self.cfg.web:
            self.web_server = RadarWebServer(
                self.cfg,
                self.tracker,
                source_desc=self._source_desc,
                on_set_mode=self.set_mode,
                get_source_desc=self.get_source_desc,
                get_device_status=self.get_device_status,
            )
            host, port = await self.web_server.start()
            disp_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
            web_url = f"http://{disp_host}:{port}"
            if not self.cfg.interactive and not self.cfg.quiet:
                print(f"[py1090] Military Radar Web UI: {web_url}")

        if self.cfg.write_json:
            self.json_writer = JsonStateWriter(self.cfg, self.tracker)

        for th in worker_threads:
            th.start()

        if self.cfg.interactive:
            self.tui = TacticalTerminalUI(
                self.cfg,
                self.tracker,
                source_desc=self._source_desc,
                web_url=web_url,
                on_set_mode=self.set_mode,
                get_source_desc=self.get_source_desc,
                get_device_status=self.get_device_status,
                on_quit=self._stop_event.set,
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
                        f"[stats] air={st['total_frames']} ais={st['ais_messages']} "
                        f"ok={st['valid_crc']} bad={st['bad_crc']} rate={st['msg_rate']}/s"
                    )
                    last_stats = now_mono

                if self.tui:
                    self.tui.refresh()

                await asyncio.sleep(0.12 if self.tui else 0.25)
        finally:
            self._stop_event.set()
            for src in self._iq_sources:
                src.request_stop()
            if self.tui is not None:
                self.tui.stop()
            if self.web_server is not None:
                await self.web_server.stop()
            if self.tcp_hub is not None:
                await self.tcp_hub.stop()
            for th in worker_threads:
                if th.is_alive():
                    th.join(timeout=2.5)
            for src in self._iq_sources:
                if not any(th.is_alive() for th in worker_threads):
                    src.close()
            if self.cfg.stats:
                self._print_exit_stats()

        return 0

    def _print_exit_stats(self) -> None:
        st = self.tracker.stats.to_dict()
        print("\n--- Py1090 Receiver Statistics ---")
        print(f"Uptime          : {st['uptime_sec']}s")
        print(f"Mode-S Preambles: {st['preambles_detected']}")
        print(f"ADS-B Decoded   : {st['total_frames']} (valid={st['valid_crc']}, 1-bit={st['fixed_1bit']}, bad={st['bad_crc']})")
        print(f"AIS Ship Msgs   : {st['ais_messages']} (Ch A={st['ais_ch_a']}, Ch B={st['ais_ch_b']})")
        print(f"CPR Global/Local: {st['cpr_global_ok']}/{st['cpr_local_ok']} (rejected: {st['cpr_rejected']})")
        print(f"Max Range       : {st['max_range_nm']} NM")
        print(f"DF Counts       : {st['df_counts']}")
