"""AIS (Automatic Identification System, 161.975 / 162.025 MHz) protocol decoder.

Supports HDLC bit-unstuffing, CRC-16-CCITT (X.25) verification, NMEA !AIVDM
encoding/parsing, and ITU-R M.1371 messages 1, 2, 3, 4, 5, 18, 19, 21, and 24.
"""

from __future__ import annotations

from dataclasses import dataclass
import time

# Maritime Identification Digits (first 3 digits of MMSI) -> (Country, ISO2)
_MID_COUNTRIES: dict[str, tuple[str, str]] = {
    "201": ("Albania", "AL"),
    "205": ("Belgium", "BE"),
    "209": ("Cyprus", "CY"),
    "211": ("Germany", "DE"),
    "212": ("Cyprus", "CY"),
    "215": ("Malta", "MT"),
    "218": ("Germany", "DE"),
    "219": ("Denmark", "DK"),
    "220": ("Denmark", "DK"),
    "224": ("Spain", "ES"),
    "225": ("Spain", "ES"),
    "226": ("France", "FR"),
    "227": ("France", "FR"),
    "228": ("France", "FR"),
    "229": ("Malta", "MT"),
    "230": ("Finland", "FI"),
    "232": ("United Kingdom", "GB"),
    "233": ("United Kingdom", "GB"),
    "234": ("United Kingdom", "GB"),
    "235": ("United Kingdom", "GB"),
    "236": ("Gibraltar", "GI"),
    "237": ("Greece", "GR"),
    "239": ("Greece", "GR"),
    "240": ("Greece", "GR"),
    "241": ("Greece", "GR"),
    "244": ("Netherlands", "NL"),
    "245": ("Netherlands", "NL"),
    "246": ("Netherlands", "NL"),
    "247": ("Italy", "IT"),
    "248": ("Malta", "MT"),
    "249": ("Malta", "MT"),
    "250": ("Ireland", "IE"),
    "255": ("Portugal", "PT"),
    "256": ("Malta", "MT"),
    "257": ("Norway", "NO"),
    "258": ("Norway", "NO"),
    "259": ("Norway", "NO"),
    "261": ("Poland", "PL"),
    "263": ("Portugal", "PT"),
    "265": ("Sweden", "SE"),
    "266": ("Sweden", "SE"),
    "271": ("Turkey", "TR"),
    "273": ("Russia", "RU"),
    "303": ("United States", "US"),
    "304": ("Antigua & Barbuda", "AG"),
    "305": ("Antigua & Barbuda", "AG"),
    "308": ("Bahamas", "BS"),
    "309": ("Bahamas", "BS"),
    "310": ("Bermuda", "BM"),
    "311": ("Bahamas", "BS"),
    "312": ("Belize", "BZ"),
    "314": ("Barbados", "BB"),
    "316": ("Canada", "CA"),
    "319": ("Cayman Islands", "KY"),
    "338": ("United States", "US"),
    "351": ("Panama", "PA"),
    "352": ("Panama", "PA"),
    "353": ("Panama", "PA"),
    "354": ("Panama", "PA"),
    "355": ("Panama", "PA"),
    "356": ("Panama", "PA"),
    "357": ("Panama", "PA"),
    "366": ("United States", "US"),
    "367": ("United States", "US"),
    "368": ("United States", "US"),
    "369": ("United States", "US"),
    "370": ("Panama", "PA"),
    "371": ("Panama", "PA"),
    "372": ("Panama", "PA"),
    "373": ("Panama", "PA"),
    "374": ("Panama", "PA"),
    "403": ("Saudi Arabia", "SA"),
    "412": ("China", "CN"),
    "413": ("China", "CN"),
    "414": ("China", "CN"),
    "416": ("Taiwan", "TW"),
    "419": ("India", "IN"),
    "422": ("Iran", "IR"),
    "428": ("Israel", "IL"),
    "431": ("Japan", "JP"),
    "432": ("Japan", "JP"),
    "440": ("South Korea", "KR"),
    "441": ("South Korea", "KR"),
    "447": ("Kuwait", "KW"),
    "466": ("Qatar", "QA"),
    "470": ("United Arab Emirates", "AE"),
    "471": ("United Arab Emirates", "AE"),
    "477": ("Hong Kong", "HK"),
    "503": ("Australia", "AU"),
    "512": ("New Zealand", "NZ"),
    "525": ("Indonesia", "ID"),
    "533": ("Malaysia", "MY"),
    "538": ("Marshall Islands", "MH"),
    "548": ("Philippines", "PH"),
    "563": ("Singapore", "SG"),
    "564": ("Singapore", "SG"),
    "565": ("Singapore", "SG"),
    "566": ("Singapore", "SG"),
    "567": ("Thailand", "TH"),
    "574": ("Vietnam", "VN"),
    "636": ("Liberia", "LR"),
    "637": ("Liberia", "LR"),
    "710": ("Brazil", "BR"),
}

