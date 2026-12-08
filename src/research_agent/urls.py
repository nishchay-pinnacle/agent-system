"""Public URL validation shared by inputs and source retrieval."""

import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit


def public_url(value: str, *, resolve: bool = False) -> str:
    parts = urlsplit(value)
    host = parts.hostname
    if (
        parts.scheme not in {"http", "https"}
        or not host
        or parts.username
        or parts.password
        or parts.port not in {None, 80, 443}
        or host.lower() == "localhost"
        or host.lower().endswith((".local", ".localhost"))
        or any(c.isspace() or ord(c) < 32 for c in value)
    ):
        raise ValueError("Source must be a public HTTP(S) URL without credentials")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host:
            raise ValueError("Source hostname must be public") from None
    else:
        if not address.is_global:
            raise ValueError("Private/local source addresses are not allowed")
    if resolve:
        addresses = socket.getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)
        if not addresses or any(
            not ipaddress.ip_address(a[4][0]).is_global for a in addresses
        ):
            raise ValueError("Source resolves to a non-public address")
    return urlunsplit(
        (parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, "")
    )
