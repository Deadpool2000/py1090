import unittest

from py1090.net.protocols import (
    BeastStreamParser,
    encode_beast_frame,
    format_avr,
    format_sbs_msg,
    parse_avr_line,
)
from py1090.protocol.modes import decode_mode_s
from frame_builder import encode_df17_ident


class TestNetworkProtocols(unittest.TestCase):
    def test_avr_roundtrip(self) -> None:
        raw = encode_df17_ident("A48C12", "UAL482", "A3")
        line = format_avr(raw).decode("ascii")
        self.assertTrue(line.startswith("*"))
        parsed = parse_avr_line(line)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed[0], raw)
        self.assertFalse(parsed[1])

    def test_beast_escape_and_split_stream(self) -> None:
        # Force 0x1A bytes inside payload to exercise Beast escaping
        raw = bytes.fromhex("8D1A1A1A202CC3711A2CE0576098")
        encoded = encode_beast_frame(raw, rssi_dbfs=-18.0, mlat_ts_12mhz=0x1A001A123456)

        parser = BeastStreamParser()
        # Feed 1 byte at a time across stream boundaries
        frames = []
        for idx in range(len(encoded)):
            frames.extend(parser.feed(encoded[idx : idx + 1]))

        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].frame_type, 0x33)
        self.assertEqual(frames[0].payload, raw)
        self.assertEqual(frames[0].mlat_ts, 0x1A001A123456)

    def test_sbs_basestation_format(self) -> None:
        raw = encode_df17_ident("A48C12", "UAL482", "A3")
        msg = decode_mode_s(raw, timestamp=1700000000.5)
        assert msg is not None
        sbs = format_sbs_msg(msg).decode("ascii").strip()
        parts = sbs.split(",")
        self.assertEqual(parts[0], "MSG")
        self.assertEqual(parts[1], "1")
        self.assertEqual(parts[4], "A48C12")
        self.assertEqual(parts[10], "UAL482")


if __name__ == "__main__":
    unittest.main()
