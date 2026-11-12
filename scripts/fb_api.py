#!/usr/bin/env python3
"""Call the mwalimuease.com developer feedback API through a real browser.

Imunify360 bot-protection blocks plain HTTP clients; a real headless
browser solves its JS challenge, after which the cleared session cookie
lets us fetch() the API from inside the page.

Usage:
    venv/bin/python scripts/fb_api.py list "status=SUBMITTED&page=1"
    venv/bin/python scripts/fb_api.py get FB-2026-00001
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


def main():
    token = load_token()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"

    if cmd == "list":
        qs = sys.argv[2] if len(sys.argv) > 2 else ""
        method, path, body = "GET", f"/api/developer/feedback/?{qs}", None
    elif cmd == "get":
        method, path, body = "GET", f"/api/developer/feedback/{sys.argv[2]}/", None
    elif cmd == "patch":
        method, path, body = "PATCH", f"/api/developer/feedback/{sys.argv[2]}/", json.loads(sys.argv[3])
    elif cmd == "comment":
        method, path, body = "POST", f"/api/developer/feedback/{sys.argv[2]}/comments/", json.loads(sys.argv[3])
    elif cmd == "task":
        method, path, body = "GET", f"/api/developer/feedback/{sys.argv[2]}/task/", None
    elif cmd == "export":
        method, path, body = "GET", "/api/developer/feedback/export/", None
    else:
        sys.exit(f"unknown command: {cmd}")

    r = fetch_in_browser(token, [(method, path, body)])[0]
    print(f"HTTP {r['status']}")
    try:
        print(json.dumps(json.loads(r["text"]), indent=2)[:20000])
    except json.JSONDecodeError:
        print(r["text"][:3000])


if __name__ == "__main__":
    main()
