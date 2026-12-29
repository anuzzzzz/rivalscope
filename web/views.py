"""Turns a stored scan into the panels each terminal page shows.

Panel kinds (rendered by templates/page.html):
  cmd    {text}                                   a `$ rivalscope ...` sub-section header
  brief  {title, html}                            Claude's written brief
  bars   {title, sub, rows:[{name,color,bar,rest,label}]}
  table  {title, sub, cols:[str], rows:[{label,color,cells:[{v,url,lead,muted}]}], note}
  cards  {title, sub, cards:[{name,color,status,note,metrics,lists,items,links}]}
  feed   {title, sub, lines:[{tag,who,color,text}]}
  grid   {panels:[...]}                           two panels side by side
"""
import re
import time
from datetime import datetime

import markdown as md

from rivalscope import config, db, tracking
from rivalscope.pipeline import FAILED_BRIEF, LABELS

PALETTE = ["#22D3EE", "#FB923C", "#4ADE80", "#E879F9", "#FACC15", "#60A5FA", "#F87171"]
SECTIONS = [
    ("today", "today"), ("overview", "overview"), ("ai", "ai+search"), ("social", "social"), ("ads", "ads"),
    ("website", "website"), ("content", "launches+content"), ("email", "emails"), ("pr", "pr+media"),
    ("reviews", "reviews"), ("hiring", "hiring+company"),
]
SOCIAL_PLATFORMS = [("linkedin", "linkedin"), ("x", "x / twitter"), ("instagram", "instagram"),
                    ("tiktok", "tiktok"), ("facebook", "facebook")]


# ---------- helpers ----------
def num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"(-?\d[\d,]*\.?\d*)\s*([KkMB])?", str(v))
    if not m:
        return None
    x = float(m.group(1).replace(",", ""))
    return x * {"K": 1e3, "k": 1e3, "M": 1e6, "B": 1e9}.get(m.group(2) or "", 1)


def bar(n, mx, w=24):
    k = 0 if not mx or n is None else max(0, min(w, round(n / mx * w)))
    return "█" * k, "░" * (w - k)


def status_line(r: dict) -> str:
    s = r.get("status")
    if not r:
        return "[--] no result"
    if s == "needs_key":
        return f"[--] {r.get('note') or 'needs an API key'}"
    if s == "empty":
        return f"[--] {r.get('note') or 'no data found'}"
    if s == "error":
        return f"[!!] {r.get('note') or 'error'}"
    return ""


def cell(v="—", url="", lead=False):
    v = "—" if v in (None, "", "-", []) else v
    return {"v": str(v), "url": url or "", "lead": lead, "muted": str(v) == "—"}


class Ctx:
    def __init__(self, scan_id: int, params: dict | None = None):
        self.params = params or {}
        self.scan = db.get_scan(scan_id)
        self.res = db.get_results(scan_id)
        self.companies, i = [], 0
        for c in self.scan["companies"]:
            color = "#F5F5F4" if c.get("is_you") else PALETTE[i % len(PALETTE)]
            i += 0 if c.get("is_you") else 1
            self.companies.append({**c, "color": color})

    def r(self, module: str, name: str) -> dict:
        return (self.res.get(module) or {}).get(name) or {}

    def brief(self, module: str) -> str:
        text = ((self.res.get(module) or {}).get("__brief__") or {}).get("text", "")
        return "" if text.startswith(FAILED_BRIEF) else text

    def market(self, module: str) -> dict:
        return (self.res.get(module) or {}).get("__market__") or {}


def brief_panel(ctx: Ctx, module: str, title: str | None = None):
    text = ctx.brief(module)
    return {"kind": "brief", "title": title or f"{LABELS.get(module, module)} · brief",
            "html": md.markdown(text, extensions=["extra"])} if text else None


def lead_index(values, low_is_better=False):
    nums = [(num(v), i) for i, v in enumerate(values)]
    nums = [(n, i) for n, i in nums if n is not None]
    if len(nums) < 2:
        return -1
    best = min(nums) if low_is_better else max(nums)
    if sum(1 for n, _ in nums if n == best[0]) > 1:
        return -1
    return best[1]


def company_table(ctx, title, cols, fn, sub="", note=""):
    """Rows = companies. fn(company) -> list of cells (len == len(cols))."""
    rows = [{"label": c["name"], "color": c["color"], "cells": fn(c)} for c in ctx.companies]
    return {"kind": "table", "title": title, "sub": sub, "cols": cols, "rows": rows, "note": note}


def cards(ctx, title, module=None, build=None, sub=""):
    out = []
    for c in ctx.companies:
        r = ctx.r(module, c["name"]) if module else {}
        card = {"name": c["name"], "color": c["color"], "status": status_line(r) if module else "",
                "note": "", "metrics": [], "lists": [], "items": [], "links": []}
        if build:
            build(c, r, card)
        out.append(card)
    return {"kind": "cards", "title": title, "sub": sub, "cards": out}


