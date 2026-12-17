"""Compact Position Reporting (CPR) encoding/decoding and spherical geometry."""

from __future__ import annotations

import math

EARTH_RADIUS_NM = 3440.065
EARTH_RADIUS_KM = 6371.0


def cpr_nl(lat: float) -> int:
    """Return the number of longitude zones NL(lat) per ICAO Doc 9871."""
    alat = abs(lat)
    if alat == 0.0:
        return 59
    if alat >= 87.0:
        return 1
    nz = 15.0
    a = 1.0 - math.cos(math.pi / (2.0 * nz))
    b = math.cos(math.radians(alat)) ** 2
    val = 1.0 - a / b
    if val <= -1.0:
        return 1
    if val >= 1.0:
        return 59
    nl = math.floor((2.0 * math.pi) / math.acos(val))
    return max(1, min(59, int(nl)))


def _cpr_mod(a: float, b: float) -> float:
    res = a - b * math.floor(a / b)
    return res + b if res < 0.0 else res


def cpr_encode(lat: float, lon: float, is_odd: bool, is_surface: bool = False) -> tuple[int, int]:
    """Encode WGS84 lat/lon into 17-bit CPR (lat_cpr, lon_cpr) integers."""
    nb = 17
    scale = 1 << nb
    i = 1 if is_odd else 0
    dlat = (90.0 if is_surface else 360.0) / (60.0 - i)
    yz = math.floor(scale * (_cpr_mod(lat, dlat) / dlat) + 0.5) & (scale - 1)
    rlat = dlat * (yz / scale + math.floor(lat / dlat))

    nl = cpr_nl(rlat) - i
    dlon = (90.0 if is_surface else 360.0) / max(nl, 1)
    xz = math.floor(scale * (_cpr_mod(lon, dlon) / dlon) + 0.5) & (scale - 1)
    return int(yz), int(xz)


def cpr_decode_global(
    even_lat_cpr: int,
    even_lon_cpr: int,
    odd_lat_cpr: int,
    odd_lon_cpr: int,
    odd_most_recent: bool,
    is_surface: bool = False,
    ref_lat: float | None = None,
    ref_lon: float | None = None,
) -> tuple[float, float] | None:
    """Decode global WGS84 (lat, lon) from an even+odd CPR frame pair.

    Returns None if the odd and even frames cross an NL latitude boundary.
    """
    scale = 131072.0  # 2^17
    dlat0 = (90.0 if is_surface else 360.0) / 60.0
    dlat1 = (90.0 if is_surface else 360.0) / 59.0

    lat_e = even_lat_cpr / scale
    lon_e = even_lon_cpr / scale
    lat_o = odd_lat_cpr / scale
    lon_o = odd_lon_cpr / scale

    j = math.floor(59.0 * lat_e - 60.0 * lat_o + 0.5)
    rlat0 = dlat0 * (_cpr_mod(j, 60.0) + lat_e)
    rlat1 = dlat1 * (_cpr_mod(j, 59.0) + lat_o)

    if is_surface:
        # Surface CPR covers 90-degree quadrants; disambiguate hemisphere via ref_lat
        if ref_lat is not None and ref_lat < 0:
            rlat0 -= 90.0
            rlat1 -= 90.0
    else:
        if rlat0 >= 270.0:
            rlat0 -= 360.0
        if rlat1 >= 270.0:
            rlat1 -= 360.0

    if abs(rlat0) > 90.0 or abs(rlat1) > 90.0:
        return None

    nl0 = cpr_nl(rlat0)
    nl1 = cpr_nl(rlat1)
    if nl0 != nl1:
        # Frames straddle a latitude transition zone; wait for matching pair
        return None

    rlat = rlat1 if odd_most_recent else rlat0
    ni = max(nl1 - (1 if odd_most_recent else 0), 1)
    dlon = (90.0 if is_surface else 360.0) / ni
    m = math.floor(lon_e * (nl1 - 1) - lon_o * nl1 + 0.5)
    lon_frac = lon_o if odd_most_recent else lon_e
    rlon = dlon * (_cpr_mod(m, float(ni)) + lon_frac)

    if is_surface and ref_lon is not None:
        # Pick 90-degree quadrant closest to ref_lon
        candidates = [rlon + k * 90.0 for k in range(-2, 5)]
        rlon = min(candidates, key=lambda cand: abs(_wrap_lon(cand) - ref_lon))
        rlon = _wrap_lon(rlon)
    else:
        rlon = _wrap_lon(rlon)

    return (round(rlat, 6), round(rlon, 6))


def cpr_decode_local(
    lat_cpr: int,
    lon_cpr: int,
    is_odd: bool,
    ref_lat: float,
    ref_lon: float,
    is_surface: bool = False,
) -> tuple[float, float]:
    """Decode local WGS84 (lat, lon) using a reference position (receiver or previous fix)."""
    scale = 131072.0
    i = 1 if is_odd else 0
    dlat = (90.0 if is_surface else 360.0) / (60.0 - i)
    yz = lat_cpr / scale
    xz = lon_cpr / scale

    j = math.floor(ref_lat / dlat) + math.floor(0.5 + _cpr_mod(ref_lat, dlat) / dlat - yz)
    rlat = dlat * (j + yz)

    ni = max(cpr_nl(rlat) - i, 1)
    dlon = (90.0 if is_surface else 360.0) / ni
    m = math.floor(ref_lon / dlon) + math.floor(0.5 + _cpr_mod(ref_lon, dlon) / dlon - xz)
    rlon = _wrap_lon(dlon * (m + xz))
    return (round(rlat, 6), round(rlon, 6))


def _wrap_lon(lon: float) -> float:
    while lon > 180.0:
        lon -= 360.0
    while lon < -180.0:
        lon += 360.0
    return lon


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two coordinates in Nautical Miles."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi * 0.5) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb * 0.5) ** 2
    return 2.0 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial true bearing from (lat1, lon1) to (lat2, lon2) in degrees [0, 360)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlmb = math.radians(lon2 - lon1)
    y = math.sin(dlmb) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlmb)
    brg = math.degrees(math.atan2(y, x))
    return (brg + 360.0) % 360.0
