"""Ingestion: turn an uploaded file into searchable chunks.

    file -> extract (headings + pages) -> chunk (<=500 tokens, 75 overlap) -> embed -> swap into DB

Run the background worker with:  python -m app.ingest
"""
import hashlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import tiktoken
from sqlalchemy import Connection, text

from app import config
from app.db import engine, to_vector
from app.models import Embedder, get_embedder

MAX_TOKENS = 500
OVERLAP_TOKENS = 75
ENC = tiktoken.get_encoding("cl100k_base")  # same tokenizer family as text-embedding-3-small


def count_tokens(s: str) -> int:
    return len(ENC.encode(s))


# ============================================================== 1. extract

@dataclass
class Block:
    """One unit we try never to split: a paragraph, a whole table, or a whole numbered list."""
    text: str
    page: int | None = None


@dataclass
class Section:
    path: list[str]                          # heading path, e.g. ["Leave", "Vacation"]
    blocks: list[Block] = field(default_factory=list)


def extract(path: str) -> list[Section]:
    suffix = Path(path).suffix.lower()
    if suffix in (".md", ".markdown", ".txt"):
        return _extract_lines(Path(path).read_text().splitlines(), page=None, markdown=True)
    if suffix == ".docx":
        return _extract_docx(path)
    if suffix == ".pdf":
        return _extract_pdf(path)
    raise ValueError(f"Unsupported file type: {suffix}")


_LIST_ITEM = re.compile(r"^\s*\d+[.)]\s")
_TABLE_ROW = re.compile(r"^\s*\|")
_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)")
_PDF_HEADING = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+([A-Z][^.]{0,80})$")  # "2.1 Vacation Leave"


def _pdf_heading(line: str) -> re.Match | None:
    """PDFs have no heading markup, so guess: a numbered line in Title Case ("2.1 Vacation Leave").
    The Title Case check stops list items like "1. Submit the form to HR" being taken for headings."""
    m = _PDF_HEADING.match(line.strip())
    if m and all(w[0].isupper() for w in m.group(2).split() if len(w) > 3):
        return m
    return None


def _kind(line: str) -> str:
    if _TABLE_ROW.match(line):
        return "table"
    if _LIST_ITEM.match(line):
        return "list"
    return "para"


def _extract_lines(lines: list[str], page: int | None, markdown: bool,
                   sections: list[Section] | None = None) -> list[Section]:
    """Shared by Markdown and PDF: walk lines, track headings, group lines into blocks.

    Consecutive table rows form one block; consecutive numbered items form one block
    (blank lines between list items don't break the list). Other text splits on blank lines.
    """
    sections = sections if sections is not None else [Section(path=[])]
    current: list[str] = []
    current_kind = None

    def flush():
        nonlocal current, current_kind
        if current:
            sections[-1].blocks.append(Block("\n".join(current), page))
        current, current_kind = [], None

    for line in lines:
        heading = _MD_HEADING.match(line) if markdown else _pdf_heading(line)
        if heading:
            flush()
            if markdown:
                level, title = len(heading.group(1)), heading.group(2).strip()
            else:
                level, title = heading.group(1).count(".") + 1, line.strip()
            parent = sections[-1].path[: level - 1]
            sections.append(Section(path=parent + [title]))
            continue
        if not line.strip():
            if current_kind != "list":  # a blank line ends a paragraph or table, not a list
                flush()
            continue
        kind = _kind(line)
        if current and kind != current_kind:
            # an indented line under a list item is a continuation of that item; anything else starts a new block
            continuation = current_kind == "list" and kind == "para" and line.startswith((" ", "\t"))
            if not continuation:
                flush()
        if not current:
            current_kind = kind
        current.append(line)
    flush()
    return [s for s in sections if s.blocks]


