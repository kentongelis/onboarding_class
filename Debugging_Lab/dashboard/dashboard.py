"""Project dashboard: one row per project with its number of open tasks.

Run with: python dashboard.py <user_id>
"""

import sys
import time
from pathlib import Path

from db import Database

DB_PATH = Path(__file__).parent / "dashboard.db"


def dashboard(db, user):
    rows = db.query(
        """
        SELECT p.name AS name,
               COALESCE(SUM(CASE WHEN t.done = 0 THEN 1 ELSE 0 END), 0) AS open_tasks
        FROM projects p
        LEFT JOIN tasks t ON t.project_id = p.id
        WHERE p.owner_id = ?
        GROUP BY p.id
        ORDER BY p.id
        """,
        user.id,
    )
    return [{"project": r.name, "open_tasks": r.open_tasks} for r in rows]


def main():
    if not DB_PATH.exists():
        sys.exit("dashboard.db not found. Run `python seed.py` first.")
    if len(sys.argv) != 2:
        sys.exit("Usage: python dashboard.py <user_id>")

    db = Database(DB_PATH)
    users = db.query("SELECT * FROM users WHERE id = ?", int(sys.argv[1]))
    if not users:
        sys.exit(f"No user with id {sys.argv[1]}")
    user = users[0]

    print(f"Loading dashboard for {user.name}...")
    start = time.perf_counter()
    rows = dashboard(db, user)
    elapsed = time.perf_counter() - start

    for row in rows[:5]:
        print(f"  {row['project']:<30} {row['open_tasks']:>3} open tasks")
    if len(rows) > 5:
        print(f"  ... and {len(rows) - 5} more projects")
    print(f"Loaded {len(rows)} projects in {elapsed:.2f} seconds")


if __name__ == "__main__":
    main()
