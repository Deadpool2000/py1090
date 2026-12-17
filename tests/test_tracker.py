import unittest

from py1090.core.tracker import AircraftTracker
from py1090.protocol.modes import decode_mode_s
from frame_builder import (
    encode_df17_airborne_pos,
    encode_df17_ident,
    encode_df17_status,
    encode_df17_velocity,
)


class TestTracker(unittest.TestCase):
    def test_global_cpr_fusion_and_aircraft_json(self) -> None:
        tracker = AircraftTracker(site_lat=37.6213, site_lon=-122.3790, max_range_nm=300.0)
        ts = 1700000000.0
        frames = [
            encode_df17_ident("AE1472", "RCH401", "A5"),
            encode_df17_airborne_pos("AE1472", 37.90, -122.10, 31000, is_odd=False),
            encode_df17_airborne_pos("AE1472", 37.90, -122.10, 31000, is_odd=True),
            encode_df17_velocity("AE1472", 450.0, 90.0, 0),
        ]
        for idx, raw in enumerate(frames):
            msg = decode_mode_s(raw, timestamp=ts + idx * 0.2)
            assert msg is not None
            tracker.update(msg)

        ac = tracker.aircraft["AE1472"]
        self.assertAlmostEqual(ac.lat or 0, 37.90, places=2)
        self.assertAlmostEqual(ac.lon or 0, -122.10, places=2)
        self.assertTrue(ac.is_military)
        self.assertIsNotNone(ac.distance_nm)

        payload = tracker.aircraft_json_payload(now=ts + 1.0)
        self.assertEqual(payload["messages"], 4)
        self.assertEqual(len(payload["aircraft"]), 1)
        self.assertEqual(payload["aircraft"][0]["hex"], "ae1472")

    def test_cpa_conflict_and_emergency_detection(self) -> None:
        tracker = AircraftTracker(
            site_lat=37.6213,
            site_lon=-122.3790,
            cpa_horiz_nm=5.0,
            cpa_vert_ft=1000.0,
        )
        ts = 1700000100.0
        for icao, call, lat, lon, alt, hdg, sqk in [
            ("A7701A", "MED1", 37.62, -122.40, 15000, 90.0, "7700"),
            ("A7701B", "SKW2", 37.62, -122.35, 15300, 270.0, "3102"),
        ]:
            for f in (
                encode_df17_ident(icao, call, "A3"),
                encode_df17_airborne_pos(icao, lat, lon, alt, False),
                encode_df17_airborne_pos(icao, lat, lon, alt, True),
                encode_df17_velocity(icao, 320.0, hdg, 0),
                encode_df17_status(icao, sqk, 1 if sqk == "7700" else 0),
            ):
                msg = decode_mode_s(f, timestamp=ts)
                assert msg is not None
                tracker.update(msg)

        conflicts = tracker.compute_conflicts(ts)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0].severity, "CRITICAL")
        self.assertTrue(tracker.aircraft["A7701A"].is_emergency)

    def test_zero_config_without_lat_lon_tracks_all_flights(self) -> None:
        """Verify tracker decodes global positions & local updates with lat=None, lon=None."""
        tracker = AircraftTracker(site_lat=None, site_lon=None)
        ts = 1700000200.0
        # Aircraft 1 in Europe (Frankfurt area)
        for f in (
            encode_df17_ident("3C65A1", "DLH455", "A5"),
            encode_df17_airborne_pos("3C65A1", 50.0379, 8.5622, 35000, is_odd=False),
            encode_df17_airborne_pos("3C65A1", 50.0379, 8.5622, 35000, is_odd=True),
        ):
            m = decode_mode_s(f, timestamp=ts)
            assert m is not None
            tracker.update(m)

        # Aircraft 2 nearby that only sent ONE odd position frame (local CPR inferred from airspace centroid)
        for f in (
            encode_df17_ident("3C65A2", "DLH101", "A3"),
            encode_df17_airborne_pos("3C65A2", 50.2500, 8.8500, 22000, is_odd=True),
        ):
            m = decode_mode_s(f, timestamp=ts + 0.5)
            assert m is not None
            tracker.update(m)

        self.assertAlmostEqual(tracker.aircraft["3C65A1"].lat or 0, 50.0379, places=2)
        self.assertAlmostEqual(tracker.aircraft["3C65A1"].lon or 0, 8.5622, places=2)
        self.assertAlmostEqual(tracker.aircraft["3C65A2"].lat or 0, 50.25, places=2)
        self.assertAlmostEqual(tracker.aircraft["3C65A2"].lon or 0, 8.85, places=2)
        snap = tracker.tactical_snapshot(now=ts + 1.0)
        self.assertFalse(snap["site"]["configured"])
        self.assertIsNotNone(snap["site"]["center_lat"])
        self.assertIsNotNone(snap["site"]["center_lon"])

    def test_hop_delayed_global_cpr_pair_resolves(self) -> None:
        """Even+Odd frames separated by 14s (e.g. during 1-SDR BOTH hopping) still lock."""
        tracker = AircraftTracker(site_lat=None, site_lon=None)
        ts = 1700000300.0
        m_even = decode_mode_s(
            encode_df17_airborne_pos("801404", 19.0896, 72.8656, 37000, is_odd=False),
            timestamp=ts,
        )
        m_odd = decode_mode_s(
            encode_df17_airborne_pos("801404", 19.0880, 72.8665, 37000, is_odd=True),
            timestamp=ts + 14.0,
        )
        assert m_even is not None and m_odd is not None
        tracker.update(m_even)
        self.assertIsNone(tracker.aircraft["801404"].lat)
        tracker.update(m_odd)
        ac = tracker.aircraft["801404"]
        self.assertIsNotNone(ac.lat)
        self.assertAlmostEqual(ac.lat or 0.0, 19.088, places=2)
        self.assertAlmostEqual(ac.lon or 0.0, 72.866, places=2)

    def test_stale_aircraft_pruned(self) -> None:
        tracker = AircraftTracker(ttl_sec=10.0)
        msg = decode_mode_s(encode_df17_ident("A48C12", "UAL482"), timestamp=100.0)
        assert msg is not None
        tracker.update(msg)
        self.assertEqual(tracker.prune_stale(105.0), 0)
        self.assertEqual(tracker.prune_stale(115.0), 1)
        self.assertEqual(len(tracker.aircraft), 0)


if __name__ == "__main__":
    unittest.main()
