"""Dual-channel AIS (161.975 MHz + 162.025 MHz) GMSK IQ demodulator.

Expects UC8 IQ centered at 162.000 MHz at 288,000 SPS (30x 9600 bps) or 960,000 SPS.
Channelizes -25 kHz (Channel A) and +25 kHz (Channel B), decimates to 48,000 Hz
(5 samples/symbol), runs FM quadrature discrimination, 5-phase symbol slicing,
NRZI decoding, HDLC bit-unstuffing, and CRC-16-CCITT (X.25) verification.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct

from ..protocol.ais import (
    DecodedAISMessage,
    decode_ais_bits,
    verify_ais_hdlc_frame,
    wire_bytes_to_ais_bits,
)

try:
    import numpy as np  # type: ignore

    _HAS_NUMPY = True
except ImportError:  # pragma: no cover
    np = None  # type: ignore
    _HAS_NUMPY = False


# Precompute 288-sample complex oscillator for +/-25 kHz at 288,000 SPS
_OSC_PERIOD = 288
_COS_288 = tuple(math.cos(2.0 * math.pi * 25.0 * n / 288.0) for n in range(_OSC_PERIOD))
_SIN_288 = tuple(math.sin(2.0 * math.pi * 25.0 * n / 288.0) for n in range(_OSC_PERIOD))

# Full-scale UC8 magnitude reference for dBFS estimation
_MAX_AMP = 180.3


@dataclass(slots=True)
class AISDemodResult:
    messages: list[DecodedAISMessage]
    samples_processed: int
    noise_floor_dbfs: float


class _HDLCPhaseDecoder:
    """Tracks NRZI + HDLC flag/bit-unstuffing state for one of 5 symbol phases."""

    def __init__(self, channel: str) -> None:
        self.channel = channel
        self.prev_sign = 1
        self.shift_reg = 0
        self.in_frame = False
        self.ones_count = 0
        self.bit_acc = 0
        self.bit_pos = 0
        self.frame_bytes = bytearray()

    def feed_sample(
        self,
        dphi: float,
        amp: float,
        out_frames: list[tuple[bytes, float]],
    ) -> None:
        sign = 1 if dphi >= 0.0 else -1
        # NRZI: no transition -> 1, transition -> 0
        bit = 1 if sign == self.prev_sign else 0
        self.prev_sign = sign

        # Always watch 8-bit shift register for 0x7E (01111110) HDLC flag
        self.shift_reg = ((self.shift_reg << 1) | bit) & 0xFF
        if self.shift_reg == 0x7E:
            # 7 bits of the closing 0x7E flag sit in bit_acc when the 8th bit completes it
            if self.in_frame and len(self.frame_bytes) >= 7 and self.bit_pos == 7:
                out_frames.append((bytes(self.frame_bytes), amp))
            # Start new frame (back-to-back flags allowed)
            self.in_frame = True
            self.ones_count = 0
            self.bit_acc = 0
            self.bit_pos = 0
            self.frame_bytes.clear()
            return

        if not self.in_frame:
            return

        if bit == 1:
            self.ones_count += 1
            if self.ones_count >= 7:
                # HDLC abort
                self.in_frame = False
                self.frame_bytes.clear()
                return
        else:
            if self.ones_count == 5:
                # Stuffed zero bit: discard
                self.ones_count = 0
                return
            self.ones_count = 0

        self.bit_acc |= (bit << self.bit_pos)
        self.bit_pos += 1
        if self.bit_pos == 8:
            self.frame_bytes.append(self.bit_acc)
            self.bit_acc = 0
            self.bit_pos = 0
            if len(self.frame_bytes) > 128:
                # Overlength noise frame
                self.in_frame = False
                self.frame_bytes.clear()


class _SingleChannelAIS:
    """Frequency-shift + LPF decimation + quadrature FM + 5-phase HDLC decoder."""

    def __init__(self, channel: str, freq_sign: int) -> None:
        self.channel = channel
        self.freq_sign = freq_sign  # +1 shifts -25kHz to DC (Ch A), -1 shifts +25kHz to DC (Ch B)
        self._osc_idx = 0
        self._prev_re = 1.0
        self._prev_im = 0.0
        self._decim_step = 0
        self._phases = [_HDLCPhaseDecoder(channel) for _ in range(5)]

    def process_decimated_iq(
        self,
        re_list: list[float],
        im_list: list[float],
    ) -> list[DecodedAISMessage]:
        """Process 48,000 Hz decimated complex samples and return CRC-verified AIS messages."""
        found: list[DecodedAISMessage] = []
        seen_payloads: set[bytes] = set()
        raw_hits: list[tuple[bytes, float]] = []

        prev_re = self._prev_re
        prev_im = self._prev_im
        atan2 = math.atan2
        hypot = math.hypot
        phases = self._phases
        step = self._decim_step

        for k in range(len(re_list)):
            re = re_list[k]
            im = im_list[k]
            # Quadrature discriminator: angle(z[k] * conj(z[k-1]))
            dot = re * prev_re + im * prev_im
            cross = im * prev_re - re * prev_im
            dphi = atan2(cross, dot)
            amp = hypot(re, im)
            prev_re = re
            prev_im = im

            phases[step].feed_sample(dphi, amp, raw_hits)
            step += 1
            if step == 5:
                step = 0

        self._prev_re = prev_re
        self._prev_im = prev_im
        self._decim_step = step

        for wire_frame, amp in raw_hits:
            if wire_frame in seen_payloads:
                continue
            if not verify_ais_hdlc_frame(wire_frame):
                continue
            seen_payloads.add(wire_frame)
            payload = wire_frame[:-2]
            bits = wire_bytes_to_ais_bits(payload)
            rssi = 20.0 * math.log10(max(1e-3, min(amp, _MAX_AMP)) / _MAX_AMP)
            msg = decode_ais_bits(bits, channel=self.channel, rssi_dbfs=round(rssi, 1))
            if msg is not None:
                found.append(msg)

        return found


class DualChannelAISDemodulator:
    """Simultaneously demodulates AIS Channel A (161.975 MHz) & B (162.025 MHz) from UC8 IQ."""

    def __init__(self, sample_rate: int = 288_000) -> None:
        if sample_rate not in (288_000, 960_000):
            raise ValueError(f"Unsupported AIS sample_rate={sample_rate}; use 288000 or 960000")
        self.sample_rate = sample_rate
        self.decim_factor = 6 if sample_rate == 288_000 else 20
        self._carry_bytes = b""
        self._osc_idx = 0
        self._ch_a = _SingleChannelAIS("A", +1)
        self._ch_b = _SingleChannelAIS("B", -1)

    def reset(self) -> None:
        self._carry_bytes = b""
        self._osc_idx = 0
        self._ch_a = _SingleChannelAIS("A", +1)
        self._ch_b = _SingleChannelAIS("B", -1)

    def feed(self, iq_bytes: bytes) -> AISDemodResult:
        if self._carry_bytes:
            iq_bytes = self._carry_bytes + iq_bytes
            self._carry_bytes = b""

        block_bytes = self.decim_factor * 2
        rem = len(iq_bytes) % block_bytes
        if rem:
            self._carry_bytes = iq_bytes[-rem:]
            iq_bytes = iq_bytes[:-rem]

        n_samples = len(iq_bytes) // 2
        if n_samples < self.decim_factor:
            return AISDemodResult(messages=[], samples_processed=0, noise_floor_dbfs=-55.0)

        if _HAS_NUMPY:
            return self._feed_numpy(iq_bytes, n_samples)
        return self._feed_python(iq_bytes, n_samples)

    def _feed_numpy(self, iq_bytes: bytes, n_samples: int) -> AISDemodResult:
        arr = np.frombuffer(iq_bytes, dtype=np.uint8, count=n_samples * 2).astype(np.float32) - 127.5
        iq = arr[0::2] + 1j * arr[1::2]
        n_idx = (np.arange(n_samples, dtype=np.float64) + self._osc_idx)
        self._osc_idx = (self._osc_idx + n_samples) % _OSC_PERIOD

        shift = 2.0 * math.pi * 25_000.0 / self.sample_rate
        osc_pos = np.exp(1j * shift * n_idx)
        osc_neg = np.conj(osc_pos)

        n_blocks = n_samples // self.decim_factor
        trim = n_blocks * self.decim_factor
        za = (iq[:trim] * osc_pos[:trim]).reshape(n_blocks, self.decim_factor).mean(axis=1)
        zb = (iq[:trim] * osc_neg[:trim]).reshape(n_blocks, self.decim_factor).mean(axis=1)

        noise_amp = float(np.median(np.abs(iq[:: max(1, n_samples // 256)])))
        noise_dbfs = round(20.0 * math.log10(max(1e-3, noise_amp) / _MAX_AMP), 2)

        msgs = self._ch_a.process_decimated_iq(za.real.tolist(), za.imag.tolist())
        msgs.extend(self._ch_b.process_decimated_iq(zb.real.tolist(), zb.imag.tolist()))
        return AISDemodResult(messages=msgs, samples_processed=n_samples, noise_floor_dbfs=noise_dbfs)

    def _feed_python(self, iq_bytes: bytes, n_samples: int) -> AISDemodResult:
        decim = self.decim_factor
        n_blocks = n_samples // decim
        raw_vals = struct.unpack_from(f"{n_samples * 2}B", iq_bytes)

        re_a: list[float] = [0.0] * n_blocks
        im_a: list[float] = [0.0] * n_blocks
        re_b: list[float] = [0.0] * n_blocks
        im_b: list[float] = [0.0] * n_blocks

        cos_tbl = _COS_288
        sin_tbl = _SIN_288
        osc_idx = self._osc_idx
        inv_d = 1.0 / decim

        if self.sample_rate == 288_000:
            p = 0
            for blk in range(n_blocks):
                s_ra = 0.0
                s_ia = 0.0
                s_rb = 0.0
                s_ib = 0.0
                for _ in range(6):
                    iv = raw_vals[p] - 127.5
                    qv = raw_vals[p + 1] - 127.5
                    p += 2
                    c = cos_tbl[osc_idx]
                    s = sin_tbl[osc_idx]
                    osc_idx += 1
                    if osc_idx == 288:
                        osc_idx = 0
                    # Ch A (+25kHz shift): (iv + j*qv)*(c + j*s)
                    s_ra += iv * c - qv * s
                    s_ia += iv * s + qv * c
                    # Ch B (-25kHz shift): (iv + j*qv)*(c - j*s)
                    s_rb += iv * c + qv * s
                    s_ib += qv * c - iv * s
                re_a[blk] = s_ra * inv_d
                im_a[blk] = s_ia * inv_d
                re_b[blk] = s_rb * inv_d
                im_b[blk] = s_ib * inv_d
        else:
            # 960,000 SPS fallback
            step = 2.0 * math.pi * 25_000.0 / 960_000.0
            p = 0
            for blk in range(n_blocks):
                s_ra = 0.0
                s_ia = 0.0
                s_rb = 0.0
                s_ib = 0.0
                for _ in range(decim):
                    iv = raw_vals[p] - 127.5
                    qv = raw_vals[p + 1] - 127.5
                    p += 2
                    ang = step * osc_idx
                    osc_idx += 1
                    c = math.cos(ang)
                    s = math.sin(ang)
                    s_ra += iv * c - qv * s
                    s_ia += iv * s + qv * c
                    s_rb += iv * c + qv * s
                    s_ib += qv * c - iv * s
                re_a[blk] = s_ra * inv_d
                im_a[blk] = s_ia * inv_d
                re_b[blk] = s_rb * inv_d
                im_b[blk] = s_ib * inv_d
            osc_idx %= 960_000

        self._osc_idx = osc_idx

        # Quick noise floor estimate
        stride = max(2, (n_samples // 128) * 2)
        mags = sorted(
            math.hypot(raw_vals[k] - 127.5, raw_vals[k + 1] - 127.5)
            for k in range(0, n_samples * 2, stride)
        )
        noise_med = mags[len(mags) // 2] if mags else 1.0
        noise_dbfs = round(20.0 * math.log10(max(1e-3, noise_med) / _MAX_AMP), 2)

        msgs = self._ch_a.process_decimated_iq(re_a, im_a)
        msgs.extend(self._ch_b.process_decimated_iq(re_b, im_b))
        return AISDemodResult(messages=msgs, samples_processed=n_samples, noise_floor_dbfs=noise_dbfs)
