"""Reciprocal rank fusion (pure function, no database)."""
from app.retrieval import keyword_query, rrf


def test_item_ranked_well_by_both_lists_beats_item_first_in_only_one():
    vector = [1, 2, 3]
    keyword = [4, 2, 5]
    assert rrf([vector, keyword])[0] == 2  # 2nd in both > 1st in one


def test_scores_use_1_over_k_plus_rank():
    # with k=60: item 1 -> 1/61; item 2 -> 1/62 + 1/61; so 2 wins, then 1, then 3 (1/63)
    assert rrf([[1, 2, 3], [2]], k=60) == [2, 1, 3]


def test_keeps_only_top_n():
    assert len(rrf([list(range(20)), list(range(20, 40))], top_n=6)) == 6


def test_empty_lists_give_empty_result():
    assert rrf([[], []]) == []


def test_one_empty_list_falls_back_to_the_other_ranking():
    assert rrf([[7, 8, 9], []]) == [7, 8, 9]


def test_keyword_query_is_an_or_of_plain_words_and_strips_syntax():
    assert keyword_query("Vacation days? (full-time) & 'PTO' | !x") == "vacation | days | full | time | pto | x"
