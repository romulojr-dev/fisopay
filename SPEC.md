# Spec: FisoPay MVP — a ledger that proves it's correct

Source idea: [docs/ideas/fisopay.md](docs/ideas/fisopay.md). This spec covers the **MVP only**.
Phase 2 (mock external rail, webhooks, holds) and the stretch goal (tiered limits) are out of scope.

## Assumptions

1. No authentication in the MVP. Any caller can act on any account. (JWT is on the Not Doing list.)
2. Single currency: PHP. Amounts are **integer centavos** everywhere: database, API, tests. ₱150.75 is `15075`.
3. SQLAlchemy is **sync** (psycopg 3 driver). Concurrency comes from Postgres connections, not Python async.
4. The default isolation level is READ COMMITTED with explicit row locks. SERIALIZABLE is one of the strategies being compared, not the default.
5. The transfer strategy is selected by configuration (`FISOPAY_TRANSFER_STRATEGY`). Only the test suite and the benchmark switch it. The API runs `locking` by default.
6. A transaction's status is always `posted` in the MVP. The `status` column exists so Phase 2 can add `pending`/`failed` without a migration.
7. Holds are out of scope (Phase 2), so they need no modeling now.
8. Tests run against a real Postgres 16, never SQLite or mocks. Locking semantics are the thing under test.

## Objective

Build a double-entry ledger API whose correctness under concurrency and retries is **demonstrated, not asserted**:

- A deliberately naive transfer implementation is shown to corrupt the ledger under concurrent load.
- Three correct strategies are shown to keep it consistent under the same load, and are compared on throughput, latency and retries.
- Retried requests with the same `Idempotency-Key` move money exactly once, even when sent in parallel.

**Who it's for:** backend interviewers at PH fintechs (GCash, Maya, PayMongo, Xendit). The README's first screen carries the headline number. The rest of the README is the deep-dive answer to "how do you know it's correct?"

**Success looks like:** an interviewer can clone the repo, run one command, watch the naive strategy fail and the correct ones pass, and read why.

## Tech Stack

| Concern | Choice |
|---|---|
| Language | Python 3.12 |
| Web | FastAPI, Pydantic v2, Uvicorn |
| DB | PostgreSQL 16 |
| ORM / migrations | SQLAlchemy 2.0 (sync, `psycopg[binary]` 3), Alembic |
| Tests | pytest, Hypothesis, httpx (via FastAPI `TestClient`) |
| Tooling | uv (dependencies), Ruff (lint and format), Docker Compose, GitHub Actions |

## Domain Model

```
accounts
  id            BIGSERIAL PK
  owner_name    TEXT NOT NULL
  kind          TEXT NOT NULL CHECK (kind IN ('user','system'))
  currency      CHAR(3) NOT NULL DEFAULT 'PHP'
  balance       BIGINT NOT NULL DEFAULT 0        -- cached; source of truth is SUM(entries.amount)
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
  CHECK (kind = 'system' OR balance >= 0)

transactions
  id                       BIGSERIAL PK
  type                     TEXT NOT NULL CHECK (type IN ('deposit','transfer','reversal'))
  status                   TEXT NOT NULL DEFAULT 'posted' CHECK (status IN ('posted'))
  reverses_transaction_id  BIGINT NULL UNIQUE REFERENCES transactions(id)  -- at most one reversal each
  created_at               TIMESTAMPTZ NOT NULL DEFAULT now()

entries                                           -- immutable: a trigger rejects UPDATE and DELETE
  id              BIGSERIAL PK
  transaction_id  BIGINT NOT NULL REFERENCES transactions(id)
  account_id      BIGINT NOT NULL REFERENCES accounts(id)
  amount          BIGINT NOT NULL CHECK (amount <> 0)   -- signed: debit < 0, credit > 0
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
  INDEX (account_id, id DESC)                     -- statement pagination

idempotency_keys
  key             TEXT NOT NULL
  endpoint        TEXT NOT NULL                   -- e.g. 'POST /transfers'
  request_hash    TEXT NOT NULL                   -- SHA-256 of canonical JSON body
  response_code   INT  NULL
  response_body   JSONB NULL
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
  PRIMARY KEY (key, endpoint)
```