def items_of(r, pred=lambda i: True, limit=8):
    return [i for i in (r.get("items") or []) if pred(i)][:limit]


# ---------- overview ----------
SCORE_ROWS = [
    ("aeo", "AI answers mentioning", "ai answers mentioning", False),
    ("aeo", "Avg position in AI answers", "avg position in ai answers", True),
    ("aeo", "Google top-20", "google top-20 (same prompts)", False),
    ("aeo", "Google AI Overview", "google ai overview", False),
    ("seo", "Ranking keywords", "ranking keywords", False),
    ("seo", "Est. organic visits/mo", "organic visits / mo", False),
    ("ads", "Google ads", "google ads", False),
    ("ads", "Meta active ads", "meta active ads", False),
    ("social", "linkedin: posts/wk", "linkedin posts / wk", False),
    ("social", "x: posts/wk", "x posts / wk", False),
    ("youtube", "Subscribers", "youtube subscribers", False),
    ("reddit", "Reddit threads found", "reddit threads", False),
    ("news", "Articles (12 mo)", "news articles (12 mo)", False),
    ("podcasts", "Podcast episodes", "podcast episodes", False),
    ("reviews", "Google rating", "google rating", False),
    ("hiring", "Open roles", "open roles", False),
    ("launches", "HN stories (12 mo)", "hacker news stories (12 mo)", False),
    ("github", "GitHub stars", "github stars", False),
    ("blog", "Posts / month", "blog posts / mo", False),
    ("newsletters", "Emails / week", "emails / wk", False),
    ("company_moves", "Total raised", "total raised", False),
    ("website", "Named customers", "named customers", False),
    ("website", "Pricing", "pricing model", None),
]


def scorecard(ctx):
    rows = []
    for module, metric, label, low in SCORE_ROWS:
        vals = [(ctx.r(module, c["name"]).get("metrics") or {}).get(metric) for c in ctx.companies]
        if all(v in (None, "", "-") for v in vals):
            continue
        li = -1 if low is None else lead_index(vals, low)
        rows.append({"label": label, "color": "", "cells": [cell(v, lead=(i == li)) for i, v in enumerate(vals)]})
    return {"kind": "table", "title": "scorecard", "sub": "▲ = leader on that row",
            "cols": [c["name"] for c in ctx.companies], "rows": rows, "colored_cols": True,
            "col_colors": [c["color"] for c in ctx.companies]}


def diff_feed(ctx):
    scan = ctx.scan
    names = sorted(c["name"] for c in ctx.companies)
    prev = next((s for s in db.list_scans() if s["id"] < scan["id"]
                 and sorted(c["name"] for c in s["companies"]) == names), None)
    if not prev:
        return {"kind": "feed", "title": "$ rivalscope diff --since last-scan",
                "sub": "first scan of this set: re-run it later to see what changed", "lines": []}
    old = db.get_results(prev["id"])
    lines = []
    colors = {c["name"]: c["color"] for c in ctx.companies}
    for module, label in LABELS.items():
        for name in names:
            a = ((old.get(module) or {}).get(name) or {}).get("metrics") or {}
            b = ctx.r(module, name).get("metrics") or {}
            for k, v in b.items():
                if k in a and str(a[k]) != str(v):
                    lines.append({"tag": label.lower(), "who": name, "color": colors[name], "text": f"{k}: {a[k]} → {v}"})
            if module == "news":
                seen = {i.get("title") for i in ((old.get(module) or {}).get(name) or {}).get("items", [])}
                for i in ctx.r(module, name).get("items", [])[:20]:
                    if i.get("title") not in seen:
                        lines.append({"tag": "new article", "who": name, "color": colors[name], "text": i["title"]})
    return {"kind": "feed", "title": "$ rivalscope diff --since last-scan",
            "sub": f"vs scan #{prev['id']}", "lines": lines[:40]}


def overview(ctx):
    P = []
    exec_text = ctx.brief("executive")
    if exec_text:
        P.append({"kind": "brief", "title": "executive brief", "html": md.markdown(exec_text, extensions=["extra"]), "accent": True})

    aeo_rows = []
    for c in ctx.companies:
        m = ctx.r("aeo", c["name"]).get("metrics") or {}
        hit = m.get("AI answers mentioning")
        if hit:
            h, n = (hit.split("/") + ["1"])[:2]
            b, rest = bar(num(h), num(n))
            aeo_rows.append({"name": c["name"], "color": c["color"], "bar": b, "rest": rest,
                             "label": f"{hit}  avg #{m.get('Avg position in AI answers', '-')}"})
    roles = {c["name"]: num((ctx.r("hiring", c["name"]).get("metrics") or {}).get("Open roles")) for c in ctx.companies}
    mx = max([v for v in roles.values() if v] or [0])
    money_rows = []
    for c in ctx.companies:
        b, rest = bar(roles[c["name"]], mx, 20)
        raised = (ctx.r("company_moves", c["name"]).get("metrics") or {}).get("Total raised", "")
        money_rows.append({"name": c["name"], "color": c["color"], "bar": b, "rest": rest,
                           "label": f"{int(roles[c['name']]) if roles[c['name']] else '—':>3}  {str(raised)[:22]}"})
    P.append({"kind": "grid", "panels": [
        {"kind": "bars", "title": "ai_share_of_voice", "sub": "buyer prompts answered", "rows": aeo_rows},
        {"kind": "bars", "title": "hiring_and_funding", "sub": "open roles · raised", "rows": money_rows},
    ]})
    P.append(scorecard(ctx))
    P.append(diff_feed(ctx))
    return P


