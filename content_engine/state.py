"""Small JSON state store under .devin/content-intel/.

Committed by the daily agent run so state survives ephemeral runners.
Only durable-but-small things live here: policy snapshots, sync history.
The opportunity database itself lives on the site (portal DB).
"""

import json
import os

STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), ".devin", "content-intel")


def _path(name):
    os.makedirs(STATE_DIR, exist_ok=True)
    return os.path.join(STATE_DIR, name)


def load(name, default):
    try:
        with open(_path(name)) as f:
            return json.load(f)
    except Exception:
        return default


def save(name, data):
    p = _path(name)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, p)
