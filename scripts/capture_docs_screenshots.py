"""Capture docs screenshots with Playwright — manifest-driven.

Run with the dev server already running:

    venv/bin/python manage.py runserver 127.0.0.1:8010 --noreload &

Then:

    python scripts/capture_docs_screenshots.py                # all manifest shots
    python scripts/capture_docs_screenshots.py --only finance # names containing 'finance'
    python scripts/capture_docs_screenshots.py --list         # print the manifest
    python scripts/capture_docs_screenshots.py --crawl        # + crawl every nav link
    python scripts/capture_docs_screenshots.py --base http://127.0.0.1:9000

Shots live in scripts/docs_manifest.py (edit there — names must match the
{'img': '...'} blocks in portal/docs_content.py). Output: static/docs/<name>.webp

Crawl mode visits the seed pages, collects every internal link and screenshots
each page not already in the manifest into static/docs/_crawl/ — instant
coverage of index/list pages; it also prints manifest stubs you can paste in.

Requires: pip install playwright pillow && playwright install chromium
"""
import argparse
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import django
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.settings')
django.setup()

sys.path.insert(0, str(Path(__file__).resolve().parent))
from docs_manifest import SHOTS, ROLES  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / 'static' / 'docs'
OUT.mkdir(parents=True, exist_ok=True)

VIEWPORT = {'width': 1280, 'height': 800}

HIDE_CSS = """
.mobile-topbar, .mn-close { display: none !important; }
"""

# crawl: never follow links that mutate state or return binary
CRAWL_DENY = (
    'logout', 'delete', 'revert', 'unpublish', 'archive', 'toggle', 'action',
    'reset', '/api/', '/admin/', '/accounts/', 'download', 'export', '.pdf',
    '.xlsx', 'print', 'send/', 'seed', 'punch', 'unlock', 'quickfix', 'move/',
    'cancel', 'reject', 'approve', 'decide', 'fulfil', 'waive', 'reopen',
    '/exam/', '/vote/', '/v/', 'word', 'save/', 'mark/', 'assign/', 'bulk-',
)

CRAWL_SEEDS = [
    '/dashboard/', '/students/', '/teachers/', '/finance/', '/timetable/',
    '/library/', '/reports/', '/parents/', '/support-staff/', '/clearance/',
    '/admissions/', '/assessments/library/papers/', '/certificates/manage/',
    '/health/', '/meals/', '/payroll/', '/elections/', '/notifications/',
]


def make_png_webp(page, name):
    png = OUT / f'{name}.png'
    png.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(png), full_page=False)
    try:
        from PIL import Image
        Image.open(png).convert('RGB').save(png.with_suffix('.webp'), 'WEBP', quality=80)
        png.unlink()
        out = png.with_suffix('.webp')
    except ImportError:
        out = png  # no pillow — keep the png
    return out


def run_actions(page, actions):
    for a in actions:
        kind = a[0]
        if kind == 'click':
            page.click(a[1], timeout=4000)
        elif kind == 'fill':
            page.fill(a[1], a[2])
        elif kind == 'press':
            page.press(a[1], a[2])
        elif kind == 'hover':
            page.hover(a[1])
        elif kind == 'select':
            page.select_option(a[1], a[2])
        elif kind == 'wait':
            page.wait_for_timeout(a[1])
        elif kind == 'waitfor':
            page.wait_for_selector(a[1], timeout=5000)
        elif kind == 'eval':
            page.evaluate(a[1])
        else:
            raise ValueError(f'unknown action {a!r}')


def login(ctx, base, role):
    """Log a role in via an API post (avoids redirects). Returns True on success."""
    cred = ROLES[role]
    page = ctx.new_page()
    page.goto(base + '/', wait_until='domcontentloaded')
    page.evaluate("localStorage.setItem('cookie_consent','true')")
    page.goto(base + '/login/', wait_until='domcontentloaded')
    csrf = next((c['value'] for c in ctx.cookies() if c['name'] == 'csrftoken'), None)
    resp = ctx.request.post(base + '/login/', form={
        'csrfmiddlewaretoken': csrf,
        'username': cred['username'],
        'password': cred['password'],
        'school_code': cred['school_code'],
    }, headers={'Referer': base + '/login/'}, max_redirects=0)
    if resp.status not in (301, 302):
        print(f'LOGIN FAILED for role {role} — status {resp.status}')
        return None
    return page


