"""Discovery orchestrator: channels -> dedupe -> score -> sync.

Channels (spec Phase 3):
  1. GSC query mining              -> real demand evidence
  2. Search-result/autocomplete    -> related searches + questions
  3. Competitor content-gap mining -> phrases competitors cover, we don't
  4. Official-source policy watch  -> time-sensitive, verify-required
  5. Published-performance feedback-> refresh/decay/CTR work orders
  6. Coverage-gap identification   -> taxonomy seeds with no coverage
"""

import datetime
import re

from . import (api_client, competitors, dedupe, google_data, inventory,
               policywatch, scoring, state, suggest)
from .taxonomy import PILLARS, POLICY_SOURCES

MIN_IMPRESSIONS = 2          # ignore 1-impression tail noise in GSC mining
MAX_SUGGEST_CALLS = 60

_NEWS_RE = re.compile(r"/news/([a-z0-9-]+)/?$")


def _pillar_for(text):
    best, hits = "edtech", 0
    toks = dedupe.tokens(text)
    for name, p in PILLARS.items():
        h = sum(len(toks & dedupe.tokens(s)) for s in p["seeds"])
        if h > hits:
            best, hits = name, h
    return best


def _feature_for(text):
    from .scoring import _FEATURE_HINTS
    toks = dedupe.tokens(text)
    best, hits = "", 0
    for feat, kws in _FEATURE_HINTS.items():
        h = len(toks & set(kws))
        if h > hits:
            best, hits = feat, h
    return best or "school management platform"


def _headline(query, work_type):
    q = query.strip()
    if re.match(r"^how to", q, re.I):
        return q[0].upper() + q[1:] + (" in Kenya" if "kenya" not in q.lower() else "")
    if work_type == "tool":
        base = q.title()
        return base if "kenya" in q.lower() else f"{base} for Kenyan Schools"
    if work_type == "commercial":
        return q.title()
    return q[0].upper() + q[1:] + (" — a Kenyan school guide" if "kenya" not in q.lower() else "")


def _mk(key, topic, channel, **kw):
    kw.setdefault("search_intent", dedupe.classify_intent(topic))
    kw.setdefault("work_type", dedupe.detect_work_type(topic))
    kw.setdefault("pillar", _pillar_for(topic))
    opp = {
        "key": dedupe.slugify_key(key), "topic": topic,
        "proposed_headline": kw.pop("headline", None)
        or _headline(topic, kw["work_type"]),
        "primary_keyword": kw.pop("primary_keyword", topic),
        "related_keywords": kw.pop("related_keywords", []),
        "search_intent": kw["search_intent"],
        "target_audience": kw.pop("audience",
                                  PILLARS[kw["pillar"]]["audience"]),
        "pillar": kw.pop("pillar"),
        "evidence": kw.pop("evidence", {}),
        "competitor_urls": kw.pop("competitor_urls", []),
        "content_gaps": kw.pop("content_gaps", ""),
        "work_type": kw.pop("work_type"),
        "product_feature": kw.pop("product_feature", _feature_for(topic)),
        "authoritative_sources": kw.pop("authoritative_sources", []),
        "requires_verification": kw.pop("requires_verification", False),
        "discovered_via": channel,
        "status": "discovered",
        "discovered_at": datetime.date.today().isoformat(),
    }
    return opp


# ---------------------------------------------------------------- channels

