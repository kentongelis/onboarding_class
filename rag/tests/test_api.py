"""HTTP endpoints, end to end (fake models, real database)."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import config
from app.ingest import run_once
from app.main import app
from app.models import FakeEmbedder
from tests.helpers import make_document, make_group, make_user

client = TestClient(app)
LEAVE = "# Leave\n\n## Vacation\n\nFull-time employees get 20 vacation days per year.\n"


def as_user(email):
    return {"X-User-Email": email}


EMP, OTHER, ADMIN = as_user("emp@co.com"), as_user("other@co.com"), as_user("admin@co.com")


@pytest.fixture
def world(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STORAGE_DIR", str(tmp_path / "storage"))
    make_user(conn, "emp@co.com", ["employees"])
    make_user(conn, "other@co.com", ["employees"])
    make_user(conn, "admin@co.com", ["admins"])
    leave = make_document(conn, tmp_path, "Handbook", LEAVE, groups=["employees"])
    secret = make_document(conn, tmp_path, "Comp Guide", "# Pay\n\nSecret pay bands.\n", groups=["managers"])
    draft = make_document(conn, tmp_path, "Draft", "# Draft\n\nNot published.\n", groups=[])
    return {"leave": leave, "secret": secret, "draft": draft,
            "employees": make_group(conn, "employees"), "managers": make_group(conn, "managers")}


# ---------------------------------------------------------------- auth

def test_requests_without_a_known_user_are_rejected(world):
    assert client.post("/api/questions", json={"question": "hi"}).status_code == 401
    assert client.post("/api/questions", json={"question": "hi"}, headers=as_user("nobody@co.com")).status_code == 401


def test_identity_in_the_body_is_ignored(world, conn):
    res = client.post("/api/questions", headers=EMP, json={"question": "vacation days?", "user_id": 999})
    owner = conn.execute(text("SELECT u.email FROM questions q JOIN users u ON u.id = q.user_id WHERE q.id = :id"),
                         {"id": res.json()["id"]}).scalar()
    assert owner == "emp@co.com"


# ---------------------------------------------------------------- questions

def test_question_is_answered_with_citations(world):
    res = client.post("/api/questions", headers=EMP, json={"question": "How many vacation days do full-time employees get?"})
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "answered" and "20" in body["answer"]
    assert body["citations"][0]["document_id"] == world["leave"]
    assert body["citations"][0]["section_path"] == "Leave > Vacation"


def test_unanswerable_question_returns_unknown(world):
    body = client.post("/api/questions", headers=EMP, json={"question": "What is the CEO's favorite restaurant?"}).json()
    assert body["status"] == "unknown"
    assert body["answer"] == "I don't know. I couldn't find this in the documents available to you. Please ask HR."
    assert body["citations"] == []


def test_empty_question_is_rejected(world):
    assert client.post("/api/questions", headers=EMP, json={"question": ""}).status_code == 422


# ---------------------------------------------------------------- feedback

def test_feedback_on_own_question_once(world, conn):
    qid = client.post("/api/questions", headers=EMP, json={"question": "vacation days?"}).json()["id"]
    assert client.post(f"/api/questions/{qid}/feedback", headers=EMP, json={"rating": 1, "comment": "great"}).status_code == 204
    assert conn.execute(text("SELECT rating, comment FROM feedback WHERE question_id = :q"), {"q": qid}).one() == (1, "great")
    assert client.post(f"/api/questions/{qid}/feedback", headers=EMP, json={"rating": -1}).status_code == 409


def test_feedback_on_someone_elses_question_looks_missing(world):
    qid = client.post("/api/questions", headers=EMP, json={"question": "vacation days?"}).json()["id"]
    other = client.post(f"/api/questions/{qid}/feedback", headers=OTHER, json={"rating": 1})
    missing = client.post("/api/questions/999999/feedback", headers=OTHER, json={"rating": 1})
    assert other.status_code == missing.status_code == 404
    assert other.json() == missing.json()


# ---------------------------------------------------------------- documents

def test_readable_document_is_returned(world):
    res = client.get(f"/api/documents/{world['leave']}", headers=EMP)
    assert res.status_code == 200
    assert res.json()["title"] == "Handbook" and "file_url" not in res.json()


def test_missing_and_forbidden_documents_get_the_same_404(world):
    forbidden = client.get(f"/api/documents/{world['secret']}", headers=EMP)
    missing = client.get("/api/documents/999999", headers=EMP)
    assert forbidden.status_code == missing.status_code == 404
    assert forbidden.json() == missing.json()


def test_document_with_no_access_rows_is_404_even_for_admins(world):
    assert client.get(f"/api/documents/{world['draft']}", headers=ADMIN).status_code == 404


# ---------------------------------------------------------------- admin

def test_admin_endpoints_reject_non_admins(world):
    d = world["leave"]
    file = {"file": ("x.md", b"# X\n\ny\n")}
    assert client.post("/api/admin/documents", headers=EMP, files=file).status_code == 403
    assert client.put(f"/api/admin/documents/{d}", headers=EMP, files=file).status_code == 403
    assert client.put(f"/api/admin/documents/{d}/access", headers=EMP, json={"group_ids": []}).status_code == 403
    assert client.delete(f"/api/admin/documents/{d}", headers=EMP).status_code == 403


def test_upload_queues_ingestion_then_document_becomes_searchable(world, conn):
    res = client.post("/api/admin/documents", headers=ADMIN,
                      files={"file": ("remote_work.md", b"# Remote Work\n\nEmployees may work remotely 2 days a week.\n")},
                      data={"group_ids": [str(world["employees"])]})
    assert res.status_code == 202
    doc_id = res.json()["id"]
    assert conn.execute(text("SELECT status FROM ingest_jobs WHERE document_id = :d"), {"d": doc_id}).scalar() == "queued"

    run_once(conn, FakeEmbedder())  # what the background worker does

    assert client.get(f"/api/documents/{doc_id}", headers=EMP).json()["status"] == "ready"
    body = client.post("/api/questions", headers=EMP, json={"question": "How many days a week may employees work remotely?"}).json()
    assert body["status"] == "answered" and body["citations"][0]["document_id"] == doc_id


def test_upload_rejects_bad_file_types_and_unknown_groups(world):
    bad_type = client.post("/api/admin/documents", headers=ADMIN, files={"file": ("x.exe", b"MZ")})
    bad_group = client.post("/api/admin/documents", headers=ADMIN, files={"file": ("x.md", b"# X\n\ny\n")},
                            data={"group_ids": ["999999"]})
    assert bad_type.status_code == 400 and bad_group.status_code == 400


def test_replacing_a_document_reingests_new_content(world, conn):
    res = client.put(f"/api/admin/documents/{world['leave']}", headers=ADMIN,
                     files={"file": ("leave.md", b"# Leave\n\n## Vacation\n\nFull-time employees get 25 vacation days per year.\n")})
    assert res.status_code == 202
    run_once(conn, FakeEmbedder())

    body = client.post("/api/questions", headers=EMP, json={"question": "How many vacation days do full-time employees get?"}).json()
    assert "25" in body["answer"]
    assert body["citations"][0]["doc_version"] == 2


def test_changing_access_takes_effect_immediately(world):
    assert client.get(f"/api/documents/{world['leave']}", headers=EMP).status_code == 200
    res = client.put(f"/api/admin/documents/{world['leave']}/access", headers=ADMIN, json={"group_ids": [world["managers"]]})
    assert res.status_code == 204
    assert client.get(f"/api/documents/{world['leave']}", headers=EMP).status_code == 404
    body = client.post("/api/questions", headers=EMP, json={"question": "How many vacation days do full-time employees get?"}).json()
    assert body["status"] == "unknown"


def test_delete_removes_document_chunks_and_file(world, conn):
    file_url = conn.execute(text("SELECT file_url FROM documents WHERE id = :d"), {"d": world["leave"]}).scalar()
    assert client.delete(f"/api/admin/documents/{world['leave']}", headers=ADMIN).status_code == 204
    assert client.get(f"/api/documents/{world['leave']}", headers=EMP).status_code == 404
    assert conn.execute(text("SELECT count(*) FROM chunks WHERE document_id = :d"), {"d": world["leave"]}).scalar() == 0
    assert not Path(file_url).exists()
    assert client.delete(f"/api/admin/documents/{world['leave']}", headers=ADMIN).status_code == 404
