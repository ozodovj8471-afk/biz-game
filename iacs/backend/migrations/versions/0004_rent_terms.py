"""Периодические платежи по договору (аренда, абонентская плата): сумма в месяц и день оплаты; новая сумма в месяц в ДС.

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contracts", sa.Column("monthly_amount", sa.Numeric(18, 2), nullable=True))
    op.add_column("contracts", sa.Column("payment_day", sa.Integer(), nullable=True))
    op.add_column("contracts", sa.Column("payment_day_month", sa.String(10), nullable=True))
    op.add_column("supplements", sa.Column("new_monthly_amount", sa.Numeric(18, 2), nullable=True))


def downgrade() -> None:
    op.drop_column("supplements", "new_monthly_amount")
    op.drop_column("contracts", "payment_day_month")
    op.drop_column("contracts", "payment_day")
    op.drop_column("contracts", "monthly_amount")
