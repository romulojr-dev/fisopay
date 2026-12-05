from collections.abc import Callable

from tests.conftest import Api


def test_reverse_transfer_restores_balances(
    api: Api, assert_invariants: Callable[[], None]
) -> None:
    a, b = api.account(funded=1_000), api.account()
    txn = api.transfer(a, b, 400, expect=201).json()
    reversal = api.reverse(txn["id"], expect=201).json()
    assert reversal["type"] == "reversal"
    assert reversal["reverses_transaction_id"] == txn["id"]
    assert sorted((e["account_id"], e["amount"]) for e in reversal["entries"]) == [
        (a, 400),
        (b, -400),
    ]
    assert (api.balance(a), api.balance(b)) == (1_000, 0)
    assert_invariants()


def test_reverse_deposit(api: Api, assert_invariants: Callable[[], None]) -> None:
    a = api.account()
    txn = api.deposit(a, 250, expect=201).json()
    api.reverse(txn["id"], expect=201)
    assert api.balance(a) == 0
    assert_invariants()


def test_cannot_reverse_twice(api: Api) -> None:
    txn = api.deposit(api.account(), 250, expect=201).json()
    api.reverse(txn["id"], expect=201)
    r = api.reverse(txn["id"], expect=409)
    assert r.json()["error"]["code"] == "already_reversed"


def test_cannot_reverse_a_reversal(api: Api) -> None:
    txn = api.deposit(api.account(), 250, expect=201).json()
    reversal = api.reverse(txn["id"], expect=201).json()
    r = api.reverse(reversal["id"], expect=409)
    assert r.json()["error"]["code"] == "cannot_reverse_reversal"


def test_cannot_reverse_if_recipient_spent_it(api: Api) -> None:
    a, b, c = api.account(funded=1_000), api.account(), api.account()
    txn = api.transfer(a, b, 500, expect=201).json()
    api.transfer(b, c, 300, expect=201)
    r = api.reverse(txn["id"], expect=422)
    assert r.json()["error"]["code"] == "insufficient_funds"
    assert (api.balance(a), api.balance(b), api.balance(c)) == (500, 200, 300)


def test_unknown_transaction(api: Api) -> None:
    assert api.reverse(999999, expect=404).json()["error"]["code"] == "transaction_not_found"
