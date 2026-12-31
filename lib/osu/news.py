"""Arch news gate: find posts that ask for manual intervention before an update."""

from __future__ import annotations

import base64
import binascii
import http.client
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from osu.runner import run
from osu.validate import valid_http_url

NEWS_URL = "https://archlinux.org/feeds/news/"
MAX_BYTES = 512 * 1024
TIMEOUT = 10
MAX_REDIRECTS = 5
READ_CHUNK = 64 * 1024
LOOKBACK_DAYS = 30
KEEP_ITEMS = 10

INTERVENTION_RE = re.compile(
    r"manual intervention|requires? manual|intervention (?:is )?required|pacman -syu",
    re.IGNORECASE,
)
TAG_RE = re.compile(r"<[^>]+>")
# C0 and C1 controls (terminal escapes included) and Unicode bidi controls.
UNSAFE_RE = re.compile("[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\u200e\u200f]")


class FeedError(Exception):
    pass


def safe_text(value: object, limit: int | None = None) -> str:
    """Plain text with control and bidi characters removed and spaces collapsed."""
    plain = " ".join(UNSAFE_RE.sub(" ", str(value or "")).split())
    return plain if limit is None else plain[:limit]


def safe_link(value: object) -> str:
    """The feed's https link, or "" when it holds anything but a clean URL.

    Only whitespace around the link is dropped. A control character inside it
    rejects the link instead of being cleaned into a different address.
    """
    link = str(value or "").strip()
    if len(link) <= 300 and link.startswith("https://") and valid_http_url(link):
        return link
    return ""