def _extract_pdf(path: str) -> list[Section]:
    from pypdf import PdfReader

    sections: list[Section] = [Section(path=[])]
    for page_no, page in enumerate(PdfReader(path).pages, start=1):
        _extract_lines((page.extract_text() or "").splitlines(), page=page_no, markdown=False, sections=sections)
    return [s for s in sections if s.blocks]


def _extract_docx(path: str) -> list[Section]:
    """Walk paragraphs and tables in document order. 'Heading N' styles set the heading path.

    DOCX files don't store page numbers (pages are decided when rendering), so page is None.
    """
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = docx.Document(path)
    sections = [Section(path=[])]
    list_lines: list[str] = []

    def flush_list():
        if list_lines:
            sections[-1].blocks.append(Block("\n".join(list_lines)))
            list_lines.clear()

    for el in d.element.body.iterchildren():
        tag = el.tag.split("}")[-1]
        if tag == "tbl":
            flush_list()
            rows = ["| " + " | ".join(c.text.strip() for c in r.cells) + " |" for r in Table(el, d).rows]
            sections[-1].blocks.append(Block("\n".join(rows)))
        elif tag == "p":
            p = Paragraph(el, d)
            style, body = (p.style.name if p.style else ""), p.text.strip()
            if style.startswith("Heading") and body:
                flush_list()
                level = int(style.split()[-1]) if style.split()[-1].isdigit() else 1
                sections.append(Section(path=sections[-1].path[: level - 1] + [body]))
            elif "List" in style or _LIST_ITEM.match(body):
                list_lines.append(body)
            elif body:
                flush_list()
                sections[-1].blocks.append(Block(body))
    flush_list()
    return [s for s in sections if s.blocks]


# ============================================================== 2 + 3. chunk and prefix

@dataclass
class ChunkData:
    section_path: str
    page: int | None
    text: str            # prefixed with "Title > Heading > Subheading" so the chunk stands alone


def chunk_document(title: str, sections: list[Section]) -> list[ChunkData]:
    chunks: list[ChunkData] = []
    for section in sections:
        section_path = " > ".join(section.path) or title
        prefix = f"{title} > {section_path}\n\n" if section.path else f"{title}\n\n"
        budget = MAX_TOKENS - count_tokens(prefix)
        for body, page in _pack(section.blocks, budget):
            chunks.append(ChunkData(section_path, page, prefix + body))
    return chunks


def _pack(blocks: list[Block], budget: int) -> list[tuple[str, int | None]]:
    """Greedily fill chunks with whole blocks. A new chunk starts with the last 75 tokens of the previous one."""
    pieces = [p for b in blocks for p in _split_if_too_big(b, budget)]
    out: list[tuple[str, int | None]] = []
    body, page = "", None
    for piece in pieces:
        candidate = f"{body}\n\n{piece.text}" if body else piece.text
        if body and count_tokens(candidate) > budget:
            out.append((body, page))
            overlap = ENC.decode(ENC.encode(body)[-OVERLAP_TOKENS:])
            body = f"{overlap}\n\n{piece.text}"
            if count_tokens(body) > budget:  # overlap + a near-full block won't fit: drop the overlap
                body = piece.text
            page = piece.page
        else:
            body, page = candidate, page if body else piece.page
    if body:
        out.append((body, page))
    return out


def _split_if_too_big(block: Block, budget: int) -> list[Block]:
    """Keep a block whole if it fits. Otherwise split on line boundaries (keeps table rows / list items
    intact), and as a last resort split a single huge line by tokens."""
    if count_tokens(block.text) <= budget:
        return [block]
    parts, current = [], ""
    for line in block.text.splitlines():
        if count_tokens(line) > budget:
            if current:
                parts.append(current)
                current = ""
            toks = ENC.encode(line)
            parts += [ENC.decode(toks[i:i + budget]) for i in range(0, len(toks), budget)]
            continue
        candidate = f"{current}\n{line}" if current else line
        if current and count_tokens(candidate) > budget:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current:
        parts.append(current)
    return [Block(p, block.page) for p in parts]


# ============================================================== 4 + 5 + 6. embed and swap

