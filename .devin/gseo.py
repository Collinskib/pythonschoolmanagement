#!/usr/bin/env python3
"""Read-only GSC + GA4 helper using service-account JWT -> OAuth2 -> REST.

Replaces the blog-google plugin runner (its venv isn't installed).
Usage:
  python3 .devin/gseo.py gsc [--days 28]
  python3 .devin/gseo.py ga4 [--days 28]
  python3 .devin/gseo.py inspect <url>
"""
import json, os, sys, time, datetime
import jwt, requests

CONF = json.load(open(os.path.expanduser("~/.config/claude-seo/google-api.json")))
SA = json.load(open(os.path.expanduser(CONF["service_account_path"])))

def token(scopes):
    now = int(time.time())
    payload = {
        "iss": SA["client_email"], "sub": SA["client_email"],
        "aud": SA["token_uri"], "iat": now, "exp": now + 3600,
        "scope": " ".join(scopes),
    }
    signed = jwt.encode(payload, SA["private_key"], algorithm="RS256",
                        headers={"kid": SA.get("private_key_id")})
    r = requests.post(SA["token_uri"], data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": signed}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]

def gsc(days):
    tok = token(["https://www.googleapis.com/auth/webmasters.readonly"])
    end = datetime.date.today() - datetime.timedelta(days=3)
    start = end - datetime.timedelta(days=days)
    site = CONF["default_property"]
    url = ("https://www.googleapis.com/webmasters/v3/sites/"
           + requests.utils.quote(site, safe="") + "/searchAnalytics/query")
    rows = []
    for dims in (["query"], ["page"]):
        r = requests.post(url, headers={"Authorization": f"Bearer {tok}"}, json={
            "startDate": start.isoformat(), "endDate": end.isoformat(),
            "dimensions": dims, "rowLimit": 50,
            "dataState": "all"}, timeout=60)
        r.raise_for_status()
        got = r.json().get("rows", [])
        for row in got:
            row["_dim"] = dims[0]
        rows += got
        print(f"== {dims[0]}s ({start}..{end}) ==")
        for row in sorted(got, key=lambda x: -x["impressions"]):
            key = row["keys"][0][:80]
            print(f"{row['impressions']:>6} imp {row['clicks']:>4} clk "
                  f"pos {row['position']:>5.1f}  {key}")
        print()

def ga4(days):
    tok = token(["https://www.googleapis.com/auth/analytics.readonly"])
    prop = CONF["ga4_property_id"]
    url = f"https://analyticsdata.googleapis.com/v1beta/{prop}:runReport"
    r = requests.post(url, headers={"Authorization": f"Bearer {tok}"}, json={
        "dateRanges": [{"startDate": f"{days}daysAgo", "endDate": "yesterday"}],
        "dimensions": [{"name": "landingPagePlusQueryString"}],
        "metrics": [{"name": "sessions"}, {"name": "totalUsers"}],
        "dimensionFilter": {"filter": {"fieldName": "sessionDefaultChannelGroup",
                                     "stringFilter": {"value": "Organic Search"}}},
        "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}],
        "limit": 40}, timeout=60)
    if r.status_code != 200:
        print(r.status_code, r.text[:600]); return
    for row in r.json().get("rows", []):
        print(f"{row['metricValues'][0]['value']:>5} sess "
              f"{row['metricValues'][1]['value']:>4} users  "
              f"{row['dimensionValues'][0]['value']}")

def inspect(target):
    tok = token(["https://www.googleapis.com/auth/webmasters.readonly"])
    r = requests.post(
        "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
        headers={"Authorization": f"Bearer {tok}"},
        json={"inspectionUrl": target, "siteUrl": CONF["default_property"]},
        timeout=60)
    if r.status_code != 200:
        print(r.status_code, r.text[:600]); return
    res = r.json().get("inspectionResult", {}).get("indexStatusResult", {})
    keep = ["verdict", "coverageState", "indexingState", "lastCrawlTime",
            "pageFetchState", "googleCanonical", "userCanonical",
            "crawledAs", "robotsTxtState"]
    for k in keep:
        if k in res: print(f"{k}: {res[k]}")

def _sc_tok(scope):
    return token([scope])


def gsc_json(days):
    """Same envelope the blog-google runner emits for `gsc query,page`:
    {"rows": [{"keys": [query, page], clicks, impressions, ctr,
    position}]}"""
    tok = _sc_tok("https://www.googleapis.com/auth/webmasters.readonly")
    end = datetime.date.today() - datetime.timedelta(days=3)
    start = end - datetime.timedelta(days=days)
    site = CONF["default_property"]
    url = ("https://www.googleapis.com/webmasters/v3/sites/"
           + requests.utils.quote(site, safe="") + "/searchAnalytics/query")
    r = requests.post(url, headers={"Authorization": f"Bearer {tok}"}, json={
        "startDate": start.isoformat(), "endDate": end.isoformat(),
        "dimensions": ["query", "page"], "rowLimit": 250,
        "dataState": "all"}, timeout=60)
    r.raise_for_status()
    print(json.dumps({"rows": r.json().get("rows", [])}))


def ga4_pages_json(days):
    """{"pages": [{"landing_page", "sessions", "users"}]} — same shape the
    plugin runner's `ga4 --report top-pages` returns."""
    tok = _sc_tok("https://www.googleapis.com/auth/analytics.readonly")
    prop = CONF["ga4_property_id"]
    url = f"https://analyticsdata.googleapis.com/v1beta/{prop}:runReport"
    r = requests.post(url, headers={"Authorization": f"Bearer {tok}"}, json={
        "dateRanges": [{"startDate": f"{days}daysAgo", "endDate": "yesterday"}],
        "dimensions": [{"name": "landingPagePlusQueryString"}],
        "metrics": [{"name": "sessions"}, {"name": "totalUsers"}],
        "dimensionFilter": {"filter": {"fieldName": "sessionDefaultChannelGroup",
                                     "stringFilter": {"value": "Organic Search"}}},
        "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}],
        "limit": 40}, timeout=60)
    r.raise_for_status()
    pages = [{
        "landing_page": row["dimensionValues"][0]["value"],
        "sessions": int(row["metricValues"][0]["value"]),
        "users": int(row["metricValues"][1]["value"]),
    } for row in r.json().get("rows", [])]
    print(json.dumps({"pages": pages}))


def inspect_json(target):
    tok = _sc_tok("https://www.googleapis.com/auth/webmasters.readonly")
    r = requests.post(
        "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
        headers={"Authorization": f"Bearer {tok}"},
        json={"inspectionUrl": target, "siteUrl": CONF["default_property"]},
        timeout=60)
    r.raise_for_status()
    res = r.json().get("inspectionResult", {}).get("indexStatusResult", {})
    print(json.dumps(res))


if __name__ == "__main__":
    cmd = sys.argv[1]
    days = 28
    if "--days" in sys.argv:
        i = sys.argv.index("--days"); days = int(sys.argv[i + 1])
    if cmd == "gsc": gsc(days)
    elif cmd == "ga4": ga4(days)
    elif cmd == "inspect": inspect(sys.argv[2])
    elif cmd == "gsc-json": gsc_json(days)
    elif cmd == "ga4-pages-json": ga4_pages_json(days)
    elif cmd == "inspect-json": inspect_json(sys.argv[2])
    else: print(__doc__)
