"""RivalScope terminal UI.  Run:  uv run uvicorn web.main:app --port 8600"""
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import os

from rivalscope import db, llm, tracking
from rivalscope.http import domain_of, normalize_url
from rivalscope.modules import discovery
from rivalscope.pipeline import run_scan

from . import views

BASE = Path(__file__).parent
app = FastAPI(title="RivalScope")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.filters["when"] = lambda t: time.strftime("%b %d %Y %H:%M", time.localtime(t or 0))
db.init()
if os.getenv("RIVALSCOPE_SCHEDULER", "1") != "0":  # daily/weekly refresh of tracked scans
    tracking.start_scheduler()

# scan_id -> {"lines": [...], "frac": float, "done": bool, "started": float}
PROGRESS: dict[int, dict] = {}


def _render(request, name, **ctx):
    return templates.TemplateResponse(request, name, {"sources": views.sources(), **ctx})


def _start(scan_id, companies, query, category, you):
    PROGRESS[scan_id] = {"lines": [], "frac": 0.0, "done": False, "started": time.time()}

    def work():
        st = PROGRESS[scan_id]

        def prog(frac, msg):
            st["frac"] = frac
            st["lines"].append(msg)
        try:
            run_scan(scan_id, companies, query, category, you, progress=prog)
            db.track(scan_id)  # every scan becomes a tracked set; refreshed daily from tomorrow
        except Exception as e:  # keep the UI alive whatever happens
            st["lines"].append(f"!! scan failed: {type(e).__name__}: {e}")
        st["done"] = True
    threading.Thread(target=work, daemon=True).start()


@app.get("/")
def home():
    scans = db.list_scans()
    return RedirectResponse(f"/scan/{scans[0]['id']}" if scans else "/new", status_code=303)


@app.get("/new", response_class=HTMLResponse)
def new(request: Request):
    return _render(request, "new.html", llm_ok=llm.available())


@app.post("/discover", response_class=HTMLResponse)
def discover(request: Request, query: str = Form(...), your_url: str = Form("")):
    if not llm.available():
        return HTMLResponse('<div class="err">[!!] ANTHROPIC_API_KEY missing: add competitors manually below</div>')
    try:
        disc = discovery.discover(query, normalize_url(your_url) if your_url else "")
    except Exception as e:
        return HTMLResponse(f'<div class="err">[!!] discovery failed: {type(e).__name__}</div>')
    return templates.TemplateResponse(request, "_candidates.html",
                                      {"disc": disc, "query": query, "your_url": your_url})


@app.post("/scan")
def start_scan(query: str = Form(...), category: str = Form(""), your_url: str = Form(""),
               you_name: str = Form(""), include_you: str = Form(""), picks: list[str] = Form(default=[]),
               manual: str = Form("")):
    companies = []
    for p in picks:
        name, _, url = p.partition("||")
        url = normalize_url(url)
        companies.append({"name": name.strip(), "url": url, "domain": domain_of(url)})
    for line in manual.splitlines():  # "Name, site.com" per line
        if "," in line:
            name, url = [x.strip() for x in line.split(",", 1)]
            if name and url:
                url = normalize_url(url)
                companies.append({"name": name, "url": url, "domain": domain_of(url)})
    you = None
    if your_url and include_you:
        you = you_name or domain_of(your_url)
        companies.insert(0, {"name": you, "url": normalize_url(your_url), "domain": domain_of(your_url), "is_you": True})
    seen, uniq = set(), []
    for c in companies:
        if c["name"].lower() not in seen:
            seen.add(c["name"].lower())
            uniq.append(c)
    if not uniq:
        return RedirectResponse("/new", status_code=303)
    category = category or query
    scan_id = db.create_scan(query, category, uniq)
    _start(scan_id, uniq, query, category, you)
    return RedirectResponse(f"/scan/{scan_id}/running", status_code=303)


@app.post("/scan/{scan_id}/rerun")
def rerun(scan_id: int):
    scan = db.get_scan(scan_id)
    new_id = db.create_scan(scan["query"], scan["category"], scan["companies"])
    you = next((c["name"] for c in scan["companies"] if c.get("is_you")), None)
    _start(new_id, scan["companies"], scan["query"], scan["category"], you)
    return RedirectResponse(f"/scan/{new_id}/running", status_code=303)


@app.get("/scan/{scan_id}/running", response_class=HTMLResponse)
def running(request: Request, scan_id: int):
    scan = db.get_scan(scan_id)
    return _render(request, "running.html", scan=scan, scan_id=scan_id)


@app.get("/scan/{scan_id}/progress", response_class=HTMLResponse)
def progress(request: Request, scan_id: int):
    st = PROGRESS.get(scan_id) or {"lines": ["no live run in this server session; results so far are saved"], "frac": 1.0, "done": True, "started": time.time()}
    resp = templates.TemplateResponse(request, "_progress.html",
                                      {"st": st, "elapsed": int(time.time() - st["started"]), "pct": int(st["frac"] * 100)})
    if st["done"]:
        resp.headers["HX-Redirect"] = f"/scan/{scan_id}"
    return resp


@app.post("/scan/{scan_id}/refresh")
def refresh(scan_id: int, tier: str = Form("daily")):
    """Run a tracking check now, in the background."""
    tier = "weekly" if tier == "weekly" else "daily"
    if not db.get_tracking(scan_id):
        db.track(scan_id)
    if not tracking.running(scan_id):
        threading.Thread(target=tracking.run, args=(scan_id, tier), daemon=True).start()
        time.sleep(0.3)
    return RedirectResponse(f"/scan/{scan_id}", status_code=303)


@app.post("/scan/{scan_id}/track")
def set_tracking(scan_id: int, active: str = Form("1"), hour: int = Form(7)):
    db.track(scan_id, active=active == "1", hour=hour)
    return RedirectResponse(f"/scan/{scan_id}", status_code=303)


@app.get("/scan/{scan_id}/track-status", response_class=HTMLResponse)
def track_status(request: Request, scan_id: int):
    """Polled while a check runs; once it finishes, reload the page so the new feed shows."""
    if not tracking.running(scan_id):
        resp = HTMLResponse("")
        resp.headers["HX-Refresh"] = "true"
        return resp
    ctx = views.Ctx(scan_id)
    return _render(request, "page.html", ctx=ctx, scan=ctx.scan, scan_id=scan_id, section="today",
                   sections=views.SECTIONS, panels=[views.tracker(ctx)], live=False, last_run=None)


@app.get("/scans", response_class=HTMLResponse)
def scans(request: Request):
    return _render(request, "scans.html", scans=db.list_scans())


@app.get("/scan/{scan_id}", response_class=HTMLResponse)
@app.get("/scan/{scan_id}/{section}", response_class=HTMLResponse)
def section(request: Request, scan_id: int, section: str = "today"):
    if section not in views.BUILDERS:
        return RedirectResponse(f"/scan/{scan_id}", status_code=303)
    if not db.get_scan(scan_id):
        return RedirectResponse("/", status_code=303)
    ctx = views.Ctx(scan_id, dict(request.query_params))
    last = next((r for r in db.list_runs(scan_id, 10) if r.get("finished_at")), None)
    return _render(request, "page.html", ctx=ctx, scan=ctx.scan, scan_id=scan_id, section=section,
                   sections=views.SECTIONS, panels=views.BUILDERS[section](ctx),
                   live=scan_id in PROGRESS and not PROGRESS[scan_id]["done"],
                   last_run=last["finished_at"] if last else None)
