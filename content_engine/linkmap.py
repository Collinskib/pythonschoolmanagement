"""Internal linking and cluster map — Phase 7.

build_linkmap(posts) groups live posts into intent clusters around the
strongest page per cluster (the pillar). link_targets(topic) gives the
writer 3-6 contextually related URLs so every new post links inward and
sideways without artificial stuffing.
"""

import re
from collections import defaultdict

from .dedupe import fingerprint, similarity, tokens
from .taxonomy import NEWS_PREFIX, SITE

CLUSTER_HEADS = [
    "school fees", "fee statement", "cbe", "report card", "timetable",
    "student records", "admission", "school management software",
    "teacher", "payroll", "register", "communication", "exam",
    "assessment", "nemis", "knec", "promotion", "election",
]

PRODUCT_PAGES = [
    f"{SITE}/", f"{SITE}/pricing/", f"{SITE}/brochure/",
    f"{SITE}/tools/", f"{SITE}/cbe-analyzer/",
    f"{SITE}/cbe-points-calculator/",
]


def _cluster_id(slug_text):
    toks = tokens(slug_text)
    best, hits = None, 0
    for head in CLUSTER_HEADS:
        h = len(toks & tokens(head))
        if h > hits:
            best, hits = head, h
    return best or "general"


def build_linkmap(posts):
    """posts: [{slug,url}] -> {cluster: [urls]} sorted by assumed strength."""
    clusters = defaultdict(list)
    for p in posts:
        text = p["slug"].replace("-", " ")
        clusters[_cluster_id(text)].append({"slug": p["slug"],
                                            "url": p["url"],
                                            "text": text})
    return dict(clusters)


def link_targets(topic, linkmap, limit=5):
    """Return [(url, anchor_suggestion)] for a new article on `topic`."""
    fp = fingerprint(topic)
    cid = _cluster_id(topic)
    cand = []
    for c, items in linkmap.items():
        for it in items:
            s = similarity(fp, fingerprint(it["text"]))
            boost = 0.15 if c == cid else 0
            cand.append((s + boost, it))
    cand.sort(key=lambda x: -x[0])
    out, seen_text = [], set()
    for s, it in cand:
        if s < 0.12 or it["text"] in seen_text:
            continue
        seen_text.add(it["text"])
        out.append((it["url"], it["text"]))
        if len(out) >= limit:
            break
    # always leave room for one product surface
    if "software" in tokens(topic) or "calculator" in tokens(topic) \
            or "analyzer" in tokens(topic):
        for u in (f"{SITE}/tools/", f"{SITE}/cbe-analyzer/",
                  f"{SITE}/cbe-points-calculator/"):
            if "cbe" in tokens(topic) or "school" in tokens(topic):
                out.append((u, u.rstrip("/").rsplit("/", 1)[-1]))
                break
    return out[:limit]