def capture_shot(page, base, shot):
    url = shot.get('url')
    if url:
        page.goto(base + url, wait_until='networkidle')
    if shot.get('actions'):
        run_actions(page, shot['actions'])
        page.wait_for_load_state('networkidle')
    try:
        page.add_style_tag(content=HIDE_CSS)
    except Exception:
        pass
    page.wait_for_timeout(600)
    out = make_png_webp(page, shot['name'])
    print('saved', shot['name'], '->', out.name)


def crawl(ctx, base, page, already):
    """Screenshot every internal GET page reachable from the seed pages."""
    seen = set()
    todo = list(CRAWL_SEEDS)
    while todo:
        url = todo.pop(0)
        path = urlparse(url).path
        if path in seen or path in already:
            continue
        seen.add(path)
        try:
            page.goto(base + url, wait_until='networkidle', timeout=15000)
        except Exception as exc:
            print('CRAWL FAIL', url, exc.__class__.__name__)
            continue
        slug = path.strip('/').replace('/', '_') or 'index'
        try:
            page.add_style_tag(content=HIDE_CSS)
            page.wait_for_timeout(400)
            make_png_webp(page, f'_crawl/{slug}')
            print('crawled', path)
        except Exception as exc:
            print('CRAWL FAIL shot', path, exc)
            continue
        # harvest more links from this page
        try:
            hrefs = page.eval_on_selector_all(
                'a[href]', 'els => els.map(e => e.getAttribute("href"))')
        except Exception:
            hrefs = []
        for h in hrefs:
            if not h or not h.startswith('/') or h.startswith('//'):
                continue
            p = urlparse(h).path
            if p in seen or p in already:
                continue
            if any(d in p for d in CRAWL_DENY):
                continue
            todo.append(p)
    print(f'crawl done — {len(seen)} pages under static/docs/_crawl/')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default='http://127.0.0.1:8010')
    ap.add_argument('--only', help='substring filter on shot names')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--crawl', action='store_true', help='crawl nav links after manifest shots')
    ap.add_argument('--crawl-only', action='store_true')
    args = ap.parse_args()

    shots = SHOTS
    if args.only:
        shots = [s for s in shots if args.only in s['name']]
    if args.list:
        for s in shots:
            print(f"{s['name']:35} {s.get('url') or '(actions only)'}")
        return

    from playwright.sync_api import sync_playwright

    # setup wizard shot needs has_completed_setup=False during capture
    flip_user = None
    if any(s.get('setup_flip') for s in shots):
        from portal.models import User
        cred = ROLES['admin']
        try:
            u = User.objects.get(username=cred['username'])
            flip_user = (u, u.has_completed_setup)
            u.has_completed_setup = False
            u.save(update_fields=['has_completed_setup'])
        except User.DoesNotExist:
            print('WARN: admin user not found — setup shot will likely fail')

    failures = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport=VIEWPORT, device_scale_factor=1.5)

            # login once per role, reuse pages
            role_pages = {}
            anon_page = ctx.new_page()
            anon_page.goto(args.base + '/', wait_until='domcontentloaded')
            anon_page.evaluate("localStorage.setItem('cookie_consent','true')")

            if not args.crawl_only:
                for shot in shots:
                    role = shot.get('role', 'admin')
                    if role is None:
                        page = anon_page
                    else:
                        if role not in role_pages:
                            role_pages[role] = login(ctx, args.base, role)
                        page = role_pages[role]
                        if page is None:
                            failures.append((shot['name'], 'login failed'))
                            continue
                    try:
                        capture_shot(page, args.base, shot)
                    except Exception as exc:
                        tag = 'SKIP' if shot.get('optional') else 'FAIL'
                        print(tag, shot['name'], str(exc).splitlines()[0])
                        if not shot.get('optional'):
                            failures.append((shot['name'], str(exc).splitlines()[0]))

            if args.crawl or args.crawl_only:
                page = role_pages.get('admin')
                if page is None:
                    page = login(ctx, args.base, 'admin')
                if page:
                    already = {urlparse(s.get('url') or '').path for s in SHOTS}
                    crawl(ctx, args.base, page, already)

            browser.close()
    finally:
        if flip_user:
            u, prev = flip_user
            u.has_completed_setup = prev
            u.save(update_fields=['has_completed_setup'])

    if failures:
        print('\n%d failures:' % len(failures))
        for name, err in failures:
            print(' -', name, err)
        sys.exit(1)


if __name__ == '__main__':
    main()