# ---------- ai + search ----------
def ai(ctx):
    P = [p for p in (brief_panel(ctx, "aeo"), brief_panel(ctx, "seo")) if p]
    mk = ctx.market("aeo")
    prompts = (mk.get("details") or {}).get("Prompts tested") or []
    P.append({"kind": "cmd", "text": "rivalscope ai-answers --engine claude-web"})
    if prompts:
        def ranks(source, fmt):
            rows = []
            for i, p in enumerate(prompts):
                cells = []
                for c in ctx.companies:
                    its = [x for x in ctx.r("aeo", c["name"]).get("items", []) if x.get("source") == source]
                    s = its[i]["snippet"] if i < len(its) else ""
                    cells.append(fmt(s))
                rows.append({"label": f'"{p}"', "color": "", "cells": cells})
            return rows

        def ai_fmt(s):
            m = re.search(r"#(\d+)", s)
            return cell(f"#{m.group(1)}", lead=m.group(1) == "1") if m else cell("·")

        def g_fmt(s):
            m = re.search(r"Organic #(\d+)", s)
            v = (f"#{m.group(1)}" if m else "·") + (" ✦" if "AI Overview" in s else "")
            return cell(v, lead=bool(m and m.group(1) == "1"))

        cols = [c["name"] for c in ctx.companies]
        colors = [c["color"] for c in ctx.companies]
        P.append({"kind": "table", "title": "who the ai names, prompt by prompt", "sub": "rank among tracked brands · · = not named",
                  "cols": cols, "col_colors": colors, "colored_cols": True, "rows": ranks("AI answer", ai_fmt), "wide_label": True,
                  "note": "most cited by the ai: " + " ".join((mk.get("details") or {}).get("Most-cited sources in AI answers", [])[:8])})
        if any(x.get("source") == "Google" for c in ctx.companies for x in ctx.r("aeo", c["name"]).get("items", [])):
            P.append({"kind": "cmd", "text": "rivalscope google --same-prompts"})
            P.append({"kind": "table", "title": "google organic rank for the same prompts", "sub": "✦ = named in the AI Overview",
                      "cols": cols, "col_colors": colors, "colored_cols": True, "rows": ranks("Google", g_fmt), "wide_label": True})
    else:
        P.append({"kind": "feed", "title": "ai answers", "sub": status_line(ctx.r("aeo", ctx.companies[0]["name"])), "lines": []})

    P.append({"kind": "cmd", "text": "rivalscope keywords --top 10"})

    def kw(c, r, card):
        card["metrics"] = list((r.get("metrics") or {}).items())
        card["items"] = items_of(r, limit=10)
        inferred = (ctx.r("website", c["name"]).get("analysis") or {}).get("target_keywords") or []
        if inferred and not card["items"]:
            card["lists"].append(("targets (inferred from site copy)", inferred))
        card["note"] = r.get("note", "") if r.get("status") == "ok" else ""
    P.append(cards(ctx, "keywords they rank for", "seo", kw))
    return P


