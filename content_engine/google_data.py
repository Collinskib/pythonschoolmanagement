"""Read-only Google data via the existing `scripts/google-seo.sh` runner.

Never reimplements auth — the plugin-cache runner owns credentials.
Every function returns ([] or {}) plus a note on failure; callers treat
missing data as "unknown", never as zero demand.
"""

import json
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "google-seo.sh")
# Committed stdlib+requests fallback for environments where the
# blog-google plugin cache isn't installed (e.g. CI runners).
GSEO = os.path.join(ROOT, ".devin", "gseo.py")


def _gseo_args(args):
    """Map google-seo.sh args onto .devin/gseo.py JSON subcommands."""
    if not args:
        return None
    sub, rest = args[0], args[1:]
    if sub == "gsc":
        return ["gsc-json"] + rest
    if sub == "ga4" and rest and rest[0] == "top-pages":
        return ["ga4-pages-json"] + rest[1:]
    if sub == "inspect" and rest:
        return ["inspect-json", rest[0]]
    return None


def _run(args, timeout=120):
    try:
        out = subprocess.run(
            ["bash", SCRIPT] + args, capture_output=True, text=True,
            timeout=timeout)
        if out.returncode == 0:
            try:
                return json.loads(out.stdout), None
            except json.JSONDecodeError:
                return None, "bad-json-from-runner"
        plugin_err = (out.stderr or out.stdout or "runner-error")[:200]
    except (subprocess.TimeoutExpired, OSError):
        plugin_err = "runner-timeout-or-missing"

    fb = _gseo_args(args)
    if fb and os.path.exists(GSEO):
        try:
            out = subprocess.run(
                ["python3", GSEO] + fb, capture_output=True, text=True,
                timeout=timeout)
            if out.returncode == 0:
                try:
                    return json.loads(out.stdout), None
                except json.JSONDecodeError:
                    pass
            return None, "gseo-fallback-error"
        except (subprocess.TimeoutExpired, OSError):
            return None, "gseo-fallback-missing"
    return None, plugin_err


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
