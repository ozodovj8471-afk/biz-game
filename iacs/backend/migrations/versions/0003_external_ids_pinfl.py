"""ID документа в роуминге для первичных документов; ПИНФЛ контрагента (ИП/физлицо: 9-значный ИНН и 14-значный ПИНФЛ).

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("primary_documents", sa.Column("external_id", sa.String(64), nullable=True))
    op.create_index("ix_primary_documents_external_id", "primary_documents", ["external_id"])
    op.add_column("counterparties", sa.Column("pinfl", sa.String(14), nullable=True))
    op.create_index("ix_counterparties_pinfl", "counterparties", ["pinfl"])


def downgrade() -> None:
    op.drop_index("ix_counterparties_pinfl", "counterparties")
    op.drop_column("counterparties", "pinfl")
    op.drop_index("ix_primary_documents_external_id", "primary_documents")
    op.drop_column("primary_documents", "external_id")
