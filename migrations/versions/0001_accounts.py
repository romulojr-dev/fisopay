"""accounts

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("owner_name", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False, server_default="user"),
        sa.Column("currency", sa.CHAR(3), nullable=False, server_default="PHP"),
        sa.Column("balance", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("kind IN ('user', 'system')", name="ck_accounts_kind"),
        # Defense in depth: user accounts can never be stored negative. (Note: this alone
        # does NOT catch lost updates. See spikes/README.md.)
        sa.CheckConstraint("kind = 'system' OR balance >= 0", name="ck_accounts_user_balance"),
    )
    op.create_index(
        "uq_accounts_system_name",
        "accounts",
        ["owner_name"],
        unique=True,
        postgresql_where=sa.text("kind = 'system'"),
    )


def downgrade() -> None:
    op.drop_table("accounts")
