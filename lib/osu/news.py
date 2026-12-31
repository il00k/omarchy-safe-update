"""Arch news gate: find posts that ask for manual intervention before an update."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from osu.validate import valid_http_url

NEWS_URL = "https://archlinux.org/feeds/news/"
MAX_BYTES = 512 * 1024
TIMEOUT = 10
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


class _SameHostHTTPSRedirect(HTTPRedirectHandler):
    """Check every redirect before it is followed: https only, same host only."""

    def __init__(self, hostname: str, port: int | None = None) -> None:
        super().__init__()
        self.hostname = hostname
        self.port = port

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not valid_http_url(newurl):
            raise FeedError("the news feed redirected to an invalid address")
        target = urlsplit(newurl)
        if "@" in target.netloc or target.username is not None or target.password is not None:
            raise FeedError("the news feed redirected to an address with credentials")
        if target.scheme != "https" or target.hostname != self.hostname or (target.port or 443) != (self.port or 443):
            raise FeedError("the news feed redirected to another site")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_feed(url: str, timeout: float = TIMEOUT) -> bytes:
    """Read at most MAX_BYTES over HTTPS from the feed's own host."""
    if not valid_http_url(url):
        raise FeedError("the news feed address is not a valid URL")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise FeedError("the news feed address must use https")
    opener = build_opener(_SameHostHTTPSRedirect(parts.hostname, parts.port))
    request = Request(url, headers={"User-Agent": "omarchy-safe-update/0.1"}, method="GET")
    try:
        with opener.open(request, timeout=timeout) as response:
            final = urlsplit(response.geturl())
            if final.scheme != "https" or final.hostname != parts.hostname:
                raise FeedError("the news feed redirected to another site")
            raw = response.read(MAX_BYTES + 1)
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise FeedError(f"could not reach the Arch news feed ({exc})") from exc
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
    except (TypeError, ValueError):
        return ""
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).replace(microsecond=0).isoformat()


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
    fresh = list(result.get("arch_news_items") or [])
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
