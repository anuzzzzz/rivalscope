"""Search keywords: ranked keywords + estimated organic traffic (DataForSEO Labs).
Without a key, shows the keywords inferred from the website."""
from .. import http
from ..config import key
from .base import item, result


def run(company: dict, ctx: dict) -> dict:
    inferred = ((ctx.get("website") or {}).get("analysis") or {}).get("target_keywords", [])
    login, pwd = key("DATAFORSEO_LOGIN"), key("DATAFORSEO_PASSWORD")
    if not (login and pwd):
        if inferred:
            return result("ok", metrics={"Keywords (inferred)": len(inferred)},
                          details={"Keywords their site targets (inferred from copy)": inferred},
                          note="Add DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD for real rankings and traffic.")
        return result("needs_key", note="Add DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD to enable")

    body = [{
        "target": company["domain"], "location_code": 2840, "language_code": "en", "limit": 50,
        "order_by": ["keyword_data.keyword_info.search_volume,desc"],
    }]
    data = http.post("https://api.dataforseo.com/v3/dataforseo_labs/google/ranked_keywords/live",
                     json=body, auth=(login, pwd)).json()
    task = (data.get("tasks") or [{}])[0]
    res = (task.get("result") or [{}])[0] or {}
    organic = ((res.get("metrics") or {}).get("organic") or {})
    paid = ((res.get("metrics") or {}).get("paid") or {})
    items = []
    for it in res.get("items") or []:
        kd = it.get("keyword_data") or {}
        info = kd.get("keyword_info") or {}
        serp = ((it.get("ranked_serp_element") or {}).get("serp_item") or {})
        items.append(item(kd.get("keyword"), serp.get("url", ""), "", f"#{serp.get('rank_group', '?')}",
                          f"{info.get('search_volume', 0):,} searches/mo"))
    return result(
        "ok" if items else "empty",
        metrics={"Ranking keywords": res.get("total_count", 0),
                 "Est. organic visits/mo": int(organic.get("etv", 0) or 0),
                 "Paid keywords": paid.get("count", 0)},
        items=items,
        details={"Keywords their site targets (inferred)": inferred} if inferred else {},
        note=task.get("status_message", "") if task.get("status_code") != 20000 else "",
    )
