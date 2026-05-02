from django import template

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
    # Try the key as-is first (covers string keys like "weight_5")
    value = dictionary.get(str(key))
    if value is not None:
        return value
    # Only attempt int conversion if the key looks numeric
    try:
        return dictionary.get(int(key))
    except (ValueError, TypeError):
        return None
