from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from fisopay.api.deps import SessionFactoryDep
from fisopay.db import get_db
from fisopay.ledger import accounts as ledger
from fisopay.ledger.uow import run_in_transaction
from fisopay.schemas import (
    AccountOut,
    BalanceOut,
    CreateAccountRequest,
    StatementLineOut,
    StatementOut,
)

router = APIRouter(prefix="/accounts", tags=["accounts"])
DbSession = Annotated[Session, Depends(get_db)]


@router.post("", status_code=201, response_model=AccountOut)
def create_account(body: CreateAccountRequest, session_factory: SessionFactoryDep) -> AccountOut:
    result = run_in_transaction(
        session_factory,
        lambda s: AccountOut.model_validate(ledger.create_account(s, body.owner_name)),
    )
    return result.value


@router.get("/{account_id}/balance", response_model=BalanceOut)
def get_balance(account_id: int, session: DbSession) -> BalanceOut:
    account = ledger.get_user_account(session, account_id)
    return BalanceOut(account_id=account.id, balance=account.balance, currency=account.currency)


@router.get("/{account_id}/statement", response_model=StatementOut)
def get_statement(
    account_id: int,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> StatementOut:
    lines, next_cursor = ledger.get_statement(session, account_id, limit=limit, cursor=cursor)
    return StatementOut(
        account_id=account_id,
        entries=[StatementLineOut.model_validate(line) for line in lines],
        next_cursor=next_cursor,
    )
