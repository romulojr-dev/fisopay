import pytest
from hypothesis import given
from hypothesis import strategies as st

from fisopay.errors import InvalidCursorError
from fisopay.ledger.cursor import decode_cursor, encode_cursor


@given(st.integers(min_value=1, max_value=2**63 - 1))
def test_cursor_round_trips(entry_id: int) -> None:
    assert decode_cursor(encode_cursor(entry_id)) == entry_id


def test_cursor_is_opaque() -> None:
    assert "42" not in encode_cursor(42)


@pytest.mark.parametrize("bad", ["", "!!!", "not-base64-at-all", "ZTo=", "ZTphYmM", "eDox", "ZTow"])
def test_garbage_cursor_is_rejected(bad: str) -> None:
    # "ZTo=" = "e:", "ZTphYmM" = "e:abc", "eDox" = "x:1", "ZTow" = "e:0"
    with pytest.raises(InvalidCursorError):
        decode_cursor(bad)
