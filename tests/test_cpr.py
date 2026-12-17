import unittest

from py1090.protocol.cpr import (
    bearing_deg,
    cpr_decode_global,
    cpr_decode_local,
    cpr_encode,
    cpr_nl,
    haversine_nm,
)


class TestCPR(unittest.TestCase):
    def test_cpr_nl_monotonic_bounds(self) -> None:
        self.assertEqual(cpr_nl(0.0), 59)
        self.assertEqual(cpr_nl(87.0), 1)
        self.assertGreater(cpr_nl(37.6), cpr_nl(60.0))

    def test_global_roundtrip_multiple_hemispheres(self) -> None:
        coords = [
            (37.6213, -122.3790),
            (51.4700, -0.4543),
            (-33.9461, 151.1772),
            (35.5494, 139.7798),
        ]
        for lat, lon in coords:
            even_lat, even_lon = cpr_encode(lat, lon, is_odd=False)
            odd_lat, odd_lon = cpr_encode(lat, lon, is_odd=True)
            decoded = cpr_decode_global(
                even_lat, even_lon, odd_lat, odd_lon, odd_most_recent=True
            )
            self.assertIsNotNone(decoded)
            assert decoded is not None
            self.assertAlmostEqual(decoded[0], lat, places=3)
            self.assertAlmostEqual(decoded[1], lon, places=3)

    def test_local_decode_accuracy(self) -> None:
        ref_lat, ref_lon = 37.6213, -122.3790
        target_lat, target_lon = 38.1200, -121.8800
        lat_cpr, lon_cpr = cpr_encode(target_lat, target_lon, is_odd=False)
        d_lat, d_lon = cpr_decode_local(lat_cpr, lon_cpr, is_odd=False, ref_lat=ref_lat, ref_lon=ref_lon)
        self.assertAlmostEqual(d_lat, target_lat, places=3)
        self.assertAlmostEqual(d_lon, target_lon, places=3)

    def test_haversine_and_bearing(self) -> None:
        dist = haversine_nm(37.0, -122.0, 38.0, -122.0)
        self.assertAlmostEqual(dist, 60.04, delta=0.3)
        brg = bearing_deg(37.0, -122.0, 38.0, -122.0)
        self.assertAlmostEqual(brg, 0.0, delta=0.1)


if __name__ == "__main__":
    unittest.main()
