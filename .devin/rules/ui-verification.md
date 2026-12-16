---
trigger: always_on
description: Visually verify every UI change in a real browser before committing or pushing
---

# UI verification before shipping

Never commit or push a change that creates or modifies a user-facing page,
template, stylesheet or interactive component without catching UI bugs in a
real browser first. Code review and passing tests are NOT sufficient — the
invoice-page dropdown bug (Django admin's fixed 30px `select` height
clipping text) shipped precisely because the template "looked fine" in code.

## Required workflow before any commit touching UI

1. **Render it.** Run the dev server with realistic seed data and open every
   changed page in a real browser — this project has `/usr/bin/chromium` +
   `/usr/bin/chromedriver`; drive it with selenium (`venv/bin/pip install
   selenium` if missing) or the playwright MCP when available. Headless CLI
   screenshots cannot log in, so use a driver that can.
2. **Both widths.** Screenshot desktop (~1440px) AND mobile (~390px) — and
   any breakpoint in between when the layout is responsive-grid based.
   Stacked/cramped columns, truncated dropdowns and invisible buttons usually
   appear at exactly one width.
3. **Look, don't assume.** Read the screenshots with the image reader and
   check deliberately for: clipped or vertically squashed form controls,
   invisible low-contrast buttons (missing Tailwind utilities in the
   precompiled `static/css/tailwind.css` — rebuild it with the project's
   tailwindcss@3.4.10 pipeline whenever templates gain new classes),
   truncated dropdown/select text, overlapping sticky elements, horizontal
   overflow, unreadable placeholder text, duplicated message banners.
4. **Interact.** Click through the primary workflow end-to-end: open every
   dropdown, submit every form with valid and invalid input, click the main
   CTA. Confirm computed sizes with JS (`offsetWidth/offsetHeight`) when
   something looks off — a `select` rendering at 30px with 10px padding is
   clipped no matter what the stylesheet intended.
5. **Know the hostile globals.** Django admin's `base.css` restyles ALL
   `input/select/textarea` elements project-wide (fixed heights, padding,
   borders); portal pages use the precompiled Tailwind bundle which only
   contains classes present at build time. Any custom UI must override both
   explicitly, and verification must happen in the real host page, not an
   isolated harness.
6. **Fix before shipping.** If anything renders wrong, fix it and re-verify
   in the browser BEFORE committing. Do not commit first and verify later,
   and do not rely on the user to spot visual defects.

## What counts as UI

Django templates, static CSS/JS, admin custom views, email/PDF templates
with visual layout, and any backend change that alters rendered markup.
When in doubt, render it.

## Evidence

Keep the verification screenshots (e.g. under /tmp) and mention what was
visually checked in the final report. If the app genuinely cannot be run
(e.g. missing credentials/services), say so explicitly instead of skipping
verification silently — and use committed fixtures or the closest runnable
surface instead.
