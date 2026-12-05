"""The headline tests: 1,000 random transfers, 32 threads, 5 hot accounts, real Postgres.

Same load for every strategy. The naive strategy MUST corrupt the ledger. That's what proves
this test is strong enough to catch the bug the correct strategies avoid.
"""

from concurrent.futures import ThreadPoolExecutor

import pytest

from fisopay.db import SessionFactory
from fisopay.invariants import check
from fisopay.ledger.transfers import execute_transfer, get_strategy
from fisopay.loadgen import run_random_transfers, seed_accounts, total_user_balance

pytestmark = [pytest.mark.concurrency, pytest.mark.slow]

ACCOUNTS = 5
OPENING = 100_000  # ₱1,000.00
TRANSFERS = 1_000
WORKERS = 32


@pytest.mark.parametrize("strategy_name", ["locking", "serializable", "conditional_update"])
def test_transfers_stay_consistent(session_factory: SessionFactory, strategy_name: str) -> None:
    accounts = seed_accounts(session_factory, ACCOUNTS, OPENING)
    strategy = get_strategy(strategy_name)

    result = run_random_transfers(
        session_factory, strategy, accounts, transfers=TRANSFERS, workers=WORKERS
    )

    print(
        f"\n{strategy_name}: ok={result.succeeded} rejected={result.rejected} "
        f"retries={result.retries} errors={dict(result.errors)} "
        f"{result.throughput:.0f} tx/s p95={result.p95_ms:.1f}ms"
    )
    # Every request either moved money or was correctly refused. No deadlocks, no 500s.
    assert dict(result.errors) == {}
    assert result.succeeded + result.rejected == TRANSFERS
    assert result.succeeded > 0 and result.rejected > 0  # the load really exercised both paths
    # Money was neither created nor destroyed.
    assert total_user_balance(session_factory) == ACCOUNTS * OPENING
    # Cached balances match entries, nobody is overdrawn, every transaction balances.
    with session_factory() as session:
        assert check(session) == []


def test_naive_strategy_corrupts_ledger(session_factory: SessionFactory) -> None:
    accounts = seed_accounts(session_factory, ACCOUNTS, OPENING)
    strategy = get_strategy("naive")  # no race window: contention alone is enough

    run_random_transfers(session_factory, strategy, accounts, transfers=TRANSFERS, workers=WORKERS)

    with session_factory() as session:
        violations = check(session)
    kinds = {v.invariant for v in violations}
    print(f"\nnaive: {len(violations)} violations: {sorted(kinds)}")
    assert "cached_balance_matches" in kinds, "naive strategy should lose updates under load"


def test_opposite_transfers_do_not_deadlock(session_factory: SessionFactory) -> None:
    """A->B and B->A at the same time is the classic deadlock. Lock ordering prevents it."""
    a, b = seed_accounts(session_factory, 2, OPENING)
    strategy = get_strategy("locking")
    jobs = [(a, b) if i % 2 else (b, a) for i in range(400)]
    with ThreadPoolExecutor(32) as pool:
        list(pool.map(lambda j: execute_transfer(session_factory, strategy, *j, 1), jobs))

    with session_factory() as session:
        assert check(session) == []
    assert total_user_balance(session_factory) == 2 * OPENING
