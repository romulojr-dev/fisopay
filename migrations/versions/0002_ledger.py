"""ledger: transactions, entries, cash_in system account, immutability trigger

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEED_CASH_IN = (
    "INSERT INTO accounts (owner_name, kind) VALUES ('cash_in', 'system') ON CONFLICT DO NOTHING"
)


def upgrade() -> None:
    op.create_table(
        "transactions",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="posted"),
        sa.Column(
            "reverses_transaction_id",
            sa.BigInteger,
            sa.ForeignKey("transactions.id"),
            nullable=True,
            unique=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "type IN ('deposit', 'transfer', 'reversal')", name="ck_transactions_type"
        ),
        # Only 'posted' in the MVP; Phase 2 adds 'pending' and 'failed'.
        sa.CheckConstraint("status IN ('posted')", name="ck_transactions_status"),
    )
    op.create_table(
        "entries",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "transaction_id", sa.BigInteger, sa.ForeignKey("transactions.id"), nullable=False
        ),
        sa.Column("account_id", sa.BigInteger, sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("amount <> 0", name="ck_entries_amount_nonzero"),
    )
    # Statement pagination: WHERE account_id = ? AND id < ? ORDER BY id DESC (backward index scan).
    op.create_index("ix_entries_account_id_id", "entries", ["account_id", "id"])
    op.create_index("ix_entries_transaction_id", "entries", ["transaction_id"])

    op.execute(
        """
        CREATE FUNCTION entries_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'ledger entries are immutable: % is not allowed', TG_OP
                USING ERRCODE = 'restrict_violation';
        END
        $$;
        """
    )
    op.execute(
        "CREATE TRIGGER entries_no_update_delete BEFORE UPDATE OR DELETE ON entries "
        "FOR EACH ROW EXECUTE FUNCTION entries_immutable()"
    )
    op.execute(SEED_CASH_IN)


def downgrade() -> None:
    op.drop_table("entries")
    op.execute("DROP FUNCTION IF EXISTS entries_immutable()")
    op.drop_table("transactions")
    op.execute("DELETE FROM accounts WHERE kind = 'system' AND owner_name = 'cash_in'")
