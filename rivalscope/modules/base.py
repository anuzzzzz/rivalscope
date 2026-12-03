"""Every collector returns the same shape so the dashboard can render any module.

status:  ok | empty | needs_key | error
metrics: short key -> value pairs for the overview table
details: free-form dict (lists / strings) shown as bullet sections
items:   list of {title, url, date, source, snippet}
links:   list of {label, url} for manual follow-up
"""


def result(status="ok", metrics=None, items=None, details=None, links=None, note="", **extra) -> dict:
    return {
        "status": status,
        "metrics": metrics or {},
        "items": items or [],
        "details": details or {},
        "links": links or [],
        "note": note,
        **extra,
    }


def needs_key(*names: str, links=None, details=None) -> dict:
    return result("needs_key", note=f"Add {' / '.join(names)} to .env to enable", links=links, details=details)


def item(title, url="", date="", source="", snippet="") -> dict:
    return {"title": title or "", "url": url or "", "date": str(date or "")[:10], "source": source or "", "snippet": snippet or ""}


def name_matches(name: str, text: str) -> bool:
    return bool(name) and name.lower() in (text or "").lower()