def ch_gsc(rows):
    """Channel 1+5: GSC queries -> gaps, striking-distance, refreshes."""
    opps = []
    queries = google_data.aggregate_queries(rows)
    for q in queries:
        if q["impressions"] < MIN_IMPRESSIONS:
            continue
        own_pages = [p for p in q["pages"] if "mwalimuease.com" in p]
        intent = dedupe.classify_intent(q["query"])
        wt = dedupe.detect_work_type(q["query"])
        if own_pages and q["position"] <= 3.5:
            continue  # owned — no new page
        if own_pages and q["position"] <= 15:
            # striking distance: the ranking page may deserve a refresh
            for p in own_pages:
                m = _NEWS_RE.search(p)
                if m:
                    opps.append(_mk(
                        f"refresh-{m.group(1)}",
                        f"Refresh '{m.group(1).replace('-', ' ')}' for query "
                        f"'{q['query']}'", "gsc-refresh",
                        work_type="refresh", pillar=_pillar_for(q["query"]),
                        search_intent=intent,
                        headline=f"Improve '{m.group(1).replace('-', ' ')}' "
                                 f"(ranks pos {q['position']:.0f} for "
                                 f"{q['impressions']} impressions/mo)",
                        primary_keyword=q["query"],
                        target_url=p,
                        evidence={"gsc_impressions": q["impressions"],
                                  "clicks": q["clicks"],
                                  "position": q["position"],
                                  "queries": [q["query"]],
                                  "own_pages": own_pages},
                        content_gaps="Page ranks but sits below the fold; "
                                     "tighten title/meta/body to the query."))
            continue
        # no own page or deep position -> content gap (or competitor capture)
        if intent == "navigational" and not own_pages:
            wt = "commercial"  # e.g. "cbeanalyzer" -> alternative page
        opps.append(_mk(
            q["query"], q["query"], "gsc", work_type=wt,
            search_intent=intent,
            evidence={"gsc_impressions": q["impressions"],
                      "clicks": q["clicks"], "position": q["position"],
                      "queries": [q["query"]], "own_pages": own_pages},
            content_gaps="Query has impressions but no dedicated page."
            if not own_pages else
            f"Own page ranks pos {q['position']:.0f} — gap between "
            "intent and page."))
    return opps


def ch_suggest(seed_map, existing_fps):
    """Channels 2+4: related searches & question discovery."""
    seeds = [s for p in PILLARS.values() for s in p["seeds"]]
    found = suggest.expand_seeds(seeds, per_seed=2,
                                 budget=MAX_SUGGEST_CALLS)
    opps, seen = [], set()
    for f in found:
        fp = dedupe.fingerprint(f["query"])
        if dedupe.is_duplicate(fp, existing_fps | seen, threshold=0.6):
            continue
        seen.add(fp)
        opps.append(_mk(
            f"s-{f['query']}", f["query"], "autocomplete",
            evidence={"suggested": True, "seed": f["seed"],
                      "is_question": f["is_question"]},
            related_keywords=[f["seed"]],
            content_gaps="Autocomplete demand signal; no measured "
                         "volume — validate in SERP before writing."))
    return opps


def ch_competitors(existing_fps):
    """Channel 3: phrases on competitor surfaces that we don't cover."""
    mined = competitors.mine_competitors()
    opps, seen = [], set()
    for name, data in mined.items():
        for phrase in data["phrases"]:
            fp = dedupe.fingerprint(phrase)
            if dedupe.is_duplicate(fp, existing_fps | seen, threshold=0.6):
                continue
            seen.add(fp)
            if len(phrase.split()) < 3:
                continue
            opps.append(_mk(
                f"c-{phrase}", phrase, f"competitor:{name}",
                competitor_urls=[f"https://{name}/"],
                evidence={"suggested": True, "competitor": name},
                content_gaps=f"Competitor {name} covers this; check whether "
                             "it maps to a real Kenyan-school query."))
    return opps


def ch_policy(scan_report):
    """Channel 5: new official-source headlines -> verify-required opps."""
    opps = []
    for name, data in scan_report.items():
        for h in data.get("new_since_last", [])[:5]:
            opps.append(_mk(
                f"policy-{name}-{h[:60]}", h, f"policy:{name}",
                requires_verification=True,
                authoritative_sources=[u for s in POLICY_SOURCES
                                       if s["name"] == name
                                       for u in s["urls"]],
                evidence={"suggested": True,
                          "source_unreachable": not data["reachable"]},
                content_gaps="New item on an official source — verify "
                             "before any policy claim is published."))
    return opps


def ch_coverage(existing_fps):
    """Channel 7: taxonomy seeds that live inventory doesn't cover."""
    opps = []
    for pname, p in PILLARS.items():
        for s in p["seeds"]:
            fp = dedupe.fingerprint(s)
            if dedupe.is_duplicate(fp, existing_fps, threshold=0.6):
                continue
            opps.append(_mk(
                f"seed-{s}", s, "coverage-seed", pillar=pname,
                audience=p["audience"],
                evidence={"suggested": True},
                content_gaps=f"Core pillar '{pname}' has no page for "
                             "this seed intent."))
    return opps


