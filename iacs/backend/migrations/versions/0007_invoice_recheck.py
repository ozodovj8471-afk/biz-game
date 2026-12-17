"""Отметка «нужна повторная проверка» у ЭСФ (документы контрагента изменились после проверки).

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invoices", sa.Column("needs_recheck", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("invoices", sa.Column("recheck_reason", sa.String(300), nullable=True))


def downgrade() -> None:
    op.drop_column("invoices", "recheck_reason")
    op.drop_column("invoices", "needs_recheck")
