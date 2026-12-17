"""Atomic aircraft.json / receiver.json / stats.json writer (--write-json)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Any

from .. import __version__
from ..config import Config
from ..core.tracker import AircraftTracker


class JsonStateWriter:
    """Periodically writes aircraft.json, receiver.json, and stats.json atomically."""

    def __init__(self, cfg: Config, tracker: AircraftTracker) -> None:
        assert cfg.write_json is not None
        self.cfg = cfg
        self.tracker = tracker
        self.out_dir = Path(cfg.write_json)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._wrote_receiver = False

    def _atomic_write(self, filename: str, payload: dict[str, Any]) -> None:
        target = self.out_dir / filename
        tmp = self.out_dir / f".{filename}.tmp"
        tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, target)

    def build_receiver_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": f"py1090-{__version__}",
            "refresh": int(self.cfg.write_json_every * 1000),
            "history": 0,
        }
        if self.cfg.lat is not None and self.cfg.lon is not None and self.cfg.json_location_accuracy > 0:
            prec = 2 if self.cfg.json_location_accuracy == 1 else 5
            payload["lat"] = round(self.cfg.lat, prec)
            payload["lon"] = round(self.cfg.lon, prec)
        return payload

    def write_once(self, now: float | None = None) -> None:
        t = now if now is not None else time.time()
        if not self._wrote_receiver:
            self._atomic_write("receiver.json", self.build_receiver_json())
            self._wrote_receiver = True
        self._atomic_write("aircraft.json", self.tracker.aircraft_json_payload(t))
        self._atomic_write("stats.json", self.tracker.stats.to_dict(t))
