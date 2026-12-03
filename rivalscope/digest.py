"""Morning digest of a tracking run, to Slack and/or email. Both optional; set in .env:
  SLACK_WEBHOOK_URL                      Slack > Apps > Incoming Webhooks
  SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, DIGEST_TO (comma-separated), DIGEST_FROM
  DASHBOARD_URL (default http://localhost:8600), DIGEST_SEND_EMPTY=1 to also send "no movements" days
"""
import html
import re
import smtplib
from datetime import datetime
from email.message import EmailMessage

import httpx
import markdown

from . import db
from .config import key

RANK = {"high": 0, "medium": 1, "low": 2}


def _content(scan_id: int, run_id: int):
    scan = db.get_scan(scan_id)
    run = next(r for r in db.list_runs(scan_id, 50) if r["id"] == run_id)
    events = [e for e in db.get_events(scan_id, since=run["started_at"] - 1) if e["run_id"] == run_id]
    events.sort(key=lambda e: (RANK.get(e["importance"], 3), e["company"]))
    url = f"{(key('DASHBOARD_URL') or 'http://localhost:8600').rstrip('/')}/scan/{scan_id}/today"
    title = f"RivalScope · {scan['category'] or scan['query']} · {len(events)} movements · {datetime.now():%a %b %d}"
    return scan, run, events, url, title


def send(scan_id: int, run_id: int) -> list:
    scan, run, events, url, title = _content(scan_id, run_id)
    if not events and not key("DIGEST_SEND_EMPTY"):
        return []
    sent = []
    if key("SLACK_WEBHOOK_URL"):
        _slack(run, events, url, title)
        sent.append("Slack")
    if key("SMTP_HOST") and key("DIGEST_TO"):
        _email(run, events, url, title)
        sent.append("email")
    return sent


def _slack(run, events, url, title):
    brief = re.sub(r"\*\*(.+?)\*\*", r"*\1*", run.get("brief") or "")
    lines = [f"*{title}*", brief, ""]
    for e in events[:25]:
        link = f" <{e['url']}|open>" if e["url"] else ""
        flag = {"high": "🔴", "medium": "🟡"}.get(e["importance"], "⚪")
        lines.append(f"{flag} *{e['company']}* · {e['channel']}: {e['title']}{link}")
    if len(events) > 25:
        lines.append(f"…and {len(events) - 25} more")
    lines.append(f"<{url}|Open the dashboard>")
    r = httpx.post(key("SLACK_WEBHOOK_URL"), json={"text": "\n".join(lines)}, timeout=20)
    r.raise_for_status()


def _email(run, events, url, title):
    rows = "".join(
        f"<tr><td style='padding:4px 8px;color:{ {'high': '#ff5d5d', 'medium': '#ffb020'}.get(e['importance'], '#8a8f98') }'>"
        f"{e['importance']}</td><td style='padding:4px 8px'><b>{html.escape(e['company'])}</b></td>"
        f"<td style='padding:4px 8px;color:#8a8f98'>{html.escape(e['channel'])}</td>"
        f"<td style='padding:4px 8px'>{'<a href=' + repr(e['url']) + '>' if e['url'] else ''}"
        f"{html.escape(e['title'])}{'</a>' if e['url'] else ''}</td></tr>" for e in events[:60])
    body = (f"<div style='font-family:JetBrains Mono,Menlo,monospace;font-size:13px;background:#08090a;color:#e7e7e4;"
            f"padding:20px'><div style='color:#ffb020'>&gt; {html.escape(title)}</div>"
            f"<div style='margin:12px 0'>{markdown.markdown(run.get('brief') or '')}</div>"
            f"<table style='border-collapse:collapse;font-size:12px'>{rows}</table>"
            f"<p><a style='color:#ffb020' href='{url}'>open dashboard →</a></p></div>")
    text = f"{title}\n\n{run.get('brief') or ''}\n\n" + "\n".join(
        f"[{e['importance']}] {e['company']} · {e['channel']}: {e['title']} {e['url']}" for e in events[:60]) + f"\n\n{url}"
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = key("DIGEST_FROM") or key("SMTP_USER")
    msg["To"] = key("DIGEST_TO")
    msg.set_content(text)
    msg.add_alternative(body, subtype="html")
    with smtplib.SMTP(key("SMTP_HOST"), int(key("SMTP_PORT") or 587), timeout=30) as s:
        s.starttls()
        if key("SMTP_USER"):
            s.login(key("SMTP_USER"), key("SMTP_PASSWORD"))
        s.send_message(msg)
