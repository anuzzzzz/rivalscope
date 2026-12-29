"""Movement detection: compare a module's previous result with its fresh one and describe what changed.

A movement is {company, module, channel, kind, importance, title, url, detail, item_date}.
kind: new (item appeared) · stopped (ad no longer running) · changed (page/answer changed) · metric (number moved)

Rules that keep the feed honest:
- A module seen for the first time sets a baseline and produces nothing.
- An error or missing key on either side produces nothing (and the caller keeps the old data).
- A "new" item dated more than STALE_DAYS ago is a search re-surfacing old news, not a movement.
- An item is new once: anything the source has ever returned before (`seen`) is not a movement, so a check
  that came back short because of an outage can't make old items look new later.
- More than COLLAPSE new items from one module for one company become a single summary line.
"""
import difflib
import re
from datetime import date, timedelta

from . import llm

STALE_DAYS = 14
COLLAPSE = 6
RANK = {"low": 0, "medium": 1, "high": 2}

NOUN = {
    "news": "article", "podcasts": "podcast episode", "youtube": "video", "reddit": "Reddit thread",
    "hiring": "job posting", "github": "GitHub update", "blog": "post", "newsletters": "email",
    "company_moves": "filing", "reviews": "review", "launches": "launch", "social": "post", "ads": "ad",
}
CHANNEL = {
    "news": "Press", "podcasts": "Podcasts", "youtube": "YouTube", "reddit": "Reddit", "hiring": "Jobs",
    "github": "GitHub", "newsletters": "Email", "company_moves": "Company", "reviews": "Reviews",
    "pages": "Website", "website": "Website", "seo": "SEO", "aeo": "AI answers",
}
# Metrics worth a line in the feed when they move, and how much movement counts.
WATCH_METRICS = {
    "hiring": {"Open roles": (2, 0.05)},
    "seo": {"Ranking keywords": (5, 0.1), "Est. organic visits/mo": (50, 0.15)},
    "aeo": {"AI answers mentioning": (1, 0), "Avg position in AI answers": (0.5, 0)},
    "github": {"GitHub stars": (25, 0.03)},
    "youtube": {"Subscribers": (50, 0.03)},
    "launches": {"Top HN points": (50, 0.25)},
}


def _channel(module: str, it: dict) -> str:
    src = (it.get("source") or "").lower()
    if module == "social":
        plat = src.split(" ")[0]
        return {"linkedin": "LinkedIn", "x": "X", "twitter": "X", "instagram": "Instagram",
                "tiktok": "TikTok", "facebook": "Facebook"}.get(plat, plat.title() or "Social")
    if module == "ads":
        return "Meta ads" if it.get("platform") == "meta" else "Google ads"
    if module == "launches":
        return "Product Hunt" if "product hunt" in src else "Hacker News"
    if module == "blog":
        return "Changelog" if src == "changelog" else "Blog"
    if module == "aeo":
        return "AI answers" if src == "ai answer" else "Google rank"
    return CHANNEL.get(module, module.title())


def _noun(module: str, ch: str) -> tuple[str, str]:
    """(singular, plural) for a new item, e.g. ('Google ad', 'Google ads')."""
    special = {
        "ads": (f"{ch[:-1]}", ch),  # "Google ads" -> "Google ad"
        "social": (f"{ch} post", f"{ch} posts"),
        "launches": ("Hacker News story", "Hacker News stories") if ch == "Hacker News"
        else ("Product Hunt listing", "Product Hunt listings"),
        "blog": ("changelog entry", "changelog entries") if ch == "Changelog" else ("blog post", "blog posts"),
        "company_moves": ("SEC filing", "SEC filings"),
    }
    if module in special:
        return special[module]
    n = NOUN.get(module, "item")
    return n, n + "s"


def _importance(module: str, it: dict) -> str:
    src, snip, title = (it.get("source") or ""), (it.get("snippet") or ""), (it.get("title") or "").lower()
    if module == "news" and snip in ("Funding", "M&A", "Launch"):
        return "high"
    if module == "launches" and ("Show HN" in src or "Launch HN" in src or "Product Hunt" in src):
        return "high"
    if module in ("ads", "newsletters", "blog", "github", "youtube", "podcasts", "launches", "company_moves"):
        return "medium"
    if module == "hiring" and re.search(r"\b(head of|vp|director|chief|lead)\b.*\b(marketing|growth|sales|gtm|content|brand|partnership)", title):
        return "medium"
    return "low"


