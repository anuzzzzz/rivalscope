"""Social activity on LinkedIn, X, Instagram, TikTok, Facebook via Apify actors.
Handles come from the website crawl. Actor IDs/inputs are config: if an actor changes its input
schema, fix it here (check the actor's page on apify.com)."""
import re
from datetime import datetime, timezone

from .. import http, llm
from ..config import key
from .base import item, needs_key, result

ACTORS = {
    "linkedin": ("harvestapi/linkedin-company-posts", lambda url: {"targetUrls": [url], "maxPosts": 20}),
    "x": ("apidojo/tweet-scraper", lambda url: {"twitterHandles": [url.rstrip("/").split("/")[-1]], "maxItems": 20, "sort": "Latest"}),
    "instagram": ("apify/instagram-scraper", lambda url: {"directUrls": [url], "resultsType": "posts", "resultsLimit": 15}),
    "tiktok": ("clockworks/tiktok-scraper", lambda url: {"profiles": [url.rstrip("/").split("@")[-1]], "resultsPerPage": 15}),
    "facebook": ("apify/facebook-posts-scraper", lambda url: {"startUrls": [{"url": url}], "resultsLimit": 15}),
}


def _get(p: dict, *paths):
    for path in paths:
        cur = p
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur not in (None, "", []):
            return cur
    return None


def _num(v) -> int:
    if isinstance(v, list):
        return len(v)
    if isinstance(v, dict):
        return sum(_num(x) for x in v.values() if isinstance(x, (int, float)))
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _date(v) -> str:
    """Normalise any date shape scrapers return to YYYY-MM-DD ('' if unknown)."""
    if isinstance(v, dict):
        v = v.get("date") or v.get("timestamp") or ""
    if isinstance(v, (int, float)) and v > 0:
        return datetime.fromtimestamp(v / 1000 if v > 1e12 else v, timezone.utc).date().isoformat()
    s = str(v or "").strip()
    if not s:
        return ""
    for fmt in ("%a %b %d %H:%M:%S %z %Y",):  # X / Twitter: "Wed Dec 02 18:30:00 +0000 2026"
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        m = re.search(r"\d{4}-\d{2}-\d{2}", s)
        return m.group(0) if m else ""


def normalize(p: dict) -> dict:
    text = _get(p, "text", "caption", "fullText", "content", "commentary", "description", "postText", "message") or ""
    likes = _num(_get(p, "likesCount", "likeCount", "diggCount", "likes", "reactionsCount", "numLikes",
                      "engagement.likes", "stats.likes", "favoriteCount", "reactions"))
    comments = _num(_get(p, "commentsCount", "commentCount", "replyCount", "numComments", "engagement.comments",
                         "stats.comments", "comments"))
    shares = _num(_get(p, "shareCount", "sharesCount", "retweetCount", "repostCount", "numShares", "engagement.shares", "shares"))
    views = _num(_get(p, "videoViewCount", "playCount", "viewCount", "views", "videoPlayCount"))
    date = _date(_get(p, "timestamp", "createdAt", "createTimeISO", "createTime", "postedAt", "postedAtISO",
                      "publishedAt", "time", "date"))
    url = _get(p, "url", "postUrl", "webVideoUrl", "link", "shareUrl", "linkedinUrl") or ""
    return {"text": str(text)[:400], "likes": likes, "comments": comments, "shares": shares, "views": views,
            "date": date, "url": url}


def _posts_per_week(posts: list) -> float | str:
    dates = []
    for p in posts:
        try:
            dates.append(datetime.fromisoformat(p["date"]))
        except (ValueError, TypeError):
            pass
    if len(dates) < 3:
        return "-"
    dates.sort()
    span = (dates[-1] - dates[0]).days or 1
    return round(len(dates) / span * 7, 1)


def run(company: dict, ctx: dict) -> dict:
    socials = (ctx.get("website") or {}).get("socials") or {}
    handles = {k: v for k, v in socials.items() if k in ACTORS}
    links = [{"label": k, "url": v} for k, v in socials.items()]
    if not handles:
        return result("empty", note="No social profiles linked from their website.", links=links)
    if not key("APIFY_TOKEN"):
        return needs_key("APIFY_TOKEN", links=links,
                         details={"Profiles found": [f"{k}: {v}" for k, v in socials.items()]})

    metrics, details, items, platforms = {"Platforms": len(handles)}, {}, [], {}
    for platform, url in handles.items():
        actor, build = ACTORS[platform]
        platforms[platform] = {"url": url, "posts": [], "posts_per_week": "-", "avg_engagement": "-", "error": ""}
        try:
            raw = http.apify(actor, build(url), timeout=150)
        except Exception as e:
            details[f"{platform} error"] = f"{actor}: {e}"[:200]
            platforms[platform]["error"] = str(e)[:160]
            continue
        posts = [normalize(p) for p in raw if isinstance(p, dict)]
        posts = [p for p in posts if p["text"] or p["url"]]
        if not posts:
            platforms[platform]["error"] = "no posts returned"
            continue
        avg_eng = int(sum(p["likes"] + p["comments"] + p["shares"] for p in posts) / len(posts))
        ppw = _posts_per_week(posts)
        metrics[f"{platform}: posts/wk"] = ppw
        metrics[f"{platform}: avg engagement"] = avg_eng
        latest = sorted(posts, key=lambda p: p["date"], reverse=True)[:10]
        platforms[platform].update(posts_per_week=ppw, avg_engagement=avg_eng, posts=latest)
        for p in latest:
            stats = f"{p['likes']} likes · {p['comments']} comments" + (f" · {p['views']:,} views" if p["views"] else "")
            items.append(item(p["text"][:120] or "(media post)", p["url"], p["date"], f"{platform} · {stats}", p["text"]))

    themes = {}
    if items and llm.available():
        sample = "\n".join(f"- [{i['source'].split(' ·')[0]}] {i['snippet'][:220]}" for i in items[:40])
        try:
            themes, _ = llm.ask_json(
                f"These are recent social posts by {company['name']}.\n{sample}\n\n"
                'Return JSON: {"themes": ["top 3-6 topics they post about, 2-4 words each"], '
                '"post_types": {"type e.g. product launch / hiring / research / customer story / event / thought leadership": count}}',
                max_tokens=500)
        except Exception:
            themes = {}
        if themes.get("themes"):
            details["Themes"] = themes["themes"]
        if themes.get("post_types"):
            details["Post types"] = [f"{k}: {v}" for k, v in themes["post_types"].items()]

    return result("ok" if items else "error", metrics=metrics, items=items, details=details, links=links,
                  platforms=platforms, themes=themes,
                  note="Reach is shown as engagement and views; true reach isn't public for competitors.")
