"""Mode-S, ADS-B, CRC-24, CPR, and ICAO allocation protocols."""

from .cpr import (
    bearing_deg,
    cpr_decode_global,
    cpr_decode_local,
    cpr_encode,
    cpr_nl,
    haversine_nm,
)
from .crc import CRCResult, append_crc24, crc24, verify_and_fix_crc
from .icao import lookup_icao_country, us_n_number_from_icao
from .modes import (
    EMITTER_CATEGORIES,
    DecodedMessage,
    decode_ac12_altitude,
    decode_ac13_altitude,
    decode_callsign,
    decode_id13_squawk,
    decode_mode_s,
    encode_callsign,
    encode_id13_squawk,
)

__all__ = [
    "CRCResult",
    "DecodedMessage",
    "EMITTER_CATEGORIES",
    "append_crc24",
    "bearing_deg",
    "cpr_decode_global",
    "cpr_decode_local",
    "cpr_encode",
    "cpr_nl",
    "crc24",
    "decode_ac12_altitude",
    "decode_ac13_altitude",
    "decode_callsign",
    "decode_id13_squawk",
    "decode_mode_s",
    "encode_callsign",
    "encode_id13_squawk",
    "haversine_nm",
    "lookup_icao_country",
    "us_n_number_from_icao",
    "verify_and_fix_crc",
]
