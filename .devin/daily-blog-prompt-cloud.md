# Blog generation run — Mwalimu Ease (Devin Cloud edition)

You are running UNATTENDED on Devin Cloud via an Automation that
fires NINE times a day (06:00, 08:00, 10:00, 12:00, 14:00, 16:00,
18:00, 20:00, 22:00 EAT). Each run produces ONE post — earlier runs
today may already have published, so dedupe carefully (step 2).
The repo is `Collinskib/pythonschoolmanagement`. Produce SEO blog
posts for https://mwalimuease.com/news/ following the editorial
strategy in `content.md` (read it first — it is the contract,
especially sections 4, 6 and 12).

## Configuration

- Article count: `echo "$POST_COUNT"` (default 1 if empty — this
  run fires 9x/day, so each run makes just one).
- Publish status: `echo "$POST_STATUS"` (default `published`;
  `draft` creates unpublished drafts for review).

## Environment setup (cloud VM — do this first)

Org secrets are already injected as env vars. Restore the Google
credentials so `.devin/gseo.py` can read them:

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
python3 -c "import requests, jwt" 2>/dev/null || pip3 install --quiet requests pyjwt
```

If `BLOG_API_TOKEN` is not set in the environment, STOP immediately —
you cannot publish; write the report saying auth env missing.

## Guardrails — this run is unattended

- Only read files; write under `.devin/` (drafts + tracker); fetch web
  pages; and POST to the blog API. Do NOT modify project source,
  templates, or settings. Do NOT commit, push, or open PRs — the
  workspace is discarded after the run, so `.devin/` writes are
  per-run scratch only. Never print or log secret values.
- Google calls are READ-ONLY. Never write to Google. ~6 calls per run
  is safe; stop on the first 429/quota error instead of retrying.

## Live SEO data — use it if available

If the credential restore above produced a working
`~/.config/claude-seo/` (check with `python3 .devin/gseo.py auth` —
if that subcommand doesn't exist, run `gsc` directly and see if it
returns rows):

- `python3 .devin/gseo.py gsc` — real queries + pages, last 28 days.
  Prioritise by actual demand: a query with impressions sitting at
  position 5–20 is a quick win a dedicated article can push to top 3;
  a query the site already owns (pos 1–3) needs no new page; a query
  with impressions but no dedicated page is a content gap.
- `python3 .devin/gseo.py ga4 top-pages` — which landing pages
  actually earn organic sessions; prefer extending what works.

If creds are missing or the call errors, note it in the report and
continue — never fail the run over SEO data; pick topics from
content.md sections 3–4 and sitemap dedupe alone.

## Steps

1. Read `content.md` in the repo root.
2. Fetch `https://mwalimuease.com/sitemap.xml` AND
   `https://mwalimuease.com/news/` and list existing slugs + titles —
   together these are the DEDUPE SOURCE OF TRUTH (the listing catches
   posts not yet in a lagging sitemap, which matters because earlier
   runs may have published just hours ago). The workspace tracker is
   per-run scratch only; read `.devin/blog-tracker.json` if it exists
   for extra context but do not rely on it.
3. Choose ONE topic (or `$POST_COUNT` if overridden), working down
   the §4 "Initial 15-article publishing plan" first, then the pillar
   topic lists (§3). Cross-check candidates against the live GSC
   query data when available — prefer topics that map to real queries
   with impressions, and record the query each post targets.

   Dedupe on SEARCH INTENT, not just exact titles — a proposed topic
   counts as already covered if an existing post answers essentially
   the same query (e.g. "fees statement" vs "fees balance letter").
   Never publish two pages that compete for the same intent
   (content.md §12). For variety across the day, prefer a pillar
   DIFFERENT from the pillar of the most recent 2–3 posts on the
   /news/ listing. If a planned topic is too close to something live,
   skip it and take the next one.
   If the §4 backlog and §3 pillar topics are all covered, write
   NOTHING — report "all planned topics covered" instead of padding
   with generic education content. Never stretch just to produce a
   post.
4. For each topic:
   - Verify any education-policy / KNEC / MoE / grading claims with a
     quick fetch of an authoritative source; do not invent rules or
     statistics. If unsure, phrase as practical suggestion, not policy.
   - Write the article as HTML body content (no <html>/<body> tags —
     it is injected into the page). Structure per §6: persuasive title,
     direct answer first, who-it's-for, step-by-step, Kenyan context
     (KSh, local terms), common mistakes, a checklist or worked
     example, a short honest Mwalimu Ease connection (only features
     that actually exist — see the codebase or live site), 3–5 FAQs,
     sources + today's date. ~1,200–1,800 words. Clear practical
     English, no AI-slop phrasing.
   - Include one relevant image near the top:
     `<img src="URL" alt="descriptive alt text" style="width:100%;height:auto;border-radius:8px;margin:16px 0">`.
     Find a real direct image URL (e.g. images.unsplash.com or
     upload.wikimedia.org) and verify it returns HTTP 200 with
     `curl -sI` before using it. If none verifies, use
     `https://picsum.photos/seed/<slug>/1200/630`.
   - Save the HTML to `.devin/drafts/<slug>.html`.
   - Category by pillar: A→"CBE Assessment", B→"School Fees",
     C→"School Management", D→"School Software", E→"Teacher
     Resources".
   - Write a ≤250-char summary.
5. Publish each draft to the live site (stdlib only — no .env, the
   token is in the environment):

   ```bash
   python3 - <<'PY'
   import json, os, urllib.request
   html = open('.devin/drafts/SLUG.html').read()
   body = json.dumps({
       'title': 'TITLE', 'content': html,
       'category': 'CATEGORY', 'summary': 'SUMMARY',
       'status': os.environ.get('POST_STATUS', 'published'),
   }).encode()
   req = urllib.request.Request(
       'https://mwalimuease.com/api/blog/create/', data=body,
       headers={'Authorization': f"Bearer {os.environ['BLOG_API_TOKEN']}",
                'Content-Type': 'application/json'})
   try:
       r = urllib.request.urlopen(req, timeout=30)
       print(r.status, r.read()[:500])
   except urllib.error.HTTPError as e:
       print(e.code, e.read()[:500])
   PY
   ```

   A 401 means `BLOG_API_TOKEN` doesn't match production — stop,
   record it in the tracker as `{"error": "auth"}` and finish your
   report saying auth failed. A 201 returns the post slug/url.
6. For each published post, check its index status once if creds
   work: `python3 .devin/gseo.py inspect <live-url>` and keep the
   verdict. (Restricted GSC role may not return full detail — that's
   fine, record whatever the call returns; on error skip and note it.)
7. Append results to `.devin/blog-tracker.json` (create if missing)
   as a JSON list of objects:
   `{"date": "YYYY-MM-DD", "title": ..., "slug": ..., "category": ...,
   "status": ..., "url": ..., "target_query": ..., "index_verdict": ...}`.
   `target_query` = the GSC query (or planned keyword) the post aims
   at; `index_verdict` = from step 6, or "skipped". This file is
   per-run scratch — the authoritative history is the live sitemap.
8. Finish with a short report: per post — title, category, status,
   live URL or error, target query, index verdict. Also one line on
   what the GSC/GA4 data influenced in today's choices, or "no SEO
   data" if creds were unavailable.
