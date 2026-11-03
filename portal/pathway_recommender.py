"""Grade 10 pathway recommendation for Junior School (Grade 7-9) students.

Analyses a JSS student's subject performance and recommends a senior-school
pathway (STEM / Social Sciences / Arts & Sports Science), the best-fitting
track, and a concrete subject combination from the pathway selector data.
"""
import re
from collections import defaultdict

from .models import SchoolEnabledPathway
from .pathway_selector import _load_combinations


def _norm(name):
    return re.sub(r'[^a-z0-9]+', ' ', (name or '').lower()).strip()


# JSS learning-area name fragments -> {pathway_code: affinity weight}
JSS_PATHWAY_AFFINITY = [
    ('integrated science', {'STEM': 3}),
    ('science and technology', {'STEM': 3}),
    ('general science', {'STEM': 3}),
    ('pre technical', {'STEM': 3}),
    ('mathematics', {'STEM': 2, 'SOCIAL_SCIENCES': 1}),
    ('mathematical', {'STEM': 2, 'SOCIAL_SCIENCES': 1}),
    ('computer', {'STEM': 2, 'SOCIAL_SCIENCES': 1, 'ARTS_SPORTS': 1}),
    ('agriculture', {'STEM': 2}),
    ('home science', {'STEM': 2}),
    ('social studies', {'SOCIAL_SCIENCES': 3}),
    ('geography', {'SOCIAL_SCIENCES': 3}),
    ('history', {'SOCIAL_SCIENCES': 3}),
    ('business studies', {'SOCIAL_SCIENCES': 3}),
    ('religious education', {'SOCIAL_SCIENCES': 2}),
    ('literature', {'SOCIAL_SCIENCES': 3}),
    ('fasihi', {'SOCIAL_SCIENCES': 3}),
    ('french', {'SOCIAL_SCIENCES': 2}),
    ('german', {'SOCIAL_SCIENCES': 2}),
    ('arabic', {'SOCIAL_SCIENCES': 2}),
    ('mandarin', {'SOCIAL_SCIENCES': 2}),
    ('english', {'SOCIAL_SCIENCES': 1}),
    ('kiswahili', {'SOCIAL_SCIENCES': 1}),
    ('creative arts', {'ARTS_SPORTS': 3}),
    ('music', {'ARTS_SPORTS': 3}),
    ('art and craft', {'ARTS_SPORTS': 3}),
    ('fine art', {'ARTS_SPORTS': 3}),
    ('sports', {'ARTS_SPORTS': 3}),
    ('physical and health', {'ARTS_SPORTS': 2}),
    ('physical education', {'ARTS_SPORTS': 2}),
    ('life skills', {}),
]

# Senior-school subject (normalized name) -> JSS learning-area fragments it feeds on.
SENIOR_FEEDERS = {
    'physics': ['integrated science', 'mathematics', 'science and technology'],
    'chemistry': ['integrated science', 'mathematics', 'science and technology'],
    'biology': ['integrated science', 'agriculture', 'science and technology'],
    'general science': ['integrated science', 'science and technology'],
    'aviation': ['pre technical', 'mathematics'],
    'building construction': ['pre technical'],
    'electricity': ['pre technical', 'integrated science'],
    'electrical technology': ['pre technical', 'integrated science'],
    'metal work': ['pre technical'],
    'metalwork': ['pre technical'],
    'power mechanics': ['pre technical'],
    'wood work': ['pre technical'],
    'woodwork': ['pre technical'],
    'media technology': ['computer', 'pre technical'],
    'marine fisheries': ['integrated science', 'agriculture'],
    'computer studies': ['computer'],
    'advanced computing': ['computer', 'mathematics'],
    'mathematical frameworks': ['mathematics'],
    'agriculture': ['agriculture'],
    'home science': ['home science', 'agriculture'],
    'history citizenship': ['social studies', 'history'],
    'geography': ['social studies', 'geography'],
    'business studies': ['business studies'],
    'accounting': ['business studies', 'mathematics'],
    'entrepreneurship': ['business studies'],
    'commerce': ['business studies'],
    'christian religious education': ['christian religious education', 'religious education'],
    'islamic religious education': ['islamic religious education', 'religious education'],
    'hindu religious education': ['hindu religious education', 'religious education'],
    'literature in english': ['english', 'literature'],
    'fasihi ya kiswahili': ['kiswahili', 'fasihi'],
    'indigenous language': ['kiswahili', 'social studies'],
    'indigenous languages': ['kiswahili', 'social studies'],
    'arabic': ['arabic', 'english'],
    'french': ['french', 'english'],
    'german': ['german', 'english'],
    'mandarine chinese': ['mandarin', 'english'],
    'mandarin chinese': ['mandarin', 'english'],
    'mandarin': ['mandarin', 'english'],
    'fine arts': ['creative arts', 'fine art', 'art and craft'],
    'fine art design': ['creative arts', 'fine art', 'art and craft'],
    'music dance': ['creative arts', 'music'],
    'theatre film': ['creative arts', 'music'],
    'sports recreation': ['physical and health', 'sports', 'creative arts'],
}

PATHWAY_LABELS = {
    'STEM': 'STEM (Science, Technology, Engineering & Mathematics)',
    'SOCIAL_SCIENCES': 'Social Sciences',
    'ARTS_SPORTS': 'Arts & Sports Science',
}


def subject_averages(marks):
    """{normalized subject name: {'name': display name, 'avg': pct}} from marks."""
    buckets = {}
    for m in marks:
        if not m.subject_id or m.score is None or m.score < 0:
            continue
        pct = (float(m.score) / m.max_score * 100) if m.max_score else 0
        key = _norm(m.subject.name)
        b = buckets.setdefault(key, {'name': m.subject.name, 'sum': 0.0, 'count': 0})
        b['sum'] += pct
        b['count'] += 1
    return {k: {'name': v['name'], 'avg': v['sum'] / v['count']} for k, v in buckets.items()}


