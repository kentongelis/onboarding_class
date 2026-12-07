"""Ingestion against the real database, with the fake embedder."""
import pytest
from sqlalchemy import event, text

import app.ingest as ingest
from app import config
from app.db import engine
from app.ingest import ingest_document, run_once
from app.models import FakeEmbedder


class CountingEmbedder(FakeEmbedder):
    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        return super().embed(texts)


def add_document(conn, path, title="Handbook"):
    doc_id = conn.execute(text("INSERT INTO documents (title, file_url) VALUES (:t, :f) RETURNING id"),
                          {"t": title, "f": str(path)}).scalar()
    conn.commit()
    return doc_id


def chunk_texts(c, doc_id):
    return c.execute(text("SELECT text FROM chunks WHERE document_id = :d ORDER BY id"), {"d": doc_id}).scalars().all()


def test_ingest_stores_chunks_with_embeddings_and_keywords(conn, tmp_path):
    f = tmp_path / "leave.md"
    f.write_text("# Leave\n\nEmployees get 20 vacation days.\n")
    doc_id = add_document(conn, f)

    assert ingest_document(conn, doc_id, FakeEmbedder()) == "ingested"

    row = conn.execute(text("""SELECT section_path, text, vector_dims(embedding) AS dims,
                                      search_text @@ plainto_tsquery('english', 'vacation') AS keyword_hit
                               FROM chunks WHERE document_id = :d"""), {"d": doc_id}).mappings().one()
    assert row["section_path"] == "Leave"
    assert row["text"] == "Handbook > Leave\n\nEmployees get 20 vacation days."
    assert row["dims"] == 1536 and row["keyword_hit"]
    doc = conn.execute(text("SELECT status, content_hash, version FROM documents WHERE id = :d"), {"d": doc_id}).one()
    assert doc.status == "ready" and doc.content_hash and doc.version == 1


def test_unchanged_content_is_not_reprocessed(conn, tmp_path):
    f = tmp_path / "leave.md"
    f.write_text("# Leave\n\nEmployees get 20 vacation days.\n")
    doc_id = add_document(conn, f)
    embedder = CountingEmbedder()

    ingest_document(conn, doc_id, embedder)
    assert ingest_document(conn, doc_id, embedder) == "unchanged"
    assert embedder.calls == 1  # the second run never paid for embeddings


def test_update_swaps_chunks_atomically(conn, tmp_path):
    f = tmp_path / "leave.md"
    f.write_text("# Leave\n\nOLD: employees get 20 vacation days.\n\n# Sick\n\nOLD: 5 sick days.\n")
    doc_id = add_document(conn, f)
    ingest_document(conn, doc_id, FakeEmbedder())
    old = chunk_texts(conn, doc_id)

    f.write_text("# Leave\n\nNEW: employees get 25 vacation days.\n")
    seen_by_reader = []

    # Right before the ingest transaction commits, look at the document from a second connection.
    # The old chunks are already deleted and the new ones inserted inside that transaction,
    # but an outside reader must still see exactly the old set.
    def peek(_conn):
        with engine.connect() as reader:
            seen_by_reader.append(chunk_texts(reader, doc_id))

    event.listen(conn, "commit", peek)
    ingest_document(conn, doc_id, FakeEmbedder())
    event.remove(conn, "commit", peek)

    assert seen_by_reader and all(snapshot == old for snapshot in seen_by_reader)
    assert chunk_texts(conn, doc_id) == ["Handbook > Leave\n\nNEW: employees get 25 vacation days."]
    assert conn.execute(text("SELECT version FROM documents WHERE id = :d"), {"d": doc_id}).scalar() == 2


def test_failed_update_leaves_old_chunks_untouched(conn, tmp_path, monkeypatch):
    f = tmp_path / "leave.md"
    f.write_text("# Leave\n\nOLD: employees get 20 vacation days.\n")
    doc_id = add_document(conn, f)
    ingest_document(conn, doc_id, FakeEmbedder())
    old = chunk_texts(conn, doc_id)

    f.write_text("# Leave\n\nNEW: employees get 25 vacation days.\n")
    monkeypatch.setattr(ingest, "to_vector", lambda v: "not a vector")  # the INSERT will fail after the DELETE ran
    with pytest.raises(Exception):
        ingest_document(conn, doc_id, FakeEmbedder())
    conn.rollback()

    assert chunk_texts(conn, doc_id) == old  # the DELETE was rolled back with the failed INSERT


def test_worker_runs_a_queued_job(conn, tmp_path):
    f = tmp_path / "leave.md"
    f.write_text("# Leave\n\nEmployees get 20 vacation days.\n")
    doc_id = add_document(conn, f)
    conn.execute(text("INSERT INTO ingest_jobs (document_id) VALUES (:d)"), {"d": doc_id})
    conn.commit()

    assert run_once(conn, FakeEmbedder()) is not None
    job = conn.execute(text("SELECT status, attempts FROM ingest_jobs")).one()
    assert (job.status, job.attempts) == ("done", 1)
    assert run_once(conn, FakeEmbedder()) is None  # nothing left to do


def test_worker_retries_failed_jobs_up_to_the_limit(conn, tmp_path):
    doc_id = add_document(conn, tmp_path / "missing.md")  # file doesn't exist: every attempt fails
    conn.execute(text("INSERT INTO ingest_jobs (document_id) VALUES (:d)"), {"d": doc_id})
    conn.commit()

    for _ in range(config.MAX_INGEST_ATTEMPTS):
        assert run_once(conn, FakeEmbedder()) is not None
    assert run_once(conn, FakeEmbedder()) is None  # gave up: no more retries

    job = conn.execute(text("SELECT status, attempts, error FROM ingest_jobs")).one()
    assert job.status == "failed" and job.attempts == config.MAX_INGEST_ATTEMPTS
    assert "FileNotFoundError" in job.error
    assert conn.execute(text("SELECT status FROM documents WHERE id = :d"), {"d": doc_id}).scalar() == "failed"
