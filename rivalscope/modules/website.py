"""Website: positioning, pricing, named customers, inferred keywords, plus social handles and job board
(other modules reuse those from ctx["website"])."""
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .. import http, llm
from .base import result

SOCIAL_PATTERNS = {
    "linkedin": r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/(?:company|school|showcase)/[A-Za-z0-9_%.\-]+",
    "x": r"https?://(?:www\.)?(?:twitter|x)\.com/(?!intent|share|home|search|hashtag)[A-Za-z0-9_]{1,15}",
    "instagram": r"https?://(?:www\.)?instagram\.com/(?!p/|reel/|explore/)[A-Za-z0-9_.]+",
    "youtube": r"https?://(?:www\.)?youtube\.com/(?:@[A-Za-z0-9_.\-]+|channel/[A-Za-z0-9_\-]+|c/[A-Za-z0-9_.\-]+|user/[A-Za-z0-9_.\-]+)",
    "tiktok": r"https?://(?:www\.)?tiktok\.com/@[A-Za-z0-9_.]+",
    "facebook": r"https?://(?:www\.)?facebook\.com/(?!sharer|share|dialog|tr\b|plugins)[A-Za-z0-9_.\-]+",
    "reddit": r"https?://(?:www\.)?reddit\.com/r/[A-Za-z0-9_]+",
    "github": r"https?://(?:www\.)?github\.com/(?!features|sponsors|login|about|pricing|topics|marketplace|apps|orgs/|site|enterprise)[A-Za-z0-9_\-]+",
    "producthunt": r"https?://(?:www\.)?producthunt\.com/(?:products|posts)/[A-Za-z0-9_\-]+",
}
FEED_RE = re.compile(r"""<link[^>]+type=["']application/(?:rss|atom)\+xml["'][^>]*>""", re.I)
HREF_RE = re.compile(r"""href=["']([^"']+)["']""", re.I)


def _feeds(html: str, base: str) -> list:
    out = []
    for tag in FEED_RE.findall(html):
        m = HREF_RE.search(tag)
        if m and "comments" not in m.group(1).lower():
            out.append(urljoin(base, m.group(1)))
    return list(dict.fromkeys(out))
ATS_PATTERNS = {
    "greenhouse": r"greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([A-Za-z0-9_\-]+)",
    "lever": r"jobs\.lever\.co/([A-Za-z0-9_\-]+)",
    "ashby": r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%\-]+)",
}
ATS_IGNORE = {"embed", "js", "v1", "boards", "api"}

ANALYSIS_PROMPT = """You are analysing a company's website for a competitor report.
Company: {name} ({url})

HOMEPAGE TEXT:
{home}

PRICING PAGE TEXT:
{pricing}

CUSTOMERS PAGE TEXT:
{customers}

IMAGE ALT TEXTS (often customer logos):
{alts}

Return JSON:
{{
  "headline": "their main homepage claim, verbatim if short",
  "positioning": "one sentence: what they sell, to whom",
  "target_customer": "...",
  "value_props": ["3-5 short items"],
  "products": ["product or feature names"],
  "pricing_model": "free / freemium / per seat / usage / contact sales / unknown",
  "pricing_tiers": [{{"name": "...", "price": "..."}}],
  "named_customers": ["company names they claim as customers"],
  "target_keywords": ["8-12 search keywords this site is clearly trying to rank for"],
  "ctas": ["main calls to action, e.g. 'Book a demo'"]
}}"""


def _fetch(url: str) -> tuple[str, str]:
    r = http.get(url)
    return r.text, str(r.url)


def _clean(html: str, limit: int) -> tuple[str, list, list]:
    soup = BeautifulSoup(html, "html.parser")
    alts = [img.get("alt", "").strip() for img in soup.find_all("img")]
    alts = [a for a in alts if a and len(a) < 60]
    links = [(a.get_text(" ", strip=True), a["href"]) for a in soup.find_all("a", href=True)]
    for t in soup(["script", "style", "noscript", "svg"]):
        t.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    return text[:limit], links, alts


def _find_link(links, base, words):
    for text, href in links:
        target = f"{text} {href}".lower()
        if any(w in target for w in words):
            full = urljoin(base, href)
            if full.startswith("http"):
                return full
    return None


