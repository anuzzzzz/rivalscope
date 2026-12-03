"""Website change tracking: a text snapshot of the homepage, pricing, customers and changelog pages on
every run. The tracker compares snapshots and asks Claude what actually changed (see events.py)."""
import hashlib
import re

from .base import item, result
from .website import _clean, _fetch

WATCH = ["home", "pricing", "customers", "changelog"]


def page_urls(company: dict, ctx: dict) -> dict:
    site = ctx.get("website") or {}
    urls = dict(site.get("page_urls") or {})
    if not urls:  # scans made before page_urls existed keep them as links
        urls = {l["label"]: l["url"] for l in site.get("links") or [] if l.get("url")}
    urls.setdefault("home", company["url"])
    return {k: urls[k] for k in WATCH if urls.get(k)}


def _fingerprint(text: str) -> str:
    # Digits inside long runs of text (dates, counters, "3 min read") change without meaning anything,
    # but prices are digits too, so keep numbers that sit next to a currency sign or "/mo".
    t = re.sub(r"(?<![$€£\d])\b\d{1,2}\b(?!\s*(?:/|per|%|k\b|seats?|users?))", "#", text.lower())
    return hashlib.sha1(re.sub(r"\s+", " ", t).encode()).hexdigest()[:16]


def run(company: dict, ctx: dict) -> dict:
    snaps, items, errors = {}, [], []
    for kind, url in page_urls(company, ctx).items():
        try:
            html, final = _fetch(url)
        except Exception as e:
            errors.append(f"{kind}: {str(e)[:80]}")
            continue
        text, _, alts = _clean(html, 9000)
        logos = sorted(set(alts))[:80]
        snaps[kind] = {"url": final, "text": text, "logos": logos,
                       "hash": _fingerprint(text + " " + " ".join(logos))}
        items.append(item(f"{kind.title()} page", final, "", "Watched page", f"{len(text):,} characters of text"))
    if not snaps:
        return result("error", note="Could not load any watched page. " + "; ".join(errors))
    return result("ok", metrics={"Pages watched": len(snaps)}, items=items,
                  details={"Watched": [f"{k}: {v['url']}" for k, v in snaps.items()],
                           **({"Unreachable": errors} if errors else {})},
                  snapshots=snaps,
                  note="Changes to these pages show up in the today feed.")
