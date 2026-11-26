# Phase 1 Audit — Mwalimu Ease Content System

**Date:** 2026-11-26
**Auditor:** Devin (autonomous revamp run)
**Scope:** content strategy, live site inventory, agent infrastructure, publishing
history, GSC + GA4 performance data (90 days, through 2026-11-25), technical SEO.

Raw data collected: `.devin/audit/gsc-queries-90d.json`, `ga4-organic-90d.json`,
`ga4-top-pages-90d.json`, `sitemap.xml`, `pagespeed-home.json` (mobile).

---

## 1. What exists today

### Content inventory (live site)

| Surface | Count / state |
|---|---|
| Blog posts at `/news/<slug>/` | **55 published** (sitemap) — 48 in `blog-tracker.json`, 7 published outside the tracker (older + comparison posts), 1 tracker slug drifted (`free-school-management-software-kenya` → `-in-kenya`) |
| Category pages | 8 (`/news/category/<x>/`, incl. legacy "Education News", "Tutorials", "News", "Blog" categories that predate the pillar taxonomy) |
| Free tools | `/cbe-analyzer/`, `/cbe-points-calculator/`, `/tools/` index — shipped 2026-11-23 as Django templates |
| Commercial pages | `/`, `/pricing/`, `/upgrade/`, `/brochure/`, `/about/`, `/contact/`, `/support/` |
| Other indexable | `/swap/` (standards marketplace), `/docs/*` (blocked by robots.txt — see §6) |

Posts published outside the tracker:

- `mwalimu-ease-vs-zeraki-vs-cbe-analyzer-which-is-right-for-your-kenyan-school`
- `mwalimuease-vs-zeraki-pricing-which-kenyan-school-system-saves-you-more`
- `school-management-systems-in-kenya-why-mwalimu-ease-leads-the-way`
- `stop-typing-the-same-thing-twice-9-practical-ways-to-cut-repetitive-admin-...`
- `several-students-feared-dead-after-fire-breaks-out-in-dormitory-at-utumishi-girls-academy-...` (a breaking-news tragedy piece — **off-strategy**, no product or audience fit, `is_breaking` category. Recommend: keep but never repeat this genre; it cannot convert and adds news-site topical noise.)
- `grade-8-agriculture-and-nutrition-cbc-practice-quiz-interactive-revision` and `step-by-step-cbe-grade-8-integrated-science-guide-...` (student-facing revision content — **off-audience**: the buyer is the school office, not the learner. Deprioritise this genre per strategy.)

### Publishing cadence

45 posts in 15 days (Nov 11–25), 3/day average — the agent is hitting its
quota but the source backlog (15-article plan + pillar lists) is exhausted;
the prompt itself says "if all planned topics covered, write NOTHING".
Recent posts show the agent stretching into adjacent inventory (sick-bay
logbooks, dormitory news) — evidence the static topic list is the bottleneck.
This is exactly the failure the revamp spec describes.

### Agent infrastructure

- `.github/workflows/agent-blog.yml` — 9×/day (03:00–19:00 UTC every 2h), runs
  `devin --print --prompt-file .devin/daily-blog-prompt-cloud.md`, 45-min
  timeout, serialised by concurrency group.
- `.devin/daily-blog-prompt-cloud.md` — per-run contract: fetch sitemap+/news/,
  pick a topic off the static list, write ~1,200–1,800-word HTML, POST to
  `/api/blog/create/`, append to `blog-tracker.json`.
- `.devin/tools-backlog.md` — tools & guides register + 31-item backlog +
  capability map. Tools ship as Django templates (deploy via push→deploy.yml).
- `.devin/gseo.py` + `scripts/google-seo.sh` — read-only GSC/GA4/PSI/CrUX access.
  **Now verified working**: Tier-2 auth (SA + API key + GA4), blog-google
  runner provisioned this session.
- Blog API: **create-only** (`POST /api/blog/create/`, bearer `BLOG_API_TOKEN`).
  No list, no update, no image upload. Dedupe relies on scraping sitemap + /news/.
- IndexNow ping fires on every published save — good.
- Post-deploy guard + feedback-sync agents exist for the product side.

### Quality state of published posts (sampled)

- `fees-statement` post: 1,183 words, 10 H2s, 6 internal links, 1 remote
  Unsplash image with real alt text. On-template, acceptable.
- `mwalimu-ease-vs-zeraki-vs-cbe-analyzer` post: **638 words, zero images,
  2 links** — this is the site's single highest-impression page and it is
  thin. Refresh candidate #1.

## 2. Search performance (GSC, 90 days)