A system account `cash_in` (kind `system`) is created by migration. Deposits debit it and credit the user. Its balance is negative and equals the total money issued, so the books always sum to zero.

**Rules:**
- Every transaction writes ≥ 2 entries that sum to exactly 0, in the same DB transaction as the cached-balance update.
- Entries are never updated or deleted. Mistakes are fixed with a `reversal` transaction that writes the negated entries.
- A reversal can't itself be reversed. A transaction can be reversed at most once.

## Transfer Strategies

All four share one interface: `transfer(session, from_id, to_id, amount) -> Transaction`.

| Strategy | How it works | Expected result under load |
|---|---|---|
| `naive` | Reads both balances (no lock), checks funds in Python, writes `balance = <computed value>` and the entries. | **Broken:** lost updates make the cached balance ≠ SUM(entries), and the true balance goes negative. The DB `CHECK` doesn't catch this, which is part of the lesson. |
| `locking` *(default)* | `SELECT … FOR UPDATE` on both accounts **in ascending id order**, then checks funds, updates balances and writes entries. | Correct, no deadlocks. |
| `serializable` | Runs a plain read-check-write at `SERIALIZABLE` isolation. Retries on SQLSTATE `40001`/`40P01`, up to 100 attempts with capped, jittered exponential backoff (see Decision 6). | Correct. Retry counts are reported. |
| `conditional_update` | `UPDATE accounts SET balance = balance - :amt WHERE id = :from AND balance >= :amt`, where 0 rows affected means insufficient funds. Both updates run in ascending-id order. | Correct, and has the fewest round trips. |

`naive` takes an optional `FISOPAY_NAIVE_RACE_WINDOW_MS` (default 0) that sleeps between the read and the write. It exists only to make the demo deterministic, and the README must say so.

## API

All money endpoints **require** an `Idempotency-Key` header (1–255 chars). A missing header gets `400`.

| Method & path | Body / params | Success | Errors |
|---|---|---|---|
| `GET /health` | — | `200 {"status":"ok","db":"ok"}` | `503` if the DB is unreachable |
| `POST /accounts` | `{owner_name}` | `201` account | `422` validation |
| `POST /deposits` | `{account_id, amount}` | `201` transaction with entries | `404` account, `422` validation |
| `POST /transfers` | `{from_account_id, to_account_id, amount}` | `201` transaction with entries | `404`, `422 insufficient_funds`, `422 same_account` |
| `GET /accounts/{id}/balance` | — | `200 {account_id, balance, currency}` | `404` |
| `GET /accounts/{id}/statement` | `?limit=1..100 (default 50)&cursor=` | `200 {entries:[…], next_cursor}` newest first | `404`, `400 invalid_cursor` |
| `POST /transactions/{id}/reverse` | — | `201` reversal transaction | `404`, `409 already_reversed`, `409 cannot_reverse_reversal`, `422 insufficient_funds` |

- `amount` is an integer from 1 to 100,000,000,000 (₱1B). Floats and strings are rejected with `422`.
- Errors have a uniform shape: `{"error": {"code": "insufficient_funds", "message": "..."}}`.
- The statement cursor is an opaque base64 string encoding the last entry id. Pagination uses keyset (`WHERE id < :cursor`) and never `OFFSET`.

### Idempotency semantics

The key is handled in the **same DB transaction** as the money movement:

1. `INSERT INTO idempotency_keys (key, endpoint, request_hash) … ON CONFLICT DO NOTHING`.
   A concurrent duplicate blocks on the PK until the first request commits or rolls back.
