import difflib
import re
from urllib.parse import quote


def normalize_ke_phone(phone):
    """Return the phone as international-format digits (e.g. '2547…') or ''.

    Accepts '07…', '+254 7…', '2547…' and bare '7…'/'1…' local numbers.
    Returns '' when nothing usable remains.
    """
    digits = re.sub(r'[^\d]', '', phone or '')
    if not digits:
        return ''
    if digits.startswith('254'):
        return digits
    if digits.startswith('0'):
        rest = digits.lstrip('0')
        if not rest:
            return ''
        return '254' + rest if not rest.startswith('254') else rest
    if len(digits) == 9 and digits[0] in '17':
        return '254' + digits
    return digits


def sms_link(phone, message):
    """Device-level SMS compose link (opens the phone's messaging app)."""
    intl = normalize_ke_phone(phone)
    if not intl:
        return ''
    return f'sms:{intl}?body={quote(message)}'


def normalized_phone_list(phones):
    """Normalize + dedupe a phone iterable, preserving order."""
    out = []
    seen = set()
    for phone in phones or []:
        intl = normalize_ke_phone(phone)
        if intl and intl not in seen:
            seen.add(intl)
            out.append(intl)
    return out


def bulk_sms_link(phones, message):
    """Device-level multi-recipient SMS compose link.

    Android SMS apps accept comma-separated recipients in an sms: URI. This is
    still a compose action on the staff member's own phone — the platform does
    not send SMS server-side or expose one parent's message to another parent.
    """
    recipients = normalized_phone_list(phones)
    if not recipients:
        return ''
    return f'sms:{",".join(recipients)}?body={quote(message)}'


def whatsapp_link(phone, message):
    """wa.me click-to-chat link, or '' when the number can't be normalized."""
    intl = normalize_ke_phone(phone)
    if not intl:
        return ''
    return f'https://wa.me/{intl}?text={quote(message)}'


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
