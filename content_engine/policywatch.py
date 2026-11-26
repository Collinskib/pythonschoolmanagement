"""Official-source watch for Kenyan education policy changes.

Snapshots headline-like links from MoE / KNEC / TSC / KICD and diffs
against the stored snapshot. New items surface as time-sensitive
opportunities flagged `requires_verification` — never as facts.

These .go.ke domains are unreachable from CI runners at time of writing;
the module records per-source reachability and degrades silently.
"""

import re
import urllib.request

from . import state
from .taxonomy import POLICY_SOURCES

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(compatible; MwalimuContentEngine/1.0)"}
TIMEOUT = 15
SNAPSHOT = "policy-snapshot.json"

JUNK = re.compile(r"^(home|menu|search|login|#|javascript|read more|"
                  r"skip to|previous|next|older|newer)$", re.I)


def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "replace")


def _headlines(html):
    out = set()
    for m in re.findall(r"<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", html,
                        re.S | re.I):
        text = re.sub(r"<[^>]+>", " ", m[1])
        text = re.sub(r"\s+", " ", text).strip()
        if 4 <= len(text.split()) <= 18 and not JUNK.match(text):
            out.add(text[:160])
    return sorted(out)


def scan(sources=None):
    """Return {source: {headlines, new_since_last, reachable}}."""
    snap = state.load(SNAPSHOT, {})
    report = {}
    for src in (sources or POLICY_SOURCES):
        headlines = set()
        ok = False
        for url in src["urls"]:
            try:
                html = _get(url)
            except Exception:
                continue
            headlines |= set(_headlines(html))
            ok = True
        prev = set(snap.get(src["name"], []))
        report[src["name"]] = {
            "reachable": ok,
            "headlines": sorted(headlines),
            "new_since_last": sorted(headlines - prev),
        }
        if ok:
            snap[src["name"]] = sorted(headlines)
    state.save(SNAPSHOT, snap)
    return report
