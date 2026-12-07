# Mwalimu Ease — Tools & Guides Growth Engine

Operating state for the daily free-resource program (see the agent brief).
Companion to `blog-tracker.json` (blog posts) — this file tracks **tools &
guides**, which ship as Django templates deployed via `deploy.sh`.

## Capability map (verified against the codebase — only advertise what exists)

| Mwalimu Ease capability | User problem | Audience | Free-resource angle |
|---|---|---|---|
| Marks entry → CBE report cards, EE/ME/AE/BE levels, class analytics | Computing levels & class stats by hand | Teachers, DOS | CBE exam/points analyzers, merit-list tools |
| `assessments` portal: question bank, paper builder, exam engine, marking queue, item analysis | Composing/marking exams | Teachers | Exam timetable generator, paper-checklist guides |
| Fee records: payments, receipts, arrears, M-Pesa reconciliation | Statements, balances, reminders | Bursars, owners | Fee statement/balance generators |
| Timetable auto-generation | Clash-free timetables | Admins | Exam/class timetable generators |
| `certificates` app: official certs, KPSEA/KJSEA/KSSEA registers, QR verify | Issuing/verifying documents | Admins, parents | Certificate guides, verification pages |
| Elections module | Prefect elections | Teachers | Ballot/tally tools |
| Student registry + promotion wizard | Class lists, year-end promotion | Admins | Promotion planner, register templates |
| Attendance / register scans | Daily registers, attendance % | Teachers | Attendance calculator, printable registers |
| Payroll (`payroll`) | Staff pay, deductions | Bursars | Statutory deduction explainers (verify yearly) |
| Meals (`meals`), Health (`health`), StaffOps (`staffops`) | Kitchen, clinic, gate/store | Support staff | Meal costing, sick-bay log templates |
| Mwalimu Darasa | Virtual classes | Teachers/learners | Revision timetable planner |
| Mwalimu Hub | Shared teacher resources | Teachers | Cross-link from every tool |
| Selective student payments + `is_paid` Pro | Cost of going digital | Owners | "Cost of manual records" calculators |
| Public docs at `/docs/` | Onboarding/help | All | Internal-link targets from every tool |

## Live demand signals (GSC 28d, pulled 2026-11-23)

- `cbe analyzer` + `cbeanalyzer` + `cbe analyser` — **85 imp, pos ~4–10**, no
  dedicated tool page yet → **highest-priority gap**.
- `fees statement` / `fee statement` / `fee balance statement` / `fee statement
  sample` — **~35 imp** → fee statement generator.
- `zeraki pricing` (17 imp, pos 4.6) — comparison page already wins; keep
  linking tools to it where relevant.
- `how to calculate cbe of a school` — class/school-level aggregates → analyzer.
- Long tail: `knec cbe grading system`, `cbe performance levels`,
  `prefect voting`, `fees arrears meaning`, `kssea`.

## Resource register

| Date | Resource | Type | URL | Primary keyword | Intent | Capability promoted | CTA | Status | Performance |
|---|---|---|---|---|---|---|---|---|---|
| 2026-11-23 | CBE Points Calculator | Tool | /cbe-points-calculator/ | cbe points calculator, kjsea points | Convert EE1–BE2 → points + weighting | Marks→report cards | Landing + blog | Published | new |
| 2026-11-23 | CBE Exam Analyzer | Tool | /cbe-analyzer/ | cbe analyzer, cbe analyser, cbe exam analyzer | Paste class marks → levels, ranking, distribution | Marks entry → auto levels → report cards + analytics | Landing#features + /docs/assessments-and-report-cards/ | Published | new |
| 2026-11-23 | Free Tools index | Directory | /tools/ | free school tools kenya | Discover tools | All | Per-tool | Published | new |

## 30-day opportunity backlog (ordered by priority; re-score weekly against GSC)