def _remaining(deadline: float) -> float:
    """Seconds left before deadline, or FeedError once it has passed."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise FeedError("the Arch news feed took too long to answer")
    return left


class _SameHostHTTPSRedirect(HTTPRedirectHandler):
    """Check every redirect before it is followed: https only, same host only.

    At most MAX_REDIRECTS hops are followed, and each one only while the
    fetch's overall deadline has time left.
    """

    max_redirections = MAX_REDIRECTS

    def __init__(self, hostname: str, port: int | None = None, deadline: float | None = None) -> None:
        super().__init__()
        self.hostname = hostname
        self.port = port
        self.deadline = deadline
        self.hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if self.hops >= MAX_REDIRECTS:
            raise FeedError("the news feed redirected too many times")
        left = _remaining(self.deadline) if self.deadline is not None else None
        if not valid_http_url(newurl):
            raise FeedError("the news feed redirected to an invalid address")
        target = urlsplit(newurl)
        if "@" in target.netloc or target.username is not None or target.password is not None:
            raise FeedError("the news feed redirected to an address with credentials")
        if target.scheme != "https" or target.hostname != self.hostname or (target.port or 443) != (self.port or 443):
            raise FeedError("the news feed redirected to another site")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        self.hops += 1
        if left is not None:
            # urllib opens the next hop with the old request's timeout.
            req.timeout = left
        return new

    def http_error_302(self, req, fp, code, msg, headers):  # type: ignore[no-untyped-def]
        """Follow a checked redirect without buffering an unbounded body.

        urllib's handler drains the redirect body with fp.read() and then
        opens the next hop with the timeout computed before that drain.
        """
        wrapped = _CappedRedirectBody(fp, self.deadline)
        real_open = self.parent.open

        def open_with_deadline(new, data=None, timeout=None):  # type: ignore[no-untyped-def]
            if self.deadline is not None:
                timeout = _remaining(self.deadline)
                req.timeout = timeout
            if data is None:
                return real_open(new, timeout=timeout)
            return real_open(new, data, timeout=timeout)

        self.parent.open = open_with_deadline
        try:
            return super().http_error_302(req, wrapped, code, msg, headers)
        finally:
            self.parent.open = real_open
            wrapped.close()

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class _CappedRedirectBody:
    """Redirect body that urllib can drain without reading past MAX_BYTES."""

    def __init__(self, fp, deadline: float | None) -> None:  # type: ignore[no-untyped-def]
        self._fp = fp
        self._deadline = deadline
        self._closed = False

    def read(self, n: int = -1) -> bytes:
        _drain_redirect_body(self._fp, self._deadline)
        return b""

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        close = getattr(self._fp, "close", None)
        if close is not None:
            close()

    def __getattr__(self, name: str):
        return getattr(self._fp, name)


def _drain_redirect_body(fp, deadline: float | None) -> None:  # type: ignore[no-untyped-def]
    """Read and discard a redirect body, failing closed past MAX_BYTES or the deadline."""
    size = 0
    reader = getattr(fp, "read1", None) or fp.read
    while size <= MAX_BYTES:
        if deadline is not None:
            _remaining(deadline)
        chunk = reader(min(READ_CHUNK, MAX_BYTES + 1 - size))
        if not chunk:
            return
        size += len(chunk)
    raise FeedError("the Arch news feed was too large")


def _read_capped(response, deadline: float) -> bytes:  # type: ignore[no-untyped-def]
    """Read up to MAX_BYTES + 1, one network read at a time, until the deadline."""
    chunks: list[bytes] = []
    size = 0
    while size <= MAX_BYTES:
        _remaining(deadline)
        chunk = response.read1(min(READ_CHUNK, MAX_BYTES + 1 - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def _fetch(url: str, deadline: float) -> bytes:
    parts = urlsplit(url)
    opener = build_opener(_SameHostHTTPSRedirect(parts.hostname or "", parts.port, deadline))
    request = Request(url, headers={"User-Agent": "omarchy-safe-update/0.1"}, method="GET")
    try:
        with opener.open(request, timeout=_remaining(deadline)) as response:
            final = urlsplit(response.geturl())
            if final.scheme != "https" or final.hostname != parts.hostname:
                raise FeedError("the news feed redirected to another site")
            raw = _read_capped(response, deadline)
    except (URLError, TimeoutError, OSError, ValueError, http.client.HTTPException) as exc:
        raise FeedError(f"could not reach the Arch news feed ({exc})") from exc
    if len(raw) > MAX_BYTES:
        raise FeedError("the Arch news feed was too large")
    return raw


def _check_feed_url(url: str) -> None:
    if not valid_http_url(url):
        raise FeedError("the news feed address is not a valid URL")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise FeedError("the news feed address must use https")


LIB_DIR = str(Path(__file__).resolve().parents[1])
# The child imports only this package from LIB_DIR; -I ignores PYTHON* and
# the user's site folder, so nothing in the environment changes what it runs.
CHILD_CODE = "import sys; sys.path.insert(0, sys.argv[1]); from osu.news import _child_main; raise SystemExit(_child_main(sys.argv[2:]))"
CHILD_FEED_ERROR = 3


def _child_argv(url: str, timeout: float) -> list[str]:
    if not sys.executable:
        raise FeedError("no Python interpreter is available to fetch the news")
    return [sys.executable, "-I", "-c", CHILD_CODE, LIB_DIR, url, repr(float(timeout))]


def _child_main(args: list[str]) -> int:
    """Child side of fetch_feed: fetch, then write the bytes as base64 on stdout."""
    try:
        url, timeout = args[0], float(args[1])
        _check_feed_url(url)
        raw = _fetch(url, time.monotonic() + timeout)
    except (FeedError, IndexError, ValueError) as exc:
        sys.stderr.write(safe_text(exc, 300))
        return CHILD_FEED_ERROR
    except Exception as exc:  # anything else still means "offline", never a traceback
        sys.stderr.write(f"the news fetch failed unexpectedly ({type(exc).__name__})")
        return CHILD_FEED_ERROR
    sys.stdout.write(base64.b64encode(raw).decode("ascii"))
    return 0


def fetch_feed(url: str, timeout: float = TIMEOUT) -> bytes:
    """Read at most MAX_BYTES over HTTPS from the feed's own host, within timeout seconds in all.

    Socket timeouts bound each network operation, not the whole fetch, and a
    DNS lookup ignores them. So the fetch runs in a child process that is
    killed at the deadline. No thread is left behind to share a later
    pty fork with `omarchy update`.
    """
    _check_feed_url(url)
    result = run(_child_argv(url, timeout), timeout=timeout, max_output=2 * MAX_BYTES)
    if result.timed_out:
        raise FeedError(f"the Arch news feed did not answer within {timeout:g} seconds")
    if result.returncode != 0:
        reason = safe_text(result.stderr, 300) or f"the news fetch exited with status {result.returncode}"
        raise FeedError(reason)
    try:
        raw = base64.b64decode(result.stdout.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise FeedError("the news fetch returned unreadable data") from exc
    if len(raw) > MAX_BYTES:
        raise FeedError("the Arch news feed was too large")
    return raw


def _text(node: ElementTree.Element | None, limit: int | None) -> str:
    if node is None or not node.text:
        return ""
    return safe_text(unescape(TAG_RE.sub(" ", node.text)), limit)


def _published(raw: str) -> str:
    try:
        stamp = parsedate_to_datetime(raw)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    except (TypeError, ValueError, OverflowError):
        # An empty date counts as recent, so a bad date fails closed.
        return ""


def parse_feed(raw: bytes) -> list[dict[str, Any]]:
    # Decode strictly as UTF-8 first, so a UTF-16 document cannot hide a
    # DOCTYPE or ENTITY declaration from the check below.
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FeedError("the Arch news feed was not UTF-8") from exc
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise FeedError("the Arch news feed contained a document type declaration")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise FeedError("the Arch news feed could not be read") from exc
    items = []
    for node in root.findall("./channel/item"):
        full_title = _text(node.find("title"), None)
        title = full_title[:200]
        link_node = node.find("link")
        # The raw text: cleaning it first could turn a bad link into a different address.
        link = safe_link(link_node.text if link_node is not None else "")
        # Match against the full text: an intervention notice past the
        # display cut-off must still block.
        description = _text(node.find("description"), None)
        summary = description[:600]
        if not title:
            continue
        items.append(
            {
                "id": _text(node.find("guid"), 300) or link or title,
                "title": title,
                "link": link,
                "published": _published(_text(node.find("pubDate"), 64)),
                "summary": summary,
                "manual_intervention": bool(INTERVENTION_RE.search(full_title + " " + description)),
            }
        )
    return items


def evaluate(
    items: list[dict[str, Any]],
    *,
    since: datetime,
    acknowledged: set[str],
) -> dict[str, Any]:
    """Mark items newer than `since` that need manual intervention and are not acknowledged.

    Every item in the window is inspected, so an intervention post cannot be
    pushed out by newer posts. The KEEP_ITEMS newest are kept for display,
    plus every blocking post past them.
    """
    kept = []
    blocking = False
    for index, item in enumerate(items):
        published = item.get("published") or ""
        try:
            recent = datetime.fromisoformat(published) > since
        except ValueError:
            recent = True
        needs_ack = recent and item["manual_intervention"] and item["id"] not in acknowledged
        blocking = blocking or needs_ack
        if index < KEEP_ITEMS or needs_ack:
            kept.append({**item, "recent": recent, "blocking": needs_ack, "acknowledged": item["id"] in acknowledged})
    return {"arch_news_items": kept, "arch_news_blocking": blocking}


def gate(
    *,
    last_update: datetime | None,
    acknowledged: set[str],
    fetcher: Callable[[str], bytes] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fetch, parse, and evaluate. A fetch or parse failure fails open with a warning."""
    since = last_update or ((now or datetime.now(timezone.utc)) - timedelta(days=LOOKBACK_DAYS))
    try:
        items = parse_feed((fetcher or fetch_feed)(NEWS_URL))
    except FeedError as exc:
        return {
            "arch_news_items": [],
            "arch_news_blocking": False,
            "arch_news_offline": True,
            "arch_news_warning": (
                f"Arch news could not be checked: {safe_text(exc, 200)}. "
                "Read https://archlinux.org/news/ before updating."
            ),
        }
    result = evaluate(items, since=since, acknowledged=acknowledged)
    result["arch_news_offline"] = False
    result["arch_news_warning"] = ""
    return result


