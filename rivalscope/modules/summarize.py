"""LLM briefs: one comparison per module, plus an executive brief across modules."""
import json

from .. import llm

MODULE_PROMPT = """You are a sharp competitive-intelligence analyst. Module: {label}.
Category: {category}. {you_line}

Collected data per company (JSON, may be partial):
{data}

Write 3-6 markdown bullets comparing the companies on this module: who is most active, what they
focus on (themes, messages, angles), notable recent moves, and where someone is weak. Use the numbers.
If a company has no data, say so in one short phrase instead of guessing. No preamble."""

EXEC_PROMPT = """You are a sharp competitive-intelligence analyst. Category: {category}. {you_line}

Module briefs:
{briefs}

Write an executive brief in markdown:
**Biggest moves** (3 bullets), **Who is winning where** (one bullet per channel that has data),
**Opportunities{for_you}** (3 bullets, concrete). Keep it under 220 words."""


MOVES_PROMPT = """You brief a {audience} every morning on what their competitors did since the last check.
Category: {category}. {you_line}

Movements detected ({n}), most important first:
{moves}

Write markdown, under 160 words:
**What matters today**: 2-4 bullets on the moves that change something for a marketer (pricing, positioning,
launches, funding, new ad pushes, AI-answer visibility shifts). Name the company and be specific.
**Watch**: one line on a pattern across companies, if there is one.
**Do**: 1-2 concrete actions{for_you}.
Skip routine noise (single job posts, minor stat changes) unless it forms a pattern. No preamble."""


def movements_brief(events: list, category: str, you: str | None) -> str:
    rank = {"high": 0, "medium": 1, "low": 2}
    events = sorted(events, key=lambda e: rank.get(e.get("importance"), 3))
    moves = "\n".join(f"- [{e['importance']}] {e['company']} · {e['channel']}: {e['title']}" for e in events[:80])
    you_line = f"The user's own company is {you}." if you else ""
    return llm.ask(MOVES_PROMPT.format(audience="marketing / GTM team", category=category, you_line=you_line,
                                       n=len(events), moves=moves, for_you=f" for {you}" if you else ""),
                   max_tokens=600)["text"]


def _compact(r: dict) -> dict:
    return {
        "status": r.get("status"),
        "metrics": r.get("metrics"),
        "details": {k: (v[:12] if isinstance(v, list) else v) for k, v in (r.get("details") or {}).items()},
        "items": [{k: i.get(k) for k in ("title", "date", "source", "snippet")} for i in (r.get("items") or [])[:15]],
        "note": r.get("note"),
    }


def module_brief(label: str, per_company: dict, category: str, you: str | None) -> str:
    data = json.dumps({n: _compact(r) for n, r in per_company.items()}, default=str)[:14000]
    you_line = f"The user's own company is {you}." if you else ""
    return llm.ask(MODULE_PROMPT.format(label=label, category=category, you_line=you_line, data=data),
                   max_tokens=700)["text"]


def executive_brief(briefs: dict, category: str, you: str | None) -> str:
    text = "\n\n".join(f"## {k}\n{v}" for k, v in briefs.items() if v)
    you_line = f"The user's own company is {you}." if you else ""
    return llm.ask(EXEC_PROMPT.format(category=category, you_line=you_line, briefs=text[:16000],
                                      for_you=f" for {you}" if you else ""), max_tokens=700)["text"]
