import os

# Point the whole app at the test database BEFORE any app module is imported.
os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://handbook:handbook@localhost:5433/handbook_test",
)
os.environ["MODEL_MODE"] = "fake"

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.db import engine

ALL_TABLES = "ingest_jobs, feedback, citations, questions, chunks, document_access, documents, user_groups, groups, users"


@pytest.fixture(scope="session", autouse=True)
def schema():
    """Rebuild the test schema from scratch using the real migration, once per test run."""
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


@pytest.fixture
def conn():
    """A connection for one test; every table is emptied afterwards so tests don't affect each other."""
    with engine.connect() as c:
        yield c
        c.rollback()
        c.execute(text(f"TRUNCATE {ALL_TABLES} RESTART IDENTITY CASCADE"))
        c.commit()
