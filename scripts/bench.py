"""Compare the four transfer strategies under identical concurrent load.

    docker compose run --rm dev uv run python scripts/bench.py --transfers 1000 --seed 42

Runs against a dedicated database (FISOPAY_BENCH_DATABASE_URL, default fisopay_bench), which
is wiped before each strategy. It never touches your dev data. Prints a markdown table.
"""

import argparse
import os
import sys

from fisopay import admin
from fisopay.db import make_engine, make_session_factory
from fisopay.invariants import check
from fisopay.ledger.transfers import STRATEGY_NAMES, get_strategy
from fisopay.loadgen import run_random_transfers, seed_accounts, total_user_balance

DEFAULT_URL = "postgresql+psycopg://fisopay:fisopay@localhost:5432/fisopay_bench"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--transfers", type=int, default=1_000)
    p.add_argument("--workers", type=int, default=32)
    p.add_argument("--accounts", type=int, default=5)
    p.add_argument("--opening", type=int, default=100_000, help="centavos per account")
    p.add_argument("--max-amount", type=int, default=50_000, help="centavos")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--race-window-ms", type=int, default=0, help="naive only")
    p.add_argument("--strategies", nargs="+", default=list(STRATEGY_NAMES), choices=STRATEGY_NAMES)
    args = p.parse_args()

    url = os.environ.get("FISOPAY_BENCH_DATABASE_URL", DEFAULT_URL)
    admin.ensure_database(url)
    admin.migrate(url)
    engine = make_engine(url, pool_size=args.workers + 5, max_overflow=10)
    factory = make_session_factory(engine)

    print(
        f"{args.transfers} random transfers · {args.workers} threads · {args.accounts} accounts "
        f"× ₱{args.opening / 100:,.2f} · amounts up to ₱{args.max_amount / 100:,.2f} · "
        f"seed {args.seed}\n"
    )
    print(
        "| Strategy | Succeeded | Rejected (insufficient funds) | Errors | Money created/destroyed "
        "| Invariant violations | Throughput | p95 latency | Retries |"
    )
    print("|---|--:|--:|--:|--:|--:|--:|--:|--:|")

    for name in args.strategies:
        admin.reset(engine)
        accounts = seed_accounts(factory, args.accounts, args.opening)
        strategy = get_strategy(name, naive_race_window_ms=args.race_window_ms)
        result = run_random_transfers(
            factory,
            strategy,
            accounts,
            transfers=args.transfers,
            workers=args.workers,
            max_amount=args.max_amount,
            seed=args.seed,
        )
        drift = total_user_balance(factory) - args.accounts * args.opening
        with factory() as session:
            violations = len(check(session))
        errors = sum(result.errors.values())
        print(
            f"| `{name}` | {result.succeeded} | {result.rejected} | {errors} "
            f"| {'**' if drift else ''}₱{drift / 100:+,.2f}{'**' if drift else ''} "
            f"| {'**' + str(violations) + '**' if violations else 0} "
            f"| {result.throughput:,.0f} tx/s | {result.p95_ms:,.0f} ms | {result.retries:,} |"
        )
        sys.stdout.flush()

    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
