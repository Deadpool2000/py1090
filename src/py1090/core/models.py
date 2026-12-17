"""Core domain models for tracked aircraft, tactical alerts, and receiver statistics."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import time
from typing import Any


@dataclass(slots=True)
class TrackPoint:
    lat: float
    lon: float
    alt_ft: int | None
    timestamp: float


@dataclass(slots=True)
class CPRBuffer:
    even_lat: int | None = None
    even_lon: int | None = None
    even_ts: float = 0.0
    even_surface: bool = False
    odd_lat: int | None = None
    odd_lon: int | None = None
    odd_ts: float = 0.0
    odd_surface: bool = False


@dataclass(slots=True)
class ConflictAlert:
    """Closest Point of Approach (CPA) or separation breach between two aircraft."""

    icao_a: str
    icao_b: str
    callsign_a: str
    callsign_b: str
    horizontal_nm: float
    vertical_ft: int
    cpa_nm: float
    cpa_sec: float
    severity: str  # "CRITICAL" | "ADVISORY"

    def to_dict(self) -> dict[str, Any]:
        return {
            "icao_a": self.icao_a,
            "icao_b": self.icao_b,
            "callsign_a": self.callsign_a,
            "callsign_b": self.callsign_b,
            "horizontal_nm": round(self.horizontal_nm, 2),
            "vertical_ft": self.vertical_ft,
            "cpa_nm": round(self.cpa_nm, 2),
            "cpa_sec": round(self.cpa_sec, 1),
            "severity": self.severity,
        }


@dataclass(slots=True)
class AircraftState:
    """Live fused state for a single Mode-S/ADS-B target."""

    icao: str
    country: str = "Unknown"
    iso2: str = "--"
    is_military: bool = False
    registration: str | None = None
    icao_type: str | None = None
    aircraft_model: str | None = None
    airline: str | None = None
    callsign: str | None = None
    category: str | None = None
    squawk: str | None = None
    emergency_state: str = "NONE"
    alert_spi: bool = False

    # Kinematics
    altitude_baro_ft: int | None = None
    altitude_gnss_ft: int | None = None
    on_ground: bool = False
    speed_kt: float | None = None
    airspeed_kt: float | None = None
    airspeed_type: str | None = None
    track_deg: float | None = None
    heading_deg: float | None = None
    vertical_rate_fpm: int | None = None

    # Position
    lat: float | None = None
    lon: float | None = None
    pos_timestamp: float = 0.0
    pos_from_mlat: bool = False
    distance_nm: float | None = None
    bearing_deg: float | None = None

    # Avionics / Target state
    selected_alt_ft: int | None = None
    qnh_hpa: float | None = None
    selected_heading_deg: float | None = None
    autopilot: bool | None = None
    vnav: bool | None = None
    alt_hold: bool | None = None
    tcas_operational: bool | None = None
    adsb_version: int | None = None
    nacp: int | None = None
    sil: int | None = None

    # Signal & packet counters
    messages: int = 0
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    rssi_samples: deque[float] = field(default_factory=lambda: deque(maxlen=16))
    last_hex_frame: str = ""
    last_df: int | None = None

    # History buffers
    cpr: CPRBuffer = field(default_factory=CPRBuffer)
    trail: deque[TrackPoint] = field(default_factory=lambda: deque(maxlen=600))
    alt_history: deque[tuple[float, int]] = field(default_factory=lambda: deque(maxlen=48))

    @property
    def display_altitude(self) -> int | None:
        return self.altitude_baro_ft if self.altitude_baro_ft is not None else self.altitude_gnss_ft

    @property
    def avg_rssi_dbfs(self) -> float | None:
        if not self.rssi_samples:
            return None
        return round(sum(self.rssi_samples) / len(self.rssi_samples), 1)

    @property
    def is_emergency(self) -> bool:
        return self.squawk in ("7500", "7600", "7700") or self.emergency_state not in ("NONE", "", None)

    @property
    def display_label(self) -> str:
        return self.callsign or self.registration or self.icao

    def to_aircraft_json_dict(self, now: float, prefer_gnss: bool = False) -> dict[str, Any]:
        """Serialize aircraft in standard aircraft.json schema."""
        d: dict[str, Any] = {
            "hex": self.icao.lower(),
            "messages": self.messages,
            "seen": round(max(0.0, now - self.last_seen), 1),
        }
        if self.callsign:
            d["flight"] = self.callsign.ljust(8)
        if self.squawk:
            d["squawk"] = self.squawk
        if self.category:
            d["category"] = self.category
        alt = (
            self.altitude_gnss_ft
            if (prefer_gnss and self.altitude_gnss_ft is not None)
            else self.display_altitude
        )
        if self.on_ground:
            d["altitude"] = "ground"
        elif alt is not None:
            d["altitude"] = alt
        if self.altitude_baro_ft is not None:
            d["alt_baro"] = self.altitude_baro_ft
        if self.altitude_gnss_ft is not None:
            d["alt_geom"] = self.altitude_gnss_ft
        if self.speed_kt is not None:
            d["speed"] = round(self.speed_kt, 1)
            d["gs"] = round(self.speed_kt, 1)
        if self.track_deg is not None:
            d["track"] = round(self.track_deg, 1)
        if self.heading_deg is not None:
            d["mag_heading"] = round(self.heading_deg, 1)
        if self.vertical_rate_fpm is not None:
            d["vert_rate"] = self.vertical_rate_fpm
        if self.lat is not None and self.lon is not None:
            d["lat"] = round(self.lat, 6)
            d["lon"] = round(self.lon, 6)
            d["seen_pos"] = round(max(0.0, now - self.pos_timestamp), 1)
            d["nucp"] = self.nacp if self.nacp is not None else 7
        rssi = self.avg_rssi_dbfs
        if rssi is not None:
            d["rssi"] = rssi
        if self.pos_from_mlat:
            d["mlat"] = ["lat", "lon"]
        return d

    def to_tactical_dict(self, now: float) -> dict[str, Any]:
        """Serialize enriched aircraft telemetry for the Military Radar Web UI & API."""
        d = self.to_aircraft_json_dict(now)
        d.update(
            {
                "entity_type": "aircraft",
                "icao": self.icao,
                "label": self.display_label,
                "country": self.country,
                "iso2": self.iso2,
                "is_military": self.is_military,
                "is_emergency": self.is_emergency,
                "emergency_state": self.emergency_state,
                "registration": self.registration,
                "icao_type": self.icao_type,
                "aircraft_model": self.aircraft_model,
                "airline": self.airline,
                "on_ground": self.on_ground,
                "distance_nm": round(self.distance_nm, 1) if self.distance_nm is not None else None,
                "bearing_deg": round(self.bearing_deg, 1) if self.bearing_deg is not None else None,
                "selected_alt_ft": self.selected_alt_ft,
                "qnh_hpa": self.qnh_hpa,
                "selected_heading_deg": self.selected_heading_deg,
                "autopilot": self.autopilot,
                "vnav": self.vnav,
                "alt_hold": self.alt_hold,
                "tcas": self.tcas_operational,
                "adsb_version": self.adsb_version,
                "nacp": self.nacp,
                "sil": self.sil,
                "airspeed_kt": self.airspeed_kt,
                "airspeed_type": self.airspeed_type,
                "last_df": self.last_df,
                "last_hex": self.last_hex_frame,
                "trail": [
                    [round(pt.lat, 5), round(pt.lon, 5), pt.alt_ft]
                    for pt in self.trail
                ],
                "alt_history": [
                    [round(ts, 1), a] for ts, a in self.alt_history
                ],
            }
        )
        return d


@dataclass(slots=True)
class VesselState:
    """Live fused state for a maritime ship/boat/Aid-to-Navigation tracked via AIS."""

    mmsi: str
    country: str = "Maritime"
    iso2: str = "--"
    name: str | None = None
    callsign: str | None = None
    imo: int | None = None
    ship_type_code: int | None = None
    ship_type: str = "Vessel"
    ship_category: str = "OTHER"
    is_military: bool = False
    is_emergency: bool = False
    is_aton: bool = False
    nav_status: str | None = None
    destination: str | None = None
    draught_m: float | None = None
    length_m: int | None = None
    beam_m: int | None = None

    speed_kt: float | None = None
    track_deg: float | None = None
    heading_deg: float | None = None
    rot_deg_min: float | None = None

    lat: float | None = None
    lon: float | None = None
    pos_timestamp: float = 0.0
    distance_nm: float | None = None
    bearing_deg: float | None = None

    channel: str = "A"
    messages: int = 0
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    rssi_samples: deque[float] = field(default_factory=lambda: deque(maxlen=16))
    last_nmea: str = ""
    trail: deque[TrackPoint] = field(default_factory=lambda: deque(maxlen=600))

    @property
    def avg_rssi_dbfs(self) -> float | None:
        if not self.rssi_samples:
            return None
        return round(sum(self.rssi_samples) / len(self.rssi_samples), 1)

    @property
    def display_label(self) -> str:
        return self.name or self.callsign or self.mmsi

    def to_tactical_dict(self, now: float) -> dict[str, Any]:
        return {
            "entity_type": "vessel",
            "icao": f"MMSI:{self.mmsi}",
            "mmsi": self.mmsi,
            "label": self.display_label,
            "name": self.name,
            "callsign": self.callsign,
            "imo": self.imo,
            "country": self.country,
            "iso2": self.iso2,
            "ship_type": self.ship_type,
            "ship_category": self.ship_category,
            "is_military": self.is_military,
            "is_emergency": self.is_emergency,
            "is_aton": self.is_aton,
            "nav_status": self.nav_status,
            "destination": self.destination,
            "draught_m": self.draught_m,
            "length_m": self.length_m,
            "beam_m": self.beam_m,
            "speed": round(self.speed_kt, 1) if self.speed_kt is not None else None,
            "track": round(self.track_deg, 1) if self.track_deg is not None else None,
            "mag_heading": round(self.heading_deg, 1) if self.heading_deg is not None else None,
            "rot_deg_min": self.rot_deg_min,
            "lat": round(self.lat, 6) if self.lat is not None else None,
            "lon": round(self.lon, 6) if self.lon is not None else None,
            "distance_nm": round(self.distance_nm, 1) if self.distance_nm is not None else None,
            "bearing_deg": round(self.bearing_deg, 1) if self.bearing_deg is not None else None,
            "channel": self.channel,
            "messages": self.messages,
            "seen": round(max(0.0, now - self.last_seen), 1),
            "rssi": self.avg_rssi_dbfs,
            "last_hex": self.last_nmea,
            "altitude": 0,
            "on_ground": False,
            "trail": [[round(pt.lat, 5), round(pt.lon, 5), 0] for pt in self.trail],
        }


@dataclass(slots=True)
class ReceiverStats:
    """Aggregate SDR & decoder performance counters."""

    start_time: float = field(default_factory=time.time)
    total_frames: int = 0
    valid_crc: int = 0
    fixed_1bit: int = 0
    fixed_2bit: int = 0
    bad_crc: int = 0
    preambles_detected: int = 0
    modeac_frames: int = 0
    cpr_global_ok: int = 0
    cpr_local_ok: int = 0
    cpr_rejected: int = 0
    noise_floor_dbfs: float = -55.0
    max_range_nm: float = 0.0
    ais_messages: int = 0
    ais_ch_a: int = 0
    ais_ch_b: int = 0
    df_counts: dict[int, int] = field(default_factory=dict)
    polar_range_nm: list[float] = field(default_factory=lambda: [0.0] * 36)
    msg_timestamps: deque[float] = field(default_factory=lambda: deque(maxlen=2000))

    def record_df(self, df: int, now: float) -> None:
        self.df_counts[df] = self.df_counts.get(df, 0) + 1
        self.msg_timestamps.append(now)

    def msg_rate_1s(self, now: float | None = None) -> float:
        t = now if now is not None else time.time()
        cutoff = t - 5.0
        while self.msg_timestamps and self.msg_timestamps[0] < cutoff:
            self.msg_timestamps.popleft()
        return round(len(self.msg_timestamps) / 5.0, 1)

    def to_dict(self, now: float | None = None) -> dict[str, Any]:
        t = now if now is not None else time.time()
        return {
            "uptime_sec": round(t - self.start_time, 1),
            "total_frames": self.total_frames,
            "valid_crc": self.valid_crc,
            "fixed_1bit": self.fixed_1bit,
            "fixed_2bit": self.fixed_2bit,
            "bad_crc": self.bad_crc,
            "preambles_detected": self.preambles_detected,
            "modeac_frames": self.modeac_frames,
            "cpr_global_ok": self.cpr_global_ok,
            "cpr_local_ok": self.cpr_local_ok,
            "cpr_rejected": self.cpr_rejected,
            "noise_floor_dbfs": round(self.noise_floor_dbfs, 1),
            "max_range_nm": round(self.max_range_nm, 1),
            "msg_rate": self.msg_rate_1s(t),
            "ais_messages": self.ais_messages,
            "ais_ch_a": self.ais_ch_a,
            "ais_ch_b": self.ais_ch_b,
            "df_counts": {str(k): v for k, v in sorted(self.df_counts.items())},
            "polar_range_nm": [round(r, 1) for r in self.polar_range_nm],
        }
