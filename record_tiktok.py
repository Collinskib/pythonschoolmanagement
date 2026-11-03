"""TikTok-style recording: mobile-emulated portrait viewport, fake cursor,
caption banner, big hook overlay; writes steps.json for narration alignment."""
import json
import os
import time
from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:8765'
OUT = '/tmp/recordings'
SCHOOL_CODE = os.environ.get('REC_SCHOOL_CODE', 'HVA')
USERNAME = 'devin.recorder'
PASSWORD = 'DevinDemo2026!'

CURSOR_JS = """
(() => {
  if (window.__cursorInit) return; window.__cursorInit = true;
  const dot = document.createElement('div');
  dot.id = '__cursor';
  dot.style.cssText = 'position:fixed;width:22px;height:22px;border-radius:50%;'
    + 'background:rgba(37,99,235,0.9);box-shadow:0 0 0 5px rgba(37,99,235,0.25);'
    + 'z-index:2147483647;pointer-events:none;left:-50px;top:-50px;'
    + 'transition:left .5s cubic-bezier(.4,0,.2,1),top .5s cubic-bezier(.4,0,.2,1);';
  document.body.appendChild(dot);
  window.__moveCursor = (x, y) => { dot.style.left = (x-11)+'px'; dot.style.top = (y-11)+'px'; };
  window.__clickFx = (x, y) => {
    const r = document.createElement('div');
    r.style.cssText = 'position:fixed;width:10px;height:10px;border-radius:50%;'
      + 'border:3px solid rgba(220,38,38,0.9);z-index:2147483647;pointer-events:none;'
      + 'left:'+(x-5)+'px;top:'+(y-5)+'px;transition:all .45s ease-out;opacity:1;';
    document.body.appendChild(r);
    requestAnimationFrame(() => {
      r.style.width='52px'; r.style.height='52px';
      r.style.left=(x-26)+'px'; r.style.top=(y-26)+'px'; r.style.opacity='0';
    });
    setTimeout(() => r.remove(), 500);
  };
})()
"""

CAPTION_JS = """
(text => {
  let bar = document.getElementById('__caption');
  if (!bar) {
    bar = document.createElement('div');
    bar.id = '__caption';
    bar.style.cssText = 'position:fixed;left:50%;transform:translateX(-50%);bottom:84px;'
      + 'background:rgba(15,23,42,0.92);color:#fff;font:700 15px/1.35 system-ui,sans-serif;'
      + 'padding:10px 20px;border-radius:999px;z-index:2147483647;pointer-events:none;'
      + 'box-shadow:0 8px 30px rgba(0,0,0,.35);max-width:92%;text-align:center;'
      + 'transition:opacity .3s;';
    document.body.appendChild(bar);
  }
  bar.textContent = text; bar.style.opacity = '1';
})"""

HOOK_JS = """
(show => {
  let el = document.getElementById('__hook');
  if (!el) {
    el = document.createElement('div');
    el.id = '__hook';
    el.style.cssText = 'position:fixed;inset:0;display:flex;align-items:center;'
      + 'justify-content:center;z-index:2147483646;pointer-events:none;'
      + 'background:linear-gradient(180deg,rgba(15,23,42,0.72),rgba(15,23,42,0.55));'
      + 'transition:opacity .4s;padding:24px;text-align:center;'
      + 'color:#fff;font:800 30px/1.3 system-ui,sans-serif;';
    document.body.appendChild(el);
  }
  el.textContent = show || ''; el.style.opacity = show ? '1' : '0';
})"""


class Recorder:
    def __init__(self):
        self.steps = []
        self.t0 = time.time()

    def step(self, page, caption, voice=None):
        self.steps.append({'t': round(time.time() - self.t0, 2),
                           'caption': caption, 'voice': voice or caption})
        page.evaluate(CAPTION_JS, caption)
        time.sleep(0.4)

    def point(self, page, selector):
        box = page.locator(selector).first.bounding_box()
        if not box:
            return
        x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
        page.evaluate(f'window.__moveCursor({x}, {y})')
        time.sleep(0.55)
        return x, y

    def click(self, page, selector):
        pos = self.point(page, selector)
        if pos:
            page.evaluate(f'window.__clickFx({pos[0]}, {pos[1]})')
            time.sleep(0.45)
        page.click(selector)
        time.sleep(0.3)

    def select(self, page, selector, value):
        self.point(page, selector)
        page.select_option(selector, value)
        time.sleep(0.4)


def first_opt(page, sel):
    return page.eval_on_selector_all(
        sel + ' option', 'os => os.filter(o => o.value)[0]?.value')


