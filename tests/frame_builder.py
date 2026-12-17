"""Test helper for constructing valid Mode-S frames and UC8 IQ test buffers."""

from __future__ import annotations

import math
import random

from py1090.protocol.cpr import cpr_encode
from py1090.protocol.crc import append_crc24
from py1090.protocol.modes import encode_callsign, encode_id13_squawk


def encode_df17_ident(icao_hex: str, callsign: str, category: str = "A3") -> bytes:
    icao = int(icao_hex.lstrip("~"), 16)
    cat_set = category[0].upper() if category else "A"
    tc = {"D": 1, "C": 2, "B": 3, "A": 4}.get(cat_set, 4)
    ec = int(category[1]) if len(category) > 1 and category[1].isdigit() else 0

    payload = bytearray(11)
    payload[0] = (17 << 3) | 5
    payload[1:4] = icao.to_bytes(3, "big")
    payload[4] = (tc << 3) | (ec & 0x07)
    payload[5:11] = encode_callsign(callsign)
    return append_crc24(bytes(payload))


def encode_df17_airborne_pos(
    icao_hex: str,
    lat: float,
    lon: float,
    altitude_ft: int,
    is_odd: bool,
    tc: int = 11,
) -> bytes:
    icao = int(icao_hex.lstrip("~"), 16)
    n = max(0, min(0x7FF, int(round((altitude_ft + 1000) / 25.0))))
    alt12 = ((n & 0x7F0) << 1) | 0x10 | (n & 0x0F)
    cpr_lat, cpr_lon = cpr_encode(lat, lon, is_odd=is_odd, is_surface=False)

    payload = bytearray(11)
    payload[0] = (17 << 3) | 5
    payload[1:4] = icao.to_bytes(3, "big")
    payload[4] = (tc << 3) | 0x00
    payload[5] = (alt12 >> 4) & 0xFF
    payload[6] = ((alt12 & 0x0F) << 4) | (0 << 3) | ((1 if is_odd else 0) << 2) | ((cpr_lat >> 15) & 0x03)
    payload[7] = (cpr_lat >> 7) & 0xFF
    payload[8] = ((cpr_lat & 0x7F) << 1) | ((cpr_lon >> 16) & 0x01)
    payload[9] = (cpr_lon >> 8) & 0xFF
    payload[10] = cpr_lon & 0xFF
    return append_crc24(bytes(payload))


def encode_df17_velocity(
    icao_hex: str,
    speed_kt: float,
    track_deg: float,
    vertical_rate_fpm: int = 0,
    supersonic: bool = False,
) -> bytes:
    icao = int(icao_hex.lstrip("~"), 16)
    st = 2 if (supersonic or speed_kt > 900) else 1
    scale = 4.0 if st == 2 else 1.0

    rad = math.radians(track_deg)
    vx = speed_kt * math.sin(rad)
    vy = speed_kt * math.cos(rad)

    dew = 1 if vx < 0 else 0
    vew_raw = max(1, min(1023, int(round(abs(vx) / scale)) + 1))
    dns = 1 if vy < 0 else 0
    vns_raw = max(1, min(1023, int(round(abs(vy) / scale)) + 1))

    s_vr = 1 if vertical_rate_fpm < 0 else 0
    vr_raw = max(1, min(511, int(round(abs(vertical_rate_fpm) / 64.0)) + 1))

    payload = bytearray(11)
    payload[0] = (17 << 3) | 5
    payload[1:4] = icao.to_bytes(3, "big")
    payload[4] = (19 << 3) | st
    payload[5] = (0 << 7) | (0 << 6) | (2 << 3) | (dew << 2) | ((vew_raw >> 8) & 0x03)
    payload[6] = vew_raw & 0xFF
    payload[7] = (dns << 7) | ((vns_raw >> 3) & 0x7F)
    payload[8] = ((vns_raw & 0x07) << 5) | (1 << 4) | (s_vr << 3) | ((vr_raw >> 6) & 0x07)
    payload[9] = (vr_raw & 0x3F) << 2
    payload[10] = 0
    return append_crc24(bytes(payload))


