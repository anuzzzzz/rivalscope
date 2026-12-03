"""AI visibility (AEO) + Google visibility, measured across the whole set of companies at once:
generate buyer prompts for the category, ask an AI assistant (Claude with web search), and check
which brands get mentioned and in what order. With SerpApi, also check Google organic ranks and
AI Overviews for the same prompts."""
from collections import Counter

from .. import http, llm
from ..config import key
from .base import item, needs_key, result

PROMPTS = """Write {n} questions a buyer would type into ChatGPT or Google while choosing a product in this
category: "{category}". Mix: 'best X for Y', 'top X tools', 'X alternatives', 'how to choose X', a
price-focused one. Do not mention any company or brand name. JSON list of strings."""


def _position(text: str, companies: list) -> dict:
    """First-mention order of each company in an answer. Returns {name: rank or None}."""
    low = text.lower()
    found = []
    for c in companies:
        keys = [c["name"].lower(), c["domain"].lower(), c["domain"].split(".")[0].lower()]
        idxs = [low.find(k) for k in keys if len(k) > 2 and low.find(k) != -1]
        if idxs:
            found.append((min(idxs), c["name"]))
    found.sort()
    ranks = {name: i + 1 for i, (_, name) in enumerate(found)}
    return {c["name"]: ranks.get(c["name"]) for c in companies}


def run_market(companies: list, query: str, category: str, n_prompts: int = 5, prompts: list | None = None) -> dict:
    """`prompts`: reuse last run's buyer questions so tracked answers are compared like for like."""
    if not llm.available():
        return needs_key("ANTHROPIC_API_KEY")

    if not prompts:
        prompts, _ = llm.ask_json(PROMPTS.format(n=n_prompts, category=category or query), max_tokens=600)
    prompts = [p for p in prompts if isinstance(p, str)][:n_prompts]

    per = {c["name"]: {"ai_hits": 0, "ai_ranks": [], "g_hits": 0, "g_ranks": [], "aio_hits": 0, "items": []}
           for c in companies}
    cited = Counter()
    market_items = []

    for p in prompts:
        ans = llm.ask(p, web=True, max_searches=3, max_tokens=1500)
        ranks = _position(ans["text"], companies)
        for u in ans["citations"]:
            cited[u.split("/")[2] if "//" in u else u] += 1
        mentioned = [n for n, r in sorted(ranks.items(), key=lambda x: x[1] or 99) if r]
        market_items.append(item(p, "", "", "Claude + web search",
                                 f"Brands mentioned (in order): {', '.join(mentioned) or 'none of the tracked companies'}"))
        for c in companies:
            r = ranks[c["name"]]
            d = per[c["name"]]
            if r:
                d["ai_hits"] += 1
                d["ai_ranks"].append(r)
            d["items"].append(item(p, "", "", "AI answer", f"Mentioned #{r} among tracked brands" if r else "Not mentioned"))

    google_on = bool(key("SERPAPI_KEY"))
    if google_on:
        for p in prompts:
            try:
                data = http.serpapi({"engine": "google", "q": p, "gl": "us", "hl": "en", "num": 20})
            except Exception:
                continue
            aio = data.get("ai_overview") or {}
            aio_text = " ".join(
                (b.get("snippet") or "") + " " + " ".join(li.get("snippet", "") for li in b.get("list", []) or [])
                for b in aio.get("text_blocks", []) or []
            )
            aio_ranks = _position(aio_text, companies) if aio_text else {}
            for c in companies:
                d = per[c["name"]]
                pos = next((r.get("position") for r in data.get("organic_results", [])
                            if c["domain"] in (r.get("link") or "")), None)
                if pos:
                    d["g_hits"] += 1
                    d["g_ranks"].append(pos)
                if aio_ranks.get(c["name"]):
                    d["aio_hits"] += 1
                d["items"].append(item(p, "", "", "Google",
                                       (f"Organic #{pos}" if pos else "Not in top 20") +
                                       (" · in AI Overview" if aio_ranks.get(c["name"]) else "")))

    n = len(prompts) or 1
    per_company = {}
    for c in companies:
        d = per[c["name"]]
        metrics = {
            "AI answers mentioning": f"{d['ai_hits']}/{n}",
            "Avg position in AI answers": round(sum(d["ai_ranks"]) / len(d["ai_ranks"]), 1) if d["ai_ranks"] else "-",
        }
        if google_on:
            metrics["Google top-20"] = f"{d['g_hits']}/{n}"
            metrics["Google AI Overview"] = f"{d['aio_hits']}/{n}"
        per_company[c["name"]] = result("ok", metrics=metrics, items=d["items"],
                                        note="" if google_on else "Add SERPAPI_KEY to add Google ranks and AI Overviews.")

    market = result("ok", items=market_items,
                    details={"Prompts tested": prompts,
                             "Most-cited sources in AI answers": [f"{s}: {k}" for s, k in cited.most_common(12)]},
                    note="AI answers come from Claude with web search. Add more engines (ChatGPT, Perplexity, Gemini) "
                         "in this module for fuller coverage.")
    return {"status": "ok", "per_company": per_company, "market": market}
