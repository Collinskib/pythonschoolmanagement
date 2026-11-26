# Mwalimu Ease — Content Intelligence & SEO Strategy

> Revamped strategy + system documentation, replacing the
> implementation spec that commissioned this system (kept in git
> history) and the original topic-list strategy archived at
> `.devin/archive/content-strategy-v1.md`.
> Phase-1 audit of the old system: `.devin/audit/content-intel-audit.md`.

Website: https://mwalimuease.com/ — blog at `/news/`.
Market: Kenya.

**Business objective:** attract relevant organic traffic from Kenyan
school owners, directors, principals, headteachers, teachers, bursars
and administrators, and convert it into Mwalimu Ease users.

---

## 1. How the system works

Content is no longer picked from a static topic list. A pipeline runs
inside the repo and against the live site:

```
        ┌──────────────────────── runner (agent run) ───────────────────────┐
        │  python3 -m content_engine sync                                    │
        │    discover (7 channels) → dedupe → score ──────────┐              │
        └─────────────────────────────────────────────────────┼────────────┘
                                                              ▼
        mwalimuease.com  ContentOpportunity table  (durable queue, site DB)
              ▲                    │  /api/content/sync|next|mark/ (token)
              │                    ▼
        /manage/content/    agent claims best item → produces content →
        admin dashboard     quality gate → publish/update → mark → inspect
```

Components:

| Piece | Where | What it does |
|---|---|---|
| `content_engine/` | repo, stdlib-only | discovery channels, fingerprint/semantic dedupe, 9-factor scoring, quality gates, site API client, link map, decay scan |
| `ContentOpportunity` + `ContentPerformanceSnapshot` | site DB (portal app) | persistent queue + daily per-page GSC history |
| `/api/content/sync|next|<key>/mark/`, `/api/blog/posts*/` | `portal/api.py` | token-authed JSON API (`Authorization: Bearer $BLOG_API_TOKEN`) |
| `/manage/content/` | `views.content_dashboard` | superuser dashboard: approve/reject/reprioritise opportunities, see funnel + performance |
| `.github/workflows/agent-blog.yml` | 9×/day | runs `.devin/daily-blog-prompt-cloud.md` via Devin CLI |
| `scripts/google-seo.sh` / `.devin/gseo.py` | read-only Google | GSC, URL Inspection, PageSpeed, GA4; gseo.py is the no-plugin fallback |

State that must survive the ephemeral runner lives in the **site DB**
(opportunities, claims, statuses, performance snapshots). `.devin/` files
(`blog-tracker.json`, `content-intel/`) are per-run scratch only.

## 2. Audience and content universe

Every item must serve a real person running or working in a Kenyan
school. Pillars (letters = `pillar` field on opportunities; mapped to
blog categories):

| Pillar | Blog category | Territory |
|---|---|---|
| A | CBE Assessment | CBC/CBE assessment guidance, scoring, learner progress, report cards, policy changes (verify against official sources) |
| B | School Fees | fees management, structures, balances, reconciliation, receipts, budgeting, bursar workflows |
| C | School Management | admissions, records, staff, registers, operations, policies, parent communication |
| D | School Software | school management software, automation, digital records, comparisons, adoption |
| E | Teacher Resources | classroom resources, assessment templates, admin, digital tools, record keeping |

Adjacent territory the discovery engine also mines:

- **Downloadable resources** — admission forms, fee statements,
  registers, budgets, timetables, assessment sheets, checklists.
- **Interactive tools** — fees/assessment/budget calculators, timetable
  and report generators (see `.devin/tools-backlog.md` for the 31-item
  capability map; `work_type=tool` items queue for code work).
- **Seasonal/timely** — school opening, terms, assessment windows,
  admissions deadlines, policy updates — only publish verified dates.

Do not pad every category. Publish where demand and purpose exist.

## 3. Discovery channels (`content_engine.engine.discover`)

Each `sync` run gathers candidates from up to seven channels and records
`discovered_via` on every opportunity:

1. **gsc-gap** — GSC queries with impressions but no adequately
   answering page on the site.
2. **gsc-ctr** — pages with impressions, position ≤12, zero clicks →
   `work_type=refresh` (title/meta promise mismatch).
3. **gsc-decay / refresh-scan** — per-page performance vs older windows
   flags declining posts for refresh (`content_engine refresh-scan`).
4. **suggest** — Google autocomplete expansion of seed terms; real
   phrasing people type.
5. **competitors** — headings/URLs mined from competitor sites
   (cbeanalyzer.com, zeraki.app, …) for angles we lack.
6. **policy** — headline scan of official Kenyan education sources for
   changes worth covering (`.go.ke` sites may be unreachable from some
   runners — the channel degrades, never blocks).
7. **coverage** — seed topics from the pillar maps not yet covered.

GA4 top-pages data joins in for demand signals. Missing Google data is
recorded per-channel as an error and never synthesised — "unknown" is a
valid evidence state.

## 4. Opportunity record, dedupe, cannibalisation

