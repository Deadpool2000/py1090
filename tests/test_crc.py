import unittest

from py1090.protocol.crc import append_crc24, crc24, verify_and_fix_crc


class TestCRC24(unittest.TestCase):
    # Real-world style 112-bit DF17 ADS-B frame (callsign KLM1023)
    VALID_DF17 = bytes.fromhex("8D4840D6202CC371C32CE0576098")

    def test_valid_df17_zero_remainder(self) -> None:
        self.assertEqual(crc24(self.VALID_DF17), 0)
        res = verify_and_fix_crc(self.VALID_DF17)
        self.assertTrue(res.valid)
        self.assertEqual(res.bits_fixed, 0)
        self.assertEqual(res.corrected_bytes, self.VALID_DF17)

    def test_single_bit_error_correction(self) -> None:
        for bit_pos in (5, 17, 45, 88, 111):
            corrupted = bytearray(self.VALID_DF17)
            corrupted[bit_pos >> 3] ^= 0x80 >> (bit_pos & 7)
            res = verify_and_fix_crc(bytes(corrupted), fix_one_bit=True)
            self.assertTrue(res.valid, f"failed to repair bit {bit_pos}")
            self.assertEqual(res.bits_fixed, 1)
            self.assertEqual(res.corrected_bytes, self.VALID_DF17)

    def test_two_bit_error_correction(self) -> None:
        corrupted = bytearray(self.VALID_DF17)
        corrupted[2] ^= 0x10
        corrupted[9] ^= 0x04
        res_off = verify_and_fix_crc(bytes(corrupted), fix_one_bit=True, fix_two_bits=False)
        self.assertFalse(res_off.valid)

        res_on = verify_and_fix_crc(bytes(corrupted), fix_one_bit=True, fix_two_bits=True)
        self.assertTrue(res_on.valid)
        self.assertEqual(res_on.bits_fixed, 2)
        self.assertEqual(res_on.corrected_bytes, self.VALID_DF17)

    def test_df11_iid_accepted(self) -> None:
        base = append_crc24(bytes.fromhex("5DA1B2C3"))
        with_iid = bytearray(base)
        with_iid[-1] ^= 27  # IID < 80
        res = verify_and_fix_crc(bytes(with_iid))
        self.assertTrue(res.valid)
        self.assertEqual(res.syndrome, 27)


if __name__ == "__main__":
    unittest.main()
