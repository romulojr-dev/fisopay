"""Random concurrent transfer load. Shared by the concurrency tests and scripts/bench.py.

Each worker thread runs one transfer per unit of work, and each unit of work checks out its own
connection from the pool. That's real parallelism inside Postgres, not Python taking turns
on one connection.
"""

import random
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from sqlalchemy import func, select

from fisopay.db import SessionFactory
from fisopay.errors import InsufficientFundsError
from fisopay.ledger.accounts import create_account
from fisopay.ledger.deposits import deposit
from fisopay.ledger.transfers import Strategy, execute_transfer
from fisopay.models import Account


@dataclass
class LoadResult:
    strategy: str
    succeeded: int = 0
    rejected: int = 0  # insufficient_funds: a correct, expected outcome
    errors: Counter[str] = field(default_factory=Counter)  # anything else: a bug or a deadlock
    retries: int = 0
    latencies_ms: list[float] = field(default_factory=list)
    elapsed_s: float = 0.0

    @property
    def throughput(self) -> float:
        total = self.succeeded + self.rejected
        return total / self.elapsed_s if self.elapsed_s else 0.0

    @property
    def p95_ms(self) -> float:
        if not self.latencies_ms:
            return 0.0
        ordered = sorted(self.latencies_ms)
        return ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]


def seed_accounts(session_factory: SessionFactory, count: int, opening_balance: int) -> list[int]:
    with session_factory() as session:
        ids = []
        for i in range(count):
            account = create_account(session, f"load-{i}")
            deposit(session, account.id, opening_balance)
            ids.append(account.id)
        session.commit()
    return ids


def total_user_balance(session_factory: SessionFactory) -> int:
    with session_factory() as session:
        return session.scalar(
            select(func.coalesce(func.sum(Account.balance), 0)).where(Account.kind == "user")
        )


def run_random_transfers(
    session_factory: SessionFactory,
    strategy: Strategy,
    account_ids: list[int],
    *,
    transfers: int = 1_000,
    workers: int = 32,
    max_amount: int = 50_000,
    seed: int | None = None,
) -> LoadResult:
    rng = random.Random(seed)
    # Amounts up to ₱500 against ₱1,000 balances: many transfers are legitimately rejected,
    # which exercises the funds check under contention, the part naive gets wrong.
    plan = [(*rng.sample(account_ids, 2), rng.randint(1, max_amount)) for _ in range(transfers)]
    result = LoadResult(strategy=strategy.name)

    def one(job: tuple[int, int, int]) -> tuple[str, int, float]:
        src, dst, amount = job
        started = time.perf_counter()
        try:
            outcome = execute_transfer(session_factory, strategy, src, dst, amount)
            status, retries = "ok", outcome.retries
        except InsufficientFundsError:
            status, retries = "rejected", 0
        except Exception as exc:  # recorded, not swallowed: tests assert this stays empty
            sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
            status, retries = f"error:{type(exc).__name__}:{sqlstate}", 0
        return status, retries, (time.perf_counter() - started) * 1000

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(one, plan))
    result.elapsed_s = time.perf_counter() - started

    for status, retries, latency in outcomes:
        result.latencies_ms.append(latency)
        result.retries += retries
        if status == "ok":
            result.succeeded += 1
        elif status == "rejected":
            result.rejected += 1
        else:
            result.errors[status] += 1
    return result
