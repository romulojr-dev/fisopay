from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fisopay.models import IdempotencyKey, Transaction
from tests.conftest import Api, new_key


def _count(session: Session, type_: str) -> int:
    return session.scalar(select(func.count()).where(Transaction.type == type_))


def test_missing_key_is_rejected(api: Api) -> None:
    a = api.account()
    r = api.client.post("/deposits", json={"account_id": a, "amount": 100})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "idempotency_key_required"


def test_oversized_key_is_rejected(api: Api) -> None:
    r = api.deposit(api.account(), 100, key="k" * 256)
    assert r.status_code == 400


def test_retry_replays_original_response(api: Api, session: Session) -> None:
    a = api.account()
    key = new_key()
    first = api.deposit(a, 100, key=key, expect=201)
    second = api.deposit(a, 100, key=key, expect=201)
    assert second.json() == first.json()
    assert second.headers["Idempotent-Replayed"] == "true"
    assert "Idempotent-Replayed" not in first.headers
    assert api.balance(a) == 100
    assert _count(session, "deposit") == 1


def test_same_key_different_body_is_rejected(api: Api) -> None:
    a = api.account()
    key = new_key()
    api.deposit(a, 100, key=key, expect=201)
    r = api.deposit(a, 200, key=key, expect=422)
    assert r.json()["error"]["code"] == "idempotency_key_reused"
    assert api.balance(a) == 100


def test_keys_are_scoped_per_endpoint(api: Api) -> None:
    a, b = api.account(), api.account()
    key = new_key()
    api.deposit(a, 100, key=key, expect=201)
    api.transfer(a, b, 50, key=key, expect=201)  # same key, different endpoint: independent


def test_business_errors_are_stored_and_replayed(api: Api) -> None:
    a, b = api.account(funded=100), api.account()
    key = new_key()
    first = api.transfer(a, b, 500, key=key, expect=422)
    # Even after the account is funded, the retry gets the original answer.
    api.deposit(a, 1_000, expect=201)
    second = api.transfer(a, b, 500, key=key, expect=422)
    assert second.json() == first.json()
    assert second.headers["Idempotent-Replayed"] == "true"
    assert api.balance(b) == 0


def test_validation_errors_are_not_stored(api: Api, session: Session) -> None:
    a = api.account()
    key = new_key()
    api.deposit(a, -5, key=key, expect=422)
    assert session.scalar(select(func.count()).select_from(IdempotencyKey)) == 0
    api.deposit(a, 5, key=key, expect=201)  # key is still usable


def test_reversal_is_idempotent(api: Api, session: Session) -> None:
    txn = api.deposit(api.account(), 100, expect=201).json()
    key = new_key()
    first = api.reverse(txn["id"], key=key, expect=201)
    second = api.reverse(txn["id"], key=key, expect=201)
    assert first.json() == second.json()
    assert _count(session, "reversal") == 1
