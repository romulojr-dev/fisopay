"""Each invariant must catch the corruption it exists for.

A checker that never fails proves nothing.

Corruption is injected with raw INSERTs/UPDATEs, which is exactly what a buggy code path would do.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from fisopay import invariants
from fisopay.ledger.accounts import create_account
from fisopay.ledger.deposits import deposit
from fisopay.ledger.reversals import reverse_transaction
from fisopay.ledger.transfers import transfer_locking


def _names(session: Session) -> set[str]:
    return {v.invariant for v in invariants.check(session)}


@pytest.fixture
def ledger(session: Session) -> dict[str, int]:
    a = create_account(session, "A")
    b = create_account(session, "B")
    deposit(session, a.id, 1_000)
    txn = transfer_locking(session, a.id, b.id, 300)
    reverse_transaction(session, txn.id)
    transfer_locking(session, a.id, b.id, 100)
    session.commit()
    return {"a": a.id, "b": b.id}


def test_clean_ledger_has_no_violations(session: Session, ledger: dict[str, int]) -> None:
    assert invariants.check(session) == []


def _txn(session: Session, type_: str, reverses: int | None = None) -> int:
    return session.scalar(
        text(
            "INSERT INTO transactions (type, reverses_transaction_id) VALUES (:t, :r) RETURNING id"
        ),
        {"t": type_, "r": reverses},
    )


def _entry(session: Session, txn: int, account: int, amount: int) -> None:
    session.execute(
        text("INSERT INTO entries (transaction_id, account_id, amount) VALUES (:t, :a, :m)"),
        {"t": txn, "a": account, "m": amount},
    )


def test_unbalanced_transaction(session: Session, ledger: dict[str, int]) -> None:
    txn = _txn(session, "transfer")
    _entry(session, txn, ledger["a"], -10)
    _entry(session, txn, ledger["b"], 9)
    assert {"transaction_balanced", "ledger_balanced"} <= _names(session)


def test_transaction_without_entries(session: Session, ledger: dict[str, int]) -> None:
    # Sums to zero trivially, but a transaction with < 2 legs moved no money: still a bug.
    _txn(session, "deposit")
    assert _names(session) == {"transaction_balanced"}


def test_cached_balance_drift(session: Session, ledger: dict[str, int]) -> None:
    session.execute(
        text("UPDATE accounts SET balance = balance + 1 WHERE id = :id"), {"id": ledger["b"]}
    )
    assert _names(session) == {"cached_balance_matches"}


def test_overdraft_by_entries(session: Session, ledger: dict[str, int]) -> None:
    txn = _txn(session, "transfer")
    _entry(session, txn, ledger["b"], -5_000)
    _entry(session, txn, ledger["a"], 5_000)
    assert "no_negative_user_balance" in _names(session)


def test_reversal_must_mirror_original(session: Session, ledger: dict[str, int]) -> None:
    original = _txn(session, "transfer")
    _entry(session, original, ledger["a"], -50)
    _entry(session, original, ledger["b"], 50)
    bad = _txn(session, "reversal", reverses=original)
    _entry(session, bad, ledger["a"], 40)
    _entry(session, bad, ledger["b"], -40)
    assert "reversal_mirrors_original" in _names(session)


def test_cli_exit_codes(
    session: Session, ledger: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert invariants.main() == 0
    assert "OK" in capsys.readouterr().out
    session.execute(text("UPDATE accounts SET balance = 1 WHERE id = :id"), {"id": ledger["b"]})
    session.commit()
    assert invariants.main() == 1
    assert "cached_balance_matches" in capsys.readouterr().out