2. If the insert succeeded, perform the operation, store `response_code` and `response_body`, and commit.
3. If there was a conflict, load the row. If the hash matches, replay the stored response (same status and body) with the header `Idempotent-Replayed: true`. If the hash differs, return `422 idempotency_key_reused`.
4. If the operation fails with a business error (e.g. `insufficient_funds`), the error response is stored and replayed too. Validation errors (`422` before any DB work) are not stored.

## Invariant Checker

`fisopay.invariants.check(session) -> list[Violation]` checks:

1. Each transaction's entries sum to 0, and each transaction has ≥ 2 entries.
2. All entries sum to 0 globally.
3. Each account's cached `balance` = SUM of its entries.
4. No `user` account has SUM(entries) < 0.
5. Each reversal's entries are the exact negation of the original's.

It runs after every concurrency and property test, and as a CLI: `uv run python -m fisopay.invariants`. The CLI exits with code 1 and prints the violations if any are found.

## Commands

Everything runs in Docker (see Decision 5). `dev` is a tooling container with the source mounted.

```bash
docker compose up -d db                                  # Postgres 16 on localhost:5432
docker compose up --build api                            # API on :8000 (runs migrations first)
docker compose run --rm dev uv run alembic upgrade head  # migrate the dev DB

docker compose run --rm dev uv run pytest                        # full suite
docker compose run --rm dev uv run pytest -m "not slow"          # fast loop
docker compose run --rm dev uv run pytest -m concurrency -s      # the headline tests
docker compose run --rm dev uv run pytest tests/property --hypothesis-profile=deep
docker compose run --rm dev sh -c "uv run ruff check . && uv run ruff format --check ."

docker compose run --rm dev uv run python -m fisopay.invariants                  # audit the dev DB
docker compose run --rm dev uv run python scripts/bench.py --transfers 1000 --seed 42
```

## Project Structure

```
src/fisopay/
  main.py            → FastAPI app, routers, error handlers
  config.py          → pydantic-settings (DATABASE_URL, strategy, race window)
  db.py              → engine, session factory
  models.py          → SQLAlchemy models
  schemas.py         → Pydantic request/response models
  errors.py          → domain exceptions → HTTP mapping
  idempotency.py     → key claim / replay logic
  invariants.py      → checker + __main__ CLI
  loadgen.py         → concurrent random-transfer load (tests + bench)
  admin.py           → create/migrate/reset a database (tests + bench)
  api/               → routers: health, accounts, money (deposits, transfers, reversals), deps
  ledger/
    uow.py           → unit of work: commit/rollback, isolation level, retries
    accounts.py      → create, lock, balance, statement
    cursor.py        → opaque statement cursors
    posting.py       → write a balanced transaction + entries
    deposits.py
    transfers.py     → the four strategies + registry
    reversals.py
migrations/          → Alembic (incl. cash_in seed and entries-immutability trigger)
tests/
  conftest.py        → test DB, per-test truncation, session/client fixtures
  unit/              → cursor, hashing, unit of work, invariant checker
  db/                → database constraints and trigger
  api/               → endpoint behavior via TestClient
  concurrency/       → threaded tests against real Postgres   [marker: concurrency, slow]
  property/          → Hypothesis stateful tests              [marker: slow]
scripts/bench.py     → runs every strategy, prints a markdown table for the README
spikes/              → the throwaway week-1 spike and its findings
docs/                → architecture.md, ideas/
.github/workflows/ci.yml
docker-compose.yml, Dockerfile, pyproject.toml, alembic.ini, README.md, SPEC.md
```

## Code Style

Ruff defaults with line length 100. Type hints on all public functions. Domain logic lives in `ledger/` and never imports FastAPI. Routers stay thin. Money is always `int` named `amount` or `*_centavos`, never `float` or `Decimal`.

