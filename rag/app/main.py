"""HTTP API. Run with:  uvicorn app.main:app --reload"""
import logging
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from app import config
from app.answer import ask
from app.db import get_db
from app.models import LLM, Embedder, get_embedder, get_llm

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="Ask the Handbook")

ALLOWED_TYPES = {".pdf", ".docx", ".md", ".markdown"}
DB = Annotated[Connection, Depends(get_db)]


# ---------------------------------------------------------------- auth
# Local-dev stub: identity comes from the X-User-Email header. To move to SSO, replace only this
# function (e.g. validate a session cookie / OIDC token and look the user up by its email claim).
# Routes never read identity from the request body.

class CurrentUser(BaseModel):
    id: int
    email: str
    is_admin: bool


def get_current_user(db: DB, x_user_email: Annotated[str | None, Header()] = None) -> CurrentUser:
    if not x_user_email:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    row = db.execute(text("""
        SELECT u.id, u.email,
               EXISTS (SELECT 1 FROM user_groups ug JOIN groups g ON g.id = ug.group_id
                       WHERE ug.user_id = u.id AND g.name = 'admins') AS is_admin
        FROM users u WHERE u.email = :e
    """), {"e": x_user_email}).mappings().first()
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return CurrentUser(**row)


def require_admin(user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only")
    return user


User = Annotated[CurrentUser, Depends(get_current_user)]
Admin = Annotated[CurrentUser, Depends(require_admin)]


# ---------------------------------------------------------------- questions and feedback

class QuestionIn(BaseModel):
    question: str = Field(min_length=1)


class FeedbackIn(BaseModel):
    rating: int
    comment: str | None = None


@app.post("/api/questions")
def post_question(body: QuestionIn, user: User, db: DB,
                  embedder: Annotated[Embedder, Depends(get_embedder)],
                  llm: Annotated[LLM, Depends(get_llm)]) -> dict:
    return ask(db, user.id, body.question, embedder, llm).response


@app.post("/api/questions/{question_id}/feedback", status_code=204)
def post_feedback(question_id: int, body: FeedbackIn, user: User, db: DB) -> Response:
    own = db.execute(text("SELECT 1 FROM questions WHERE id = :q AND user_id = :u"),
                     {"q": question_id, "u": user.id}).first()
    if not own:  # someone else's question looks exactly like a missing one
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Question not found")
    inserted = db.execute(text("""
        INSERT INTO feedback (question_id, rating, comment) VALUES (:q, :r, :c)
        ON CONFLICT (question_id) DO NOTHING RETURNING question_id
    """), {"q": question_id, "r": body.rating, "c": body.comment}).first()
    db.commit()
    if not inserted:
        raise HTTPException(status.HTTP_409_CONFLICT, "Feedback already given for this question")
    return Response(status_code=204)


# ---------------------------------------------------------------- documents

@app.get("/api/documents/{document_id}")
def get_document(document_id: int, user: User, db: DB) -> dict:
    # Same permission filter as retrieval. Missing and forbidden give the identical 404,
    # so nobody can probe which document ids exist.
    row = db.execute(text("""
        SELECT d.id, d.title, d.version, d.status, d.updated_at
        FROM documents d
        WHERE d.id = :id
          AND EXISTS (SELECT 1 FROM document_access da
                      JOIN user_groups ug ON ug.group_id = da.group_id
                      WHERE da.document_id = d.id AND ug.user_id = :user_id)
    """), {"id": document_id, "user_id": user.id}).mappings().first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return dict(row)


# ---------------------------------------------------------------- admin

def _save_upload(file: UploadFile) -> str:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_TYPES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"File type must be one of {sorted(ALLOWED_TYPES)}")
    storage = Path(config.STORAGE_DIR).resolve()
    storage.mkdir(parents=True, exist_ok=True)
    path = storage / f"{uuid.uuid4().hex}{suffix}"  # our own name: never trust the uploaded filename as a path
    path.write_bytes(file.file.read())
    return str(path)


def _check_groups(db: Connection, group_ids: list[int]) -> list[int]:
    ids = sorted(set(group_ids))
    found = db.execute(text("SELECT count(*) FROM groups WHERE id = ANY(:ids)"), {"ids": ids}).scalar()
    if found != len(ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown group id")
    return ids


def _set_access(db: Connection, document_id: int, group_ids: list[int]) -> None:
    db.execute(text("DELETE FROM document_access WHERE document_id = :d"), {"d": document_id})
    for g in group_ids:
        db.execute(text("INSERT INTO document_access (document_id, group_id) VALUES (:d, :g)"),
                   {"d": document_id, "g": g})


def _queue_ingest(db: Connection, document_id: int) -> None:
    db.execute(text("INSERT INTO ingest_jobs (document_id) VALUES (:d)"), {"d": document_id})


def _require_document(db: Connection, document_id: int) -> dict:
    row = db.execute(text("SELECT id, file_url FROM documents WHERE id = :d"), {"d": document_id}).mappings().first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return dict(row)


@app.post("/api/admin/documents", status_code=202)
def upload_document(admin: Admin, db: DB, file: Annotated[UploadFile, File()],
                    group_ids: Annotated[list[int], Form()] = []) -> dict:  # noqa: B006
    ids = _check_groups(db, group_ids)
    path = _save_upload(file)
    title = Path(file.filename or "Untitled").stem.replace("_", " ").replace("-", " ")
    doc_id = db.execute(text("INSERT INTO documents (title, file_url) VALUES (:t, :f) RETURNING id"),
                        {"t": title, "f": path}).scalar()
    _set_access(db, doc_id, ids)
    _queue_ingest(db, doc_id)
    db.commit()
    return {"id": doc_id, "status": "pending"}


@app.put("/api/admin/documents/{document_id}", status_code=202)
def replace_document(document_id: int, admin: Admin, db: DB, file: Annotated[UploadFile, File()]) -> dict:
    doc = _require_document(db, document_id)
    path = _save_upload(file)
    db.execute(text("UPDATE documents SET file_url = :f, updated_at = now() WHERE id = :d"),
               {"f": path, "d": document_id})
    _queue_ingest(db, document_id)  # old chunks stay searchable until the worker swaps in the new ones
    db.commit()
    Path(doc["file_url"]).unlink(missing_ok=True)
    return {"id": document_id, "status": "pending"}


class AccessIn(BaseModel):
    group_ids: list[int]


@app.put("/api/admin/documents/{document_id}/access", status_code=204)
def set_document_access(document_id: int, body: AccessIn, admin: Admin, db: DB) -> Response:
    _require_document(db, document_id)
    _set_access(db, document_id, _check_groups(db, body.group_ids))
    db.commit()  # takes effect immediately: retrieval reads document_access on every query
    return Response(status_code=204)


@app.delete("/api/admin/documents/{document_id}", status_code=204)
def delete_document(document_id: int, admin: Admin, db: DB) -> Response:
    doc = _require_document(db, document_id)
    db.execute(text("DELETE FROM documents WHERE id = :d"), {"d": document_id})  # chunks, access, jobs cascade
    db.commit()
    Path(doc["file_url"]).unlink(missing_ok=True)
    return Response(status_code=204)
