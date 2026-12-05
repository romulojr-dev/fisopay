"""Endpoints that move money. All require an Idempotency-Key and run as one unit of work."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from fisopay.api.deps import IdempotencyKeyHeader, SessionFactoryDep, execute_idempotent
from fisopay.config import Settings, get_settings
from fisopay.ledger.deposits import deposit
from fisopay.ledger.reversals import reverse_transaction
from fisopay.ledger.transfers import get_strategy
from fisopay.schemas import DepositRequest, TransactionOut, TransferRequest

router = APIRouter(tags=["money"])
SettingsDep = Annotated[Settings, Depends(get_settings)]

IDEMPOTENCY_RESPONSES = {
    201: {"model": TransactionOut, "description": "Created (or replayed: Idempotent-Replayed)"},
}


@router.post("/deposits", status_code=201, responses=IDEMPOTENCY_RESPONSES)
def create_deposit(
    body: DepositRequest, key: IdempotencyKeyHeader, session_factory: SessionFactoryDep
) -> JSONResponse:
    return execute_idempotent(
        session_factory,
        key=key,
        endpoint="POST /deposits",
        body=body.model_dump(mode="json"),
        operation=lambda s: (
            201,
            TransactionOut.model_validate(deposit(s, body.account_id, body.amount)).model_dump(
                mode="json"
            ),
        ),
    )


@router.post("/transfers", status_code=201, responses=IDEMPOTENCY_RESPONSES)
def create_transfer(
    body: TransferRequest,
    key: IdempotencyKeyHeader,
    session_factory: SessionFactoryDep,
    settings: SettingsDep,
) -> JSONResponse:
    strategy = get_strategy(
        settings.transfer_strategy, naive_race_window_ms=settings.naive_race_window_ms
    )
    return execute_idempotent(
        session_factory,
        key=key,
        endpoint="POST /transfers",
        body=body.model_dump(mode="json"),
        operation=lambda s: (
            201,
            TransactionOut.model_validate(
                strategy.fn(s, body.from_account_id, body.to_account_id, body.amount)
            ).model_dump(mode="json"),
        ),
        isolation_level=strategy.isolation_level,
        max_attempts=strategy.max_attempts,
    )


@router.post(
    "/transactions/{transaction_id}/reverse", status_code=201, responses=IDEMPOTENCY_RESPONSES
)
def reverse(
    transaction_id: int, key: IdempotencyKeyHeader, session_factory: SessionFactoryDep
) -> JSONResponse:
    return execute_idempotent(
        session_factory,
        key=key,
        endpoint="POST /transactions/{id}/reverse",
        body={"transaction_id": transaction_id},
        operation=lambda s: (
            201,
            TransactionOut.model_validate(reverse_transaction(s, transaction_id)).model_dump(
                mode="json"
            ),
        ),
    )
