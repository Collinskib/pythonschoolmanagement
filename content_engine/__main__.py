"""CLI: python3 -m content_engine <command>

Commands:
  sync            discover -> dedupe -> score -> push to site DB
  discover        same as sync --dry (writes .devin/content-intel/last-discovery.json)
  next            print the top pending opportunity from the site DB
  posts           list published posts via the site API
  check-article   run editorial quality gates on an HTML file
  linkmap         print internal-link targets for a topic string
  refresh-scan    decay analysis -> refresh work orders
  report          summarise the last discovery run + channel health
"""

import json
import sys

from . import (api_client, engine, linkmap, quality, refresh)


def _print_json(obj):
    print(json.dumps(obj, indent=1, default=str))


def cmd_sync(argv):
    dry = "--dry" in argv or "--no-push" in argv
    days = 90
    for i, a in enumerate(argv):
        if a == "--days" and i + 1 < len(argv):
            days = int(argv[i + 1])
    result = engine.discover(dry=dry, days=days)
    _print_json(result["report"])
    if result["pushed"]:
        print("pushed:", result["pushed"])
    if not dry:
        print(f"snapshots pushed: {result['snapshots']}")
    return 0 if not result["report"]["errors"] else 1


def cmd_next(argv):
    wt = None
    for i, a in enumerate(argv):
        if a == "--work-type" and i + 1 < len(argv):
            wt = argv[i + 1]
    try:
        _print_json(api_client.next_opportunity(wt))
        return 0
    except api_client.ApiError as e:
        print(f"API error: {e}", file=sys.stderr)
        return 1


def cmd_posts(argv):
    try:
        posts = api_client.list_posts()
    except api_client.ApiError as e:
        print(f"API error: {e}", file=sys.stderr)
        return 1
    for p in posts.get("posts", posts):
        print(f"{p.get('status','?'):9} {p.get('category',''):20} {p['slug']}")
    return 0


def cmd_check(argv):
    if not argv:
        print("usage: check-article <file.html> [--keyword K]",
              file=sys.stderr)
        return 2
    path = argv[0]
    kw = None
    for i, a in enumerate(argv):
        if a == "--keyword" and i + 1 < len(argv):
            kw = argv[i + 1]
    html = open(path).read()
    result = quality.check_article(html, {"primary_keyword": kw})
    print(quality.render_report(result))
    return 0 if result["passed"] else 1


def cmd_linkmap(argv):
    from .inventory import build_inventory
    topic = " ".join(argv) or "school fees"
    inv = build_inventory()
    lm = linkmap.build_linkmap(inv["posts"])
    for url, anchor in linkmap.link_targets(topic, lm):
        print(f"{url}  <-  {anchor}")
    return 0


def cmd_refresh_scan(argv):
    opps, meta = refresh.decay_scan(push="--push" in argv)
    _print_json(meta)
    for o in opps:
        print(f"- {o['key']} (score queued; target {o.get('target_url')})")
    return 0


def cmd_report(argv):
    from .state import load
    data = load("last-discovery.json", None)
    if not data:
        print("no discovery run recorded — run `sync --dry` first")
        return 1
    _print_json(data["report"])
    return 0


COMMANDS = {
    "sync": cmd_sync, "discover": lambda a: cmd_sync(a + ["--dry"]),
    "next": cmd_next, "posts": cmd_posts, "check-article": cmd_check,
    "linkmap": cmd_linkmap, "refresh-scan": cmd_refresh_scan,
    "report": cmd_report,
}


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__, file=sys.stderr)
        return 2
    return COMMANDS[argv[1]](argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
