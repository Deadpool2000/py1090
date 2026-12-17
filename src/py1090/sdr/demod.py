"""Mode-S (1090 MHz) and Mode-A/C IQ demodulator.

Supports UC8, SC16, and SC16Q11 IQ sample formats at 2.0 MSPS (0.5 us/sample)
and 2.4 MSPS, using a precomputed 65K magnitude LUT with optional
NumPy vectorization when NumPy is installed.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
import math
import struct
from typing import Literal

try:
    import numpy as np  # type: ignore

    _HAS_NUMPY = True
except ImportError:  # pragma: no cover
    np = None  # type: ignore
    _HAS_NUMPY = False


SampleFormat = Literal["UC8", "SC16", "SC16Q11"]

# Full-scale magnitude used in uint16 IQ scaling:
# I, Q in [-127.5, +127.5] -> max mag ~180.3 * 360 -> clamped to 65535
_MAX_MAG = 65535.0
_SCALE_UC8 = 360.0


def _build_uc8_lut() -> array:
    """Build 65536-entry uint16 magnitude lookup table indexed by (i << 8) | q."""
    lut = array("H", [0]) * 65536
    isqrt = math.sqrt
    for i in range(256):
        di = i - 127.5
        di2 = di * di
        base = i << 8
        for q in range(256):
            dq = q - 127.5
            mag = int(round(isqrt(di2 + dq * dq) * _SCALE_UC8))
            if mag > 65535:
                mag = 65535
            lut[base | q] = mag
    return lut


_UC8_LUT: array = _build_uc8_lut()
if _HAS_NUMPY:
    _UC8_LUT_NP = np.frombuffer(_UC8_LUT, dtype=np.uint16).reshape(256, 256)
else:
    _UC8_LUT_NP = None


@dataclass(slots=True)
class DemodFrame:
    """Raw demodulated Mode-S or Mode-A/C frame emitted by ModeSDemodulator."""

    raw_bytes: bytes
    rssi_dbfs: float
    timestamp_samples: int
    is_modeac: bool = False
    preamble_snr_db: float = 0.0


@dataclass(slots=True)
class DemodResult:
    frames: list[DemodFrame]
    samples_processed: int
    preambles_detected: int
    noise_floor_dbfs: float


def _is_long_df(first_byte: int) -> bool:
    df = (first_byte >> 3) & 0x1F
    return df >= 16


class ModeSDemodulator:
    """Demodulates Mode-S 56/112-bit PPM frames from raw IQ buffers."""

    # Carry over enough samples to span a 112-bit frame + 8us preamble (16 + 224 = 240 @ 2MSPS)
    CARRY_SAMPLES_2M = 256

    def __init__(
        self,
        sample_rate: int = 2_000_000,
        iformat: SampleFormat = "UC8",
        dcfilter: bool = False,
        modeac: bool = False,
    ) -> None:
        if sample_rate not in (2_000_000, 2_400_000):
            raise ValueError(f"Unsupported sample_rate={sample_rate}; use 2000000 or 2400000")
        self.sample_rate = sample_rate
        self.iformat: SampleFormat = iformat
        self.dcfilter = dcfilter
        self.modeac = modeac
        self._carry_mags: list[int] = []
        self._carry_bytes: bytes = b""
        self._total_samples = 0
        self._dc_i = 0.0
        self._dc_q = 0.0

    def reset(self) -> None:
        self._carry_mags.clear()
        self._carry_bytes = b""
        self._total_samples = 0
        self._dc_i = 0.0
        self._dc_q = 0.0

    def _bytes_to_magnitudes_2m(self, data: bytes) -> list[int]:
        """Convert raw IQ chunk to 2.0 MSPS uint16 magnitude values."""
        if self._carry_bytes:
            data = self._carry_bytes + data
            self._carry_bytes = b""

        bytes_per_pair = 2 if self.iformat == "UC8" else 4
        rem = len(data) % bytes_per_pair
        if rem:
            self._carry_bytes = data[-rem:]
            data = data[:-rem]

        if self.iformat == "UC8":
            n_pairs = len(data) // 2
            if n_pairs == 0:
                return []
            if self.dcfilter:
                return self._uc8_dcfilter_mags(data, n_pairs)
            if _HAS_NUMPY:
                arr = np.frombuffer(data, dtype=np.uint8, count=n_pairs * 2).reshape(n_pairs, 2)
                mags = _UC8_LUT_NP[arr[:, 0], arr[:, 1]]
                if self.sample_rate == 2_400_000:
                    mags = self._resample_24_to_20_np(mags)
                return mags.tolist()

            lut = _UC8_LUT
            mags_list = list(map(lut.__getitem__, struct.unpack_from(f">{n_pairs}H", data)))
            if self.sample_rate == 2_400_000:
                return self._resample_24_to_20_py(mags_list)
            return mags_list

        # SC16 or SC16Q11: signed 16-bit little-endian I, Q pairs
        n_pairs = len(data) // 4
        if n_pairs == 0:
            return []
        scale = (360.0 / 256.0) if self.iformat == "SC16" else (360.0 / 16.0)
        if _HAS_NUMPY:
            arr = np.frombuffer(data, dtype="<i2", count=n_pairs * 2).reshape(n_pairs, 2).astype(np.float32)
            mags = np.clip(np.hypot(arr[:, 0], arr[:, 1]) * scale, 0, 65535).astype(np.uint16)
            if self.sample_rate == 2_400_000:
                mags = self._resample_24_to_20_np(mags)
            return mags.tolist()

        mags_list = []
        unpack = struct.iter_unpack("<hh", data[: n_pairs * 4])
        isqrt = math.sqrt
        for iv, qv in unpack:
            m = int(round(isqrt(iv * iv + qv * qv) * scale))
            mags_list.append(65535 if m > 65535 else m)
        if self.sample_rate == 2_400_000:
            return self._resample_24_to_20_py(mags_list)
        return mags_list

    def _uc8_dcfilter_mags(self, data: bytes, n_pairs: int) -> list[int]:
        alpha = 0.9999
        dc_i = self._dc_i
        dc_q = self._dc_q
        mags: list[int] = []
        isqrt = math.sqrt
        for k in range(0, n_pairs * 2, 2):
            fi = data[k] - 127.5
            fq = data[k + 1] - 127.5
            dc_i = alpha * dc_i + (1.0 - alpha) * fi
            dc_q = alpha * dc_q + (1.0 - alpha) * fq
            ci = fi - dc_i
            cq = fq - dc_q
            m = int(round(isqrt(ci * ci + cq * cq) * _SCALE_UC8))
            mags.append(65535 if m > 65535 else m)
        self._dc_i = dc_i
        self._dc_q = dc_q
        if self.sample_rate == 2_400_000:
            return self._resample_24_to_20_py(mags)
        return mags

    @staticmethod
    def _resample_24_to_20_py(mags: list[int]) -> list[int]:
        """Linearly resample 2.4 MSPS magnitudes to 2.0 MSPS (ratio 6:5)."""
        n = len(mags)
        if n < 6:
            return mags
        out_len = (n * 5) // 6
        out: list[int] = [0] * out_len
        for j in range(out_len):
            pos = j * 1.2
            i0 = int(pos)
            frac = pos - i0
            i1 = i0 + 1 if i0 + 1 < n else i0
            out[j] = int(mags[i0] * (1.0 - frac) + mags[i1] * frac)
        return out

    @staticmethod
    def _resample_24_to_20_np(mags: "np.ndarray") -> "np.ndarray":
        n = len(mags)
        if n < 6:
            return mags
        out_len = (n * 5) // 6
        idx = np.arange(out_len, dtype=np.float32) * 1.2
        i0 = idx.astype(np.int32)
        frac = idx - i0
        i1 = np.minimum(i0 + 1, n - 1)
        return (mags[i0] * (1.0 - frac) + mags[i1] * frac).astype(np.uint16)

    def feed(self, iq_bytes: bytes) -> DemodResult:
        """Process an IQ byte buffer and return any demodulated frames."""
        new_mags = self._bytes_to_magnitudes_2m(iq_bytes)
        if not new_mags:
            return DemodResult(frames=[], samples_processed=0, preambles_detected=0, noise_floor_dbfs=-60.0)

        mags = self._carry_mags + new_mags
        n = len(mags)
        limit = n - self.CARRY_SAMPLES_2M
        if limit <= 0:
            self._carry_mags = mags
            return DemodResult(
                frames=[],
                samples_processed=len(new_mags),
                preambles_detected=0,
                noise_floor_dbfs=-60.0,
            )

        # Estimate noise floor from sampled magnitudes
        step = max(1, n // 256)
        sampled = sorted(mags[::step])
        noise_med = max(1, sampled[len(sampled) // 2])
        noise_floor_dbfs = 20.0 * math.log10(noise_med / _MAX_MAG)
        min_pulse = max(int(noise_med * 1.6), 400)

        frames: list[DemodFrame] = []
        preambles = 0
        j = 0
        while j < limit:
            m0 = mags[j]
            if m0 < min_pulse:
                j += 1
                continue

            # Mode-S 8 us preamble check at 2.0 MSPS:
            # High at +0, +2, +7, +9; Low at +1, +3, +4, +5, +6, +8, +10..15
            m2 = mags[j + 2]
            m7 = mags[j + 7]
            m9 = mags[j + 9]
            if m2 < min_pulse or m7 < min_pulse or m9 < min_pulse:
                j += 1
                continue

            m1 = mags[j + 1]
            m3 = mags[j + 3]
            m4 = mags[j + 4]
            m5 = mags[j + 5]
            m6 = mags[j + 6]
            m8 = mags[j + 8]

            if not (m0 > m1 and m2 > m1 and m2 > m3 and m7 > m6 and m7 > m8 and m9 > m8):
                j += 1
                continue

            high_avg = (m0 + m2 + m7 + m9) * 0.25
            # Quiet zone between pulses must stay significantly below preamble peak
            if (
                m4 >= high_avg * 0.55
                or m5 >= high_avg * 0.55
                or mags[j + 11] >= high_avg * 0.65
                or mags[j + 12] >= high_avg * 0.65
                or mags[j + 13] >= high_avg * 0.65
                or mags[j + 14] >= high_avg * 0.65
            ):
                j += 1
                continue

            # Check pulse amplitude consistency (within ~6 dB)
            high_min = min(m0, m2, m7, m9)
            high_max = max(m0, m2, m7, m9)
            if high_max > high_min * 2.8:
                j += 1
                continue

            preambles += 1

            # Decode first 8 bits (1 byte) to determine frame length (56 or 112 bits)
            base = j + 16
            first_byte = 0
            sig_sum = 0.0
            noise_sum = 0.0
            for b in range(8):
                a = mags[base + (b << 1)]
                c = mags[base + (b << 1) + 1]
                if a > c:
                    first_byte = (first_byte << 1) | 1
                    sig_sum += a
                    noise_sum += c
                else:
                    first_byte <<= 1
                    sig_sum += c
                    noise_sum += a

            n_bytes = 14 if _is_long_df(first_byte) else 7
            n_bits = n_bytes * 8
            raw = bytearray(n_bytes)
            raw[0] = first_byte

            for byte_idx in range(1, n_bytes):
                val = 0
                bit_offset = base + (byte_idx << 4)
                for b in range(8):
                    p = bit_offset + (b << 1)
                    a = mags[p]
                    c = mags[p + 1]
                    if a > c:
                        val = (val << 1) | 1
                        sig_sum += a
                        noise_sum += c
                    else:
                        val <<= 1
                        sig_sum += c
                        noise_sum += a
                raw[byte_idx] = val

            mean_sig = max(1.0, sig_sum / n_bits)
            mean_noise = max(1.0, noise_sum / n_bits)
            rssi_dbfs = 20.0 * math.log10(min(mean_sig, _MAX_MAG) / _MAX_MAG)
            snr_db = 20.0 * math.log10(mean_sig / mean_noise)

            frames.append(
                DemodFrame(
                    raw_bytes=bytes(raw),
                    rssi_dbfs=round(rssi_dbfs, 2),
                    timestamp_samples=self._total_samples + j,
                    is_modeac=False,
                    preamble_snr_db=round(snr_db, 2),
                )
            )
            # Advance past frame body to avoid re-triggering inside payload
            j += 16 + n_bits * 2

        if self.modeac:
            self._scan_modeac(mags, limit, min_pulse, frames)

        self._carry_mags = mags[limit:]
        self._total_samples += limit
        return DemodResult(
            frames=frames,
            samples_processed=len(new_mags),
            preambles_detected=preambles,
            noise_floor_dbfs=round(noise_floor_dbfs, 2),
        )

    def _scan_modeac(
        self,
        mags: list[int],
        limit: int,
        min_pulse: int,
        out_frames: list[DemodFrame],
    ) -> None:
        """Simple Mode A/C 20.3us framing pulse scanner (F1 at 0us, F2 at 20.3us ~41 samples)."""
        j = 0
        max_j = min(limit, len(mags) - 48)
        while j < max_j:
            f1 = mags[j]
            f2 = mags[j + 41]
            if f1 >= min_pulse * 1.5 and f2 >= min_pulse * 1.5 and abs(f1 - f2) < max(f1, f2) * 0.45:
                thresh = (f1 + f2) * 0.25
                # 12 information bits spaced by 1.45us (~2.9 samples) between F1 and F2
                code = 0
                for bit_idx in range(12):
                    pos = j + int(round((bit_idx + 1) * 2.9))
                    if pos < j + 40 and mags[pos] > thresh:
                        code |= 1 << (11 - bit_idx)
                if code != 0:
                    rssi_dbfs = 20.0 * math.log10(min((f1 + f2) * 0.5, _MAX_MAG) / _MAX_MAG)
                    out_frames.append(
                        DemodFrame(
                            raw_bytes=code.to_bytes(2, "big"),
                            rssi_dbfs=round(rssi_dbfs, 2),
                            timestamp_samples=self._total_samples + j,
                            is_modeac=True,
                        )
                    )
                    j += 45
                    continue
            j += 1
