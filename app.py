"""RivalScope MVP dashboard.  Run:  uv run streamlit run app.py"""
import json
import time

import pandas as pd
import streamlit as st

from rivalscope import config, db, llm
from rivalscope.http import domain_of, normalize_url
from rivalscope.modules import discovery
from rivalscope.pipeline import LABELS, TABS, run_scan

st.set_page_config(page_title="RivalScope", layout="wide")
db.init()

STATUS_TEXT = {"empty": "No data found", "needs_key": "Needs API key", "error": "Error"}


def esc(s) -> str:
    return str(s).replace("$", "\\$")


# ---------- sidebar ----------
def sidebar():
    with st.sidebar:
        st.title("RivalScope")
        st.caption("Competitor intelligence · MVP")
        scans = db.list_scans()
        labels = ["+ New scan"] + [
            f"#{s['id']} · {(s['category'] or s['query'])[:30]} · {time.strftime('%b %d %H:%M', time.localtime(s['created_at']))}"
            for s in scans
        ]
        ids = [s["id"] for s in scans]
        default = ids.index(st.session_state.open_scan) + 1 if st.session_state.get("open_scan") in ids else 0
        choice = st.radio("Scans", labels, index=default, label_visibility="collapsed")
        st.divider()
        st.caption("Data sources")
        for k, label in config.KEY_LABELS.items():
            st.markdown(f"{'🟢' if config.key(k) else '⚪'} {label}")
        st.caption("Free, no key: news, podcasts, job boards, SEC filings, website crawl.")
    return None if choice == labels[0] else ids[labels.index(choice) - 1]


# ---------- new scan ----------
def new_scan():
    st.header("Who are you up against?")
    c1, c2 = st.columns([2, 1])
    query = c1.text_input("Keyword or what your product does", placeholder="e.g. AI meeting notes for sales teams")
    your_url = c2.text_input("Your website (optional)", placeholder="yourcompany.com")

    if st.button("Find competitors", type="primary", disabled=not query):
        if not llm.available():
            st.error("Add ANTHROPIC_API_KEY to .env for discovery, or add competitors manually below.")
        else:
            with st.spinner("Searching the web for competitors..."):
                try:
                    disc = discovery.discover(query, normalize_url(your_url) if your_url else "")
                    for i, c in enumerate(disc["competitors"]):
                        c["keep"] = i < 4
                    st.session_state.disc = disc
                    st.session_state.cands = disc["competitors"]
                except Exception as e:
                    st.error(f"Discovery failed: {e}")

    disc = st.session_state.get("disc") or {}
    cands = st.session_state.setdefault("cands", [])
    if disc:
        st.caption(f"Category: **{esc(disc.get('category'))}**")

    if cands:
        st.subheader("Suggested competitors")
        st.caption("Tick the real competitors. 3–4 is the sweet spot.")
        for i, c in enumerate(cands):
            left, right = st.columns([0.05, 0.95])
            c["keep"] = left.checkbox("keep", value=c.get("keep", False), key=f"keep_{i}_{c['domain']}",
                                      label_visibility="collapsed")
            conf = c.get("confidence")
            conf = f" · {int(conf * 100)}% match" if isinstance(conf, (int, float)) else ""
            right.markdown(f"**{esc(c['name'])}** · [{c['domain']}]({c['url']}) · _{c.get('type', '')}_{conf}  \n"
                           f"{esc(c.get('why', ''))}")

    with st.expander("Add a competitor manually", expanded=not cands):
        m1, m2, m3 = st.columns([2, 2, 1])
        mname = m1.text_input("Name", key="mname")
        murl = m2.text_input("Website", key="murl")
        m3.write("")
        if m3.button("Add", width="stretch") and mname and murl:
            u = normalize_url(murl)
            cands.append({"name": mname.strip(), "url": u, "domain": domain_of(u), "type": "manual",
                          "why": "Added manually", "keep": True})
            st.rerun()

    kept = [c for c in cands if c.get("keep")]
    include_you = bool(your_url) and st.checkbox(f"Include {domain_of(your_url)} (you) in the comparison", value=True)

    if kept:
        if not query:
            st.warning("Add a keyword above so AI-visibility prompts know the category.")
            return
        if st.button(f"Run scan on {len(kept)} competitor{'s' if len(kept) > 1 else ''}", type="primary"):
            companies = [{"name": c["name"], "url": c["url"], "domain": c["domain"]} for c in kept]
            you_name = None
            if include_you:
                you_name = ((disc.get("you") or {}).get("name")) or domain_of(your_url)
                companies.insert(0, {"name": you_name, "url": normalize_url(your_url),
                                     "domain": domain_of(your_url), "is_you": True})
            seen, uniq = set(), []
            for c in companies:
                if c["name"].lower() not in seen:
                    seen.add(c["name"].lower())
                    uniq.append(c)
            category = disc.get("category") or query
            scan_id = db.create_scan(query, category, uniq)
            bar = st.progress(0.0, text="Starting scan...")
            run_scan(scan_id, uniq, query, category, you_name, progress=lambda f, m: bar.progress(f, text=m))
            st.session_state.open_scan = scan_id
            st.session_state.pop("disc", None)
            st.session_state.pop("cands", None)
            st.rerun()


