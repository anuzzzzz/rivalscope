"""Launch channels founders watch: Hacker News (free Algolia API, every run) and Product Hunt
(via SerpApi, weekly runs only; daily runs carry the last Product Hunt results forward)."""
import time

from .. import http
from ..config import key
from .base import item, result
from .relevance import filter_items

HN = "https://hn.algolia.com/api/v1/search_by_date"


def _hn(company: dict) -> list:
    since = int(time.time()) - 365 * 86400
    hits = {}
    # 1) stories that link to their site: precise. 2) stories that name them: filtered for relevance below.
    for params in (
        {"query": company["domain"], "restrictSearchableAttributes": "url", "tags": "story"},
        {"query": f'"{company["name"]}"', "tags": "story"},
    ):
        try:
            data = http.get(HN, params={**params, "numericFilters": f"created_at_i>{since}",
                                        "hitsPerPage": 50, "typoTolerance": "false"}).json()
        except Exception:
            continue
        root = company["domain"].lower().removeprefix("www.")
        for h in data.get("hits", []):
            d = http.domain_of(h["url"]) if h.get("url") else ""
            own = d == root or d.endswith("." + root)  # Algolia still fuzzy-matches; trust only the link
            hits.setdefault(h["objectID"], h | {"_links_to_site": own})
    out = []
    for h in hits.values():
        title = h.get("title") or ""
        kind = "Show HN" if title.lower().startswith("show hn") else "Launch HN" if title.lower().startswith("launch hn") else "Story"
        target = http.domain_of(h["url"]) if h.get("url") else "news.ycombinator.com"
        out.append(item(title, f"https://news.ycombinator.com/item?id={h['objectID']}",
                        (h.get("created_at") or "")[:10], f"Hacker News · {kind}",
                        f"{h.get('points') or 0} points · {h.get('num_comments') or 0} comments · links to {target}")
                   | {"points": h.get("points") or 0, "_own": h["_links_to_site"]})
    return out


def _product_hunt(company: dict) -> list:
    data = http.serpapi({"engine": "google", "q": f'site:producthunt.com "{company["name"]}"', "num": 20})
    out = []
    for r in data.get("organic_results", [])[:20]:
        link = r.get("link", "")
        if "/products/" not in link and "/posts/" not in link:
            continue
        out.append(item(r.get("title", "").replace(" | Product Hunt", ""), link, r.get("date", ""),
                        "Product Hunt", r.get("snippet", "")))
    return out


def run(company: dict, ctx: dict) -> dict:
    hn = _hn(company)
    own = [i for i in hn if i.pop("_own")]
    named, dropped = filter_items(company, ctx, [i for i in hn if i not in own])
    hn = sorted(own + named, key=lambda i: i["date"], reverse=True)

    weekly = ctx.get("tier", "weekly") == "weekly"
    prev = ctx.get("previous") or {}
    ph, ph_note = [], ""
    if weekly and key("SERPAPI_KEY"):
        try:
            ph, _ = filter_items(company, ctx, _product_hunt(company))
        except Exception as e:
            ph_note = f" Product Hunt check failed: {str(e)[:120]}"
    else:  # keep last week's Product Hunt results instead of wiping them
        ph = [i for i in prev.get("items", []) if i.get("source") == "Product Hunt"]

    items = hn + ph
    if not items:
        return result("empty", note="No Hacker News or Product Hunt activity found in the last 12 months." + ph_note,
                      links=_links(company))
    top = max(hn, key=lambda i: i.get("points", 0)) if hn else None
    for i in items:
        i.pop("points", None)
    return result(
        "ok",
        metrics={"HN stories (12 mo)": len(hn),
                 "Show/Launch HN": sum(1 for i in hn if "HN" in i["source"].split("·")[-1]),
                 "Top HN points": int(top["snippet"].split(" ")[0]) if top else 0,
                 "Product Hunt pages": len(ph)},
        items=items,
        details={"Biggest HN moment": [f"{top['title']} ({top['snippet']})"] if top else [],
                 "Product Hunt": [f"{i['title']}" for i in ph][:8]},
        links=_links(company),
        note=(f"{dropped} HN stories about something else filtered out. " if dropped else "")
             + ("Product Hunt refreshes weekly." if not weekly else "") + ph_note,
    )


def _links(company):
    return [{"label": "HN search", "url": f"https://hn.algolia.com/?q={company['domain']}"},
            {"label": "Product Hunt search", "url": f"https://www.producthunt.com/search?q={company['name']}"}]
