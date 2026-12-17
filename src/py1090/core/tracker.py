"""Aircraft state fusion, CPR position validation, CPA conflict alerts, and history tracking."""

from __future__ import annotations

from collections import deque
import math
import threading
import time
from typing import Any

from ..protocol.cpr import (
    bearing_deg,
    cpr_decode_global,
    cpr_decode_local,
    haversine_nm,
)
from ..protocol.enrichment import LocalAircraftDB, classify_flight_phase, lookup_airline
from ..protocol.icao import lookup_icao_country, us_n_number_from_icao
from ..protocol.modes import DecodedMessage
from .models import AircraftState, ConflictAlert, ReceiverStats, TrackPoint


class AircraftTracker:
    """Thread-safe aircraft table, CPR resolver, and tactical conflict engine."""

    def __init__(
        self,
        site_lat: float | None = None,
        site_lon: float | None = None,
        max_range_nm: float = 300.0,
        ttl_sec: float = 60.0,
        cpa_horiz_nm: float = 5.0,
        cpa_vert_ft: float = 1000.0,
        prefer_gnss: bool = False,
        aircraft_db: str | None = None,
    ) -> None:
        self.site_lat = site_lat
        self.site_lon = site_lon
        self.max_range_nm = max_range_nm
        self.ttl_sec = ttl_sec
        self.cpa_horiz_nm = cpa_horiz_nm
        self.cpa_vert_ft = cpa_vert_ft
        self.prefer_gnss = prefer_gnss
        self.aircraft_db = LocalAircraftDB(aircraft_db)

        self._lock = threading.RLock()
        self.aircraft: dict[str, AircraftState] = {}
        self.known_icaos: set[str] = set()
        self.stats = ReceiverStats()
        self.recent_frames: deque[dict[str, Any]] = deque(maxlen=60)
        self.conflicts: list[ConflictAlert] = []
        self._last_conflict_check = 0.0

    def update(self, msg: DecodedMessage) -> AircraftState:
        """Fuse a decoded Mode-S message into the aircraft state table."""
        now = msg.timestamp or time.time()
        with self._lock:
            self.stats.total_frames += 1
            self.stats.record_df(msg.df, now)
            if msg.crc_ok:
                self.stats.valid_crc += 1
            if msg.bits_fixed == 1:
                self.stats.fixed_1bit += 1
            elif msg.bits_fixed == 2:
                self.stats.fixed_2bit += 1

            # Confirm ICAO when DF11 / DF17 / DF18 succeeds
            if msg.df in (11, 17, 18):
                self.known_icaos.add(msg.icao.lstrip("~"))

            ac = self.aircraft.get(msg.icao)
            if ac is None:
                country, iso2, is_mil = lookup_icao_country(msg.icao)
                db_info = self.aircraft_db.lookup(msg.icao)
                ac = AircraftState(
                    icao=msg.icao,
                    country=country,
                    iso2=iso2,
                    is_military=is_mil,
                    registration=db_info.registration or us_n_number_from_icao(msg.icao),
                    icao_type=db_info.icao_type,
                    aircraft_model=db_info.model,
                    airline=db_info.airline,
                    first_seen=now,
                    last_seen=now,
                )
                self.aircraft[msg.icao] = ac

            ac.messages += 1
            ac.last_seen = now
            ac.last_df = msg.df
            ac.last_hex_frame = msg.hex_frame
            ac.rssi_samples.append(msg.rssi_dbfs)
            if msg.is_mlat:
                ac.pos_from_mlat = True

            if msg.callsign:
                ac.callsign = msg.callsign
                ac.airline = lookup_airline(msg.callsign) or ac.airline
                # Heuristic military callsign detection (e.g., RCH, REACH, NATO, VIPER, etc.)
                if any(
                    ac.callsign.startswith(pfx)
                    for pfx in ("RCH", "NATO", "CNV", "ARMY", "NAVY", "PAT", "VIPER", "HAWK", "DUKE", "KING", "IFC")
                ):
                    ac.is_military = True
            if msg.category:
                ac.category = msg.category
            if msg.squawk:
                ac.squawk = msg.squawk
            if msg.emergency_state is not None:
                ac.emergency_state = msg.emergency_state
            if msg.alert_spi:
                ac.alert_spi = True
            if msg.on_ground is not None:
                ac.on_ground = msg.on_ground

            if msg.altitude_ft is not None:
                if msg.altitude_source == "gnss":
                    ac.altitude_gnss_ft = msg.altitude_ft
                else:
                    ac.altitude_baro_ft = msg.altitude_ft
                if not ac.alt_history or (now - ac.alt_history[-1][0]) >= 2.0:
                    ac.alt_history.append((now, msg.altitude_ft))

            if msg.gnss_delta_ft is not None and ac.altitude_baro_ft is not None:
                ac.altitude_gnss_ft = ac.altitude_baro_ft + msg.gnss_delta_ft

            if msg.ground_speed_kt is not None:
                ac.speed_kt = msg.ground_speed_kt
            if msg.airspeed_kt is not None:
                ac.airspeed_kt = msg.airspeed_kt
                ac.airspeed_type = msg.airspeed_type
            if msg.track_deg is not None:
                ac.track_deg = msg.track_deg
            if msg.heading_deg is not None:
                ac.heading_deg = msg.heading_deg
            if msg.vertical_rate_fpm is not None:
                ac.vertical_rate_fpm = msg.vertical_rate_fpm

            if msg.selected_alt_ft is not None:
                ac.selected_alt_ft = msg.selected_alt_ft
            if msg.qnh_hpa is not None:
                ac.qnh_hpa = msg.qnh_hpa
            if msg.selected_heading_deg is not None:
                ac.selected_heading_deg = msg.selected_heading_deg
            if msg.autopilot is not None:
                ac.autopilot = msg.autopilot
            if msg.vnav is not None:
                ac.vnav = msg.vnav
            if msg.alt_hold is not None:
                ac.alt_hold = msg.alt_hold
            if msg.tcas_operational is not None:
                ac.tcas_operational = msg.tcas_operational
            if msg.adsb_version is not None:
                ac.adsb_version = msg.adsb_version
            if msg.nacp is not None:
                ac.nacp = msg.nacp
            if msg.sil is not None:
                ac.sil = msg.sil

            if msg.cpr_lat is not None and msg.cpr_lon is not None and msg.cpr_odd is not None:
                self._resolve_cpr(ac, msg, now)

            self.recent_frames.appendleft(
                {
                    "ts": round(now, 3),
                    "df": msg.df,
                    "tc": msg.type_code,
                    "icao": msg.icao,
                    "callsign": ac.callsign or "",
                    "hex": msg.hex_frame,
                    "rssi": msg.rssi_dbfs,
                    "fixed": msg.bits_fixed,
                }
            )
            return ac

    def _inferred_center_unlocked(self) -> tuple[float, float] | None:
        """Compute median airspace center from globally positioned aircraft when site_lat/lon is omitted."""
        if self.site_lat is not None and self.site_lon is not None:
            return (self.site_lat, self.site_lon)
        lats = sorted(a.lat for a in self.aircraft.values() if a.lat is not None)
        lons = sorted(a.lon for a in self.aircraft.values() if a.lon is not None)
        if not lats or not lons:
            return None
        mid = len(lats) // 2
        return (round(lats[mid], 5), round(lons[mid], 5))

    def reference_center(self) -> tuple[float, float] | None:
        with self._lock:
            return self._inferred_center_unlocked()

    def _resolve_cpr(self, ac: AircraftState, msg: DecodedMessage, now: float) -> None:
        assert msg.cpr_lat is not None and msg.cpr_lon is not None and msg.cpr_odd is not None
        cpr = ac.cpr
        if msg.cpr_odd:
            cpr.odd_lat = msg.cpr_lat
            cpr.odd_lon = msg.cpr_lon
            cpr.odd_ts = now
            cpr.odd_surface = msg.cpr_surface
        else:
            cpr.even_lat = msg.cpr_lat
            cpr.even_lon = msg.cpr_lon
            cpr.even_ts = now
            cpr.even_surface = msg.cpr_surface

        decoded: tuple[float, float] | None = None
        used_global = False
        inferred_center = self._inferred_center_unlocked()
        hint_lat = ac.lat if ac.lat is not None else (inferred_center[0] if inferred_center else None)
        hint_lon = ac.lon if ac.lon is not None else (inferred_center[1] if inferred_center else None)

        # Try global odd+even decode first if both parity frames are fresh and match air/surface type
        max_pair_age = 25.0 if msg.cpr_surface else 10.0
        if (
            cpr.even_lat is not None
            and cpr.odd_lat is not None
            and cpr.even_lon is not None
            and cpr.odd_lon is not None
            and cpr.even_surface == cpr.odd_surface
            and abs(cpr.even_ts - cpr.odd_ts) <= max_pair_age
        ):
            decoded = cpr_decode_global(
                even_lat_cpr=cpr.even_lat,
                even_lon_cpr=cpr.even_lon,
                odd_lat_cpr=cpr.odd_lat,
                odd_lon_cpr=cpr.odd_lon,
                odd_most_recent=msg.cpr_odd,
                is_surface=msg.cpr_surface,
                ref_lat=hint_lat,
                ref_lon=hint_lon,
            )
            used_global = decoded is not None

        # Fall back to local CPR decode using aircraft's previous fix, explicit site, or inferred airspace centroid
        if decoded is None:
            if ac.lat is not None and ac.lon is not None and (now - ac.pos_timestamp) < 120.0:
                ref_lat, ref_lon = ac.lat, ac.lon
            elif self.site_lat is not None and self.site_lon is not None:
                ref_lat, ref_lon = self.site_lat, self.site_lon
            elif inferred_center is not None:
                ref_lat, ref_lon = inferred_center
            else:
                ref_lat, ref_lon = None, None

            if ref_lat is not None and ref_lon is not None:
                decoded = cpr_decode_local(
                    lat_cpr=msg.cpr_lat,
                    lon_cpr=msg.cpr_lon,
                    is_odd=msg.cpr_odd,
                    ref_lat=ref_lat,
                    ref_lon=ref_lon,
                    is_surface=msg.cpr_surface,
                )

        if decoded is None:
            return

        lat, lon = decoded

        # Validate against explicit receiver max range (if configured)
        if self.site_lat is not None and self.site_lon is not None:
            dist = haversine_nm(self.site_lat, self.site_lon, lat, lon)
            if dist > self.max_range_nm:
                self.stats.cpr_rejected += 1
                return
        elif not used_global and inferred_center is not None:
            # Guard local-only CPR decode against bogus >450nm wraparound when site is auto-inferred
            dist = haversine_nm(inferred_center[0], inferred_center[1], lat, lon)
            if dist > max(self.max_range_nm, 450.0):
                self.stats.cpr_rejected += 1
                return

        # Velocity / position jump sanity check against previous fix (allow >1800kt jump rejection)
        if ac.lat is not None and ac.lon is not None and ac.pos_timestamp > 0:
            dt = max(0.1, now - ac.pos_timestamp)
            jump_nm = haversine_nm(ac.lat, ac.lon, lat, lon)
            implied_kt = (jump_nm / dt) * 3600.0
            if implied_kt > 1800.0 and jump_nm > 15.0:
                self.stats.cpr_rejected += 1
                return

        if used_global:
            self.stats.cpr_global_ok += 1
        else:
            self.stats.cpr_local_ok += 1

        ac.lat = lat
        ac.lon = lon
        ac.pos_timestamp = now
        ac.pos_from_mlat = msg.is_mlat

        ref = (
            (self.site_lat, self.site_lon)
            if (self.site_lat is not None and self.site_lon is not None)
            else self._inferred_center_unlocked()
        )
        if ref is not None:
            dist = haversine_nm(ref[0], ref[1], lat, lon)
            brg = bearing_deg(ref[0], ref[1], lat, lon)
            ac.distance_nm = dist
            ac.bearing_deg = brg
            if dist > self.stats.max_range_nm:
                self.stats.max_range_nm = dist
            sector = int(brg // 10.0) % 36
            if dist > self.stats.polar_range_nm[sector]:
                self.stats.polar_range_nm[sector] = dist

        if not ac.trail or (
            haversine_nm(ac.trail[-1].lat, ac.trail[-1].lon, lat, lon) > 0.05
            or (now - ac.trail[-1].timestamp) >= 2.0
        ):
            ac.trail.append(
                TrackPoint(
                    lat=lat,
                    lon=lon,
                    alt_ft=ac.display_altitude,
                    timestamp=now,
                )
            )

    def prune_stale(self, now: float | None = None) -> int:
        """Remove aircraft not heard from within ttl_sec."""
        t = now if now is not None else time.time()
        with self._lock:
            stale = [icao for icao, ac in self.aircraft.items() if (t - ac.last_seen) > self.ttl_sec]
            for icao in stale:
                del self.aircraft[icao]
            return len(stale)

    def compute_conflicts(self, now: float | None = None) -> list[ConflictAlert]:
        """Detect separation breaches & near-term CPA conflicts among airborne targets."""
        t = now if now is not None else time.time()
        with self._lock:
            if (t - self._last_conflict_check) < 0.8:
                return list(self.conflicts)
            self._last_conflict_check = t

            active = [
                ac
                for ac in self.aircraft.values()
                if not ac.on_ground
                and ac.lat is not None
                and ac.lon is not None
                and ac.display_altitude is not None
                and (t - ac.pos_timestamp) < 20.0
            ]
            alerts: list[ConflictAlert] = []
            for i in range(len(active)):
                a = active[i]
                alt_a = a.display_altitude
                assert a.lat is not None and a.lon is not None and alt_a is not None
                for j in range(i + 1, len(active)):
                    b = active[j]
                    alt_b = b.display_altitude
                    assert b.lat is not None and b.lon is not None and alt_b is not None

                    v_sep = abs(alt_a - alt_b)
                    if v_sep > self.cpa_vert_ft * 1.5:
                        continue

                    h_sep = haversine_nm(a.lat, a.lon, b.lat, b.lon)
                    if h_sep > self.cpa_horiz_nm * 4.0:
                        continue

                    cpa_nm, cpa_sec = self._estimate_cpa(a, b, h_sep)
                    if (h_sep <= self.cpa_horiz_nm and v_sep <= self.cpa_vert_ft) or (
                        cpa_nm <= self.cpa_horiz_nm and cpa_sec <= 90.0 and v_sep <= self.cpa_vert_ft
                    ):
                        severity = (
                            "CRITICAL"
                            if (h_sep <= self.cpa_horiz_nm * 0.7 or cpa_nm <= self.cpa_horiz_nm * 0.6)
                            else "ADVISORY"
                        )
                        alerts.append(
                            ConflictAlert(
                                icao_a=a.icao,
                                icao_b=b.icao,
                                callsign_a=a.display_label,
                                callsign_b=b.display_label,
                                horizontal_nm=h_sep,
                                vertical_ft=v_sep,
                                cpa_nm=cpa_nm,
                                cpa_sec=cpa_sec,
                                severity=severity,
                            )
                        )
            alerts.sort(key=lambda c: (0 if c.severity == "CRITICAL" else 1, c.cpa_nm))
            self.conflicts = alerts
            return list(alerts)

    @staticmethod
    def _estimate_cpa(a: AircraftState, b: AircraftState, current_nm: float) -> tuple[float, float]:
        """Linear tangent-plane Closest Point of Approach over next 120 seconds."""
        assert a.lat is not None and a.lon is not None and b.lat is not None and b.lon is not None
        if a.speed_kt is None or a.track_deg is None or b.speed_kt is None or b.track_deg is None:
            return (current_nm, 0.0)

        cos_lat = max(0.1, math.cos(math.radians((a.lat + b.lat) * 0.5)))
        dx = (b.lon - a.lon) * 60.0 * cos_lat
        dy = (b.lat - a.lat) * 60.0

        # Velocity in NM/sec
        va_x = (a.speed_kt / 3600.0) * math.sin(math.radians(a.track_deg))
        va_y = (a.speed_kt / 3600.0) * math.cos(math.radians(a.track_deg))
        vb_x = (b.speed_kt / 3600.0) * math.sin(math.radians(b.track_deg))
        vb_y = (b.speed_kt / 3600.0) * math.cos(math.radians(b.track_deg))

        dvx = vb_x - va_x
        dvy = vb_y - va_y
        dv2 = dvx * dvx + dvy * dvy
        if dv2 < 1e-12:
            return (current_nm, 0.0)

        t_cpa = -(dx * dvx + dy * dvy) / dv2
        t_cpa = max(0.0, min(120.0, t_cpa))
        cpa_x = dx + dvx * t_cpa
        cpa_y = dy + dvy * t_cpa
        return (math.hypot(cpa_x, cpa_y), t_cpa)

    def snapshot_aircraft(self) -> list[AircraftState]:
        with self._lock:
            return list(self.aircraft.values())

    def aircraft_json_payload(self, now: float | None = None) -> dict[str, Any]:
        """Generate standard aircraft.json payload."""
        t = now if now is not None else time.time()
        self.prune_stale(t)
        with self._lock:
            return {
                "now": round(t, 1),
                "messages": self.stats.total_frames,
                "aircraft": [
                    ac.to_aircraft_json_dict(t, prefer_gnss=self.prefer_gnss)
                    for ac in sorted(self.aircraft.values(), key=lambda x: x.last_seen, reverse=True)
                ],
            }

    def tactical_snapshot(self, site_name: str = "PY1090 COMMAND", now: float | None = None) -> dict[str, Any]:
        """Generate enriched tactical radar snapshot for WebSocket / REST / TUI."""
        t = now if now is not None else time.time()
        self.prune_stale(t)
        conflicts = self.compute_conflicts(t)
        with self._lock:
            ac_list = sorted(
                self.aircraft.values(),
                key=lambda x: (not x.is_emergency, -(x.messages), x.icao),
            )
            center = self._inferred_center_unlocked()
            return {
                "type": "radar_snapshot",
                "now": round(t, 3),
                "site": {
                    "name": site_name,
                    "configured": self.site_lat is not None and self.site_lon is not None,
                    "lat": self.site_lat,
                    "lon": self.site_lon,
                    "center_lat": center[0] if center else None,
                    "center_lon": center[1] if center else None,
                    "max_range_nm": self.max_range_nm,
                },
                "stats": self.stats.to_dict(t),
                "conflicts": [c.to_dict() for c in conflicts],
                "aircraft": [
                    {
                        **ac.to_tactical_dict(t),
                        "flight_phase": classify_flight_phase(
                            ac.on_ground,
                            ac.display_altitude,
                            ac.vertical_rate_fpm,
                            ac.speed_kt,
                        ),
                    }
                    for ac in ac_list
                ],
                "recent_frames": list(self.recent_frames)[:20],
            }
