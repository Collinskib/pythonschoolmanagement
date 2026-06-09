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
