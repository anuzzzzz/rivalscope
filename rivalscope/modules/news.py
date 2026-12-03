"""PR & media: last 12 months of news coverage from Google News RSS (free), tagged by type."""
import re

import feedparser

from .. import http
from .base import item, result
from .relevance import filter_items

TAGS = [
    ("Funding", r"\b(raises?|raised|funding|series [a-f]\b|seed round|pre-seed|valuation|investors?)\b"),
    ("M&A", r"\b(acquires?|acquired|acquisition|merger|merges)\b"),
    ("Launch", r"\b(launch(es|ed)?|unveils?|introduces?|announces? new|rolls? out|releases?)\b"),
    ("Partnership", r"\b(partner(s|ship)?|teams? up|integration with)\b"),
    ("People", r"\b(appoints?|hires?|names .* (ceo|cto|cfo|coo|president)|steps down|joins as)\b"),
    ("Award", r"\b(award|named (a|to)|recogni[sz]ed|ranked)\b"),
]


def tag(title: str) -> str:
    for label, pat in TAGS:
        if re.search(pat, title, re.I):
            return label
    return "Coverage"


def run(company: dict, ctx: dict) -> dict:
    r = http.get(
        "https://news.google.com/rss/search",
        params={"q": f'"{company["name"]}" when:1y', "hl": "en-US", "gl": "US", "ceid": "US:en"},
    )
    feed = feedparser.parse(r.content)
    items = []
    for e in feed.entries[:60]:
        published = e.get("published_parsed")
        date = f"{published.tm_year:04d}-{published.tm_mon:02d}-{published.tm_mday:02d}" if published else ""
        source = (e.get("source") or {}).get("title", "")
        title = e.get("title", "")
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3]
        items.append(item(title, e.get("link"), date, source, tag(title)))

    items, dropped = filter_items(company, ctx, items)
    if not items:
        return result("empty", note="No news coverage found in the last 12 months.")

    items.sort(key=lambda i: i["date"], reverse=True)
    counts = {}
    for i in items:
        counts[i["snippet"]] = counts.get(i["snippet"], 0) + 1
    outlets = {}
    for i in items:
        outlets[i["source"]] = outlets.get(i["source"], 0) + 1
    return result(
        "ok",
        metrics={"Articles (12 mo)": len(items), "Funding/M&A headlines": counts.get("Funding", 0) + counts.get("M&A", 0),
                 "Launch headlines": counts.get("Launch", 0)},
        items=items,
        details={"By type": [f"{k}: {v}" for k, v in sorted(counts.items(), key=lambda x: -x[1])],
                 "Top outlets": [f"{k}: {v}" for k, v in sorted(outlets.items(), key=lambda x: -x[1])[:8]]},
        note="Google News RSS caps results, so very large companies show a sample."
             + (f" {dropped} unrelated articles filtered out." if dropped else ""),
    )