def ch_performance(page_rows, ga4_pages):
    """Channel 6/9: pages with demand but weak CTR -> title/meta refresh."""
    opps = []
    for p in page_rows:
        if p["impressions"] < 25 or p["clicks"] > 0:
            continue
        m = _NEWS_RE.search(p["page"])
        if not m or p["position"] > 12:
            continue
        q = p["queries"][0] if p["queries"] else m.group(1).replace("-", " ")
        opps.append(_mk(
            f"ctr-{m.group(1)}",
            f"CTR refresh '{m.group(1).replace('-', ' ')}'",
            "gsc-ctr", work_type="refresh", pillar=_pillar_for(q),
            headline=f"Rewrite title/meta for "
                     f"'{m.group(1).replace('-', ' ')}' "
                     f"({p['impressions']} imp, pos {p['position']:.0f}, "
                     "0 clicks)", primary_keyword=q, target_url=p["page"],
            evidence={"gsc_impressions": p["impressions"], "clicks": 0,
                      "position": p["position"], "queries": p["queries"],
                      "own_pages": [p["page"]]},
            content_gaps="Impressions without clicks — title/meta "
                         "promise doesn't match the query."))
    return opps


# ------------------------------------------------------------- orchestrate

def discover(dry=False, days=90, run_suggest=True, run_competitors=True,
             run_policy=True, push=True):
    """Run all channels; returns {opportunities, report, pushed}."""
    report = {"channels": {}, "errors": []}

    rows, err = google_data.gsc_query_pages(days=days, limit=1000)
    report["channels"]["gsc"] = {"rows": len(rows), "error": err}
    ga4_pages, err = google_data.ga4_top_pages(days=days)
    report["channels"]["ga4"] = {"pages": len(ga4_pages), "error": err}

    inv = inventory.build_inventory()
    report["channels"]["inventory"] = {"posts": len(inv["posts"]),
                                       "tools": len(inv["tools"])}
    existing_fps = set(inv["all_fps"])

    batches = []
    if rows:
        b = ch_gsc(rows)
        report["channels"]["gsc"]["opportunities"] = len(b)
        batches.append(b)
        # GSC-derived opps also claim intent space
        existing_fps |= {dedupe.fingerprint(o["topic"]) for o in b}
        b2 = ch_performance(google_data.aggregate_pages(rows), ga4_pages)
        report["channels"]["performance"] = {"opportunities": len(b2)}
        batches.append(b2)
    if run_suggest:
        b = ch_suggest(None, existing_fps)
        report["channels"]["autocomplete"] = {"opportunities": len(b)}
        batches.append(b)
        existing_fps |= {dedupe.fingerprint(o["topic"]) for o in b}
    if run_competitors:
        b = ch_competitors(existing_fps)
        report["channels"]["competitors"] = {"opportunities": len(b)}
        batches.append(b)
        existing_fps |= {dedupe.fingerprint(o["topic"]) for o in b}
    if run_policy:
        b = ch_policy(policywatch.scan())
        report["channels"]["policy"] = {"opportunities": len(b)}
        batches.append(b)
    b = ch_coverage(existing_fps)
    report["channels"]["coverage"] = {"opportunities": len(b)}
    batches.append(b)

    # flatten, drop dup keys, score
    seen_keys, opps = set(), []
    for batch in batches:
        for o in batch:
            if o["key"] not in seen_keys:
                seen_keys.add(o["key"])
                opps.append(o)

    coverage = {}
    for p in inv["posts"]:
        pl = _pillar_for(p["slug"].replace("-", " "))
        coverage[pl] = coverage.get(pl, 0) + 1
    opps = scoring.score_all(opps, coverage)
    report["total"] = len(opps)
    report["top10"] = [{"key": o["key"], "score": o["priority_score"],
                        "via": o["discovered_via"]}
                       for o in opps[:10]]

    snapshots = []
    for p in google_data.aggregate_pages(rows):
        snapshots.append({
            "page": p["page"], "date": datetime.date.today().isoformat(),
            "clicks": p["clicks"], "impressions": p["impressions"],
            "ctr": round(p["clicks"] / p["impressions"], 4)
            if p["impressions"] else 0,
            "position": round(p["position"], 1), "queries": p["queries"]})

    pushed = None
    if push and not dry:
        try:
            pushed = api_client.sync_opportunities(opps, snapshots)
        except api_client.ApiError as e:
            report["errors"].append(f"sync failed: {e}")
            state.save("sync-outbox.json",
                       {"opportunities": opps, "snapshots": snapshots})
    elif dry:
        state.save("last-discovery.json",
                   {"opportunities": opps[:50], "report": report})
    return {"opportunities": opps, "report": report,
            "pushed": pushed, "snapshots": len(snapshots)}
