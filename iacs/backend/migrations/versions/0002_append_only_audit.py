"""Журнал аудита и решения по ЭСФ — только добавление (UPDATE/DELETE запрещены на уровне БД).

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES = ("audit_log", "verification_decisions")


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION iacs_forbid_change() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'Таблица % доступна только для добавления записей (% запрещён)', TG_TABLE_NAME, TG_OP;
        END;
        $$ LANGUAGE plpgsql;
    """)
    for t in TABLES:
        op.execute(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION iacs_forbid_change();")
        op.execute(f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} FOR EACH STATEMENT EXECUTE FUNCTION iacs_forbid_change();")


def downgrade() -> None:
    for t in TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t};")
        op.execute(f"DROP TRIGGER IF EXISTS {t}_no_truncate ON {t};")
    op.execute("DROP FUNCTION IF EXISTS iacs_forbid_change();")
