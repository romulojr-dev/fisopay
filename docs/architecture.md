# Architecture

## Request path

```mermaid
flowchart LR
    C[Client] -- "POST /transfers<br/>Idempotency-Key" --> R[FastAPI router<br/>api/money.py]
    R --> U[Unit of work<br/>ledger/uow.py<br/>isolation + retries]
    U --> I[Idempotency<br/>idempotency.py<br/>claim key]
    I --> S[Transfer strategy<br/>ledger/transfers.py]
    S --> P[Posting<br/>ledger/posting.py<br/>balanced entries]
    P --> DB[(PostgreSQL 16)]
    S --> DB
    I --> DB
```

Everything inside the unit of work is **one database transaction**: the idempotency-key claim, the
balance updates, the entries and the stored response commit together or not at all.

## Layers

| Layer | Files | Rule |
|---|---|---|
| HTTP | `api/*.py`, `errors.py`, `schemas.py` | Thin. Validates input, maps domain errors to `{"error": {...}}`. |
| Unit of work | `ledger/uow.py` | Owns commit/rollback, isolation level and retry. Retries the **whole** transaction. |
| Idempotency | `idempotency.py` | Claims the key in the same transaction. Replays stored responses. |
| Domain | `ledger/*.py` | Never imports FastAPI. Never commits. |
| Database | `migrations/` | Constraints and triggers are the last line of defense. |

## Data model

```mermaid
erDiagram
    accounts ||--o{ entries : "has"
    transactions ||--|{ entries : "has ≥ 2, summing to 0"
    transactions |o--o| transactions : "reverses (at most once)"
    accounts {
        bigint id PK
        text owner_name
        text kind "user | system"
        bigint balance "cached; CHECK >= 0 for users"
    }
    transactions {
        bigint id PK
        text type "deposit | transfer | reversal"
        text status "posted"
        bigint reverses_transaction_id "UNIQUE"
    }
    entries {
        bigint id PK
        bigint transaction_id FK
        bigint account_id FK
        bigint amount "signed centavos, immutable"
    }
    idempotency_keys {
        text key PK
        text endpoint PK
        text request_hash
        int response_code
        jsonb response_body
    }
```

## Money flow

```mermaid
flowchart LR
    CI["cash_in (system)<br/>balance = −total deposited"] -- deposit --> A[User A]
    A -- transfer --> B[User B]
    B -. reversal .-> A
```

A deposit is a transfer from the `cash_in` system account, so every transaction (deposits
included) has a debit and a credit, and the whole ledger always sums to exactly zero.

## Lock order (deadlock prevention)

| Operation | Locks, in order |
|---|---|
| Deposit | `cash_in` and the target account, ascending id |
| Transfer (`locking`) | both accounts, ascending id |
| Transfer (`conditional_update`) | row locks taken by the two UPDATEs, ascending id |
| Reversal | the original `transactions` row, then its accounts, ascending id |
| Idempotent request | the `idempotency_keys` PK (only same-key requests wait) |

Because every path acquires account locks in the same global order, no two transactions can each
hold a lock the other is waiting for.
