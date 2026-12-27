from hypothesis import given, settings, strategies as st

from synthesized_tool import canonicalize_url_query


def test_sorts_and_removes_repeats():
    assert canonicalize_url_query("b=2&a=1&b=2") == "a=1&b=2"


def test_same_name_with_different_values_is_kept():
    assert canonicalize_url_query("a=2&a=1&a=2") == "a=1&a=2"


def test_sorts_by_name_first():
    assert canonicalize_url_query("a-b=1&a=2") == "a=2&a-b=1"


def test_leading_question_mark_and_empty_parts_are_dropped():
    assert canonicalize_url_query("?z=1&&a=2&") == "a=2&z=1"
    assert canonicalize_url_query("") == ""


def test_empty_values_are_not_changed():
    assert canonicalize_url_query("b=&a") == "a&b="


_parameters = st.lists(st.sampled_from(["a=1", "a=2", "b=1", "b", "b=", "a-b=3", "c=%20"]), max_size=8)


@given(_parameters, st.randoms())
@settings(max_examples=25, deadline=None)
def test_order_and_repeats_do_not_matter(parameters, random):
    shuffled = parameters + parameters[:2]
    random.shuffle(shuffled)
    result = canonicalize_url_query("&".join(parameters))
    assert canonicalize_url_query("&".join(shuffled)) == result
    assert sorted(result.split("&") if result else []) == sorted(set(parameters))
