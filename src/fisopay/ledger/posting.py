from sqlalchemy.orm import Session

from fisopay.models import Entry, Transaction


def post_transaction(
    session: Session,
    type_: str,
    legs: list[tuple[int, int]],
    *,
    reverses_transaction_id: int | None = None,
) -> Transaction:
    """Write a transaction and its entries. Legs are (account_id, signed amount).

    This only writes entries. Updating cached balances is the caller's job, because *how*
    balances are updated is exactly what differs between transfer strategies.
    """
    if len(legs) < 2 or sum(amount for _, amount in legs) != 0:
        raise ValueError(f"unbalanced transaction legs: {legs}")
    txn = Transaction(type=type_, reverses_transaction_id=reverses_transaction_id)
    txn.entries = [Entry(account_id=account_id, amount=amount) for account_id, amount in legs]
    session.add(txn)
    session.flush()
    return txn