147 unique queries, ~4,600 total impressions, ~50 clicks. Site-level CTR
~1.1%. Most articles < 14 days old → little or no data yet.

### Demand pockets

| Signal | Evidence | Read |
|---|---|---|
| **`cbe analyzer` cluster** | `cbe analyzer` 1,974 imp pos 10.4; `cbeanalyzer` 1,036 imp pos 25; `cbe analyser`/`app`/`school analyzer`/`cbe analizer`/`cbeanalyzer.com` ≈ +80 imp | ~3,400 imp total — **>70% of all site impressions**. Navigational/competitor query; our comparison page ranks pos ~7 and converts almost nothing (5 clicks). The `/cbe-analyzer/` tool (shipped Nov 23) is the right asset — needs to become the ranking page. |
| **Brand** | `mwalimu ease` 234 imp pos 1.0 + `easy mwalimu` 54, `mwalimu pro login` 21, `mwalimu app login`, `mwalimu portal`, `mwalimu hub`, `easymwalimu`, `mwalimu login` | Real navigational demand; homepage + /login capture it. Protect, don't create. |
| **Competitor comparisons** | `zeraki pricing` 58 imp pos 12.2; `zeraki school management system` 17 pos 4.8; `zeraki` 5 | Comparison content already earns the **best organic sessions in GA4** (56 sess to the pricing post). Expand the comparison cluster honestly. |
| **Fee statements** | `fee statement` 25 imp pos 6.2; `fees statement` 25 pos 5.1; `fee statement sample`, `fee balance statement`, `statement of account for school fees` ≈ +20 | ~70 imp, pos 5–6, **0 clicks** → CTR problem + a fee-statement tool would match intent better than the article. |
| **Teacher portals** | `tpad3 2026 login portal` 8, `https //registration.knec.ac.ke/eps` 13, `knec cbe grading system` 8 | Portal/how-to-login queries cluster around our teacher-resources posts. |
| **School ops long tail** | `school vote kenya` 11 pos 7.3, `staff payment register` 9, `fees arrears meaning` 6.8, `class register` pos 2, `november 2026 payslip` | Individual how-to posts ranking page 1 already. |
| **`kssea`/`kcbe`** | `kssea` 13.5 pos, KSSEA/KCBE post live Nov 25 | Emerging policy-driven demand — keep feeding this cluster as senior-school assessment news develops. |

### Pages

- Only ~20 of 55 posts have any GSC impressions; the rest are too new or not
  indexed (URL Inspection on recent posts returns "URL is unknown to Google").
- `/news/mwalimu-ease-vs-zeraki-vs-cbe-analyzer-…/` alone carries **3,166 imp**
  — the site's SEO is currently one comparison page.
- PDF variants (`/news/<slug>/pdf/`) get their own impressions — fine, they
  are real PDFs (ReportLab), not HTML duplicates.
- Category pages have stray impressions (`/news/category/education-news/`
  pos 1 for some query) but zero clicks.

### GA4 (90d organic)

763 organic sessions total; `/login` 258, `/dashboard` 126, `/` 114 — i.e.
most organic traffic is existing users reaching the app, not blog readers.
Blog posts: zeraki-pricing comparison 56 sess (best performer), vs-zeraki
comparison 8, `/news` index 5. **The blog itself is producing < 10% of
organic sessions.** Daily organic ~8–10 sessions, flat — no growth yet
(posts are young; judge again in 30 days).

## 3. Technical findings

- Lighthouse mobile (home): perf 70, LCP **8.6 s** (score 0.01 — heavy hero),
  SEO 92, a11y 87, best-practices 100. Not blocking but worth a fix later.
