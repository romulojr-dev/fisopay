# Spike: naive read-check-write under concurrency

Throwaway script (`naive_race.py`) that proved the project's premise before any app code existed.
It uses plain psycopg and its own `spike_accounts` table. Nothing here is imported by the app.

```bash
docker compose run --rm dev uv run python spikes/naive_race.py --mode naive
docker compose run --rm dev uv run python spikes/naive_race.py --mode locked
```

## Setup
5 accounts × ₱1,000, 1,000 random transfers (₱0.01–₱500), 32 threads, Postgres 16, READ COMMITTED.

## Results (2026-12-05)

| Mode | Runs with drift | Typical drift | Time |
|---|---|---|---|
| `naive` (no sleep) | **20/20** | ±₱1,900 to ₱5,800 created *or destroyed* | ~0.85 s |
| `locked` (`FOR UPDATE`, ascending id) | **0/20** | 0 | ~1.0 s |

## What we learned
- **No race window needed.** Contention alone (5 accounts, 32 threads) corrupts the ledger on every run,
  so `FISOPAY_NAIVE_RACE_WINDOW_MS` stays at 0 by default. It's kept only as an optional demo knob.
- **Drift goes both ways.** A lost update on the sender *creates* money, and a lost update on the receiver
  *destroys* it. The total is wrong in a random direction, which is worse than a consistent error.
- **No negative balances appeared.** The naive code writes `balance = <stale value> - amount`, which is
  always ≥ 0 because it passed the check. So a `CHECK (balance >= 0)` constraint can't catch this bug.
  In the real ledger, it shows up as cached balance ≠ SUM(entries), and as accounts whose entries sum below 0.
- **Locking costs ~15% here** (0.85 s → 1.0 s), a small price for zero drift.

Go decision: the premise holds. Proceed with the plan.
