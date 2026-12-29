"""Tracking: refresh a scan on a schedule and record every movement.

Tiers keep paid usage low:
- daily  : free sources (website pages, news, jobs, YouTube, podcasts, Hacker News, GitHub, blog, emails)
- weekly : everything in daily + paid/slow ones (social via Apify, ads, keywords, AI answers, Reddit,
           funding research, reviews, website analysis)

Run from the web app's scheduler, or by hand / cron:
    uv run python -m rivalscope.tracking 2 daily      # one scan, one tier
    uv run python -m rivalscope.tracking --due        # whatever is due now (for cron/launchd)
"""
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from . import db, digest, http, llm
from . import events as ev
from .modules import aeo, summarize, website
from .pipeline import LABELS, PER_COMPANY, _safe, _safe_text, briefs_to_retry, write_briefs

DAILY = ["pages", "news", "hiring", "youtube", "podcasts", "launches", "github", "blog", "newsletters"]
WEEKLY_ONLY = ["website", "social", "ads", "seo", "reddit", "company_moves", "reviews", "aeo"]

LOCK = threading.Lock()  # one run at a time: Apify and SerpApi limits are per account
STATUS: dict = {}        # scan_id -> {"running", "tier", "msg", "started"}


def modules_for(tier: str) -> list:
    return DAILY + (WEEKLY_ONLY if tier == "weekly" else [])


def running(scan_id: int) -> dict | None:
    s = STATUS.get(scan_id)
    return s if s and s.get("running") else None


def run(scan_id: int, tier: str = "daily", notify: bool = True, progress=None) -> int | None:
    """Returns the run id, or None if another run is in progress or there is no internet connection."""
    if not LOCK.acquire(blocking=False):
        return None
    STATUS[scan_id] = {"running": True, "tier": tier, "msg": "starting", "started": time.time()}
    try:
        if not http.online():  # e.g. the Mac just woke up. The check stays due, so the scheduler tries again.
            STATUS[scan_id]["note"] = "no internet connection, check not started"
            return None
        return _run(scan_id, tier, notify, progress)
    finally:
        STATUS[scan_id]["running"] = False
        LOCK.release()


def _run(scan_id: int, tier: str, notify: bool, progress) -> int:
    scan = db.get_scan(scan_id)
    res = db.get_results(scan_id)
    companies = scan["companies"]
    you = next((c["name"] for c in companies if c.get("is_you")), None)
    run_id = db.start_run(scan_id, tier)
    mods = modules_for(tier)
    log, found = [], []

    def step(msg):
        STATUS[scan_id]["msg"] = msg
        if progress:
            progress(msg)

    def handle(name: str, m: str, new: dict):
        old = (res.get(m) or {}).get(name)
        if new.get("status") == "error" and old and old.get("status") in ("ok", "empty"):
            log.append(f"{LABELS.get(m, m)} · {name}: failed, kept previous data ({(new.get('note') or '')[:140]})")
            return
        try:
            seen = _seen(scan_id, name, m, old)
            moves = ev.diff(name, m, old, new, seen)
            db.mark_seen(scan_id, name, m, seen | {ev.item_key(i) for i in new.get("items") or []})
        except Exception as e:
            moves = []
            log.append(f"{LABELS.get(m, m)} · {name}: change check failed ({e})"[:200])
        found.extend(moves)
        db.save_result(scan_id, name, m, new)
        res.setdefault(m, {})[name] = new
        base = ("needs setup" if new.get("status") == "needs_key"
                else "baseline saved" if not old else new.get("status"))
        log.append(f"{LABELS.get(m, m)} · {name}: {base}" + (f" · {len(moves)} movements" if moves else ""))

    def ctx(c, m):
        return {"website": (res.get("website") or {}).get(c["name"]) or {}, "category": scan["category"],
                "tier": tier, "previous": (res.get(m) or {}).get(c["name"])}

    with ThreadPoolExecutor(max_workers=8) as ex:
        if "website" in mods:  # first: other modules read social handles and page URLs from it
            futs = {ex.submit(_safe, website.run, c, {}): c for c in companies}
            for f in as_completed(futs):
                handle(futs[f]["name"], "website", f.result())
                step(f"Website · {futs[f]['name']}")

        futs = {ex.submit(_safe, PER_COMPANY[m], c, ctx(c, m)): (c["name"], m)
                for c in companies for m in mods if m in PER_COMPANY}
        if "aeo" in mods:
            market = (res.get("aeo") or {}).get("__market__") or {}
            prompts = (market.get("details") or {}).get("Prompts tested")
            futs[ex.submit(_safe, aeo.run_market, companies, scan["query"], scan["category"], 5, prompts)] = \
                ("__market__", "aeo")
        for f in as_completed(futs):
            name, m = futs[f]
            r = f.result()
            if m == "aeo":
                if "per_company" in r:
                    for cname, cr in r["per_company"].items():
                        handle(cname, "aeo", cr)
                    db.save_result(scan_id, "__market__", "aeo", r["market"])
                else:
                    log.append(f"AI answers: {r.get('status')} {(r.get('note') or '')[:140]}")
            else:
                handle(name, m, r)
            step(f"{LABELS.get(m, m)} · {name}")

    db.add_events(run_id, scan_id, found)
    if found:
        step("Writing today's brief")
        brief = _safe_text(summarize.movements_brief, found, scan["category"], you) if llm.available() else ""
        if brief is None:
            log.append("Today's brief: failed")
            brief = "The summary couldn't be written this time. Every movement is listed below."
    else:
        brief = "No movements since the last check."
    # Weekly checks rewrite every brief; daily ones only those that couldn't be written last time.
    retry = None if tier == "weekly" else briefs_to_retry(scan_id)
    if retry is None or retry:
        failed = write_briefs(scan_id, scan["category"], you, step, only=retry)
        if failed:
            log.append("Briefs not written, kept the last ones: " + ", ".join(failed))
    db.finish_run(run_id, len(found), brief, log)
    db.mark_ran(scan_id, tier)
    if notify:
        try:
            sent = digest.send(scan_id, run_id)
            if sent:
                log.append("Digest sent: " + ", ".join(sent))
                db.finish_run(run_id, len(found), brief, log)
        except Exception as e:
            log.append(f"Digest failed: {e}"[:200])
            db.finish_run(run_id, len(found), brief, log)
    step(f"done · {len(found)} movements")
    return run_id


