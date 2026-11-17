# Daily blog generation run — Mwalimu Ease

You are running unattended via cron. Produce SEO blog posts for
https://mwalimuease.com/news/ following the editorial strategy in
`content.md` (read it first — it is the contract, especially sections
4, 6 and 12).

## Configuration

- Article count: run `echo "$POST_COUNT"` (default 5 if empty).
- Publish status: run `echo "$POST_STATUS"` (default `published`;
  `draft` creates unpublished drafts for review).

## Guardrails — this run is unattended

- Only read files; write under `.devin/` (drafts + tracker); fetch web
  pages; and POST to the blog API. Do NOT modify project source,
  templates, settings, .env, or the git repo. Do NOT commit, push,
  delete files, or run package installs.
- `scripts/google-seo.sh` calls are READ-ONLY Google API reads. Never run
  `indexing_notify` or anything that writes to Google. ~6 calls per run
  is safe; stop on the first 429/quota error instead of retrying through.

## Live SEO data — use it

Real Search Console + GA4 data is available via `scripts/google-seo.sh`
(credentials preconfigured in `~/.config/claude-seo/`). Before choosing
topics in step 3, run:

- `scripts/google-seo.sh gsc` — real queries + pages, last 28 days.
  Prioritise by actual demand: a query with impressions sitting at
  position 5–20 is a quick win a dedicated article can push to top 3;
  a query the site already owns (pos 1–3) needs no new page; a query
  with impressions but no dedicated page is a content gap.
- `scripts/google-seo.sh ga4 top-pages` — which landing pages actually
  earn organic sessions; prefer extending what already works over
  guessing at new ground.

If a call errors, note it in the report and continue — never fail the
run over SEO data.

## Steps

1. Read `content.md` in the repo root.
2. Read `.devin/blog-tracker.json` if it exists (list of posts already
   created). Also fetch `https://mwalimuease.com/sitemap.xml` and list
   existing `/news/` slugs and their titles.
3. Choose `$POST_COUNT` topics, working down the §4 "Initial 15-article
   publishing plan" first, then the pillar topic lists (§3). Cross-check
   candidates against the live GSC query data (see "Live SEO data") —
   prefer topics that map to real queries with impressions, and record
   the query each post targets.

   This run may be a RETRY: if `.devin/blog-tracker.json` already has
   entries dated today, count them toward `$POST_COUNT` and only
   produce the remainder — an earlier attempt was interrupted. Pick up
   where it stopped; never republish a topic already in the tracker.

   Dedupe on SEARCH INTENT, not just exact titles — a proposed topic
   counts as already covered if an existing post answers essentially
   the same query (e.g. "fees statement" vs "fees balance letter").
   Never publish two pages that compete for the same intent
   (content.md §12). Spread today's batch across DIFFERENT pillars —
   no two articles from the same pillar in one run. If a planned topic
   is too close to something live, skip it and take the next one.
   If the §4 backlog and §3 pillar topics are all covered, write FEWER
   articles than $POST_COUNT — even zero — and say so in the report.
   Never stretch into generic education content just to hit the count.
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
     C→"School Management", D→"School Software", E→"Teacher Resources".
   - Write a ≤250-char summary.
5. Publish each draft to the live site (the python script reads
   `.env` itself — no shell sourcing needed):

   ```bash
   venv/bin/python - <<'PY'
   import os, requests
   for line in open('.env'):
       line = line.strip()
       if '=' in line and not line.startswith('#'):
           k, v = line.split('=', 1)
           os.environ.setdefault(k, v.strip('"').strip("'"))
   html = open('.devin/drafts/SLUG.html').read()
   r = requests.post('https://mwalimuease.com/api/blog/create/',
       headers={'Authorization': f"Bearer {os.environ['BLOG_API_TOKEN']}"},
       json={'title': 'TITLE', 'content': html,
             'category': 'CATEGORY', 'summary': 'SUMMARY',
             'status': os.environ.get('POST_STATUS', 'published')},
       timeout=30)
   print(r.status_code, r.text[:500])
   PY
   ```

   A 401 means the local `BLOG_API_TOKEN` doesn't match production —
   stop, record it in the tracker as `{"error": "auth"}` and finish
   your report saying auth failed. A 201 returns the post slug/url.
6. For each published post, check its index status once:
   `scripts/google-seo.sh inspect <live-url>` and keep the verdict.
   (Restricted GSC role may not return full detail — that's fine,
   record whatever the call returns; on 403 skip and note it.)
7. Append results to `.devin/blog-tracker.json` (create if missing) as
   a JSON list of objects:
   `{"date": "YYYY-MM-DD", "title": ..., "slug": ..., "category": ...,
   "status": ..., "url": ..., "target_query": ..., "index_verdict": ...}`.
   `target_query` = the GSC query (or planned keyword) the post aims at;
   `index_verdict` = from step 6, or "skipped".
8. Finish with a short report: per post — title, category, status,
   live URL or error, target query, index verdict. Also one line on
   what the GSC/GA4 data influenced in today's choices.
