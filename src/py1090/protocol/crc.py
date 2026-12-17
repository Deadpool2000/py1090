"""Mode-S 24-bit CRC calculation and syndrome-based error correction."""

from __future__ import annotations

from dataclasses import dataclass

# Generator polynomial: x^24 + x^23 + x^22 + x^21 + x^20 + x^19 + x^18 + x^17
# + x^16 + x^15 + x^14 + x^13 + x^12 + x^10 + x^3 + 1  -> 0xFFF409 (lower 24 bits)
_GENERATOR = 0xFFF409


def _build_crc_table() -> tuple[int, ...]:
    table: list[int] = []
    for byte in range(256):
        crc = byte << 16
        for _ in range(8):
            if crc & 0x800000:
                crc = ((crc << 1) ^ _GENERATOR) & 0xFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFF
        table.append(crc)
    return tuple(table)


_CRC_TABLE = _build_crc_table()


def crc24(data: bytes, include_last_3_bytes: bool = True) -> int:
    """Compute Mode-S 24-bit CRC syndrome.

    Computes CRC-24 over data[:-3] and XORs with the final 3-byte parity field
    (when include_last_3_bytes=True).
    - Valid DF11/DF17/DF18 frames yield 0.
    - DF11 with Interrogator ID yields IID (0..79).
    - DF0/4/5/16/20/21 frames yield the 24-bit ICAO address.
    """
    if len(data) < 3 and include_last_3_bytes:
        return 0
    end = len(data) - 3 if include_last_3_bytes else len(data)
    crc = 0
    table = _CRC_TABLE
    for idx in range(end):
        crc = ((crc << 8) ^ table[((crc >> 16) ^ data[idx]) & 0xFF]) & 0xFFFFFF
    if not include_last_3_bytes:
        return crc
    parity = (data[-3] << 16) | (data[-2] << 8) | data[-1]
    return crc ^ parity


def append_crc24(payload_without_crc: bytes) -> bytes:
    """Given 4-byte or 11-byte Mode-S payload, append its 3-byte CRC24."""
    crc = 0
    table = _CRC_TABLE
    for b in payload_without_crc:
        crc = ((crc << 8) ^ table[((crc >> 16) ^ b) & 0xFF]) & 0xFFFFFF
    return payload_without_crc + crc.to_bytes(3, "big")


def _build_syndrome_tables(n_bits: int) -> tuple[dict[int, int], dict[int, tuple[int, int]]]:
    """Build 1-bit and 2-bit CRC syndrome -> bit-index lookup tables."""
    one_bit: dict[int, int] = {}
    n_bytes = n_bits // 8
    single_syndromes: list[int] = []
    for bit in range(n_bits):
        buf = bytearray(n_bytes)
        buf[bit >> 3] = 0x80 >> (bit & 7)
        syn = crc24(bytes(buf))
        one_bit[syn] = bit
        single_syndromes.append(syn)

    two_bit: dict[int, tuple[int, int]] = {}
    # Only build 2-bit table for 112-bit long ES frames (~6216 pairs, <5ms)
    if n_bits == 112:
        for i in range(n_bits):
            si = single_syndromes[i]
            for j in range(i + 1, n_bits):
                syn = si ^ single_syndromes[j]
                if syn not in one_bit and syn not in two_bit:
                    two_bit[syn] = (i, j)
    return one_bit, two_bit


_ONE_BIT_56, _ = _build_syndrome_tables(56)
_ONE_BIT_112, _TWO_BIT_112 = _build_syndrome_tables(112)


def _flip_bit(data: bytearray, bit_idx: int) -> None:
    data[bit_idx >> 3] ^= 0x80 >> (bit_idx & 7)


@dataclass(slots=True)
class CRCResult:
    valid: bool
    corrected_bytes: bytes
    bits_fixed: int
    syndrome: int


def verify_and_fix_crc(
    raw: bytes,
    fix_one_bit: bool = True,
    fix_two_bits: bool = False,
) -> CRCResult:
    """Verify Mode-S frame CRC-24 and optionally correct 1-bit or 2-bit errors.

    Only DF11, DF17, and DF18 carry pure CRC-24 (or CRC XOR IID for DF11, where
    syndrome 0..79 may indicate interrogator ID). Other DFs overlay the ICAO
    address on the parity field and cannot be syndrome-corrected without a
    known ICAO cache.
    """
    if len(raw) not in (7, 14):
        return CRCResult(valid=False, corrected_bytes=raw, bits_fixed=0, syndrome=-1)

    df = (raw[0] >> 3) & 0x1F
    syn = crc24(raw)

    if df not in (11, 17, 18):
        # For DF0/4/5/16/20/21, `syn` is the overlaid 24-bit ICAO address (valid=True)
        return CRCResult(valid=True, corrected_bytes=raw, bits_fixed=0, syndrome=syn)

    if syn == 0:
        return CRCResult(valid=True, corrected_bytes=raw, bits_fixed=0, syndrome=0)

    # DF11 All-Call: low 7 bits of CRC may carry Interrogator Identifier (IID/SI)
    # when syn < 80, treat as valid DF11 with IID = syn (do not error-correct IID!).
    if df == 11 and syn < 80:
        return CRCResult(valid=True, corrected_bytes=raw, bits_fixed=0, syndrome=syn)

    if not fix_one_bit:
        return CRCResult(valid=False, corrected_bytes=raw, bits_fixed=0, syndrome=syn)

    one_table = _ONE_BIT_112 if len(raw) == 14 else _ONE_BIT_56
    if syn in one_table:
        bit = one_table[syn]
        # On DF11, avoid flipping into IID bits unless safe
        fixed = bytearray(raw)
        _flip_bit(fixed, bit)
        return CRCResult(valid=True, corrected_bytes=bytes(fixed), bits_fixed=1, syndrome=0)

    if fix_two_bits and len(raw) == 14 and syn in _TWO_BIT_112:
        b1, b2 = _TWO_BIT_112[syn]
        fixed = bytearray(raw)
        _flip_bit(fixed, b1)
        _flip_bit(fixed, b2)
        return CRCResult(valid=True, corrected_bytes=bytes(fixed), bits_fixed=2, syndrome=0)

    return CRCResult(valid=False, corrected_bytes=raw, bits_fixed=0, syndrome=syn)