NAV_STATUS_MAP: dict[int, str] = {
    0: "Under way using engine",
    1: "At anchor",
    2: "Not under command",
    3: "Restricted manoeuvrability",
    4: "Constrained by draught",
    5: "Moored",
    6: "Aground",
    7: "Engaged in fishing",
    8: "Under way sailing",
    11: "Power-driven towing astern",
    12: "Power-driven pushing ahead",
    14: "AIS-SART / MOB / EPIRB",
    15: "Not defined",
}


def classify_ship_type(code: int | None) -> tuple[str, str, bool]:
    """Return (ship_type_label, category_group, is_military) from ITU-R M.1371 ship type code."""
    if code is None or code <= 0:
        return ("Vessel", "OTHER", False)
    if code == 30:
        return ("Fishing Vessel", "FISHING", False)
    if code in (31, 32, 52):
        return ("Tug / Towing", "TUG", False)
    if code == 33:
        return ("Dredger / Underwater Ops", "SERVICE", False)
    if code == 34:
        return ("Diving Ops", "SERVICE", False)
    if code == 35:
        return ("Military Ops", "MILITARY", True)
    if code == 36:
        return ("Sailing Vessel", "SAIL", False)
    if code == 37:
        return ("Pleasure Craft", "PLEASURE", False)
    if 40 <= code <= 49:
        return ("High Speed Craft", "HSC", False)
    if code == 50:
        return ("Pilot Vessel", "SERVICE", False)
    if code == 51:
        return ("Search & Rescue", "SAR", True)
    if code == 53:
        return ("Port Tender", "SERVICE", False)
    if code == 55:
        return ("Law Enforcement", "MILITARY", True)
    if code == 58:
        return ("Medical Transport", "SERVICE", False)
    if 60 <= code <= 69:
        return ("Passenger Ship", "PASSENGER", False)
    if 70 <= code <= 79:
        return ("Cargo Ship", "CARGO", False)
    if 80 <= code <= 89:
        return ("Tanker", "TANKER", False)
    return (f"Vessel Type {code}", "OTHER", False)


def lookup_mmsi_country(mmsi: str) -> tuple[str, str]:
    """Return (country, iso2) from 9-digit MMSI."""
    s = mmsi.strip()
    if len(s) == 9:
        if s.startswith("970") or s.startswith("972") or s.startswith("974"):
            return ("AIS Safety / Beacon", "--")
        if s.startswith("99"):
            mid = s[2:5]
        elif s.startswith("00"):
            mid = s[2:5]
        elif s.startswith("0"):
            mid = s[1:4]
        else:
            mid = s[:3]
        if mid in _MID_COUNTRIES:
            return _MID_COUNTRIES[mid]
    return ("Maritime", "--")


def crc16_ais_x25(wire_bytes: bytes) -> int:
    """Compute reflected CRC-16-CCITT (X.25, poly 0x8408) over LSB-first wire bytes."""
    crc = 0xFFFF
    for b in wire_bytes:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
    return crc


def verify_ais_hdlc_frame(wire_bytes: bytes) -> bool:
    """Return True if wire_bytes (payload + 2-byte FCS) passes AIS CRC-16 (residual 0xF0B8)."""
    if len(wire_bytes) < 5:
        return False
    return crc16_ais_x25(wire_bytes) == 0xF0B8


def append_ais_crc16(wire_payload: bytes) -> bytes:
    """Append 2-byte inverted X.25 FCS to LSB-first wire payload bytes."""
    fcs = crc16_ais_x25(wire_payload) ^ 0xFFFF
    return wire_payload + bytes([fcs & 0xFF, (fcs >> 8) & 0xFF])


