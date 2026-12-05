"""Four ways to move money between two accounts: one broken, three correct.

All share the signature `(session, from_id, to_id, amount) -> Transaction` and never commit.
A `Strategy` pairs that function with the isolation level and retry policy it needs, because
for `serializable` the correctness comes from *how the transaction runs*, not from the code.

Every strategy writes the same entries, so the entries are always right. What breaks under
the naive strategy is the *cached balance* and the funds check that relies on it.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from fisopay.config import StrategyName
from fisopay.db import SessionFactory
from fisopay.errors import AccountNotFoundError, InsufficientFundsError, SameAccountError
from fisopay.ledger.accounts import lock_accounts
from fisopay.ledger.posting import post_transaction
from fisopay.ledger.uow import run_in_transaction
from fisopay.models import Account, Transaction

# Hot accounts under SERIALIZABLE conflict constantly. Measured with 5 accounts and 32 threads:
# ~4 retries per transfer on average, and with only 30 attempts ~1% of transfers still starved
# (lost the race 30 times in a row). Each attempt is cheap, so the budget is generous. The price
# shows up as latency and throughput instead (see scripts/bench.py).
SERIALIZABLE_MAX_ATTEMPTS = 100

TransferFn = Callable[[Session, int, int, int], Transaction]


def _check_distinct(from_id: int, to_id: int) -> None:
    if from_id == to_id:
        raise SameAccountError()


def _post_transfer(session: Session, from_id: int, to_id: int, amount: int) -> Transaction:
    return post_transaction(session, "transfer", [(from_id, -amount), (to_id, amount)])


# --- 1. naive: BROKEN on purpose ---------------------------------------------------------------


def transfer_read_check_write(
    session: Session, from_id: int, to_id: int, amount: int, *, race_window_ms: int = 0
) -> Transaction:
    """Read balances without locks, check in Python, write back the value we computed.

    Under READ COMMITTED, two concurrent transfers both read balance=100, both pass the check,
    and both write their own result. One update is lost. That money is created or destroyed
    in the cached balance, and the funds check can approve an overdraft against SUM(entries).

    Under SERIALIZABLE (see `serializable` below), this exact code is correct: Postgres
    detects the conflict and aborts one transaction, which we retry.
    """
    _check_distinct(from_id, to_id)
    rows = session.execute(
        select(Account.id, Account.balance).where(
            Account.id.in_((from_id, to_id)), Account.kind == "user"
        )
    ).all()
    balances = dict(rows)
    if len(balances) != 2:
        raise AccountNotFoundError()
    if balances[from_id] < amount:
        raise InsufficientFundsError()

    if race_window_ms:  # demo knob only; see SPEC "Decisions"
        time.sleep(race_window_ms / 1000)

    new_balances = {from_id: balances[from_id] - amount, to_id: balances[to_id] + amount}
    # Ascending id order so the only bug on display is the lost update, not deadlocks.
    for account_id in sorted(new_balances):
        session.execute(
            update(Account).where(Account.id == account_id).values(balance=new_balances[account_id])
        )
    return _post_transfer(session, from_id, to_id, amount)


# --- 2. locking: SELECT ... FOR UPDATE in ascending id order (default) -------------------------


def transfer_locking(session: Session, from_id: int, to_id: int, amount: int) -> Transaction:
    _check_distinct(from_id, to_id)
    # Lock in ascending id order so two opposite transfers (A->B, B->A) can't deadlock.
    locked = lock_accounts(session, (from_id, to_id))
    source, dest = locked.get(from_id), locked.get(to_id)
    if source is None or dest is None or source.kind != "user" or dest.kind != "user":
        raise AccountNotFoundError()
    # Safe: we hold the row locks, so this balance can't change until we commit.
    if source.balance < amount:
        raise InsufficientFundsError()

    txn = _post_transfer(session, from_id, to_id, amount)
    source.balance -= amount
    dest.balance += amount
    session.flush()
    return txn


# --- 3. serializable: the naive code, run at SERIALIZABLE isolation and retried --------------
#      (see STRATEGIES below; the function is transfer_read_check_write without the sleep)


# --- 4. conditional_update: let one UPDATE do the check and the write atomically -------------


def transfer_conditional_update(
    session: Session, from_id: int, to_id: int, amount: int
) -> Transaction:
    """`UPDATE ... SET balance = balance - :amt WHERE balance >= :amt`.

    The check and the write are one atomic statement, and the UPDATE takes the row lock
    itself, so no explicit SELECT FOR UPDATE is needed. Both updates run in ascending id
    order for the same deadlock reason as `locking`. If the debit fails after the credit
    already ran, raising rolls the whole transaction back.
    """
    _check_distinct(from_id, to_id)
    for account_id in sorted((from_id, to_id)):
        if account_id == from_id:
            debited = session.execute(
                update(Account)
                .where(Account.id == from_id, Account.kind == "user", Account.balance >= amount)
                .values(balance=Account.balance - amount)
                .returning(Account.id)
            ).first()
            if debited is None:
                exists = session.scalar(
                    select(Account.id).where(Account.id == from_id, Account.kind == "user")
                )
                raise AccountNotFoundError() if exists is None else InsufficientFundsError()
        else:
            credited = session.execute(
                update(Account)
                .where(Account.id == to_id, Account.kind == "user")
                .values(balance=Account.balance + amount)
                .returning(Account.id)
            ).first()
            if credited is None:
                raise AccountNotFoundError()
    return _post_transfer(session, from_id, to_id, amount)


# --- registry ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Strategy:
    name: StrategyName
    fn: TransferFn
    isolation_level: str | None = None  # None: the server default, READ COMMITTED
    max_attempts: int = 1


def get_strategy(name: StrategyName, *, naive_race_window_ms: int = 0) -> Strategy:
    if name == "naive":
        return Strategy(
            "naive", partial(transfer_read_check_write, race_window_ms=naive_race_window_ms)
        )
    if name == "locking":
        return Strategy("locking", transfer_locking)
    if name == "serializable":
        return Strategy(
            "serializable",
            transfer_read_check_write,
            isolation_level="SERIALIZABLE",
            max_attempts=SERIALIZABLE_MAX_ATTEMPTS,
        )
    if name == "conditional_update":
        return Strategy("conditional_update", transfer_conditional_update)
    raise ValueError(f"unknown transfer strategy: {name}")


STRATEGY_NAMES: tuple[StrategyName, ...] = (
    "naive",
    "locking",
    "serializable",
    "conditional_update",
)


@dataclass(frozen=True)
class TransferResult:
    transaction_id: int
    retries: int


def execute_transfer(
    session_factory: SessionFactory, strategy: Strategy, from_id: int, to_id: int, amount: int
) -> TransferResult:
    """Run one transfer as its own unit of work (used by the concurrency tests and the bench)."""
    result = run_in_transaction(
        session_factory,
        lambda s: strategy.fn(s, from_id, to_id, amount).id,
        isolation_level=strategy.isolation_level,
        max_attempts=strategy.max_attempts,
    )
    return TransferResult(transaction_id=result.value, retries=result.retries)
