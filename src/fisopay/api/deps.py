from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, Header
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from fisopay.db import SessionFactory, get_session_factory
from fisopay.errors import IdempotencyKeyRequiredError
from fisopay.idempotency import IdempotentResponse, run_idempotent
from fisopay.ledger.uow import run_in_transaction


def idempotency_key(
    key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> str:
    if key is None or not 1 <= len(key) <= 255:
        raise IdempotencyKeyRequiredError()
    return key


IdempotencyKeyHeader = Annotated[str, Depends(idempotency_key)]
SessionFactoryDep = Annotated[SessionFactory, Depends(get_session_factory)]


def execute_idempotent(
    session_factory: SessionFactory,
    *,
    key: str,
    endpoint: str,
    body: dict[str, Any],
    operation: Callable[[Session], tuple[int, dict[str, Any]]],
    isolation_level: str | None = None,
    max_attempts: int = 1,
) -> JSONResponse:
    """Claim the key, run the operation and store the response, all in one unit of work."""
    result = run_in_transaction(
        session_factory,
        lambda s: run_idempotent(s, key=key, endpoint=endpoint, body=body, operation=operation),
        isolation_level=isolation_level,
        # Even at READ COMMITTED, allow one retry: a deadlock or serialization error is always
        # safe to retry because the whole transaction (including the key claim) rolled back.
        max_attempts=max(max_attempts, 2),
    )
    return to_response(result.value)


def to_response(result: IdempotentResponse) -> JSONResponse:
    headers = {"Idempotent-Replayed": "true"} if result.replayed else {}
    return JSONResponse(result.body, status_code=result.status_code, headers=headers)