# ---------- social ----------
def social(ctx):
    P = [p for p in (brief_panel(ctx, "social"), brief_panel(ctx, "youtube"), brief_panel(ctx, "reddit")) if p]
    for plat, label in SOCIAL_PLATFORMS:
        profiles = {c["name"]: (ctx.r("website", c["name"]).get("socials") or {}).get(plat) for c in ctx.companies}
        if not any(profiles.values()):
            continue

        def row(c, plat=plat, profiles=profiles):
            url = profiles[c["name"]]
            if not url:
                return [cell("no profile"), cell(), cell(), cell()]
            s = ctx.r("social", c["name"])
            pl = (s.get("platforms") or {}).get(plat) or {}
            handle = url.rstrip("/").split("/")[-1]
            if s.get("status") == "needs_key":
                return [cell(handle, url), cell("needs APIFY_TOKEN"), cell(), cell()]
            if pl.get("error") == "no posts returned":
                return [cell(handle, url), cell("no recent posts found"), cell(), cell()]
            if pl.get("error"):
                return [cell(handle, url), cell("[!!] " + pl["error"][:40]), cell(), cell()]
            post = (pl.get("posts") or [{}])[0]
            return [cell(handle, url), cell(pl.get("posts_per_week")), cell(pl.get("avg_engagement")),
                    cell((post.get("text") or "")[:80] or "—", post.get("url", ""))]
        P.append({"kind": "cmd", "text": f"rivalscope social --platform {plat} --window 30d"})
        tbl = company_table(ctx, label, ["profile", "posts / wk", "avg engagement", "latest post"], row)
        cols = tbl["rows"]
        for i in (1, 2):
            li = lead_index([r["cells"][i]["v"] for r in cols])
            if li >= 0:
                cols[li]["cells"][i]["lead"] = True
        P.append(tbl)

    P.append({"kind": "cmd", "text": "rivalscope social --platform youtube"})

    def yt(c):
        r = ctx.r("youtube", c["name"])
        if r.get("status") != "ok":
            return [cell(status_line(r)[:60]), cell(), cell(), cell(), cell()]
        m = r.get("metrics") or {}
        own = [i for i in r.get("items", []) if i.get("source") == "Own channel"]
        return [cell(m.get("Subscribers")), cell(m.get("Avg views (last 10)")), cell(m.get("Uploads / month")),
                cell(m.get("Creator videos (6 mo)")), cell(own[0]["title"][:70] if own else "—", own[0]["url"] if own else "")]
    P.append(company_table(ctx, "youtube", ["subscribers", "avg views", "uploads / mo", "creator videos (6 mo)", "latest upload"], yt))

    P.append({"kind": "cmd", "text": "rivalscope social --platform reddit --window 12mo"})

    def rd(c):
        r = ctx.r("reddit", c["name"])
        if r.get("status") != "ok":
            return [cell(status_line(r)[:60]), cell(), cell(), cell()]
        m = r.get("metrics") or {}
        top = (r.get("items") or [{}])[0]
        return [cell(m.get("Reddit threads found")), cell(m.get("Top subreddit")), cell(m.get("Sentiment")),
                cell((top.get("title") or "—")[:80], top.get("url", ""))]
    P.append(company_table(ctx, "reddit", ["threads", "top subreddit", "sentiment", "top thread"], rd))

    def themes(c, r, card):
        d = r.get("details") or {}
        if d.get("Themes"):
            card["lists"].append(("talks about", d["Themes"]))
        if d.get("Post types"):
            card["lists"].append(("kinds of posts", d["Post types"]))
        if not card["lists"] and not card["status"]:
            card["status"] = "[--] no posts to classify yet"
    P.append({"kind": "cmd", "text": "rivalscope social --themes"})
    P.append(cards(ctx, "what they post about", "social", themes))
    return P


# ---------- ads ----------
def ads(ctx):
    P = [p for p in (brief_panel(ctx, "ads"),) if p]

    def summary(c):
        r = ctx.r("ads", c["name"])
        m = r.get("metrics") or {}
        d = r.get("details") or {}
        fmts = ", ".join(x.split(":")[0] for x in (d.get("Google formats") or []) + (d.get("Meta formats") or []))
        links = {l["label"]: l["url"] for l in r.get("links", [])}
        return [cell(m.get("Google ads")), cell(m.get("Meta active ads")), cell(fmts[:40] or "—"),
                cell("open library", links.get("LinkedIn Ad Library", "")),
                cell("open library", links.get("TikTok Ad Library (EU ads)", ""))]
    tbl = company_table(ctx, "where they advertise", ["google", "meta", "formats", "linkedin", "tiktok"], summary,
                        note="spend and reach aren't public for commercial ads · linkedin & tiktok libraries open in a new tab")
    for i in (0, 1):
        li = lead_index([r["cells"][i]["v"] for r in tbl["rows"]])
        if li >= 0:
            tbl["rows"][li]["cells"][i]["lead"] = True
    P.append(tbl)

    for plat, label in (("google", "google ads (search, display, youtube)"), ("meta", "meta ads (facebook, instagram)")):
        P.append({"kind": "cmd", "text": f"rivalscope ads --platform {plat} --active"})

        def build(c, r, card, plat=plat):
            its = items_of(r, lambda i: i.get("platform") == plat or i.get("source", "").lower().startswith(plat), 8)
            card["items"] = its
            if r.get("status") == "ok" and not its:
                card["status"] = "[--] no active ads found"
            err = (r.get("details") or {}).get(f"{plat.title()} error")
            if err:
                card["status"] = "[!!] " + err[:120]
        P.append(cards(ctx, label, "ads", build))
    return P


