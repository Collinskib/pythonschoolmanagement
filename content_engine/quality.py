"""Deterministic editorial gates — Phase 6 quality engine.

check_article(html, meta) -> {passed, checks:[{id, ok, severity, detail}]}.
An article publishes only when every 'block' check passes. 'warn'
checks are reported but don't stop publication.
"""

import re

MIN_WORDS = 900
MIN_H2 = 3
MIN_INTERNAL_LINKS = 3
MAX_KEYWORD_DENSITY = 0.03

BANNED_PHRASES = [
    "in today's fast-paced world", "in today's digital age",
    "in conclusion", "it is important to note", "look no further",
    "game changer", "game-changer", "delve into", "unlock the power",
    "revolutionize", "revolutionise", "seamless experience",
    "whether you're a seasoned", "taking your school to the next level",
    "the world of", "ever wondered how", "buckle up", "dive in",
    "say goodbye to", "supercharge", "at the end of the day",
    "without further ado", "in a nutshell", "the bottom line is",
]

FABRICATION_PATTERNS = [
    (r"\baccording to (a |the )?(recent )?(study|survey|research|report)\b"
     r"(?!.*\[[a-z]+\])", "unsourced-study-claim"),
    (r"\b\d+(\.\d+)?% of (schools|teachers|students|principals)\b",
     "unsourced-statistic"),
    (r"as of (20\d\d),? it (is|was) (required|mandatory)",
     "unverified-policy-claim"),
]


def _text(html):
    t = re.sub(r"<script.*?</script>", " ", html, flags=re.S | re.I)
    t = re.sub(r"<style.*?</style>", " ", t, flags=re.S | re.I)
    return re.sub(r"<[^>]+>", " ", t)


def check_article(html, meta=None):
    meta = meta or {}
    checks = []

    def add(cid, ok, severity, detail):
        checks.append({"id": cid, "ok": bool(ok),
                       "severity": severity, "detail": detail})

    text = _text(html)
    words = len(text.split())

    add("length", words >= MIN_WORDS, "block",
        f"{words} words (min {MIN_WORDS})")

    h2s = re.findall(r"<h2[^>]*>(.*?)</h2>", html, re.S | re.I)
    add("structure-h2", len(h2s) >= MIN_H2, "block",
        f"{len(h2s)} H2 sections (min {MIN_H2})")

    add("h1-absent", not re.search(r"<h1[\s>]", html, re.I), "block",
        "template renders the H1 — body must not add one")

    imgs = re.findall(r"<img[^>]*>", html, re.I)
    imgs_ok = all(re.search(r'alt="[^"]{8,}"', i, re.I) for i in imgs)
    add("image-present", len(imgs) >= 1, "block",
        f"{len(imgs)} images (min 1)")
    add("image-alt", imgs_ok if imgs else False, "block",
        "every <img> needs descriptive alt text")

    links = re.findall(r'<a[^>]+href="([^"]+)"', html, re.I)
    internal = [l for l in links if l.startswith("/")
                or "mwalimuease.com" in l]
    add("internal-links", len(internal) >= MIN_INTERNAL_LINKS, "block",
        f"{len(internal)} internal links (min {MIN_INTERNAL_LINKS})")

    add("faq", re.search(r"<h[23][^>]*>[^<]*faq|frequently asked", html,
                         re.I) is not None
        or text.lower().count("faq") >= 1, "warn",
        "no FAQ section detected")

    add("cta", re.search(r"mwalimu\s+ease", text, re.I) is not None,
        "block", "no Mwalimu Ease mention/CTA found")

    lower = text.lower()
    hits = [p for p in BANNED_PHRASES if p in lower]
    add("banned-phrases", not hits, "block",
        f"banned phrases: {hits}" if hits else "clean")

    fab = []
    for pat, name in FABRICATION_PATTERNS:
        if re.search(pat, lower):
            fab.append(name)
    add("fabrication-risk", not fab, "block",
        f"unverifiable claim patterns: {fab}" if fab else "clean")

    kw = (meta.get("primary_keyword") or "").lower().strip()
    if kw and words:
        density = lower.count(kw) / (words / 100)
        add("keyword-density", density < MAX_KEYWORD_DENSITY * 100,
            "warn", f"'{kw}' ~{density:.1f}% of words")
    else:
        add("keyword-density", True, "warn", "no keyword supplied")

    add("sources", re.search(r"sources?|references", text, re.I)
        is not None, "warn", "no sources/references section detected")

    add("stepwise", re.search(r"<ol[\s>]|step\s*\d|first\b.{0,40}then\b",
                              html, re.I) is not None, "warn",
        "no step-by-step structure detected")

    passed = all(c["ok"] for c in checks if c["severity"] == "block")
    return {"passed": passed, "checks": checks,
            "summary": f"{sum(c['ok'] for c in checks)}/{len(checks)} "
                       "checks ok"}


def render_report(result):
    lines = []
    for c in result["checks"]:
        mark = "PASS" if c["ok"] else ("FAIL" if c["severity"] == "block"
                                       else "warn")
        lines.append(f"[{mark:4}] {c['id']:18} {c['detail']}")
    lines.append(f"=> {'PUBLISHABLE' if result['passed'] else 'BLOCKED'} "
                 f"({result['summary']})")
    return "\n".join(lines)
