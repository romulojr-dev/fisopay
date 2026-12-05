"""The database itself enforces the rules that matter most, even if app code is wrong."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fisopay.ledger.accounts import create_account
from fisopay.ledger.deposits import deposit


def test_cash_in_is_seeded(session: Session) -> None:
    row = session.execute(
        text("SELECT kind, balance FROM accounts WHERE owner_name='cash_in'")
    ).one()
    assert row == ("system", 0)


def test_user_balance_cannot_be_negative(session: Session) -> None:
    account = create_account(session, "Maria")
    session.commit()
    with pytest.raises(IntegrityError, match="ck_accounts_user_balance"):
        session.execute(text("UPDATE accounts SET balance = -1 WHERE id = :id"), {"id": account.id})


def test_system_account_may_go_negative(session: Session) -> None:
    session.execute(text("UPDATE accounts SET balance = -500 WHERE owner_name = 'cash_in'"))


def _one_entry(session: Session) -> int:
    account = create_account(session, "Maria")
    deposit(session, account.id, 1000)
    session.commit()
    return session.scalar(text("SELECT id FROM entries LIMIT 1"))


def test_entries_cannot_be_updated(session: Session) -> None:
    entry_id = _one_entry(session)
    with pytest.raises(IntegrityError, match="immutable"):
        session.execute(text("UPDATE entries SET amount = 1 WHERE id = :id"), {"id": entry_id})


def test_entries_cannot_be_deleted(session: Session) -> None:
    entry_id = _one_entry(session)
    with pytest.raises(IntegrityError, match="immutable"):
        session.execute(text("DELETE FROM entries WHERE id = :id"), {"id": entry_id})


def test_zero_amount_entry_rejected(session: Session) -> None:
    _one_entry(session)
    with pytest.raises(IntegrityError, match="ck_entries_amount_nonzero"):
        session.execute(
            text("INSERT INTO entries (transaction_id, account_id, amount) SELECT 1, 1, 0")
        )


def test_transaction_can_be_reversed_only_once(session: Session) -> None:
    _one_entry(session)
    session.execute(
        text("INSERT INTO transactions (type, reverses_transaction_id) VALUES ('reversal', 1)")
    )
    with pytest.raises(IntegrityError, match="reverses_transaction_id"):
        session.execute(
            text("INSERT INTO transactions (type, reverses_transaction_id) VALUES ('reversal', 1)")
        )
