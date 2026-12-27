import pytest
from hypothesis import given, settings, strategies as st

from synthesized_tool import ip_in_cidr


@pytest.mark.parametrize("ip, cidr, expected", [
    ("192.168.1.42", "192.168.1.0/24", True),
    ("192.168.2.42", "192.168.1.0/24", False),
    ("10.200.3.4", "10.0.0.0/8", True),
    ("172.16.31.255", "172.16.16.0/20", True),
    ("172.16.32.0", "172.16.16.0/20", False),
    ("10.0.0.1", "10.0.0.1/32", True),
    ("10.0.0.2", "10.0.0.1/32", False),
    ("8.8.8.8", "0.0.0.0/0", True),
])
def test_known_ranges(ip, cidr, expected):
    assert ip_in_cidr(ip, cidr) is expected


@pytest.mark.parametrize("ip, cidr", [
    ("256.0.0.1", "10.0.0.0/8"), ("10.0.0", "10.0.0.0/8"), ("+10.0.0.1", "10.0.0.0/8"),
    ("10.0.0.1", "10.0.0.0/33"), ("10.0.0.1", "10.0.0.0/"), ("10.0.0.1", "10.0.0.0"), ("", ""),
])
def test_invalid_input_raises(ip, cidr):
    with pytest.raises(ValueError):
        ip_in_cidr(ip, cidr)


@given(st.lists(st.integers(0, 255), min_size=4, max_size=4), st.integers(1, 32))
@settings(max_examples=25, deadline=None)
def test_prefix_decides_which_bits_count(octets, prefix):
    ip = ".".join(map(str, octets))
    number = int.from_bytes(bytes(octets), "big")
    outside = number ^ (1 << (32 - prefix))  # change the last bit that counts
    other = ".".join(map(str, outside.to_bytes(4, "big")))
    assert ip_in_cidr(ip, f"{ip}/{prefix}") is True
    assert ip_in_cidr(other, f"{ip}/{prefix}") is False
