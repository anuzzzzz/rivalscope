import json
import re

from anthropic import Anthropic

from .config import MODEL, key

_client = None


def available() -> bool:
    return bool(key("ANTHROPIC_API_KEY"))


def client() -> Anthropic:
    global _client
    if _client is None:
        _client = Anthropic(api_key=key("ANTHROPIC_API_KEY"))
    return _client


def ask(prompt: str, system: str | None = None, web: bool = False,
        max_tokens: int = 2000, max_searches: int = 5) -> dict:
    """Returns {"text": str, "citations": [url, ...]}. web=True lets Claude search the web."""
    kwargs = {
        "model": MODEL,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system
    if web:
        kwargs["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": max_searches}]

    texts, citations = [], []
    for _ in range(4):  # long web-search turns can pause; continue them
        resp = client().messages.create(**kwargs)
        for block in resp.content:
            if block.type == "text":
                texts.append(block.text)
                for c in getattr(block, "citations", None) or []:
                    url = getattr(c, "url", None)
                    if url and url not in citations:
                        citations.append(url)
        if resp.stop_reason != "pause_turn":
            break
        kwargs["messages"] = kwargs["messages"] + [{"role": "assistant", "content": resp.content}]
    return {"text": "".join(texts).strip(), "citations": citations}


def parse_json(text: str):
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    s = fenced.group(1) if fenced else text
    starts = [i for i in (s.find("{"), s.find("[")) if i != -1]
    if not starts:
        raise ValueError("No JSON found in model output")
    start = min(starts)
    end = max(s.rfind("}"), s.rfind("]"))
    return json.loads(s[start:end + 1])


def ask_json(prompt: str, **kwargs):
    out = ask(prompt + "\n\nReturn only valid JSON, no commentary.", **kwargs)
    return parse_json(out["text"]), out["citations"]
