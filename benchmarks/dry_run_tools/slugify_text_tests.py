import re

import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import slugify_text


@pytest.mark.parametrize("text, slug", [
    ("Hello, World!", "hello-world"),
    ("  a   b_c--d  ", "a-b-c-d"),
    ("Café Münster", "cafe-munster"),
    ("Cafe\u0301", "cafe"),  # the accent as a character of its own, as macOS writes it
    ("Timișoara, İzmir, Łódź, Việt Nam", "timisoara-izmir-lodz-viet-nam"),
    ("Straße 12", "strasse-12"),
    ("don't stop", "dont-stop"),
    ("", ""),
    ("!!!", ""),
])
def test_known_slugs(text, slug):
    assert slugify_text(text) == slug


@given(st.text(alphabet="abcXYZ123 -_.éș/?&", max_size=20))
@settings(max_examples=25, deadline=None)
def test_result_is_url_safe_and_stable(text):
    slug = slugify_text(text)
    assert re.fullmatch(r"([a-z0-9]+(-[a-z0-9]+)*)?", slug)
    assert slugify_text(slug) == slug
