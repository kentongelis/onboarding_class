"""Data models for projects, tasks, and the JSON export document."""

from datetime import date
from enum import Enum
from typing import Optional

from pydantic import AwareDatetime, BaseModel, Field

# Bump when the export format changes so importers can handle old backups.
SCHEMA_VERSION = "1.0"


class TaskStatus(str, Enum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class TaskPriority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Task(BaseModel):
    id: int
    project_id: int
    title: str
    description: str = ""
    status: TaskStatus = TaskStatus.TODO
    priority: TaskPriority = TaskPriority.MEDIUM
    assignee: Optional[str] = None
    due_date: Optional[date] = None
    tags: list[str] = Field(default_factory=list)
    # AwareDatetime rejects timestamps without a timezone, keeping backups unambiguous.
    created_at: AwareDatetime
    updated_at: AwareDatetime


class Project(BaseModel):
    id: int
    name: str
    description: str = ""
    archived: bool = False
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ProjectExport(Project):
    """A project with its tasks nested inside, as it appears in an export."""

    tasks: list[Task] = Field(default_factory=list)


class ExportFilters(BaseModel):
    """The filters used to produce an export, recorded in the document itself."""

    project_id: Optional[int] = None
    status: Optional[TaskStatus] = None
    include_archived: bool = False


class ExportCounts(BaseModel):
    projects: int
    tasks: int


class ExportDocument(BaseModel):
    """Top-level JSON export: self-describing so it can be re-imported later."""

    schema_version: str = SCHEMA_VERSION
    exported_at: AwareDatetime
    filters: ExportFilters
    counts: ExportCounts
    projects: list[ProjectExport]