# ---------- dashboard ----------
def render_details(details: dict):
    for k, v in details.items():
        if v in (None, "", [], {}):
            continue
        if isinstance(v, list):
            st.markdown(f"**{esc(k)}**")
            st.markdown("\n".join(f"- {esc(x)}" for x in v[:25]))
        else:
            st.markdown(f"**{esc(k)}:** {esc(v)}")


def render_items(items: list):
    lines = []
    for i in items[:60]:
        title = esc(i.get("title") or "(untitled)")
        head = f"[{title}]({i['url']})" if i.get("url") else f"**{title}**"
        meta = " · ".join(esc(x) for x in (i.get("source"), i.get("date")) if x)
        snippet = esc(i.get("snippet") or "")
        lines.append(f"- {head}" + (f" · {meta}" if meta else "") + (f"  \n  {snippet[:300]}" if snippet else ""))
    st.markdown("\n".join(lines))


def render_module(m: str, res: dict, companies: list):
    data = res.get(m, {})
    st.subheader(LABELS[m])
    brief = data.get("__brief__")
    if brief and brief.get("text"):
        st.markdown(brief["text"])
    market = data.get("__market__")
    if market:
        with st.expander("Prompts tested and which brands the AI named"):
            render_details(market.get("details") or {})
            render_items(market.get("items") or [])
            if market.get("note"):
                st.caption(market["note"])

    cols = st.columns(len(companies))
    for col, c in zip(cols, companies):
        r = data.get(c["name"])
        with col:
            st.markdown(f"**{esc(c['name'])}**" + (" · you" if c.get("is_you") else ""))
            if not r:
                st.caption("No result")
                continue
            status = r.get("status")
            if status != "ok":
                st.caption(f"{STATUS_TEXT.get(status, status)}" + (f": {esc(r.get('note'))}" if r.get("note") else ""))
            metrics = r.get("metrics") or {}
            if metrics:
                st.markdown("  \n".join(f"{esc(k)}: **{esc(v)}**" for k, v in metrics.items()))
            if status == "ok" and r.get("note"):
                st.caption(esc(r["note"]))
            if r.get("details"):
                with st.expander("Details"):
                    render_details(r["details"])
            if r.get("items"):
                with st.expander(f"Items ({len(r['items'])})"):
                    render_items(r["items"])
            links = [l for l in r.get("links") or [] if l.get("url")]
            if links:
                st.caption(" · ".join(f"[{esc(l['label'])}]({l['url']})" for l in links))
    st.divider()


def scorecard(res: dict, companies: list) -> pd.DataFrame:
    rows = {}
    for m, label in LABELS.items():
        data = res.get(m, {})
        metric_names = []
        for c in companies:
            for k in (data.get(c["name"]) or {}).get("metrics", {}):
                if k not in metric_names:
                    metric_names.append(k)
        if not metric_names:
            rows[label] = {c["name"]: STATUS_TEXT.get((data.get(c["name"]) or {}).get("status"), "-") for c in companies}
            continue
        for k in metric_names[:4]:
            rows[f"{label} · {k}"] = {c["name"]: str((data.get(c["name"]) or {}).get("metrics", {}).get(k, "-"))
                                      for c in companies}
    return pd.DataFrame(rows).T


def dashboard(scan_id: int):
    scan = db.get_scan(scan_id)
    res = db.get_results(scan_id)
    companies = scan["companies"]

    top_l, top_r = st.columns([4, 1])
    top_l.header(scan["category"] or scan["query"])
    top_l.caption(f"Scan #{scan_id} · {time.strftime('%b %d, %Y %H:%M', time.localtime(scan['created_at']))} · "
                  + " vs ".join(c["name"] + (" (you)" if c.get("is_you") else "") for c in companies))
    if top_r.button("Re-run scan", width="stretch"):
        new_id = db.create_scan(scan["query"], scan["category"], companies)
        you = next((c["name"] for c in companies if c.get("is_you")), None)
        bar = st.progress(0.0, text="Starting scan...")
        run_scan(new_id, companies, scan["query"], scan["category"], you, progress=lambda f, m: bar.progress(f, text=m))
        st.session_state.open_scan = new_id
        st.rerun()
    top_r.download_button("Download data", json.dumps(res, indent=1, default=str),
                          file_name=f"rivalscope_scan_{scan_id}.json", width="stretch")

    tabs = st.tabs(["Overview"] + [t for t, _ in TABS])
    with tabs[0]:
        exec_brief = (res.get("executive") or {}).get("__brief__", {}).get("text")
        if exec_brief:
            st.markdown(exec_brief)
        elif not llm.available():
            st.info("Add ANTHROPIC_API_KEY to get AI briefs on every tab.")
        st.subheader("Scorecard")
        st.dataframe(scorecard(res, companies), width="stretch", height=620)
    for tab, (_, modules) in zip(tabs[1:], TABS):
        with tab:
            for m in modules:
                render_module(m, res, companies)


scan_id = sidebar()
if scan_id is None:
    new_scan()
else:
    dashboard(scan_id)
