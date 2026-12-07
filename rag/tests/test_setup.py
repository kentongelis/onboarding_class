"""Setup checks: the schema exists and works, and the fake models behave sensibly."""
import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import to_vector
from app.models import FakeEmbedder, FakeLLM, get_embedder, get_llm


def test_all_tables_exist(conn):
    rows = conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).scalars()
    assert {"users", "groups", "user_groups", "documents", "document_access", "chunks",
            "questions", "citations", "feedback", "ingest_jobs"} <= set(rows)


def _add_chunk(conn, doc_id, body):
    vec = FakeEmbedder().embed([body])[0]
    conn.execute(
        text("""INSERT INTO chunks (document_id, section_path, page, text, embedding, search_text)
                VALUES (:d, 'S', 1, :t, CAST(:e AS vector), to_tsvector('english', :t))"""),
        {"d": doc_id, "t": body, "e": to_vector(vec)},
    )


def test_vector_and_keyword_search_work(conn):
    doc_id = conn.execute(text("INSERT INTO documents (title, file_url) VALUES ('Handbook', 'x') RETURNING id")).scalar()
    _add_chunk(conn, doc_id, "Employees get 20 vacation days per year")
    _add_chunk(conn, doc_id, "Expense reports are due within 30 days")

    # Vector search: <=> is cosine distance, so smallest distance = most similar
    q = to_vector(FakeEmbedder().embed(["how many vacation days per year"])[0])
    top = conn.execute(text("SELECT text FROM chunks ORDER BY embedding <=> CAST(:q AS vector) LIMIT 1"), {"q": q}).scalar()
    assert "vacation" in top

    # Keyword search: @@ matches a tsvector against a query ('reports' matches 'report' via stemming)
    hits = conn.execute(text(
        "SELECT text FROM chunks WHERE search_text @@ plainto_tsquery('english', 'expense report')")).scalars().all()
    assert hits == ["Expense reports are due within 30 days"]


def test_only_one_feedback_per_question(conn):
    uid = conn.execute(text("INSERT INTO users (email, name) VALUES ('a@co.com', 'A') RETURNING id")).scalar()
    qid = conn.execute(text(
        "INSERT INTO questions (user_id, question, answer, status) VALUES (:u, 'q', 'a', 'answered') RETURNING id"),
        {"u": uid}).scalar()
    conn.execute(text("INSERT INTO feedback (question_id, rating) VALUES (:q, 1)"), {"q": qid})
    with pytest.raises(IntegrityError):
        conn.execute(text("INSERT INTO feedback (question_id, rating) VALUES (:q, -1)"), {"q": qid})


def test_fake_embedder_is_deterministic_and_similarity_aware():
    e = FakeEmbedder()
    a, b, c = e.embed(["parental leave policy", "parental leave policy", "laptop security rules"])
    dot = lambda x, y: sum(i * j for i, j in zip(x, y))  # vectors are normalised, so dot = cosine similarity
    assert a == b and len(a) == 1536
    assert dot(a, b) == pytest.approx(1.0)
    assert dot(a, c) < 0.5


def test_fake_llm_returns_scripted_json_and_token_counts():
    llm = FakeLLM(lambda s, u: json.dumps({"answerable": True, "answer": "20 days", "cited_chunk_ids": [1]}))
    result = llm.complete("system prompt", "user prompt")
    assert json.loads(result.text)["answer"] == "20 days"
    assert result.input_tokens > 0 and result.output_tokens > 0


def test_fake_mode_picks_fake_models():
    assert isinstance(get_embedder(), FakeEmbedder)
    assert isinstance(get_llm(), FakeLLM)
