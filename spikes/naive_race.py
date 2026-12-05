"""Spike: does naive read-check-write really corrupt balances under concurrency?

Disposable. Never imported by the app. Uses plain psycopg and its own table so
nothing here depends on the real schema.

    uv run python spikes/naive_race.py --mode naive
    uv run python spikes/naive_race.py --mode locked
    uv run python spikes/naive_race.py --mode naive --sleep-ms 5
"""

from __future__ import annotations

import argparse
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg_pool import ConnectionPool

DSN = os.environ.get(
    "FISOPAY_DATABASE_URL", "postgresql://fisopay:fisopay@localhost:5432/fisopay"
).replace("+psycopg", "")


def setup(conn: psycopg.Connection, accounts: int, opening: int) -> None:
    conn.execute("DROP TABLE IF EXISTS spike_accounts")
    conn.execute("CREATE TABLE spike_accounts (id INT PRIMARY KEY, balance BIGINT NOT NULL)")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO spike_accounts VALUES (%s, %s)",
            [(i, opening) for i in range(1, accounts + 1)],
        )
    conn.commit()


def naive_transfer(
    conn: psycopg.Connection, src: int, dst: int, amount: int, sleep_ms: int
) -> bool:
    # Read without locks, decide in Python, write the value we computed.
    with conn.transaction():
        (src_bal,) = conn.execute(
            "SELECT balance FROM spike_accounts WHERE id=%s", (src,)
        ).fetchone()
        (dst_bal,) = conn.execute(
            "SELECT balance FROM spike_accounts WHERE id=%s", (dst,)
        ).fetchone()
        if src_bal < amount:
            return False
        if sleep_ms:
            time.sleep(sleep_ms / 1000)
        # Ascending id order so the only bug on display is the lost update, not deadlocks.
        writes = {src: src_bal - amount, dst: dst_bal + amount}
        for acct in sorted(writes):
            conn.execute("UPDATE spike_accounts SET balance=%s WHERE id=%s", (writes[acct], acct))
    return True


def locked_transfer(
    conn: psycopg.Connection, src: int, dst: int, amount: int, sleep_ms: int
) -> bool:
    with conn.transaction():
        rows = conn.execute(
            "SELECT id, balance FROM spike_accounts WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
            ([src, dst],),
        ).fetchall()
        bal = dict(rows)
        if bal[src] < amount:
            return False
        if sleep_ms:
            time.sleep(sleep_ms / 1000)
        conn.execute("UPDATE spike_accounts SET balance=balance-%s WHERE id=%s", (amount, src))
        conn.execute("UPDATE spike_accounts SET balance=balance+%s WHERE id=%s", (amount, dst))
    return True


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["naive", "locked"], default="naive")
    p.add_argument("--accounts", type=int, default=5)
    p.add_argument("--transfers", type=int, default=1000)
    p.add_argument("--workers", type=int, default=32)
    p.add_argument("--sleep-ms", type=int, default=0)
    p.add_argument("--seed", type=int, default=None)
    args = p.parse_args()

    opening = 100_000  # ₱1,000.00 in centavos
    with psycopg.connect(DSN) as conn:
        setup(conn, args.accounts, opening)

    rng = random.Random(args.seed)
    plan = []
    for _ in range(args.transfers):
        src, dst = rng.sample(range(1, args.accounts + 1), 2)
        plan.append((src, dst, rng.randint(1, 50_000)))

    fn = naive_transfer if args.mode == "naive" else locked_transfer
    with ConnectionPool(DSN, min_size=args.workers, max_size=args.workers) as pool:

        def run(job: tuple[int, int, int]) -> bool:
            with pool.connection() as conn:
                return fn(conn, *job, args.sleep_ms)

        started = time.perf_counter()
        with ThreadPoolExecutor(args.workers) as ex:
            ok = sum(ex.map(run, plan))
        elapsed = time.perf_counter() - started

    with psycopg.connect(DSN) as conn:
        balances = [b for (b,) in conn.execute("SELECT balance FROM spike_accounts ORDER BY id")]

    expected = opening * args.accounts
    total = sum(balances)
    print(f"mode={args.mode} sleep_ms={args.sleep_ms} transfers={args.transfers} ok={ok}")
    print(
        f"elapsed={elapsed:.2f}s  total before={expected}  after={total}  drift={total - expected}"
    )
    print(f"negative balances: {sum(b < 0 for b in balances)}  balances={balances}")


if __name__ == "__main__":
    main()
