from django import template
import json

register = template.Library()

@register.filter
def get_item(dictionary, key):
    return dictionary.get(key)

@register.filter
def dict_get(dictionary, key):
    if dictionary is None:
        return None
    if key is None:
        return None
        
    # 1. Try key as-is
    value = dictionary.get(key)
    if value is not None:
        return value

    # 2. Try the key as string (covers string keys like "weight_5" when key is int)
    value = dictionary.get(str(key))
    if value is not None:
        return value
        
    # 3. Only attempt int conversion if the key looks numeric
    try:
        return dictionary.get(int(key))
    except (ValueError, TypeError):
        return None

@register.filter
def parse_json_compulsory(json_str):
    """Parse compulsory_subjects from pathway description JSON"""
    if not json_str:
        return []
    try:
        data = json.loads(json_str)
        return data.get('compulsory_subjects', [])
    except (json.JSONDecodeError, TypeError):
        return []

@register.filter
def dict_get_index(lst, index):
    try:
        return lst[int(index)]
    except (IndexError, ValueError, TypeError):
        return "-"

@register.filter
def split(value, arg):
    return value.split(arg)

@register.filter
def sum_balance(fees):
    if not fees:
        return 0
    return sum(fee.balance for fee in fees)

@register.filter
def get_stream_name(grades, stream_id):
    if not grades or not stream_id:
        return "N/A"
    for g in grades:
        for s in g.streams.all():
            if str(s.id) == str(stream_id):
                return s.name
    return "Unknown"

@register.filter
def get_subject_name(subjects, subject_id):
    if not subjects or not subject_id:
        return "N/A"
    for s in subjects:
        if str(s.id) == str(subject_id):
            return s.name
    return "Unknown"

@register.filter
def get_subject_scores(rankings, subject_id):
    """Extracts all scores for a specific subject from the rankings list."""
    if not rankings:
        return []
    scores = []
    for r in rankings:
        score = r.get('subject_results', {}).get(subject_id)
        if score is not None and score != "-":
            try:
                scores.append(float(score))
            except (ValueError, TypeError):
                continue
    return scores

@register.filter
def count_in_range(scores, range_str):
    """
    Counts how many scores fall within a specific range.
    Usage: {{ scores|count_in_range:"0,39" }}
    """
    if not scores or not range_str:
        return 0
    try:
        parts = range_str.split(',')
        min_val = float(parts[0])
        max_val = float(parts[1])
        return sum(1 for s in scores if min_val <= s <= max_val)
    except (ValueError, IndexError, TypeError):
        return 0
