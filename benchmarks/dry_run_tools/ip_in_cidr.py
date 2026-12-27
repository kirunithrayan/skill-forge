import re

_OCTET = r"(0|[1-9][0-9]{0,2})"
_ADDRESS = re.compile(rf"{_OCTET}\.{_OCTET}\.{_OCTET}\.{_OCTET}")


def _ip_to_int(ip: str) -> int:
    match = _ADDRESS.fullmatch(ip)
    octets = [int(octet) for octet in match.groups()] if match else [256]
    if max(octets) > 255:
        raise ValueError(f"Invalid IPv4 address: {ip!r}")
    return int.from_bytes(bytes(octets), "big")


def ip_in_cidr(ip: str, cidr: str) -> bool:
    """Tell whether an IPv4 address lies in a subnet such as '192.168.1.0/24'."""
    network, _, prefix = cidr.partition("/")
    if not (prefix.isascii() and prefix.isdigit() and int(prefix) <= 32):
        raise ValueError(f"Invalid CIDR range: {cidr!r}")
    host_bits = 32 - int(prefix)
    return _ip_to_int(ip) >> host_bits == _ip_to_int(network) >> host_bits