def _reverse_byte(b: int) -> int:
    return int(f"{b:08b}"[::-1], 2)


_REV_TABLE = tuple(_reverse_byte(i) for i in range(256))


def wire_bytes_to_ais_bits(wire_payload: bytes) -> list[int]:
    """Convert LSB-first wire payload bytes (excluding 2-byte FCS) to MSB-first AIS bits."""
    bits: list[int] = []
    for wb in wire_payload:
        rb = _REV_TABLE[wb]
        for s in range(7, -1, -1):
            bits.append((rb >> s) & 1)
    return bits


def ais_bits_to_wire_bytes(bits: list[int]) -> bytes:
    """Convert MSB-first AIS payload bits (padded to byte boundary) to LSB-first wire bytes."""
    padded = list(bits)
    while len(padded) % 8 != 0:
        padded.append(0)
    out = bytearray()
    for i in range(0, len(padded), 8):
        val = 0
        for b in range(8):
            val = (val << 1) | (padded[i + b] & 1)
        out.append(_REV_TABLE[val])
    return bytes(out)


def _get_uint(bits: list[int], start: int, length: int) -> int:
    val = 0
    end = min(len(bits), start + length)
    for idx in range(start, end):
        val = (val << 1) | bits[idx]
    return val


def _get_int(bits: list[int], start: int, length: int) -> int:
    val = _get_uint(bits, start, length)
    if val & (1 << (length - 1)):
        val -= 1 << length
    return val


def _get_text(bits: list[int], start: int, n_chars: int) -> str:
    chars: list[str] = []
    for idx in range(n_chars):
        pos = start + idx * 6
        if pos + 6 > len(bits):
            break
        code = _get_uint(bits, pos, 6)
        if code == 0:
            break
        ch = chr(code + 64) if code < 32 else chr(code)
        chars.append(ch)
    return "".join(chars).replace("@", "").strip()


def encode_ais_nmea(bits: list[int], channel: str = "A") -> str:
    """Encode AIS payload bits into a single-part !AIVDM NMEA sentence."""
    pad = (6 - (len(bits) % 6)) % 6
    padded = list(bits) + [0] * pad
    armored = []
    for i in range(0, len(padded), 6):
        v = _get_uint(padded, i, 6)
        c = v + 48
        if c > 87:
            c += 8
        armored.append(chr(c))
    body = f"AIVDM,1,1,,{channel},{''.join(armored)},{pad}"
    cksum = 0
    for ch in body:
        cksum ^= ord(ch)
    return f"!{body}*{cksum:02X}"


def nmea_payload_to_bits(payload: str, fill_bits: int = 0) -> list[int]:
    """Decode armored 6-bit NMEA !AIVDM payload string into MSB-first AIS bit list."""
    bits: list[int] = []
    for ch in payload:
        v = ord(ch) - 48
        if v > 40:
            v -= 8
        if not (0 <= v <= 63):
            continue
        for s in range(5, -1, -1):
            bits.append((v >> s) & 1)
    if fill_bits > 0 and len(bits) >= fill_bits:
        bits = bits[:-fill_bits]
    return bits


@dataclass(slots=True)
class DecodedAISMessage:
    """Structured decoded AIS vessel/navigation message."""

    msg_type: int
    mmsi: str
    channel: str = "A"
    rssi_dbfs: float = -30.0
    timestamp: float = 0.0
    raw_nmea: str = ""

    # Kinematics & Position
    lat: float | None = None
    lon: float | None = None
    speed_kt: float | None = None
    course_deg: float | None = None
    heading_deg: float | None = None
    nav_status_code: int | None = None
    nav_status: str | None = None
    rot_deg_min: float | None = None

    # Static / Voyage Metadata
    name: str | None = None
    callsign: str | None = None
    imo: int | None = None
    ship_type_code: int | None = None
    ship_type: str | None = None
    ship_category: str | None = None
    is_military: bool = False
    is_emergency: bool = False
    destination: str | None = None
    draught_m: float | None = None
    length_m: int | None = None
    beam_m: int | None = None
    is_aton: bool = False


