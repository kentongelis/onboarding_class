"""Run the eval set and print retrieval hit rate, answer accuracy, unknown accuracy and permission leaks.

    python -m evals.run              # fake models: offline, free, deterministic
    python -m evals.run --mode real  # OpenAI embeddings + Claude Haiku 5.5 (needs API keys; costs a few cents)

Uses the TEST database (it is wiped and rebuilt on every run).
"""
import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).parent
TARGETS = {"retrieval_hit_rate": 0.90, "answer_accuracy": 0.90, "unknown_accuracy": 0.95}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["fake", "real"], default="fake")
    args = parser.parse_args()

    # Configure BEFORE importing the app, which reads these at import time.
    load_dotenv()
    os.environ["DATABASE_URL"] = os.getenv(
        "TEST_DATABASE_URL", "postgresql+psycopg://handbook:handbook@localhost:5433/handbook_test")
    os.environ["MODEL_MODE"] = args.mode

    import yaml
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from app.answer import ask
    from app.db import engine
    from app.ingest import ingest_document
    from app.models import get_embedder, get_llm

    spec = yaml.safe_load((HERE / "questions.yaml").read_text())
    embedder, llm = get_embedder(), get_llm()

    cfg = Config(str(HERE.parent / "alembic.ini"))
    cfg.set_main_option("script_location", str(HERE.parent / "migrations"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")

    with engine.connect() as conn:
        # ---- seed users, groups, documents
        group_ids, user_ids, doc_ids = {}, {}, {}

        def group(name):
            if name not in group_ids:
                group_ids[name] = conn.execute(text("INSERT INTO groups (name) VALUES (:n) RETURNING id"),
                                               {"n": name}).scalar()
            return group_ids[name]

        for name, groups in spec["users"].items():
            user_ids[name] = conn.execute(text("INSERT INTO users (email, name) VALUES (:e, :n) RETURNING id"),
                                          {"e": f"{name}@example.com", "n": name}).scalar()
            for g in groups:
                conn.execute(text("INSERT INTO user_groups VALUES (:u, :g)"), {"u": user_ids[name], "g": group(g)})

        for key, d in spec["documents"].items():
            doc_ids[key] = conn.execute(text("INSERT INTO documents (title, file_url) VALUES (:t, :f) RETURNING id"),
                                        {"t": d["title"], "f": str(HERE / "fixtures" / d["file"])}).scalar()
            for g in d["groups"]:
                conn.execute(text("INSERT INTO document_access VALUES (:d, :g)"), {"d": doc_ids[key], "g": group(g)})
        conn.commit()

        print(f"Ingesting {len(doc_ids)} documents ({args.mode} models)...")
        for doc_id in doc_ids.values():
            ingest_document(conn, doc_id, embedder)

        # Ground truth for leak checks, computed from the YAML, independently of the SQL filter under test.
        allowed = {u: {doc_ids[k] for k, d in spec["documents"].items() if set(d["groups"]) & set(groups)}
                   for u, groups in spec["users"].items()}

        # ---- ask every question
        hits = answered_ok = unknown_ok = leaks = 0
        n_answerable = n_unknown = 0
        print()
        for q in spec["questions"]:
            result = ask(conn, user_ids[q["user"]], q["question"], embedder, llm)
            res = result.response
            problems = []

            leaked = {c.document_id for c in result.retrieved} | {c["document_id"] for c in res["citations"]}
            leaked -= allowed[q["user"]]
            if leaked:
                leaks += 1
                problems.append(f"LEAK of document(s) {sorted(leaked)}")

            if q["expect"] == "answered":
                n_answerable += 1
                expected_doc = doc_ids[q["doc"]]
                if any(c.document_id == expected_doc and c.section_path == q["section"] for c in result.retrieved):
                    hits += 1
                else:
                    problems.append(f"section '{q['section']}' not in top 6")
                missing = [s for s in q["answer_contains"] if s.lower() not in res["answer"].lower()]
                cited_docs = {c["document_id"] for c in res["citations"]}
                if res["status"] == "answered" and not missing and expected_doc in cited_docs:
                    answered_ok += 1
                else:
                    problems.append(f"answer wrong: status={res['status']} missing={missing} "
                                    f"cited_expected_doc={expected_doc in cited_docs}")
            else:
                n_unknown += 1
                if res["status"] == "unknown":
                    unknown_ok += 1
                else:
                    problems.append(f"should be unknown, got: {res['answer'][:80]!r}")

            mark = "PASS" if not problems else "FAIL"
            print(f"[{mark}] ({q['user']}) {q['question']}")
            for p in problems:
                print(f"        - {p}")

    metrics = {
        "retrieval_hit_rate": hits / n_answerable,
        "answer_accuracy": answered_ok / n_answerable,
        "unknown_accuracy": unknown_ok / n_unknown,
    }
    print(f"\n{'metric':<22}{'result':>10}{'target':>10}")
    ok = True
    for name, value in metrics.items():
        passed = value >= TARGETS[name]
        ok &= passed
        print(f"{name:<22}{value:>10.1%}{'>= ' + format(TARGETS[name], '.0%'):>10}  {'ok' if passed else 'MISSED'}")
    print(f"{'permission_leaks':<22}{leaks:>10}{'0':>10}  {'ok' if leaks == 0 else 'MISSED'}")
    ok &= leaks == 0
    print(f"\n{len(spec['questions'])} questions: {n_answerable} answerable, {n_unknown} expected unknown.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
