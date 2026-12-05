# Implementation Plan: FisoPay MVP

Source of truth: [SPEC.md](../SPEC.md). Detailed tasks with acceptance criteria: [todo.md](todo.md).

## Overview

Build a double-entry ledger API (FastAPI + Postgres) and prove its correctness. A naive transfer
strategy is shown to corrupt the ledger under concurrent load, three correct strategies are
shown to keep it consistent, and parallel retries with one idempotency key move money exactly once.
The deliverable is the evidence: tests, a benchmark table and a README that is the interview answer.

## Architecture Decisions

- **Spike before scaffolding.** Task 1 proves the core claim (naive read-check-write drifts under
  threads) with a ~60-line throwaway script, before any framework work. If it fails to drift, stop and rethink.
- **Vertical slices.** Each feature task ships migration, model, service, endpoint and tests together,
  so the app works end-to-end after every task.
- **The domain layer (`ledger/`) never imports FastAPI, and services never commit.** That lets the
  concurrency tests drive the same code the API uses, with each thread owning its own session.
- **Idempotency comes after the ledger core and the concurrency proof.** The headline proof (Phase 3)
  doesn't depend on it, and it then wraps already-tested endpoints. Until Task 14, money endpoints
  don't require the header.
- **One migration per slice** (accounts → ledger tables → idempotency keys), so each migration is
  small enough to understand completely.
- **CI arrives in Task 3** and grows with each slice (migrations step, slow-test markers, coverage gate).

## Dependency Graph

```
1 Spike ─▶ 2 Skeleton+health ─▶ 3 CI
                    │
                    ▼
           4 DB foundation (Alembic, accounts, test DB)
                    │
                    ▼
           5 Accounts API + error shape
                    │
                    ▼
           6 Deposits (ledger tables, cash_in, trigger)
                    │
          ┌─────────┼───────────────┐
          ▼         ▼               ▼
  7 Invariants   8 Transfers     9 Statement
          │         │
          │         ▼
          │      10 Reversals
          └────┬────┘
               ▼
     11 Strategies + concurrency harness (naive vs locking)
               │
        ┌──────┴──────┐
        ▼             ▼
 12 Serializable  13 Conditional update
        └──────┬──────┘
               ▼
     14 Idempotency ─▶ 15 Parallel idempotency test
               │
               ▼
     16 Hypothesis state machine
               │
               ▼
     17 Bench ─▶ 18 Compose/Docker polish ─▶ 19 README ─▶ 20 Final audit
```

## Task List

### Phase 0: Prove the premise (≈2 days)
- [x] Task 1: Spike: naive race demo

### Checkpoint 0: Go / no-go
- [ ] The spike shows drift with naive and zero drift with `FOR UPDATE`. Review the result with the human.

### Phase 1: Foundation (≈1 week)
- [x] Task 2: Project skeleton and `/health`
- [x] Task 3: GitHub Actions CI
- [x] Task 4: DB foundation: Alembic, `accounts` table, test-DB fixtures
- [x] Task 5: Accounts API and the error shape

### Checkpoint 1: Foundation
- [ ] `docker compose up` works, `/health` is 200, CI is green, accounts can be created and read.

### Phase 2: Ledger core (≈1.5 weeks)
- [x] Task 6: Deposits: ledger tables, `cash_in`, immutability trigger
- [x] Task 7: Invariant checker and CLI
- [x] Task 8: Transfers (locking strategy)
- [x] Task 9: Statement with cursor pagination
- [x] Task 10: Reversals

### Checkpoint 2: Ledger core
- [ ] Every API-table endpoint works except idempotency. The invariants hold after the whole API suite. Review with the human.

### Phase 3: The proof (≈1.5 weeks)
- [x] Task 11: Strategy interface, naive strategy, concurrency harness
- [x] Task 12: Serializable strategy with retries
- [x] Task 13: Conditional-update strategy

### Checkpoint 3: Headline result
- [ ] 20/20 local runs: naive corrupts the ledger and the three correct strategies are clean. Race-window decision recorded.

### Phase 4: Retries and generated tests (≈1 week)
- [x] Task 14: Idempotency keys
- [x] Task 15: Parallel idempotency test (10× over HTTP)
- [x] Task 16: Hypothesis stateful test

### Checkpoint 4: Correctness complete
- [ ] SPEC success criteria 3–6 met.

### Phase 5: Evidence (≈1 week)
- [x] Task 17: Benchmark script
- [x] Task 18: Docker and Compose polish
- [x] Task 19: README
- [x] Task 20: Final audit against the SPEC success criteria

### Checkpoint 5: Done
- [ ] All 9 SPEC success criteria met. Repo public, README first screen shows the table.

Estimated total: about 6–7 weeks full-time, assuming you're learning the stack along the way.
Phases 0–3 are the project's core. If time runs short, Phase 5's README (Task 19) still ships before anything else is polished.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Naive doesn't fail reliably | High | Spike in Task 1. High contention (3–5 accounts). Disclosed race-window knob as a fallback. |
| Learning curve on SQLAlchemy sessions/pools stalls progress | High | Spike introduces sessions and locking with no framework. Each slice is small. Ask for a walkthrough on any concept before coding it. |
| Flaky concurrency tests in CI | Med | 20× local-run gate. Each thread uses its own session. Pool sized ≥ worker count. Retries only in `serializable`. |
| Test isolation leaks between tests | Med | Truncate + reseed `cash_in` per test. Concurrency tests own their data. |
| Scope creep into the Not Doing list (auth, Celery, deploy) | Med | Anything on that list is "ask first" per SPEC Boundaries. |
| Hypothesis on a real DB is slow | Low | 50 examples in CI, 500 locally. Truncate between examples. |
| Windows dev quirks (line endings, Docker paths) | Low | `.gitattributes` with LF; run everything through `docker compose` and `uv`. |

## Open Questions

None blocking. Revisit after Checkpoint 0 if the spike surprises us.