Every opportunity stores: `key` (deterministic intent slug — re-discovery
upserts, never duplicates), topic, proposed headline, primary + related
keywords, search intent, target audience, pillar, evidence (impressions,
clicks, position, queries, competing pages), competitor URLs, content
gaps, `work_type`, mapped Mwalimu Ease feature, authoritative sources,
`requires_verification`, per-factor `scores`, `priority_score`, status,
target/published URL, and an append-only `log`.

Dedupe (`content_engine.dedupe`) compares **search intent, not titles**:
normalised fingerprints + token similarity (≥0.55 = duplicate) against
the live inventory (sitemap + `/news/` listing rebuilt each run) and the
queue. Two pages must never compete for the same intent.

## 5. Scoring (`content_engine.scoring`)

Nine weighted factors — demand, GSC evidence, Kenyan relevance,
commercial intent, competition, content gap, business relevance,
original-value potential, plus a seasonal boost — summed into
`priority_score` with per-factor detail kept in `scores`. Manual approval
on the dashboard always outranks score in the claim order.

## 6. Production workflows (`work_type`)

| work_type | Produced by | Notes |
|---|---|---|
| `article` | agent writes + publishes | the default |
| `commercial` | agent | comparison/buying guides; transparent that Mwalimu Ease is ours; never fabricate competitor info or testimonials |
| `resource` | agent | article containing a genuinely printable template/checklist/table |
| `refresh` | agent | `show-post` → rewrite → `update-post`; keep slug + intent; fix what the gap analysis flagged |
| `tool` | **code required** | agent marks `deferred`; surfaced on the dashboard for prioritised dev work from `tools-backlog.md` |

Tools must solve one problem, work on mobile, explain their maths, give
results without registration, and carry an honest Mwalimu Ease pathway.

## 7. Quality rules — the editorial contract

Every published piece must:

1. Answer the searcher's actual question — early, not after throat-clearing.
2. Give step-by-step processes with Kenyan examples (KSh, real terms).
3. Include original insight, a checklist or a worked example.
4. Cite authoritative sources; verify policy/KNEC/MoE/CBE claims before
   stating them — unverifiable claims are phrased as suggestion or dropped.
5. Carry ≥1 relevant verified image with descriptive alt text.
6. Carry ≥3 relevant internal links (see §8) and a natural, honest
   Mwalimu Ease CTA limited to features that actually exist.
7. Avoid AI-slop phrasing, keyword stuffing, fabricated statistics,
   quotes, testimonials and repetitive intro/conclusion formulas.
8. Be ~1,200–1,800 words unless the work type says otherwise.

`python3 -m content_engine check-article <file>` enforces the mechanical
half (length, structure, image+alt, internal links, FAQ, CTA, banned
phrases, fabrication patterns) — **a post publishes only when the gate
passes.** Prefer real screenshots/diagrams over stock; never reuse one
generic image across unrelated posts.

## 8. Internal linking & clusters

`content_engine.linkmap` clusters the live inventory by intent
(school-fees, cbe-assessment, …) and suggests link targets for a topic
(`linkmap "<topic>"`). Writers weave ≥3 descriptive-anchor links into
every post; refresh work specifically repairs weak linking. Pillar pages
exist only where a genuinely useful overview exists — never artificial
link churn.

## 9. Daily execution loop

`.github/workflows/agent-blog.yml` fires 9×/day (06:00–22:00 EAT). Each
run (see `.devin/daily-blog-prompt-cloud.md`; local twin
`.devin/daily-blog-prompt.md`):

1. `sync` — refresh the queue + push performance snapshots.
2. `next` — claim the best pending item (claim = `in_progress`; stale
   claims expire after 24h so crashes don't wedge the queue).
3. Produce per `work_type`; draft to `.devin/drafts/`.
4. `check-article` gate — publish only on pass (max 2 fix cycles).
5. `publish` / `update-post` → `mark published --url` →
   `inspect` the live URL once.
6. Report; empty queue = report "queue empty" and stop — never pad.

A failed run leaves a `failed`/`in_progress` item the next run can see;
the site-side claim log keeps the whole sequence auditable.

## 10. Refresh & feedback loop

`sync` pushes a `ContentPerformanceSnapshot` (clicks, impressions, CTR,
position, top queries) per news page each run. `ch_performance` turns
high-impression/zero-click pages into `refresh` opportunities;
`refresh-scan` catches decay across windows. Performing pages are left
alone — refresh needs a reason, not a quota.

## 11. Dashboard

`/manage/content/` (superuser only): funnel counts
(discovered→published/failed/rejected), pillar coverage, pending queue
with scores + evidence, per-page performance snapshots, verification
flags. Actions: approve, reject, reopen, set priority, add note — all
append to the opportunity log. Approved items jump the claim queue.

## 12. Operating principles

- Inspect real data before deciding; mark unknowns unknown — never
  invent volumes, difficulty or policy.
- Persistent DB over agent memory; intent dedupe over title matching.
- Quality gate is a hard stop; no quota-driven publishing.
- Claims expire; crashes recover; every transition is logged.
- Google APIs stay read-only; publishing writes go through the
  token-authed site API only.
