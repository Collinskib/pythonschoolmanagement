"""Live published-content inventory: sitemap + /news/ listing crawl.

The sitemap lags (rendered from DB but cached); the /news/ listing catches
posts published minutes ago by a previous run of the same agent.
"""

import re
import urllib.request
import xml.etree.ElementTree as ET

from .taxonomy import NEWS_PREFIX, SITE

UA = {"User-Agent": "MwalimuContentEngine/1.0 (+https://mwalimuease.com)"}
TIMEOUT = 20


def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "replace")


def fetch_sitemap_urls(url=f"{SITE}/sitemap.xml"):
    try:
        xml = _get(url)
    except Exception:
        return []
    try:
        root = ET.fromstring(xml)
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [e.text for e in root.findall(".//s:loc", ns)]
        if not locs:  # namespace-free fallback
            locs = re.findall(r"<loc>(.*?)</loc>", xml)
        return locs
    except ET.ParseError:
        return re.findall(r"<loc>(.*?)</loc>", xml)


def fetch_news_listing(max_pages=8):
    """Walk /news/ pagination, return post slugs seen in anchors."""
    slugs = []
    seen = set()
    for page in range(1, max_pages + 1):
        url = f"{NEWS_PREFIX}" if page == 1 else f"{NEWS_PREFIX}?page={page}"
        try:
            html = _get(url)
        except Exception:
            break
        found = re.findall(r"/news/([a-z0-9][a-z0-9-]{5,})/", html)
        new = [s for s in found if s != "category" and s not in seen]
        for s in new:
            seen.add(s)
            slugs.append(s)
        if not new or f"?page={page + 1}" not in html:
            break
    return slugs


def build_inventory():
    """Return {posts:[{slug,url}], tools:[urls], static:[urls], post_fps:set}.

    post_fps is a set of dedupe.fingerprint()s over slug text — the live
    intent coverage the discovery engine checks candidates against.
    """
    from .dedupe import fingerprint

    urls = fetch_sitemap_urls()
    post_slugs = set()
    for u in urls:
        m = re.match(rf"{re.escape(NEWS_PREFIX)}([a-z0-9-]+)/?$", u)
        if m and m.group(1) != "category":
            post_slugs.add(m.group(1))
    for s in fetch_news_listing():
        post_slugs.add(s)

    posts = [{"slug": s, "url": f"{NEWS_PREFIX}{s}/"}
             for s in sorted(post_slugs)]
    tool_urls = [u for u in urls
                 if any(k in u for k in ("/tools", "/cbe-analyzer",
                                         "/cbe-points-calculator"))]
    static_urls = [u for u in urls if u not in {p["url"] for p in posts}
                   and u not in tool_urls
                   and "/news/category/" not in u]

    fps = {fingerprint(p["slug"].replace("-", " ")) for p in posts}
    # Fingerprint the last path segment only — "…/cbe-points-calculator/"
    # must match the seed "cbe points calculator", not carry site noise.
    tool_fps = {fingerprint(u.rstrip("/").rsplit("/", 1)[-1]
                            .replace("-", " "))
                for u in tool_urls}
    return {
        "posts": posts, "tools": tool_urls, "static": static_urls,
        "post_fps": fps, "all_fps": fps | tool_fps,
    }