def _seen(scan_id: int, company: str, module: str, old: dict | None) -> set:
    """Everything this source has returned before. Scans from before seen_items existed start from the
    movements they already reported."""
    keys = db.seen_items(scan_id, company, module) or db.event_urls(scan_id, company, module)
    return keys | {ev.item_key(i) for i in (old or {}).get("items") or []}


def due(t: dict, now: datetime | None = None) -> str | None:
    """Which tier a tracked scan needs now, if any. Runs once a day after its hour (catching up if the
    Mac was asleep), and the weekly tier when the last weekly run is 6.5+ days old."""
    now = now or datetime.now()
    if now.hour < (t.get("daily_hour") or 7):
        return None
    today_slot = now.replace(hour=t.get("daily_hour") or 7, minute=0, second=0, microsecond=0).timestamp()
    if (t.get("last_daily") or 0) >= today_slot:
        return None
    return "weekly" if time.time() - (t.get("last_weekly") or 0) > 6.5 * 86400 else "daily"


def run_due(progress=None) -> list:
    done = []
    for t in db.all_tracking():
        tier = due(t)
        if tier and not running(t["scan_id"]):
            rid = run(t["scan_id"], tier, progress=progress)
            if rid:
                done.append((t["scan_id"], tier, rid))
    return done


_scheduler_started = False


def start_scheduler(every: int = 300):
    """Background thread for the web app: checks every 5 minutes what is due."""
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True

    def loop():
        time.sleep(20)
        while True:
            try:
                run_due()
            except Exception as e:  # never kill the thread
                print(f"[rivalscope scheduler] {e}", flush=True)
            time.sleep(every)

    threading.Thread(target=loop, daemon=True, name="rivalscope-scheduler").start()


if __name__ == "__main__":
    db.init()
    if "--due" in sys.argv:
        for sid, tier, rid in run_due(progress=print):
            print(f"scan {sid}: {tier} run #{rid}")
    else:
        sid = int(sys.argv[1])
        tier = sys.argv[2] if len(sys.argv) > 2 else "daily"
        if not db.get_tracking(sid):
            db.track(sid)
        notify = "--no-digest" not in sys.argv
        rid = run(sid, tier, notify=notify, progress=lambda m: print(m, flush=True))
        if not rid:
            sys.exit((STATUS.get(sid) or {}).get("note") or "another check is already running")
        r = db.list_runs(sid, 1)[0]
        print(f"\nrun #{rid}: {r['n_events']} movements\n{r['brief']}")
