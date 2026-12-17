import json
from pathlib import Path
import tempfile
import unittest

from py1090.core.tracker import AircraftTracker
from py1090.protocol.enrichment import (
    LocalAircraftDB,
    classify_flight_phase,
    describe_aircraft_type,
    lookup_airline,
)
from py1090.protocol.modes import decode_mode_s

from frame_builder import encode_df17_ident


class TestFlightEnrichment(unittest.TestCase):
    def test_airline_type_and_phase_helpers(self) -> None:
        self.assertEqual(lookup_airline("AIC101"), "Air India")
        self.assertEqual(lookup_airline("IGO6123"), "IndiGo")
        self.assertEqual(lookup_airline("BAW142"), "British Airways")
        self.assertEqual(describe_aircraft_type("A20N"), "Airbus A320neo")
        self.assertEqual(classify_flight_phase(False, 35000, 0, 450), "CRUISE")
        self.assertEqual(classify_flight_phase(False, 2200, -700, 145), "FINAL APPROACH")
        self.assertEqual(classify_flight_phase(True, None, None, 12), "ON GROUND")

    def test_local_prefix_db_and_tracker_fusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp)
            (db_dir / "4.json").write_text(
                json.dumps({"children": ["40"], "00001": {"r": "G-TEST", "t": "A20N"}}),
                encoding="utf-8",
            )
            (db_dir / "40.json").write_text(
                json.dumps({"004B": {"r": "VP-CBB", "t": "B738"}}),
                encoding="utf-8",
            )
            db = LocalAircraftDB(str(db_dir))
            info = db.lookup("40004B", callsign="BAW42")
            self.assertEqual(info.registration, "VP-CBB")
            self.assertEqual(info.icao_type, "B738")
            self.assertEqual(info.model, "Boeing 737-800")
            self.assertEqual(info.airline, "British Airways")

            tracker = AircraftTracker(aircraft_db=str(db_dir))
            msg = decode_mode_s(encode_df17_ident("40004B", "BAW42", "A3"))
            assert msg is not None
            ac = tracker.update(msg)
            self.assertEqual(ac.registration, "VP-CBB")
            self.assertEqual(ac.icao_type, "B738")
            self.assertEqual(ac.aircraft_model, "Boeing 737-800")
            self.assertEqual(ac.airline, "British Airways")


if __name__ == "__main__":
    unittest.main()
