# Ask the Handbook

A question-answering assistant over internal policy documents. Employees ask a question and get an answer
taken **only** from the documents they are allowed to read, with the source document and section cited.
If the documents don't contain the answer, it says "I don't know" instead of making one up.

Stack: Python 3.12, FastAPI, PostgreSQL 16 + pgvector, SQLAlchemy + Alembic, pytest.
Models: OpenAI `text-embedding-3-small` for embeddings, Anthropic `claude-haiku-5-5` for answers.

## Setup

```bash
cp .env.example .env               # add API keys only if you want real-model mode
docker compose up -d               # Postgres + pgvector on localhost:5433 (also creates handbook_test)
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head     # create the tables in the dev database
```

Run the app (two processes):

```bash
.venv/bin/uvicorn app.main:app --reload   # the API on http://localhost:8000 (docs at /docs)
.venv/bin/python -m app.ingest            # the ingestion worker
```

`MODEL_MODE=fake` (the default) uses offline fake models, so everything runs without API keys or cost.
Set `MODEL_MODE=real` plus `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` in `.env` to use the real models.

### Trying it out

Authentication is stubbed for local development: the API reads your identity from the `X-User-Email`
header. Create users and groups directly in the database:

```bash
docker exec rag-db-1 psql -U handbook -c "
  INSERT INTO groups (name) VALUES ('admins'), ('employees');
  INSERT INTO users (email, name) VALUES ('admin@co.com', 'Admin'), ('alice@co.com', 'Alice');
  INSERT INTO user_groups SELECT u.id, g.id FROM users u, groups g
    WHERE (u.email, g.name) IN (('admin@co.com','admins'), ('alice@co.com','employees'));"

# upload a document readable by the 'employees' group (id 2 above); the worker ingests it
curl -X POST localhost:8000/api/admin/documents -H 'X-User-Email: admin@co.com' \
     -F file=@evals/fixtures/leave_policy.md -F group_ids=2

curl -X POST localhost:8000/api/questions -H 'X-User-Email: alice@co.com' \
     -H 'Content-Type: application/json' -d '{"question": "How many vacation days do I get per year?"}'
```

## Architecture

```
                         ┌──────────────── ingestion (app/ingest.py, background worker) ────────────────┐
 admin uploads file ──►  │ extract headings + pages → chunk (≤500 tokens, 75 overlap) → prefix with      │
 (POST /api/admin/...)   │ "Title > Section" → embed → swap old chunks for new in ONE transaction       │
   creates ingest_job    └──────────────────────────────────────────┬──────────────────────────────────┘
                                                                    ▼
                                                     PostgreSQL: chunks (vector + tsvector),
                                                     documents, document_access, user_groups
                                                                    ▲
                         ┌──────────────── answering (app/answer.py + app/retrieval.py) ────────────────┐
 employee asks ──────►   │ embed question → top 20 by vector + top 20 by keyword, BOTH filtered in SQL  │
 (POST /api/questions)   │ by the user's groups → reciprocal rank fusion → best 6 → "unknown" early if  │
                         │ nothing relevant → LLM (JSON) → validate citations → save + return           │
                         └───────────────────────────────────────────────────────────────────────────────┘
```

| File | What it does |
| --- | --- |
| `schema.sql` | All tables. Applied by the single Alembic migration in `migrations/`. |
| `app/config.py` | Settings from environment variables. No secrets in code. |
| `app/db.py` | Database connection. Queries are plain SQL via `sqlalchemy.text()`. |
| `app/models.py` | The `Embedder` and `LLM` interfaces, their fakes, and the real OpenAI/Anthropic versions. |
| `app/ingest.py` | Extract (PDF/DOCX/Markdown) → chunk → embed → atomic swap; the job worker with retries. |
| `app/retrieval.py` | Vector and keyword search with the permission filter, and rank fusion. |
| `app/answer.py` | The question pipeline, the prompt, and the citation validator. |
| `app/main.py` | FastAPI routes and the stub auth dependency. |
| `evals/` | Fixture handbook, `questions.yaml`, and the eval runner. |
| `cost_report.py` | Cost per question and projected monthly cost from the logged tokens. |

### Key design decisions

- **Permissions are enforced inside the SQL.** Both search queries include an `EXISTS` filter joining
  `document_access` and `user_groups` on the current user's id, so restricted chunks never leave the
  database and can never reach the LLM. A document with no `document_access` rows matches nothing, so it
  is visible to no one (deny by default). Admin rights come from membership in a group named `admins`;
  admins manage documents but get no extra read access.
- **Hybrid retrieval.** Vector search finds meaning ("time off" ≈ "vacation"); keyword search finds exact
  terms ("401(k)", "M2"). Reciprocal rank fusion (score = Σ 1/(60 + rank)) merges them without having to
  compare their incompatible scores.
