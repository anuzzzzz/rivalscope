"""Runs a scan: website first (it finds social handles + job boards), then every other module in
parallel, then AI briefs. Results go to SQLite as they arrive."""
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import db, llm
from .modules import (ads, aeo, blog, company_moves, github, hiring, launches, news, newsletters, pages,
                      podcasts, reddit, reviews, seo, social, summarize, website, youtube)
from .modules.base import result

LABELS = {
    "aeo": "AI visibility & Google",
    "seo": "Search keywords",
    "ads": "Ads",
    "social": "Social activity",
    "youtube": "YouTube",
    "website": "Website",
    "reviews": "Reviews",
    "reddit": "Reddit",
    "news": "Media coverage",
    "podcasts": "Podcasts",
    "hiring": "Hiring",
    "company_moves": "Funding & company moves",
    "pages": "Website changes",
    "launches": "Launches (Hacker News, Product Hunt)",
    "github": "GitHub",
    "blog": "Blog & changelog",
    "newsletters": "Competitor emails",
}

TABS = [
    ("AI & Search", ["aeo", "seo"]),
    ("Ads", ["ads"]),
    ("Social", ["social", "youtube"]),
    ("Website", ["website"]),
    ("Reviews & Reddit", ["reviews", "reddit"]),
    ("PR & Media", ["news", "podcasts"]),
    ("Hiring & Company", ["hiring", "company_moves"]),
]

PER_COMPANY = {
    "seo": seo.run, "ads": ads.run, "social": social.run, "youtube": youtube.run, "reviews": reviews.run,
    "reddit": reddit.run, "news": news.run, "podcasts": podcasts.run, "hiring": hiring.run,
    "company_moves": company_moves.run, "pages": pages.run, "launches": launches.run, "github": github.run,
    "blog": blog.run, "newsletters": newsletters.run,
}


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:
        return result("error", note=f"{type(e).__name__}: {e}"[:300])


def run_scan(scan_id: int, companies: list, query: str, category: str, you: str | None = None,
             progress=lambda frac, msg: None):
    n_steps = len(companies) * (1 + len(PER_COMPANY)) + 1 + (len(LABELS) + 1 if llm.available() else 0)
    done = 0

    def tick(msg):
        nonlocal done
        done += 1
        progress(min(done / n_steps, 1.0), msg)

    ctxs = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_safe, website.run, c, {}): c for c in companies}
        for f in as_completed(futs):
            c = futs[f]
            r = f.result()
            ctxs[c["name"]] = {"website": r, "category": category}
            db.save_result(scan_id, c["name"], "website", r)
            tick(f"Website · {c['name']}")

        futs = {}
        for c in companies:
            for m, fn in PER_COMPANY.items():
                futs[ex.submit(_safe, fn, c, ctxs[c["name"]])] = (c["name"], m)
        futs[ex.submit(_safe, aeo.run_market, companies, query, category)] = ("__market__", "aeo")

        for f in as_completed(futs):
            name, m = futs[f]
            r = f.result()
            if m == "aeo":
                if "per_company" in r:
                    for cname, cr in r["per_company"].items():
                        db.save_result(scan_id, cname, "aeo", cr)
                    db.save_result(scan_id, "__market__", "aeo", r["market"])
                else:
                    for c in companies:
                        db.save_result(scan_id, c["name"], "aeo", r)
            else:
                db.save_result(scan_id, name, m, r)
            tick(f"{LABELS[m]} · {name if name != '__market__' else 'market'}")

    write_briefs(scan_id, category, you, tick)


def rerun_modules(scan_id: int, modules: list, progress=lambda frac, msg: None, only: list | None = None):
    """Re-collect only some modules for an existing scan (reuses its website crawl), then rewrite briefs.
    `only` limits per-company modules to those company names."""
    scan = db.get_scan(scan_id)
    res = db.get_results(scan_id)
    companies = [c for c in scan["companies"] if not only or c["name"] in only]
    you = next((c["name"] for c in companies if c.get("is_you")), None)
    ctxs = {c["name"]: {"website": (res.get("website") or {}).get(c["name"]) or {}, "category": scan["category"]}
            for c in companies}
    jobs = [(c, m) for c in companies for m in modules if m in PER_COMPANY]
    done = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_safe, PER_COMPANY[m], c, ctxs[c["name"]]): (c["name"], m) for c, m in jobs}
        if "aeo" in modules:
            futs[ex.submit(_safe, aeo.run_market, scan["companies"], scan["query"], scan["category"])] = ("__market__", "aeo")
        for f in as_completed(futs):
            name, m = futs[f]
            r = f.result()
            if m == "aeo" and "per_company" in r:
                for cname, cr in r["per_company"].items():
                    db.save_result(scan_id, cname, "aeo", cr)
                db.save_result(scan_id, "__market__", "aeo", r["market"])
            elif m != "aeo":
                db.save_result(scan_id, name, m, r)
            done += 1
            progress(done / len(futs), f"{LABELS[m]} · {name}")
    write_briefs(scan_id, scan["category"], you, lambda msg: progress(1.0, msg))


def write_briefs(scan_id: int, category: str, you: str | None, tick=lambda msg: None):
    if not llm.available():
        return
    res = db.get_results(scan_id)
    briefs = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {}
        for m, label in LABELS.items():
            if m == "pages":  # raw page snapshots; their changes are summarised in the today feed
                continue
            per = {k: v for k, v in res.get(m, {}).items() if not k.startswith("__")}
            if m == "aeo" and "__market__" in res.get("aeo", {}):
                per["(market: prompts and answers)"] = res["aeo"]["__market__"]
            if any(v.get("status") == "ok" for v in per.values()):
                futs[ex.submit(_safe_text, summarize.module_brief, label, per, category, you)] = m
            else:
                tick(f"Brief · {label} (no data)")
        for f in as_completed(futs):
            m = futs[f]
            briefs[LABELS[m]] = f.result()
            db.save_result(scan_id, "__brief__", m, {"text": briefs[LABELS[m]]})
            tick(f"Brief · {LABELS[m]}")

    db.save_result(scan_id, "__brief__", "executive",
                   {"text": _safe_text(summarize.executive_brief, briefs, category, you)})
    tick("Executive brief")


def _safe_text(fn, *args) -> str:
    try:
        return fn(*args)
    except Exception as e:
        return f"_Summary failed: {type(e).__name__}: {e}_"[:300]
