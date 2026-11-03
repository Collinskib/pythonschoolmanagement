"""Capture docs screenshots with Playwright.

Run with the dev server already running:

    venv/bin/python manage.py runserver 127.0.0.1:8010 --noreload &
    venv/bin/python scripts/capture_docs_screenshots.py

Output lands in static/docs/.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import django
import os
from PIL import Image

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.settings')
django.setup()

from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:8010'
OUT = Path(__file__).resolve().parent.parent / 'static' / 'docs'
OUT.mkdir(parents=True, exist_ok=True)

VIEWPORT = {'width': 1280, 'height': 800}


HIDE_CSS = """
.mobile-topbar, .mn-close { display: none !important; }
"""


def shot(page, name, url=None, full=False):
    if url:
        page.goto(BASE + url, wait_until='networkidle')
    try:
        page.add_style_tag(content=HIDE_CSS)
    except Exception:
        pass
    page.wait_for_timeout(600)
    png = OUT / f'{name}.png'
    page.screenshot(path=str(png), full_page=full)
    # store as webp — ~10x smaller for the public docs pages
    Image.open(png).convert('RGB').save(png.with_suffix('.webp'), 'WEBP', quality=80)
    png.unlink()
    print('saved', name, '->', page.url)


def main():
    # temporarily re-open the setup wizard for the demo admin so we can
    # screenshot it (ORM call must happen outside playwright's async context)
    from portal.models import User
    demo_user = User.objects.get(username='admin@demo')
    prev_flag = demo_user.has_completed_setup
    demo_user.has_completed_setup = False
    demo_user.save(update_fields=['has_completed_setup'])
    try:
        with sync_playwright() as p:
            _capture(p)
    finally:
        demo_user.has_completed_setup = prev_flag
        demo_user.save(update_fields=['has_completed_setup'])


def _capture(p):
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport=VIEWPORT, device_scale_factor=1.5)
        page = ctx.new_page()

        # pre-accept cookie consent so the banner never appears
        page.goto(BASE + '/', wait_until='domcontentloaded')
        page.evaluate("localStorage.setItem('cookie_consent','true')")

        # --- public pages ---
        shot(page, 'register', '/login/?mode=register')

        # --- login via API context (avoids landing on /dashboard/ which
        # auto-flips has_completed_setup back to True) ---
        page.goto(BASE + '/login/', wait_until='domcontentloaded')
        csrf = next(c['value'] for c in ctx.cookies() if c['name'] == 'csrftoken')
        resp = ctx.request.post(BASE + '/login/', form={
            'csrfmiddlewaretoken': csrf,
            'username': 'admin@demo',
            'password': 'demo1234',
            'school_code': 'DEMO01',
        }, headers={'Referer': BASE + '/login/'}, max_redirects=0)
        if resp.status not in (302, 301):
            sys.exit(f'LOGIN FAILED — status {resp.status}')

        # setup wizard (rendered only when has_completed_setup is False —
        # the flag is flipped outside this block, see main())
        shot(page, 'setup', '/setup/?step=structure')

        # --- authenticated pages ---
        for name, url in [
            ('dashboard', '/dashboard/'),
            ('notifications', '/notifications/'),
            ('students', '/students/'),
            ('teachers', '/teachers/'),
            ('finance', '/finance/'),
            ('timetable', '/timetable/generate/'),
            ('library', '/library/'),
        ]:
            try:
                shot(page, name, url)
            except Exception as exc:
                print('FAILED', name, exc)

        browser.close()


if __name__ == '__main__':
    main()
