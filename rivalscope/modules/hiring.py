"""Hiring: open roles from public ATS feeds (Greenhouse, Lever, Ashby), Google Jobs as fallback."""
import re
from collections import Counter
from datetime import datetime, timezone

from .. import http
from ..config import key
from .base import item, name_matches, needs_key, result


def _greenhouse(slug):
    jobs = http.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"}).json().get("jobs", [])
    return [dict(item(j.get("title"), j.get("absolute_url"), j.get("updated_at"), (j.get("location") or {}).get("name", "")),
                 team=", ".join(d.get("name", "") for d in j.get("departments", [])) or "Other") for j in jobs]


def _lever(slug):
    data = http.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"}).json()
    out = []
    for j in data if isinstance(data, list) else []:
        cat = j.get("categories") or {}
        created = datetime.fromtimestamp(j["createdAt"] / 1000, timezone.utc).date() if j.get("createdAt") else ""
        out.append(dict(item(j.get("text"), j.get("hostedUrl"), created, cat.get("location", "")),
                        team=cat.get("team") or cat.get("department") or "Other"))
    return out


def _ashby(slug):
    jobs = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}").json().get("jobs", [])
    return [dict(item(j.get("title"), j.get("jobUrl"), j.get("publishedAt"), j.get("location", "")),
                 team=j.get("department") or j.get("team") or "Other") for j in jobs]


FETCHERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby}


def _guesses(company):
    base = {re.sub(r"[^a-z0-9]", "", company["name"].lower()), company["domain"].split(".")[0]}
    return [b for b in base if b]


def run(company: dict, ctx: dict) -> dict:
    ats = (ctx.get("website") or {}).get("ats") or {}
    attempts = [(ats["provider"], ats["slug"])] if ats else []
    attempts += [(p, s) for s in _guesses(company) for p in FETCHERS if (p, s) not in attempts]

    jobs, source = [], None
    for provider, slug in attempts:
        try:
            jobs = FETCHERS[provider](slug)
        except Exception:
            continue
        if jobs:
            source = f"{provider}:{slug}"
            break

    if not jobs and key("SERPAPI_KEY"):
        try:
            data = http.serpapi({"engine": "google_jobs", "q": f"{company['name']} jobs", "hl": "en", "gl": "us"})
            for j in data.get("jobs_results", []):
                if name_matches(company["name"], j.get("company_name", "")):
                    jobs.append(dict(item(j.get("title"), (j.get("apply_options") or [{}])[0].get("link", ""),
                                          (j.get("detected_extensions") or {}).get("posted_at", ""), j.get("location", "")),
                                     team="Other"))
            source = "google_jobs" if jobs else None
        except Exception:
            pass

    if not jobs:
        if not key("SERPAPI_KEY"):
            return needs_key("SERPAPI_KEY", details={"Note": "No public Greenhouse/Lever/Ashby board found; Google Jobs fallback needs SerpApi."})
        return result("empty", note="No open roles found on public job boards.")

    teams = Counter(j.get("team", "Other") for j in jobs)
    locations = Counter(j["source"] for j in jobs if j["source"])
    return result(
        "ok",
        metrics={"Open roles": len(jobs), "Top teams": ", ".join(f"{t} ({n})" for t, n in teams.most_common(3))},
        items=[{k: v for k, v in j.items() if k != "team"} | {"snippet": j.get("team", "")} for j in jobs[:60]],
        details={"Roles by team": [f"{t}: {n}" for t, n in teams.most_common(10)],
                 "Top locations": [f"{l}: {n}" for l, n in locations.most_common(6)],
                 "Source": source},
    )
