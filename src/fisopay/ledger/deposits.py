from sqlalchemy.orm import Session

from fisopay.errors import AccountNotFoundError
from fisopay.ledger.accounts import cash_in_account_id, lock_accounts
from fisopay.ledger.posting import post_transaction
from fisopay.models import Transaction


def deposit(session: Session, account_id: int, amount: int) -> Transaction:
    """Move money from the cash_in system account to a user account.

    cash_in goes negative by the total ever deposited, so all entries still sum to zero.
    Note: every deposit locks cash_in, so deposits are serialized on one row. That's the
    "hot account" problem. Fine at this scale, and a talking point for scaling.
    """
    source_id = cash_in_account_id(session)
    locked = lock_accounts(session, [source_id, account_id])
    target = locked.get(account_id)
    if target is None or target.kind != "user":
        raise AccountNotFoundError()

    txn = post_transaction(session, "deposit", [(source_id, -amount), (account_id, amount)])
    locked[source_id].balance -= amount
    target.balance += amount
    session.flush()
    return txn
