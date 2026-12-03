"""Mentions-based modules (news, Reddit, podcasts, creator videos) pick up noise when a company name is
a common word ("Linear", "Notion"). One cheap Claude call per list keeps only items about the company."""
from .. import llm


def filter_items(company: dict, ctx: dict, items: list, max_items: int = 60) -> tuple[list, int]:
    """Returns (kept_items, dropped_count). Without a Claude key, returns items unchanged."""
    if not llm.available() or not items:
        return items, 0
    analysis = ((ctx.get("website") or {}).get("analysis") or {})
    desc = analysis.get("positioning") or ctx.get("category") or ""
    batch = items[:max_items]
    lines = "\n".join(
        f"{i}. {it.get('title', '')} | {it.get('source', '')} | {(it.get('snippet') or '')[:160]}"
        for i, it in enumerate(batch)
    )
    prompt = (
        f"Company: {company['name']} ({company['domain']}). What it does: {desc}\n\n"
        "Which of these items are about THIS company (not another company with a similar name, and not the "
        "ordinary word)? Include items where the company is discussed, reviewed, compared or announced.\n\n"
        f"{lines}\n\nReturn a JSON list of the item numbers to keep."
    )
    try:
        keep, _ = llm.ask_json(prompt, max_tokens=600)
        keep = {int(k) for k in keep if str(k).strip().isdigit()}
    except Exception:
        return items, 0
    kept = [it for i, it in enumerate(batch) if i in keep]
    return kept, len(batch) - len(kept)
