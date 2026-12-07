"""In-memory data store seeded with sample projects and tasks.

Keeps data access behind a small class so it can be swapped for a real
database later without changing the exporter or the routes.
"""

from datetime import date, datetime, timezone
from typing import Iterable, Optional

from app.models import Project, Task, TaskPriority, TaskStatus


def _utc(year: int, month: int, day: int, hour: int = 9) -> datetime:
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


class InMemoryStore:
    def __init__(self, projects: Iterable[Project] = (), tasks: Iterable[Task] = ()):
        self._projects: dict[int, Project] = {p.id: p for p in projects}
        self._tasks: dict[int, Task] = {t.id: t for t in tasks}

    def list_projects(self) -> list[Project]:
        return sorted(self._projects.values(), key=lambda p: p.id)

    def get_project(self, project_id: int) -> Optional[Project]:
        return self._projects.get(project_id)

    def list_tasks(self, project_id: Optional[int] = None) -> list[Task]:
        tasks = self._tasks.values()
        if project_id is not None:
            tasks = [t for t in tasks if t.project_id == project_id]
        return sorted(tasks, key=lambda t: t.id)


def seed_store() -> InMemoryStore:
    """Sample data covering the cases the export filters need to handle:
    mixed statuses, an archived project, and a project with no tasks."""
    projects = [
        Project(
            id=1,
            name="Website Redesign",
            description="Refresh the marketing site.",
            created_at=_utc(2026, 9, 1),
            updated_at=_utc(2026, 11, 10),
        ),
        Project(
            id=2,
            name="Mobile App",
            description="First release of the iOS/Android app.",
            created_at=_utc(2026, 10, 5),
            updated_at=_utc(2026, 11, 12),
        ),
        Project(
            id=3,
            name="Old Landing Page",
            description="Replaced by the redesign.",
            archived=True,
            created_at=_utc(2025, 3, 15),
            updated_at=_utc(2026, 9, 1),
        ),
        Project(
            id=4,
            name="Q1 Planning",
            description="Not started yet.",
            created_at=_utc(2026, 11, 14),
            updated_at=_utc(2026, 11, 14),
        ),
    ]

    tasks = [
        Task(
            id=1,
            project_id=1,
            title="Draft new homepage copy",
            status=TaskStatus.DONE,
            priority=TaskPriority.HIGH,
            assignee="alex",
            tags=["content"],
            created_at=_utc(2026, 9, 2),
            updated_at=_utc(2026, 9, 20),
        ),
        Task(
            id=2,
            project_id=1,
            title="Build responsive nav bar",
            description="Must work at 320px width.",
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.HIGH,
            assignee="sam",
            due_date=date(2026, 11, 30),
            tags=["frontend"],
            created_at=_utc(2026, 9, 5),
            updated_at=_utc(2026, 11, 10),
        ),
        Task(
            id=3,
            project_id=1,
            title="Set up analytics",
            status=TaskStatus.TODO,
            priority=TaskPriority.LOW,
            created_at=_utc(2026, 10, 1),
            updated_at=_utc(2026, 10, 1),
        ),
        Task(
            id=4,
            project_id=1,
            title="Accessibility audit",
            status=TaskStatus.TODO,
            priority=TaskPriority.MEDIUM,
            assignee="alex",
            due_date=date(2026, 12, 15),
            tags=["a11y", "qa"],
            created_at=_utc(2026, 10, 3),
            updated_at=_utc(2026, 10, 3),
        ),
        Task(
            id=5,
            project_id=2,
            title="Login screen",
            status=TaskStatus.DONE,
            priority=TaskPriority.HIGH,
            assignee="jordan",
            tags=["auth"],
            created_at=_utc(2026, 10, 6),
            updated_at=_utc(2026, 10, 25),
        ),
        Task(
            id=6,
            project_id=2,
            title="Push notifications",
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.MEDIUM,
            assignee="jordan",
            due_date=date(2026, 12, 1),
            created_at=_utc(2026, 10, 20),
            updated_at=_utc(2026, 11, 12),
        ),
        Task(
            id=7,
            project_id=3,
            title="Archive old assets",
            status=TaskStatus.DONE,
            priority=TaskPriority.LOW,
            created_at=_utc(2025, 3, 16),
            updated_at=_utc(2026, 9, 1),
        ),
    ]

    return InMemoryStore(projects, tasks)
