"""Alembic entry point: connect to DATABASE_URL and run the migrations."""
from alembic import context

from app.db import engine

with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
