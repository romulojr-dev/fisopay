# FisoPay

**A double-entry ledger API that proves it stays correct: 1,000 concurrent transfers on 5 hot
accounts, zero inconsistencies, and a deliberately naive version that shows what goes wrong without it.**

<!-- BENCH:START -->
*1,000 random transfers · 32 threads · 5 accounts × ₱1,000.00 · amounts up to ₱500.00 · seed 42. Postgres 16 in Docker on a dev machine. Throughput and latency vary by ~30% between runs; correctness columns never do.*

| Strategy | Succeeded | Rejected (insufficient funds) | Errors | Money created/destroyed | Invariant violations | Throughput | p95 latency | Retries |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| `naive` | 935 | 65 | 0 | **₱+5,497.36** | **6** | 282 tx/s | 544 ms | 0 |
| `locking` | 846 | 154 | 0 | ₱+0.00 | 0 | 294 tx/s | 372 ms | 0 |
| `serializable` | 708 | 292 | 0 | ₱+0.00 | 0 | 90 tx/s | 1,481 ms | 2,961 |
| `conditional_update` | 796 | 204 | 0 | ₱+0.00 | 0 | 327 tx/s | 488 ms | 0 |
<!-- BENCH:END -->

The naive strategy checks the balance and writes it back without a lock. Under load it **silently
creates or destroys money** (the sign depends on which update gets lost), and it approves transfers
that should have been refused: note how few it rejects. The database never raises an error, and a `CHECK (balance >= 0)` constraint doesn't
catch it. The three correct strategies keep every peso accounted for, each with a different cost.

```bash
docker compose run --rm dev uv run pytest -m concurrency -s   # watch it happen
```

---

## Quickstart

Requires only Docker.

```bash
docker compose up -d --build api            # Postgres 16 + API on http://localhost:8000 (docs at /docs)

docker compose run --rm dev uv run pytest                     # full suite (~1 min)
docker compose run --rm dev uv run python scripts/bench.py    # the table above
docker compose run --rm dev uv run python -m fisopay.invariants   # audit the dev database
```

```bash
curl -X POST localhost:8000/accounts -H 'Content-Type: application/json' -d '{"owner_name":"Juan"}'
curl -X POST localhost:8000/deposits -H 'Content-Type: application/json' \
     -H 'Idempotency-Key: 7f9c...' -d '{"account_id":2,"amount":15075}'      # ₱150.75
```

| Endpoint | |
|---|---|
| `POST /accounts` | Create an account |
| `POST /deposits` | Cash in from the `cash_in` system account (needs `Idempotency-Key`) |
| `POST /transfers` | Move money between accounts (needs `Idempotency-Key`) |
| `POST /transactions/{id}/reverse` | Post the negated entries (needs `Idempotency-Key`) |
| `GET /accounts/{id}/balance` | Cached balance |
| `GET /accounts/{id}/statement?limit&cursor` | Entries, newest first, keyset-paginated |
| `GET /health` | Liveness + DB check |

## How it works

### Money is integer centavos
₱150.75 is stored and sent as `15075` (`BIGINT`). Floats can't represent 0.10 exactly, and a
ledger can't round. The API rejects `150.75`, `"15075"` and `true` with a 422.

### Double-entry, immutable
Every transaction writes **at least two entries that sum to zero**: a transfer is −500 from A and
+500 to B. Deposits come from a `cash_in` system account whose balance is minus everything ever
deposited, so **the entire ledger always sums to exactly 0**. Entries are never updated or deleted
(a Postgres trigger rejects it). Mistakes are fixed with a **reversal**, a new transaction with the
negated entries. History is append-only.

`accounts.balance` is a **cache** for fast reads. The truth is `SUM(entries.amount)`.

### The race condition

```
  T1: transfer ₱800 A→B           T2: transfer ₱800 A→C           A's balance
  ─────────────────────           ─────────────────────           ───────────
  read A = 1000                                                   1000
                                  read A = 1000
  1000 ≥ 800 ✓
                                  1000 ≥ 800 ✓
  write A = 200
                                  write A = 200    ← T1's update is lost
  commit                          commit                          200
```

₱1,600 left A, but A only went down by ₱800. ₱800 was just created. Every row in the database
is individually valid, which is why constraints don't catch it. Only an invariant that compares
the cache against the entries does (`cached_balance_matches`, and `no_negative_user_balance`
because A actually overdrew).

### Three fixes, three trade-offs

