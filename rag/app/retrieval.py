"""Hybrid retrieval: top 20 by vector similarity + top 20 by keyword, merged with reciprocal rank fusion.

The permission filter lives INSIDE both SQL queries, so chunks from documents the user can't read are
never returned to Python at all (and so can never reach the LLM).
"""
import re
from dataclasses import dataclass

from sqlalchemy import Connection, text

from app.db import to_vector

CANDIDATES = 20  # per search method
TOP_K = 6        # passages kept after fusion
RRF_K = 60       # standard RRF constant: dampens the gap between rank 1 and rank 2

# Deny by default: a chunk is visible only if its document has an access row for a group the user is in.
# A document with no access rows matches nothing here, so it's invisible to everyone.
PERMISSION_FILTER = """
    EXISTS (
        SELECT 1
        FROM document_access da
        JOIN user_groups ug ON ug.group_id = da.group_id
        WHERE da.document_id = c.document_id
          AND ug.user_id = :user_id
    )
"""

CHUNK_COLUMNS = "c.id, c.document_id, d.title, d.version, c.section_path, c.page, c.text"


@dataclass
class RetrievedChunk:
    id: int
    document_id: int
    title: str
    version: int
    section_path: str
    page: int | None
    text: str
    similarity: float | None = None  # cosine similarity, if it came up in the vector search


@dataclass
class Retrieval:
    chunks: list[RetrievedChunk]  # the fused top 6
    best_similarity: float        # best cosine similarity among the vector candidates (0 if none)
    keyword_hits: int             # how many chunks matched the keyword search


def vector_search(conn: Connection, user_id: int, query_vector: list[float]) -> list[RetrievedChunk]:
    rows = conn.execute(text(f"""
        SELECT {CHUNK_COLUMNS}, 1 - (c.embedding <=> CAST(:q AS vector)) AS similarity
        FROM chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE {PERMISSION_FILTER}
        ORDER BY c.embedding <=> CAST(:q AS vector)
        LIMIT :limit
    """), {"q": to_vector(query_vector), "user_id": user_id, "limit": CANDIDATES}).mappings()
    return [RetrievedChunk(**r) for r in rows]


def keyword_query(question: str) -> str:
    """Turn a question into an OR query: 'vacation | days | ...'. Postgres drops stopwords and stems each word.

    Only [a-z0-9] words get through, so user text can't inject tsquery syntax.
    """
    return " | ".join(dict.fromkeys(re.findall(r"[a-z0-9]+", question.lower())))


def keyword_search(conn: Connection, user_id: int, question: str) -> list[RetrievedChunk]:
    query = keyword_query(question)
    if not query:
        return []
    rows = conn.execute(text(f"""
        SELECT {CHUNK_COLUMNS}
        FROM chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.search_text @@ to_tsquery('english', :tsq)
          AND {PERMISSION_FILTER}
        ORDER BY ts_rank_cd(c.search_text, to_tsquery('english', :tsq)) DESC, c.id
        LIMIT :limit
    """), {"tsq": query, "user_id": user_id, "limit": CANDIDATES}).mappings()
    return [RetrievedChunk(**r) for r in rows]


def rrf(rankings: list[list[int]], k: int = RRF_K, top_n: int = TOP_K) -> list[int]:
    """Reciprocal rank fusion: each list gives an item 1 / (k + rank). Sum across lists, highest first.

    An item ranked well by BOTH methods beats one ranked first by only one. Ties keep first-seen order.
    """
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda item: -scores[item])[:top_n]


def retrieve(conn: Connection, user_id: int, question: str, query_vector: list[float]) -> Retrieval:
    by_vector = vector_search(conn, user_id, query_vector)
    by_keyword = keyword_search(conn, user_id, question)

    found = {c.id: c for c in by_keyword} | {c.id: c for c in by_vector}  # vector copy carries the similarity
    top_ids = rrf([[c.id for c in by_vector], [c.id for c in by_keyword]])
    return Retrieval(
        chunks=[found[i] for i in top_ids],
        best_similarity=max((c.similarity for c in by_vector), default=0.0),
        keyword_hits=len(by_keyword),
    )
