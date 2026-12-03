"""Podcast mentions via the free iTunes Search API (episode titles + descriptions)."""
from .. import http
from .base import item, name_matches, result
from .relevance import filter_items


def run(company: dict, ctx: dict) -> dict:
    data = http.get("https://itunes.apple.com/search", params={
        "term": company["name"], "media": "podcast", "entity": "podcastEpisode", "limit": 50,
    }).json()
    items = []
    for r in data.get("results", []):
        text = f"{r.get('trackName', '')} {r.get('description', '')}"
        if not name_matches(company["name"], text):
            continue
        items.append(item(r.get("trackName"), r.get("trackViewUrl"), r.get("releaseDate"),
                          r.get("collectionName"), (r.get("description") or "")[:240]))
    items, _ = filter_items(company, ctx, items)
    items.sort(key=lambda i: i["date"], reverse=True)
    if not items:
        return result("empty", note="No podcast episodes mention this company by name.")
    shows = {i["source"] for i in items}
    return result("ok", metrics={"Podcast episodes": len(items), "Shows": len(shows)}, items=items)
