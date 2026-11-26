# Content pipeline run — Mwalimu Ease (local cron edition)

You are running unattended via cron. Each run drives the
content-intelligence pipeline shipped in this repo:

- `content_engine/` — stdlib-only Python package: discovery, dedupe,
  scoring, quality gates, site API client. CLI: `venv/bin/python -m
  content_engine`.
- Site DB (`ContentOpportunity`) is the DURABLE queue — `.devin/` files
  are scratch. State survives between runs through the API, not files.
- Live site: https://mwalimuease.com — blog at `/news/`, admin board at
  `/manage/content/` (superuser only).

Read `content.md` first — it is the editorial contract (audience,
pillars, quality rules).

## Configuration

- Item count: `echo "$POST_COUNT"` (default 5 if empty).
- Publish status: `echo "$POST_STATUS"` (default `published`;
  `draft` creates unpublished drafts for review).

## Environment

`content_engine` needs `BLOG_API_TOKEN` in the environment — load it
from `.env` first:

```bash
export BLOG_API_TOKEN="$(grep '^BLOG_API_TOKEN' .env | head -1 | cut -d= -f2- | tr -d '"'"'[:space:]")"
```

If empty, STOP — report "auth env missing". Google creds are
preconfigured in `~/.config/claude-seo/`; `scripts/google-seo.sh` uses
the plugin runner, with `.devin/gseo.py` as automatic fallback.

## Guardrails — this run is unattended

- Only read files; write under `.devin/` (drafts + tracker); fetch web
  pages; call the site's JSON APIs. Do NOT modify project source,
  templates, settings, .env, or the git repo. Do NOT commit, push,
  delete files, or run package installs.
- Google calls are READ-ONLY. ~6 calls per run is safe; stop on the
  first 429/quota error instead of retrying.
- Never invent KNEC/MoE/CBE policy, dates or statistics. Verify claims
  against the opportunity's `authoritative_sources` (fetch them) or
  phrase as practical suggestion.

## Pipeline — repeat up to $POST_COUNT times

### 1. Sync the opportunity queue (once per run)

```bash
venv/bin/python -m content_engine sync
```

Discovers via GSC gaps/CTR/refresh, GA4, Google autocomplete, competitor
crawl, policy calendar and coverage seeds; dedupes against the live
site; scores; upserts into the site DB; pushes daily per-page
performance snapshots. On error, note it and continue.

### 2. Claim the next opportunity

```bash
venv/bin/python -m content_engine next
```

Returns the best pending item and marks it `in_progress` on the site
(concurrent runs can't double-claim; stale claims expire after 24h).
Route on `work_type`:

- `article`, `commercial`, `resource` → write a new post (step 3).
  `resource` = article containing a printable table/checklist template.
- `refresh` → fetch + rewrite the existing post (step 3b).
- `tool` → needs site code, not prose: free it for the dashboard
  (`venv/bin/python -m content_engine mark <key> discovered --event
  deferred --detail "tool template not yet built"`) and claim another
  item (`next --work-type article`, else `refresh`, else `commercial`).

If `opportunity` is null everywhere, report "queue empty" and finish —
never pad with generic education content.

### 3a. Write a new post (article / commercial / resource)

Save HTML body (no <html>/<body> tags) to `.devin/drafts/<slug>.html`:

- Persuasive honest title; direct answer in the first paragraph;
  who-it's-for; step-by-step body; Kenyan context (KSh, real terms);
  common mistakes; checklist or worked example; one short honest
  Mwalimu Ease tie-in limited to the opportunity's `product_feature`
  (verify it exists — codebase or live site); 3–5 FAQs; sources list +
  today's date. 1,200–1,800 words. Plain practical English, no AI-slop
  phrasing, no invented testimonials or statistics.
- Internal links: `venv/bin/python -m content_engine linkmap "<topic>"`
  and weave in ≥3 relevant targets with descriptive anchors.
- One image near the top:
  `<img src="URL" alt="descriptive alt" style="width:100%;height:auto;border-radius:8px;margin:16px 0">`
  — verify a real direct URL (images.unsplash.com / upload.wikimedia.org)
  returns HTTP 200 via `curl -sI`; else use
  `https://picsum.photos/seed/<slug>/1200/630`.

### 3b. Refresh an existing post (refresh)

```bash
venv/bin/python -m content_engine show-post <slug>  # slug = last segment of target_url
```

Keep the slug and search intent. Apply the opportunity's `content_gaps`:
update stale facts/rules, improve structure to step 3a's standard,
refresh title/meta promise to match the queries in `evidence.queries`,
add internal links via linkmap. Save to `.devin/drafts/<slug>.html`.

### 4. Quality gate — mandatory before publish

```bash
venv/bin/python -m content_engine check-article .devin/drafts/<slug>.html \
    --keyword "<primary_keyword>"
```

Fix every reported failure and re-run; max 2 edit cycles. Still failing
→ `mark <key> failed --detail "<reasons>"` and move on (or stop if no
items remain).

### 5. Publish / update

```bash
# new post:
venv/bin/python -m content_engine publish .devin/drafts/<slug>.html \
    --title "TITLE" --category "CATEGORY" --summary "SUMMARY <=250 chars" \
    --status "$POST_STATUS"
# refresh:
venv/bin/python -m content_engine update-post <slug> .devin/drafts/<slug>.html \
    --title "TITLE" --summary "SUMMARY"
```

Category by pillar: A→"CBE Assessment", B→"School Fees", C→"School
Management", D→"School Software", E→"Teacher Resources". A 401 means
`BLOG_API_TOKEN` doesn't match production — `mark <key> failed --detail
"auth"` and stop the run.

### 6. Mark + inspect

```bash
venv/bin/python -m content_engine mark <key> published --url <live-url>
scripts/google-seo.sh inspect <live-url>
```

Record the index verdict (restricted GSC roles return partial data —
record whatever comes back; on error note "skipped").

### 7. Scratch tracker + report

Append each result to `.devin/blog-tracker.json` (per-run scratch; the
site DB holds the durable record):
`{"date", "key", "title", "slug", "category", "status", "url",
"target_query", "index_verdict"}`.

Finish with a short report: per item — opportunity key, work_type,
title, category, status, live URL or error, target keyword, index
verdict. Plus one line on what the GSC/GA4 data influenced.
