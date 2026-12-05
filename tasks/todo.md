# FisoPay MVP: Task List

> **Status (2026-12-05):** Tasks 1–20 built and verified. Public at github.com/romulojr-dev/fisopay;
> first CI run green (110 tests, 98.8% coverage). CI proven to go red on a failing test. All 9 SPEC
> success criteria recorded with evidence. Still open (needs you): understanding the structure,
> the explanation rehearsals, and the "two people read the README" check.

See [plan.md](plan.md) for the overview and [SPEC.md](../SPEC.md) for the contract.
Every task also clears the standing bar: Ruff clean, `uv run pytest` green, no weakened tests, SPEC updated if the contract changed.
Each task has a **Learn** line naming the concept it teaches, so you can study it before or while you build.

---

## Phase 0: Prove the premise

### Task 1: Spike: naive race demo
**Description:** A disposable script that creates a few accounts in a bare Postgres table and runs ~1,000 transfers across 32 threads twice: once with naive read-check-write, once with `SELECT … FOR UPDATE` in id order. It prints the total before and after, the negative-balance count and the drift.
**Learn:** SQLAlchemy engine/session/connection pool, transactions, `FOR UPDATE`, lost updates.
**Acceptance:**
- [x] The naive run shows nonzero drift or negative balances in ≥ 18/20 runs (record with and without a 5 ms sleep)
- [x] The locked run shows zero drift and no negatives in 20/20 runs
- [x] Findings are written in `spikes/README.md` (numbers, what surprised you)
**Verify:** `docker compose up -d db` then `uv run python spikes/naive_race.py --mode naive` and `--mode locked`
**Dependencies:** None
**Files:** `docker-compose.yml`, `pyproject.toml`, `spikes/naive_race.py`, `spikes/README.md`, `.gitignore`
**Scope:** S

---

## Phase 1: Foundation

### Task 2: Project skeleton and `/health`
**Description:** `src/` layout, settings via pydantic-settings, DB engine/session, FastAPI app with `GET /health` checking the DB with `SELECT 1`. Dockerfile for the API.
**Learn:** FastAPI app structure, dependency injection (`Depends`), pydantic-settings.
**Acceptance:**
- [x] `GET /health` returns `200 {"status":"ok","db":"ok"}`, and `503` when the DB is unreachable (tested with a bad URL override)
- [x] Ruff configured (line length 100) and clean
**Verify:** `uv run pytest tests/api/test_health.py`, then `curl localhost:8000/health`
**Dependencies:** 1
**Files:** `pyproject.toml`, `src/fisopay/main.py`, `src/fisopay/config.py`, `src/fisopay/db.py`, `tests/api/test_health.py`, `Dockerfile`
**Scope:** M

### Task 3: GitHub Actions CI
**Description:** A workflow running on push/PR: uv install, Ruff lint and format check, pytest against a `postgres:16` service container.
**Learn:** CI service containers, env vars for the test DB.
**Acceptance:**
- [x] CI is green on push, and a deliberately failing test turns it red (then revert)
- [x] `.gitattributes` forces LF
**Verify:** Push a branch and check the Actions tab
**Dependencies:** 2
**Files:** `.github/workflows/ci.yml`, `.gitattributes`
**Scope:** XS

### Task 4: DB foundation: Alembic, `accounts` table, test-DB fixtures
**Description:** Alembic init, the first migration creating `accounts` (with the `kind` and non-negative CHECK), the SQLAlchemy model, and `conftest.py` that migrates `fisopay_test` once and truncates between tests. CI gains an `alembic upgrade head` step.
**Learn:** Alembic revisions, SQLAlchemy 2.0 typed models (`Mapped[...]`), pytest fixtures and scopes.
**Acceptance:**
- [x] `alembic upgrade head` and `downgrade base` both work on a clean DB
- [x] A test proves a `user` account can't be saved with a negative balance (CHECK violation)
- [x] Tests don't leak rows into each other
**Verify:** `uv run alembic upgrade head && uv run pytest tests/db`
**Dependencies:** 2
**Files:** `alembic.ini`, `migrations/env.py`, `migrations/versions/0001_accounts.py`, `src/fisopay/models.py`, `tests/conftest.py`, `tests/db/test_schema.py`
**Scope:** M

