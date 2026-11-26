"""Opportunity scoring rubric — Phase 4.

Every criterion scores 0..weight. Unknowns stay null in `evidence` and
score a conservative mid/low value — we never invent volumes or
difficulty. Overall = weighted sum, normalised to 0..100.
"""

import datetime

from .dedupe import classify_intent, tokens
from .taxonomy import KENYA_MARKERS, PILLARS, SEASONS, WORK_TYPES

WEIGHTS = {
    "search_demand": 25,       # measured impressions / suggestion depth
    "gsc_evidence": 15,        # striking distance / gap on our own SERP data
    "kenya_relevance": 15,     # audience + local marker match
    "commercial_intent": 12,   # closer-to-purchase intent
    "competition": 10,         # best when no dedicated own/competitor page
    "content_gap": 8,          # pillar coverage is thin
    "business_relevance": 10,  # product tie-in strength
    "original_value": 5,       # tools/resources deliver unique value
}

_INTENT_SCORE = {"commercial": 1.0, "transactional": 0.9,
                 "informational": 0.55, "navigational": 0.3}

_FEATURE_HINTS = {
    "fees": {"fee", "fees", "payment", "payments", "bursar", "arrears",
             "receipt", "receipts", "statement", "mpesa", "paybill",
             "balance", "ledger", "reconciliation"},
    "marks_reports": {"cbe", "assessment", "marks", "report", "card",
                      "grading", "points", "kjsea", "kpsea", "kssea",
                      "analyzer", "analyser", "merit"},
    "records_admin": {"student", "students", "admission", "register",
                      "records", "nemis", "promotion", "clearance",
                      "inventory", "staff", "timetable", "attendance"},
    "software": {"software", "system", "digital", "automation", "cloud",
                 "app", "platform", "tool"},
    "payroll": {"payroll", "payslip", "deduction", "sha", "nssf", "kra",
                "paye"},
}


def _demand_score(opp):
    imp = opp.get("evidence", {}).get("gsc_impressions")
    if imp is None:
        # no measured demand — autocomplete still saw it: weak signal
        return 4 if opp.get("evidence", {}).get("suggested") else 1
    if imp >= 1000:
        return 25
    if imp >= 300:
        return 20
    if imp >= 100:
        return 15
    if imp >= 30:
        return 10
    if imp > 0:
        return 6
    return 1


def _gsc_evidence_score(opp):
    ev = opp.get("evidence", {})
    pos = ev.get("position")
    own_pages = ev.get("own_pages") or []
    if pos is None and ev.get("gsc_impressions") is None:
        return 5  # no SERP evidence at all
    if own_pages:
        if pos and pos <= 3.5:
            return 2   # already owned — don't make another page
        if pos and pos <= 12:
            return 13  # striking distance — best ROI
        return 9
    # impressions exist but no dedicated page → true gap
    return 11 if ev.get("gsc_impressions", 0) > 0 else 5


def _kenya_score(opp):
    toks = tokens(" ".join([
        opp.get("topic", ""), opp.get("primary_keyword", ""),
        " ".join(opp.get("related_keywords") or []),
    ]))
    hits = len(toks & KENYA_MARKERS)
    aud = (opp.get("target_audience") or "").lower()
    aud_hits = sum(1 for a in ("school", "teacher", "bursar", "principal",
                             "administrator", "owner", "headteacher")
                   if a in aud)
    s = min(15, hits * 3 + aud_hits * 4)
    return s if (hits or aud_hits) else 4


def _commercial_score(opp):
    intent = opp.get("search_intent") or classify_intent(
        opp.get("primary_keyword") or opp.get("topic", ""))
    return round(WEIGHTS["commercial_intent"]
                 * _INTENT_SCORE.get(intent, 0.5))


def _competition_score(opp):
    ev = opp.get("evidence", {})
    if ev.get("own_pages"):
        return 3  # we'd compete with ourselves
    comp = opp.get("competitor_urls") or []
    if comp:
        return 5  # competitor covers it — room but contested
    return 8 if ev.get("gsc_impressions") else 6


def _gap_score(opp, coverage):
    pillar = opp.get("pillar")
    if not pillar:
        return 4
    covered = coverage.get(pillar, 0)
    if covered == 0:
        return 8
    if covered <= 3:
        return 6
    if covered <= 8:
        return 4
    return 2


def _business_score(opp):
    toks = tokens(opp.get("topic", "") + " "
                  + (opp.get("primary_keyword") or ""))
    feat = opp.get("product_feature") or ""
    if feat:
        return 10
    hits = sum(len(toks & set(v)) for v in _FEATURE_HINTS.values())
    return min(10, 3 + hits * 2)


def _original_value_score(opp):
    if opp.get("work_type") in ("tool", "resource"):
        return 5
    if opp.get("authoritative_sources"):
        return 4
    return 2


def _seasonal_boost(opp, today=None):
    today = today or datetime.date.today()
    toks = tokens(" ".join([
        opp.get("topic", ""), opp.get("primary_keyword", ""),
        " ".join(opp.get("related_keywords") or []),
    ]))
    for s in SEASONS:
        lo, hi = s["months"]
        in_season = lo <= hi and lo <= today.month <= hi \
            or lo > hi and (today.month >= lo or today.month <= hi)
        if in_season and toks & s["keywords"]:
            return 1.15, s["name"]
    return 1.0, None


def score(opp, coverage=None, today=None):
    """Score one opportunity dict. Mutates scores/priority_score fields."""
    coverage = coverage or {}
    parts = {
        "search_demand": _demand_score(opp),
        "gsc_evidence": _gsc_evidence_score(opp),
        "kenya_relevance": _kenya_score(opp),
        "commercial_intent": _commercial_score(opp),
        "competition": _competition_score(opp),
        "content_gap": _gap_score(opp, coverage),
        "business_relevance": _business_score(opp),
        "original_value": _original_value_score(opp),
    }
    boost, season = _seasonal_boost(opp, today)
    total = sum(parts.values()) * boost
    opp["scores"] = {k: {"score": v, "of": WEIGHTS[k]}
                     for k, v in parts.items()}
    if season:
        opp["scores"]["seasonal_boost"] = {"season": season, "x": boost}
    opp["priority_score"] = round(total, 1)
    return opp


def score_all(opps, coverage=None, today=None):
    return sorted((score(o, coverage, today) for o in opps),
                  key=lambda o: -o["priority_score"])
