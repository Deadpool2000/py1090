"""Mode-S network protocol encoders and parsers: AVR Raw, Beast Binary, and SBS-1 BaseStation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math

from ..core.models import AircraftState
from ..protocol.modes import DecodedMessage

BEAST_ESC = 0x1A
BEAST_TYPE_MODEAC = 0x31
BEAST_TYPE_MODES_SHORT = 0x32
BEAST_TYPE_MODES_LONG = 0x33


@dataclass(slots=True)
class BeastFrame:
    frame_type: int
    mlat_ts: int
    signal: int
    payload: bytes
    is_mlat: bool = False


def format_avr(raw: bytes, is_mlat: bool = False, mlat_ts_12mhz: int = 0) -> bytes:
    """Format raw Mode-S bytes in AVR ASCII format (*HEX; or @TS_HEX;)."""
    if is_mlat:
        ts_hex = mlat_ts_12mhz.to_bytes(6, "big").hex().upper()
        return f"@{ts_hex}{raw.hex().upper()};\r\n".encode("ascii")
    return f"*{raw.hex().upper()};\r\n".encode("ascii")


def parse_avr_line(line: str) -> tuple[bytes, bool] | None:
    """Parse an AVR line (*HEX; or @TSHEX;). Returns (payload_bytes, is_mlat) or None."""
    s = line.strip()
    if not s:
        return None
    is_mlat = False
    if s.startswith("*"):
        body = s[1:]
    elif s.startswith("@"):
        is_mlat = True
        body = s[1:]
    else:
        return None
    if body.endswith(";"):
        body = body[:-1]
    if is_mlat and len(body) in (26, 40):
        # 12 hex timestamp + 14/28 hex payload
        body = body[12:]
    if len(body) not in (14, 28):
        return None
    try:
        return (bytes.fromhex(body), is_mlat)
    except ValueError:
        return None


def encode_beast_frame(
    raw: bytes,
    rssi_dbfs: float = -25.0,
    mlat_ts_12mhz: int = 0,
    is_modeac: bool = False,
) -> bytes:
    """Encode a Mode-S/Mode-AC frame into Beast binary protocol with 0x1A escaping."""
    if is_modeac and len(raw) == 2:
        ftype = BEAST_TYPE_MODEAC
    elif len(raw) == 7:
        ftype = BEAST_TYPE_MODES_SHORT
    elif len(raw) == 14:
        ftype = BEAST_TYPE_MODES_LONG
    else:
        raise ValueError(f"Invalid payload length for Beast frame: {len(raw)}")

    # Convert dBFS (-50..0) to 1-byte Beast signal amplitude (1..255)
    norm = max(0.0, min(1.0, (rssi_dbfs + 55.0) / 55.0))
    sig = max(1, min(255, int(round(norm * 255.0))))
    ts_bytes = (mlat_ts_12mhz & 0xFFFFFFFFFFFF).to_bytes(6, "big")

    out = bytearray([BEAST_ESC, ftype])
    for b in ts_bytes + bytes([sig]) + raw:
        out.append(b)
        if b == BEAST_ESC:
            out.append(BEAST_ESC)
    return bytes(out)


class BeastStreamParser:
    """Incremental stateful parser for Beast binary TCP streams."""

    _PAYLOAD_LEN = {
        BEAST_TYPE_MODEAC: 2,
        BEAST_TYPE_MODES_SHORT: 7,
        BEAST_TYPE_MODES_LONG: 14,
    }

    def __init__(self) -> None:
        self._state = "SYNC"  # SYNC | TYPE | BODY | ESC_IN_BODY
        self._ftype = 0
        self._expected_body_len = 0
        self._body = bytearray()

    def feed(self, data: bytes) -> list[BeastFrame]:
        frames: list[BeastFrame] = []
        for b in data:
            if self._state == "SYNC":
                if b == BEAST_ESC:
                    self._state = "TYPE"
            elif self._state == "TYPE":
                if b in self._PAYLOAD_LEN:
                    self._ftype = b
                    self._expected_body_len = 6 + 1 + self._PAYLOAD_LEN[b]
                    self._body.clear()
                    self._state = "BODY"
                elif b == BEAST_ESC:
                    # Stay in TYPE if repeated 0x1A
                    continue
                else:
                    self._state = "SYNC"
            elif self._state == "BODY":
                if b == BEAST_ESC:
                    self._state = "ESC_IN_BODY"
                else:
                    self._body.append(b)
                    if len(self._body) == self._expected_body_len:
                        frames.append(self._finish_frame())
                        self._state = "SYNC"
            elif self._state == "ESC_IN_BODY":
                if b == BEAST_ESC:
                    self._body.append(BEAST_ESC)
                    self._state = "BODY"
                    if len(self._body) == self._expected_body_len:
                        frames.append(self._finish_frame())
                        self._state = "SYNC"
                elif b in self._PAYLOAD_LEN:
                    # Unescaped start of a new frame (resync)
                    self._ftype = b
                    self._expected_body_len = 6 + 1 + self._PAYLOAD_LEN[b]
                    self._body.clear()
                    self._state = "BODY"
                else:
                    self._state = "SYNC"
        return frames

    def _finish_frame(self) -> BeastFrame:
        ts_bytes = bytes(self._body[:6])
        sig = self._body[6]
        payload = bytes(self._body[7:])
        mlat_ts = int.from_bytes(ts_bytes, "big")
        # Beast MLAT timestamp marker convention: 0xFF004D4C4154 ('\xffMLAT') or non-zero
        is_mlat = ts_bytes[:2] == b"\xff\x00"
        return BeastFrame(
            frame_type=self._ftype,
            mlat_ts=mlat_ts,
            signal=sig,
            payload=payload,
            is_mlat=is_mlat,
        )


def beast_signal_to_dbfs(signal: int) -> float:
    if signal <= 0:
        return -55.0
    val = (signal / 255.0)
    return round(max(-55.0, min(0.0, 20.0 * math.log10(val))), 2)


def format_sbs_msg(msg: DecodedMessage, ac: AircraftState | None = None) -> bytes:
    """Format a decoded Mode-S message as BaseStation/SBS-1 CSV (port 30003)."""
    dt = datetime.fromtimestamp(msg.timestamp or datetime.now(timezone.utc).timestamp(), tz=timezone.utc)
    date_str = dt.strftime("%Y/%m/%d")
    time_str = dt.strftime("%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"
    icao = msg.icao.lstrip("~").upper()

    sub_type = 4
    callsign = ""
    alt = ""
    gs = ""
    trk = ""
    lat = ""
    lon = ""
    vr = ""
    squawk = ""
    alert = "1" if msg.alert_spi else "0"
    emerg = "1" if (ac and ac.is_emergency) else "0"
    spi = "1" if msg.alert_spi else "0"
    gnd = "-1" if (ac and ac.on_ground) else "0"

    if msg.callsign:
        sub_type = 1
        callsign = msg.callsign
    elif msg.cpr_lat is not None and ac and ac.lat is not None and ac.lon is not None:
        sub_type = 2 if msg.cpr_surface else 3
        lat = f"{ac.lat:.5f}"
        lon = f"{ac.lon:.5f}"
        if ac.display_altitude is not None:
            alt = str(ac.display_altitude)
    elif msg.ground_speed_kt is not None or msg.track_deg is not None or msg.vertical_rate_fpm is not None:
        sub_type = 4
        if msg.ground_speed_kt is not None:
            gs = f"{msg.ground_speed_kt:.0f}"
        if msg.track_deg is not None:
            trk = f"{msg.track_deg:.0f}"
        if msg.vertical_rate_fpm is not None:
            vr = str(msg.vertical_rate_fpm)
    elif msg.df in (0, 4, 16, 20) and msg.altitude_ft is not None:
        sub_type = 5
        alt = str(msg.altitude_ft)
    elif msg.df in (5, 21) and msg.squawk is not None:
        sub_type = 6
        squawk = msg.squawk
    elif msg.df == 11:
        sub_type = 8

    line = (
        f"MSG,{sub_type},1,1,{icao},1,{date_str},{time_str},{date_str},{time_str},"
        f"{callsign},{alt},{gs},{trk},{lat},{lon},{vr},{squawk},{alert},{emerg},{spi},{gnd}\r\n"
    )
    return line.encode("ascii")
