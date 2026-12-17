"""ICAO 24-bit hex address country allocation and registration helpers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ICAORange:
    start: int
    end: int
    country: str
    iso2: str
    is_military_hint: bool = False


# Primary ICAO 24-bit allocation blocks (ICAO Annex 10 Vol III)
_ICAO_RANGES: tuple[ICAORange, ...] = (
    ICAORange(0x004000, 0x0043FF, "Zimbabwe", "ZW"),
    ICAORange(0x006000, 0x006FFF, "Mozambique", "MZ"),
    ICAORange(0x008000, 0x00FFFF, "South Africa", "ZA"),
    ICAORange(0x010000, 0x017FFF, "Egypt", "EG"),
    ICAORange(0x018000, 0x01FFFF, "Libya", "LY"),
    ICAORange(0x020000, 0x027FFF, "Morocco", "MA"),
    ICAORange(0x028000, 0x02FFFF, "Tunisia", "TN"),
    ICAORange(0x040000, 0x040FFF, "Ethiopia", "ET"),
    ICAORange(0x060000, 0x060FFF, "Nigeria", "NG"),
    ICAORange(0x068000, 0x068FFF, "Kenya", "KE"),
    ICAORange(0x080000, 0x080FFF, "Tanzania", "TZ"),
    ICAORange(0x0A0000, 0x0A7FFF, "Algeria", "DZ"),
    ICAORange(0x0C0000, 0x0C0FFF, "Ghana", "GH"),
    ICAORange(0x100000, 0x1FFFFF, "Russia", "RU"),
    ICAORange(0x200000, 0x27FFFF, "AFI Region", "AF"),
    ICAORange(0x300000, 0x33FFFF, "Italy", "IT"),
    ICAORange(0x340000, 0x37FFFF, "Spain", "ES"),
    ICAORange(0x380000, 0x3BFFFF, "France", "FR"),
    ICAORange(0x3C0000, 0x3FFFFF, "Germany", "DE"),
    ICAORange(0x400000, 0x43FFFF, "United Kingdom", "GB"),
    ICAORange(0x440000, 0x447FFF, "Austria", "AT"),
    ICAORange(0x448000, 0x44FFFF, "Belgium", "BE"),
    ICAORange(0x450000, 0x457FFF, "Bulgaria", "BG"),
    ICAORange(0x458000, 0x45FFFF, "Denmark", "DK"),
    ICAORange(0x460000, 0x467FFF, "Finland", "FI"),
    ICAORange(0x468000, 0x46FFFF, "Greece", "GR"),
    ICAORange(0x470000, 0x477FFF, "Hungary", "HU"),
    ICAORange(0x478000, 0x47FFFF, "Norway", "NO"),
    ICAORange(0x480000, 0x487FFF, "Netherlands", "NL"),
    ICAORange(0x488000, 0x48FFFF, "Poland", "PL"),
    ICAORange(0x490000, 0x497FFF, "Portugal", "PT"),
    ICAORange(0x498000, 0x49FFFF, "Czechia", "CZ"),
    ICAORange(0x4A0000, 0x4A7FFF, "Romania", "RO"),
    ICAORange(0x4A8000, 0x4AFFFF, "Sweden", "SE"),
    ICAORange(0x4B0000, 0x4B7FFF, "Switzerland", "CH"),
    ICAORange(0x4B8000, 0x4BFFFF, "Turkey", "TR"),
    ICAORange(0x4C0000, 0x4C7FFF, "Serbia", "RS"),
    ICAORange(0x4CA000, 0x4CAFFF, "Ireland", "IE"),
    ICAORange(0x4D0000, 0x4D03FF, "Luxembourg", "LU"),
    ICAORange(0x4D2000, 0x4D2FFF, "Malta", "MT"),
    ICAORange(0x500000, 0x5003FF, "San Marino", "SM"),
    ICAORange(0x508000, 0x50FFFF, "Ukraine", "UA"),
    ICAORange(0x600000, 0x6003FF, "Armenia", "AM"),
    ICAORange(0x680000, 0x6803FF, "Belarus", "BY"),
    ICAORange(0x700000, 0x700FFF, "Afghanistan", "AF"),
    ICAORange(0x702000, 0x702FFF, "Bangladesh", "BD"),
    ICAORange(0x706000, 0x706FFF, "Kuwait", "KW"),
    ICAORange(0x70C000, 0x70C3FF, "Oman", "OM"),
    ICAORange(0x710000, 0x717FFF, "Saudi Arabia", "SA"),
    ICAORange(0x718000, 0x71FFFF, "South Korea", "KR"),
    ICAORange(0x730000, 0x737FFF, "Iran", "IR"),
    ICAORange(0x738000, 0x73FFFF, "Israel", "IL"),
    ICAORange(0x740000, 0x747FFF, "Jordan", "JO"),
    ICAORange(0x760000, 0x767FFF, "Pakistan", "PK"),
    ICAORange(0x768000, 0x76FFFF, "Singapore", "SG"),
    ICAORange(0x780000, 0x7BFFFF, "China", "CN"),
    ICAORange(0x7C0000, 0x7FFFFF, "Australia", "AU"),
    ICAORange(0x800000, 0x83FFFF, "India", "IN"),
    ICAORange(0x840000, 0x87FFFF, "Japan", "JP"),
    ICAORange(0x880000, 0x887FFF, "Thailand", "TH"),
    ICAORange(0x888000, 0x88FFFF, "Vietnam", "VN"),
    ICAORange(0x890000, 0x890FFF, "Yemen", "YE"),
    ICAORange(0x894000, 0x894FFF, "Bahrain", "BH"),
    ICAORange(0x896000, 0x896FFF, "United Arab Emirates", "AE"),
    ICAORange(0x898000, 0x898FFF, "Qatar", "QA"),
    ICAORange(0x8A0000, 0x8A7FFF, "Indonesia", "ID"),
    ICAORange(0xC00000, 0xC3FFFF, "Canada", "CA"),
    ICAORange(0xC80000, 0xC87FFF, "New Zealand", "NZ"),
    ICAORange(0xE00000, 0xE3FFFF, "Argentina", "AR"),
    ICAORange(0xE40000, 0xE7FFFF, "Brazil", "BR"),
    ICAORange(0xE80000, 0xE80FFF, "Chile", "CL"),
    ICAORange(0x0D0000, 0x0D7FFF, "Mexico", "MX"),
    ICAORange(0xA00000, 0xADF7C7, "United States", "US", False),
    ICAORange(0xADF7C8, 0xAFFFFF, "United States (Military)", "US", True),
    ICAORange(0x43C000, 0x43CFFF, "United Kingdom (Military)", "GB", True),
    ICAORange(0x3EA000, 0x3EBFFF, "Germany (Military)", "DE", True),
    ICAORange(0x3B7000, 0x3BFFFF, "France (Military)", "FR", True),
)

_N_CHARSET = "ABCDEFGHJKLMNPQRSTUVWXYZ"  # 24 letters (no I, O)


def lookup_icao_country(hex_icao: str) -> tuple[str, str, bool]:
    """Return (country_name, iso2, is_military_block) for an ICAO hex string."""
    clean = hex_icao.strip().lstrip("~").upper()
    try:
        val = int(clean, 16)
    except ValueError:
        return ("Unknown", "--", False)

    # Check military sub-ranges first because they are narrower
    for entry in _ICAO_RANGES:
        if entry.is_military_hint and entry.start <= val <= entry.end:
            return (entry.country, entry.iso2, True)
    for entry in _ICAO_RANGES:
        if entry.start <= val <= entry.end:
            return (entry.country, entry.iso2, entry.is_military_hint)
    return ("International / Unassigned", "--", False)


def us_n_number_from_icao(hex_icao: str) -> str | None:
    """Algorithmically convert US civil ICAO hex (A00001..AADF7C7) to FAA N-Number."""
    clean = hex_icao.strip().lstrip("~").upper()
    try:
        icao = int(clean, 16)
    except ValueError:
        return None
    if not (0xA00001 <= icao <= 0xADF7C7):
        return None

    offset = icao - 0xA00001
    d1 = offset // 101711 + 1
    rem1 = offset % 101711
    reg = f"N{d1}"

    if rem1 == 0:
        return reg

    # Second digit (0-9) or suffix
    rem1 -= 1
    if rem1 < 600:
        # 1-digit + 2 letters or 1 letter
        l1 = rem1 // 25
        l2 = rem1 % 25
        if l2 == 0:
            return reg + _N_CHARSET[l1]
        return reg + _N_CHARSET[l1] + _N_CHARSET[l2 - 1]

    rem2 = rem1 - 600
    d2 = rem2 // 10111
    rem3 = rem2 % 10111
    reg += str(d2)
    if rem3 == 0:
        return reg

    rem3 -= 1
    if rem3 < 600:
        l1 = rem3 // 25
        l2 = rem3 % 25
        if l2 == 0:
            return reg + _N_CHARSET[l1]
        return reg + _N_CHARSET[l1] + _N_CHARSET[l2 - 1]

    rem4 = rem3 - 600
    d3 = rem4 // 951
    rem5 = rem4 % 951
    reg += str(d3)
    if rem5 == 0:
        return reg

    rem5 -= 1
    if rem5 < 600:
        l1 = rem5 // 25
        l2 = rem5 % 25
        if l2 == 0:
            return reg + _N_CHARSET[l1]
        return reg + _N_CHARSET[l1] + _N_CHARSET[l2 - 1]

    rem6 = rem5 - 600
    d4 = rem6 // 35
    rem7 = rem6 % 35
    reg += str(d4)
    if rem7 == 0:
        return reg
    if rem7 <= 10:
        return reg + str(rem7 - 1)
    return reg + _N_CHARSET[rem7 - 11]
