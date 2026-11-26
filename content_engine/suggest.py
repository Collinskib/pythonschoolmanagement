"""Related-search and question discovery via Google autocomplete.

Public GET endpoint, no key. Polite delays, hard per-run budget, and
total failure is fine — autocomplete is a discovery amplifier, never
the sole channel.
"""

import json
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
ENDPOINT = "https://suggestqueries.google.com/complete/search"

QUESTION_PREFIXES = ("how", "what", "which", "can", "is", "when",
                     "where", "why", "does")


def suggest(query, timeout=10):
    """Return autocomplete completions for a query ([] on any failure)."""
    url = f"{ENDPOINT}?client=firefox&q={urllib.parse.quote(query)}"
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return data[1] if len(data) > 1 and isinstance(data[1], list) else []
    except Exception:
        return []


def expand_seeds(seeds, per_seed=2, budget=40, delay=0.15):
    """Expand seed phrases into related queries + question queries.

    Returns list of {query, source:'autocomplete', seed:str,
    is_question:bool}. `budget` caps HTTP calls.
    """
    out, calls = [], 0
    seen = set()
    for seed in seeds:
        variants = [seed]
        # Second-level expansion on the strongest variant keeps the
        # question tail long without exploding call count.
        if per_seed > 1:
            variants.append(f"{seed} kenya")
        for v in variants:
            if calls >= budget:
                return out
            calls += 1
            for s in suggest(v):
                q = s.strip().lower()
                if not q or q in seen or len(q) < 4:
                    continue
                seen.add(q)
                out.append({
                    "query": q, "source": "autocomplete", "seed": seed,
                    "is_question": q.split()[0] in QUESTION_PREFIXES,
                })
            time.sleep(delay)
    return out
