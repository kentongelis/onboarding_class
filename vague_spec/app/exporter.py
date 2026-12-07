"""Builds the JSON export document from projects and tasks.

Pure functions only: no web or storage code here, so the logic is easy to
test and reuse (e.g. from a CLI or a scheduled backup job later).
"""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable, Optional

from app.models import (
    ExportCounts,
    ExportDocument,
    ExportFilters,
    Project,
    ProjectExport,
    Task,
)


class ProjectNotFoundError(Exception):
    """Raised when the export is filtered to a project id that doesn't exist."""

    def __init__(self, project_id: int):
        super().__init__(f"Project {project_id} not found")
        self.project_id = project_id


def _select_projects(projects: list[Project], filters: ExportFilters) -> list[Project]:
    if filters.project_id is not None:
        selected = [p for p in projects if p.id == filters.project_id]
        if not selected:
            raise ProjectNotFoundError(filters.project_id)
        # Asking for a project by id exports it even if it's archived:
        # the archived filter only applies to bulk exports.
        return selected

    if filters.include_archived:
        return projects
    return [p for p in projects if not p.archived]


def build_export(
    projects: Iterable[Project],
    tasks: Iterable[Task],
    filters: Optional[ExportFilters] = None,
    now: Optional[datetime] = None,
) -> ExportDocument:
    """Return an ExportDocument with tasks nested under their projects.

    - Projects are kept even when they have no (matching) tasks, so a backup
      preserves every selected project.
    - Tasks whose project isn't selected are left out.
    - `now` can be passed in to make `exported_at` predictable in tests.
    """
    filters = filters or ExportFilters()
    exported_at = now or datetime.now(timezone.utc)

    selected = sorted(_select_projects(list(projects), filters), key=lambda p: p.id)
    selected_ids = {p.id for p in selected}

    tasks_by_project: dict[int, list[Task]] = defaultdict(list)
    for task in sorted(tasks, key=lambda t: t.id):
        if task.project_id not in selected_ids:
            continue
        if filters.status is not None and task.status != filters.status:
            continue
        tasks_by_project[task.project_id].append(task)

    exported_projects = [
        ProjectExport(**project.model_dump(), tasks=tasks_by_project[project.id])
        for project in selected
    ]

    return ExportDocument(
        exported_at=exported_at,
        filters=filters,
        
        counts=ExportCounts(
            projects=len(exported_projects),
            tasks=sum(len(p.tasks) for p in exported_projects),
        ),
        projects=exported_projects,
    )
