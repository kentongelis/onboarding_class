"""Initial schema: runs schema.sql.

Revision ID: 0001
"""
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None

SCHEMA = Path(__file__).resolve().parents[2] / "schema.sql"
TABLES = [
    "ingest_jobs", "feedback", "citations", "questions", "chunks",
    "document_access", "documents", "user_groups", "groups", "users",
]


def upgrade() -> None:
    op.get_bind().exec_driver_sql(SCHEMA.read_text())


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