# ---------- website ----------
def website(ctx):
    P = [p for p in (brief_panel(ctx, "website"),) if p]

    def pos(c):
        d = ctx.r("website", c["name"]).get("details") or {}
        return [cell(d.get("Headline")), cell(d.get("Positioning")), cell(d.get("Target customer"))]
    P.append({"kind": "cmd", "text": "rivalscope website --positioning"})
    P.append(company_table(ctx, "how they position themselves", ["headline", "positioning", "for"], pos))

    def listing(key, title):
        def build(c, r, card):
            v = (r.get("details") or {}).get(key)
            if v:
                card["lists"].append((title, v if isinstance(v, list) else [v]))
            elif not card["status"]:
                card["status"] = "[--] not found on site"
        return build
    P.append({"kind": "cmd", "text": "rivalscope website --pricing --customers"})
    P.append({"kind": "grid", "panels": [
        cards(ctx, "pricing", "website", listing("Pricing", "plans")),
        cards(ctx, "clients they name", "website", listing("Named customers", "customers")),
    ]})
    P.append({"kind": "cmd", "text": "rivalscope website --value-props --keywords"})
    P.append({"kind": "grid", "panels": [
        cards(ctx, "value props & ctas", "website", lambda c, r, card: [
            card["lists"].append(("value props", (r.get("details") or {}).get("Value props") or [])),
            card["lists"].append(("calls to action", (r.get("details") or {}).get("CTAs") or []))]),
        cards(ctx, "keywords the copy targets", "website", listing("Target keywords (inferred)", "keywords")),
    ]})

    def pages(c, r, card):
        card["links"] = r.get("links") or []
        card["lists"].append(("social profiles", (r.get("details") or {}).get("Social profiles") or []))
    P.append(cards(ctx, "pages crawled", "website", pages))
    return P


# ---------- pr + media ----------
def pr(ctx):
    P = [p for p in (brief_panel(ctx, "news"), brief_panel(ctx, "podcasts"), brief_panel(ctx, "company_moves")) if p]

    def money(c):
        r = ctx.r("company_moves", c["name"])
        if r.get("status") not in ("ok",):
            return [cell(status_line(r)[:50]), cell(), cell(), cell()]
        m, d = r.get("metrics") or {}, r.get("details") or {}
        inv = d.get("Last round investors") or []
        return [cell(m.get("Total raised")), cell(str(m.get("Last round", ""))[:60]),
                cell(", ".join(inv)[:60] or "—"), cell(m.get("SEC Form D filings"))]
    P.append({"kind": "cmd", "text": "rivalscope pr --fundraising"})
    P.append(company_table(ctx, "fundraise rounds", ["total raised", "last round", "investors", "sec form d"], money))

    P.append({"kind": "cmd", "text": "rivalscope pr --articles --window 12mo"})

    def news(c, r, card):
        card["metrics"] = list((r.get("metrics") or {}).items())
        card["items"] = items_of(r, limit=8)
    P.append(cards(ctx, "media articles", "news", news))

    P.append({"kind": "cmd", "text": "rivalscope pr --podcasts --creators"})

    def pods(c, r, card):
        card["metrics"] = list((r.get("metrics") or {}).items())
        card["items"] = items_of(r, limit=6)

    def creators(c, r, card):
        card["items"] = items_of(r, lambda i: str(i.get("source", "")).startswith("Creator:"), 8)
        if r.get("status") == "ok" and not card["items"]:
            card["status"] = "[--] no creator videos in the last 6 months"
    P.append({"kind": "grid", "panels": [
        cards(ctx, "podcast appearances", "podcasts", pods),
        cards(ctx, "influencers & creators (youtube)", "youtube", creators),
    ]})
    return P


# ---------- reviews ----------
def reviews(ctx):
    P = [p for p in (brief_panel(ctx, "reviews"),) if p]

    def build(c, r, card):
        card["metrics"] = list((r.get("metrics") or {}).items())
        card["items"] = items_of(r, limit=10)
        card["links"] = r.get("links") or []
        card["note"] = r.get("note", "")
    P.append({"kind": "cmd", "text": "rivalscope reviews --sources google,trustpilot,g2"})
    P.append(cards(ctx, "reviews", "reviews", build))
    return P


