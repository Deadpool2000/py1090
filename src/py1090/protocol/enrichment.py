"""Offline & optional online flight/aircraft metadata enrichment (Flightradar24-style)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import threading
from typing import Any
import urllib.error
import urllib.request

# Common ICAO 3-letter callsign prefixes -> (Airline / Operator, Country)
AIRLINE_PREFIXES: dict[str, tuple[str, str]] = {
    # India & South Asia
    "AIC": ("Air India", "IN"),
    "IGO": ("IndiGo", "IN"),
    "VTI": ("Vistara", "IN"),
    "SEJ": ("SpiceJet", "IN"),
    "AKJ": ("Akasa Air", "IN"),
    "IAD": ("AIX Connect / Air India Express", "IN"),
    "AXB": ("Air India Express", "IN"),
    "LLR": ("Alliance Air", "IN"),
    "GOW": ("Go First", "IN"),
    "ALK": ("SriLankan Airlines", "LK"),
    "BBC": ("Biman Bangladesh", "BD"),
    "PIA": ("Pakistan International Airlines", "PK"),
    "IFC": ("Indian Air Force", "IN"),
    # Middle East
    "UAE": ("Emirates", "AE"),
    "ETD": ("Etihad Airways", "AE"),
    "FDB": ("flydubai", "AE"),
    "ABY": ("Air Arabia", "AE"),
    "QTR": ("Qatar Airways", "QA"),
    "SVA": ("Saudia", "SA"),
    "GFA": ("Gulf Air", "BH"),
    "OMA": ("Oman Air", "OM"),
    "KAC": ("Kuwait Airways", "KW"),
    "THY": ("Turkish Airlines", "TR"),
    # Europe
    "BAW": ("British Airways", "GB"),
    "EZY": ("easyJet", "GB"),
    "VIR": ("Virgin Atlantic", "GB"),
    "DLH": ("Lufthansa", "DE"),
    "EWG": ("Eurowings", "DE"),
    "AFR": ("Air France", "FR"),
    "KLM": ("KLM Royal Dutch Airlines", "NL"),
    "SWR": ("SWISS", "CH"),
    "AUA": ("Austrian Airlines", "AT"),
    "IBE": ("Iberia", "ES"),
    "RYR": ("Ryanair", "IE"),
    "EIN": ("Aer Lingus", "IE"),
    "SAS": ("Scandinavian Airlines", "SE"),
    "FIN": ("Finnair", "FI"),
    "ITY": ("ITA Airways", "IT"),
    "LOT": ("LOT Polish Airlines", "PL"),
    "WZZ": ("Wizz Air", "HU"),
    "AFL": ("Aeroflot", "RU"),
    # North America
    "AAL": ("American Airlines", "US"),
    "DAL": ("Delta Air Lines", "US"),
    "UAL": ("United Airlines", "US"),
    "SWA": ("Southwest Airlines", "US"),
    "JBU": ("JetBlue Airways", "US"),
    "ASA": ("Alaska Airlines", "US"),
    "NKS": ("Spirit Airlines", "US"),
    "FFT": ("Frontier Airlines", "US"),
    "SKW": ("SkyWest Airlines", "US"),
    "FDX": ("FedEx Express", "US"),
    "UPS": ("UPS Airlines", "US"),
    "ACA": ("Air Canada", "CA"),
    "WJA": ("WestJet", "CA"),
    # Asia-Pacific
    "SIA": ("Singapore Airlines", "SG"),
    "THA": ("Thai Airways", "TH"),
    "MAS": ("Malaysia Airlines", "MY"),
    "GIA": ("Garuda Indonesia", "ID"),
    "CPA": ("Cathay Pacific", "HK"),
    "ANA": ("All Nippon Airways", "JP"),
    "JAL": ("Japan Airlines", "JP"),
    "KAL": ("Korean Air", "KR"),
    "AAR": ("Asiana Airlines", "KR"),
    "CCA": ("Air China", "CN"),
    "CES": ("China Eastern", "CN"),
    "CSN": ("China Southern", "CN"),
    "QFA": ("Qantas", "AU"),
    "ANZ": ("Air New Zealand", "NZ"),
    # Military / Government
    "RCH": ("USAF Air Mobility Command", "US"),
    "NATO": ("NATO Airborne Early Warning", "INT"),
    "CNV": ("US Navy", "US"),
    "SAM": ("USAF Special Air Mission", "US"),
    "RRR": ("Royal Air Force", "GB"),
    "GAF": ("German Air Force", "DE"),
    "FAF": ("French Air Force", "FR"),
    "PAT": ("US Army Priority Air Transport", "US"),
}

# Common ICAO Aircraft Type Designators -> Full Name
AIRCRAFT_TYPES: dict[str, str] = {
    "A20N": "Airbus A320neo",
    "A21N": "Airbus A321neo",
    "A318": "Airbus A318",
    "A319": "Airbus A319",
    "A320": "Airbus A320",
    "A321": "Airbus A321",
    "A332": "Airbus A330-200",
    "A333": "Airbus A330-300",
    "A339": "Airbus A330-900neo",
    "A343": "Airbus A340-300",
    "A346": "Airbus A340-600",
    "A359": "Airbus A350-900",
    "A35K": "Airbus A350-1000",
    "A388": "Airbus A380-800",
    "B38M": "Boeing 737 MAX 8",
    "B39M": "Boeing 737 MAX 9",
    "B737": "Boeing 737-700",
    "B738": "Boeing 737-800",
    "B739": "Boeing 737-900",
    "B744": "Boeing 747-400",
    "B748": "Boeing 747-8",
    "B752": "Boeing 757-200",
    "B763": "Boeing 767-300",
    "B772": "Boeing 777-200",
    "B77L": "Boeing 777-200LR / Freighter",
    "B77W": "Boeing 777-300ER",
    "B788": "Boeing 787-8 Dreamliner",
    "B789": "Boeing 787-9 Dreamliner",
    "B78X": "Boeing 787-10 Dreamliner",
    "AT72": "ATR 72-200/500",
    "AT75": "ATR 72-500",
    "AT76": "ATR 72-600",
    "DH8D": "De Havilland Dash 8-400",
    "E170": "Embraer E170",
    "E175": "Embraer E175",
    "E190": "Embraer E190",
    "E195": "Embraer E195",
    "E295": "Embraer E195-E2",
    "CRJ2": "Bombardier CRJ200",
    "CRJ7": "Bombardier CRJ700",
    "CRJ9": "Bombardier CRJ900",
    "BCS1": "Airbus A220-100",
    "BCS3": "Airbus A220-300",
    "C172": "Cessna 172 Skyhawk",
    "C208": "Cessna 208 Caravan",
    "PC12": "Pilatus PC-12",
    "BE20": "Beechcraft King Air 200",
    "GLEX": "Bombardier Global Express",
    "GL5T": "Bombardier Global 5000",
    "GLF5": "Gulfstream V",
    "GLF6": "Gulfstream G650",
    "C17": "Boeing C-17 Globemaster III",
    "C130": "Lockheed C-130 Hercules",
    "C30J": "Lockheed Martin C-130J",
    "KC10": "McDonnell Douglas KC-10",
    "K35R": "Boeing KC-135R Stratotanker",
    "P8": "Boeing P-8 Poseidon",
    "B52": "Boeing B-52 Stratofortress",
    "F16": "General Dynamics F-16",
    "F18S": "Boeing F/A-18 Super Hornet",
    "F35": "Lockheed Martin F-35",
    "EUFI": "Eurofighter Typhoon",
    "RFAL": "Dassault Rafale",
    "SU30": "Sukhoi Su-30",
    "EC35": "Airbus H135 Helicopter",
    "EC45": "Airbus H145 Helicopter",
    "H60": "Sikorsky UH-60 Black Hawk",
    "R44": "Robinson R44",
}

_DEFAULT_DB_CANDIDATES = (
    "/usr/share/py1090/db",
    "/usr/share/tar1090/html/db",
)


@dataclass
class OfflineAircraftInfo:
    registration: str | None = None
    icao_type: str | None = None
    model: str | None = None
    airline: str | None = None


def lookup_airline(callsign: str | None) -> str | None:
    if not callsign:
        return None
    cs = callsign.strip().upper()
    if len(cs) >= 4 and cs[:4] in AIRLINE_PREFIXES:
        return AIRLINE_PREFIXES[cs[:4]][0]
    if len(cs) >= 3 and cs[:3] in AIRLINE_PREFIXES:
        return AIRLINE_PREFIXES[cs[:3]][0]
    return None


def describe_aircraft_type(icao_type: str | None) -> str | None:
    if not icao_type:
        return None
    code = icao_type.strip().upper()
    return AIRCRAFT_TYPES.get(code, code)


def classify_flight_phase(
    on_ground: bool,
    altitude_ft: int | None,
    vertical_rate_fpm: int | None,
    speed_kt: float | None,
) -> str:
    if on_ground:
        if speed_kt is not None and speed_kt > 35:
            return "TAXI / TAKEOFF ROLL"
        return "ON GROUND"
    if altitude_ft is None:
        return "AIRBORNE"
    vr = vertical_rate_fpm or 0
    if altitude_ft < 4000 and vr > 400:
        return "TAKEOFF / CLIMB"
    if altitude_ft < 4500 and vr < -300:
        return "FINAL APPROACH"
    if vr > 300:
        return "CLIMBING"
    if vr < -300:
        return "DESCENDING"
    if altitude_ft >= 24000:
        return "CRUISE"
    return "EN ROUTE"


class LocalAircraftDB:
    """Fast cached reader for prefix-tree JSON aircraft databases (db/*.json)."""

    def __init__(self, db_dir: str | None = None) -> None:
        self.db_path: Path | None = None
        candidates = [db_dir] if db_dir else list(_DEFAULT_DB_CANDIDATES)
        for cand in candidates:
            if not cand:
                continue
            p = Path(cand)
            if p.is_dir():
                self.db_path = p
                break
        self._lock = threading.Lock()
        self._block_cache: dict[str, dict[str, Any]] = {}
        self._icao_cache: dict[str, OfflineAircraftInfo] = {}

    def _load_block(self, bkey: str) -> dict[str, Any]:
        if bkey in self._block_cache:
            return self._block_cache[bkey]
        if self.db_path is None:
            return {}
        target = self.db_path / f"{bkey}.json"
        if not target.is_file():
            self._block_cache[bkey] = {}
            return {}
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        self._block_cache[bkey] = data
        return data

    def lookup(self, icao_hex: str, callsign: str | None = None) -> OfflineAircraftInfo:
        clean = icao_hex.strip().lstrip("~").upper()
        with self._lock:
            cached = self._icao_cache.get(clean)
            if cached is None:
                cached = self._lookup_trie(clean)
                self._icao_cache[clean] = cached
            airline = lookup_airline(callsign) or cached.airline
            return OfflineAircraftInfo(
                registration=cached.registration,
                icao_type=cached.icao_type,
                model=cached.model,
                airline=airline,
            )

    def _lookup_trie(self, icao: str) -> OfflineAircraftInfo:
        if self.db_path is None or len(icao) < 6:
            return OfflineAircraftInfo()
        for level in range(1, 6):
            bkey = icao[:level]
            dkey = icao[level:]
            data = self._load_block(bkey)
            if not data:
                return OfflineAircraftInfo()
            if dkey in data and isinstance(data[dkey], dict):
                rec = data[dkey]
                reg = rec.get("r")
                tcode = rec.get("t")
                return OfflineAircraftInfo(
                    registration=reg,
                    icao_type=tcode,
                    model=describe_aircraft_type(tcode),
                )
            children = data.get("children")
            if isinstance(children, list):
                subkey = icao[: level + 1]
                if subkey in children:
                    continue
            break
        return OfflineAircraftInfo()


class OnlineFlightEnricher:
    """Optional cached HTTP lookup (adsbdb + planespotters) for Flightradar24-style details."""

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled
        self._lock = threading.Lock()
        self._cache: dict[str, dict[str, Any]] = {}

    def get_cached(self, icao: str) -> dict[str, Any] | None:
        with self._lock:
            return self._cache.get(icao.upper())

    def fetch_details(self, icao: str, callsign: str | None = None) -> dict[str, Any]:
        """Synchronously fetch & cache aircraft photo, model, owner, and route (safe for to_thread)."""
        key = icao.strip().lstrip("~").upper()
        cs = (callsign or "").strip().upper()
        cache_key = f"{key}:{cs}"
        with self._lock:
            if cache_key in self._cache:
                return self._cache[cache_key]

        result: dict[str, Any] = {
            "icao": key,
            "callsign": cs or None,
            "registration": None,
            "type": None,
            "icao_type": None,
            "manufacturer": None,
            "operator": None,
            "origin": None,
            "destination": None,
            "airline": lookup_airline(cs),
            "photo_url": None,
            "photo_credit": None,
            "source": "online",
        }

        # 1. Aircraft metadata via api.adsbdb.com
        ac_json = self._http_get_json(f"https://api.adsbdb.com/v0/aircraft/{key}")
        ac_resp = (ac_json or {}).get("response", {}).get("aircraft")
        if isinstance(ac_resp, dict):
            result["registration"] = ac_resp.get("registration") or None
            result["icao_type"] = ac_resp.get("icao_type") or None
            mfr = ac_resp.get("manufacturer") or ""
            typ = ac_resp.get("type") or ""
            result["manufacturer"] = mfr or None
            result["type"] = f"{mfr} {typ}".strip() if (mfr or typ) else None
            result["operator"] = ac_resp.get("registered_owner") or None

        # 2. Route & Airline via api.adsbdb.com/v0/callsign/<callsign>
        if cs:
            rt_json = self._http_get_json(f"https://api.adsbdb.com/v0/callsign/{cs}")
            fr = (rt_json or {}).get("response", {}).get("flightroute")
            if isinstance(fr, dict):
                airline_obj = fr.get("airline")
                if isinstance(airline_obj, dict) and airline_obj.get("name"):
                    result["airline"] = airline_obj.get("name")
                orig = fr.get("origin")
                dest = fr.get("destination")
                if isinstance(orig, dict):
                    result["origin"] = {
                        "iata": orig.get("iata_code") or orig.get("icao_code"),
                        "icao": orig.get("icao_code"),
                        "name": orig.get("name"),
                        "city": orig.get("municipality"),
                        "country": orig.get("country_iso_name"),
                    }
                if isinstance(dest, dict):
                    result["destination"] = {
                        "iata": dest.get("iata_code") or dest.get("icao_code"),
                        "icao": dest.get("icao_code"),
                        "name": dest.get("name"),
                        "city": dest.get("municipality"),
                        "country": dest.get("country_iso_name"),
                    }

        # 3. Aircraft Thumbnail Photo via api.planespotters.net
        ph_json = self._http_get_json(f"https://api.planespotters.net/pub/photos/hex/{key}")
        photos = (ph_json or {}).get("photos")
        if isinstance(photos, list) and photos:
            p0 = photos[0]
            thumb = (p0.get("thumbnail_large") or p0.get("thumbnail") or {}).get("src")
            if thumb:
                result["photo_url"] = thumb
                result["photo_credit"] = p0.get("photographer")

        with self._lock:
            self._cache[cache_key] = result
            self._cache[key] = result
        return result

    @staticmethod
    def _http_get_json(url: str) -> dict[str, Any] | None:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "py1090/0.1.0 (open-source ADS-B radar)"},
        )
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                if resp.status != 200:
                    return None
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None
