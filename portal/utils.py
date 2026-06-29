import difflib

def names_match(name_a: str, name_b: str, threshold: float = 0.85) -> tuple[bool, float]:
    """
    Return (is_match, score) for two name strings.
    Handles rearranged names like "Ann Chebet" vs "Chebet Ann"
    by comparing sorted tokens before falling back to fuzzy matching.
    """
    a = name_a.lower().strip()
    b = name_b.lower().strip()

    # Exact match
    if a == b:
        return True, 1.0

    # Token-sorted exact match  ← catches "Ann Chebet" == "Chebet Ann"
    a_tokens = sorted(a.split())
    b_tokens = sorted(b.split())
    if a_tokens == b_tokens:
        return True, 1.0

    # Fuzzy on sorted tokens (handles minor typos in rearranged names)
    token_ratio = difflib.SequenceMatcher(
        None, " ".join(a_tokens), " ".join(b_tokens)
    ).ratio()

    # Fuzzy on original order (handles same-order typos)
    raw_ratio = difflib.SequenceMatcher(None, a, b).ratio()

    score = max(token_ratio, raw_ratio)
    return score >= threshold, score