def ingest_document(conn: Connection, document_id: int, embedder: Embedder) -> str:
    """Process one document. Returns 'ingested' or 'unchanged'."""
    doc = conn.execute(
        text("SELECT title, file_url, content_hash, status FROM documents WHERE id = :id"),
        {"id": document_id},
    ).mappings().one()
    conn.commit()  # end the read; the write below gets its own transaction

    content_hash = hashlib.sha256(Path(doc["file_url"]).read_bytes()).hexdigest()
    if content_hash == doc["content_hash"] and doc["status"] == "ready":
        return "unchanged"  # same bytes as last time: skip extraction and embedding (saves money)

    chunks = chunk_document(doc["title"], extract(doc["file_url"]))
    vectors = embedder.embed([c.text for c in chunks]) if chunks else []  # slow network call, done outside the transaction

    # ONE transaction: delete old chunks, insert new ones, mark the document ready.
    # Postgres readers keep seeing the old chunks until COMMIT, then see all new ones: never a mix.
    with conn.begin():
        conn.execute(text("DELETE FROM chunks WHERE document_id = :id"), {"id": document_id})
        if chunks:
            conn.execute(
                text("""INSERT INTO chunks (document_id, section_path, page, text, embedding, search_text)
                        VALUES (:doc, :path, :page, :text, CAST(:emb AS vector), to_tsvector('english', :text))"""),
                [{"doc": document_id, "path": c.section_path, "page": c.page, "text": c.text, "emb": to_vector(v)}
                 for c, v in zip(chunks, vectors)],
            )
        conn.execute(
            text("""UPDATE documents
                    SET content_hash = :h, status = 'ready', updated_at = now(),
                        version = CASE WHEN content_hash IS NOT NULL AND content_hash <> :h
                                       THEN version + 1 ELSE version END
                    WHERE id = :id"""),
            {"h": content_hash, "id": document_id},
        )
    return "ingested"


# ============================================================== worker

def run_once(conn: Connection, embedder: Embedder) -> int | None:
    """Claim and run one job. Returns the job id, or None if there was nothing to do.

    Picks queued jobs, and failed jobs that still have attempts left (that's the retry).
    FOR UPDATE SKIP LOCKED lets several workers run without grabbing the same job.
    """
    job = conn.execute(
        text("""SELECT id, document_id FROM ingest_jobs
                WHERE status = 'queued' OR (status = 'failed' AND attempts < :max)
                ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"""),
        {"max": config.MAX_INGEST_ATTEMPTS},
    ).mappings().first()
    if job is None:
        conn.commit()
        return None
    conn.execute(text("UPDATE ingest_jobs SET status = 'running', attempts = attempts + 1, error = NULL WHERE id = :id"),
                 {"id": job["id"]})
    conn.commit()

    try:
        ingest_document(conn, job["document_id"], embedder)
        conn.execute(text("UPDATE ingest_jobs SET status = 'done' WHERE id = :id"), {"id": job["id"]})
    except Exception as exc:  # any failure: record it; the job is retried until attempts run out
        conn.rollback()
        conn.execute(text("UPDATE ingest_jobs SET status = 'failed', error = :e WHERE id = :id"),
                     {"id": job["id"], "e": f"{type(exc).__name__}: {exc}"})
        conn.execute(
            text("""UPDATE documents SET status = 'failed'
                    WHERE id = :doc AND (SELECT attempts FROM ingest_jobs WHERE id = :job) >= :max"""),
            {"doc": job["document_id"], "job": job["id"], "max": config.MAX_INGEST_ATTEMPTS},
        )
    conn.commit()
    return job["id"]


def main() -> None:
    embedder = get_embedder()
    print("Ingest worker started. Polling ingest_jobs every 2s (Ctrl+C to stop).")
    with engine.connect() as conn:
        while True:
            if run_once(conn, embedder) is None:
                time.sleep(2)


if __name__ == "__main__":
    main()
