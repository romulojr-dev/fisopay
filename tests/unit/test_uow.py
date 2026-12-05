import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from fisopay.db import SessionFactory
from fisopay.ledger.uow import is_retryable, run_in_transaction
from fisopay.models import Account


class FakeSerializationFailure(Exception):
    sqlstate = "40001"


def _serialization_error() -> DBAPIError:
    return DBAPIError("UPDATE ...", {}, FakeSerializationFailure("could not serialize access"))


def test_retryable_sqlstates() -> None:
    assert is_retryable(_serialization_error())
    assert not is_retryable(ValueError("nope"))


def test_retries_then_succeeds(session_factory: SessionFactory) -> None:
    attempts = []

    def work(s: Session) -> str:
        attempts.append(1)
        s.add(Account(owner_name=f"attempt {len(attempts)}", kind="user", balance=0))
        s.flush()
        if len(attempts) < 3:
            raise _serialization_error()
        return "done"

    result = run_in_transaction(session_factory, work, max_attempts=5, backoff_base_s=0)
    assert result.value == "done"
    assert result.retries == 2
    with session_factory() as s:
        # Only the successful attempt's write survived: failed attempts rolled back fully.
        names = s.scalars(select(Account.owner_name).where(Account.kind == "user")).all()
    assert names == ["attempt 3"]


def test_exhausted_retries_raise_and_leave_no_writes(session_factory: SessionFactory) -> None:
    def work(s: Session) -> None:
        s.add(Account(owner_name="never", kind="user", balance=0))
        s.flush()
        raise _serialization_error()

    with pytest.raises(DBAPIError):
        run_in_transaction(session_factory, work, max_attempts=3, backoff_base_s=0)
    with session_factory() as s:
        assert (
            s.scalar(select(func.count()).select_from(Account).where(Account.kind == "user")) == 0
        )


def test_non_retryable_errors_are_not_retried(session_factory: SessionFactory) -> None:
    calls = []

    def work(s: Session) -> None:
        calls.append(1)
        raise ValueError("business logic bug")

    with pytest.raises(ValueError):
        run_in_transaction(session_factory, work, max_attempts=5)
    assert len(calls) == 1


def test_isolation_level_is_applied(session_factory: SessionFactory) -> None:
    result = run_in_transaction(
        session_factory,
        lambda s: s.scalar(text("SHOW transaction_isolation")),
        isolation_level="SERIALIZABLE",
    )
    assert result.value == "serializable"
