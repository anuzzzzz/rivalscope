"""GitHub: stars, new repos and releases for the org linked from the company's website.
Free API (60 requests/hour without a token; add GITHUB_TOKEN for 5,000). Like YouTube, no name guessing:
a wrong org would show someone else's code."""
from datetime import datetime, timedelta, timezone

from .. import http
from ..config import key
from .base import item, result

API = "https://api.github.com"


def _get(path: str, params=None):
    headers = {"Accept": "application/vnd.github+json"}
    if key("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {key('GITHUB_TOKEN')}"
    return http.get(API + path, params=params, headers=headers).json()


def run(company: dict, ctx: dict) -> dict:
    gh = ((ctx.get("website") or {}).get("socials") or {}).get("github")
    if not gh:
        return result("empty", note="No GitHub link on their website.",
                      details={"GitHub": ["no GitHub org linked from their website"]})
    owner = gh.rstrip("/").rsplit("/", 1)[-1]
    try:
        repos = _get(f"/users/{owner}/repos", {"per_page": 100, "sort": "pushed", "type": "owner"})
    except Exception as e:
        return result("error", note=f"GitHub: {str(e)[:200]}")
    repos = [r for r in repos if not r.get("fork")]
    if not repos:
        return result("empty", note=f"github.com/{owner} has no public repos.")

    now = datetime.now(timezone.utc)
    stars = sum(r.get("stargazers_count", 0) for r in repos)
    items = []
    for r in repos:
        created = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
        if created > now - timedelta(days=120):
            items.append(item(f"New repo: {r['name']}", r["html_url"], r["created_at"], "GitHub · new repo",
                              (r.get("description") or "")[:180] + f" · ★{r.get('stargazers_count', 0)}"))
    # Releases for the most recently pushed repos (keeps us well inside the free rate limit)
    for r in repos[:6]:
        try:
            rel = _get(f"/repos/{owner}/{r['name']}/releases", {"per_page": 3})
        except Exception:
            continue
        for x in rel if isinstance(rel, list) else []:
            tag = (x.get("tag_name") or "").lower()
            if x.get("draft") or x.get("prerelease") or any(w in tag for w in ("nightly", "dogfood", "continuous", "canary", "dev")):
                continue
            items.append(item(f"{r['name']} {x.get('tag_name', '')}: {x.get('name') or ''}".strip(" :"),
                              x.get("html_url"), x.get("published_at"), "GitHub · release",
                              (x.get("body") or "").replace("\n", " ")[:200]))
    items.sort(key=lambda i: i["date"], reverse=True)
    top = sorted(repos, key=lambda r: -r.get("stargazers_count", 0))[:5]
    recent = [i for i in items if i["date"] >= (now - timedelta(days=90)).date().isoformat()]
    return result(
        "ok",
        metrics={"Public repos": len(repos), "GitHub stars": stars,
                 "Releases (90d)": sum(1 for i in recent if i["source"].endswith("release")),
                 "Last push": (repos[0].get("pushed_at") or "")[:10]},
        items=items,
        details={"Top repos": [f"{r['name']} ★{r['stargazers_count']} - {(r.get('description') or '')[:80]}" for r in top]},
        links=[{"label": "GitHub", "url": f"https://github.com/{owner}"}],
    )
