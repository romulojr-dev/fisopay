"""Unit of work: one DB transaction, optional isolation level, optional retries.

Retrying must redo the *whole* transaction, which is why retries live here and not inside a
strategy: under SERIALIZABLE, Postgres aborts the transaction, so every statement in it
(including the idempotency-key claim) has to run again on a fresh snapshot.
"""

import random
import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from fisopay.db import SessionFactory

# serialization_failure, deadlock_detected
RETRYABLE_SQLSTATES = frozenset({"40001", "40P01"})


def is_retryable(exc: BaseException) -> bool:
    return (
        isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) in RETRYABLE_SQLSTATES
    )


@dataclass(frozen=True)
class UnitOfWorkResult[T]:
    value: T
    retries: int


def run_in_transaction[T](
    session_factory: SessionFactory,
    work: Callable[[Session], T],
    *,
    isolation_level: str | None = None,
    max_attempts: int = 1,
    backoff_base_s: float = 0.002,
    backoff_cap_s: float = 0.25,
) -> UnitOfWorkResult[T]:
    """Run `work` in a fresh session and commit. Retries on serialization failure/deadlock.

    `work` should return plain data (or objects that stay readable after commit). Any exception
    rolls the transaction back. Non-retryable ones propagate unchanged.
    """
    for attempt in range(1, max_attempts + 1):
        with session_factory() as session:
            try:
                if isolation_level:
                    # Must be set before the first statement of the transaction.
                    session.connection(execution_options={"isolation_level": isolation_level})
                value = work(session)
                session.commit()
                return UnitOfWorkResult(value, retries=attempt - 1)
            except Exception as exc:
                session.rollback()
                if attempt < max_attempts and is_retryable(exc):
                    # Jittered exponential backoff so retries don't collide again in lockstep.
                    time.sleep(random.uniform(0, min(backoff_cap_s, backoff_base_s * 2**attempt)))
                    continue
                raise
    raise AssertionError("unreachable")  # pragma: no cover
