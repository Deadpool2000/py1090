"""Full Mode-S / ADS-B / Comm-B protocol decoder (DF0, 4, 5, 11, 16, 17, 18, 20, 21)."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Literal

from .crc import verify_and_fix_crc

_CALLSIGN_CHARSET = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"

EMERGENCY_STATES = {
    0: "NONE",
    1: "GENERAL",
    2: "LIFEGUARD",
    3: "MIN_FUEL",
    4: "NO_COMMS",
    5: "UNLAWFUL",
    6: "DOWNED",
}

EMITTER_CATEGORIES = {
    "A0": "No ADS-B Category",
    "A1": "Light (< 15,500 lbs)",
    "A2": "Small (15,500–75,000 lbs)",
    "A3": "Large (75,000–300,000 lbs)",
    "A4": "High Vortex Large",
    "A5": "Heavy (> 300,000 lbs)",
    "A6": "High Performance (> 5g / 400kt)",
    "A7": "Rotorcraft",
    "B1": "Glider / Sailplane",
    "B2": "Lighter-than-air",
    "B3": "Parachutist / Skydiver",
    "B4": "Ultralight / Hang-glider",
    "B6": "Unmanned Aerial Vehicle (UAV)",
    "B7": "Space / Trans-atmospheric",
    "C1": "Surface Vehicle (Emergency)",
    "C2": "Surface Vehicle (Service)",
    "C3": "Point Obstacle",
}


def decode_id13_squawk(id13: int) -> str:
    """Decode 13-bit Mode-A/S identity code into a 4-digit octal squawk string."""
    # Mode-S ID13 bit layout (MSB 12 .. LSB 0):
    # C1(12) A1(11) C2(10) A2(9) C4(8) A4(7) 0(6) B1(5) D1(4) B2(3) D2(2) B4(1) D4(0)
    a = ((id13 >> 9) & 0x04) | ((id13 >> 8) & 0x02) | ((id13 >> 7) & 0x01)
    # Wait: verify exact bits:
    # A4 = bit 7, A2 = bit 9, A1 = bit 11
    a = (((id13 >> 7) & 1) << 2) | (((id13 >> 9) & 1) << 1) | ((id13 >> 11) & 1)
    b = (((id13 >> 1) & 1) << 2) | (((id13 >> 3) & 1) << 1) | ((id13 >> 5) & 1)
    c = (((id13 >> 8) & 1) << 2) | (((id13 >> 10) & 1) << 1) | ((id13 >> 12) & 1)
    d = (((id13 >> 0) & 1) << 2) | (((id13 >> 2) & 1) << 1) | ((id13 >> 4) & 1)
    return f"{a}{b}{c}{d}"


def encode_id13_squawk(squawk: str) -> int:
    """Encode 4-digit octal squawk string into 13-bit Mode-S ID13 field."""
    a, b, c, d = (int(ch, 8) for ch in squawk.strip().zfill(4)[:4])
    id13 = 0
    if a & 4: id13 |= 1 << 7
    if a & 2: id13 |= 1 << 9
    if a & 1: id13 |= 1 << 11
    if b & 4: id13 |= 1 << 1
    if b & 2: id13 |= 1 << 3
    if b & 1: id13 |= 1 << 5
    if c & 4: id13 |= 1 << 8
    if c & 2: id13 |= 1 << 10
    if c & 1: id13 |= 1 << 12
    if d & 4: id13 |= 1 << 0
    if d & 2: id13 |= 1 << 2
    if d & 1: id13 |= 1 << 4
    return id13


def gillham_to_altitude(gray_11: int) -> int | None:
    """Convert 11-bit Gillham Gray-coded Mode-C altitude to feet."""
    # Split into D(2..0), A(2..0), B(2..0), C(2..0)
    # Input bits ordered as D1 D2 D4 A1 A2 A4 B1 B2 B4 C1 C2 C4 (12-bit without M)
    c1 = (gray_11 >> 2) & 1
    c2 = (gray_11 >> 1) & 1
    c4 = gray_11 & 1
    c_gray = (c1 << 2) | (c2 << 1) | c4

    # Standard 500-ft Gray code from D/A/B
    dab = gray_11 >> 3
    dab_bin = 0
    mask = dab
    while mask:
        dab_bin ^= mask
        mask >>= 1

    c_bin = {1: 1, 3: 2, 2: 3, 6: 4, 4: 5}.get(c_gray)
    if c_bin is None:
        return None
    if dab_bin & 1:
        c_bin = 6 - c_bin
    alt_100ft = dab_bin * 5 + c_bin - 13
    return alt_100ft * 100


def decode_ac13_altitude(ac13: int) -> tuple[int | None, Literal["baro", "gnss"]]:
    """Decode 13-bit Mode-S AC altitude field (DF0/DF4/DF16/DF20)."""
    m_bit = (ac13 >> 6) & 1
    if m_bit:
        # Metric altitude (rare)
        raw_m = ((ac13 & 0x1F80) >> 1) | (ac13 & 0x003F)
        return (int(round(raw_m * 3.28084)), "baro")
    q_bit = (ac13 >> 4) & 1
    if q_bit:
        n = ((ac13 & 0x1F80) >> 2) | ((ac13 & 0x0020) >> 1) | (ac13 & 0x000F)
        return (n * 25 - 1000, "baro")
    # Gillham 100-ft encoding (reorder bits from AC13 to D1..C4)
    # AC13: C1(12) A1(11) C2(10) A2(9) C4(8) A4(7) M(6) B1(5) Q(4) B2(3) D2(2) B4(1) D4(0)
    d2 = (ac13 >> 2) & 1
    d4 = (ac13 >> 0) & 1
    a1 = (ac13 >> 11) & 1
    a2 = (ac13 >> 9) & 1
    a4 = (ac13 >> 7) & 1
    b1 = (ac13 >> 5) & 1
    b2 = (ac13 >> 3) & 1
    b4 = (ac13 >> 1) & 1
    c1 = (ac13 >> 12) & 1
    c2 = (ac13 >> 10) & 1
    c4 = (ac13 >> 8) & 1
    gillham = (
        (d2 << 10) | (d4 << 9)
        | (a1 << 8) | (a2 << 7) | (a4 << 6)
        | (b1 << 5) | (b2 << 4) | (b4 << 3)
        | (c1 << 2) | (c2 << 1) | c4
    )
    return (gillham_to_altitude(gillham), "baro")


def decode_ac12_altitude(alt12: int, is_gnss: bool = False) -> int | None:
    """Decode 12-bit ADS-B altitude field (TC 9..18 baro, TC 20..22 GNSS)."""
    if alt12 == 0:
        return None
    if is_gnss:
        # TC 20-22 encodes GNSS altitude in meters above ellipsoid
        return int(round(alt12 * 3.28084))
    q_bit = (alt12 >> 4) & 1
    if q_bit:
        n = ((alt12 & 0xFE0) >> 1) | (alt12 & 0x0F)
        return n * 25 - 1000
    # Convert 12-bit Gillham by inserting M=0 at bit 6
    ac13 = ((alt12 & 0xFC0) << 1) | (alt12 & 0x03F)
    alt, _ = decode_ac13_altitude(ac13)
    return alt


def decode_surface_movement(mov: int) -> float | None:
    """Convert TC 5-8 7-bit movement field to ground speed in knots."""
    if mov == 0 or mov > 124:
        return None
    if mov == 1:
        return 0.0
    if 2 <= mov <= 8:
        return 0.125 + (mov - 2) * 0.125
    if 9 <= mov <= 12:
        return 1.0 + (mov - 9) * 0.25
    if 13 <= mov <= 38:
        return 2.0 + (mov - 13) * 0.5
    if 39 <= mov <= 93:
        return 15.0 + (mov - 39) * 1.0
    if 94 <= mov <= 108:
        return 70.0 + (mov - 94) * 2.0
    if 109 <= mov <= 123:
        return 100.0 + (mov - 109) * 5.0
    return 175.0


def decode_callsign(me_bytes: bytes) -> str:
    """Decode 8 x 6-bit ICAO callsign characters from bytes 1..6 of ME (raw[5:11])."""
    bits = int.from_bytes(me_bytes[:6], "big")
    chars = []
    for idx in range(8):
        code = (bits >> (42 - idx * 6)) & 0x3F
        ch = _CALLSIGN_CHARSET[code]
        chars.append(" " if ch == "#" else ch)
    return "".join(chars).strip()


def encode_callsign(callsign: str) -> bytes:
    """Encode up to 8-char callsign into 6 bytes for DF17 TC 1-4."""
    padded = callsign.upper().ljust(8)[:8]
    bits = 0
    for ch in padded:
        idx = _CALLSIGN_CHARSET.find(ch)
        if idx < 0 or ch == "#":
            idx = 32  # space
        bits = (bits << 6) | idx
    return bits.to_bytes(6, "big")


@dataclass(slots=True)
class DecodedMessage:
    """Structured decoded Mode-S / ADS-B / Mode-A/C message."""

    raw_bytes: bytes
    df: int
    icao: str
    crc_ok: bool
    bits_fixed: int = 0
    rssi_dbfs: float = -30.0
    timestamp: float = 0.0
    is_mlat: bool = False
    is_tisb: bool = False
    is_modeac: bool = False

    # Optional decoded telemetry fields
    type_code: int | None = None
    subtype: int | None = None
    callsign: str | None = None
    category: str | None = None
    squawk: str | None = None
    emergency_state: str | None = None
    altitude_ft: int | None = None
    altitude_source: Literal["baro", "gnss"] | None = None
    gnss_delta_ft: int | None = None
    on_ground: bool | None = None
    ground_speed_kt: float | None = None
    airspeed_kt: float | None = None
    airspeed_type: Literal["IAS", "TAS"] | None = None
    track_deg: float | None = None
    heading_deg: float | None = None
    vertical_rate_fpm: int | None = None
    vertical_rate_source: Literal["GNSS", "BARO"] | None = None

    # CPR fields
    cpr_lat: int | None = None
    cpr_lon: int | None = None
    cpr_odd: bool | None = None
    cpr_surface: bool = False

    # Operational / Target state
    selected_alt_ft: int | None = None
    qnh_hpa: float | None = None
    selected_heading_deg: float | None = None
    autopilot: bool | None = None
    vnav: bool | None = None
    alt_hold: bool | None = None
    approach: bool | None = None
    tcas_operational: bool | None = None
    adsb_version: int | None = None
    nacp: int | None = None
    sil: int | None = None

    # Comm-B / Misc
    alert_spi: bool = False
    bds_code: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def hex_frame(self) -> str:
        return self.raw_bytes.hex().upper()


def _decode_comm_b_bds(raw: bytes, msg: DecodedMessage) -> None:
    """Heuristic Comm-B (DF20/DF21) BDS register extractor (BDS 2,0 / 4,0 / 5,0 / 6,0)."""
    mb = raw[4:11]
    bds_id = mb[0]

    # BDS 2,0: Aircraft Identification starts with 0x20 (' ')
    if bds_id == 0x20:
        cs = decode_callsign(mb[1:7])
        if cs and all(c.isalnum() or c == "-" for c in cs):
            msg.bds_code = "BDS2,0"
            msg.callsign = cs
            return

    # BDS 4,0: Selected Vertical Intention (MCP/FCU & FMS altitude + Baro pressure)
    mcp_status = (mb[0] >> 7) & 1
    if mcp_status and mb[0] != 0xFF:
        mcp_raw = ((mb[0] & 0x7F) << 5) | (mb[1] >> 3)
        mcp_alt = mcp_raw * 16
        baro_status = (mb[3] >> 4) & 1
        if 0 < mcp_alt <= 60000:
            msg.bds_code = "BDS4,0"
            msg.selected_alt_ft = mcp_alt
            if baro_status:
                baro_raw = ((mb[3] & 0x0F) << 8) | mb[4]
                qnh = 800.0 + baro_raw * 0.1
                if 850.0 <= qnh <= 1100.0:
                    msg.qnh_hpa = round(qnh, 1)
            return

    # BDS 6,0: Heading and Speed Report (common in busy radar environments)
    hdg_status = (mb[0] >> 7) & 1
    ias_status = (mb[2] >> 5) & 1
    mach_status = (mb[3] >> 6) & 1
    if hdg_status and ias_status and mach_status:
        hdg_sign = (mb[0] >> 6) & 1
        hdg_val = ((mb[0] & 0x3F) << 4) | (mb[1] >> 4)
        hdg = hdg_val * (90.0 / 512.0) + (180.0 if hdg_sign else 0.0)
        ias = ((mb[2] & 0x1F) << 5) | (mb[3] >> 3)
        if 0 <= ias <= 650:
            msg.bds_code = "BDS6,0"
            msg.heading_deg = round(hdg % 360.0, 1)
            msg.airspeed_kt = float(ias)
            msg.airspeed_type = "IAS"


def decode_mode_s(
    raw: bytes,
    *,
    fix_crc: bool = True,
    fix_two_bits: bool = False,
    no_crc_check: bool = False,
    rssi_dbfs: float = -30.0,
    timestamp: float = 0.0,
    is_mlat: bool = False,
    known_icaos: set[str] | None = None,
) -> DecodedMessage | None:
    """Decode raw 7-byte or 14-byte Mode-S frame into a DecodedMessage."""
    if len(raw) not in (7, 14):
        return None

    df = (raw[0] >> 3) & 0x1F
    crc_res = verify_and_fix_crc(raw, fix_one_bit=fix_crc, fix_two_bits=fix_two_bits)
    frame = crc_res.corrected_bytes

    if df in (11, 17, 18):
        if not crc_res.valid and not no_crc_check:
            return None
        icao_bytes = frame[1:4]
        icao = icao_bytes.hex().upper()
        is_tisb = False
        if df == 18:
            cf = frame[0] & 0x07
            if cf in (2, 3, 5, 6):
                is_tisb = True
                icao = "~" + icao
        msg = DecodedMessage(
            raw_bytes=frame,
            df=df,
            icao=icao,
            crc_ok=crc_res.valid,
            bits_fixed=crc_res.bits_fixed,
            rssi_dbfs=rssi_dbfs,
            timestamp=timestamp,
            is_mlat=is_mlat,
            is_tisb=is_tisb,
        )
        if df in (17, 18):
            _decode_extended_squitter(frame, msg)
        return msg

    # For DF0/4/5/16/20/21, the 24-bit CRC remainder IS the aircraft's ICAO address
    if df in (0, 4, 5, 16, 20, 21):
        icao = f"{crc_res.syndrome:06X}"
        # Filter noise frames unless ICAO has already been confirmed by DF11/DF17/DF18
        if not no_crc_check and known_icaos is not None and icao not in known_icaos:
            return None

        msg = DecodedMessage(
            raw_bytes=frame,
            df=df,
            icao=icao,
            crc_ok=True,
            bits_fixed=0,
            rssi_dbfs=rssi_dbfs,
            timestamp=timestamp,
            is_mlat=is_mlat,
        )

        if df == 0:
            vs = (frame[0] >> 2) & 1
            msg.on_ground = bool(vs)
            ac13 = ((frame[2] & 0x1F) << 8) | frame[3]
            alt, src = decode_ac13_altitude(ac13)
            msg.altitude_ft = alt
            msg.altitude_source = src
        elif df in (4, 20):
            fs = frame[0] & 0x07
            if fs in (1, 3, 5):
                msg.on_ground = True
            elif fs in (0, 2, 4):
                msg.on_ground = False
            if fs in (2, 3, 4, 5):
                msg.alert_spi = True
            ac13 = ((frame[2] & 0x1F) << 8) | frame[3]
            alt, src = decode_ac13_altitude(ac13)
            msg.altitude_ft = alt
            msg.altitude_source = src
            if df == 20:
                _decode_comm_b_bds(frame, msg)
        elif df in (5, 21):
            fs = frame[0] & 0x07
            if fs in (1, 3, 5):
                msg.on_ground = True
            elif fs in (0, 2, 4):
                msg.on_ground = False
            if fs in (2, 3, 4, 5):
                msg.alert_spi = True
            id13 = ((frame[2] & 0x1F) << 8) | frame[3]
            msg.squawk = decode_id13_squawk(id13)
            if df == 21:
                _decode_comm_b_bds(frame, msg)
        elif df == 16:
            vs = (frame[0] >> 2) & 1
            msg.on_ground = bool(vs)
            ac13 = ((frame[2] & 0x1F) << 8) | frame[3]
            alt, src = decode_ac13_altitude(ac13)
            msg.altitude_ft = alt
            msg.altitude_source = src

        return msg

    return None


def _decode_extended_squitter(frame: bytes, msg: DecodedMessage) -> None:
    tc = (frame[4] >> 3) & 0x1F
    msg.type_code = tc

    if 1 <= tc <= 4:
        ec = frame[4] & 0x07
        cat_set = "DCBA"[tc - 1]
        msg.category = f"{cat_set}{ec}"
        msg.callsign = decode_callsign(frame[5:11])
        return

    if 5 <= tc <= 8:
        msg.on_ground = True
        msg.cpr_surface = True
        mov = ((frame[4] & 0x07) << 4) | (frame[5] >> 4)
        msg.ground_speed_kt = decode_surface_movement(mov)
        trk_valid = (frame[5] >> 3) & 0x01
        if trk_valid:
            trk_raw = ((frame[5] & 0x07) << 4) | (frame[6] >> 4)
            msg.track_deg = round(trk_raw * (360.0 / 128.0), 1)
        msg.cpr_odd = bool((frame[6] >> 2) & 0x01)
        msg.cpr_lat = ((frame[6] & 0x03) << 15) | (frame[7] << 7) | (frame[8] >> 1)
        msg.cpr_lon = ((frame[8] & 0x01) << 16) | (frame[9] << 8) | frame[10]
        return

    if (9 <= tc <= 18) or (20 <= tc <= 22):
        is_gnss = tc >= 20
        msg.on_ground = False
        msg.cpr_surface = False
        alt12 = (frame[5] << 4) | (frame[6] >> 4)
        alt = decode_ac12_altitude(alt12, is_gnss=is_gnss)
        if alt is not None:
            msg.altitude_ft = alt
            msg.altitude_source = "gnss" if is_gnss else "baro"
        msg.cpr_odd = bool((frame[6] >> 2) & 0x01)
        msg.cpr_lat = ((frame[6] & 0x03) << 15) | (frame[7] << 7) | (frame[8] >> 1)
        msg.cpr_lon = ((frame[8] & 0x01) << 16) | (frame[9] << 8) | frame[10]
        return

    if tc == 19:
        st = frame[4] & 0x07
        msg.subtype = st
        scale = 4.0 if st in (2, 4) else 1.0
        if st in (1, 2):
            dew = (frame[5] >> 2) & 1
            vew_raw = ((frame[5] & 0x03) << 8) | frame[6]
            dns = (frame[7] >> 7) & 1
            vns_raw = ((frame[7] & 0x7F) << 3) | (frame[8] >> 5)
            if vew_raw > 0 and vns_raw > 0:
                vx = ((vew_raw - 1) * scale) * (-1.0 if dew else 1.0)
                vy = ((vns_raw - 1) * scale) * (-1.0 if dns else 1.0)
                msg.ground_speed_kt = round(math.hypot(vx, vy), 1)
                msg.track_deg = round((math.degrees(math.atan2(vx, vy)) + 360.0) % 360.0, 1)
        elif st in (3, 4):
            sh = (frame[5] >> 2) & 1
            if sh:
                hdg_raw = ((frame[5] & 0x03) << 8) | frame[6]
                msg.heading_deg = round(hdg_raw * (360.0 / 1024.0), 1)
            as_type = (frame[7] >> 7) & 1
            as_raw = ((frame[7] & 0x7F) << 3) | (frame[8] >> 5)
            if as_raw > 0:
                msg.airspeed_kt = round((as_raw - 1) * scale, 1)
                msg.airspeed_type = "TAS" if as_type else "IAS"

        vr_src = (frame[8] >> 4) & 1
        s_vr = (frame[8] >> 3) & 1
        vr_raw = ((frame[8] & 0x07) << 6) | (frame[9] >> 2)
        if vr_raw > 0:
            vr = (vr_raw - 1) * 64
            msg.vertical_rate_fpm = -vr if s_vr else vr
            msg.vertical_rate_source = "BARO" if vr_src else "GNSS"

        s_dh = (frame[10] >> 7) & 1
        dh_raw = frame[10] & 0x7F
        if dh_raw > 0:
            delta = (dh_raw - 1) * 25
            msg.gnss_delta_ft = -delta if s_dh else delta
        return

    if tc == 28:
        st = frame[4] & 0x07
        msg.subtype = st
        if st == 1:
            es = (frame[5] >> 5) & 0x07
            msg.emergency_state = EMERGENCY_STATES.get(es, "NONE")
            id13 = ((frame[5] & 0x1F) << 8) | frame[6]
            sq = decode_id13_squawk(id13)
            if sq != "0000":
                msg.squawk = sq
        return

    if tc == 29:
        st = (frame[4] >> 1) & 0x03
        msg.subtype = st
        if st == 1:
            alt_raw = ((frame[5] & 0x7F) << 4) | (frame[6] >> 4)
            if alt_raw > 0:
                msg.selected_alt_ft = (alt_raw - 1) * 32
            qnh_raw = ((frame[6] & 0x0F) << 5) | (frame[7] >> 3)
            if qnh_raw > 0:
                msg.qnh_hpa = round(800.0 + (qnh_raw - 1) * 0.8, 1)
            hdg_valid = (frame[7] >> 2) & 1
            if hdg_valid:
                hdg_raw = ((frame[7] & 0x03) << 7) | (frame[8] >> 1)
                msg.selected_heading_deg = round(hdg_raw * (180.0 / 256.0), 1)
            mode_valid = frame[8] & 1
            if mode_valid:
                msg.autopilot = bool((frame[9] >> 7) & 1)
                msg.vnav = bool((frame[9] >> 6) & 1)
                msg.alt_hold = bool((frame[9] >> 5) & 1)
                msg.approach = bool((frame[9] >> 3) & 1)
                msg.tcas_operational = bool((frame[9] >> 2) & 1)
        return

    if tc == 31:
        st = frame[4] & 0x07
        msg.subtype = st
        msg.adsb_version = (frame[9] >> 5) & 0x07
        msg.nacp = frame[9] & 0x0F
        msg.sil = (frame[10] >> 4) & 0x03
