from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from fisopay.errors import AccountNotFoundError
from fisopay.ledger.cursor import decode_cursor, encode_cursor
from fisopay.models import CASH_IN_ACCOUNT_NAME, Account, Entry, Transaction


def create_account(session: Session, owner_name: str) -> Account:
    account = Account(owner_name=owner_name, kind="user", balance=0)
    session.add(account)
    session.flush()
    return account


def get_user_account(session: Session, account_id: int) -> Account:
    """System accounts (cash_in) are internal: to API callers they don't exist."""
    account = session.get(Account, account_id)
    if account is None or account.kind != "user":
        raise AccountNotFoundError()
    return account


def cash_in_account_id(session: Session) -> int:
    account_id = session.scalar(
        select(Account.id).where(
            Account.kind == "system", Account.owner_name == CASH_IN_ACCOUNT_NAME
        )
    )
    if account_id is None:  # pragma: no cover - seeded by migration 0002
        raise RuntimeError("cash_in system account is missing; run migrations")
    return account_id


def lock_accounts(session: Session, account_ids: Iterable[int]) -> dict[int, Account]:
    """SELECT ... FOR UPDATE in ascending id order.

    Every code path that locks more than one account goes through here. A single global
    lock order means two transactions can never each hold a lock the other is waiting for,
    so they can't deadlock.

    populate_existing: if the session already holds these objects, overwrite their attributes
    with the freshly locked row. Otherwise we'd check funds against a stale balance.
    """
    ids = sorted(set(account_ids))
    rows = session.scalars(
        select(Account)
        .where(Account.id.in_(ids))
        .order_by(Account.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    return {a.id: a for a in rows}


@dataclass(frozen=True)
class StatementLine:
    id: int
    transaction_id: int
    transaction_type: str
    amount: int
    created_at: datetime


def get_statement(
    session: Session, account_id: int, *, limit: int, cursor: str | None
) -> tuple[list[StatementLine], str | None]:
    """Newest first, keyset pagination. Offset pagination would skip or repeat rows when new
    entries are inserted between page requests; `id < cursor` is stable and uses the index."""
    get_user_account(session, account_id)
    query = (
        select(Entry.id, Entry.transaction_id, Transaction.type, Entry.amount, Entry.created_at)
        .join(Transaction, Transaction.id == Entry.transaction_id)
        .where(Entry.account_id == account_id)
        .order_by(Entry.id.desc())
        .limit(limit + 1)  # one extra row tells us whether there's a next page
    )
    if cursor is not None:
        query = query.where(Entry.id < decode_cursor(cursor))
    rows = session.execute(query).all()
    lines = [StatementLine(*row) for row in rows[:limit]]
    next_cursor = encode_cursor(lines[-1].id) if len(rows) > limit else None
    return lines, next_cursor
