"""Company moves: funding, leadership changes, M&A and partnerships (Claude + web search),
plus SEC Form D filings (free, US only)."""
import re

from .. import http, llm
from ..config import CONTACT_EMAIL
from .base import item, needs_key, result

PROMPT = """Research the company {name} ({url}) using web search. Focus on the last 24 months.

Return JSON:
{{
  "total_raised": "e.g. '$45M' or null if unknown / bootstrapped",
  "last_round": {{"type": "...", "amount": "...", "date": "YYYY-MM", "investors": ["..."]}} or null,
  "headcount_estimate": "e.g. '51-200' or null",
  "founded": "year or null",
  "hq": "city, country or null",
  "leadership_changes": [{{"date": "YYYY-MM", "summary": "..."}}],
  "acquisitions_partnerships": [{{"date": "YYYY-MM", "summary": "..."}}],
  "notable_moves": ["other strategic moves: new markets, big launches, layoffs, pivots"]
}}
Only include facts you found sources for."""


SUFFIXES = r"\b(inc|incorporated|llc|l\.l\.c|corp|corporation|co|company|ltd|limited|plc|lp|holdings)\b\.?"


def _norm(s: str) -> str:
    s = re.sub(r"\(cik[^)]*\)", "", s.lower())
    s = re.sub(SUFFIXES, "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def _sec_form_d(name: str) -> list:
    data = http.get(
        "https://efts.sec.gov/LATEST/search-index",
        params={"q": f'"{name}"', "forms": "D"},
        headers={"User-Agent": f"RivalScope research {CONTACT_EMAIL}"},
    ).json()
    out = []
    for hit in (data.get("hits") or {}).get("hits", [])[:10]:
        src = hit.get("_source", {})
        names = src.get("display_names") or []
        if not any(_norm(n) == _norm(name) for n in names):  # strict: avoid "Linear Technology" for "Linear"
            continue
        cik = (src.get("ciks") or [""])[0].lstrip("0")
        out.append(item(f"Form D filing: {names[0] if names else name}",
                        f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=D",
                        src.get("file_date"), "SEC EDGAR", "Private fundraise disclosed to the SEC"))
    return out


def run(company: dict, ctx: dict) -> dict:
    items, details, metrics = [], {}, {}
    try:
        items += _sec_form_d(company["name"])
    except Exception as e:
        details["SEC lookup"] = f"failed: {e}"[:150]

    if not llm.available():
        if items:
            return result("ok", metrics={"SEC Form D filings": len(items)}, items=items, details=details,
                          note="Add ANTHROPIC_API_KEY for funding rounds, leadership and M&A research.")
        return needs_key("ANTHROPIC_API_KEY")

    data, citations = llm.ask_json(PROMPT.format(name=company["name"], url=company["url"]),
                                   web=True, max_searches=4, max_tokens=2000)
    lr = data.get("last_round") or {}
    metrics = {
        "Total raised": data.get("total_raised") or "unknown",
        "Last round": " · ".join(x for x in [lr.get("type"), lr.get("amount"), lr.get("date")] if x) or "unknown",
        "Headcount": data.get("headcount_estimate") or "unknown",
    }
    details.update({
        "Founded / HQ": f"{data.get('founded') or '?'} · {data.get('hq') or '?'}",
        "Last round investors": lr.get("investors") or [],
        "Leadership changes": [f"{x.get('date', '')}: {x.get('summary', '')}" for x in data.get("leadership_changes", [])],
        "M&A and partnerships": [f"{x.get('date', '')}: {x.get('summary', '')}" for x in data.get("acquisitions_partnerships", [])],
        "Other moves": data.get("notable_moves", []),
    })
    if items:
        metrics["SEC Form D filings"] = len(items)
    links = [{"label": u.split("/")[2] if "//" in u else u, "url": u} for u in citations[:10]]
    return result("ok", metrics=metrics, items=items, details=details, links=links)
