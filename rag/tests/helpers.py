"""Small builders shared by the integration tests."""
from sqlalchemy import text

from app.ingest import ingest_document
from app.models import FakeEmbedder


def make_group(conn, name):
    gid = conn.execute(text("INSERT INTO groups (name) VALUES (:n) ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name "
                            "RETURNING id"), {"n": name}).scalar()
    conn.commit()
    return gid


def make_user(conn, email, groups=()):
    uid = conn.execute(text("INSERT INTO users (email, name) VALUES (:e, :e) RETURNING id"), {"e": email}).scalar()
    for g in groups:
        conn.execute(text("INSERT INTO user_groups (user_id, group_id) VALUES (:u, :g)"),
                     {"u": uid, "g": make_group(conn, g)})
    conn.commit()
    return uid


def make_document(conn, tmp_path, title, markdown, groups=()):
    """Write a markdown file, register it with access for `groups`, and ingest it."""
    path = tmp_path / f"{title.replace(' ', '_')}.md"
    path.write_text(markdown)
    doc_id = conn.execute(text("INSERT INTO documents (title, file_url) VALUES (:t, :f) RETURNING id"),
                          {"t": title, "f": str(path)}).scalar()
    for g in groups:
        conn.execute(text("INSERT INTO document_access (document_id, group_id) VALUES (:d, :g)"),
                     {"d": doc_id, "g": make_group(conn, g)})
    conn.commit()
    ingest_document(conn, doc_id, FakeEmbedder())
    return doc_id
