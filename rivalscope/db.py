import json
import sqlite3
import time

from .config import DB_PATH

SCHEMA = """
create table if not exists scans(
    id integer primary key autoincrement,
    created_at real,
    query text,
    category text,
    companies_json text
);
create table if not exists results(
    scan_id integer,
    company text,
    module text,
    data_json text,
    created_at real,
    primary key (scan_id, company, module)
);
create table if not exists tracking(
    scan_id integer primary key,
    active integer default 1,
    daily_hour integer default 7,
    last_daily real,
    last_weekly real
);
create table if not exists runs(
    id integer primary key autoincrement,
    scan_id integer,
    tier text,
    started_at real,
    finished_at real,
    n_events integer default 0,
    brief text,
    log_json text
);
create table if not exists events(
    id integer primary key autoincrement,
    run_id integer,
    scan_id integer,
    company text,
    module text,
    channel text,
    kind text,
    importance text,
    title text,
    url text,
    detail text,
    item_date text,
    detected_at real
);
create index if not exists events_scan on events(scan_id, detected_at);
create index if not exists events_item on events(scan_id, company, module, title);
create table if not exists seen_items(
    scan_id integer,
    company text,
    module text,
    item_key text,
    first_seen real,
    primary key (scan_id, company, module, item_key)
);
"""


def conn():
    c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init():
    with conn() as c:
        c.executescript(SCHEMA)


def create_scan(query: str, category: str, companies: list[dict]) -> int:
    with conn() as c:
        cur = c.execute(
            "insert into scans(created_at, query, category, companies_json) values (?,?,?,?)",
            (time.time(), query, category, json.dumps(companies)),
        )
        return cur.lastrowid


def save_result(scan_id: int, company: str, module: str, data: dict):
    with conn() as c:
        c.execute(
            "insert or replace into results values (?,?,?,?,?)",
            (scan_id, company, module, json.dumps(data, default=str), time.time()),
        )


def list_scans() -> list[dict]:
    with conn() as c:
        rows = c.execute("select * from scans order by id desc").fetchall()
    return [dict(r) | {"companies": json.loads(r["companies_json"])} for r in rows]


def get_scan(scan_id: int) -> dict | None:
    with conn() as c:
        r = c.execute("select * from scans where id=?", (scan_id,)).fetchone()
    return dict(r) | {"companies": json.loads(r["companies_json"])} if r else None


def delete_result(scan_id: int, company: str, module: str):
    with conn() as c:
        c.execute("delete from results where scan_id=? and company=? and module=?", (scan_id, company, module))


# ---- tracking -------------------------------------------------------------------------------------

def track(scan_id: int, active: bool = True, hour: int = 7):
    """Start (or stop) tracking a scan. The scan itself counts as the first full collection."""
    scan = get_scan(scan_id)
    with conn() as c:
        c.execute("insert or ignore into tracking(scan_id, active, daily_hour, last_daily, last_weekly) "
                  "values (?,?,?,?,?)", (scan_id, int(active), hour, scan["created_at"], scan["created_at"]))
        c.execute("update tracking set active=?, daily_hour=? where scan_id=?", (int(active), hour, scan_id))


def get_tracking(scan_id: int) -> dict | None:
    with conn() as c:
        r = c.execute("select * from tracking where scan_id=?", (scan_id,)).fetchone()
    return dict(r) if r else None


def all_tracking() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("select * from tracking where active=1").fetchall()]


def mark_ran(scan_id: int, tier: str):
    col = "last_weekly" if tier == "weekly" else "last_daily"
    with conn() as c:
        c.execute(f"update tracking set {col}=? where scan_id=?", (time.time(), scan_id))
        if tier == "weekly":  # a weekly run includes everything a daily run does
            c.execute("update tracking set last_daily=? where scan_id=?", (time.time(), scan_id))


def start_run(scan_id: int, tier: str) -> int:
    with conn() as c:
        return c.execute("insert into runs(scan_id, tier, started_at) values (?,?,?)",
                         (scan_id, tier, time.time())).lastrowid


def finish_run(run_id: int, n_events: int, brief: str, log: list):
    with conn() as c:
        c.execute("update runs set finished_at=?, n_events=?, brief=?, log_json=? where id=?",
                  (time.time(), n_events, brief, json.dumps(log), run_id))


def list_runs(scan_id: int, limit: int = 30) -> list[dict]:
    with conn() as c:
        rows = c.execute("select * from runs where scan_id=? order by id desc limit ?", (scan_id, limit)).fetchall()
    return [dict(r) | {"log": json.loads(r["log_json"] or "[]")} for r in rows]


def add_events(run_id: int, scan_id: int, events: list[dict]):
    now = time.time()
    with conn() as c:
        c.executemany(
            "insert into events(run_id, scan_id, company, module, channel, kind, importance, title, url, detail,"
            " item_date, detected_at) values (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(run_id, scan_id, e["company"], e["module"], e["channel"], e["kind"], e.get("importance", "low"),
              e["title"], e.get("url", ""), e.get("detail", ""), e.get("item_date", ""), now) for e in events])


def seen_items(scan_id: int, company: str, module: str) -> set:
    """Keys of every item this source has ever returned for this company."""
    with conn() as c:
        return {r[0] for r in c.execute("select item_key from seen_items where scan_id=? and company=? and module=?",
                                        (scan_id, company, module))}


def mark_seen(scan_id: int, company: str, module: str, keys):
    now = time.time()
    with conn() as c:
        c.executemany("insert or ignore into seen_items values (?,?,?,?,?)",
                      [(scan_id, company, module, k, now) for k in keys if k])


def event_urls(scan_id: int, company: str, module: str) -> set:
    with conn() as c:
        return {r[0] for r in c.execute("select url from events where scan_id=? and company=? and module=? and "
                                        "kind='new' and url!=''", (scan_id, company, module))}


# The same item reported twice is shown once, on the day it was first reported.
FIRST_REPORT = """ and not (kind='new' and exists (
    select 1 from events p where p.scan_id=e.scan_id and p.company=e.company and p.module=e.module
    and p.title=e.title and p.kind='new' and p.url=e.url and (e.url!='' or p.detail=e.detail) and p.id<e.id))"""


def get_events(scan_id: int, since: float = 0, company: str | None = None, channel: str | None = None,
               limit: int = 500) -> list[dict]:
    q, args = "select * from events e where scan_id=? and detected_at>=?" + FIRST_REPORT, [scan_id, since]
    if company:
        q, args = q + " and company=?", args + [company]
    if channel:
        q, args = q + " and channel=?", args + [channel]
    with conn() as c:
        rows = c.execute(q + " order by detected_at desc, id desc limit ?", args + [limit]).fetchall()
    return [dict(r) for r in rows]


def get_results(scan_id: int) -> dict:
    """Returns {module: {company: data}}."""
    with conn() as c:
        rows = c.execute("select company, module, data_json from results where scan_id=?", (scan_id,)).fetchall()
    out: dict = {}
    for r in rows:
        out.setdefault(r["module"], {})[r["company"]] = json.loads(r["data_json"])
    return out
