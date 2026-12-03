"""Competitor emails: reads a dedicated inbox (IMAP) that you've subscribed to each competitor's
newsletter/product emails, and matches messages to companies by sender domain.

Setup: create a fresh mailbox (e.g. a new Gmail), turn on 2-step verification, make an app password,
then set NEWSLETTER_EMAIL, NEWSLETTER_APP_PASSWORD (and NEWSLETTER_IMAP_HOST if not Gmail) in .env.
Subscribe that address on each competitor's site."""
import email
import imaplib
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

from bs4 import BeautifulSoup

from ..config import key
from .base import item, needs_key, result

_cache = {"at": 0.0, "msgs": []}
_lock = threading.Lock()
DAYS = 120


def _text(msg) -> str:
    plain, html = "", ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        except Exception:
            continue
        if ctype == "text/plain" and not plain:
            plain = payload
        elif ctype == "text/html" and not html:
            html = payload
    text = plain or BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)


def _fetch_all() -> list:
    """One IMAP pass shared by all companies in a run (cached for 10 minutes)."""
    with _lock:
        if time.time() - _cache["at"] < 600:
            return _cache["msgs"]
        host = key("NEWSLETTER_IMAP_HOST") or "imap.gmail.com"
        box = imaplib.IMAP4_SSL(host)
        box.login(key("NEWSLETTER_EMAIL"), key("NEWSLETTER_APP_PASSWORD"))
        box.select("INBOX", readonly=True)
        since = (datetime.now() - timedelta(days=DAYS)).strftime("%d-%b-%Y")
        _, data = box.search(None, f"(SINCE {since})")
        msgs = []
        for num in (data[0].split() if data and data[0] else [])[-600:]:
            _, raw = box.fetch(num, "(BODY.PEEK[])")
            if not raw or not raw[0]:
                continue
            m = email.message_from_bytes(raw[0][1])
            sender = parseaddr(m.get("From", ""))
            try:
                when = parsedate_to_datetime(m.get("Date")).astimezone(timezone.utc)
            except Exception:
                when = None
            msgs.append({
                "from_name": str(make_header(decode_header(sender[0] or ""))),
                "from_addr": sender[1].lower(),
                "subject": str(make_header(decode_header(m.get("Subject", "")))),
                "date": when.date().isoformat() if when else "",
                "text": _text(m)[:600],
                "id": (m.get("Message-ID") or f"{sender[1]}-{m.get('Date')}").strip("<>"),
            })
        box.logout()
        _cache.update(at=time.time(), msgs=msgs)
        return msgs


def _matches(addr: str, domain: str) -> bool:
    d = addr.rsplit("@", 1)[-1]
    root = domain.lower().removeprefix("www.")
    return d == root or d.endswith("." + root)


def run(company: dict, ctx: dict) -> dict:
    if not (key("NEWSLETTER_EMAIL") and key("NEWSLETTER_APP_PASSWORD")):
        return needs_key("NEWSLETTER_EMAIL", "NEWSLETTER_APP_PASSWORD",
                         links=[{"label": "Their site (find the newsletter signup)", "url": company["url"]}],
                         details={"How": ["Create a fresh inbox, subscribe it on each competitor's site, "
                                          "then add an app password to .env."]})
    try:
        msgs = _fetch_all()
    except Exception as e:
        return result("error", note=f"Inbox: {str(e)[:200]}")
    mine = [m for m in msgs if _matches(m["from_addr"], company["domain"])]
    if not mine:
        return result("empty", note=f"No emails from @{company['domain']} yet. Subscribe "
                                    f"{key('NEWSLETTER_EMAIL')} on their site.",
                      links=[{"label": "Their site", "url": company["url"]}])
    mine.sort(key=lambda m: m["date"], reverse=True)
    items = [item(m["subject"], "", m["date"], f"Email · {m['from_name'] or m['from_addr']}", m["text"][:220])
             | {"key": m["id"]} for m in mine]
    weeks = max(1.0, (datetime.now(timezone.utc).date() - datetime.fromisoformat(mine[-1]["date"]).date()).days / 7) \
        if mine[-1]["date"] else 1.0
    senders = sorted({m["from_addr"] for m in mine})
    return result("ok",
                  metrics={f"Emails ({DAYS}d)": len(mine), "Emails / week": round(len(mine) / weeks, 1),
                           "Last email": mine[0]["date"] or "-", "Sender addresses": len(senders)},
                  items=items, details={"Senders": senders, "Recent subjects": [m["subject"] for m in mine[:10]]})
