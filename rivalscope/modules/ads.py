"""Ads: Google (Ads Transparency Center via SerpApi) and Meta (public Ad Library via Apify).
LinkedIn and TikTok ad libraries are linked for manual review in the MVP."""
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import quote_plus

from .. import http
from ..config import key
from .base import item, result


def _google(domain: str) -> list:
    data = http.serpapi({"engine": "google_ads_transparency_center", "text": domain, "region": "2840"})
    out = []
    for ad in data.get("ad_creatives", [])[:60]:
        first = ad.get("first_shown")
        first = datetime.fromtimestamp(first, timezone.utc).date() if isinstance(first, (int, float)) else (first or "")
        out.append(item(f"{ad.get('format', 'ad').title()} ad · {ad.get('advertiser', '')}",
                        ad.get("details_link") or ad.get("link") or "", first, "Google",
                        f"Shown {ad.get('total_days_shown', '?')} days · target: {ad.get('target_domain', '')}")
                   | {"format": ad.get("format", "unknown"), "platform": "google"})
    return out


def _ad_domains(snap: dict) -> set:
    """Destination domains an ad points to (caption shows e.g. 'temu.com'; link_url is the click target)."""
    vals = [snap.get("caption"), snap.get("link_url")]
    for c in snap.get("cards") or []:
        vals += [c.get("caption"), c.get("link_url")]
    out = set()
    for v in vals:
        if v and isinstance(v, str):
            d = http.domain_of(v if "//" in v else "https://" + v.strip())
            if d:
                out.add(d.lower())
    return out


def _owns(ad_domains: set, domain: str) -> bool:
    domain = domain.lower().removeprefix("www.")
    return any(d == domain or d.endswith("." + domain) for d in ad_domains)


def _meta(name: str, domain: str, fb_page: str | None) -> list:
    """Meta ads that belong to this company.
    The Ad Library keyword search returns anyone who mentions the word ("HUD" → car-dashboard apps),
    so an ad is kept only if it sends people to the company's own domain, or runs from the
    Facebook page linked on the company's website."""
    url = ("https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=US"
           f"&q={quote_plus(name)}&search_type=keyword_unordered&media_type=all")
    raw = http.apify("apify/facebook-ads-scraper", {"startUrls": [{"url": url}], "resultsLimit": 60}, timeout=180)
    fb_slug = fb_page.rstrip("/").rsplit("/", 1)[-1].lower() if fb_page else None
    out = []
    for ad in raw:
        snap = ad.get("snapshot") or {}
        page = ad.get("pageName") or ad.get("page_name") or snap.get("page_name") or ""
        page_uri = (snap.get("page_profile_uri") or "").rstrip("/").lower()
        from_their_page = bool(fb_slug) and (page_uri.endswith("/" + fb_slug) or str(ad.get("pageID")) == fb_slug)
        if not (from_their_page or _owns(_ad_domains(snap), domain)):
            continue
        cards = snap.get("cards") or []
        body = (snap.get("body") or {}).get("text") if isinstance(snap.get("body"), dict) else snap.get("body")
        body = body or (cards[0].get("body") if cards else "") or ""
        title = snap.get("title") or (cards[0].get("title") if cards else "") or body[:80]
        ad_id = ad.get("adArchiveID") or ad.get("ad_archive_id") or ad.get("adArchiveId") or ""
        platforms = ad.get("publisherPlatform") or ad.get("publisher_platform") or []
        start = ad.get("startDateFormatted") or ad.get("start_date") or ad.get("startDate") or ""
        if isinstance(start, (int, float)):
            start = datetime.fromtimestamp(start, timezone.utc).date()
        out.append(item(title or "(creative)", f"https://www.facebook.com/ads/library/?id={ad_id}" if ad_id else "",
                        start, f"Meta · {page} · {', '.join(platforms) if isinstance(platforms, list) else platforms}",
                        f"{body[:200]} | CTA: {snap.get('cta_text', '')}") | {"page": page,
                        "format": snap.get("display_format") or ("video" if snap.get("videos") else "image"),
                        "platform": "meta"})
    return out


def run(company: dict, ctx: dict) -> dict:
    name, domain = company["name"], company["domain"]
    links = [
        {"label": "Google Ads Transparency", "url": f"https://adstransparency.google.com/?region=US&domain={domain}"},
        {"label": "Meta Ad Library", "url": "https://www.facebook.com/ads/library/?active_status=active&ad_type=all"
                                            f"&country=US&q={quote_plus(name)}&search_type=keyword_unordered"},
        {"label": "LinkedIn Ad Library", "url": f"https://www.linkedin.com/ad-library/search?keyword={quote_plus(name)}"},
        {"label": "TikTok Ad Library (EU ads)", "url": f"https://library.tiktok.com/ads?region=all&adv_name={quote_plus(name)}"},
    ]
    items, metrics, details, missing = [], {}, {}, []

    if key("SERPAPI_KEY"):
        try:
            g = _google(domain)
            items += g
            metrics["Google ads"] = len(g)
            details["Google formats"] = [f"{f}: {n}" for f, n in Counter(a["format"] for a in g).most_common()]
        except Exception as e:
            details["Google error"] = http.redact(e)[:200]
    else:
        missing.append("SERPAPI_KEY")

    if key("APIFY_TOKEN"):
        try:
            fb = ((ctx.get("website") or {}).get("socials") or {}).get("facebook")
            m = _meta(name, domain, fb)
            if not fb:
                details["Meta page"] = "no Facebook page linked from their website; matched ads by destination domain"
            items += m
            metrics["Meta active ads"] = len(m)
            details["Meta formats"] = [f"{f}: {n}" for f, n in Counter(a["format"] for a in m).most_common()]
        except Exception as e:
            details["Meta error"] = http.redact(e)[:200]
    else:
        missing.append("APIFY_TOKEN")

    items = [{k: v for k, v in a.items() if k != "page"} for a in items]
    note = ("Spend and reach aren't public for commercial ads. " +
            (f"Add {' / '.join(missing)} for more ad channels." if missing else ""))
    status = "ok" if items else ("needs_key" if len(missing) == 2 else "empty")
    return result(status, metrics=metrics, items=items, details=details, links=links, note=note.strip())
