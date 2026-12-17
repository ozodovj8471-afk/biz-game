"""Цены спецификации с НДС или без (для сравнения с ценой ЭСФ, которая всегда без НДС).

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("specifications", sa.Column("prices_include_vat", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("specifications", "prices_include_vat")