def carry_forward(
    result: dict[str, Any],
    previous: dict[str, Any],
    acknowledged: set[str],
) -> dict[str, Any]:
    """Keep every earlier unacknowledged blocking post that this result does not list.

    A failed refresh lists nothing, and a post can drop out of the feed, but
    neither makes the intervention it asks for any less needed. Only
    acknowledging a post clears its block. When the refresh failed, the
    earlier posts stay listed for display too.
    """
    still_owed = {
        item.get("id")
        for item in previous.get("arch_news_items") or []
        if isinstance(item, dict) and item.get("blocking") and item.get("id") not in acknowledged
    }
    # A post that blocked before keeps blocking even when it is still listed
    # but has aged past the lookback window or lost its matching phrase.
    fresh = [
        {**item, "blocking": True} if item.get("id") in still_owed and not item.get("blocking") else item
        for item in result.get("arch_news_items") or []
    ]
    listed = {item.get("id") for item in fresh}
    offline = bool(result.get("arch_news_offline"))
    kept = []
    for item in previous.get("arch_news_items") or []:
        if not isinstance(item, dict) or item.get("id") in listed:
            continue
        acked = item.get("id") in acknowledged
        still_blocking = bool(item.get("blocking")) and not acked
        if still_blocking or offline:
            kept.append({**item, "blocking": still_blocking, "acknowledged": acked or bool(item.get("acknowledged"))})
    items = fresh + kept
    return {
        **result,
        "arch_news_items": items,
        "arch_news_blocking": any(item.get("blocking") for item in items),
    }


def blocking_items(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in state.get("arch_news_items") or [] if item.get("blocking")]