def main():
    rec = Recorder()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, slow_mo=220)
        ctx = browser.new_context(
            viewport={'width': 540, 'height': 960},   # mobile-ish portrait
            is_mobile=True, has_touch=True,
            user_agent=('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
                        'AppleWebKit/605.1.15 (KHTML, like Gecko) '
                        'Version/17.0 Mobile/15E148 Safari/604.1'),
            record_video_dir=OUT,
            record_video_size={'width': 540, 'height': 960},
        )
        page = ctx.new_page()
        rec.t0 = time.time()

        # HOOK overlay while login page loads
        rec.steps.append({'t': 0.0, 'caption': 'hook',
            'voice': 'Watch me log into the school portal, enter an entire class of '
                     'English scores, and generate instant report cards in under sixty seconds.'})
        page.goto(f'{BASE}/login/')
        page.evaluate(CURSOR_JS)
        page.evaluate(HOOK_JS,
            'Watch me enter a whole class’s English scores — under 60 seconds ⚡')
        time.sleep(2.6)
        page.evaluate(HOOK_JS, '')

        # STEP 1 — login
        rec.step(page, 'Sign in securely',
                 'First, sign in securely to your school portal using your credentials.')
        rec.point(page, '#school_code')
        page.type('#school_code', SCHOOL_CODE, delay=80)
        page.type('#username', USERNAME, delay=40)
        page.type('#passwordInput', PASSWORD, delay=30)
        rec.click(page, 'button.submit-btn')
        page.wait_for_url('**/dashboard/**', timeout=15000)
        time.sleep(1.2)
        page.evaluate(CURSOR_JS)

        # STEP 2 — to marks entry
        rec.step(page, 'Straight into Marks Entry',
                 'Once you’re in your command center dashboard, just click straight into Marks Entry.')
        page.goto(f'{BASE}/marks/entry/')
        page.wait_for_selector('#gradeSelect')
        page.evaluate(CURSOR_JS)
        try:
            page.click('text=LATER', timeout=2500)
        except Exception:
            pass
        try:
            page.click('text=Accept', timeout=1200)
        except Exception:
            pass

        # STEP 3 — scope
        rec.step(page, 'Pick grade · stream · term · assessment',
                 'Next, pick your scope: choose the grade, stream, term, and the specific assessment.')
        rec.select(page, '#termFilter', 'TERM_3')
        rec.select(page, '#yearFilter', '2026')
        rec.select(page, '#gradeSelect', first_opt(page, '#gradeSelect'))
        page.wait_for_function(
            "document.querySelectorAll('#streamSelect option').length > 1")
        rec.select(page, '#streamSelect', first_opt(page, '#streamSelect'))
        rec.select(page, '#assessmentSelect', first_opt(page, '#assessmentSelect'))
        rec.select(page, '#subjectSelect', first_opt(page, '#subjectSelect'))

        # STEP 4 — class list
        rec.step(page, 'Class list loads instantly',
                 'The class list loads instantly. Now, all you have to do is type in the scores column.')
        page.wait_for_function(
            "document.querySelectorAll('#studentBody input.score-input').length > 0",
            timeout=15000)
        time.sleep(0.8)

        # STEP 5 — enter scores
        rec.step(page, 'Type scores — saved automatically',
                 'Notice how the system tracks your performance summary live as you type — '
                 'and saves everything automatically.')
        rows = page.locator('#studentBody input.score-input')
        for i in range(min(rows.count(), 6)):
            rows.nth(i).fill(str(70 + i * 3))
            time.sleep(0.3)

        # STEP 6 — save
        rec.step(page, 'Done — scores saved',
                 'And just like that, you’re done! Scores are securely saved and ready for report cards.')
        page.locator('#step-save').scroll_into_view_if_needed()
        time.sleep(0.5)
        rec.click(page, 'button.me-save-btn')
        time.sleep(2.2)

        # STEP 7 — bonus report view
        rec.step(page, 'Instant CBA reports',
                 'Say goodbye to stress and hello to automated C B A reports.')
        page.goto(f'{BASE}/reports/raw-marks/')
        page.wait_for_load_state('networkidle')
        time.sleep(2.2)

        ctx.close()
        browser.close()

    json.dump(rec.steps, open(os.path.join(OUT, 'steps.json'), 'w'), indent=1)
    import glob
    vids = sorted(glob.glob(os.path.join(OUT, '*.webm')), key=os.path.getmtime)
    print('video:', vids[-1])
    print(json.dumps(rec.steps, indent=1))


if __name__ == '__main__':
    main()
