from hypothesis import given, settings, strategies as st

from synthesized_tool import normalize_csv


def test_trims_whitespace_around_fields():
    assert normalize_csv("a ,  b,c \r\n1,2 , 3") == "a,b,c\n1,2,3"


def test_quoted_fields_are_not_changed():
    assert normalize_csv('name,address\r"Smith, John" , 5') == 'name,address\n"Smith, John",5'
    assert normalize_csv('"  a , ""b"", c " , d') == '"  a , ""b"", c ",d'


def test_quote_in_the_middle_of_a_field_is_plain_text():
    assert normalize_csv('5" pipe , 3') == '5" pipe,3'


def test_empty_string_returns_empty_string():
    assert normalize_csv("") == ""


@given(st.lists(st.lists(st.text(alphabet="ab ", max_size=4), min_size=1, max_size=4), min_size=1, max_size=3))
@settings(max_examples=25, deadline=None)
def test_only_the_padding_is_removed(rows):
    padded = "\r\n".join(",".join(f" {field}\t" for field in row) for row in rows)
    assert normalize_csv(padded) == "\n".join(",".join(field.strip() for field in row) for row in rows)