| # | Resource | Type | Primary keyword | Capability tie-in |
|---|---|---|---|---|
| 1 | CBE Exam Analyzer | Tool | cbe analyzer | Marks→report cards |
| 2 | School Fee Statement Generator | Tool | fee statement sample / fees statement | Fee records |
| 3 | Exam Timetable Generator | Tool | exam timetable template kenya | Timetable module |
| 4 | Report Card Comment Generator | Tool | cbe report card comments | Report cards |
| 5 | Grade 10 Pathway Selector Helper | Tool/Guide | cbe pathways, grade 10 pathway selection | Student registry, pathways |
| 6 | Scheme of Work Generator | Tool | scheme of work template kenya | Mwalimu Hub resources |
| 7 | Merit List / Class Ranking Generator | Tool | merit list maker | Marks analytics |
| 8 | Fee Balance Calculator | Tool | calculate school fees balance | Fee records |
| 9 | Class Register (Printable) Generator | Tool | class register template | Attendance |
| 10 | Attendance Percentage Calculator | Tool | attendance percentage calculator | Attendance |
| 11 | Lesson Plan Template (CBC) | Tool | cbc lesson plan format | Hub, Darasa |
| 12 | Teacher Workload Calculator | Tool | teacher workload kenya | Payroll/timetable |
| 13 | Revision Timetable Planner | Tool | revision timetable | Darasa |
| 14 | Fee Reminder Letter Generator | Tool | fee reminder letter | Comms/notifications |
| 15 | Student Admission Letter Generator | Tool | admission letter template | Admissions |
| 16 | End-of-Term Report Checklist | Guide | end of term school report | Report cards |
| 17 | Promotion Planner | Tool | student promotion kenya | Promotion wizard |
| 18 | Election Ballot + Tally Tool | Tool | school prefect election | Elections module |
| 19 | Leaving Certificate Guide | Guide | school leaving certificate kenya | Certificates |
| 20 | KPSEA/KJSEA Register Guide | Guide | kpsea register | Cert registers |
| 21 | Meal Plan Cost Calculator | Tool | school feeding cost per child | Meals |
| 22 | Sick Bay Logbook Template | Tool/Guide | sick bay record book | Health |
| 23 | Bursary/Sponsor Tracker Guide | Guide | recording bursaries school fees | Fees |
| 24 | KJSEA Placement Weighting Explorer | Tool | kjsea placement 20/20/60 | (extends calculator) |
| 25 | School Term Dates Planner | Tool | kenya school term dates | Calendar |
| 26 | Staff Payroll Deductions Guide | Guide | sha nssf paye 2026 | Payroll (verify rates) |
| 27 | Library Stocktake Template | Tool/Guide | library register | Library |
| 28 | Gate/Leave-Out Register Template | Guide | leave out sheet | StaffOps gate |
| 29 | Markbook (Grade Book) Printable | Tool | markbook template kenya | Marks entry |
| 30 | School Clearance Checklist Generator | Tool | school clearance form | Clearance |
| 31 | "Cost of Paper Records" Calculator | Tool | school management software cost | Pro conversion |

Rules for future runs:
- Re-check `.devin/blog-tracker.json` + this register before picking a topic;
  dedupe on search intent, not titles.
- Re-pull `python3 .devin/gseo.py gsc` before choosing — prefer real demand.
- Tools are templates under `templates/portal/public/` with `{% include
  'portal/public/partials/tool_styles.html' %}` for shared styles; root-level
  slugs (`/name/`), registered in `portal/urls.py`, `PortalSitemap`, and the
  public nav Tools dropdown (desktop + mobile drawer).
- Structured data: WebApplication + BreadcrumbList. FAQ JSON-LD adds nothing
  (FAQ rich results deprecated) — FAQs still valuable as on-page content.
- GA4 is on every page (G-4LVGQ5VVW2) — fire `gtag('event', ...)` on tool
  actions + CTA clicks, guarded by `typeof gtag === 'function'`.
- Deploy = commit + push to `main` → GitHub Action → cPanel deploy.sh.