def decode_ais_bits(
    bits: list[int],
    *,
    channel: str = "A",
    rssi_dbfs: float = -30.0,
    timestamp: float = 0.0,
    raw_nmea: str = "",
) -> DecodedAISMessage | None:
    """Decode ITU-R M.1371 AIS payload bits into a DecodedAISMessage."""
    if len(bits) < 38:
        return None

    msg_type = _get_uint(bits, 0, 6)
    mmsi_int = _get_uint(bits, 8, 30)
    if mmsi_int <= 0:
        return None
    mmsi = f"{mmsi_int:09d}"

    msg = DecodedAISMessage(
        msg_type=msg_type,
        mmsi=mmsi,
        channel=channel,
        rssi_dbfs=rssi_dbfs,
        timestamp=timestamp or time.time(),
        raw_nmea=raw_nmea or encode_ais_nmea(bits, channel=channel),
    )

    if msg_type in (1, 2, 3) and len(bits) >= 149:
        nav = _get_uint(bits, 38, 4)
        msg.nav_status_code = nav
        msg.nav_status = NAV_STATUS_MAP.get(nav, f"Status {nav}")
        if nav == 14:
            msg.is_emergency = True

        rot_raw = _get_int(bits, 42, 8)
        if rot_raw != -128:
            msg.rot_deg_min = round(((rot_raw / 4.733) ** 2) * (-1 if rot_raw < 0 else 1), 1)

        sog_raw = _get_uint(bits, 50, 10)
        if sog_raw < 1023:
            msg.speed_kt = round(sog_raw * 0.1, 1)

        lon_raw = _get_int(bits, 61, 28)
        lat_raw = _get_int(bits, 89, 27)
        if lon_raw != 0x6791AC0 and lat_raw != 0x3412140:
            lat = lat_raw / 600000.0
            lon = lon_raw / 600000.0
            if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                msg.lat = round(lat, 6)
                msg.lon = round(lon, 6)

        cog_raw = _get_uint(bits, 116, 12)
        if cog_raw < 3600:
            msg.course_deg = round(cog_raw * 0.1, 1)

        hdg_raw = _get_uint(bits, 128, 9)
        if hdg_raw < 360:
            msg.heading_deg = float(hdg_raw)
        return msg

    if msg_type == 4 and len(bits) >= 134:
        lon_raw = _get_int(bits, 79, 28)
        lat_raw = _get_int(bits, 107, 27)
        if lon_raw != 0x6791AC0 and lat_raw != 0x3412140:
            lat = lat_raw / 600000.0
            lon = lon_raw / 600000.0
            if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                msg.lat = round(lat, 6)
                msg.lon = round(lon, 6)
        msg.ship_type = "Shore Base Station"
        msg.ship_category = "BASE"
        return msg

    if msg_type == 5 and len(bits) >= 422:
        imo = _get_uint(bits, 40, 30)
        if imo > 0:
            msg.imo = imo
        cs = _get_text(bits, 70, 7)
        if cs:
            msg.callsign = cs
        name = _get_text(bits, 112, 20)
        if name:
            msg.name = name
        st_code = _get_uint(bits, 232, 8)
        msg.ship_type_code = st_code
        st_label, st_cat, is_mil = classify_ship_type(st_code)
        msg.ship_type = st_label
        msg.ship_category = st_cat
        msg.is_military = is_mil
        dim_a = _get_uint(bits, 240, 9)
        dim_b = _get_uint(bits, 249, 9)
        dim_c = _get_uint(bits, 258, 6)
        dim_d = _get_uint(bits, 264, 6)
        if dim_a + dim_b > 0:
            msg.length_m = dim_a + dim_b
        if dim_c + dim_d > 0:
            msg.beam_m = dim_c + dim_d
        draught_raw = _get_uint(bits, 294, 8)
        if draught_raw > 0:
            msg.draught_m = round(draught_raw * 0.1, 1)
        dest = _get_text(bits, 302, 20)
        if dest:
            msg.destination = dest
        return msg

    if msg_type in (18, 19) and len(bits) >= 143:
        sog_raw = _get_uint(bits, 46, 10)
        if sog_raw < 1023:
            msg.speed_kt = round(sog_raw * 0.1, 1)
        lon_raw = _get_int(bits, 57, 28)
        lat_raw = _get_int(bits, 85, 27)
        if lon_raw != 0x6791AC0 and lat_raw != 0x3412140:
            lat = lat_raw / 600000.0
            lon = lon_raw / 600000.0
            if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                msg.lat = round(lat, 6)
                msg.lon = round(lon, 6)
        cog_raw = _get_uint(bits, 112, 12)
        if cog_raw < 3600:
            msg.course_deg = round(cog_raw * 0.1, 1)
        hdg_raw = _get_uint(bits, 124, 9)
        if hdg_raw < 360:
            msg.heading_deg = float(hdg_raw)
        if msg_type == 19 and len(bits) >= 301:
            name = _get_text(bits, 143, 20)
            if name:
                msg.name = name
            st_code = _get_uint(bits, 263, 8)
            msg.ship_type_code = st_code
            st_label, st_cat, is_mil = classify_ship_type(st_code)
            msg.ship_type = st_label
            msg.ship_category = st_cat
            msg.is_military = is_mil
        return msg

    if msg_type == 21 and len(bits) >= 220:
        msg.is_aton = True
        msg.ship_type = "Aid to Navigation"
        msg.ship_category = "ATON"
        name = _get_text(bits, 43, 20)
        if name:
            msg.name = name
        lon_raw = _get_int(bits, 164, 28)
        lat_raw = _get_int(bits, 192, 27)
        if lon_raw != 0x6791AC0 and lat_raw != 0x3412140:
            lat = lat_raw / 600000.0
            lon = lon_raw / 600000.0
            if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                msg.lat = round(lat, 6)
                msg.lon = round(lon, 6)
        return msg

    if msg_type == 24 and len(bits) >= 160:
        part = _get_uint(bits, 38, 2)
        if part == 0:
            name = _get_text(bits, 40, 20)
            if name:
                msg.name = name
        elif part == 1 and len(bits) >= 168:
            st_code = _get_uint(bits, 40, 8)
            msg.ship_type_code = st_code
            st_label, st_cat, is_mil = classify_ship_type(st_code)
            msg.ship_type = st_label
            msg.ship_category = st_cat
            msg.is_military = is_mil
            cs = _get_text(bits, 90, 7)
            if cs:
                msg.callsign = cs
            dim_a = _get_uint(bits, 132, 9)
            dim_b = _get_uint(bits, 141, 9)
            dim_c = _get_uint(bits, 150, 6)
            dim_d = _get_uint(bits, 156, 6)
            if dim_a + dim_b > 0:
                msg.length_m = dim_a + dim_b
            if dim_c + dim_d > 0:
                msg.beam_m = dim_c + dim_d
        return msg

    return None


