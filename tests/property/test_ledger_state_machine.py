"""Model-based testing: Hypothesis generates random sequences of API calls and checks the real
system against a tiny in-memory model after every step.

Hand-written tests check the cases we thought of. This checks sequences nobody thought of,
e.g. "deposit, transfer, reverse the deposit, replay the transfer with its old key". When it
finds a failure, Hypothesis shrinks it to the shortest sequence that still fails.

    docker compose run --rm dev uv run pytest tests/property --hypothesis-profile=deep
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import strategies as st
from hypothesis.stateful import (
    Bundle,
    RuleBasedStateMachine,
    consumes,
    invariant,
    multiple,
    rule,
)
from sqlalchemy import select

from fisopay import admin
from fisopay.db import get_engine, get_session_factory
from fisopay.invariants import check
from fisopay.main import app
from fisopay.models import Account

pytestmark = pytest.mark.slow

amounts = st.integers(min_value=1, max_value=200_000)


@dataclass
class ModelTxn:
    type: str
    legs: list[tuple[int, int]]  # (account_id, signed amount); cash_in legs omitted
    reversed: bool = False


@dataclass
class SentRequest:
    method_path: str
    json: dict[str, Any] | None
    key: str
    status: int
    body: dict[str, Any]


@dataclass
class Model:
    balances: dict[int, int] = field(default_factory=dict)
    txns: dict[int, ModelTxn] = field(default_factory=dict)


class LedgerMachine(RuleBasedStateMachine):
    accounts = Bundle("accounts")
    transactions = Bundle("transactions")
    requests = Bundle("requests")

    def __init__(self) -> None:
        super().__init__()
        admin.reset(get_engine())
        self.client = TestClient(app)
        self.model = Model()

    def _post(self, path: str, json: dict[str, Any] | None, key: str | None = None) -> SentRequest:
        key = key or str(uuid.uuid4())
        r = self.client.post(path, json=json, headers={"Idempotency-Key": key})
        return SentRequest(path, json, key, r.status_code, r.json())

    def _record(self, sent: SentRequest) -> Any:
        if sent.status == 201:
            return multiple(sent.body["id"])
        return multiple()

    # --- rules -------------------------------------------------------------------------------

    @rule(target=accounts)
    def create_account(self) -> int:
        r = self.client.post("/accounts", json={"owner_name": "prop"})
        assert r.status_code == 201
        account_id = r.json()["id"]
        self.model.balances[account_id] = 0
        return account_id

    @rule(target=requests, account=accounts, amount=amounts)
    def deposit(self, account: int, amount: int) -> SentRequest:
        sent = self._post("/deposits", {"account_id": account, "amount": amount})
        assert sent.status == 201, sent.body
        self.model.balances[account] += amount
        self.model.txns[sent.body["id"]] = ModelTxn("deposit", [(account, amount)])
        return sent

    @rule(target=requests, src=accounts, dst=accounts, amount=amounts)
    def transfer(self, src: int, dst: int, amount: int) -> SentRequest:
        sent = self._post(
            "/transfers", {"from_account_id": src, "to_account_id": dst, "amount": amount}
        )
        if src == dst:
            assert sent.status == 422 and sent.body["error"]["code"] == "same_account"
        elif self.model.balances[src] < amount:
            assert sent.status == 422 and sent.body["error"]["code"] == "insufficient_funds"
        else:
            assert sent.status == 201, sent.body
            self.model.balances[src] -= amount
            self.model.balances[dst] += amount
            self.model.txns[sent.body["id"]] = ModelTxn("transfer", [(src, -amount), (dst, amount)])
        return sent

    @rule(target=transactions, sent=requests)
    def remember_transaction(self, sent: SentRequest) -> Any:
        return self._record(sent)

    @rule(target=requests, txn_id=transactions)
    def reverse(self, txn_id: int) -> SentRequest:
        sent = self._post(f"/transactions/{txn_id}/reverse", None)
        txn = self.model.txns.get(txn_id)
        assert txn is not None
        if txn.type == "reversal":
            assert sent.status == 409 and sent.body["error"]["code"] == "cannot_reverse_reversal"
        elif txn.reversed:
            assert sent.status == 409 and sent.body["error"]["code"] == "already_reversed"
        elif any(self.model.balances[acct] - amount < 0 for acct, amount in txn.legs):
            assert sent.status == 422 and sent.body["error"]["code"] == "insufficient_funds"
        else:
            assert sent.status == 201, sent.body
            txn.reversed = True
            for acct, amount in txn.legs:
                self.model.balances[acct] -= amount
            self.model.txns[sent.body["id"]] = ModelTxn("reversal", [(a, -m) for a, m in txn.legs])
        return sent

    @rule(sent=consumes(requests))
    def replay_with_same_key(self, sent: SentRequest) -> None:
        """A client retry: same key and body. Must return the stored response, move nothing."""
        before = dict(self.model.balances)
        replay = self._post(sent.method_path, sent.json, key=sent.key)
        assert replay.status == sent.status
        assert replay.body == sent.body
        assert self.model.balances == before

    # --- invariants, checked after every step ------------------------------------------------

    @invariant()
    def balances_match_model(self) -> None:
        with get_session_factory()() as s:
            actual = dict(
                s.execute(select(Account.id, Account.balance).where(Account.kind == "user")).all()
            )
        assert actual == self.model.balances

    @invariant()
    def ledger_invariants_hold(self) -> None:
        with get_session_factory()() as s:
            assert check(s) == []

    def teardown(self) -> None:
        self.client.close()


TestLedgerStateMachine = LedgerMachine.TestCase
