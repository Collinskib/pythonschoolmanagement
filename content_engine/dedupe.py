"""Intent-level deduplication.

Two items are duplicates when they target the same *search intent*, not
when they share a title. A fingerprint is the normalised content token
set; similarity is Jaccard on tokens plus a shared-head-noun heuristic.
"""

import re
import unicodedata

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "how", "in", "is", "it", "its", "of", "on", "or", "that", "the",
    "to", "what", "when", "where", "which", "who", "why", "with",
    "your", "you", "we", "our", "their", "this", "these", "those",
    "do", "does", "did", "can", "could", "should", "would", "will",
    "i", "vs", "versus", "using", "use", "guide", "step", "steps",
    # Geography is constant (Kenya market) — dropping it keeps
    # "fee statement" and "fee statement kenya" as the same intent.
    "kenya", "kenyan",
}

# Tokens that change intent even when the rest overlaps — never dropped.
INTENT_PREFIXES = ("how to", "what is", "best", "free", "template",
                   "calculator", "generator", "example", "sample",
                   "vs", "versus", "alternative", "price", "pricing",
                   "cost", "download", "meaning", "explained", "checklist")


def normalize(text):
    """Lowercase, strip accents/punctuation, collapse spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = text.encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def tokens(text):
    return {t for t in normalize(text).split() if t not in STOPWORDS and len(t) > 1}


def intent_markers(text):
    """Signal words that determine the SERP intent of a phrase."""
    n = normalize(text)
    marks = set()
    for m in INTENT_PREFIXES:
        if re.search(rf"\b{re.escape(normalize(m))}\b", n):
            marks.add(normalize(m))
    if re.search(r"\bhow\b", n):
        marks.add("how to")
    return marks


def fingerprint(text):
    """Intent signature = content tokens + intent markers."""
    toks = tokens(text)
    return frozenset(toks | {f"~{m}" for m in intent_markers(text)})


def similarity(a, b):
    """Jaccard similarity of two token sets (0..1)."""
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if not inter:
        return 0.0
    return inter / len(a | b)


def is_duplicate(new_fp, existing_fps, threshold=0.55):
    """True when new_fp is too close to any existing fingerprint.

    High bar on purpose: the cost of a cannibal page is worse than the
    cost of skipping a marginal topic.
    """
    for fp in existing_fps:
        if similarity(new_fp, fp) >= threshold:
            return True
    return False


def best_match(new_fp, existing_fps):
    """Return (similarity, fingerprint) of the closest existing item."""
    best = (0.0, None)
    for fp in existing_fps:
        s = similarity(new_fp, fp)
        if s > best[0]:
            best = (s, fp)
    return best


def slugify_key(text, maxlen=140):
    """Deterministic opportunity key from a query/topic string."""
    s = normalize(text).replace(" ", "-")
    s = re.sub(r"-+", "-", s).strip("-")
    return s[:maxlen].strip("-") or "untitled"


def classify_intent(text):
    """Rough intent label for a query/topic."""
    n = normalize(text)
    toks = set(n.split())
    if {"vs", "versus", "alternative", "alternatives", "compare",
        "comparison", "best", "review", "reviews", "pricing", "price",
        "cost", "cheap", "affordable"} & toks:
        return "commercial"
    if {"calculator", "generator", "template", "download", "maker",
        "checker", "tool", "printable", "worksheet"} & toks:
        return "transactional"
    if re.search(r"\b(login|sign in|portal|app download|website)\b", n):
        return "navigational"
    return "informational"


def detect_work_type(text):
    """Map a topic/query to a production workflow type."""
    n = normalize(text)
    toks = set(n.split())
    if {"calculator", "generator", "checker", "maker", "tool", "analyzer",
        "analyser", "planner", "tracker"} & toks:
        return "tool"
    if {"template", "sample", "example", "printable", "form", "checklist",
        "format", "letter", "register", "spreadsheet"} & toks:
        return "resource"
    if classify_intent(text) == "commercial":
        return "commercial"
    return "article"