def item_key(it: dict) -> str:
    return (it.get("key") or it.get("url") or "").strip() or (it.get("title") or "").strip().lower()


def _ads_down(r: dict) -> set:
    """Ad libraries that errored in this result: they say nothing about which ads started or stopped."""
    details = r.get("details") or {}
    return {ch for ch, err in (("Google ads", "Google error"), ("Meta ads", "Meta error")) if err in details}


def _stale(d: str) -> bool:
    try:
        return date.fromisoformat(d[:10]) < date.today() - timedelta(days=STALE_DAYS)
    except ValueError:
        return False


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "")
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:/\s*\d+)?\s*$", s)
    return float(m.group(1)) if m else None


def _ev(company, module, channel, kind, title, importance="low", url="", detail="", item_date=""):
    return {"company": company, "module": module, "channel": channel, "kind": kind, "title": title[:300],
            "importance": importance, "url": url or "", "detail": (detail or "")[:1200], "item_date": item_date or ""}


def _fmt(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


def diff(company: str, module: str, old: dict | None, new: dict | None, seen=frozenset()) -> list:
    bad = ("error", "needs_key")
    if not old or not new or old.get("status") in bad or new.get("status") in bad:
        return []
    if module == "pages":
        return _pages(company, old, new)
    events = []

    keyf = (lambda i: f"{i.get('source')}|{i.get('title')}") if module == "aeo" else item_key
    old_items = {keyf(i): i for i in old.get("items") or []}
    new_items = {keyf(i): i for i in new.get("items") or []}

    if module == "aeo":  # same prompts every run; what matters is a changed answer
        for k, it in new_items.items():
            before = old_items.get(k)
            if before and before.get("snippet") != it.get("snippet"):
                ch = _channel(module, it)
                events.append(_ev(company, module, ch, "changed",
                                  f"{ch}: '{it['title'][:90]}' now {it['snippet']} (was {before['snippet']})",
                                  "high" if ch == "AI answers" else "medium", it.get("url")))
    elif module not in ("seo", "pages"):
        down_before, down_now = _ads_down(old), _ads_down(new)
        fresh = [it for k, it in new_items.items() if k and k not in old_items and k not in seen
                 and not _stale(it.get("date", "")) and _channel(module, it) not in down_before]
        by_channel = {}
        for it in fresh:
            by_channel.setdefault(_channel(module, it), []).append(it)
        for ch, its in by_channel.items():
            one, many = _noun(module, ch)
            if len(its) > COLLAPSE:
                imp = max((_importance(module, i) for i in its), key=RANK.get)
                events.append(_ev(company, module, ch, "new", f"{len(its)} new {many}", imp,
                                  detail="\n".join(f"- {i['title'][:120]}" for i in its[:8])))
            else:
                for it in its:
                    events.append(_ev(company, module, ch, "new", f"New {one}: {it['title'][:160]}",
                                      _importance(module, it), it.get("url"), it.get("snippet"), it.get("date")))
        if module == "ads":
            gone = [it for k, it in old_items.items()
                    if k and k not in new_items and _channel(module, it) not in down_now]
            for ch in {_channel(module, i) for i in gone}:
                its = [i for i in gone if _channel(module, i) == ch]
                one, many = _noun(module, ch)
                events.append(_ev(company, module, ch, "stopped",
                                  f"{len(its)} {one if len(its) == 1 else many} stopped running", "medium",
                                  detail="\n".join(f"- {i['title'][:120]}" for i in its[:8])))

    # Numbers that moved enough to matter
    for name, (abs_min, rel_min) in WATCH_METRICS.get(module, {}).items():
        a, b = (old.get("metrics") or {}).get(name), (new.get("metrics") or {}).get(name)
        na, nb = _num(a), _num(b)
        if na is None or nb is None or na == nb:
            continue
        if abs(nb - na) >= abs_min and (na == 0 or abs(nb - na) / abs(na) >= rel_min):
            imp = "high" if module == "aeo" else "medium"
            events.append(_ev(company, module, CHANNEL.get(module, module.title()), "metric",
                              f"{name}: {_fmt(a)} → {_fmt(b)}", imp))

    if module == "website":
        events += _website(company, old, new)
    if module == "company_moves":
        events += _round(company, old, new)
    return events


def _website(company, old, new):
    out = []
    oa, na = old.get("analysis") or {}, new.get("analysis") or {}
    before = {c.strip().lower(): c for c in oa.get("named_customers") or []}
    added = [c for c in na.get("named_customers") or [] if c.strip().lower() not in before]
    if added and before:  # an empty "before" usually means the old crawl missed the page
        out.append(_ev(company, "website", "Website", "changed",
                       f"New customer logo{'s' if len(added) > 1 else ''}: {', '.join(added[:6])}", "high"))
    if oa.get("pricing_model") and na.get("pricing_model") and oa["pricing_model"] != na["pricing_model"]:
        out.append(_ev(company, "website", "Website", "changed",
                       f"Pricing model: {oa['pricing_model']} → {na['pricing_model']}", "high"))
    return out


ROUND_RE = re.compile(r"(pre-seed|seed|series [a-h])", re.I)
AMOUNT_RE = re.compile(r"\$\s?(\d+(?:\.\d+)?)\s?([MB])", re.I)


def _round(company, old, new):
    a, b = (old.get("metrics") or {}).get("Last round", ""), (new.get("metrics") or {}).get("Last round", "")

    def parse(s):
        r, m = ROUND_RE.search(s or ""), AMOUNT_RE.search(s or "")
        return (r.group(1).lower() if r else None, f"{m.group(1)}{m.group(2).upper()}" if m else None)

    pa, pb = parse(a), parse(b)
    if pb[0] and pb != pa and pb[0] != pa[0]:
        return [_ev(company, "company_moves", "Funding", "changed", f"New funding round: {b[:160]}", "high")]
    return []


PAGE_PROMPT = """You compare two snapshots of {company}'s {page} page for a marketing team.
Lines only in the OLD version:
{removed}

Lines only in the NEW version:
{added}

Report real changes a competitor would care about: pricing or plans, headline/positioning, new product
or feature claims, new customer logos, new calls to action, offers. Ignore cookie banners, dates,
counters, rotating testimonials, reordering and typo fixes.
Return JSON: {{"changes": [{{"summary": "one line, specific, e.g. 'Pro plan $49 → $59/mo'",
"type": "pricing|messaging|product|customers|offer|other", "importance": "high|medium|low"}}]}}
Return {{"changes": []}} if nothing meaningful changed."""


def _sentences(text: str) -> list:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\s{2,}| · | \| ", text or "") if len(s.strip()) > 3]


def _pages(company, old, new):
    out = []
    os_, ns = old.get("snapshots") or {}, new.get("snapshots") or {}
    for kind, snap in ns.items():
        prev = os_.get(kind)
        if not prev or prev.get("hash") == snap.get("hash"):
            continue
        a, b = _sentences(prev.get("text", "")), _sentences(snap.get("text", ""))
        sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
        removed, added = [], []
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op in ("replace", "delete"):
                removed += a[i1:i2]
            if op in ("replace", "insert"):
                added += b[j1:j2]
        logos_added = sorted(set(snap.get("logos") or []) - set(prev.get("logos") or []))
        if logos_added:
            added.append("New image/logo alt texts: " + ", ".join(logos_added[:20]))
        if not removed and not added:
            continue
        channel = "Pricing" if kind == "pricing" else "Website"
        label = {"home": "Homepage", "pricing": "Pricing page", "customers": "Customers page",
                 "changelog": "Changelog page"}.get(kind, kind.title())
        if not llm.available():
            out.append(_ev(company, "pages", channel, "changed", f"{label} changed", "medium", snap.get("url"),
                           "Added: " + " | ".join(added[:5])))
            continue
        try:
            res, _ = llm.ask_json(PAGE_PROMPT.format(company=company, page=label.lower(),
                                                     removed="\n".join(removed)[:3500] or "(none)",
                                                     added="\n".join(added)[:3500] or "(none)"), max_tokens=700)
        except Exception:
            continue
        for ch in res.get("changes", [])[:5]:
            imp, chan = ch.get("importance", "medium"), channel
            if kind == "pricing" or ch.get("type") == "pricing":
                imp, chan = "high", "Pricing"
            out.append(_ev(company, "pages", chan, "changed", f"{label}: {ch.get('summary', '')}",
                           imp if imp in RANK else "medium", snap.get("url"),
                           "Before: " + " | ".join(removed[:4])[:500] + "\nAfter: " + " | ".join(added[:4])[:500]))
    return out