def _find_index(links, base, sections):
    """The index page of a section (/blog, not /blog/some-post): shortest same-site path containing it."""
    from urllib.parse import urlparse
    host = urlparse(base).netloc.removeprefix("www.")
    best = None
    for _, href in links:
        full = urljoin(base, href).split("#")[0].split("?")[0]
        p = urlparse(full)
        if not full.startswith("http") or p.netloc.removeprefix("www.").split(".", 1)[-1] not in (host, host.split(".", 1)[-1]):
            continue
        parts = [s for s in p.path.lower().split("/") if s]
        for i, seg in enumerate(parts):
            if seg in sections:
                cand = f"{p.scheme}://{p.netloc}/" + "/".join(parts[: i + 1])
                if best is None or len(cand) < len(best):
                    best = cand
        if p.netloc.split(".")[0] in sections:  # blog.example.com
            cand = f"{p.scheme}://{p.netloc}"
            if best is None or len(cand) < len(best):
                best = cand
    return best


def _socials(html: str) -> dict:
    found = {}
    for platform, pat in SOCIAL_PATTERNS.items():
        m = re.search(pat, html, re.I)
        if m:
            found[platform] = m.group(0).rstrip("/")
    return found


def _ats(html: str) -> dict:
    for name, pat in ATS_PATTERNS.items():
        for slug in re.findall(pat, html, re.I):
            if slug.lower() not in ATS_IGNORE:
                return {"provider": name, "slug": slug}
    return {}


def run(company: dict, ctx: dict) -> dict:
    url = company["url"]
    try:
        html, final = _fetch(url)
    except Exception as e:
        return result("error", note=f"Could not load homepage: {e}"[:300])

    home_text, links, alts = _clean(html, 6000)
    socials = _socials(html)
    ats = _ats(html)
    pages = {"home": final}

    def grab(words, limit):
        link = _find_link(links, final, words)
        if not link:
            return "", None
        try:
            h, f = _fetch(link)
            nonlocal socials, ats
            socials = {**_socials(h), **socials}
            ats = ats or _ats(h)
            text, _, more_alts = _clean(h, limit)
            alts.extend(more_alts)
            return text, f
        except Exception:
            return "", link

    pricing_text, pages["pricing"] = grab(["pricing", "plans"], 3500)
    customers_text, pages["customers"] = grab(["customers", "case-stud", "case stud", "success stor"], 2500)
    _, pages["careers"] = grab(["careers", "jobs", "join us", "we're hiring"], 500)
    # Not fetched here; the blog and pages modules read these on their own schedule.
    pages["blog"] = _find_index(links, final, ["blog", "news", "insights", "posts", "articles", "resources"])
    pages["changelog"] = _find_index(links, final, ["changelog", "release-notes", "releases", "whats-new", "updates"])
    feeds = _feeds(html, final)

    details = {"Pages found": [f"{k}: {v}" for k, v in pages.items() if v]}
    analysis = {}
    if llm.available():
        try:
            analysis, _ = llm.ask_json(
                ANALYSIS_PROMPT.format(
                    name=company["name"], url=url, home=home_text,
                    pricing=pricing_text or "(no pricing page found)",
                    customers=customers_text or "(no customers page found)",
                    alts=", ".join(dict.fromkeys(alts))[:1500],
                ),
                max_tokens=1800,
            )
        except Exception as e:
            details["Analysis error"] = str(e)[:200]

    if analysis:
        details.update({
            "Headline": analysis.get("headline", ""),
            "Positioning": analysis.get("positioning", ""),
            "Target customer": analysis.get("target_customer", ""),
            "Value props": analysis.get("value_props", []),
            "Products": analysis.get("products", []),
            "Pricing": [f"{t.get('name')}: {t.get('price')}" for t in analysis.get("pricing_tiers", [])]
            or [analysis.get("pricing_model", "unknown")],
            "Named customers": analysis.get("named_customers", []),
            "Target keywords (inferred)": analysis.get("target_keywords", []),
            "CTAs": analysis.get("ctas", []),
        })
    details["Social profiles"] = [f"{k}: {v}" for k, v in socials.items()]

    metrics = {
        "Pricing": analysis.get("pricing_model", "public" if pricing_text else "not found") if analysis
        else ("public page" if pricing_text else "not found"),
        "Named customers": len(analysis.get("named_customers", [])) if analysis else "-",
        "Social profiles": len(socials),
    }
    return result(
        "ok", metrics=metrics, details=details,
        links=[{"label": k, "url": v} for k, v in pages.items() if v],
        socials=socials, ats=ats, analysis=analysis, feeds=feeds,
        page_urls={k: v for k, v in pages.items() if v},
    )