# ---------- hiring + company ----------
def hiring(ctx):
    P = [p for p in (brief_panel(ctx, "hiring"), brief_panel(ctx, "company_moves")) if p]

    def roles(c):
        r = ctx.r("hiring", c["name"])
        if r.get("status") != "ok":
            return [cell(status_line(r)[:60]), cell(), cell(), cell()]
        m, d = r.get("metrics") or {}, r.get("details") or {}
        return [cell(m.get("Open roles")), cell(m.get("Top teams")),
                cell(", ".join((d.get("Top locations") or [])[:3])), cell(d.get("Source"))]
    P.append({"kind": "cmd", "text": "rivalscope hiring --open-roles"})
    tbl = company_table(ctx, "open roles", ["open roles", "top teams", "top locations", "source"], roles)
    li = lead_index([r["cells"][0]["v"] for r in tbl["rows"]])
    if li >= 0:
        tbl["rows"][li]["cells"][0]["lead"] = True
    P.append(tbl)

    def jobs(c, r, card):
        card["lists"].append(("roles by team", (r.get("details") or {}).get("Roles by team") or []))
        card["items"] = items_of(r, limit=8)
    P.append(cards(ctx, "latest postings", "hiring", jobs))

    P.append({"kind": "cmd", "text": "rivalscope company --moves"})

    def moves(c, r, card):
        d, m = r.get("details") or {}, r.get("metrics") or {}
        card["metrics"] = [(k, v) for k, v in m.items() if k in ("Headcount",)]
        if d.get("Founded / HQ"):
            card["metrics"].append(("Founded / HQ", d["Founded / HQ"]))
        for k in ("Leadership changes", "M&A and partnerships", "Other moves"):
            if d.get(k):
                card["lists"].append((k.lower(), d[k]))
        card["links"] = r.get("links") or []
    P.append(cards(ctx, "leadership, m&a, strategic moves", "company_moves", moves))
    return P


# ---------- today: the movement feed ----------
IMP = {"high": ("▲", "#F87171"), "medium": ("●", "#FFB020"), "low": ("·", "#57534E")}


def _ago(t):
    if not t:
        return "never"
    s = time.time() - t
    if s < 3600:
        return f"{int(s // 60)}m ago"
    if s < 86400:
        return f"{int(s // 3600)}h ago"
    return f"{int(s // 86400)}d ago"


def _day(t):
    d = datetime.fromtimestamp(t).date()
    today = datetime.now().date()
    return "today" if d == today else ("yesterday" if (today - d).days == 1 else d.strftime("%a %b %d").lower())


def timeline(ctx, evs, title, sub="", limit=300):
    colors = {c["name"]: c["color"] for c in ctx.companies}
    days, cur = [], None
    for e in evs[:limit]:
        label = _day(e["detected_at"])
        if label != cur:
            days.append({"label": label, "lines": []})
            cur = label
        mark, col = IMP.get(e["importance"], IMP["low"])
        days[-1]["lines"].append({
            "time": datetime.fromtimestamp(e["detected_at"]).strftime("%H:%M"), "mark": mark, "mcolor": col,
            "who": e["company"], "color": colors.get(e["company"], "#A8A29E"), "channel": e["channel"],
            "title": e["title"], "url": e["url"], "detail": e["detail"], "date": e["item_date"]})
    return {"kind": "timeline", "title": title, "sub": sub, "days": days}


def tracker(ctx):
    sid = ctx.scan["id"]
    t = db.get_tracking(sid)
    live = tracking.running(sid)
    runs = db.list_runs(sid, 5)
    info = {"note": (tracking.STATUS.get(sid) or {}).get("note", ""),
            "active": bool(t and t["active"]), "hour": (t or {}).get("daily_hour", 7),
            "last_daily": _ago((t or {}).get("last_daily")), "last_weekly": _ago((t or {}).get("last_weekly")),
            "running": live, "runs": runs}
    if t:
        nxt = max(0, 6.5 - (time.time() - (t["last_weekly"] or 0)) / 86400)
        info["weekly_in"] = "due" if nxt == 0 else f"in {nxt:.1f}d"
    return {"kind": "track", **info}


