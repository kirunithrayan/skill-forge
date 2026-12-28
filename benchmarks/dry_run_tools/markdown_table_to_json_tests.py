import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import markdown_table_to_json

TABLE = """
| name | age |
|:-----|----:|
| Ada  | 30  |
| Lin  | 25  |
"""


def test_converts_rows_to_dicts():
    assert markdown_table_to_json(TABLE) == [{"name": "Ada", "age": "30"}, {"name": "Lin", "age": "25"}]


def test_outer_pipes_are_optional():
    assert markdown_table_to_json("a | b\n--- | ---\n1 | 2") == [{"a": "1", "b": "2"}]


def test_empty_and_missing_cells_keep_their_column():
    assert markdown_table_to_json("|a|b|\n|-|-|\n||2|\n|1|") == [{"a": "", "b": "2"}, {"a": "1", "b": ""}]


def test_escaped_pipe_stays_in_its_cell():
    assert markdown_table_to_json("|a|b|\n|-|-|\n| x \\| y | 2 |") == [{"a": "x | y", "b": "2"}]


def test_text_after_the_table_is_not_a_row():
    assert markdown_table_to_json("|a|\r\n|-|\r\n|1|\r\n\r\nSource: a | b") == [{"a": "1"}]


def test_no_rows():
    assert markdown_table_to_json("") == []
    assert markdown_table_to_json("| a | b |\n|---|---|\n") == []


@pytest.mark.parametrize("text", ["just a sentence", "| a |\n| 1 |"])
def test_text_without_a_separator_line_raises(text):
    with pytest.raises(ValueError):
        markdown_table_to_json(text)


@given(st.lists(st.tuples(st.text("xyz 1", max_size=5), st.text("xyz 1", max_size=5)), max_size=4))
@settings(max_examples=25, deadline=None)
def test_every_cell_survives(rows):
    table = "| a | b |\n|---|---|\n" + "".join(f"| {a} | {b} |\n" for a, b in rows)
    assert markdown_table_to_json(table) == [{"a": a.strip(), "b": b.strip()} for a, b in rows]