### Task 5: Accounts API and the error shape
**Description:** `POST /accounts`, `GET /accounts/{id}/balance`, domain exceptions mapped to `{"error":{"code","message"}}`, including Pydantic validation errors.
**Learn:** Pydantic v2 models, FastAPI exception handlers, thin routers over a service layer.
**Acceptance:**
- [x] Create returns `201` with `id`, `owner_name`, `balance: 0`, `currency: "PHP"`
- [x] An unknown id returns `404 {"error":{"code":"account_not_found",...}}`
- [x] Validation errors use the same error shape
**Verify:** `uv run pytest tests/api/test_accounts.py`
**Dependencies:** 4
**Files:** `src/fisopay/schemas.py`, `src/fisopay/errors.py`, `src/fisopay/ledger/accounts.py`, `src/fisopay/api/accounts.py`, `tests/api/test_accounts.py`
**Scope:** M

### ✅ Checkpoint 1: Foundation
- [x] `docker compose up` works, `/health` is 200, CI is green
- [ ] Review with the human: structure, and how comfortable you are with sessions and fixtures before going on

---

## Phase 2: Ledger core

### Task 6: Deposits: ledger tables, `cash_in`, immutability trigger
**Description:** Migration 0002 creates `transactions` and `entries` (with the statement index), seeds the `cash_in` system account and adds a trigger that rejects UPDATE/DELETE on `entries`. `POST /deposits` writes a balanced pair of entries and updates the cached balances in one DB transaction.
**Learn:** double-entry bookkeeping, Postgres triggers, ORM relationships, atomic DB transactions.
**Acceptance:**
- [x] A deposit of 15075 gives the user +15075 and `cash_in` −15075, with the entries summing to 0
- [x] Updating or deleting an entry raises a DB error (tested)
- [x] `amount` ≤ 0, a float or > 100,000,000,000 returns `422`, and an unknown account returns `404`
**Verify:** `uv run pytest tests/api/test_deposits.py tests/db`
**Dependencies:** 5
**Files:** `migrations/versions/0002_ledger.py`, `src/fisopay/models.py`, `src/fisopay/ledger/deposits.py`, `src/fisopay/api/deposits.py`, `tests/api/test_deposits.py`
**Scope:** M

### Task 7: Invariant checker and CLI
**Description:** `invariants.check(session)` implements the 5 SPEC invariants as SQL queries and returns violations. `python -m fisopay.invariants` exits 1 on any violation. An autouse fixture option runs it after API tests.
**Learn:** aggregate SQL (`GROUP BY`, `HAVING`), writing a test that has teeth.
**Acceptance:**
- [x] Each of the 5 invariants has a test that corrupts data on purpose (bypassing the trigger via a superuser or raw SQL in the fixture) and sees the violation reported
- [x] A clean DB after deposits reports zero violations, and the CLI exit codes are correct
**Verify:** `uv run pytest tests/unit/test_invariants.py` and `uv run python -m fisopay.invariants`
**Dependencies:** 6
**Files:** `src/fisopay/invariants.py`, `tests/unit/test_invariants.py`, `tests/conftest.py`
**Scope:** S

### Task 8: Transfers (locking strategy)
**Description:** `ledger/transfers.py` with `transfer_locking` (as in the SPEC code sample), plus `POST /transfers`.
**Learn:** lock ordering and why it prevents deadlocks.
**Acceptance:**
- [x] A successful transfer writes balanced entries and updates both cached balances
- [x] `insufficient_funds` and `same_account` return `422`, an unknown account returns `404`, and a failed transfer writes nothing
- [x] The invariants hold after the transfer test module
**Verify:** `uv run pytest tests/api/test_transfers.py`
**Dependencies:** 6, 7
**Files:** `src/fisopay/ledger/transfers.py`, `src/fisopay/api/transfers.py`, `src/fisopay/schemas.py`, `tests/api/test_transfers.py`
**Scope:** M

### Task 9: Statement with cursor pagination
**Description:** `GET /accounts/{id}/statement?limit&cursor`, newest first, using keyset pagination on `(account_id, id DESC)` and an opaque base64 cursor.
**Learn:** keyset vs offset pagination, why offset breaks with concurrent inserts.
**Acceptance:**
- [x] Paging through 120 entries with `limit=50` returns 50/50/20 with no duplicates or gaps, and `next_cursor` is null on the last page
- [x] A garbage cursor returns `400 invalid_cursor`, and `limit` outside 1–100 returns `422`
- [x] `EXPLAIN` shows an index scan (note it in a test comment or the docs)
**Verify:** `uv run pytest tests/api/test_statement.py tests/unit/test_cursor.py`
**Dependencies:** 6
**Files:** `src/fisopay/ledger/accounts.py`, `src/fisopay/api/accounts.py`, `src/fisopay/schemas.py`, `tests/api/test_statement.py`, `tests/unit/test_cursor.py`
**Scope:** M

