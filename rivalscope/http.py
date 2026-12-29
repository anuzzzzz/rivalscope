import os
import re
import threading
from urllib.parse import urlparse

import httpx

from .config import key

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)


# Many sources catch their own request errors, so a source that couldn't be reached can look like a source
# with nothing on it. Each thread keeps a list of its failed requests; pipeline._safe reads it to tell the
# two apart. A 404 is an answer ("no such page"), so it isn't counted.
_watch = threading.local()
SECRET_RE = re.compile(r"((?:api_key|token|key)=)[^&\s'\"]+", re.I)


def watch():
    """Start counting failed requests on this thread."""
    _watch.failed = []


def failures() -> list:
    return getattr(_watch, "failed", [])


def redact(text) -> str:
    """Request errors quote the full URL, API key included. Never store or show that."""
    return SECRET_RE.sub(r"\1***", str(text))


def _failed(reason):
    if hasattr(_watch, "failed"):
        _watch.failed.append(redact(reason)[:200])


def _send(method: str, url: str, **kw) -> httpx.Response:
    try:
        r = httpx.request(method, url, **kw)
    except httpx.TransportError as e:  # no network, DNS failure, timeout
        _failed(f"{type(e).__name__}: {e}")
        raise
    try:
        return r.raise_for_status()
    except httpx.HTTPStatusError as e:
        if r.status_code == 429 or r.status_code >= 500:
            _failed(f"HTTP {r.status_code} from {r.url.host}")
        raise httpx.HTTPStatusError(redact(e), request=e.request, response=e.response) from None


def online() -> bool:
    """Is there a working connection? Asks a few unrelated hosts, so one of them being down doesn't matter."""
    for url in ("https://api.anthropic.com", "https://hn.algolia.com", "https://www.google.com"):
        try:
            httpx.head(url, timeout=6)
            return True
        except httpx.TransportError:
            continue
    return False


def get(url, params=None, headers=None, timeout=20) -> httpx.Response:
    h = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
    h.update(headers or {})
    return _send("GET", url, params=params, headers=h, timeout=timeout, follow_redirects=True)


def post(url, json=None, params=None, headers=None, auth=None, timeout=60) -> httpx.Response:
    return _send("POST", url, json=json, params=params, headers=headers, auth=auth, timeout=timeout)


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def domain_of(url: str) -> str:
    netloc = urlparse(normalize_url(url)).netloc.lower()
    return netloc[4:] if netloc.startswith("www.") else netloc


def serpapi(params: dict) -> dict:
    p = dict(params)
    p["api_key"] = key("SERPAPI_KEY")
    return get("https://serpapi.com/search.json", params=p, timeout=60).json()


# Apify's free plan allows 5 concurrent actor runs; a scan launches ~12 at once, so queue them.
APIFY_SLOTS = threading.Semaphore(int(os.getenv("APIFY_MAX_CONCURRENT", "4")))


def apify(actor: str, payload: dict, timeout: int = 180) -> list:
    """Run an Apify actor synchronously and return its dataset items."""
    actor_id = actor.replace("/", "~")
    with APIFY_SLOTS:
        try:
            r = httpx.post(
                f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items",
                params={"token": key("APIFY_TOKEN"), "timeout": timeout},
                json=payload,
                timeout=timeout + 30,
            )
        except httpx.TransportError as e:
            _failed(f"{type(e).__name__}: {e}")
            raise
    if r.status_code >= 400:  # keep Apify's reason (e.g. actor needs a paid plan) instead of a bare status
        try:
            reason = (r.json().get("error") or {}).get("message", "")
        except ValueError:
            reason = r.text[:200]
        _failed(f"Apify {r.status_code}: {reason}")
        raise RuntimeError(f"Apify {r.status_code} on {actor}: {reason}"[:300])
    data = r.json()
    return data if isinstance(data, list) else []
