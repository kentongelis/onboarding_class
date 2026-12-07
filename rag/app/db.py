"""Database connection. We write plain SQL with sqlalchemy.text() so every query is easy to read."""
from collections.abc import Iterator

from sqlalchemy import Connection, create_engine

from app import config

engine = create_engine(config.DATABASE_URL)


def get_db() -> Iterator[Connection]:
    """FastAPI dependency: one connection per request."""
    with engine.connect() as conn:
        yield conn


def to_vector(values: list[float]) -> str:
    """Format a Python list the way pgvector expects: '[0.1,0.2,...]'. Use with CAST(:x AS vector)."""
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"
