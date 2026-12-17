"""Срок предоплаты договора (дн. от даты договора); НДС в ТТН из роуминга Didox не выделен: 0 → «не указан» (NULL), чтобы ТТН сравнивалась с ЭСФ по сумме без НДС.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contracts", sa.Column("prepayment_days", sa.Integer(), nullable=True))
    op.execute("UPDATE primary_documents SET vat_amount = NULL WHERE doc_type = 'waybill' AND vat_amount = 0 "
               "AND description LIKE '%Didox%'")


def downgrade() -> None:
    op.drop_column("contracts", "prepayment_days")
    op.execute("UPDATE primary_documents SET vat_amount = 0 WHERE doc_type = 'waybill' AND vat_amount IS NULL "
               "AND description LIKE '%Didox%'")
