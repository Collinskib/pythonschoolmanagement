"""Record a narrated, captioned screen video of the marks-entry flow.

- Fake cursor: a visible dot that glides to each target + a click ripple.
- Caption banner: fixed bottom bar announcing each step.
- Writes steps.json with wall-clock offsets used to place narration audio.
"""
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
  dot.style.cssText = 'position:fixed;width:18px;height:18px;border-radius:50%;'
    + 'background:rgba(37,99,235,0.9);box-shadow:0 0 0 4px rgba(37,99,235,0.25);'
    + 'z-index:2147483647;pointer-events:none;left:-50px;top:-50px;'
    + 'transition:left .45s cubic-bezier(.4,0,.2,1),top .45s cubic-bezier(.4,0,.2,1);';
  document.body.appendChild(dot);
  window.__moveCursor = (x, y) => {
    dot.style.left = (x - 9) + 'px'; dot.style.top = (y - 9) + 'px';
  };
  window.__clickFx = (x, y) => {
    const r = document.createElement('div');
    r.style.cssText = 'position:fixed;width:10px;height:10px;border-radius:50%;'
      + 'border:3px solid rgba(220,38,38,0.9);z-index:2147483647;pointer-events:none;'
      + 'left:' + (x - 5) + 'px;top:' + (y - 5) + 'px;'
      + 'transition:all .45s ease-out;opacity:1;';
    document.body.appendChild(r);
    requestAnimationFrame(() => {
      r.style.width = '46px'; r.style.height = '46px';
      r.style.left = (x - 23) + 'px'; r.style.top = (y - 23) + 'px';
      r.style.opacity = '0';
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
    bar.style.cssText = 'position:fixed;left:50%;transform:translateX(-50%);bottom:14px;'
      + 'background:rgba(15,23,42,0.92);color:#fff;font:700 17px/1.35 system-ui,sans-serif;'
      + 'padding:12px 26px;border-radius:999px;z-index:2147483647;pointer-events:none;'
      + 'box-shadow:0 8px 30px rgba(0,0,0,.35);max-width:80%;text-align:center;'
      + 'transition:opacity .3s;';
    document.body.appendChild(bar);
  }
  bar.textContent = text;
  bar.style.opacity = '1';
})"""


class Recorder:
    def __init__(self):
        self.steps = []
        self.t0 = time.time()

    def _now(self):
        return time.time() - self.t0

    def step(self, page, caption):
        """Announce a step (narration + caption) and log the offset."""
        self.steps.append({'t': round(self._now(), 2), 'caption': caption})
        page.evaluate(CAPTION_JS, caption)
        time.sleep(0.4)

    def point(self, page, selector):
        box = page.locator(selector).first.bounding_box()
        if not box:
            return
        x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
        page.evaluate(f'window.__moveCursor({x}, {y})')
        time.sleep(0.6)
        return x, y

    def click(self, page, selector):
        pos = self.point(page, selector)
        if pos:
            page.evaluate(f'window.__clickFx({pos[0]}, {pos[1]})')
            time.sleep(0.5)
        page.click(selector)
        time.sleep(0.3)

    def select(self, page, selector, value):
        self.point(page, selector)
        page.select_option(selector, value)
        time.sleep(0.4)


def main():
    rec = Recorder()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, slow_mo=250)
        ctx = browser.new_context(
            record_video_dir=OUT,
            record_video_size={'width': 1440, 'height': 900},
            viewport={'width': 1440, 'height': 900},
        )
        page = ctx.new_page()
        rec.t0 = time.time()

        rec.step(page, 'Sign in to the school portal')
        page.goto(f'{BASE}/login/')
        page.evaluate(CURSOR_JS)
        rec.point(page, '#school_code')
        page.type('#school_code', SCHOOL_CODE, delay=80)
        page.type('#username', USERNAME, delay=40)
        page.type('#passwordInput', PASSWORD, delay=30)
        rec.click(page, 'button.submit-btn')
        page.wait_for_url('**/dashboard/**', timeout=15000)
        time.sleep(1.5)
        page.evaluate(CURSOR_JS)

        rec.step(page, 'Open Marks Entry from the dashboard')
        page.goto(f'{BASE}/marks/entry/')
        page.wait_for_selector('#gradeSelect')
        page.evaluate(CURSOR_JS)
        page.evaluate(CAPTION_JS, 'Choose the term, year and class')

        rec.select(page, '#termFilter', 'TERM_3')
        rec.select(page, '#yearFilter', '2026')
        grade_val = page.eval_on_selector_all(
            '#gradeSelect option', 'opts => opts.filter(o => o.value)[0]?.value')
        rec.select(page, '#gradeSelect', grade_val)
        page.wait_for_function(
            "document.querySelectorAll('#streamSelect option').length > 1")
        stream_val = page.eval_on_selector_all(
            '#streamSelect option', 'opts => opts.filter(o => o.value)[0]?.value')
        rec.select(page, '#streamSelect', stream_val)

        rec.step(page, 'Pick the assessment and subject')
        assess_val = page.eval_on_selector_all(
            '#assessmentSelect option', 'opts => opts.filter(o => o.value)[0]?.value')
        rec.select(page, '#assessmentSelect', assess_val)
        subj_val = page.eval_on_selector_all(
            '#subjectSelect option', 'opts => opts.filter(o => o.value)[0]?.value')
        rec.select(page, '#subjectSelect', subj_val)

        rec.step(page, 'The class list loads — type in the scores')
        page.wait_for_function(
            "document.querySelectorAll('#studentBody input.score-input').length > 0",
            timeout=15000)
        rows = page.locator('#studentBody input.score-input')
        n = min(rows.count(), 6)
        for i in range(n):
            rows.nth(i).fill(str(60 + i * 4))
            time.sleep(0.35)
        page.mouse.wheel(0, 250)
        time.sleep(0.8)

        rec.step(page, 'Save — marks are stored instantly')
        page.locator('#step-save').scroll_into_view_if_needed()
        time.sleep(0.6)
        rec.point(page, 'button.me-save-btn')
        page.evaluate("(() => {const b = document.querySelector('button.me-save-btn')"
                      ".getBoundingClientRect(); window.__clickFx(b.x + b.width/2, b.y + b.height/2)})()")
        page.click('button.me-save-btn')
        time.sleep(2.5)

        rec.step(page, 'Done — scores are saved for report cards')
        time.sleep(1.2)
        ctx.close()
        browser.close()

    json.dump(rec.steps, open(os.path.join(OUT, 'steps.json'), 'w'), indent=1)
    import glob
    vids = sorted(glob.glob(os.path.join(OUT, '*.webm')), key=os.path.getmtime)
    print('video:', vids[-1])
    print('steps:', json.dumps(rec.steps, indent=1))


if __name__ == '__main__':
    main()
