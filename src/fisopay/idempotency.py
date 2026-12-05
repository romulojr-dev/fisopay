"""Idempotency keys: a retried request returns the original result instead of moving money twice.

The key is claimed in the SAME database transaction as the money movement:

1. INSERT the key ... ON CONFLICT DO NOTHING. If another request with this key is in flight,
   Postgres makes this INSERT wait on the primary key until that transaction ends.
2. Claimed? Run the operation (inside a savepoint), store the response, and the caller commits.
   The key, the entries and the stored response become visible together, or not at all.
3. Conflict? The first request has committed, so replay its stored response. Or, if the body
   differs, reject it. If the first request rolled back, its key vanished with it, and our
   INSERT succeeds instead. No request ever sees a half-done state.

Under SERIALIZABLE the waiting INSERT fails with a serialization error instead, and the unit
of work retries the whole thing on a fresh snapshot, which then sees the committed key.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from fisopay.errors import DomainError, IdempotencyKeyReusedError
from fisopay.models import IdempotencyKey

Operation = Callable[[Session], tuple[int, dict[str, Any]]]


def request_hash(body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class IdempotentResponse:
    status_code: int
    body: dict[str, Any]
    replayed: bool


def run_idempotent(
    session: Session, *, key: str, endpoint: str, body: dict[str, Any], operation: Operation
) -> IdempotentResponse:
    digest = request_hash(body)
    claimed = session.execute(
        insert(IdempotencyKey)
        .values(key=key, endpoint=endpoint, request_hash=digest)
        .on_conflict_do_nothing()
        .returning(IdempotencyKey.key)
    ).first()

    if claimed is None:
        stored = session.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.key == key, IdempotencyKey.endpoint == endpoint
            )
        )
        if stored is None or stored.response_code is None:  # pragma: no cover - see docstring
            raise RuntimeError("idempotency key conflict without a committed response")
        if stored.request_hash != digest:
            raise IdempotencyKeyReusedError()
        return IdempotentResponse(stored.response_code, stored.response_body or {}, replayed=True)

    try:
        # Savepoint: a business error rolls back the operation's writes but keeps our key row,
        # so the error response itself is stored and replayed on retry.
        with session.begin_nested():
            status_code, response = operation(session)
    except DomainError as exc:
        status_code, response = exc.status_code, exc.to_body()

    session.execute(
        IdempotencyKey.__table__.update()
        .where(IdempotencyKey.key == key, IdempotencyKey.endpoint == endpoint)
        .values(response_code=status_code, response_body=response)
    )
    return IdempotentResponse(status_code, response, replayed=False)