- **Three layers against made-up answers.**
  1. If there are no keyword hits and the best similarity is below `SIMILARITY_THRESHOLD`, it returns
     "unknown" without calling the LLM.
  2. The prompt tells the model to use only the passages, and structured output forces the JSON shape
     `{answerable, answer, cited_chunk_ids}`.
  3. The answer is rejected if it is not answerable, has no citations, or cites any chunk that wasn't
     retrieved.
- **Atomic updates.** Re-ingestion deletes and inserts a document's chunks in one transaction, so a search
  sees either the whole old version or the whole new one. Unchanged files (same SHA-256) are skipped, and
  failed jobs are retried up to `MAX_INGEST_ATTEMPTS` times.
- **Identity comes only from auth.** `get_current_user` in `app/main.py` is the single place that knows
  who the caller is; swap its body for SSO token validation without touching any route.
- **Model calls sit behind two small interfaces** (`Embedder.embed`, `LLM.complete`), so tests and
  fake-mode evals make no network calls.

## API

| Method | Path | Who | Result |
| --- | --- | --- | --- |
| POST | `/api/questions` `{question}` | any user | `{id, status: "answered" \| "unknown", answer, citations[]}` |
| POST | `/api/questions/{id}/feedback` `{rating, comment?}` | owner of the question | 204 (404 if not yours, 409 if already given) |
| GET | `/api/documents/{id}` | any user | the document, or 404 if missing **or** not readable (identical response) |
| POST | `/api/admin/documents` (multipart `file`, `group_ids`) | admin | 202, queues ingestion |
| PUT | `/api/admin/documents/{id}` (multipart `file`) | admin | 202, queues re-ingestion |
| PUT | `/api/admin/documents/{id}/access` `{group_ids}` | admin | 204, takes effect immediately |
| DELETE | `/api/admin/documents/{id}` | admin | 204 |

## Tests

```bash
.venv/bin/python -m pytest -v
```

The tests use the `handbook_test` database (rebuilt with the real migration on each run) and fake models.

- **Unit:** `test_chunking.py` (extraction, chunk size, overlap, tables and lists kept whole),
  `test_fusion.py` (rank fusion), `test_citations.py` (citation validator).
- **Integration:**
  - `test_retrieval.py`: a user in the wrong group never gets restricted chunks, checked on the raw vector
    and keyword candidates as well as the fused results; a document with no access rows is invisible to
    everyone.
  - `test_ingest.py`: a second connection still sees exactly the old chunks just before an update commits;
    a failed update leaves the old chunks intact; retries.
  - `test_answer.py`: unknown handling, and restricted text never appearing in the LLM prompt.
  - `test_api.py`: endpoints, admin-only access, and identical 404s for missing and forbidden documents.

## Evals

```bash
.venv/bin/python -m evals.run              # fake models (offline, free)
.venv/bin/python -m evals.run --mode real  # real models (needs both API keys; costs well under $0.01)
```

This wipes and reloads the test database with `evals/fixtures/`, asks the 28 questions in
`evals/questions.yaml`, and prints:

| Metric | Meaning | Target |
| --- | --- | --- |
| retrieval hit rate | the expected section is in the top 6 | ≥ 90% |
| answer accuracy | answered, contains the expected facts, and cites the expected document | ≥ 90% |
| unknown accuracy | unanswerable questions return "unknown" | ≥ 95% |
| permission leaks | questions where a retrieved or cited chunk came from a document the user can't read | 0 |

The question set covers answerable questions, 4 questions the documents can't answer (including a
personal-data question), the restricted Manager Compensation Guide asked by a manager (expects an answer)
and by an employee (expects "unknown"), and a document with no access rows.

Fake mode currently scores 100% / 100% / 100% with 0 leaks. Its "LLM" is a simple word-overlap answerer,
so fake mode mainly checks retrieval, permissions and plumbing. Run `--mode real` to measure real answer
quality.

## Cost

```bash
DATABASE_URL=postgresql+psycopg://handbook:handbook@localhost:5433/handbook_test .venv/bin/python cost_report.py
```

This reads the logged `input_tokens` / `output_tokens` per question and prints cost per question and
projected monthly cost (default 300 employees × 2 questions/day × 21 workdays; change these with
`--employees`, `--questions-per-day` and `--workdays`).

Prices used, checked 2026-12-07 (re-check before relying on them):
- Claude Haiku 5.5: $0.10 per million input tokens, $0.50 per million output tokens
- text-embedding-3-small: $0.02 per million tokens

In fake mode the token counts are word counts, so use the report after a `--mode real` eval run for
realistic numbers.

## Known limitations

- DOCX files don't store page numbers, so DOCX chunks have no page.
- PDF headings are guessed: a numbered line in Title Case, like "2.1 Vacation Leave", counts as a heading.
- The unknown cutoff `SIMILARITY_THRESHOLD=0.3` was set for the fake embedder; tune it on real embeddings
  with the real-mode eval.
- Out of scope, as specified: personal data, taking actions, multi-turn chat, scanned images.
