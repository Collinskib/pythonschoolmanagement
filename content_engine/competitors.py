"""Competitor content-gap mining.

Fetches declared competitor surfaces (sitemaps, blog indexes, landing
pages), extracts candidate topic phrases from URLs and headings, and
returns items we do not cover. Never fabricates competitor claims —
extracted phrases feed *our* topic discovery only.
"""

import re
import urllib.request
import xml.etree.ElementTree as ET

from .dedupe import normalize
from .taxonomy import COMPETITORS

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(compatible; MwalimuContentEngine/1.0)"}
TIMEOUT = 15

URL_SKIP = re.compile(
    r"(tag|author|category|page/\d|feed|wp-json|wp-admin|cart|checkout|"
    r"login|signup|register|account|privacy|terms|contact|about|"
    r"\.(jpg|jpeg|png|gif|svg|css|js|pdf|zip))", re.I)


def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        if r.status != 200:
            return ""
        return r.read().decode("utf-8", "replace")


def _phrases_from_urls(html_or_xml, host):
    """Pull readable slug phrases out of URLs in a document."""
    cand = []
    for u in re.findall(r"https?://[^\s\"'<>]+", html_or_xml):
        if host not in u or URL_SKIP.search(u):
            continue
        path = re.sub(r"[?#].*$", "", u).rstrip("/")
        slug = path.rsplit("/", 1)[-1]
        if re.fullmatch(r"[a-z0-9][a-z0-9-]{7,}", slug):
            cand.append(slug.replace("-", " "))
    return cand


def _phrases_from_headings(html):
    out = []
    for tag in ("h1", "h2", "h3", "title"):
        for m in re.findall(rf"<{tag}[^>]*>(.*?)</{tag}>", html,
                            re.S | re.I):
            t = re.sub(r"<[^>]+>", " ", m)
            t = normalize(t)
            if 3 <= len(t.split()) <= 12:
                out.append(t)
    return out


def mine_competitors(competitors=None, max_urls_per=6):
    """Return {competitor: [phrases]} mined from their public pages."""
    results = {}
    for comp in (competitors or COMPETITORS):
        host = re.sub(r"^https?://", "", comp["urls"][0]).split("/")[0]
        phrases = []
        fetched = 0
        for url in comp["urls"]:
            if fetched >= max_urls_per:
                break
            try:
                doc = _get(url)
            except Exception:
                continue
            if not doc:
                continue
            fetched += 1
            if url.endswith(".xml"):
                try:
                    root = ET.fromstring(doc)
                    locs = [e.text for e in root.iter()
                            if e.tag.endswith("loc") and e.text]
                    for loc in locs[:40]:
                        path = re.sub(r"[?#].*$", "", loc).rstrip("/")
                        slug = path.rsplit("/", 1)[-1]
                        if re.fullmatch(r"[a-z0-9][a-z0-9-]{7,}", slug) \
                                and not URL_SKIP.search(loc):
                            phrases.append(slug.replace("-", " "))
                except ET.ParseError:
                    pass
            else:
                phrases += _phrases_from_urls(doc, host)
                phrases += _phrases_from_headings(doc)
        # de-dupe preserving order
        seen, uniq = set(), []
        for p in phrases:
            if p not in seen:
                seen.add(p)
                uniq.append(p)
        results[comp["name"]] = {"phrases": uniq, "fetched": fetched,
                                 "kind": comp["kind"]}
    return results
