"""YouTube: own channel stats + recent uploads, and creator videos that mention the company."""
import re
from datetime import datetime, timedelta, timezone

from .. import http
from ..config import key
from .base import item, needs_key, result
from .relevance import filter_items

API = "https://www.googleapis.com/youtube/v3/"


def _yt(path, **params):
    params["key"] = key("YOUTUBE_API_KEY")
    return http.get(API + path, params=params).json()


def _resolve_channel(url: str | None, name: str):
    parts = "snippet,statistics,contentDetails"
    if url:
        if m := re.search(r"youtube\.com/@([^/?#]+)", url):
            items = _yt("channels", part=parts, forHandle="@" + m.group(1)).get("items", [])
            if items:
                return items[0], False
        if m := re.search(r"youtube\.com/channel/([^/?#]+)", url):
            items = _yt("channels", part=parts, id=m.group(1)).get("items", [])
            if items:
                return items[0], False
        if m := re.search(r"youtube\.com/user/([^/?#]+)", url):
            items = _yt("channels", part=parts, forUsername=m.group(1)).get("items", [])
            if items:
                return items[0], False
    # No channel linked from the company's own site: guessing by name picks wrong channels
    # (e.g. "HUD" matched an unrelated 42K-subscriber channel), so don't guess.
    return None, False


def run(company: dict, ctx: dict) -> dict:
    yt_url = ((ctx.get("website") or {}).get("socials") or {}).get("youtube")
    if not key("YOUTUBE_API_KEY"):
        return needs_key("YOUTUBE_API_KEY", links=[{"label": "YouTube channel", "url": yt_url}] if yt_url else None)

    channel, guessed = _resolve_channel(yt_url, company["name"])
    items, metrics, details = [], {}, {}
    channel_id = None
    if channel:
        channel_id = channel["id"]
        stats = channel.get("statistics", {})
        metrics["Subscribers"] = int(stats.get("subscriberCount", 0) or 0)
        metrics["Total videos"] = int(stats.get("videoCount", 0) or 0)
        details["Channel"] = f"{channel['snippet']['title']} (https://www.youtube.com/channel/{channel_id})" + \
            (" (matched by name, verify)" if guessed else "")
        uploads = channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        if uploads:
            pl = _yt("playlistItems", part="contentDetails", playlistId=uploads, maxResults=10).get("items", [])
            ids = [p["contentDetails"]["videoId"] for p in pl]
            if ids:
                vids = _yt("videos", part="snippet,statistics", id=",".join(ids)).get("items", [])
                views = [int(v["statistics"].get("viewCount", 0) or 0) for v in vids]
                metrics["Avg views (last 10)"] = int(sum(views) / len(views)) if views else 0
                dates = sorted(v["snippet"]["publishedAt"][:10] for v in vids)
                if len(dates) >= 3:
                    span = (datetime.fromisoformat(dates[-1]) - datetime.fromisoformat(dates[0])).days or 1
                    metrics["Uploads / month"] = round(len(dates) / span * 30, 1)
                for v in vids:
                    items.append(item(v["snippet"]["title"], f"https://www.youtube.com/watch?v={v['id']}",
                                      v["snippet"]["publishedAt"], "Own channel",
                                      f"{int(v['statistics'].get('viewCount', 0) or 0):,} views"))

    since = (datetime.now(timezone.utc) - timedelta(days=180)).strftime("%Y-%m-%dT%H:%M:%SZ")
    mentions = _yt("search", part="snippet", type="video", q=f'"{company["name"]}"', order="relevance",
                   publishedAfter=since, maxResults=15).get("items", [])
    creator = [item(m["snippet"]["title"], f"https://www.youtube.com/watch?v={m['id']['videoId']}",
                    m["snippet"]["publishedAt"], f"Creator: {m['snippet']['channelTitle']}",
                    m["snippet"].get("description", "")[:200])
               for m in mentions if m["snippet"]["channelId"] != channel_id]
    creator, _ = filter_items(company, ctx, creator)
    items += creator
    metrics["Creator videos (6 mo)"] = len(creator)
    if not channel:
        details["Channel"] = "no YouTube channel linked from their website"
    details["Creators mentioning them"] = sorted({c["source"].removeprefix("Creator: ") for c in creator})
    return result("ok" if items else "empty", metrics=metrics, items=items, details=details)
