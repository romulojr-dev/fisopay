"""Opaque statement cursors. Clients must not parse them; we may change the encoding."""

import base64
import binascii

from fisopay.errors import InvalidCursorError

_PREFIX = "e:"


def encode_cursor(entry_id: int) -> str:
    return base64.urlsafe_b64encode(f"{_PREFIX}{entry_id}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
    except (binascii.Error, UnicodeError, ValueError) as exc:
        raise InvalidCursorError() from exc
    if not raw.startswith(_PREFIX) or not raw[len(_PREFIX) :].isdigit():
        raise InvalidCursorError()
    value = int(raw[len(_PREFIX) :])
    if value <= 0:
        raise InvalidCursorError()
    return value
