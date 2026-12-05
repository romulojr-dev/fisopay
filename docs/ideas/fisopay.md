# FisoPay — a ledger that proves it's correct

## Problem Statement
How might we prove — with a reproducible number and an explanation — that I can write
backend code that moves money correctly under concurrency, retries, and external-rail failures,
in a way that lands interviews at PH fintechs (GCash, Maya, PayMongo, Xendit)?

## Recommended Direction
Build a double-entry ledger (integer centavos, immutable entries, reversals) and *first*
ship a naive version that visibly breaks: the 1,000-concurrent-transfer test produces negative
balances and money created from nothing. Then fix it three ways — `SELECT … FOR UPDATE` in
ascending ID order, `SERIALIZABLE` + retry, and atomic conditional `UPDATE` — and compare
correctness and throughput. Idempotency keys get the same treatment: show the double-spend on
retries, then fix it.

Once the core is proven, add the PH-specific layer: a mock InstaPay-style provider that sends
duplicate, delayed, and out-of-order webhooks, driving `pending → posted / failed` transactions
with holds on funds. This is the actual daily problem at PH e-wallets and payment gateways,
and it reuses the idempotency machinery.

The deliverable is the evidence, not the features: a README whose first screen is the
before/after numbers, and whose body is the interview answer.

## Key Assumptions to Validate
- [ ] Naive read-check-write reliably fails under concurrent Postgres connections — prove in week 1 with a throwaway script before building anything else
- [ ] PH fintech interviewers value correctness depth over feature breadth — read 5 current backend job posts; ask one engineer if possible
- [ ] A newcomer can get real parallel DB concurrency inside pytest (separate connections, not one shared session) — spike it alongside the first assumption
- [ ] The README's first screen is enough to get a recruiter to the deep-dive — show it to 2 people and ask what they remember

## MVP Scope
In:
- Docker Compose, FastAPI, Postgres, Alembic, GitHub Actions CI
- Accounts, deposits (from a system cash-in account), transfers, reversals, statements (cursor pagination)
- Naive vs. correct implementations, switchable, with the same concurrency test run against each
- Idempotency-Key: same request ×10 in parallel → exactly one transfer (and the naive failure shown)
- Invariant checker: entries sum to zero; cached balance == sum of entries; no negatives — run in tests and as a CLI
- Hypothesis stateful test against an in-memory model
- README: the numbers, the bug, the three fixes and their trade-offs, an architecture diagram

Phase 2 (after MVP ships):
- Mock external rail with chaotic webhooks; pending/posted/failed states; holds

Stretch:
- Tiered monthly cash-in limits enforced under concurrency

## Not Doing (and Why)
- JWT auth — every portfolio has it; zero interview signal; a stub user header is fine
- Celery/Redis and scheduled transfers — infra yak-shaving; reconciliation runs as a CLI/test instead
- k6/Locust load test — the concurrency test already produces the number that matters
- Cloud deploy — interviewers clone repos and read READMEs; maybe a free-tier deploy at the very end if time remains
- Hot-account sharding — senior-level, easy to get wrong; mention it as "what I'd do next"
- A frontend — not the job being applied for

## Open Questions
- Isolation level for the default path: READ COMMITTED + explicit locks, or SERIALIZABLE everywhere?
- Sync SQLAlchemy or async? (Recommendation: sync — fewer moving parts while learning, and concurrency comes from Postgres, not Python)
- How to model holds: a separate "held" balance, or pending entries against a holding account?