### Task 10: Reversals
**Description:** `POST /transactions/{id}/reverse` writes a `reversal` transaction with negated entries, locking the affected accounts in id order. Uniqueness on `reverses_transaction_id` enforces "at most once".
**Learn:** compensating transactions, using DB constraints as a last line of defense.
**Acceptance:**
- [x] Reversing a transfer restores both balances, and invariant 5 holds
- [x] A second reversal returns `409 already_reversed`, reversing a reversal returns `409 cannot_reverse_reversal`, and a recipient who already spent the money gets `422 insufficient_funds`
- [x] Reversing a deposit works (it debits the user, credits `cash_in`)
**Verify:** `uv run pytest tests/api/test_reversals.py`
**Dependencies:** 8
**Files:** `src/fisopay/ledger/reversals.py`, `src/fisopay/api/transactions.py`, `tests/api/test_reversals.py`
**Scope:** S

### ✅ Checkpoint 2: Ledger core
- [x] All endpoints work (without idempotency), and the invariants hold after the full API suite
- [ ] Review with the human: can you explain double-entry and lock ordering out loud? (interview rehearsal #1)

---

## Phase 3: The proof

### Task 11: Strategy interface, naive strategy, concurrency harness
**Description:** A `TransferStrategy` registry selected by `FISOPAY_TRANSFER_STRATEGY`, with `naive` implemented (plus the optional `FISOPAY_NAIVE_RACE_WINDOW_MS`, honored only in naive). Harness: N accounts funded, 1,000 random transfers across 32 threads, each with its own session, collecting outcomes. Tests: `test_naive_strategy_corrupts_ledger` and `test_transfers_stay_consistent[locking]`.
**Learn:** thread pools, connection pool sizing, why each thread needs its own session.
**Acceptance:**
- [x] Naive: at least one invariant violation in 20/20 local runs. Record whether the race window was needed, and the failure rate with and without it.
- [x] Locking: zero violations, total unchanged, no negatives, every outcome is success or `insufficient_funds` in 20/20 runs
- [x] Tests are marked `concurrency` and `slow`, and CI runs them
**Verify:** `for i in $(seq 20); do uv run pytest -m concurrency -q || break; done`
**Dependencies:** 8, 7
**Files:** `src/fisopay/ledger/transfers.py`, `src/fisopay/config.py`, `tests/concurrency/harness.py`, `tests/concurrency/test_transfers.py`, `pyproject.toml`
**Scope:** M

### Task 12: Serializable strategy with retries
**Description:** `transfer_serializable` runs at SERIALIZABLE isolation and retries on 40001/40P01 (max 5, jittered backoff), exposing a retry count. Added to the concurrency parametrization.
**Learn:** isolation levels, serialization failures, retry design.
**Acceptance:**
- [x] Concurrency test clean 20/20 runs, with the retry count reported in the test output
- [x] A unit test proves a request that exhausts its retries surfaces a clean error (no partial writes)
**Verify:** `uv run pytest -m concurrency -k serializable`
**Dependencies:** 11
**Files:** `src/fisopay/ledger/transfers.py`, `tests/concurrency/test_transfers.py`, `tests/unit/test_retry.py`
**Scope:** S

### Task 13: Conditional-update strategy
**Description:** `transfer_conditional_update` uses `UPDATE … WHERE balance >= :amt` with both updates in ascending-id order. Added to the parametrization.
**Learn:** atomic updates, when you don't need an explicit lock.
**Acceptance:**
- [x] Concurrency test clean 20/20 runs
- [x] A failed debit after a successful credit rolls back fully (tested)
**Verify:** `uv run pytest -m concurrency -k conditional`
**Dependencies:** 11
**Files:** `src/fisopay/ledger/transfers.py`, `tests/concurrency/test_transfers.py`
**Scope:** S

### ✅ Checkpoint 3: Headline result
- [x] Full concurrency suite 20/20 locally and green in CI
- [x] Race-window decision recorded in `SPEC.md` Decisions
- [ ] Review with the human: explain the naive failure and the three fixes (interview rehearsal #2)

---

## Phase 4: Retries and generated tests

### Task 14: Idempotency keys
**Description:** Migration 0003 adds `idempotency_keys`. `idempotency.py` implements claim → execute → store → replay in the same DB transaction, applied to deposits, transfers and reversals. The `Idempotency-Key` header becomes required on those routes.
**Learn:** idempotency, request hashing, why claiming the key inside the same transaction matters.
**Acceptance:**
- [x] Missing header returns `400`. Same key and body replays the identical status and body with `Idempotent-Replayed: true`. Same key with a different body returns `422 idempotency_key_reused`.
- [x] A business error (`insufficient_funds`) is stored and replayed, while a validation `422` is not stored
- [x] Existing API tests updated to send keys and still green
**Verify:** `uv run pytest tests/api`
**Dependencies:** 10
**Files:** `migrations/versions/0003_idempotency.py`, `src/fisopay/models.py`, `src/fisopay/idempotency.py`, `src/fisopay/api/*` (3 routers), `tests/api/test_idempotency.py`
**Scope:** M

### Task 15: Parallel idempotency test (10× over HTTP)
**Description:** Send the same transfer with the same key 10× in parallel through `TestClient`, with threads.
**Learn:** how the PK conflict serializes duplicates.
**Acceptance:**
- [x] Exactly 1 transfer transaction exists, the 10 responses are identical (status and body), and the balances moved once, in 20/20 runs
- [x] Also passes with the `serializable` and `conditional_update` strategies
**Verify:** `uv run pytest -m concurrency -k idempotent`
**Dependencies:** 14
**Files:** `tests/concurrency/test_idempotency.py`
**Scope:** XS

### Task 16: Hypothesis stateful test
**Description:** A `RuleBasedStateMachine` with rules create_account, deposit, transfer, reverse and replay-with-same-key, compared against an in-memory model. Invariants are checked after each step.
**Learn:** property-based and model-based testing.
**Acceptance:**
- [x] Passes at `max_examples=50` (CI profile) and 500 (local `--hypothesis-profile=deep`)
- [x] Prove it has teeth: break a rule temporarily (e.g. skip the balance update) and Hypothesis finds a minimal counterexample, recorded in the PR description
**Verify:** `uv run pytest tests/property --hypothesis-profile=deep`
**Dependencies:** 14
**Files:** `tests/property/test_ledger_state_machine.py`, `tests/conftest.py`
**Scope:** M

### ✅ Checkpoint 4: Correctness complete
- [x] SPEC success criteria 3–6 met
- [x] Coverage ≥ 90% on `ledger/` and `idempotency.py` (`uv run pytest --cov=fisopay.ledger --cov=fisopay.idempotency`)

---

## Phase 5: Evidence

### Task 17: Benchmark script
**Description:** `scripts/bench.py` runs each strategy against a fresh DB with the same seeded random load and prints a markdown table: strategy, succeeded, rejected, invariant violations, throughput (tx/s), p95 latency, retries.
**Acceptance:**
- [x] The table prints for all 4 strategies, and results are reproducible with `--seed`
- [x] The invariant CLI afterwards is clean for the correct strategies and reports violations after naive
**Verify:** `uv run python scripts/bench.py --transfers 1000 --workers 32 --seed 42`
**Dependencies:** 13
**Files:** `scripts/bench.py`
**Scope:** S

### Task 18: Docker and Compose polish
**Description:** `docker compose up --build` starts db, runs migrations, then the API, with a healthcheck-gated startup and a `.env.example`.
**Acceptance:**
- [x] On a fresh clone, `docker compose up --build` followed by `curl localhost:8000/health` returns 200 with no manual steps
**Verify:** `docker compose down -v && docker compose up --build`
**Dependencies:** 14
**Files:** `docker-compose.yml`, `Dockerfile`, `.env.example`
**Scope:** S

### Task 19: README
**Description:** The first screen has the one-line claim and the bench table. The body covers quickstart, an architecture diagram, double-entry and `cash_in`, the naive failure (with the race-window disclosure), the strategy trade-offs, idempotency, the invariants, testing approach, and "what I'd do next" (Phase 2 rails, hot accounts).
**Acceptance:**
- [x] Every command in the README works when copy-pasted on a fresh clone
- [ ] Two people shown only the first screen can repeat the headline claim
**Verify:** Fresh clone walkthrough
**Dependencies:** 17, 18
**Files:** `README.md`, `docs/architecture.md` (diagram)
**Scope:** S

### Task 20: Final audit against the SPEC success criteria
**Description:** Walk through all 9 SPEC success criteria, add the coverage gate to CI, delete or quarantine `spikes/` (or keep it, linked from the README as "where this started"), and make the repo public.
**Acceptance:**
- [x] All 9 criteria checked off with evidence (links to CI runs, the table)
- [x] CI enforces the coverage threshold
**Verify:** Green CI on `main` and the checklist in the PR
**Dependencies:** 19
**Files:** `.github/workflows/ci.yml`, `SPEC.md`
**Scope:** XS

### ✅ Checkpoint 5: Done
- [x] All SPEC success criteria met, repo public
- [ ] Final interview rehearsal: a 5-minute walkthrough of the repo, out loud
