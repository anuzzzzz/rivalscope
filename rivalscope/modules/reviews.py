"""Reviews: Trustpilot (public page data) and Google reviews (Outscraper). G2/Capterra linked."""
import json
import re
from urllib.parse import quote_plus

from .. import http
from ..config import key
from .base import item, result


def _trustpilot(domain: str):
    html = http.get(f"https://www.trustpilot.com/review/{domain}").text
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        return None, []
    props = json.loads(m.group(1)).get("props", {}).get("pageProps", {})
    bu = props.get("businessUnit") or {}
    reviews = []
    for r in props.get("reviews", [])[:20]:
        reviews.append(item(f"{'★' * int(r.get('rating', 0))} {r.get('title', '')}",
                            f"https://www.trustpilot.com/reviews/{r.get('id', '')}",
                            (r.get("dates") or {}).get("publishedDate", ""), "Trustpilot", (r.get("text") or "")[:300]))
    return {"score": bu.get("trustScore"), "count": bu.get("numberOfReviews")}, reviews


def _google(name: str, domain: str):
    data = http.get("https://api.app.outscraper.com/maps/reviews-v2",
                    params={"query": f"{name} {domain}", "reviewsLimit": 20, "sort": "newest", "async": "false"},
                    headers={"X-API-KEY": key("OUTSCRAPER_KEY")}, timeout=120).json()
    places = data.get("data") or []
    place = places[0] if places and isinstance(places[0], dict) else (places[0][0] if places and places[0] else {})
    reviews = [item(f"{'★' * int(r.get('review_rating', 0) or 0)} Google review", r.get("review_link", ""),
                    r.get("review_datetime_utc", ""), "Google", (r.get("review_text") or "")[:300])
               for r in place.get("reviews_data", []) or []]
    return {"rating": place.get("rating"), "count": place.get("reviews")}, reviews


def run(company: dict, ctx: dict) -> dict:
    name, domain = company["name"], company["domain"]
    metrics, items, details = {}, [], {}
    try:
        tp, tp_reviews = _trustpilot(domain)
        if tp and tp.get("count"):
            metrics["Trustpilot"] = f"{tp['score']} ({tp['count']:,} reviews)"
            items += tp_reviews
    except Exception as e:
        details["Trustpilot"] = f"not available ({e.__class__.__name__})"

    if key("OUTSCRAPER_KEY"):
        try:
            g, g_reviews = _google(name, domain)
            if g.get("count"):
                metrics["Google rating"] = f"{g['rating']} ({g['count']:,} reviews)"
                items += g_reviews
        except Exception as e:
            details["Google reviews"] = f"error: {e}"[:200]

    links = [
        {"label": "G2", "url": f"https://www.g2.com/search?query={quote_plus(name)}"},
        {"label": "Capterra", "url": f"https://www.capterra.com/search/?query={quote_plus(name)}"},
        {"label": "Trustpilot", "url": f"https://www.trustpilot.com/review/{domain}"},
    ]
    note = ("" if key("OUTSCRAPER_KEY") else "Add OUTSCRAPER_KEY for Google reviews. ") + \
        "Trustpilot, G2 and Capterra often block direct requests; links provided. A paid scraper (Apify/Outscraper) fixes this."
    return result("ok" if items else "empty", metrics=metrics, items=items, details=details, links=links, note=note)