def encode_df17_status(icao_hex: str, squawk: str, emergency_code: int = 0) -> bytes:
    icao = int(icao_hex.lstrip("~"), 16)
    id13 = encode_id13_squawk(squawk)
    payload = bytearray(11)
    payload[0] = (17 << 3) | 5
    payload[1:4] = icao.to_bytes(3, "big")
    payload[4] = (28 << 3) | 1
    payload[5] = ((emergency_code & 0x07) << 5) | ((id13 >> 8) & 0x1F)
    payload[6] = id13 & 0xFF
    return append_crc24(bytes(payload))


def encode_df17_target_state(
    icao_hex: str,
    selected_alt_ft: int,
    qnh_hpa: float = 1013.2,
    autopilot: bool = True,
    alt_hold: bool = True,
) -> bytes:
    icao = int(icao_hex.lstrip("~"), 16)
    alt_raw = max(1, min(2047, int(round(selected_alt_ft / 32.0)) + 1))
    qnh_raw = max(1, min(511, int(round((qnh_hpa - 800.0) / 0.8)) + 1))

    payload = bytearray(11)
    payload[0] = (17 << 3) | 5
    payload[1:4] = icao.to_bytes(3, "big")
    payload[4] = (29 << 3) | (1 << 1)
    payload[5] = (alt_raw >> 4) & 0x7F
    payload[6] = ((alt_raw & 0x0F) << 4) | ((qnh_raw >> 5) & 0x0F)
    payload[7] = (qnh_raw & 0x1F) << 3
    payload[8] = 0x01
    payload[9] = ((1 if autopilot else 0) << 7) | ((1 if alt_hold else 0) << 5) | (1 << 2)
    return append_crc24(bytes(payload))


def encode_df11_allcall(icao_hex: str) -> bytes:
    icao = int(icao_hex.lstrip("~"), 16)
    payload = bytearray(4)
    payload[0] = (11 << 3) | 5
    payload[1:4] = icao.to_bytes(3, "big")
    return append_crc24(bytes(payload))


def encode_df5_squawk(icao_hex: str, squawk: str) -> bytes:
    icao = int(icao_hex.lstrip("~"), 16)
    id13 = encode_id13_squawk(squawk)
    payload = bytearray(4)
    payload[0] = (5 << 3) | 0
    payload[1] = 0
    payload[2] = (id13 >> 8) & 0x1F
    payload[3] = id13 & 0xFF
    with_crc = bytearray(append_crc24(bytes(payload)))
    icao_bytes = icao.to_bytes(3, "big")
    for i in range(3):
        with_crc[4 + i] ^= icao_bytes[i]
    return bytes(with_crc)


def synthesize_uc8_iq_buffer(
    frames: list[bytes],
    sample_rate: int = 2_000_000,
    total_samples: int = 20_000,
    noise_sigma: float = 3.5,
    signal_amp: float = 78.0,
    rng: random.Random | None = None,
) -> bytes:
    if sample_rate != 2_000_000:
        raise ValueError("synthesize_uc8_iq_buffer produces 2.0 MSPS UC8 waveforms")

    r = rng or random.Random()
    n_samples = max(total_samples, len(frames) * 400 + 500)
    i_buf = [127.5 + r.gauss(0.0, noise_sigma) for _ in range(n_samples)]
    q_buf = [127.5 + r.gauss(0.0, noise_sigma) for _ in range(n_samples)]

    spacing = max(280, (n_samples - 350) // max(1, len(frames)))
    cursor = 64

    for frame in frames:
        if cursor + 260 >= n_samples:
            break
        phase = r.uniform(0.0, 2.0 * math.pi)
        amp = signal_amp * r.uniform(0.75, 1.05)
        ci = amp * math.cos(phase)
        cq = amp * math.sin(phase)

        for pulse_idx in (0, 2, 7, 9):
            p = cursor + pulse_idx
            i_buf[p] += ci
            q_buf[p] += cq

        bit_pos = cursor + 16
        for byte in frame:
            for b in range(7, -1, -1):
                bit = (byte >> b) & 1
                p = bit_pos if bit == 1 else (bit_pos + 1)
                i_buf[p] += ci
                q_buf[p] += cq
                bit_pos += 2

        cursor += spacing

    out = bytearray(n_samples * 2)
    for idx in range(n_samples):
        iv = int(round(i_buf[idx]))
        qv = int(round(q_buf[idx]))
        out[idx * 2] = 0 if iv < 0 else (255 if iv > 255 else iv)
        out[idx * 2 + 1] = 0 if qv < 0 else (255 if qv > 255 else qv)
    return bytes(out)