| Strategy | Idea | Trade-off |
|---|---|---|
| **`locking`** (default) | `SELECT … FOR UPDATE` both accounts **in ascending id order**, then check and write. | Simple, and as fast as anything here. Transfers on the same account wait in line. Lock ordering means A→B and B→A can't deadlock. |
| **`conditional_update`** | `UPDATE accounts SET balance = balance − :amt WHERE id = :id AND balance >= :amt`. The check *is* the write. | Fewest round trips, no explicit lock. Logic gets awkward once a check spans several rows. |
| **`serializable`** | Run *the exact naive code* at `SERIALIZABLE` isolation. Postgres detects the conflict and aborts one transaction, and we retry the whole thing. | No locking logic to get wrong, but under hot-row contention it **retries thousands of times** and throughput collapses. Needs a generous, jittered retry budget or it starves. |

Retrying happens at the **unit-of-work level** (`ledger/uow.py`), never inside a strategy: after a
serialization failure the transaction is gone, so every statement, including the idempotency-key
claim, must run again on a fresh snapshot.

### Idempotency
Clients send an `Idempotency-Key` header with every money-moving request. The key is claimed
**in the same transaction** as the money movement:

1. `INSERT … ON CONFLICT DO NOTHING` claims the key. A concurrent duplicate **waits on the
   primary key** until the first request commits or rolls back.
2. The first request moves the money and stores its response, all in one commit.
3. Duplicates find the committed key and **replay the stored response** (`Idempotent-Replayed: true`).
   The same key with a different body gets `422 idempotency_key_reused`.

Business errors (`insufficient_funds`) are stored and replayed too: a retry gets the *original*
answer, even if the account has been funded since. Validation errors are not stored.

**Proof:** the same transfer sent 10× in parallel over HTTP gives 1 transfer and 10 identical
responses, under every correct strategy.

### Invariants
[`invariants.py`](src/fisopay/invariants.py) checks five properties with plain SQL, after every
concurrency and property test and as a CLI (exits 1 on failure, ready for a nightly job):

1. every transaction sums to 0 and has ≥ 2 entries
2. the whole ledger sums to 0
3. every cached balance equals the sum of its entries
4. no user account's entries sum below 0
5. every reversal exactly mirrors the transaction it reverses

## Testing

| Suite | What it proves |
|---|---|
| `tests/concurrency` | 1,000 transfers / 32 threads / 5 accounts per strategy: zero violations, total unchanged. **Naive must fail**, or the test has no teeth. A→B / B→A storm: no deadlocks. 10× parallel idempotent retries move money once. |
| `tests/property` | Hypothesis state machine: random sequences of create, deposit, transfer, reverse and replay checked against an in-memory model after every step. Sabotaging one line of `transfer_locking` is caught and shrunk to a minimal failing sequence. |
| `tests/api` | Every endpoint and every error code, run against all four strategies where relevant. |
| `tests/db` | The database itself refuses negative user balances, edits to entries and double reversals. |
| `tests/unit` | Cursors, hashing, retry/rollback behavior, and each invariant catching its corruption. |

All tests run against **real Postgres 16**, never SQLite or mocks, because locking semantics are
the thing under test. The concurrency suite passed **20/20** consecutive runs before merge.
CI runs everything with a 90% coverage gate on `ledger/` and `idempotency.py`, and posts the
benchmark table to the job summary.

## Design

See [docs/architecture.md](docs/architecture.md) for diagrams, the lock-order table and the data
model, and [SPEC.md](SPEC.md) for the full contract and the decisions made along the way.
[spikes/](spikes/) holds the 60-line script that proved the premise before any app code existed.

## What I'd do next

- **Hot accounts.** Every deposit locks the single `cash_in` row, so deposits are serialized. Fix
  with sharded sub-accounts (`cash_in_0..N`, summed for reporting) or batched posting.
- **External rails.** Cash-in/out through InstaPay/PESONet-style providers whose webhooks arrive late,
  twice or out of order: `pending → posted/failed` states, holds, and inbound-webhook idempotency
  (the same machinery as above).
- **Tiered limits.** BSP-style monthly cash-in caps. "Sum of this month's deposits + this one ≤ cap"
  is a race over many rows, and a single-row lock doesn't fix it.
- **Auth.** Deliberately left out of the MVP: there was no correctness signal in it.

## Stack
Python 3.12 · FastAPI · SQLAlchemy 2.0 (sync, psycopg 3) · Alembic · Pydantic v2 · PostgreSQL 16 ·
pytest · Hypothesis · Ruff · uv · Docker Compose · GitHub Actions
