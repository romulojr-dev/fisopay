"""Ledger invariants: the properties that must hold no matter what happened.

    uv run python -m fisopay.invariants        # exits 1 and prints violations if any

Each check is one SQL query so it runs the same way in tests, in the CLI and in a nightly job.
"""

import sys
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Violation:
    invariant: str
    detail: str


CHECKS: dict[str, str] = {
    # 1. Every transaction balances and has at least two legs.
    "transaction_balanced": """
        SELECT t.id, COALESCE(SUM(e.amount), 0) AS total, COUNT(e.id) AS legs
        FROM transactions t LEFT JOIN entries e ON e.transaction_id = t.id
        GROUP BY t.id
        HAVING COALESCE(SUM(e.amount), 0) <> 0 OR COUNT(e.id) < 2
        ORDER BY t.id
    """,
    # 2. The whole ledger sums to zero.
    "ledger_balanced": """
        SELECT COALESCE(SUM(amount), 0) AS total FROM entries
        HAVING COALESCE(SUM(amount), 0) <> 0
    """,
    # 3. Cached balances agree with the entries (lost updates show up here).
    "cached_balance_matches": """
        SELECT a.id, a.balance, COALESCE(SUM(e.amount), 0) AS entries_total
        FROM accounts a LEFT JOIN entries e ON e.account_id = a.id
        GROUP BY a.id
        HAVING a.balance <> COALESCE(SUM(e.amount), 0)
        ORDER BY a.id
    """,
    # 4. No user account is overdrawn according to its entries.
    "no_negative_user_balance": """
        SELECT a.id, COALESCE(SUM(e.amount), 0) AS entries_total
        FROM accounts a LEFT JOIN entries e ON e.account_id = a.id
        WHERE a.kind = 'user'
        GROUP BY a.id
        HAVING COALESCE(SUM(e.amount), 0) < 0
        ORDER BY a.id
    """,
    # 5. Every reversal is the exact negation of what it reverses.
    "reversal_mirrors_original": """
        SELECT r.id, r.reverses_transaction_id
        FROM transactions r
        WHERE r.type = 'reversal' AND (
            r.reverses_transaction_id IS NULL
            OR EXISTS (
                (SELECT account_id, amount FROM entries WHERE transaction_id = r.id
                 EXCEPT ALL
                 SELECT account_id, -amount FROM entries
                 WHERE transaction_id = r.reverses_transaction_id)
                UNION ALL
                (SELECT account_id, -amount FROM entries
                 WHERE transaction_id = r.reverses_transaction_id
                 EXCEPT ALL
                 SELECT account_id, amount FROM entries WHERE transaction_id = r.id)
            )
        )
        ORDER BY r.id
    """,
}


def check(session: Session) -> list[Violation]:
    violations: list[Violation] = []
    for name, sql in CHECKS.items():
        for row in session.execute(text(sql)).mappings():
            detail = ", ".join(f"{k}={v}" for k, v in row.items())
            violations.append(Violation(name, detail))
    return violations


def main() -> int:
    from fisopay.db import get_engine

    with Session(get_engine()) as session:
        violations = check(session)
    if not violations:
        print("OK: all ledger invariants hold.")
        return 0
    print(f"FAIL: {len(violations)} invariant violation(s):")
    for v in violations[:200]:
        print(f"  [{v.invariant}] {v.detail}")
    if len(violations) > 200:
        print(f"  ... and {len(violations) - 200} more")
    return 1


if __name__ == "__main__":
    sys.exit(main())
