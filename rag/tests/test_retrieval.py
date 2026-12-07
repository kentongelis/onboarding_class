"""Retrieval with the permission filter, against the real database."""
from app.models import FakeEmbedder
from app.retrieval import keyword_search, retrieve, vector_search
from tests.helpers import make_document, make_user

PUBLIC = "# Leave\n\nEmployees get 20 vacation days per year.\n"
SALARIES = "# Salary Bands\n\nManager salary bands: vacation bonus pay is 120000 for level M2.\n"
DRAFT = "# Layoffs\n\nDraft plan: vacation days paid out on layoff.\n"


def _setup(conn, tmp_path):
    employee = make_user(conn, "emp@co.com", ["employees"])
    manager = make_user(conn, "mgr@co.com", ["employees", "managers"])
    public = make_document(conn, tmp_path, "Handbook", PUBLIC, groups=["employees"])
    salaries = make_document(conn, tmp_path, "Comp Guide", SALARIES, groups=["managers"])
    draft = make_document(conn, tmp_path, "Draft Plan", DRAFT, groups=[])  # no access rows at all
    return employee, manager, public, salaries, draft


def _all_results(conn, user_id, question):
    """Every chunk retrieval returns for this user: both candidate lists AND the fused result."""
    vec = FakeEmbedder().embed([question])[0]
    return (vector_search(conn, user_id, vec) + keyword_search(conn, user_id, question)
            + retrieve(conn, user_id, question, vec).chunks)


def test_wrong_group_never_retrieves_restricted_chunks(conn, tmp_path):
    employee, _, public, salaries, _ = _setup(conn, tmp_path)
    # The question matches the restricted document strongly, by both vectors and keywords.
    results = _all_results(conn, employee, "manager salary bands vacation bonus pay level M2")
    doc_ids = {c.document_id for c in results}
    assert salaries not in doc_ids
    assert public in doc_ids  # sanity: the employee still gets their own documents


def test_right_group_does_retrieve_restricted_chunks(conn, tmp_path):
    _, manager, _, salaries, _ = _setup(conn, tmp_path)
    results = _all_results(conn, manager, "manager salary bands level M2")
    assert salaries in {c.document_id for c in results}


def test_document_with_no_access_rows_is_invisible_to_everyone(conn, tmp_path):
    employee, manager, *_, draft = _setup(conn, tmp_path)
    admin = make_user(conn, "admin@co.com", ["admins", "employees", "managers"])
    for user in (employee, manager, admin):
        results = _all_results(conn, user, "draft plan layoff vacation days paid out")
        assert draft not in {c.document_id for c in results}


def test_user_with_no_groups_sees_nothing(conn, tmp_path):
    _setup(conn, tmp_path)
    loner = make_user(conn, "new@co.com", [])
    assert _all_results(conn, loner, "vacation days") == []


def test_retrieve_keeps_top_6_and_reports_keyword_hits_and_similarity(conn, tmp_path):
    employee = make_user(conn, "emp@co.com", ["employees"])
    sections = "".join(f"# Topic {i}\n\nPolicy number {i} about vacation scheduling.\n\n" for i in range(10))
    make_document(conn, tmp_path, "Big Handbook", sections, groups=["employees"])

    question = "vacation scheduling policy"
    result = retrieve(conn, employee, question, FakeEmbedder().embed([question])[0])
    assert len(result.chunks) == 6
    assert result.keyword_hits == 10
    assert 0 < result.best_similarity <= 1


def test_unrelated_question_has_low_similarity_and_no_keyword_hits(conn, tmp_path):
    employee, *_ = _setup(conn, tmp_path)
    question = "What is the CEO's favorite restaurant?"
    result = retrieve(conn, employee, question, FakeEmbedder().embed([question])[0])
    assert result.keyword_hits == 0
    assert result.best_similarity < 0.3