- robots.txt: allows `/news/`, tools, marketing pages; **disallows `/docs/`**
  even though docs pages earn impressions (they are indexed via links but
  can't be crawled — Google shows them anyway). Decision needed: docs are
  intended to be public per AGENTS.md — flag for review, low priority.
- `/news/` listing paginates correctly (`?page=2`); sitemap is fresh
  (BlogSitemap, daily changefreq).
- Meta: posts use `summary` as meta description, canonical self-references,
  OG/Twitter cards present, breadcrumb nav. No JSON-LD on posts — an
  Article schema + BreadcrumbList markup is an easy structured-data win.
- API gap for the revamp: no way to update a published post or list posts
  programmatically — both needed for the refresh workflow and dedupe.

## 4. Cannibalisation / gaps

**Cannibalisation watch** (not violations — distinct intents, but needs the
link/cluster layer to disambiguate):

- CBE scoring cluster: `how-to-calculate-cbe-assessment-scores` (do),
  `cbe-performance-levels-explained` (understand), `the-cbe-grading-system-ee1-be2` (understand/reference),
  `/cbe-points-calculator/` (do), `/cbe-analyzer/` + `what-is-a-cbe-analyzer` (tool/do).
  Five pages orbit "cbe grading/points" — the calculator + analyzer must be
  internally linked from the explainers so each URL owns its intent.
- Fees cluster: 12 posts — healthy coverage; risk is future near-dupes
  (statement vs arrears vs balance). Intent dedupe must stay strict.

**Real gaps** (spec categories not yet served):

- Tools/resources backlog: 29 of 31 items unbuilt (fee statement generator,
  exam timetable, report-comment generator, markbook printable…).
- No refresh/improvement workflow at all — articles never get updated.
- Seasonal: nothing queued for the Dec–Jan admissions / exam-results /
  school-opening window, which is Kenya's highest-intent season and starts
  in days.
- Commercial: only 3 comparison pages; no "alternatives to cbeanalyzer.com"
  page despite the 3,400-impression query sitting there.
- Off-audience drift: student revision quizzes + tragedy news are live —
  tighten the audience filter.

## 5. What the revamp must change (gap analysis → spec)

| Spec requirement | Today | Build |
|---|---|---|
| Continuous topic discovery | Static list, exhausted | `content_engine/` research pipeline: GSC mining, autocomplete questions, competitor sitemap diff, policy watch, performance feedback → normalised opportunities |
| Opportunity database + fields | `blog-tracker.json` (publish log only) | `ContentOpportunity` model in prod DB + token-authed sync API; survives ephemeral runners; doubles as dashboard data |
| Dedupe on intent | Title-level dedupe in prompt | `dedupe.py` intent fingerprinting (query-normalised token overlap + SERP-intent labels) checked against sitemap AND opportunity DB |
| Scoring | None — agent picked by gut | `scoring.py` rubric over demand evidence, position, intent, audience fit, product tie, competition, freshness — unknowns stay null, never invented |
| Multiple workflows | Articles only (+ ad-hoc tools) | work_type: article / tool / resource / refresh / commercial; tool+resource ship via template deploys; refresh needs a new blog update API |
| Quality engine | Prose checklist in prompt | `quality.py` deterministic gates: length, structure, image+alt, internal links, banned-phrase lint, FAQ, CTA, sources — publish blocked on fail |
| Internal links / clusters | Manual in-article links | `linkmap.py` cluster map from DB; every new post gets computed link targets; pillar pages flagged in DB |
| Daily autonomous run | 9×/day, articles only | Same workflow/cadence, new contract: sync → pick top scored work order → produce → quality gate → publish → record; publish nothing when queue is thin |
| Refresh/performance feedback | None | Performance snapshots in DB; decay + high-imp/low-CTR + unanswered-query detection → refresh work orders |
| Dashboard | None | `/manage/content/` superuser page: funnel counts, approve/reject/prioritise, top pages, gaps by category |
| Persistent research record | Prompt text only | `ContentActivity`-style log on each opportunity (JSON log field + activity rows) |

## 6. Assumptions made for this run

1. Pushing to `main` deploys to production via `deploy.yml`; the user
   explicitly requested push-per-commit, so production-facing changes are
   kept minimal, tested, and pushed in small commits. `.devin/` and
   `content_engine/` artifacts are inert on the server.
2. `ContentOpportunity` data is platform-level (one tenant = the site owner),
   not school-scoped — gated by `is_superuser` like the feedback dev console.
3. `BLOG_API_TOKEN` doubles as the bearer for new read/update/sync endpoints
   (same trust boundary already established for blog writes).
4. Google autocomplete (`suggestqueries.google.com`) is used for related-search
   discovery — public GET, no key, rate-limited politely; degraded gracefully.
5. "Mwalimu Ease feature" claims are validated against `tools-backlog.md`'s
   verified capability map.
6. Old prompt files stay as the fallback contract; the new engine prompt is
   layered on top so a broken engine never breaks the daily run.

## 7. Risks

- The single dominant query (`cbe analyzer`) is navigational to a competitor
  domain — realistic CTR ceiling is low even at pos 3–5; expectations must
  be honest in the strategy (diversification into fee tools + comparisons is
  the hedge).
- 45 posts in 15 days risks a "scaled AI content" footprint if quality dips —
  the refresh + quality gates matter more than velocity. Recommend the daily
  run cap at ~2 publishes/day once the queue is healthy.
- The GH runner lacks `cryptography` for PyJWT — engine must use
  `scripts/google-seo.sh` (plugin venv) rather than calling GSC directly.
