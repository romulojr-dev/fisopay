from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.conftest import Api


def test_deposit_writes_balanced_entries(
    api: Api, session: Session, assert_invariants: Callable[[], None]
) -> None:
    account = api.account()
    r = api.deposit(account, 15075, expect=201)  # ₱150.75
    txn = r.json()
    assert txn["type"] == "deposit"
    assert txn["status"] == "posted"
    amounts = sorted((e["account_id"], e["amount"]) for e in txn["entries"])
    assert amounts == [(1, -15075), (account, 15075)]  # cash_in is id 1
    assert api.balance(account) == 15075
    cash_in = session.scalar(text("SELECT balance FROM accounts WHERE owner_name='cash_in'"))
    assert cash_in == -15075
    assert_invariants()


@pytest.mark.parametrize("amount", [0, -1, 1.5, 150.75, "15075", True, 100_000_000_001, None])
def test_deposit_rejects_bad_amounts(api: Api, amount: object) -> None:
    account = api.account()
    r = api.deposit(account, amount)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


def test_deposit_accepts_max_amount(api: Api) -> None:
    api.deposit(api.account(), 100_000_000_000, expect=201)


def test_deposit_to_unknown_account(api: Api) -> None:
    r = api.deposit(999999, 100)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "account_not_found"


def test_deposit_to_system_account_is_rejected(api: Api) -> None:
    assert api.deposit(1, 100).status_code == 404
