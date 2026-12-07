import re
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.exporter import ProjectNotFoundError, build_export
from app.main import app, get_store
from app.models import SCHEMA_VERSION, ExportDocument, ExportFilters, TaskStatus
from app.store import InMemoryStore, seed_store


@pytest.fixture
def store():
    # A fresh copy of the sample data for every test.
    return seed_store()


@pytest.fixture
def client(store):
    app.dependency_overrides[get_store] = lambda: store
    yield TestClient(app)
    app.dependency_overrides.clear()


def get_export(client, url):
    """Fetch an export, check it's a valid download, and return the parsed document."""
    response = client.get(url)
    assert response.status_code == 200, response.text
    assert re.fullmatch(
        r'attachment; filename="[a-z0-9_]+_\d{8}T\d{6}Z\.json"',
        response.headers["content-disposition"],
    )
    return ExportDocument.model_validate(response.json())


def task_ids(doc):
    return [t.id for p in doc.projects for t in p.tasks]


# --- /export -------------------------------------------------------------


def test_default_export_excludes_archived_projects(client):
    doc = get_export(client, "/export")

    assert doc.schema_version == SCHEMA_VERSION
    assert doc.counts.projects == 3
    assert doc.counts.tasks == 6
    assert all(not p.archived for p in doc.projects)
    assert 7 not in task_ids(doc)  # task in the archived project


def test_include_archived_exports_everything(client):
    doc = get_export(client, "/export?include_archived=true")

    assert doc.counts.projects == 4
    assert doc.counts.tasks == 7


def test_status_filter_keeps_projects_but_only_matching_tasks(client):
    doc = get_export(client, "/export?status=done")

    assert doc.counts.projects == 3  # projects with no done tasks are still listed
    assert task_ids(doc) == [1, 5]
    assert all(t.status == TaskStatus.DONE for p in doc.projects for t in p.tasks)


def test_project_filter(client):
    doc = get_export(client, "/export?project_id=1")

    assert [p.id for p in doc.projects] == [1]
    assert task_ids(doc) == [1, 2, 3, 4]
    assert doc.filters.project_id == 1


def test_filters_are_recorded_in_document(client):
    doc = get_export(client, "/export?status=todo&include_archived=true")

    assert doc.filters == ExportFilters(status=TaskStatus.TODO, include_archived=True)



def test_counts_match_contents(client):
    doc = get_export(client, "/export?include_archived=true")

    assert doc.counts.projects == len(doc.projects)
    assert doc.counts.tasks == sum(len(p.tasks) for p in doc.projects)


def test_tasks_are_nested_under_their_own_project(client):
    doc = get_export(client, "/export?include_archived=true")

    for project in doc.projects:
        assert all(t.project_id == project.id for t in project.tasks)


def test_project_with_no_tasks_is_still_exported(client):
    doc = get_export(client, "/export?project_id=4")

    assert doc.counts.projects == 1
    assert doc.projects[0].tasks == []


def test_unknown_project_returns_404(client):
    response = client.get("/export?project_id=99")

    assert response.status_code == 404
    assert response.json()["detail"] == "Project 99 not found"


def test_invalid_status_returns_422(client):
    assert client.get("/export?status=finished").status_code == 422


def test_empty_store_returns_valid_empty_document(client, store):
    app.dependency_overrides[get_store] = lambda: InMemoryStore()

    doc = get_export(client, "/export")

    assert doc.counts.projects == 0
    assert doc.counts.tasks == 0
    assert doc.projects == []


def test_export_round_trips_through_json(client):
    # Backup/migration: what we write out must parse back to the same data.
    response = client.get("/export?include_archived=true")
    doc = ExportDocument.model_validate_json(response.content)

    assert ExportDocument.model_validate_json(doc.model_dump_json()) == doc
    assert doc.exported_at.tzinfo is not None


# --- /projects/{id}/export ----------------------------------------------


def test_single_project_export(client):
    doc = get_export(client, "/projects/2/export")

    assert [p.id for p in doc.projects] == [2]
    assert task_ids(doc) == [5, 6]


def test_single_project_export_filename(client):
    response = client.get("/projects/2/export")

    assert 'filename="project_2_export_' in response.headers["content-disposition"]


def test_single_project_export_with_status(client):
    doc = get_export(client, "/projects/1/export?status=todo")

    assert task_ids(doc) == [3, 4]


def test_archived_project_can_be_exported_by_id(client):
    doc = get_export(client, "/projects/3/export")

    assert doc.projects[0].archived is True
    assert task_ids(doc) == [7]


def test_single_project_export_unknown_project_returns_404(client):
    assert client.get("/projects/99/export").status_code == 404


# --- browsing routes ----------------------------------------------------


def test_list_projects(client):
    response = client.get("/projects")

    assert response.status_code == 200
    assert [p["id"] for p in response.json()] == [1, 2, 3, 4]


def test_list_project_tasks(client):
    response = client.get("/projects/2/tasks")

    assert response.status_code == 200
    assert [t["id"] for t in response.json()] == [5, 6]


def test_list_tasks_unknown_project_returns_404(client):
    assert client.get("/projects/99/tasks").status_code == 404


# --- build_export (no HTTP) -----------------------------------------------


def test_build_export_uses_given_timestamp(store):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    doc = build_export(store.list_projects(), store.list_tasks(), now=now)

    assert doc.exported_at == now


def test_build_export_unknown_project_raises(store):
    with pytest.raises(ProjectNotFoundError):
        build_export(
            store.list_projects(),
            store.list_tasks(),
            ExportFilters(project_id=99),
        )
