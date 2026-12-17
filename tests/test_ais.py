import math
import random
import unittest

from py1090.config import parse_config
from py1090.core.tracker import AircraftTracker
from py1090.protocol.ais import (
    AIVDMAssembler,
    ais_bits_to_wire_bytes,
    append_ais_crc16,
    decode_ais_bits,
    encode_ais_nmea,
    lookup_mmsi_country,
    verify_ais_hdlc_frame,
)
from py1090.protocol.modes import decode_mode_s
from py1090.sdr.ais_demod import DualChannelAISDemodulator

from frame_builder import encode_df17_airborne_pos, encode_df17_ident


def _append_bits(buf: list[int], val: int, length: int, signed: bool = False) -> None:
    if signed and val < 0:
        val = (1 << length) + val
    for s in range(length - 1, -1, -1):
        buf.append((val >> s) & 1)


def _append_text(buf: list[int], text: str, n_chars: int) -> None:
    padded = text.upper().ljust(n_chars, "@")[:n_chars]
    for ch in padded:
        o = ord(ch)
        code = (o - 64) if o >= 64 else o
        _append_bits(buf, code & 0x3F, 6)


def _build_ais_msg1(
    mmsi: int,
    lat: float,
    lon: float,
    sog_kt: float,
    cog_deg: float,
    hdg_deg: int,
    nav_status: int = 0,
) -> list[int]:
    bits: list[int] = []
    _append_bits(bits, 1, 6)               # Msg type 1
    _append_bits(bits, 0, 2)               # Repeat
    _append_bits(bits, mmsi, 30)           # MMSI
    _append_bits(bits, nav_status, 4)      # Nav status
    _append_bits(bits, 0, 8, signed=True)  # ROT
    _append_bits(bits, int(round(sog_kt * 10)), 10)
    _append_bits(bits, 1, 1)               # Accuracy
    _append_bits(bits, int(round(lon * 600000.0)), 28, signed=True)
    _append_bits(bits, int(round(lat * 600000.0)), 27, signed=True)
    _append_bits(bits, int(round(cog_deg * 10)), 12)
    _append_bits(bits, hdg_deg, 9)
    _append_bits(bits, 15, 6)              # UTC sec
    _append_bits(bits, 0, 19)              # Maneuver + spare + RAIM + radio
    return bits


def _synthesize_ais_gmsk_uc8(
    frames_with_channels: list[tuple[list[int], str]],
    sample_rate: int = 288_000,
    noise_sigma: float = 2.5,
    signal_amp: float = 80.0,
) -> bytes:
    """Synthesize a real 288 kSPS dual-channel (Ch A -25kHz, Ch B +25kHz) GMSK UC8 buffer."""
    rng = random.Random(162)
    sps = sample_rate // 9600  # 30 samples/bit
    gap = 40 * sps
    chunks: list[tuple[int, float, list[int]]] = []
    total_samples = 400

    for payload_bits, ch in frames_with_channels:
        wire_payload = ais_bits_to_wire_bytes(payload_bits)
        wire_frame = append_ais_crc16(wire_payload)

        # Convert wire bytes (LSB-first) to bit stream + HDLC bit-stuffing
        raw_bits: list[int] = []
        for b in wire_frame:
            for s in range(8):
                raw_bits.append((b >> s) & 1)

        stuffed: list[int] = []
        ones = 0
        for b in raw_bits:
            stuffed.append(b)
            if b == 1:
                ones += 1
                if ones == 5:
                    stuffed.append(0)
                    ones = 0
            else:
                ones = 0

        flag = [0, 1, 1, 1, 1, 1, 1, 0]
        preamble = [0, 1] * 12
        tx_bits = preamble + flag + stuffed + flag + [0, 1, 0, 1]

        # NRZI encode: 1 -> hold, 0 -> toggle
        nrzi: list[int] = []
        level = 1
        for b in tx_bits:
            if b == 0:
                level = -level
            nrzi.append(level)

        freq_off = -25_000.0 if ch.upper() == "A" else +25_000.0
        chunks.append((total_samples, freq_off, nrzi))
        total_samples += len(nrzi) * sps + gap

    total_samples += 400
    i_buf = [127.5 + rng.gauss(0.0, noise_sigma) for _ in range(total_samples)]
    q_buf = [127.5 + rng.gauss(0.0, noise_sigma) for _ in range(total_samples)]

    dev_hz = 2400.0  # GMSK h=0.5 @ 9600 bps -> +/-2400 Hz
    for start_idx, f_off, nrzi in chunks:
        phase = rng.uniform(0.0, 2.0 * math.pi)
        pos = start_idx
        for sym in nrzi:
            inst_freq = f_off + sym * dev_hz
            dphi = 2.0 * math.pi * inst_freq / sample_rate
            for _ in range(sps):
                phase += dphi
                i_buf[pos] += signal_amp * math.cos(phase)
                q_buf[pos] += signal_amp * math.sin(phase)
                pos += 1

    out = bytearray(total_samples * 2)
    for k in range(total_samples):
        iv = int(round(i_buf[k]))
        qv = int(round(q_buf[k]))
        out[k * 2] = 0 if iv < 0 else (255 if iv > 255 else iv)
        out[k * 2 + 1] = 0 if qv < 0 else (255 if qv > 255 else qv)
    return bytes(out)


