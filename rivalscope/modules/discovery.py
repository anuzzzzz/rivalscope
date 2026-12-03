"""Step 1: turn a keyword / product description into a short list of competitors."""
from .. import llm
from ..http import domain_of, normalize_url

PROMPT = """A user is researching their competitive landscape.
What they sell (keyword or description): "{query}"
{your_line}

Use web search to find the most relevant competitors. Prefer direct competitors (same product,
same buyer); include at most 2 indirect ones. Return up to {n} companies, best match first.
Do not include the user's own company.

JSON shape:
{{
  "category": "short category name, e.g. 'AI meeting note-takers for sales teams'",
  "you": {{"name": "user's company name or null", "url": "user's website or null"}},
  "competitors": [
    {{"name": "...", "url": "https://...", "type": "direct|indirect",
      "confidence": 0.0-1.0, "why": "one sentence on why it competes"}}
  ]
}}"""


def discover(query: str, your_url: str = "", n: int = 6) -> dict:
    your_line = f"Their website: {your_url}" if your_url else "Their website is not given."
    data, citations = llm.ask_json(
        PROMPT.format(query=query, your_line=your_line, n=n), web=True, max_searches=5, max_tokens=3000
    )
    you_domain = domain_of(your_url) if your_url else ""
    comps = []
    for c in data.get("competitors", []):
        url = normalize_url(c.get("url", ""))
        if not c.get("name") or not url or (you_domain and domain_of(url) == you_domain):
            continue
        comps.append({
            "name": c["name"].strip(),
            "url": url,
            "domain": domain_of(url),
            "type": c.get("type", "direct"),
            "confidence": c.get("confidence"),
            "why": c.get("why", ""),
        })
    you = data.get("you") or {}
    return {
        "category": data.get("category") or query,
        "you": {"name": you.get("name") or domain_of(your_url), "url": normalize_url(your_url), "domain": you_domain}
        if your_url else None,
        "competitors": comps[:n],
        "sources": citations,
    }
