"""Content refresh & performance-feedback workflow — Phase 9.

Decay detection without waiting weeks: compare the 7-day impressions/day
rate against the 28-day rate. A page falling >threshold gets a refresh
work order; a page rising gets left alone (rule: don't rewrite winners).
"""

import datetime

from . import api_client, engine, google_data
from .taxonomy import NEWS_PREFIX

DECAY_THRESHOLD = 0.30   # 30% drop in daily impressions rate
RISE_IGNORE = 0.30       # >30% growth -> performing, don't touch


def _daily_rate(rows):
    agg = google_data.aggregate_pages(rows)
    return {p["page"]: p["impressions"] for p in agg}


def decay_scan(short_days=7, long_days=28, push=True):
    """Return refresh opportunities for decaying pages."""
    short_rows, e1 = google_data.gsc_query_pages(days=short_days)
    long_rows, e2 = google_data.gsc_query_pages(days=long_days)
    if not long_rows:
        return [], {"error": e2 or e1 or "no gsc data"}

    s_rate = {p: i / short_days for p, i in _daily_rate(short_rows).items()}
    l_rate = {p: i / long_days for p, i in _daily_rate(long_rows).items()}

    opps = []
    for page, lrate in l_rate.items():
        if NEWS_PREFIX not in page or lrate < 0.5:
            continue
        srate = s_rate.get(page, 0.0)
        if lrate - srate <= 0:
            continue
        change = (lrate - srate) / lrate
        if change < DECAY_THRESHOLD or -change > RISE_IGNORE:
            continue
        m = engine._NEWS_RE.search(page)
        slug = m.group(1) if m else page.rstrip("/").rsplit("/", 1)[-1]
        opps.append(engine._mk(
            f"decay-{slug}",
            f"Refresh decaying page '{slug.replace('-', ' ')}'",
            "gsc-decay", work_type="refresh",
            pillar=engine._pillar_for(slug.replace("-", " ")),
            headline=f"Refresh '{slug.replace('-', ' ')}' "
                     f"(impressions/day down {change:.0%})",
            primary_keyword=slug.replace("-", " "),
            target_url=page,
            evidence={"impressions_per_day_7d": round(srate, 2),
                      "impressions_per_day_28d": round(lrate, 2),
                      "decay": round(change, 3),
                      "own_pages": [page]},
            content_gaps="Traffic decaying; refresh facts, title, "
                         "internal links and expand thin sections."))

    if push and opps:
        try:
            api_client.sync_opportunities(opps, snapshots=[])
        except api_client.ApiError:
            pass
    return opps, {"short": short_days, "long": long_days,
                  "candidates": len(opps)}
