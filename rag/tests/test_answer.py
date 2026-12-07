"""The full question pipeline with fake models, against the real database."""
import json
import re

from sqlalchemy import text

from app.answer import UNKNOWN_MESSAGE, ask
from app.models import FakeEmbedder, FakeLLM
from tests.helpers import make_document, make_user

LEAVE = "# Leave\n\n## Vacation\n\nFull-time employees get 20 vacation days per year.\n"
COMP = "# Salary Bands\n\nThe M2 manager salary band tops out at 150000 dollars.\n"


def _setup(conn, tmp_path):
    emp = make_user(conn, "emp@co.com", ["employees"])
    mgr = make_user(conn, "mgr@co.com", ["employees", "managers"])
    leave = make_document(conn, tmp_path, "Handbook", LEAVE, groups=["employees"])
    comp = make_document(conn, tmp_path, "Comp Guide", COMP, groups=["managers"])
    return emp, mgr, leave, comp


def cite_first_passage(system, user):
    first_id = int(re.search(r'<passage id="(\d+)"', user).group(1))
    return json.dumps({"answerable": True, "answer": "Twenty days.", "cited_chunk_ids": [first_id]})


def test_answers_with_citation_and_saves_everything(conn, tmp_path):
    emp, _, leave, _ = _setup(conn, tmp_path)
    res = ask(conn, emp, "How many vacation days do full-time employees get?", FakeEmbedder(), FakeLLM()).response

    assert res["status"] == "answered"
    assert "20 vacation days" in res["answer"]
    [cite] = res["citations"]
    assert (cite["document_id"], cite["section_path"], cite["doc_version"]) == (leave, "Leave > Vacation", 1)
    assert "20 vacation days" in cite["quote"]

    q = conn.execute(text("SELECT * FROM questions WHERE id = :id"), {"id": res["id"]}).mappings().one()
    assert q["status"] == "answered" and q["input_tokens"] > 0 and q["output_tokens"] > 0 and q["latency_ms"] >= 0
    saved = conn.execute(text("SELECT document_id, section_path FROM citations WHERE question_id = :id"),
                         {"id": res["id"]}).all()
    assert saved == [(leave, "Leave > Vacation")]


def test_unknown_when_llm_says_not_answerable(conn, tmp_path):
    emp, *_ = _setup(conn, tmp_path)
    llm = FakeLLM(lambda s, u: json.dumps({"answerable": False, "answer": "", "cited_chunk_ids": []}))
    res = ask(conn, emp, "How many vacation days do I have left?", FakeEmbedder(), llm).response
    assert res == {"id": res["id"], "status": "unknown", "answer": UNKNOWN_MESSAGE, "citations": []}
    assert llm.calls == 1


def test_unknown_when_llm_cites_a_chunk_it_was_not_given(conn, tmp_path):
    emp, *_ = _setup(conn, tmp_path)
    llm = FakeLLM(lambda s, u: json.dumps({"answerable": True, "answer": "30 days", "cited_chunk_ids": [999999]}))
    res = ask(conn, emp, "How many vacation days?", FakeEmbedder(), llm).response
    assert res["status"] == "unknown" and res["citations"] == []
    assert conn.execute(text("SELECT count(*) FROM citations")).scalar() == 0


def test_unknown_when_llm_returns_garbage(conn, tmp_path):
    emp, *_ = _setup(conn, tmp_path)
    res = ask(conn, emp, "How many vacation days?", FakeEmbedder(), FakeLLM(lambda s, u: "Sure! 20 days.")).response
    assert res["status"] == "unknown"


def test_irrelevant_question_skips_the_llm(conn, tmp_path):
    emp, *_ = _setup(conn, tmp_path)
    llm = FakeLLM(cite_first_passage)  # would happily "answer" anything if it were called
    res = ask(conn, emp, "What is the CEO's favorite restaurant?", FakeEmbedder(), llm).response
    assert res["status"] == "unknown"
    assert llm.calls == 0
    q = conn.execute(text("SELECT input_tokens, output_tokens FROM questions WHERE id = :id"), {"id": res["id"]}).one()
    assert tuple(q) == (0, 0)


def test_restricted_text_never_reaches_the_llm(conn, tmp_path):
    emp, mgr, _, comp = _setup(conn, tmp_path)
    llm = FakeLLM()
    res = ask(conn, emp, "What does the M2 manager salary band top out at?", FakeEmbedder(), llm).response
    assert res["status"] == "unknown"
    assert all("150000" not in prompt for prompt in llm.prompts)

    # The same question from a manager is answered from the restricted document.
    res = ask(conn, mgr, "What does the M2 manager salary band top out at?", FakeEmbedder(), FakeLLM()).response
    assert res["status"] == "answered" and "150000" in res["answer"]
    assert res["citations"][0]["document_id"] == comp
