from __future__ import annotations

from dataclasses import dataclass


ACTIVE_RESPONSE_FIELDS = [1, 2, 3, 7, 11, 12, 13, 24, 39, 41, 60, 108, 109, 117]


@dataclass
class ParsedField:
    value: str
    raw: bytes


@dataclass
class ParsedMessage:
    tcp_prefix: bytes
    mti: bytes
    bitmap_primary: bytes
    bitmap_secondary: bytes
    fields: dict[int, ParsedField]


def _bcd_to_str(raw: bytes) -> str:
    return "".join(f"{(b >> 4) & 0x0F}{b & 0x0F}" for b in raw)


def _int_to_bcd_2bytes(number: int) -> bytes:
    if not 0 <= number <= 9999:
        raise ValueError("Longitud BCD fuera de rango")
    digits = f"{number:04d}"
    return bytes(
        [
            (int(digits[0]) << 4) | int(digits[1]),
            (int(digits[2]) << 4) | int(digits[3]),
        ]
    )


def _bits_to_bytes(fields: list[int]) -> tuple[bytes, bytes]:
    bitmap = 0
    for field_number in fields:
        bitmap |= 1 << (128 - field_number)
    bitmap_bytes = bitmap.to_bytes(16, "big")
    return bitmap_bytes[:8], bitmap_bytes[8:]


def parse_message(data: bytes) -> ParsedMessage:
    tcp_prefix = data[0:2]
    mti = data[4:6]
    bitmap_primary = data[6:14]
    bitmap_secondary = data[14:22]
    body = data[22:]

    bits = "".join(f"{byte:08b}" for byte in bitmap_primary + bitmap_secondary)
    active_fields = [i + 1 for i, bit in enumerate(bits) if bit == "1"]

    fields: dict[int, ParsedField] = {}
    cursor = 0

    def take(length: int) -> bytes:
        nonlocal cursor
        chunk = body[cursor : cursor + length]
        cursor += length
        return chunk

    if 2 in active_fields:
        raw = take(6)
        fields[2] = ParsedField(raw[2:].hex().upper(), raw)
    if 3 in active_fields:
        raw = take(3)
        fields[3] = ParsedField(_bcd_to_str(raw), raw)
    if 7 in active_fields:
        raw = take(5)
        fields[7] = ParsedField(_bcd_to_str(raw), raw)
    if 11 in active_fields:
        raw = take(3)
        fields[11] = ParsedField(_bcd_to_str(raw), raw)
    if 12 in active_fields:
        raw = take(3)
        fields[12] = ParsedField(_bcd_to_str(raw), raw)
    if 13 in active_fields:
        raw = take(2)
        fields[13] = ParsedField(_bcd_to_str(raw), raw)
    if 24 in active_fields:
        raw = take(2)
        fields[24] = ParsedField(_bcd_to_str(raw), raw)
    if 41 in active_fields:
        raw = take(8)
        fields[41] = ParsedField(raw.decode("ascii", errors="ignore").strip(), raw)
    if 60 in active_fields:
        raw = take(26)
        fields[60] = ParsedField(raw.hex().upper(), raw)
    if 108 in active_fields:
        raw_length = take(2)
        length = int(_bcd_to_str(raw_length))
        raw_data = take(length)
        fields[108] = ParsedField(raw_data.decode("ascii", errors="ignore"), raw_length + raw_data)
    if 109 in active_fields:
        raw_length = take(2)
        length = int(_bcd_to_str(raw_length))
        raw_data = take(length)
        fields[109] = ParsedField(raw_data.decode("ascii", errors="ignore"), raw_length + raw_data)
    if 117 in active_fields:
        raw_length = take(2)
        length = int(_bcd_to_str(raw_length))
        raw_data = take(length)
        fields[117] = ParsedField(raw_data.decode("ascii", errors="ignore"), raw_length + raw_data)

    return ParsedMessage(
        tcp_prefix=tcp_prefix,
        mti=mti,
        bitmap_primary=bitmap_primary,
        bitmap_secondary=bitmap_secondary,
        fields=fields,
    )


def build_response(message: ParsedMessage, field_109_payload: str, result_code_39: str = "00") -> bytes:
    response_fields: dict[int, bytes] = {}

    for field_no in (2, 3, 7, 11, 12, 13, 24, 41, 60, 108, 117):
        if field_no in message.fields:
            response_fields[field_no] = message.fields[field_no].raw

    response_fields[39] = result_code_39.encode("ascii")
    payload_109 = field_109_payload.encode("ascii")
    response_fields[109] = _int_to_bcd_2bytes(len(payload_109)) + payload_109

    bitmap_primary, bitmap_secondary = _bits_to_bytes(ACTIVE_RESPONSE_FIELDS)

    body = bytearray()
    for field_no in sorted(response_fields):
        body.extend(response_fields[field_no])

    iso_payload = b"\x02\x10" + bitmap_primary + bitmap_secondary + bytes(body)
    return message.tcp_prefix + len(iso_payload).to_bytes(2, "big") + iso_payload
