from collections.abc import Callable

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fisopay.config import get_settings
from fisopay.ledger.transfers import STRATEGY_NAMES
from fisopay.models import Transaction
from tests.conftest import Api


@pytest.fixture(params=[s for s in STRATEGY_NAMES])
def strategy(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Every API behavior must be identical across strategies (sequentially, naive is fine)."""
    monkeypatch.setenv("FISOPAY_TRANSFER_STRATEGY", request.param)
    get_settings.cache_clear()
    yield request.param
    get_settings.cache_clear()


def test_transfer_moves_money(
    api: Api, strategy: str, assert_invariants: Callable[[], None]
) -> None:
    a, b = api.account(funded=50_000), api.account(funded=10_000)
    txn = api.transfer(a, b, 20_000, expect=201).json()
    assert txn["type"] == "transfer"
    assert sorted((e["account_id"], e["amount"]) for e in txn["entries"]) == [
        (a, -20_000),
        (b, 20_000),
    ]
    assert (api.balance(a), api.balance(b)) == (30_000, 30_000)
    assert_invariants()


def test_transfer_entire_balance(api: Api, strategy: str) -> None:
    a, b = api.account(funded=500), api.account()
    api.transfer(a, b, 500, expect=201)
    assert api.balance(a) == 0


def test_insufficient_funds_writes_nothing(api: Api, strategy: str, session: Session) -> None:
    a, b = api.account(funded=100), api.account()
    r = api.transfer(a, b, 101, expect=422)
    assert r.json()["error"]["code"] == "insufficient_funds"
    assert (api.balance(a), api.balance(b)) == (100, 0)
    assert session.scalar(select(func.count()).where(Transaction.type == "transfer")) == 0


def test_same_account(api: Api, strategy: str) -> None:
    a = api.account(funded=100)
    assert api.transfer(a, a, 1, expect=422).json()["error"]["code"] == "same_account"


@pytest.mark.parametrize("which", ["from", "to"])
def test_unknown_account(api: Api, strategy: str, which: str) -> None:
    a = api.account(funded=100)
    src, dst = (999999, a) if which == "from" else (a, 999999)
    assert api.transfer(src, dst, 1, expect=404).json()["error"]["code"] == "account_not_found"


def test_cannot_transfer_from_system_account(api: Api, strategy: str) -> None:
    a = api.account()
    assert api.transfer(1, a, 1, expect=404).json()["error"]["code"] == "account_not_found"


def test_transfer_validation(api: Api) -> None:
    a, b = api.account(funded=100), api.account()
    assert api.transfer(a, b, 1.5).status_code == 422
    assert api.transfer(a, b, 0).status_code == 422
