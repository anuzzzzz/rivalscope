"""Content: blog and changelog posts. Uses an RSS/Atom feed when the site has one; otherwise lists the
article links on the blog/changelog page, so new posts still show up as new URLs."""
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse

import feedparser
from bs4 import BeautifulSoup

from .. import http
from .base import item, result
from .website import _feeds

FEED_PATHS = ["/feed", "/rss.xml", "/feed.xml", "/atom.xml", "/index.xml", "/blog/rss.xml", "/blog/feed",
              "/blog/rss", "/blog/feed.xml", "/blog/atom.xml", "/blog/index.xml", "/changelog/rss.xml"]


def _parse_feed(url: str):
    try:
        r = http.get(url, timeout=15)
    except Exception:
        return None
    if "xml" not in r.headers.get("content-type", "") and not r.text.lstrip().startswith("<?xml"):
        if "<rss" not in r.text[:500] and "<feed" not in r.text[:500]:
            return None
    f = feedparser.parse(r.content)
    return f if f.entries else None


def _find_feeds(base: str, site: dict) -> list:
    feeds = list(site.get("feeds") or [])
    pages = site.get("page_urls") or {}
    for kind in ("blog", "changelog"):
        if pages.get(kind):
            try:
                r = http.get(pages[kind], timeout=15)
                feeds += _feeds(r.text, str(r.url))
            except Exception:
                pass
    found = []
    for url in dict.fromkeys(feeds):
        f = _parse_feed(url)
        if f:
            found.append((url, f))
    if not found:
        root = f"{urlparse(base).scheme}://{urlparse(base).netloc}"
        for p in FEED_PATHS:
            f = _parse_feed(root + p)
            if f:
                found.append((root + p, f))
                break
    return found


def _scrape_links(page: str, kind: str) -> list:
    """No feed: take article-looking links under the blog/changelog path."""
    try:
        r = http.get(page, timeout=15)
    except Exception:
        return []
    base = str(r.url)
    prefix = urlparse(base).path.rstrip("/")
    soup = BeautifulSoup(r.text, "html.parser")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        url = urljoin(base, a["href"]).split("#")[0]
        path = urlparse(url).path.rstrip("/")
        text = a.get_text(" ", strip=True)
        if (urlparse(url).netloc == urlparse(base).netloc and prefix and path.startswith(prefix + "/")
                and path != prefix and len(text) >= 20 and url not in seen and "/page/" not in path
                and "/tag" not in path and "/category" not in path):
            seen.add(url)
            m = DATE_RE.search(text)
            out.append(item(DATE_RE.sub("", text).strip(" /|·-")[:140] or text[:140], url,
                            _iso(m.group(0)) if m else "", kind.title(), "from their blog page"))
    if not out:  # single-page changelogs: each entry is a heading, often with a date nearby
        for h in soup.find_all(["h1", "h2", "h3"]):
            text = h.get_text(" ", strip=True)
            if 6 <= len(text) <= 140 and text.lower() not in seen:
                seen.add(text.lower())
                near = " ".join(x.get_text(" ", strip=True) for x in [h.find_previous_sibling(), h.find_next_sibling()] if x)
                m = DATE_RE.search(text + " " + near[:200])
                out.append(item(text, f"{base}#{h.get('id') or ''}".rstrip("#"), _iso(m.group(0)) if m else "",
                                kind.title(), near[:200]) | {"key": f"{base}::{text.lower()}"})
    return out[:40]


DATE_RE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2},? \d{4}|"
                     r"\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{4})\b", re.I)


def _iso(s: str) -> str:
    for fmt in ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y", "%b. %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def run(company: dict, ctx: dict) -> dict:
    site = ctx.get("website") or {}
    pages = site.get("page_urls") or {}
    items, sources = [], []
    for url, f in _find_feeds(company["url"], site):
        kind = "Changelog" if "changelog" in url.lower() or "release" in url.lower() else "Blog"
        sources.append(f"{kind} feed: {url}")
        for e in f.entries[:40]:
            d = e.get("published_parsed") or e.get("updated_parsed")
            date = f"{d.tm_year:04d}-{d.tm_mon:02d}-{d.tm_mday:02d}" if d else ""
            summary = BeautifulSoup(e.get("summary", "") or "", "html.parser").get_text(" ", strip=True)
            items.append(item(e.get("title", ""), e.get("link", ""), date, kind, summary[:220]))
    for kind in ("blog", "changelog"):  # no feed for this section: read the page itself
        if pages.get(kind) and not any(i["source"] == kind.title() for i in items):
            got = _scrape_links(pages[kind], kind)
            if got:
                sources.append(f"{kind.title()} page: {pages[kind]}")
                items += got
    if not items:
        return result("empty", note="No blog, changelog or RSS feed found on their site.")

    items = list({i.get("key") or i["url"] or i["title"]: i for i in items}.values())
    items.sort(key=lambda i: i["date"], reverse=True)
    now = datetime.now(timezone.utc).date()
    dated = [i for i in items if i["date"]]
    last90 = [i for i in dated if i["date"] >= (now - timedelta(days=90)).isoformat()]
    months = Counter(i["date"][:7] for i in dated if i["date"] >= (now - timedelta(days=180)).isoformat())
    return result(
        "ok",
        metrics={"Posts (90d)": len(last90) if dated else "-",
                 "Posts / month": round(sum(months.values()) / 6, 1) if dated else "-",
                 "Last post": dated[0]["date"] if dated else "-",
                 "Changelog entries": sum(1 for i in items if i["source"] == "Changelog")},
        items=items,
        details={"Sources": sources,
                 "Recent titles": [i["title"] for i in items[:8]]},
    )