def today(ctx):
    sid = ctx.scan["id"]
    p = ctx.params
    days = int(p.get("days") or 7)
    company, channel = p.get("company") or None, p.get("channel") or None
    P = [tracker(ctx)]

    last = next((r for r in db.list_runs(sid, 30) if r.get("finished_at")), None)
    if last:
        tier = last["tier"]
        P.append({"kind": "brief", "accent": True,
                  "title": f"since last check · {tier} run #{last['id']} · {_ago(last['finished_at'])} · {last['n_events']} movements",
                  "html": md.markdown(last["brief"] or "_No brief._", extensions=["extra"])})
    else:
        P.append({"kind": "brief", "title": "since last check",
                  "html": md.markdown("No tracking runs yet. The first daily check saves a baseline for the new "
                                      "sources; movements show up from the run after that. Press **run daily check** "
                                      "above, or wait for the morning run.")})

    all_evs = db.get_events(sid, since=time.time() - days * 86400)
    counts = {c["name"]: sum(1 for e in all_evs if e["company"] == c["name"]) for c in ctx.companies}
    highs = {c["name"]: sum(1 for e in all_evs if e["company"] == c["name"] and e["importance"] == "high")
             for c in ctx.companies}
    mx = max(counts.values() or [0])
    rows = []
    for c in ctx.companies:
        b, rest = bar(counts[c["name"]], mx, 22)
        rows.append({"name": c["name"], "color": c["color"], "bar": b, "rest": rest,
                     "label": f"{counts[c['name']]:>3} moves · {highs[c['name']]} major"})
    chans = {}
    for e in all_evs:
        chans[e["channel"]] = chans.get(e["channel"], 0) + 1
    cmx = max(chans.values() or [0])
    crow = []
    for ch, n in sorted(chans.items(), key=lambda x: -x[1])[:10]:
        b, rest = bar(n, cmx, 22)
        crow.append({"name": ch.lower(), "color": "#A8A29E", "bar": b, "rest": rest, "label": f"{n:>3}"})
    P.append({"kind": "grid", "panels": [
        {"kind": "bars", "title": "who_moved", "sub": f"last {days} days", "rows": rows},
        {"kind": "bars", "title": "where", "sub": "movements by channel", "rows": crow},
    ]})

    P.append({"kind": "chips", "base": f"/scan/{sid}/today", "params": {"days": days, "company": company or "",
                                                                         "channel": channel or ""},
              "groups": [("company", [c["name"] for c in ctx.companies]),
                         ("channel", sorted(chans)), ("days", ["1", "7", "30", "90"])]})
    evs = [e for e in all_evs if (not company or e["company"] == company) and (not channel or e["channel"] == channel)]
    P.append({"kind": "cmd", "text": f"rivalscope watch --since {days}d"
                                     + (f" --company \"{company}\"" if company else "")
                                     + (f" --channel {channel.lower()}" if channel else "")})
    P.append(timeline(ctx, evs, "every movement", f"{len(evs)} in the last {days} days · ▲ major ● notable · minor"))
    if last and last.get("log"):
        P.append({"kind": "log", "title": f"run #{last['id']} log", "lines": last["log"]})
    return P


# ---------- launches + content ----------
def content(ctx):
    P = [p for p in (brief_panel(ctx, "launches"), brief_panel(ctx, "github"), brief_panel(ctx, "blog")) if p]

    def hn(c):
        r = ctx.r("launches", c["name"])
        if r.get("status") != "ok":
            return [cell(status_line(r)[:60]), cell(), cell(), cell(), cell()]
        m = r.get("metrics") or {}
        top = next((i for i in r.get("items", []) if i["source"].startswith("Hacker News")), None)
        return [cell(m.get("HN stories (12 mo)")), cell(m.get("Show/Launch HN")), cell(m.get("Top HN points")),
                cell(m.get("Product Hunt pages")), cell(top["title"][:70] if top else "—", top["url"] if top else "")]
    P.append({"kind": "cmd", "text": "rivalscope launches --hn --producthunt --window 12mo"})
    tbl = company_table(ctx, "launch channels", ["hn stories", "show/launch hn", "top points", "product hunt", "latest hn story"], hn,
                        note="hacker news refreshes daily · product hunt weekly")
    for i in (0, 2):
        li = lead_index([r["cells"][i]["v"] for r in tbl["rows"]])
        if li >= 0:
            tbl["rows"][li]["cells"][i]["lead"] = True
    P.append(tbl)

    def launches_card(c, r, card):
        card["items"] = items_of(r, limit=8)
        d = r.get("details") or {}
        if d.get("Biggest HN moment"):
            card["lists"].append(("biggest moment", d["Biggest HN moment"]))
        card["links"] = r.get("links") or []
    P.append(cards(ctx, "hacker news & product hunt", "launches", launches_card))

    def gh(c):
        r = ctx.r("github", c["name"])
        if r.get("status") != "ok":
            return [cell(status_line(r)[:60]), cell(), cell(), cell(), cell()]
        m = r.get("metrics") or {}
        rel = next((i for i in r.get("items", []) if i["source"].endswith("release")), None)
        link = (r.get("links") or [{}])[0].get("url", "")
        return [cell(m.get("GitHub stars"), link), cell(m.get("Public repos")), cell(m.get("Releases (90d)")),
                cell(m.get("Last push")), cell(rel["title"][:60] if rel else "—", rel["url"] if rel else "")]
    P.append({"kind": "cmd", "text": "rivalscope github --releases --new-repos"})
    tbl = company_table(ctx, "github", ["stars", "repos", "releases (90d)", "last push", "latest release"], gh)
    li = lead_index([r["cells"][0]["v"] for r in tbl["rows"]])
    if li >= 0:
        tbl["rows"][li]["cells"][0]["lead"] = True
    P.append(tbl)

    def bl(c):
        r = ctx.r("blog", c["name"])
        if r.get("status") != "ok":
            return [cell(status_line(r)[:60]), cell(), cell(), cell(), cell()]
        m = r.get("metrics") or {}
        top = (r.get("items") or [{}])[0]
        return [cell(m.get("Posts (90d)")), cell(m.get("Posts / month")), cell(m.get("Last post")),
                cell(m.get("Changelog entries")), cell((top.get("title") or "—")[:70], top.get("url", ""))]
    P.append({"kind": "cmd", "text": "rivalscope content --blog --changelog"})
    P.append(company_table(ctx, "blog & changelog", ["posts (90d)", "posts / mo", "last post", "changelog", "latest"], bl))

    def posts(c, r, card):
        card["items"] = items_of(r, limit=8)
        card["lists"].append(("read from", (r.get("details") or {}).get("Sources") or []))

    def ghc(c, r, card):
        card["items"] = items_of(r, limit=8)
        card["lists"].append(("top repos", (r.get("details") or {}).get("Top repos") or []))
    P.append({"kind": "grid", "panels": [cards(ctx, "latest posts", "blog", posts),
                                         cards(ctx, "releases & new repos", "github", ghc)]})
    return P


