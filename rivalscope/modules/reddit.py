"""Reddit mentions. Reddit blocks unauthenticated API requests and its official API needs a contract for
commercial use, so the MVP finds threads through Google (SerpApi) or Claude web search."""
from collections import Counter

from .. import http, llm
from ..config import key
from .base import item, needs_key, result
from .relevance import filter_items

LLM_PROMPT = """Use web search to find Reddit threads from the last 12 months where people discuss
{name} ({domain}): reviews, complaints, comparisons, recommendations. Search reddit.com specifically.
Return up to 20 as JSON: [{{"title": "...", "url": "https://www.reddit.com/r/...", "subreddit": "r/...",
"date": "YYYY-MM or empty", "summary": "what people say about {name} in one sentence",
"sentiment": "positive|negative|mixed|neutral"}}]. Only include real threads you found."""


def _subreddit(url: str) -> str:
    return "r/" + url.split("/r/")[1].split("/")[0] if "/r/" in url else "reddit"


def _google_reddit(name: str) -> list:
    data = http.serpapi({"engine": "google", "q": f'site:reddit.com "{name}"', "num": 40, "gl": "us", "hl": "en",
                         "tbs": "qdr:y"})
    return [item(r.get("title"), r.get("link"), r.get("date", ""), _subreddit(r.get("link", "")), r.get("snippet", ""))
            for r in data.get("organic_results", [])]


def _llm_reddit(company: dict) -> list:
    rows, _ = llm.ask_json(LLM_PROMPT.format(name=company["name"], domain=company["domain"]),
                           web=True, max_searches=5, max_tokens=2500)
    out = []
    for r in rows if isinstance(rows, list) else []:
        if "reddit.com" not in (r.get("url") or ""):
            continue
        sentiment = r.get("sentiment", "")
        out.append(item(r.get("title"), r.get("url"), r.get("date", ""),
                        r.get("subreddit") or _subreddit(r.get("url", "")),
                        f"[{sentiment}] {r.get('summary', '')}" if sentiment else r.get("summary", "")))
    return out


def run(company: dict, ctx: dict) -> dict:
    if key("SERPAPI_KEY"):
        posts, source = _google_reddit(company["name"]), "Google site:reddit.com (last 12 months)"
        posts, dropped = filter_items(company, ctx, posts)
    elif llm.available():
        posts, source, dropped = _llm_reddit(company), "Claude web search", 0
    else:
        return needs_key("SERPAPI_KEY", "ANTHROPIC_API_KEY",
                         links=[{"label": "Search Reddit", "url": f"https://www.reddit.com/search/?q=%22{company['name']}%22"}])

    if not posts:
        return result("empty", note="No Reddit discussion found in the last year.")
    subs = Counter(p["source"] for p in posts if p["source"].startswith("r/"))
    sentiments = Counter(p["snippet"][1:p["snippet"].find("]")] for p in posts if p["snippet"].startswith("["))
    metrics = {"Reddit threads found": len(posts), "Top subreddit": subs.most_common(1)[0][0] if subs else "-"}
    if sentiments:
        metrics["Sentiment"] = ", ".join(f"{s} {n}" for s, n in sentiments.most_common())
    return result(
        "ok", metrics=metrics, items=posts,
        details={"Subreddits": [f"{s}: {n}" for s, n in subs.most_common(8)], "Source": source},
        note=f"{dropped} unrelated threads filtered out." if dropped else "",
    )
