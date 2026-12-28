import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import compare_semver


def test_numbers_are_not_compared_as_text():
    assert compare_semver("1.2.0", "1.10.0") == -1
    assert compare_semver("2.0.0", "1.9.9") == 1
    assert compare_semver("1.2.3", "1.2.3") == 0


def test_pre_release_order_from_the_semver_specification():
    versions = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
                "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0"]
    for older, newer in zip(versions, versions[1:]):
        assert compare_semver(older, newer) == -1
        assert compare_semver(newer, older) == 1


def test_build_metadata_is_ignored():
    assert compare_semver("1.0.0+build.05", "1.0.0") == 0


@pytest.mark.parametrize("version", ["", "1.2", "1.-2.3", "1.2.3.4", "v1.2.3", "1.2.x",
                                     "01.2.3", "1.2.3-01", "1.2.3-a..b", "1.2.3-", "1.2.3+"])
def test_invalid_version_raises(version):
    with pytest.raises(ValueError):
        compare_semver(version, "1.0.0")


_numbers = st.tuples(*[st.integers(0, 50)] * 3)


@given(_numbers, _numbers)
@settings(max_examples=25, deadline=None)
def test_matches_tuple_comparison(a, b):
    versions = [".".join(map(str, numbers)) for numbers in (a, b)]
    assert compare_semver(*versions) == (a > b) - (a < b)