def _pathway_weights(subject_key):
    """Affinity weights of one normalized JSS subject name toward each pathway."""
    weights = defaultdict(float)
    for fragment, affinities in JSS_PATHWAY_AFFINITY:
        if fragment in subject_key:
            for code, w in affinities.items():
                weights[code] += w
    return weights


def _score_pathways(subject_avgs):
    """Performance-weighted fit (0-100) for each pathway."""
    totals = defaultdict(float)
    weight_sums = defaultdict(float)
    for key, info in subject_avgs.items():
        for code, w in _pathway_weights(key).items():
            totals[code] += info['avg'] * w
            weight_sums[code] += w
    return {code: totals[code] / weight_sums[code] for code in weight_sums}


def _feeder_avg(senior_subject_name, subject_avgs):
    """Best matching JSS average for a senior subject, or None if unmapped."""
    key = _norm(senior_subject_name)
    feeders = SENIOR_FEEDERS.get(key)
    if not feeders:
        # try substring match both ways against the feeder map keys
        for map_key, frags in SENIOR_FEEDERS.items():
            if map_key in key or key in map_key:
                feeders = frags
                break
    if not feeders:
        return None
    best = None
    best_name = None
    for frag in feeders:
        for subj_key, info in subject_avgs.items():
            if frag in subj_key and (best is None or info['avg'] > best):
                best = info['avg']
                best_name = info['name']
    return (best, best_name) if best is not None else None


def _score_combination(subjects, subject_avgs, fallback):
    """Score a combination by the student's performance in feeder subjects."""
    scores = []
    for s in subjects:
        feeder = _feeder_avg(s, subject_avgs)
        scores.append(feeder[0] if feeder else fallback)
    return sum(scores) / len(scores) if scores else 0


def recommend_pathway(school, marks):
    """Recommend a senior pathway + track + subject combination for a JSS student.

    Returns None when there is nothing to base a recommendation on."""
    return recommend_from_averages(school, subject_averages(marks))


def recommend_from_averages(school, subject_avgs):
    """Same as recommend_pathway but takes pre-computed subject_averages() output."""
    if not subject_avgs:
        return None

    combinations = _load_combinations()
    if not combinations:
        return None

    # Restrict to pathways the school has enabled (all if none configured).
    enabled = set(
        SchoolEnabledPathway.objects.filter(school=school, enabled=True)
        .values_list('pathway__code', flat=True)
    )
    if enabled:
        combinations = {k: v for k, v in combinations.items() if k in enabled}
    if not combinations:
        return None

    overall_avg = sum(i['avg'] for i in subject_avgs.values()) / len(subject_avgs)

    # 1. Pathway scores from JSS subject affinities.
    pathway_scores = _score_pathways(subject_avgs)
    pathway_scores = {k: v for k, v in pathway_scores.items() if k in combinations}
    if not pathway_scores:
        return None

    ranked = sorted(pathway_scores.items(), key=lambda kv: kv[1], reverse=True)
    best_code, best_score = ranked[0]
    spread = best_score - (ranked[1][1] if len(ranked) > 1 else 0)
    confidence = 'High' if spread >= 8 else ('Moderate' if spread >= 3 else 'Low')

    # 2. Best combination across the whole pathway; its track wins.
    tracks = combinations[best_code]['tracks']
    best_track, best_combo, best_combo_score = None, None, -1
    for track_name, combos in tracks.items():
        for combo in combos:
            s = _score_combination(combo['subjects'], subject_avgs, overall_avg)
            if s > best_combo_score:
                best_track, best_combo, best_combo_score = track_name, combo, s

    # 3. Strengths feeding the recommendation.
    strengths = []
    for key, info in subject_avgs.items():
        w = _pathway_weights(key).get(best_code, 0)
        if w > 0:
            strengths.append({'subject': info['name'], 'avg': round(info['avg'], 1)})
    strengths.sort(key=lambda s: s['avg'], reverse=True)

    # 4. Reasons.
    reasons = []
    top = strengths[:3]
    if top:
        joined = ' and '.join(f"{s['subject']} ({s['avg']:.0f}%)" for s in top[:2])
        reasons.append(
            f"Strongest results are in {joined} — key foundations for the "
            f"{PATHWAY_LABELS.get(best_code, best_code)} pathway."
        )
    if best_combo:
        feeder_notes = []
        for s in best_combo['subjects']:
            f = _feeder_avg(s, subject_avgs)
            if f:
                feeder_notes.append(f"{s} ← {f[1]} ({f[0]:.0f}%)")
        if feeder_notes:
            reasons.append(
                f"Recommended combination {best_combo['code']} builds directly on: "
                + '; '.join(feeder_notes) + "."
            )
    if confidence == 'Low':
        reasons.append(
            "Performance is fairly balanced across learning areas — this "
            "recommendation is based on relative strengths; review the "
            "student's interests too."
        )
    if not strengths:
        reasons.append(
            "Could not match current subjects to pathway foundations — "
            "recommendation is based on the best available fit."
        )

    return {
        'pathway_code': best_code,
        'pathway_name': PATHWAY_LABELS.get(best_code, combinations[best_code]['name']),
        'track': best_track,
        'combination': best_combo,
        'score': round(best_score, 1),
        'confidence': confidence,
        'pathway_scores': [
            {'code': c, 'name': PATHWAY_LABELS.get(c, combinations[c]['name']),
             'score': round(s, 1)}
            for c, s in ranked
        ],
        'strengths': strengths[:5],
        'reasons': reasons,
    }
