from sqlalchemy import select
from sqlalchemy.orm import Session

from fisopay.errors import (
    AlreadyReversedError,
    CannotReverseReversalError,
    InsufficientFundsError,
    TransactionNotFoundError,
)
from fisopay.ledger.accounts import lock_accounts
from fisopay.ledger.posting import post_transaction
from fisopay.models import Transaction


def reverse_transaction(session: Session, transaction_id: int) -> Transaction:
    """Undo a transaction by posting its entries negated. Entries are never edited.

    Lock order: the original transaction row first, then accounts in ascending id. Transfers
    never lock transaction rows, so this can't form a cycle with them. Two concurrent reversals
    of the same transaction serialize on the first lock. The UNIQUE constraint on
    reverses_transaction_id is the last line of defense if this logic is ever wrong.
    """
    original = session.scalar(
        select(Transaction)
        .where(Transaction.id == transaction_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if original is None:
        raise TransactionNotFoundError()
    if original.type == "reversal":
        raise CannotReverseReversalError()
    already = session.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_id == transaction_id)
    )
    if already is not None:
        raise AlreadyReversedError()

    legs = [(e.account_id, -e.amount) for e in original.entries]
    locked = lock_accounts(session, [account_id for account_id, _ in legs])
    # The recipient may have spent the money already. A user account can't go negative.
    for account_id, amount in legs:
        account = locked[account_id]
        if account.kind == "user" and account.balance + amount < 0:
            raise InsufficientFundsError("Account no longer holds enough funds to reverse.")

    reversal = post_transaction(session, "reversal", legs, reverses_transaction_id=original.id)
    for account_id, amount in legs:
        locked[account_id].balance += amount
    session.flush()
    return reversal