class AIVDMAssembler:
    """Reassembles single- and multi-part NMEA !AIVDM / !AIVDO sentences."""

    def __init__(self) -> None:
        self._fragments: dict[tuple[str, str], dict[int, str]] = {}

    def feed_line(self, line: str, rssi_dbfs: float = -25.0) -> DecodedAISMessage | None:
        s = line.strip()
        if not s.startswith(("!AIVDM", "!AIVDO", "$AIVDM", "$AIVDO")):
            return None
        if "*" in s:
            body, cksum_hex = s[1:].split("*", 1)
            cksum_hex = cksum_hex[:2]
            calc = 0
            for ch in body:
                calc ^= ord(ch)
            try:
                if int(cksum_hex, 16) != calc:
                    return None
            except ValueError:
                return None
        else:
            body = s[1:]

        parts = body.split(",")
        if len(parts) < 7:
            return None
        try:
            frag_count = int(parts[1])
            frag_num = int(parts[2])
            fill_bits = int(parts[6] or 0)
        except ValueError:
            return None
        seq_id = parts[3]
        channel = (parts[4] or "A").upper()
        payload = parts[5]

        if frag_count == 1:
            bits = nmea_payload_to_bits(payload, fill_bits)
            return decode_ais_bits(bits, channel=channel, rssi_dbfs=rssi_dbfs, raw_nmea=s)

        key = (channel, seq_id or "0")
        bucket = self._fragments.setdefault(key, {})
        bucket[frag_num] = payload
        if len(bucket) == frag_count:
            combined = "".join(bucket[i] for i in range(1, frag_count + 1) if i in bucket)
            del self._fragments[key]
            if len(combined) > 0:
                bits = nmea_payload_to_bits(combined, fill_bits)
                return decode_ais_bits(bits, channel=channel, rssi_dbfs=rssi_dbfs, raw_nmea=s)
        return None
