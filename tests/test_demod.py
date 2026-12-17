import random
import struct
import unittest

from py1090.protocol.modes import decode_mode_s
from py1090.sdr.demod import ModeSDemodulator
from frame_builder import (
    encode_df11_allcall,
    encode_df17_airborne_pos,
    encode_df17_ident,
    synthesize_uc8_iq_buffer,
)


class TestDemodulator(unittest.TestCase):
    def test_uc8_rf_demodulation_roundtrip(self) -> None:
        frames = [
            encode_df17_ident("AE1472", "RCH401", "A5"),
            encode_df17_airborne_pos("AE1472", 37.6213, -122.379, 28000, is_odd=False),
            encode_df11_allcall("A48C12"),
        ]
        iq = synthesize_uc8_iq_buffer(
            frames,
            total_samples=8000,
            noise_sigma=2.5,
            signal_amp=85.0,
            rng=random.Random(99),
        )

        # Feed in awkward small chunks to verify boundary carry-over buffer
        demod = ModeSDemodulator(sample_rate=2_000_000, iformat="UC8")
        decoded_hex: set[str] = set()
        chunk_size = 777  # unaligned odd size!
        for off in range(0, len(iq), chunk_size):
            res = demod.feed(iq[off : off + chunk_size])
            for df_frame in res.frames:
                msg = decode_mode_s(df_frame.raw_bytes, rssi_dbfs=df_frame.rssi_dbfs)
                if msg is not None:
                    decoded_hex.add(msg.hex_frame)

        # Flush trailing tail with zeros
        res_tail = demod.feed(bytes([128, 128] * 600))
        for df_frame in res_tail.frames:
            msg = decode_mode_s(df_frame.raw_bytes, rssi_dbfs=df_frame.rssi_dbfs)
            if msg is not None:
                decoded_hex.add(msg.hex_frame)

        for expected in frames:
            self.assertIn(expected.hex().upper(), decoded_hex)

    def test_sc16_format_decoding(self) -> None:
        f = encode_df17_ident("43C218", "NATO07", "A5")
        uc8 = synthesize_uc8_iq_buffer([f], total_samples=2000, noise_sigma=0.5, signal_amp=90.0)
        # Convert UC8 -> SC16 little-endian signed int16
        sc16 = bytearray()
        for b in uc8:
            val = int((b - 127.5) * 200)
            sc16.extend(struct.pack("<h", val))

        demod = ModeSDemodulator(sample_rate=2_000_000, iformat="SC16")
        res = demod.feed(bytes(sc16) + bytes(1200))
        found = [decode_mode_s(fr.raw_bytes) for fr in res.frames]
        callsigns = [m.callsign for m in found if m is not None]
        self.assertIn("NATO07", callsigns)


if __name__ == "__main__":
    unittest.main()
