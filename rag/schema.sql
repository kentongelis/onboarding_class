-- The whole data model. Applied by the Alembic migration in migrations/versions/.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE users (
    id    SERIAL PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name  TEXT NOT NULL
);

CREATE TABLE groups (
    id   SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE          -- a group named 'admins' grants admin rights
);

CREATE TABLE user_groups (
    user_id  INT NOT NULL REFERENCES users(id)  ON DELETE CASCADE,
    group_id INT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, group_id)
);

CREATE TABLE documents (
    id           SERIAL PRIMARY KEY,
    title        TEXT NOT NULL,
    file_url     TEXT NOT NULL,
    version      INT  NOT NULL DEFAULT 1,
    content_hash TEXT,
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ready', 'failed')),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Deny by default: a document with no rows here is visible to no one.
CREATE TABLE document_access (
    document_id INT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    group_id    INT NOT NULL REFERENCES groups(id)    ON DELETE CASCADE,
    PRIMARY KEY (document_id, group_id)
);

CREATE TABLE chunks (
    id           SERIAL PRIMARY KEY,
    document_id  INT  NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    section_path TEXT NOT NULL,          -- e.g. 'Leave > Vacation > Carryover'
    page         INT,
    text         TEXT NOT NULL,
    embedding    vector(1536) NOT NULL,  -- for similarity search
    search_text  tsvector     NOT NULL   -- for keyword search
);
CREATE INDEX chunks_document_id_idx ON chunks (document_id);
CREATE INDEX chunks_search_text_idx ON chunks USING GIN (search_text);

CREATE TABLE questions (
    id            SERIAL PRIMARY KEY,
    user_id       INT  NOT NULL REFERENCES users(id),
    question      TEXT NOT NULL,
    answer        TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('answered', 'unknown')),
    input_tokens  INT  NOT NULL DEFAULT 0,
    output_tokens INT  NOT NULL DEFAULT 0,
    latency_ms    INT  NOT NULL DEFAULT 0,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- No FK to documents: a past answer keeps its citations even if the document is later deleted.
CREATE TABLE citations (
    question_id  INT  NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    document_id  INT  NOT NULL,
    doc_version  INT  NOT NULL,
    section_path TEXT NOT NULL,
    quote        TEXT NOT NULL
);

-- question_id is the primary key, so the database enforces one feedback per question.
CREATE TABLE feedback (
    question_id INT PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    rating      INT NOT NULL,
    comment     TEXT
);

CREATE TABLE ingest_jobs (
    id          SERIAL PRIMARY KEY,
    document_id INT  NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    status      TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
    attempts    INT  NOT NULL DEFAULT 0,
    error       TEXT
);