```python
def transfer_locking(session: Session, from_id: int, to_id: int, amount: int) -> Transaction:
    if from_id == to_id:
        raise SameAccountError()

    # Lock in ascending id order so two opposite transfers can't deadlock.
    first, second = sorted((from_id, to_id))
    locked = {
        a.id: a
        for a in session.scalars(
            select(Account)
            .where(Account.id.in_((first, second)))
            .order_by(Account.id)
            .with_for_update()
        )
    }
    if len(locked) != 2:
        raise AccountNotFoundError()

    source, dest = locked[from_id], locked[to_id]
    if source.balance < amount:
        raise InsufficientFundsError(available=source.balance, requested=amount)

    txn = Transaction(type="transfer")
    txn.entries = [
        Entry(account_id=from_id, amount=-amount),
        Entry(account_id=to_id, amount=amount),
    ]
    source.balance -= amount
    dest.balance += amount
    session.add(txn)
    return txn  # caller owns commit
```

- **Service functions don't commit.** The request/session boundary (or the test) commits.
- Comments explain *why* (lock order, isolation choice), not what.

## Testing Strategy

- **Real Postgres only.** CI runs a `postgres:16` service container. Tests use a separate `fisopay_test` DB, and `conftest.py` truncates all tables (re-seeding `cash_in`) between tests.
- **Unit (`tests/unit`):** cursor encode/decode, request hashing, amount validation.
- **API (`tests/api`):** every endpoint's success path and every documented error code, plus the error-shape contract.
- **Concurrency (`tests/concurrency`)**, the headline tests:
  - `test_transfers_stay_consistent[locking|serializable|conditional_update]`: 5 accounts funded ₱1,000 each (the same load as the naive test), then 1,000 random transfers (random pairs, amounts 1–₱500, some exceeding the balance) across 32 threads, each with its own connection. Assert: zero invariant violations, total user balance unchanged, no negative balances, and every request either succeeded or got `insufficient_funds` (no unhandled deadlock or serialization errors).
  - `test_naive_strategy_corrupts_ledger`: the same load with the `naive` strategy. Assert **at least one** invariant violation. This proves the test has teeth.
  - `test_idempotent_transfer_parallel`: the same transfer and key sent 10× in parallel through the HTTP layer. Assert exactly one transaction exists and all 10 responses are identical.
- **Property (`tests/property`):** a Hypothesis `RuleBasedStateMachine` with rules create_account, deposit, transfer, reverse and replay-with-same-key, compared against an in-memory model. Invariants are checked after each step. CI uses `max_examples=50`, and a local deep run uses 500.
- **Coverage:** ≥ 90% line coverage on `src/fisopay/ledger` and `idempotency.py`. There's no target elsewhere.
- **No flaky tests.** Every concurrency test must pass 20 consecutive local runs before it is merged.

## Boundaries

- **Always:** run `pytest` and Ruff before committing. Write every money movement as balanced entries in one DB transaction. Add a test for every new error code. Update this spec when the data model or API changes.
- **Ask first:** schema changes beyond this spec, adding dependencies, changing CI, changing the default strategy or isolation level, and anything on the Not Doing list.
- **Never:** store money as float or Decimal. Update or delete `entries`. Commit secrets or `.env`. Skip, weaken or delete a failing test to get to green. Mock the database in concurrency or property tests.

## Success Criteria

All 9 met as of 2026-12-05. Evidence for each:

- [x] **1.** `docker compose up --build`, then `curl localhost:8000/health`, returns `200`.
  *Evidence:* the runtime container returned `{"status":"ok","db":"ok"}`, and a curl walkthrough (deposit, transfer, replayed retry, insufficient funds, balance, statement) behaved as specified.
