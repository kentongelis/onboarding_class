"""The citation validator: the last line of defence against made-up answers."""
import json

from app.answer import validate_citations

RETRIEVED = {10, 11, 12}


def reply(answerable=True, answer="20 days.", cited=(10,)):
    return json.dumps({"answerable": answerable, "answer": answer, "cited_chunk_ids": list(cited)})


def test_valid_answer_passes():
    assert validate_citations(reply(cited=[10, 12]), RETRIEVED) == ("20 days.", [10, 12])


def test_duplicate_citations_are_collapsed():
    assert validate_citations(reply(cited=[11, 11]), RETRIEVED) == ("20 days.", [11])


def test_not_answerable_is_rejected():
    assert validate_citations(reply(answerable=False), RETRIEVED) is None


def test_no_citations_is_rejected():
    assert validate_citations(reply(cited=[]), RETRIEVED) is None


def test_any_citation_outside_the_retrieved_set_is_rejected():
    assert validate_citations(reply(cited=[10, 99]), RETRIEVED) is None


def test_empty_answer_is_rejected():
    assert validate_citations(reply(answer="  "), RETRIEVED) is None


def test_malformed_or_incomplete_json_is_rejected():
    assert validate_citations("not json", RETRIEVED) is None
    assert validate_citations('{"answerable": true}', RETRIEVED) is None
    assert validate_citations("[]", RETRIEVED) is None


def test_wrong_types_are_rejected():
    assert validate_citations(reply(answerable="yes"), RETRIEVED) is None
    assert validate_citations(reply(cited=["10"]), RETRIEVED) is None
    assert validate_citations(reply(cited=[True]), RETRIEVED) is None
