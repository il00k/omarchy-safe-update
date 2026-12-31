"""Arch news gate: find posts that ask for manual intervention before an update."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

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


class FeedError(Exception):
    pass


def feed_url() -> str:
    return os.environ.get("OSU_ARCH_NEWS_URL") or NEWS_URL


def fetch_feed(url: str, timeout: float = TIMEOUT) -> bytes:
    """Read at most MAX_BYTES over HTTPS from the feed's own host."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise FeedError("the news feed address must use https")
    request = Request(url, headers={"User-Agent": "omarchy-safe-update/0.1"}, method="GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            final = urlsplit(response.geturl())
            if final.scheme != "https" or final.hostname != parts.hostname:
                raise FeedError("the news feed redirected to another site")
            raw = response.read(MAX_BYTES + 1)
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise FeedError(f"could not reach the Arch news feed ({exc})") from exc
    if len(raw) > MAX_BYTES:
        raise FeedError("the Arch news feed was too large")
    return raw


def _text(node: ElementTree.Element | None, limit: int) -> str:
    if node is None or not node.text:
        return ""
    plain = unescape(TAG_RE.sub(" ", node.text))
    return " ".join(plain.split())[:limit]


def _published(raw: str) -> str:
    try:
        stamp = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return ""
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_feed(raw: bytes) -> list[dict[str, Any]]:
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise FeedError("the Arch news feed contained a document type declaration")
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise FeedError("the Arch news feed could not be read") from exc
    items = []
    for node in root.findall("./channel/item"):
        title = _text(node.find("title"), 200)
        link = _text(node.find("link"), 300)
        summary = _text(node.find("description"), 600)
        if not title:
            continue
        items.append(
            {
                "id": _text(node.find("guid"), 300) or link or title,
                "title": title,
                "link": link,
                "published": _published(_text(node.find("pubDate"), 64)),
                "summary": summary,
                "manual_intervention": bool(INTERVENTION_RE.search(title + " " + summary)),
            }
        )
    return items


def evaluate(
    items: list[dict[str, Any]],
    *,
    since: datetime,
    acknowledged: set[str],
) -> dict[str, Any]:
    """Mark items newer than `since` that need manual intervention and are not acknowledged."""
    kept = []
    blocking = False
    for item in items[:KEEP_ITEMS]:
        published = item.get("published") or ""
        try:
            recent = datetime.fromisoformat(published) > since
        except ValueError:
            recent = True
        needs_ack = recent and item["manual_intervention"] and item["id"] not in acknowledged
        blocking = blocking or needs_ack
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
        items = parse_feed((fetcher or fetch_feed)(feed_url()))
    except FeedError as exc:
        return {
            "arch_news_items": [],
            "arch_news_blocking": False,
            "arch_news_offline": True,
            "arch_news_warning": f"Arch news could not be checked: {exc}. Read https://archlinux.org/news/ before updating.",
        }
    result = evaluate(items, since=since, acknowledged=acknowledged)
    result["arch_news_offline"] = False
    result["arch_news_warning"] = ""
    return result


def blocking_items(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in state.get("arch_news_items") or [] if item.get("blocking")]
