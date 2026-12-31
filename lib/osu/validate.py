"""Strict validators for names, ports, and URLs that come from config or command output."""

from __future__ import annotations

import re
from urllib.parse import urlparse

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@._:+-]{0,127}$")
PROCESS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def valid_name(value: str) -> bool:
    return bool(value) and bool(NAME_RE.fullmatch(value))


def valid_process(value: str) -> bool:
    return bool(value) and bool(PROCESS_RE.fullmatch(value))


def valid_port(value: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def valid_http_url(value: str) -> bool:
    if not isinstance(value, str) or not value or len(value) > 2048:
        return False
    # Whitespace, controls (CR/LF included), DEL, and every non-ASCII character
    # are refused outright: urlparse would otherwise strip or keep them silently.
    if any(char <= " " or char >= "\x7f" for char in value):
        return False
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    # Any userinfo, even an empty one such as "https://@host/", is refused.
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        return False
    host = parsed.hostname or ""
    if not host or not HOST_RE.fullmatch(host):
        return False
    if port is not None and not valid_port(port):
        return False
    return True