- [x] **2.** CI on every push runs Ruff, migrations and the full suite against Postgres 16, and is green.
  *Evidence:* [run 47469191224](https://github.com/romulojr-dev/fisopay/actions/runs/47469191224) is green (110 passed, coverage 98.83% against a 90% gate). The gate also blocks broken changes: a deliberately failing test on a throwaway branch turned CI red in [run 47515303873](https://github.com/romulojr-dev/fisopay/actions/runs/47515303873), and the branch was then deleted.
- [x] **3.** All endpoints in the API table behave as specified, including every listed error code.
  *Evidence:* `tests/api/` covers every endpoint and each error code (`account_not_found`, `transaction_not_found`, `insufficient_funds`, `same_account`, `already_reversed`, `cannot_reverse_reversal`, `invalid_cursor`, `idempotency_key_required`, `idempotency_key_reused`, `validation_error`, health `503`). Transfer tests run against all four strategies.
- [x] **4.** The concurrency suite passes for all three correct strategies and **proves `naive` corrupts the ledger**, 20/20 local runs.
  *Evidence:* `pytest -m concurrency` passed 20/20 consecutive runs, with no race window needed (Decision 7).
- [x] **5.** Same request ×10 in parallel produces exactly 1 transfer and 10 identical responses.
  *Evidence:* `tests/concurrency/test_idempotency.py` checks exactly that, for `locking`, `serializable` and `conditional_update`. 9 of the 10 responses carry `Idempotent-Replayed: true`.
- [x] **6.** The Hypothesis state machine passes at 500 examples locally.
  *Evidence:* `--hypothesis-profile=deep` passed (500 examples, 182 s). It has teeth: removing the recipient credit in `transfer_locking` was caught and shrunk to a minimal failing sequence.
- [x] **7.** The invariant CLI reports zero violations on a DB after the benchmark, and finds violations after a `naive` run.
  *Evidence:* against the bench database, the CLI printed 7 violations and exited `1` after a `naive` run, then `OK` with exit `0` after a `locking` run. `tests/unit/test_invariants.py::test_cli_exit_codes` covers it in CI.
- [x] **8.** `scripts/bench.py` prints a table with these columns: strategy, succeeded, rejected, invariant violations, throughput (tx/s), p95 latency, retries.
  *Evidence:* it prints all of those, plus errors and money created/destroyed. CI appends the table to each run's job summary.
- [x] **9.** The README's first screen shows that table and the one-line claim. Its body explains double-entry, lock ordering, the naive failure, the trade-offs between strategies, idempotency, and an architecture diagram.
  *Evidence:* `README.md` (table and claim at the top, all six topics in "How it works"), plus diagrams in `docs/architecture.md`.

## Decisions (resolved 2026-12-05)

1. **Test level.** The 1,000-transfer concurrency tests call the service layer directly, with threads that each hold their own Postgres connection. The parallel idempotency test goes through HTTP (`TestClient`). An `--http` mode for `scripts/bench.py` is a possible later addition, not MVP.
2. **Naive race window.** First try to make `naive` fail from contention alone (3–5 accounts, 32 threads). Use `FISOPAY_NAIVE_RACE_WINDOW_MS` only if that doesn't fail 20/20 runs. The README states the failure rate with and without the window. The knob exists only in the `naive` code path.
3. **Repo.** Public on the user's own GitHub account from day one (optionally private for the first week). Commit small and often, since the history is part of the evidence.
4. **Spike first.** Task 1 is a disposable `spikes/naive_race.py` proving naive read-check-write corrupts balances under threads. It is never imported by the app. If it doesn't show drift, revisit the plan before building further.

5. **Everything runs in Docker (added during the build).** Windows Smart App Control on the dev
   machine blocks uv's venv launcher and unsigned compiled wheels (pydantic-core, psycopg,
   SQLAlchemy C extensions). A `dev` compose service runs uv, pytest, Ruff and scripts in Linux,
   which also matches CI.
6. **Serializable retry budget (measured).** With 5 hot accounts and 32 threads, 5 attempts left ~40%
   of transfers failing, and 30 still starved ~1%. Final policy: up to 100 attempts, jittered
   exponential backoff from 2 ms, capped at 250 ms. A larger cap halved retries and doubled throughput
   by spreading retries out instead of letting them collide again.
7. **Race window not needed.** The spike and the test suite show naive corrupting the ledger 20/20
   runs from contention alone. `FISOPAY_NAIVE_RACE_WINDOW_MS` defaults to 0 and exists only as a demo knob.

## Open Questions

None currently.