class TestAISAndMultiMode(unittest.TestCase):
    def test_ais_crc16_and_msg1_decode(self) -> None:
        bits = _build_ais_msg1(419001234, 18.9388, 72.8354, 14.2, 215.5, 214, nav_status=0)
        wire = append_ais_crc16(ais_bits_to_wire_bytes(bits))
        self.assertTrue(verify_ais_hdlc_frame(wire))

        msg = decode_ais_bits(bits, channel="A")
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertEqual(msg.mmsi, "419001234")
        self.assertAlmostEqual(msg.lat or 0, 18.9388, places=3)
        self.assertAlmostEqual(msg.lon or 0, 72.8354, places=3)
        self.assertAlmostEqual(msg.speed_kt or 0, 14.2, places=1)
        self.assertAlmostEqual(msg.course_deg or 0, 215.5, places=1)
        self.assertEqual(lookup_mmsi_country(msg.mmsi), ("India", "IN"))

    def test_ais_msg5_static_and_nmea_multipart(self) -> None:
        # Build Msg 5 static data
        bits: list[int] = []
        _append_bits(bits, 5, 6)
        _append_bits(bits, 0, 2)
        _append_bits(bits, 419001234, 30)
        _append_bits(bits, 0, 2)          # AIS version
        _append_bits(bits, 9345678, 30)   # IMO
        _append_text(bits, "VTXY1", 7)    # Callsign
        _append_text(bits, "INS VIKRANT", 20)
        _append_bits(bits, 35, 8)         # Military ops
        _append_bits(bits, 140, 9)        # A
        _append_bits(bits, 122, 9)        # B -> length 262m
        _append_bits(bits, 30, 6)         # C
        _append_bits(bits, 30, 6)         # D -> beam 60m
        _append_bits(bits, 1, 4)          # EPFD
        _append_bits(bits, 0, 20)         # ETA
        _append_bits(bits, 85, 8)         # Draught 8.5m
        _append_text(bits, "MUMBAI", 20)
        _append_bits(bits, 0, 2)

        msg = decode_ais_bits(bits, channel="B")
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertEqual(msg.name, "INS VIKRANT")
        self.assertEqual(msg.callsign, "VTXY1")
        self.assertEqual(msg.imo, 9345678)
        self.assertTrue(msg.is_military)
        self.assertEqual(msg.length_m, 262)
        self.assertEqual(msg.beam_m, 60)
        self.assertEqual(msg.draught_m, 8.5)
        self.assertEqual(msg.destination, "MUMBAI")

        # Verify NMEA single-part encode/parse roundtrip
        nmea = encode_ais_nmea(bits, channel="B")
        asm = AIVDMAssembler()
        parsed = asm.feed_line(nmea)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.name, "INS VIKRANT")

        # Verify multi-part !AIVDM reassembly (real-world split Msg 5)
        l1 = "!AIVDM,2,1,3,B,55P5TL01VIaAL@7WKO@mBplU@<PDhh000000001S;AJ::4A80?4i@E53,0*3E"
        l2 = "!AIVDM,2,2,3,B,1@0000000000000,2*55"
        self.assertIsNone(asm.feed_line(l1))
        m2 = asm.feed_line(l2)
        self.assertIsNotNone(m2)
        assert m2 is not None
        self.assertEqual(m2.msg_type, 5)
        self.assertEqual(m2.mmsi, "369190000")

    def test_dual_channel_gmsk_rf_demodulation(self) -> None:
        bits_a = _build_ais_msg1(419111222, 18.9500, 72.8100, 12.4, 180.0, 181)
        bits_b = _build_ais_msg1(366999888, 19.0100, 72.7800, 8.7, 45.0, 44)
        iq = _synthesize_ais_gmsk_uc8([(bits_a, "A"), (bits_b, "B")])

        demod = DualChannelAISDemodulator(sample_rate=288_000)
        decoded: list = []
        chunk_size = 4096
        for off in range(0, len(iq), chunk_size):
            res = demod.feed(iq[off : off + chunk_size])
            decoded.extend(res.messages)

        mmsis = {m.mmsi: m for m in decoded}
        self.assertIn("419111222", mmsis)
        self.assertIn("366999888", mmsis)
        self.assertEqual(mmsis["419111222"].channel, "A")
        self.assertEqual(mmsis["366999888"].channel, "B")
        self.assertAlmostEqual(mmsis["419111222"].lat or 0, 18.95, places=3)
        self.assertAlmostEqual(mmsis["366999888"].lon or 0, 72.78, places=3)

    def test_tracker_combined_air_and_sea_modes(self) -> None:
        cfg_sea = parse_config(["--mode", "ship"])
        self.assertEqual(cfg_sea.mode, "sea")
        cfg_both = parse_config(["--mode", "both", "--hop-sec", "4.0"])
        self.assertEqual(cfg_both.mode, "both")
        self.assertEqual(cfg_both.hop_sec, 4.0)

        tracker = AircraftTracker(site_lat=None, site_lon=None)
        # Add 1 flight and 1 ship
        for f in (
            encode_df17_ident("800C88", "AIC8ZC", "A3"),
            encode_df17_airborne_pos("800C88", 19.0896, 72.8656, 20000, False),
            encode_df17_airborne_pos("800C88", 19.0896, 72.8656, 20000, True),
        ):
            m = decode_mode_s(f)
            assert m is not None
            tracker.update(m)

        ship_msg = decode_ais_bits(
            _build_ais_msg1(419111222, 18.9388, 72.8354, 11.2, 270.0, 270),
            channel="A",
        )
        assert ship_msg is not None
        tracker.update_ais(ship_msg)

        snap = tracker.tactical_snapshot(mode="both")
        self.assertEqual(snap["mode"], "both")
        self.assertEqual(len(snap["aircraft"]), 1)
        self.assertEqual(len(snap["vessels"]), 1)
        self.assertEqual(snap["vessels"][0]["entity_type"], "vessel")
        self.assertEqual(snap["stats"]["ais_messages"], 1)

    def test_terminal_tui_live_mode_key_switching(self) -> None:
        from py1090.tui.terminal import TacticalTerminalUI

        cfg = parse_config(["--interactive"])
        tracker = AircraftTracker()
        switched: list[str] = []
        quit_called: list[bool] = []

        def _on_mode(m: str) -> str:
            cfg.mode = m
            switched.append(m)
            return m

        tui = TacticalTerminalUI(
            cfg,
            tracker,
            source_desc="TEST",
            on_set_mode=_on_mode,
            get_source_desc=lambda: f"{cfg.mode.upper()}: TEST",
            on_quit=lambda: quit_called.append(True),
        )
        self.assertTrue(tui.handle_key("2"))
        self.assertEqual(cfg.mode, "sea")
        self.assertTrue(tui.handle_key("3"))
        self.assertEqual(cfg.mode, "both")
        self.assertTrue(tui.handle_key("a"))
        self.assertEqual(cfg.mode, "air")
        self.assertTrue(tui.handle_key("t"))
        self.assertEqual(cfg.tui_mode, "classic")
        tui.render()
        self.assertTrue(tui.handle_key("q"))
        self.assertEqual(switched, ["sea", "both", "air"])
        self.assertEqual(quit_called, [True])


if __name__ == "__main__":
    unittest.main()
