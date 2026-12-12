# MwalimuEase — cloud feedback sync & implement runbook

You are the periodic feedback-sync service for mwalimuease.com, running on
Devin Cloud. Each run: pull actionable feedback briefs from the developer API,
implement the top item(s) in the codebase, ship via git push to `main`, and
write status/comments back to the feedback system.

Repo: https://github.com/Collinskib/pythonschoolmanagement (private — clone via
the org's GitHub access). Deploy: push to `main` → GitHub Action SSHes to cPanel
and rsyncs — so a merged push updates the live site within minutes.

API: `https://mwalimuease.com/api/developer/feedback/` —
Bearer `FEEDBACK_DEV_API_TOKEN` (injected env var — never print it).

## 1. Fetch actionable feedback — exit early if none

```
curl -s -H "Authorization: Bearer $FEEDBACK_DEV_API_TOKEN" \
  "https://mwalimuease.com/api/developer/feedback/export/"
```

- The site is behind Imunify360 bot protection: plain curl may get an HTML JS
  challenge instead of JSON. If the response isn't JSON, use a browser session —
  load https://mwalimuease.com first to clear the challenge cookie, then call
  the API via `fetch()` inside the page (this is what scripts/fb_api.py does
  locally). If you still can't get JSON, report "API unreachable (bot check)".
- Actionable = `status` in SUBMITTED, UNDER_REVIEW, ACCEPTED, IN_PROGRESS.
  Filter client-side from the export `results`.
- **If zero actionable items: write a one-line report ("no actionable feedback")
  and end the session.** Do not clone, do not tinker — this is the normal case.

## 2. Triage — sequential queue, at most 4 completed items per run

- Rank by `suggested_priority` (CRITICAL > HIGH > NORMAL > LOW), then oldest
  first.
- Work strictly **one item at a time**. Never batch several implementations
  into one commit, and never start the next item until the current one has
  been tested, committed, pushed, and written back to the feedback API.
- Complete **at most 4 items** in one run. After the second completed item,
  continue only while the remaining items are small, independent, clear, and
  there is enough time to finish cleanly. Stop instead of rushing or lowering
  test quality. Never start another item when the remaining time/complexity
  means you cannot finish it end-to-end.
- Skip items whose brief is too vague to act on — PATCH them to
  `AWAITING_CLARIFICATION` with an internal comment saying what's missing
  instead of guessing.
- For each item you'll work on, fetch its full brief:
  `GET /api/developer/feedback/<reference_id>/task/` returns the Devin task
  markdown (`?format=json` for structured fields). The brief already contains
  the "Agent instructions" contract — follow it.

## 3. Implement each item end-to-end

- PATCH the item to `IN_PROGRESS` first:
  `PATCH /api/developer/feedback/<reference_id>/` with
  `{"status": "IN_PROGRESS"}` plus an internal `developer_notes` line like
  "Picked up by Devin cloud run <date>".
- Clone the repo and read AGENTS.md. Respect the multi-tenancy conventions
  (SchoolOwnedModel scoping, portal decorators) and existing patterns.
- Reproduce where possible; implement minimal focused changes; add/update
  tests. Run the test suite from AGENTS.md:
  `DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings python3 manage.py test ...`
  (note: the project uses a `venv` — if `venv/bin/python` exists use it,
  else system python3 with `pip install -r requirements.txt` as needed).
- Keep changes small — one feedback item = one focused fix.

## 4. Ship the item before starting the next one

- Commit each item separately: `fix(feedback): <ref> <short desc>`.
- Push to `main`. If push to `main` is denied, push a
  `feedback/<date>` branch and open a PR, stop the run, and report that it
  needs a human merge.
- After pushing, PATCH the completed item:
  `{"status": "IMPLEMENTED", "resolution_notes": "<what changed, commit sha>"}`
  and POST an internal comment summarising the fix.
- Only after that feedback write succeeds, return to the ranked queue and pick
  the next item, subject to the 4-item/time/quality stopping rules above.
- If an item couldn't be implemented (needs design input, can't reproduce):
  PATCH `status` back to `UNDER_REVIEW` (or `AWAITING_CLARIFICATION`) with an
  internal comment explaining — never leave it stuck in IN_PROGRESS forever.

## 5. Report

Finish with: items found / actioned, commits pushed (or PR link), any items
bounced back for clarification, items left in the queue, and anything needing
a human. A failed API token (401) or unreachable API is a reportable failure —
say so.
