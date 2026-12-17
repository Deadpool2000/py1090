"""Async TCP server hub for Raw AVR, SBS-1, and Beast Mode-S streams."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import time
from typing import Callable

from ..config import Config
from ..core.models import AircraftState
from ..protocol.modes import DecodedMessage
from .protocols import (
    BeastStreamParser,
    beast_signal_to_dbfs,
    encode_beast_frame,
    format_avr,
    format_sbs_msg,
    parse_avr_line,
)


@dataclass
class _ClientSet:
    raw_out: set[asyncio.StreamWriter] = field(default_factory=set)
    sbs_out: set[asyncio.StreamWriter] = field(default_factory=set)
    beast_out: set[asyncio.StreamWriter] = field(default_factory=set)
    ais_nmea: set[asyncio.StreamWriter] = field(default_factory=set)


class ModeSTCPHub:
    """Manages TCP listeners for Mode-S (30001-30005, 30104) and AIS NMEA !AIVDM (10110)."""

    def __init__(
        self,
        cfg: Config,
        on_inbound_frame: Callable[[bytes, float, bool], None],
        on_inbound_ais_line: Callable[[str], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.on_inbound_frame = on_inbound_frame
        self.on_inbound_ais_line = on_inbound_ais_line
        self._clients = _ClientSet()
        self._servers: list[asyncio.AbstractServer] = []
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._start_time = time.monotonic()

    async def start(self) -> list[str]:
        """Bind all configured TCP ports and return human-readable listener descriptions."""
        bound: list[str] = []
        host = self.cfg.net_bind_address

        for port in self.cfg.net_ri_ports:
            srv = await asyncio.start_server(self._handle_raw_in, host, port)
            self._servers.append(srv)
            bound.append(f"AVR-IN {host}:{port}")

        for port in self.cfg.net_ro_ports:
            srv = await asyncio.start_server(
                lambda r, w: self._handle_outbound(r, w, self._clients.raw_out),
                host,
                port,
            )
            self._servers.append(srv)
            bound.append(f"AVR-OUT {host}:{port}")

        for port in self.cfg.net_sbs_ports:
            srv = await asyncio.start_server(
                lambda r, w: self._handle_outbound(r, w, self._clients.sbs_out),
                host,
                port,
            )
            self._servers.append(srv)
            bound.append(f"SBS-OUT {host}:{port}")

        for port in self.cfg.net_bi_ports:
            srv = await asyncio.start_server(self._handle_beast_in, host, port)
            self._servers.append(srv)
            bound.append(f"BEAST-IN {host}:{port}")

        for port in self.cfg.net_bo_ports:
            srv = await asyncio.start_server(
                lambda r, w: self._handle_outbound(r, w, self._clients.beast_out),
                host,
                port,
            )
            self._servers.append(srv)
            bound.append(f"BEAST-OUT {host}:{port}")

        if self.cfg.mode in ("sea", "both"):
            for port in self.cfg.net_ais_ports:
                srv = await asyncio.start_server(self._handle_ais_nmea, host, port)
                self._servers.append(srv)
                bound.append(f"AIS-NMEA {host}:{port}")

        if self.cfg.net_heartbeat > 0:
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        return bound

    async def stop(self) -> None:
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
        for group in (self._clients.raw_out, self._clients.sbs_out, self._clients.beast_out, self._clients.ais_nmea):
            for w in list(group):
                w.close()
            group.clear()
        for srv in self._servers:
            srv.close()
            await srv.wait_closed()
        self._servers.clear()

    async def _handle_outbound(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        client_set: set[asyncio.StreamWriter],
    ) -> None:
        client_set.add(writer)
        try:
            while not reader.at_eof():
                data = await reader.read(1024)
                if not data:
                    break
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            pass
        finally:
            client_set.discard(writer)
            try:
                writer.close()
            except Exception:
                pass

    async def _handle_raw_in(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            while not reader.at_eof():
                line_bytes = await reader.readline()
                if not line_bytes:
                    break
                parsed = parse_avr_line(line_bytes.decode("ascii", errors="ignore"))
                if parsed is None:
                    continue
                payload, is_mlat = parsed
                if is_mlat and not self.cfg.forward_mlat:
                    # Still decode locally, flag as mlat
                    pass
                self.on_inbound_frame(payload, -22.0, is_mlat)
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            pass
        finally:
            writer.close()

    async def _handle_beast_in(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        parser = BeastStreamParser()
        try:
            while not reader.at_eof():
                chunk = await reader.read(4096)
                if not chunk:
                    break
                for bf in parser.feed(chunk):
                    if bf.frame_type in (0x32, 0x33):
                        rssi = beast_signal_to_dbfs(bf.signal)
                        self.on_inbound_frame(bf.payload, rssi, bf.is_mlat)
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            pass
        finally:
            writer.close()

    async def _handle_ais_nmea(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self._clients.ais_nmea.add(writer)
        try:
            while not reader.at_eof():
                line_bytes = await reader.readline()
                if not line_bytes:
                    break
                if self.on_inbound_ais_line is not None:
                    self.on_inbound_ais_line(line_bytes.decode("ascii", errors="ignore"))
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            pass
        finally:
            self._clients.ais_nmea.discard(writer)
            try:
                writer.close()
            except Exception:
                pass

    def broadcast_ais_nmea(self, nmea_line: str) -> None:
        if self._clients.ais_nmea and nmea_line:
            self._write_all(self._clients.ais_nmea, (nmea_line.strip() + "\r\n").encode("ascii"))

    def broadcast_decoded(self, msg: DecodedMessage, ac: AircraftState | None) -> None:
        """Broadcast a decoded message to all connected Raw/SBS/Beast clients."""
        if msg.is_mlat and not self.cfg.forward_mlat:
            return

        mlat_ts = int((time.monotonic() - self._start_time) * 12_000_000) & 0xFFFFFFFFFFFF

        if self._clients.raw_out:
            avr = format_avr(msg.raw_bytes, is_mlat=msg.is_mlat, mlat_ts_12mhz=mlat_ts)
            self._write_all(self._clients.raw_out, avr)

        if self._clients.beast_out:
            beast = encode_beast_frame(
                msg.raw_bytes,
                rssi_dbfs=msg.rssi_dbfs,
                mlat_ts_12mhz=mlat_ts,
                is_modeac=msg.is_modeac,
            )
            self._write_all(self._clients.beast_out, beast)

        if self._clients.sbs_out and not msg.is_modeac:
            sbs = format_sbs_msg(msg, ac)
            self._write_all(self._clients.sbs_out, sbs)

    @staticmethod
    def _write_all(client_set: set[asyncio.StreamWriter], data: bytes) -> None:
        dead: list[asyncio.StreamWriter] = []
        for w in client_set:
            if w.is_closing():
                dead.append(w)
                continue
            try:
                w.write(data)
            except Exception:
                dead.append(w)
        for w in dead:
            client_set.discard(w)

    async def _heartbeat_loop(self) -> None:
        hb_beast = bytes([0x1A, 0x32] + [0] * 14)
        hb_avr = b"*\r\n"
        while True:
            await asyncio.sleep(self.cfg.net_heartbeat)
            if self._clients.beast_out:
                self._write_all(self._clients.beast_out, hb_beast)
            if self._clients.raw_out:
                self._write_all(self._clients.raw_out, hb_avr)
