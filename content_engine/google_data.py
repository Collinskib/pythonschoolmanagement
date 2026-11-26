"""Read-only Google data via the existing `scripts/google-seo.sh` runner.

Never reimplements auth — the plugin-cache runner owns credentials.
Every function returns ([] or {}) plus a note on failure; callers treat
missing data as "unknown", never as zero demand.
"""

import json
import os
import subprocess

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "scripts", "google-seo.sh")


def _run(args, timeout=120):
    try:
        out = subprocess.run(
            ["bash", SCRIPT] + args, capture_output=True, text=True,
            timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None, "runner-timeout-or-missing"
    if out.returncode != 0:
        return None, (out.stderr or out.stdout or "runner-error")[:200]
    try:
        return json.loads(out.stdout), None
    except json.JSONDecodeError:
        return None, "bad-json-from-runner"


def gsc_query_pages(days=28, limit=None):
    """Return list of {query, page, clicks, impressions, ctr, position}."""
    args = ["gsc", "--days", str(days)]
    if limit:
        args += ["--limit", str(limit)]
    data, err = _run(args)
    if err or not data:
        return [], err or "no-data"
    rows = data.get("rows") or []
    return [
        {
            "query": r.get("query") or (r.get("keys") or ["", ""])[0],
            "page": r.get("page") or (r.get("keys") or ["", ""])[-1],
            "clicks": r.get("clicks", 0),
            "impressions": r.get("impressions", 0),
            "ctr": r.get("ctr", 0),
            "position": r.get("position", 0),
        }
        for r in rows
    ], None


def ga4_top_pages(days=28):
    """Return [{landing_page, sessions, users, pageviews, bounce_rate}]."""
    data, err = _run(["ga4", "top-pages", "--days", str(days)])
    if err or not data:
        return [], err or "no-data"
    return data.get("pages") or [], None


def inspect_url(url):
    data, err = _run(["inspect", url])
    if err or not data:
        return None, err or "inspect-failed"
    return data, None


def aggregate_queries(rows):
    """Collapse query×page rows into per-query demand totals."""
    agg = {}
    for r in rows:
        q = r["query"]
        a = agg.setdefault(q, {"query": q, "clicks": 0, "impressions": 0,
                               "positions": [], "pages": set()})
        a["clicks"] += r["clicks"]
        a["impressions"] += r["impressions"]
        a["positions"].append(r["position"])
        a["pages"].add(r["page"])
    out = []
    for a in agg.values():
        a["position"] = sum(a["positions"]) / len(a["positions"])
        a["pages"] = sorted(a["pages"])
        del a["positions"]
        out.append(a)
    return sorted(out, key=lambda x: -x["impressions"])


def aggregate_pages(rows):
    """Collapse query×page rows into per-page performance."""
    agg = {}
    for r in rows:
        p = r["page"]
        a = agg.setdefault(p, {"page": p, "clicks": 0, "impressions": 0,
                               "positions": [], "queries": set()})
        a["clicks"] += r["clicks"]
        a["impressions"] += r["impressions"]
        a["positions"].append(r["position"])
        a["queries"].add(r["query"])
    out = []
    for a in agg.values():
        a["position"] = sum(a["positions"]) / len(a["positions"])
        a["queries"] = sorted(a["queries"])
        del a["positions"]
        out.append(a)
    return sorted(out, key=lambda x: -x["impressions"])