# ---------- competitor emails ----------
def email(ctx):
    P = [p for p in (brief_panel(ctx, "newsletters"),) if p]
    rs = [ctx.r("newsletters", c["name"]) for c in ctx.companies]
    if not any(rs) or all(r.get("status") == "needs_key" for r in rs if r):
        P.append({"kind": "brief", "title": "set up competitor email tracking", "html": md.markdown(
            "Track every newsletter, launch email and promo your competitors send:\n\n"
            "1. Create a fresh inbox just for this (a new Gmail works).\n"
            "2. Turn on 2-step verification, then create an **app password** at myaccount.google.com/apppasswords.\n"
            "3. Add to `.env`: `NEWSLETTER_EMAIL=...` and `NEWSLETTER_APP_PASSWORD=...` (and `NEWSLETTER_IMAP_HOST` "
            "if it isn't Gmail), then restart the app.\n"
            "4. Sign that address up on each competitor's site: newsletter, product updates, and a free trial or "
            "waitlist so you also get their onboarding emails.\n\n"
            "Emails are matched to a competitor by sender domain and checked every day.")})

    def row(c):
        r = ctx.r("newsletters", c["name"])
        if r.get("status") != "ok":
            return [cell(status_line(r)[:70]), cell(), cell(), cell()]
        m = r.get("metrics") or {}
        top = (r.get("items") or [{}])[0]
        return [cell(next((v for k, v in m.items() if k.startswith("Emails (")), None)), cell(m.get("Emails / week")),
                cell(m.get("Last email")), cell((top.get("title") or "—")[:80])]
    P.append({"kind": "cmd", "text": "rivalscope emails --inbox newsletter --window 120d"})
    tbl = company_table(ctx, "what lands in their subscribers' inbox", ["emails", "per week", "last email", "latest subject"], row)
    li = lead_index([r["cells"][1]["v"] for r in tbl["rows"]])
    if li >= 0:
        tbl["rows"][li]["cells"][1]["lead"] = True
    P.append(tbl)

    def build(c, r, card):
        card["items"] = items_of(r, limit=10)
        card["lists"].append(("sent from", (r.get("details") or {}).get("Senders") or []))
        card["links"] = r.get("links") or []
    P.append(cards(ctx, "latest emails", "newsletters", build))
    return P


def _with_changes(fn):
    """Website page: put tracked page changes on top."""
    def wrapped(ctx):
        P = fn(ctx)
        evs = [e for e in db.get_events(ctx.scan["id"], since=time.time() - 90 * 86400)
               if e["module"] in ("pages", "website")]
        top = [{"kind": "cmd", "text": "rivalscope website --changes --since 90d"},
               timeline(ctx, evs, "website & pricing changes",
                        "homepage, pricing, customers and changelog pages, checked daily" if evs else
                        "nothing changed yet · pages are checked daily and compared with the last snapshot")]

        def watched(c, r, card):
            snaps = r.get("snapshots") or {}
            card["links"] = [{"label": k, "url": v["url"]} for k, v in snaps.items()]
            if snaps:
                card["note"] = f"{len(snaps)} pages watched"
        top.append(cards(ctx, "pages being watched", "pages", watched))
        briefs = [p for p in P if p.get("kind") == "brief"]
        return briefs + top + [p for p in P if p.get("kind") != "brief"]
    return wrapped


def _with_recent(fn):
    """Overview: the latest major movements right under the executive brief."""
    def wrapped(ctx):
        P = fn(ctx)
        evs = [e for e in db.get_events(ctx.scan["id"], since=time.time() - 7 * 86400) if e["importance"] != "low"]
        if evs:
            P.insert(1 if P and P[0].get("kind") == "brief" else 0,
                     timeline(ctx, evs, "latest major movements", f"last 7 days · full feed on [1] today", limit=10))
        return P
    return wrapped


BUILDERS = {"today": today, "overview": _with_recent(overview), "ai": ai, "social": social, "ads": ads,
            "website": _with_changes(website), "content": content, "email": email, "pr": pr,
            "reviews": reviews, "hiring": hiring}


def sources():
    return [(label.split(" (")[0].lower(), bool(config.key(k))) for k, label in config.KEY_LABELS.items()]
