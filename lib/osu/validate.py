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
    return isinstance(value, int) and 1 <= value <= 65535


def valid_http_url(value: str) -> bool:
    if not value or len(value) > 2048:
        return False
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = parsed.hostname or ""
    if not host or not HOST_RE.fullmatch(host):
        return False
    if parsed.port is not None and not valid_port(parsed.port):
        return False
    return True
