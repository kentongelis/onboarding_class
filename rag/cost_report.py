"""Read logged token counts and print cost per question and projected monthly cost.

    python cost_report.py                                   # reads DATABASE_URL
    DATABASE_URL=$TEST_DATABASE_URL python cost_report.py   # e.g. after running the evals
    python cost_report.py --employees 300 --questions-per-day 2 --workdays 21

Note: in fake mode token counts are rough word counts, so run the evals with --mode real for real numbers.
"""
import argparse

import tiktoken
from sqlalchemy import text

from app.db import engine

# Prices in USD per million tokens. Checked 2026-12-07:
#   Claude Haiku 5.5 (claude-haiku-5-5): $0.10 input / $0.50 output (prompts up to 100K tokens;
#     ours are a few thousand) - Anthropic pricing
#   text-embedding-3-small: $0.02 - https://developers.openai.com/api/docs/pricing
# Re-check before relying on these.
LLM_INPUT_PER_M = 0.10
LLM_OUTPUT_PER_M = 0.50
EMBEDDING_PER_M = 0.02

ENC = tiktoken.get_encoding("cl100k_base")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--employees", type=int, default=300)
    p.add_argument("--questions-per-day", type=float, default=2.0, help="per employee")
    p.add_argument("--workdays", type=int, default=21, help="per month")
    args = p.parse_args()

    with engine.connect() as conn:
        rows = conn.execute(text("SELECT question, status, input_tokens, output_tokens, latency_ms FROM questions")).all()
        chunk_texts = conn.execute(text("SELECT text FROM chunks")).scalars().all()

    if not rows:
        print("No questions logged yet. Ask some questions (or run `python -m evals.run`) first.")
        return

    n = len(rows)
    llm_in = sum(r.input_tokens for r in rows)
    llm_out = sum(r.output_tokens for r in rows)
    embed_tokens = sum(len(ENC.encode(r.question)) for r in rows)  # every question is embedded once
    llm_calls = sum(1 for r in rows if r.input_tokens > 0)

    llm_cost = llm_in / 1e6 * LLM_INPUT_PER_M + llm_out / 1e6 * LLM_OUTPUT_PER_M
    embed_cost = embed_tokens / 1e6 * EMBEDDING_PER_M
    per_question = (llm_cost + embed_cost) / n

    monthly_questions = args.employees * args.questions_per_day * args.workdays
    corpus_tokens = sum(len(ENC.encode(t)) for t in chunk_texts)
    latencies = sorted(r.latency_ms for r in rows)

    print(f"Questions logged:        {n}  ({sum(r.status == 'answered' for r in rows)} answered, "
          f"{sum(r.status == 'unknown' for r in rows)} unknown, {n - llm_calls} skipped the LLM)")
    print(f"Avg tokens per question: {llm_in / n:,.0f} input, {llm_out / n:,.0f} output, "
          f"{embed_tokens / n:,.0f} embedding")
    print(f"Latency:                 median {latencies[n // 2]} ms, max {latencies[-1]} ms")
    print()
    print(f"Cost per question:       ${per_question:.6f}  (LLM ${llm_cost / n:.6f} + embedding ${embed_cost / n:.8f})")
    print(f"Projected monthly cost:  ${per_question * monthly_questions:,.2f}  for {monthly_questions:,.0f} questions "
          f"({args.employees} employees x {args.questions_per_day:g}/day x {args.workdays} workdays)")
    print(f"Embedding the corpus:    ${corpus_tokens / 1e6 * EMBEDDING_PER_M:.4f} one-off "
          f"({corpus_tokens:,} tokens; unchanged documents are never re-embedded)")


if __name__ == "__main__":
    main()
