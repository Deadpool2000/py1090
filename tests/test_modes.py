import unittest

from py1090.protocol.icao import lookup_icao_country, us_n_number_from_icao
from py1090.protocol.modes import decode_mode_s
from frame_builder import (
    encode_df5_squawk,
    encode_df11_allcall,
    encode_df17_airborne_pos,
    encode_df17_ident,
    encode_df17_status,
    encode_df17_target_state,
    encode_df17_velocity,
)


class TestModeSDecoder(unittest.TestCase):
    def test_known_df17_ident_frame(self) -> None:
        # KLM1023 (4840D6)
        raw = bytes.fromhex("8D4840D6202CC371C32CE0576098")
        msg = decode_mode_s(raw)
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertEqual(msg.df, 17)
        self.assertEqual(msg.icao, "4840D6")
        self.assertEqual(msg.type_code, 4)
        self.assertEqual(msg.callsign, "KLM1023")
        self.assertEqual(msg.category, "A0")

    def test_known_df17_airborne_velocity(self) -> None:
        raw = bytes.fromhex("8D485020994409940838175B284F")
        msg = decode_mode_s(raw)
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertEqual(msg.df, 17)
        self.assertEqual(msg.type_code, 19)
        self.assertAlmostEqual(msg.ground_speed_kt or 0, 159.2, delta=1.0)
        self.assertAlmostEqual(msg.track_deg or 0, 182.9, delta=0.5)
        self.assertEqual(msg.vertical_rate_fpm, -832)

    def test_roundtrip_all_simulated_frames(self) -> None:
        icao = "AE1472"
        f_ident = encode_df17_ident(icao, "RCH401", "A5")
        f_pos = encode_df17_airborne_pos(icao, 37.8, -122.1, 31000, is_odd=True)
        f_vel = encode_df17_velocity(icao, 465.0, 120.0, 1280)
        f_stat = encode_df17_status(icao, "7700", emergency_code=1)
        f_tgt = encode_df17_target_state(icao, 35000, qnh_hpa=1013.2)
        f_df11 = encode_df11_allcall(icao)
        f_df5 = encode_df5_squawk(icao, "4122")

        known = {icao}
        m_id = decode_mode_s(f_ident)
        self.assertEqual(m_id.callsign, "RCH401")
        self.assertEqual(m_id.category, "A5")

        m_pos = decode_mode_s(f_pos)
        self.assertEqual(m_pos.altitude_ft, 31000)
        self.assertTrue(m_pos.cpr_odd)

        m_vel = decode_mode_s(f_vel)
        self.assertAlmostEqual(m_vel.ground_speed_kt or 0, 465.0, delta=2.0)
        self.assertAlmostEqual(m_vel.track_deg or 0, 120.0, delta=1.0)
        self.assertAlmostEqual(m_vel.vertical_rate_fpm or 0, 1280, delta=64)

        m_stat = decode_mode_s(f_stat)
        self.assertEqual(m_stat.squawk, "7700")
        self.assertEqual(m_stat.emergency_state, "GENERAL")

        m_tgt = decode_mode_s(f_tgt)
        self.assertEqual(m_tgt.selected_alt_ft, 35008)  # 32-ft step quantization
        self.assertAlmostEqual(m_tgt.qnh_hpa or 0, 1013.2, delta=0.9)
        self.assertTrue(m_tgt.autopilot)

        m_df11 = decode_mode_s(f_df11)
        self.assertEqual(m_df11.icao, icao)

        m_df5 = decode_mode_s(f_df5, known_icaos=known)
        self.assertEqual(m_df5.squawk, "4122")

    def test_icao_country_and_n_number(self) -> None:
        country, iso, is_mil = lookup_icao_country("AE1472")
        self.assertIn("United States", country)
        self.assertEqual(iso, "US")
        self.assertTrue(is_mil)

        self.assertEqual(us_n_number_from_icao("A00001"), "N1")
        country_uk, iso_uk, _ = lookup_icao_country("40095D")
        self.assertEqual(country_uk, "United Kingdom")
        self.assertEqual(iso_uk, "GB")


if __name__ == "__main__":
    unittest.main()
