Stack
FastAPI, PostgreSQL, SQLAlchemy 2.0 + Alembic, Pydantic v2, pytest, Docker Compose. Add Redis + Celery (or RQ) later for background jobs.

Core design decisions (these are what interviewers will ask about)

Store money as integer centavos (BIGINT), never floats. ₱150.75 is stored as 15075.
Double-entry ledger. Every transaction writes at least two entries rows that sum to zero, e.g. a transfer is −500 from A and +500 to B. Deposits come from a system "cash-in" account, so the books always balance.
Entries are immutable. You never update or delete them. Mistakes get fixed with a new reversal transaction.
Concurrency. Lock both accounts with SELECT … FOR UPDATE, always in ascending ID order to avoid deadlocks, then check the balance and write the entries in the same DB transaction.
Idempotency. Clients send an Idempotency-Key header. A retried request returns the original result instead of moving money twice.

Tables
users, accounts (cached balance), transactions (type, status), entries (account_id, transaction_id, signed amount), idempotency_keys (key, request hash, stored response)

Endpoints
POST /accounts · POST /deposits · POST /transfers · GET /accounts/{id}/balance · GET /accounts/{id}/statement (cursor pagination) · POST /transactions/{id}/reverse

Milestones

v0.1: Docker Compose, FastAPI, Postgres, Alembic, health check, GitHub Actions CI
v0.2: accounts and deposits with double-entry, plus a test that the sum of all entries always equals 0
v0.3: transfers with row locking, plus the headline test: fire 1,000 concurrent random transfers, then assert no negative balances and an unchanged total
v0.4: idempotency keys (test the same request sent 10× in parallel → exactly one transfer)
v0.5: JWT auth and paginated statements
v0.6: background jobs, i.e. scheduled transfers and a nightly reconciliation job that checks each cached balance equals the sum of its entries
v1.0: deploy (Render/Railway/Fly), a k6 or Locust load test, and a README with an architecture diagram and the numbers

Milestone 3 is what makes this project. Being able to say "1,000 parallel transfers, zero inconsistencies" and explain why is worth more than any feature.