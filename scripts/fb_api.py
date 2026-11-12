#!/usr/bin/env python3
"""Call the mwalimuease.com developer feedback API through a real browser.

Imunify360 bot-protection blocks plain HTTP clients; a real headless
browser solves its JS challenge, after which the cleared session cookie
lets us fetch() the API from inside the page.

Usage:
    venv/bin/python scripts/fb_api.py sync        # ONE request: fetch everything,
                                                  # cache to .feedback_cache.json
    venv/bin/python scripts/fb_api.py list        # reads cache when < 10 min old
    venv/bin/python scripts/fb_api.py get FB-2026-00001        # cached too
    venv/bin/python scripts/fb_api.py get FB-2026-00001 --fresh  # bypass cache
    venv/bin/python scripts/fb_api.py patch FB-2026-00001 '{"status": "UNDER_REVIEW"}'
    venv/bin/python scripts/fb_api.py comment FB-2026-00001 '{"body": "...", "is_internal": true}'
    venv/bin/python scripts/fb_api.py task FB-2026-00001
    venv/bin/python scripts/fb_api.py export
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "https://mwalimuease.com"
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
CACHE_PATH = Path(__file__).resolve().parent.parent / ".feedback_cache.json"
CACHE_TTL = 600  # seconds; pass --fresh to bypass


def load_cache():
    if not CACHE_PATH.exists():
        return None
    import time
    if time.time() - CACHE_PATH.stat().st_mtime > CACHE_TTL:
        return None
    try:
        return json.loads(CACHE_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def save_cache(payload):
    CACHE_PATH.write_text(json.dumps(payload, indent=2))
    try:
        CACHE_PATH.chmod(0o600)
    except OSError:
        pass


def cache_get(ref):
    data = load_cache()
    if not data:
        return None
    for fb in data.get("results", []):
        if fb.get("reference_id") == ref:
            return fb
    return None


def load_token():
    token = os.environ.get("FEEDBACK_DEV_API_TOKEN")
    if token:
        return token
    for line in ENV_PATH.read_text().splitlines():
        if line.startswith("FEEDBACK_DEV_API_TOKEN="):
            return line.split("=", 1)[1].strip()
    sys.exit("FEEDBACK_DEV_API_TOKEN not found in env or .env")


UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Imunify360's challenge checks navigator.webdriver, 'headless' in the UA /
# appVersion, zero outerWidth/Height, and empty navigator.languages — all of
# which stock headless Chromium fails. Spoof them so the challenge passes.
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(window, 'outerWidth', {get: () => 1366});
Object.defineProperty(window, 'outerHeight', {get: () => 768});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
"""


def _launch_browser(p):
    try:
        return p.chromium.launch(
            executable_path=os.path.expanduser("~/.local/bin/google-chrome"),
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
    except Exception:
        return p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )


def fetch_in_browser(token, calls):
    """Run [(method, path, body), ...] inside one browser session — avoids
    re-launching (and re-challenging Imunify360) per request."""
    with sync_playwright() as p:
        browser = _launch_browser(p)
        ctx = browser.new_context(user_agent=UA, viewport={"width": 1366, "height": 768})
        ctx.add_init_script(STEALTH_JS)
        page = ctx.new_page()
        page.goto(BASE + "/", wait_until="commit", timeout=60000)
        page.wait_for_timeout(3000)
        # Imunify360 challenge reloads the page after ~5s; wait until the
        # real site loads (challenge page has #outer-container).
        for _ in range(15):
            page.wait_for_timeout(2000)
            if page.locator("#outer-container").count() == 0:
                break
        results = page.evaluate(
            """async ([calls, base, token]) => {
                const sleep = ms => new Promise(r => setTimeout(r, ms));
                const out = [];
                for (const [method, path, body] of calls) {
                    let resp = null;
                    // Imunify rate-limits API calls; back off and retry on 403.
                    for (let attempt = 0; attempt < 4; attempt++) {
                        resp = await fetch(base + path, {
                            method,
                            headers: {
                                'Authorization': 'Bearer ' + token,
                                'Accept': 'application/json',
                                'Content-Type': 'application/json',
                            },
                            body: body ? JSON.stringify(body) : undefined,
                        });
                        if (resp.status !== 403) break;
                        await sleep(15000 * (attempt + 1));
                    }
                    out.push({status: resp.status, text: await resp.text()});
                    await sleep(4000);
                }
                return out;
            }""",
            [calls, BASE, token],
        )
        browser.close()
        return results


def _print_response(r):
    print(f"HTTP {r['status']}")
    try:
        print(json.dumps(json.loads(r["text"]), indent=2)[:20000])
    except json.JSONDecodeError:
        print(r["text"][:3000])


def main():
    args = [a for a in sys.argv[1:] if a != "--fresh"]
    fresh = "--fresh" in sys.argv
    cmd = args[0] if args else "list"

    # Cached reads: a fresh .feedback_cache.json answers without a browser.
    if not fresh:
        if cmd == "list":
            data = load_cache()
            if data is not None:
                print(f"(cached — {CACHE_PATH})")
                print(json.dumps(data, indent=2)[:20000])
                return
        elif cmd == "get":
            fb = cache_get(args[1])
            if fb is not None:
                print(f"(cached — {CACHE_PATH})")
                print(json.dumps(fb, indent=2)[:20000])
                return

    token = load_token()

    if cmd == "sync":
        # One request → full export of every submission with details,
        # saved locally. Subsequent list/get/task reads use the cache.
        r = fetch_in_browser(token, [("GET", "/api/developer/feedback/export/", None)])[0]
        if r["status"] != 200:
            _print_response(r)
            sys.exit(1)
        payload = json.loads(r["text"])
        save_cache(payload)
        print(f"Synced {payload['count']} submissions -> {CACHE_PATH}")
        for fb in payload.get("results", []):
            print(
                f"  {fb['reference_id']}  {fb['status']:<22} "
                f"{fb['category']:<8} {fb['title'][:60]}"
            )
        return

    if cmd == "list":
        qs = args[1] if len(args) > 1 else ""
        method, path, body = "GET", f"/api/developer/feedback/?{qs}", None
    elif cmd == "get":
        method, path, body = "GET", f"/api/developer/feedback/{args[1]}/", None
    elif cmd == "patch":
        method, path, body = "PATCH", f"/api/developer/feedback/{args[1]}/", json.loads(args[2])
    elif cmd == "comment":
        method, path, body = "POST", f"/api/developer/feedback/{args[1]}/comments/", json.loads(args[2])
    elif cmd == "task":
        method, path, body = "GET", f"/api/developer/feedback/{args[1]}/task/", None
    elif cmd == "export":
        method, path, body = "GET", "/api/developer/feedback/export/", None
    else:
        sys.exit(f"unknown command: {cmd}")

    _print_response(fetch_in_browser(token, [(method, path, body)])[0])


if __name__ == "__main__":
    main()
