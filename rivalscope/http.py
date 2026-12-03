import os
import threading
from urllib.parse import urlparse

import httpx

from .config import key

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)


def get(url, params=None, headers=None, timeout=20) -> httpx.Response:
    h = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
    h.update(headers or {})
    r = httpx.get(url, params=params, headers=h, timeout=timeout, follow_redirects=True)
    r.raise_for_status()
    return r


def post(url, json=None, params=None, headers=None, auth=None, timeout=60) -> httpx.Response:
    r = httpx.post(url, json=json, params=params, headers=headers, auth=auth, timeout=timeout)
    r.raise_for_status()
    return r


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
        r = httpx.post(
            f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items",
            params={"token": key("APIFY_TOKEN"), "timeout": timeout},
            json=payload,
            timeout=timeout + 30,
        )
    if r.status_code >= 400:  # keep Apify's reason (e.g. actor needs a paid plan) instead of a bare status
        try:
            reason = (r.json().get("error") or {}).get("message", "")
        except ValueError:
            reason = r.text[:200]
        raise RuntimeError(f"Apify {r.status_code} on {actor}: {reason}"[:300])
    data = r.json()
    return data if isinstance(data, list) else []
