# Content pipeline run — Mwalimu Ease (Devin Cloud edition)

You are running UNATTENDED via an Automation that fires NINE times a day
(06:00–22:00 EAT every 2h). Each run drives the content-intelligence
pipeline shipped in this repo:

- `content_engine/` — stdlib-only Python package: discovery, dedupe,
  scoring, quality gates, site API client. CLI: `python3 -m content_engine`.
- Site DB (`ContentOpportunity`) is the DURABLE queue — `.devin/` files
  are per-run scratch. Surviving between runs happens through the API,
  not the filesystem.
- Live site: https://mwalimuease.com — blog at `/news/`, admin board at
  `/manage/content/` (superuser only).

Read `content.md` first — it is the editorial contract (audience,
pillars, quality rules). Earlier runs today may already have published
or claimed items; the queue handles that — never re-derive topic choice
yourself.

## Configuration

- Item count: `echo "$POST_COUNT"` (default 1 — run fires 9×/day).
- Publish status: `echo "$POST_STATUS"` (default `published`;
  `draft` leaves posts unpublished for review).

## Environment setup (do this first)

Org secrets are injected as env vars. Restore Google credentials and
install the two pip deps `.devin/gseo.py` needs:

```bash
mkdir -p ~/.config/claude-seo
[ -n "${CLDSEO_GOOGLE_API_JSON:-}" ] && printf '%s' "$CLDSEO_GOOGLE_API_JSON" > ~/.config/claude-seo/google-api.json
[ -n "${CLDSEO_SERVICE_ACCOUNT_JSON:-}" ] && printf '%s' "$CLDSEO_SERVICE_ACCOUNT_JSON" > ~/.config/claude-seo/service_account.json
python3 - <<'PY'
import json, os
p = os.path.expanduser("~/.config/claude-seo/google-api.json")
if os.path.exists(p):
    conf = json.load(open(p))
    conf["service_account_path"] = os.path.expanduser("~/.config/claude-seo/service_account.json")
    json.dump(conf, open(p, "w"), indent=2)
PY
python3 -c "import requests, jwt, cryptography" 2>/dev/null \
    || pip3 install --quiet requests pyjwt cryptography
```

If `BLOG_API_TOKEN` is not set, STOP — report "auth env missing".

`scripts/google-seo.sh` prefers the blog-google plugin runner when its
cache exists; `content_engine` automatically falls back to
`.devin/gseo.py` (committed to the repo) when it doesn't, so GSC/GA4/
inspect work either way once creds + pip deps are restored. PageSpeed is
plugin-only — skip it when absent.

## Guardrails — this run is unattended

- Only read files; write under `.devin/`; fetch web pages; call the
  site's JSON APIs. Do NOT modify project source, templates or settings.
  Do NOT commit or push — the workspace is discarded after the run.
  Never print secret values.
- Google calls are READ-ONLY. ~6 calls per run is safe; stop on the
  first 429/quota error instead of retrying.
- Never invent KNEC/MoE/CBE policy, dates or statistics. Verify claims
  against the opportunity's `authoritative_sources` (fetch them) or
  phrase as practical suggestion.

## Pipeline — repeat up to $POST_COUNT times

### 1. Sync the opportunity queue (once per run)

```bash
python3 -m content_engine sync
```

Discovers via GSC gaps/CTR/refresh, GA4, Google autocomplete, competitor
crawl, policy calendar and coverage seeds; dedupes against the live
site; scores; upserts into the site DB; pushes daily per-page
performance snapshots. On error, note it and continue — the queue may
still hold older items.

### 2. Claim the next opportunity

```bash
python3 -m content_engine next
```

Returns the best pending item and marks it `in_progress` on the site
(concurrent runs can't double-claim; stale claims expire after 24h).
Route on `work_type`:

- `article`, `commercial`, `resource` → write a new post (step 3).
  `resource` = article containing a printable table/checklist template.
- `refresh` → fetch + rewrite the existing post (step 3b).
- `tool` → needs site code, not prose: free it for the dashboard
  (`python3 -m content_engine mark <key> discovered --event deferred
  --detail "tool template not yet built"`) and claim another item
  (`next --work-type article`, else `refresh`, else `commercial`).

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
- Internal links: `python3 -m content_engine linkmap "<topic>"` and
  weave in ≥3 relevant targets with descriptive anchors.
- One image near the top:
  `<img src="URL" alt="descriptive alt" style="width:100%;height:auto;border-radius:8px;margin:16px 0">`
  — verify a real direct URL (images.unsplash.com / upload.wikimedia.org)
  returns HTTP 200 via `curl -sI`; else use
  `https://picsum.photos/seed/<slug>/1200/630`.

### 3b. Refresh an existing post (refresh)

```bash
python3 -m content_engine show-post <slug>   # slug = last segment of target_url
```

Keep the slug and search intent. Apply the opportunity's `content_gaps`:
update stale facts/rules, improve structure to step 3a's standard,
refresh title/meta promise to match the queries in `evidence.queries`,
add internal links via linkmap. Save to `.devin/drafts/<slug>.html`.

### 4. Quality gate — mandatory before publish

```bash
python3 -m content_engine check-article .devin/drafts/<slug>.html \
    --keyword "<primary_keyword>"
```

Fix every reported failure and re-run; max 2 edit cycles. Still failing
→ `mark <key> failed --detail "<reasons>"` and move on (or stop if no
items remain).

### 5. Publish / update

```bash
# new post:
python3 -m content_engine publish .devin/drafts/<slug>.html \
    --title "TITLE" --category "CATEGORY" --summary "SUMMARY <=250 chars" \
    --status "$POST_STATUS"
# refresh:
python3 -m content_engine update-post <slug> .devin/drafts/<slug>.html \
    --title "TITLE" --summary "SUMMARY"
```

Category by pillar: A→"CBE Assessment", B→"School Fees", C→"School
Management", D→"School Software", E→"Teacher Resources". A 401 means
`BLOG_API_TOKEN` doesn't match production — `mark <key> failed --detail
"auth"` and stop the run.

### 6. Mark + inspect

```bash
python3 -m content_engine mark <key> published --url <live-url>
python3 .devin/gseo.py inspect-json <live-url>   # or scripts/google-seo.sh inspect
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
verdict. Plus one line on what the GSC/GA4 data influenced, or "no SEO
data" if unavailable.
