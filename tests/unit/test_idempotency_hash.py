from fisopay.idempotency import request_hash


def test_hash_ignores_key_order() -> None:
    assert request_hash({"a": 1, "b": 2}) == request_hash({"b": 2, "a": 1})


def test_hash_changes_with_values() -> None:
    assert request_hash({"amount": 100}) != request_hash({"amount": 101})
