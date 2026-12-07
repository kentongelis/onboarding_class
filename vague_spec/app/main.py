"""FastAPI app: browse projects/tasks and download JSON exports."""

from typing import Optional

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse

from app.exporter import ProjectNotFoundError, build_export
from app.models import ExportDocument, ExportFilters, Project, Task, TaskStatus
from app.store import InMemoryStore, seed_store

app = FastAPI(
    title="Project & Task Export API",
    description="Export projects and tasks as JSON for backup or migration.",
    version="1.0.0",
)

_store = seed_store()


def get_store() -> InMemoryStore:
    """Dependency so tests can swap in their own store via app.dependency_overrides."""
    return _store


def _download(doc: ExportDocument, filename_prefix: str) -> JSONResponse:
    """Return the export as a JSON file download."""
    timestamp = doc.exported_at.strftime("%Y%m%dT%H%M%SZ")
    filename = f"{filename_prefix}_{timestamp}.json"
    return JSONResponse(
        content=doc.model_dump(mode="json"),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _export(store: InMemoryStore, filters: ExportFilters, filename_prefix: str) -> JSONResponse:
    try:
        doc = build_export(store.list_projects(), store.list_tasks(), filters)
    except ProjectNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _download(doc, filename_prefix)


@app.get("/projects", response_model=list[Project])
def list_projects(store: InMemoryStore = Depends(get_store)):
    return store.list_projects()


@app.get("/projects/{project_id}/tasks", response_model=list[Task])
def list_project_tasks(project_id: int, store: InMemoryStore = Depends(get_store)):
    if store.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail=f"Project {project_id} not found")
    return store.list_tasks(project_id)


@app.get(
    "/export",
    responses={200: {"model": ExportDocument, "description": "JSON export file"}},
)
def export_all(
    project_id: Optional[int] = None,
    status: Optional[TaskStatus] = None,
    include_archived: bool = False,
    store: InMemoryStore = Depends(get_store),
):
    """Download projects and their tasks as a JSON file."""
    filters = ExportFilters(
        project_id=project_id, status=status, include_archived=include_archived
    )
    return _export(store, filters, "export")


@app.get(
    "/projects/{project_id}/export",
    responses={200: {"model": ExportDocument, "description": "JSON export file"}},
)
def export_project(
    project_id: int,
    status: Optional[TaskStatus] = None,
    store: InMemoryStore = Depends(get_store),
):
    """Download a single project and its tasks as a JSON file."""
    filters = ExportFilters(project_id=project_id, status=status)
    return _export(store, filters, f"project_{project_id}_export")
