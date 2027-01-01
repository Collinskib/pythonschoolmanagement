# Project Notes

## Tests

Run tests against the in-memory SQLite settings module (production defaults to
MySQL via `.env`):

```bash
DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings venv/bin/python manage.py test portal.tests_clearance portal.tests_calendar portal.tests_notifications elections assessments
```

`test_settings.py` also sets `RATE_LIMIT = 1000000` — the global 100 req/min
limiter trips mid-suite since all test traffic comes from 127.0.0.1.

Older suites (`portal/tests.py`) were written before
`SchoolApprovalMiddleware` and fail because their test schools default to
`approval_status=PENDING` — new tests must create schools with
`approval_status='APPROVED'`.

## Student promotion

`/students/promote/` is a 2-step wizard (admin only): each class
(grade + stream with active students) gets a destination dropdown
(any stream in the school, "keep here", or "graduate to alumni";
defaults follow the legacy next-grade rule). If a chosen target stream
still has students who aren't moving, a confirmation screen offers
per-class merge / cancel-move / promote-occupants-first radios. A bare
POST with no `dest_*` fields still runs the old auto-promote defaults.
`revert_promotions` is unchanged and undoes everything via
`previous_grade`/`previous_stream`.

## Grade/Stream structure lifecycle (archival)

Grades and streams are NEVER hard-deleted anymore — `GradeDefinition` and
`StreamDefinition` carry `is_active`/`archived_at` (migration 0136, additive).
`save_structure`, `initialize_standard_structure` and the `delete_grade`/
`delete_stream` endpoints all archive instead of deleting; re-submitting or the
`restore_grade`/`restore_stream` endpoints restore. Students, marks and report
history keep their FKs intact regardless. Queries that need only-active rows
must filter explicitly (`is_active=True`) — most historical queries should NOT.
New-enrolment pickers (add/edit student, promotion destinations) filter active;
the mobile API deliberately stays unfiltered since it also resolves existing
students' grade/stream ids. The setup wizard structure step has school-type
presets + a global stream-template input; presets only ADD ticked grades, never
untick (unticking = archiving). Tests: `portal.tests_structure_archival`.

## Scheduled jobs

Assessment marks-entry deadline reminders are sent by an idempotent management
command — run daily via cron:

```bash
venv/bin/python manage.py send_assessment_reminders        # notify teachers with missing marks 3 days out
venv/bin/python manage.py send_assessment_reminders --days 7
```

Notifications older than 14 days are purged automatically when anyone opens
`/notifications/`, and by a cron command covering all schools:

```bash
venv/bin/python manage.py purge_old_notifications          # delete notifications > 14 days old
venv/bin/python manage.py purge_old_notifications --days 30
```

Onboarding activation jobs/reporting — run reminders periodically (for example
hourly or daily) and use the metrics command for funnel snapshots. Both are
backed by first-milestone `ActivationEvent` rows:

```bash
venv/bin/python manage.py send_onboarding_reminders        # state-aware pending/setup/teacher/learner/inactive lifecycle reminders
venv/bin/python manage.py onboarding_metrics               # JSON funnel: approval-return, setup, activation, import conversion
```

Darasa (virtual classes) reminders + retention — run periodically via cron:

```bash
venv/bin/python manage.py darasa_reminders                 # every ~15 min: session-soon + task-due notices
venv/bin/python manage.py darasa_retention                 # daily: purge expired recordings + old access-log rows
```

## Mwalimu Darasa (`darasa` app) — at `/darasa/`

Virtual-class module (todaysupdate.pdf blueprint): live class scheduling,
Subject Spaces, notes, assignments, attendance, recordings, parent/secretary
views.

- **Actors** — staff (admin/teacher) use normal login; learners use the PIN
  session (`SESSION_STUDENT`/`SESSION_SCHOOL`, same as assessments); parents
  are `role=PARENT` users; secretaries are `SupportStaffProfile` ops-roles.
  All gates live in `darasa/access.py` (`darasa_required`, `learner_required`,
  `staff_required`, `can_manage_space`). Module availability =
  `DarasaSettings.enabled` + `school.is_paid` (`module_available`).
- **Routes** — staff under `/darasa/…`, learners `/darasa/learn/…`, parents
  `/darasa/parent/…`, secretary `/darasa/office/…`, LiveKit webhook
  `/darasa/media-events/`. `darasa:home` redirects by actor kind.
- **Live media** — provider abstraction in `darasa/media.py` (LiveKit).
  Env vars: `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`,
  `LIVEKIT_WEBHOOK_SECRET` (all optional). Unset → everything works except
  joining an actual call; the room template shows "media server not
  configured". `media_events` verifies the webhook HMAC signature.
- **Attendance** — derived from `VcParticipantLog` join/leave rows by
  `services.compute_attendance` (rejoin grace + min-present-% + late rules
  from `DarasaSettings`), written by `finalize_attendance`; teacher can
  correct until locked.
- **Subject Spaces** — `ensure_spaces(school)` auto-creates one space per
  (stream, subject) covered by `SubjectAssignment`s for the active term.
  Regular spaces are implicitly open to the stream (`space.students()`);
  only revision spaces (`is_revision=True`) use `SpaceEnrolment` rows.
- **Notifications** — via `portal.notifications.notify` (in-app only — no
  SMS/email channel); `dedupe_key` makes cron sends idempotent.
- **Marks** — `assignment_push_marks` copies released scores into the
  school markbook on a chosen `portal.Assessment` (weight_pct).
- **Tests** — `DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings
  venv/bin/python manage.py test darasa`.

## Google SEO data (GSC / GA4 / PageSpeed)

Live Google data for mwalimuease.com is wired up and read-only via
`scripts/google-seo.sh` (resolves the blog-google runner from the Devin
plugin cache; credentials in `~/.config/claude-seo/` — service account
`devin-gsc@mwalimu-ease.iam.gserviceaccount.com` is a Restricted user on
GSC domain property `sc-domain:mwalimuease.com` and a Viewer on GA4
property `529259581` = the "kissawaimarks" GA4 property, which owns
measurement ID `G-4LVGQ5VVW2`):

```bash
scripts/google-seo.sh gsc                    # queries+pages, last 28d (add --days, --dimensions)
scripts/google-seo.sh gsc-sites              # which properties the SA can see
scripts/google-seo.sh inspect <url>          # index status, canonical, last crawl
scripts/google-seo.sh pagespeed <url>        # Lighthouse + CWV lab metrics
scripts/google-seo.sh crux <url>             # CrUX field-data history (site has too little traffic yet)
scripts/google-seo.sh ga4 [organic|top-pages|device|country] [--days N]
scripts/google-seo.sh auth                   # credential check
```

Rules: read-only calls only — NEVER run `indexing_notify` (blog posts are
ineligible for the Indexing API). GSC data lags 2–3 days. A handful of
calls per run is fine; stop on the first 429. The daily blog job
(`.devin/daily-blog-prompt.md`) uses `gsc` + `ga4 top-pages` for topic
selection and `inspect` post-publish; tracker entries record
`target_query` and `index_verdict`.

Env note: the blog-google plugin's official `setup_environment.py` installs
a 50-package hash-pinned lockfile (google-ads, matplotlib, numpy, grpcio)
that exceeds its 900s timeout on this box. The plugin `.venv` was
hand-installed with only the subset these read-only ops need
(`google-api-python-client`, `google-auth*`, `google-analytics-data`,
`requests`, `httplib2`) and stamped via `.venv/.requirements.stamp`
(sha256 of `requirements.lock`). If a heavy subcommand
(`keyword_planner`, `google_report`, `nlp_analyze`, `youtube_search`) is
ever needed, it will fail on imports — run the official setup with a
bigger timeout then. `.devin/gseo.py` remains a no-dependency fallback
for gsc/ga4/inspect.

## Assessment Portal (`assessments` app)

Implements the Assessment Portal blueprint (`Mwalimu_Ease_Assessment_Portal_Blueprint.pdf`)
in phases. Built so far (blueprint modules 1–2):

- `Question` — banked items (MCQ / true-false / matching / short answer /
  structured / essay) tagged by subject, grade, strand, topic, difficulty.
  `school=None` = centrally curated library item (read-only to schools).
- `AssessmentPaper` — a composed test; `paper_code` is generated in the
  blueprint format `ME-[Subject]-[Grade]-[Term]-[Version]` (unique per school);
  `-MS` suffix for its marking scheme. Lifecycle: DRAFT → IN_REVIEW →
  PUBLISHED → CLOSED; only drafts/in-review are editable.
- `PaperSection` / `PaperItem` — sections and ordered question placement.
- `PaperAssignment` — publishes a paper to a stream with an open/close window,
  attempt limit and shuffle flags (consumed by the future exam engine).
- `Student.exam_pin_hash` — learner sign-in is admission no + PIN (hashed,
  shown once at generation); manage via `/assessments/pins/`.

Also built (blueprint module 3 — exam engine, `assessments/exam_views.py`):

- Learner portal at `/assessments/exam/` — school code + admission no + PIN
  sign-in (session keys `learner_student_id`/`learner_school_id`, NOT a Django
  `User`; `learner_required` decorator guards learner views).
- `ExamAttempt` — server-fixed `deadline` (start + duration + grant minutes);
  stored `question_order`/`option_order` for shuffles; tab-switch + IP logs.
- `ExamResponse` — autosaved via POST `/save/` (~30s); answers stored against
  ORIGINAL option indices (display→original mapped server-side).
- `finalize_attempt()` — auto-marks MCQ/TF/matching/short-answer, flags
  subjective items `needs_marking`; called on submit, on deadline expiry and
  lazily whenever staff open results.
- Marking: `/assessments/marking/` queue → assignment results → per-attempt
  marking → `RELEASED` makes scores+feedback visible to the learner.
- `ExamGrant` — per-learner extra attempts/minutes with a required reason.

Also built (blueprint module 4 — paper/scheme generator,
`assessments/pdfgen.py` + `download_views.py`):

- `/assessments/papers/<id>/download/` — paper, scheme or both (zip) in
  PDF (reportlab) or Word (python-docx), colour or grayscale.
- Locked brand header, `paper_code`/`-MS` scheme code, QR footer pointing at
  public `/assessments/verify/<school_code>/<paper_code>/` (no auth, no
  question content leaked).
- Scheme files get a licence watermark + `PaperDownload.watermark_id`
  (e.g. `DL-7X4K2`) traceable at `/assessments/downloads/`; each download
  also hits the ActivityLog.
- Deps added: `qrcode==8.2`, `python-docx==1.2.0` (+`lxml`).

Also built (blueprint module 5 — results & analytics, `analytics_views.py`):

- `/assessments/marking/<assignment_id>/analytics/` — mean/median/high/low,
  CBC performance levels (EE ≥80, ME 60–79, AE 40–59, BE <40), class
  ranking, item analysis (avg marks, % full marks, Easy/Moderate/Hard,
  MCQ distractor counts).
- Export-to-marks action pushes fully-marked scores into `portal.Mark`
  under a chosen report-card `Assessment` — feeds the report cards.
- Notifications: parents (via `ParentStudentLink`) are notified when a
  paper is assigned to their child's stream and when results release.

Also built (blueprint phase-5 admin pieces):

- **Moderation workflow** — `AssessmentModerator` grants teachers publish
  rights (admins always can); teachers only submit for review. Moderators
  approve or "return for revision" with a `review_note`; both actions
  notify the author + moderators. Manage at `/assessments/moderators/`
  (admin only).
- **Licence check** — branded downloads are gated on `school.is_paid`
  (same flag other Pro features use); everything else stays free.
- **Usage report** — `/assessments/usage/` (site superuser only): per-school
  papers/assignments/attempts/downloads, central-library question usage,
  recent download activity across tenants.

Not built (out of scope per user): SMS/M-Pesa integrations. Remaining
blueprint gaps are minor: offline answer queue sync is handled by
autosave-resume, and email channels would slot into `notify()`.

## Certificate Management Portal (`certificates` app)

Implements `Certmanager.pdf` (blueprint v1.1) — official Kenyan certificate
generator plus KPSEA/KJSEA/KSSEA document registers. The legacy public
generator (`generate_simple`/`generate_bulk`, PIL-based `CertificateTemplate`/
`GeneratedCertificate`) is untouched; staff hitting `/certificates/` are
redirected to the portal.

- `/certificates/manage/` — dashboard tabs: Dashboard, Pending, All
  Certificates, Templates, Signatories, Bulk, KPSEA, KJSEA, KSSEA, Reports,
  Audit Log. Green "Issue Certificate" opens `/manage/generate/`.
- Models (`certificates/models.py`): `Signatory`, `OfficialTemplate`
  (category, 3-letter `code`, title, wording `{{award}}/{{date}}/{{name}}`,
  palette, orientation, name_color, signatories M2M — layout zones A–F,K
  locked), `Certificate` (Draft→Pending→Approved→Issued, Revoked needs a
  reason; `reissued_from` links corrections), `CertificateBatch`,
  `CertNumberSequence` (GLOBAL per year+code — numbers are platform-unique
  so public verification is unambiguous), `AssessmentCohort`,
  `AssessmentRecord` (Register→Received→Verified→Issued→Archived, collector
  fields, replacement flow), `Discrepancy`.
- `official.py` — reportlab renderer enforcing the locked zones: Kenya
  emblem badge | tricolor divider | school logo, three header lines
  (logo pulled from `SchoolBranding.logo`, reused as ~10% watermark),
  ribbon frame + tricolor top/bottom bands, `CERTIFICATE OF {title}`,
  brush-script name auto-fit 24–44pt, citation, up to 3 signatory
  lines, QR + `SCH-YYYY-CAT-000001` (assigned on first real render via
  `ensure_number`). QR/verify URLs use the random `qr_token`, not the
  number. `DancingScript-*.ttf` in `static/certificates/fonts/` were
  corrupt placeholders — replaced with real TTFs from fonts.gstatic.com.
- Theming is per-template: `palette` preset (KENYA/BLUE/GOLD) plus per-colour
  hex overrides `body_color`/`trim_color`/`accent_color`/`title_color`
  (blank = inherit preset) and `name_color`; fonts `title_font`,
  `name_font` (script list only — locked to brush scripts per blueprint),
  `body_font` resolve via `official._fonts` with `safe_font` fallbacks.
  The template form's Preview button POSTs to `template_preview_draft`
  (unsaved render).
- Permissions: ADMIN does everything; TEACHER can create drafts/bulk for
  their assigned class stream only (`_teacher_scope`), view elsewhere.
- Bulk: stream / grade / manual ticks / typed names / CSV-XLSX upload
  (adm no. or name match; columns award, achievement optional) → review
  screen flags errors in red → one batch submitted for approval. Outputs:
  merged print-run PDF or ZIP (rendered on demand — no job queue; the
  >20 async rule is a documented gap).
- Public verify: `/certificates/verify/` (lookup) and `/verify/<token>/`,
  shows name/type/date/school/status only, rate-limited 30/min per IP.
- National modules: per-level dashboard (registered/received/issued/
  uncollected/discrepancies + 30d & 7d alerts), cohorts per year, CSV/XLSX
  register import, bulk receive (date/by/condition/delivery note),
  verify cross-checks name/index vs the Student register → auto-opens
  discrepancies on mismatch, issue records collector+relation+ID type+proof
  scan, replacement request → admin approve creates linked record.
  Exports: Excel register per cohort (+status/from/to filters), plus the
  cert issuance register (Excel / print-PDF) and ActivityLog audit tab.
- Tests: `certificates/tests_portal.py` (19 tests) — run with
  `DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings venv/bin/python
  manage.py test certificates.tests_portal`.

## WhatsApp Invoicing + Communication Consent (`portal` app)

Platform-prepared student licence invoices shared manually through WhatsApp,
plus Kenya DPA 2019 communication-consent infrastructure.

- **Services** (`portal/communications.py`): `normalize_kenyan_phone` (07/01/+254
  → `2547…`/`2541…`, rejects non-mobile), `create_platform_invoice` (reuses
  `payments.create_payment_request` with `initiated_by=PLATFORM` — server-side
  pricing, tenant validation, licensed/open-request learners excluded),
  `build_invoice_message` (transactional by default; marketing copy only when
  the recipient has current opt-in consent; always preserves the KSh 5,000/yr
  school-wide maintenance distinction), `mark_invoice_shared` (audit event +
  `shared_at`/`share_count` — NEVER proof of payment), `acknowledge_notice`,
  `update_preferences`, `withdraw_marketing`/`apply_stop` (creates
  `MarketingSuppression`), `verify_contact` (independent admin verification).
- **Models**: `PrivacyNoticeVersion` (versioned notices — new active version
  re-prompts users), `CommunicationProfile` (per-user WhatsApp number,
  authorization status UNCONFIRMED/CONFIRMED/VERIFIED/REVOKED, notice
  acknowledgement, marketing consent timestamps), `CommunicationEvent`
  (append-only audit — save/delete of existing rows raises ValueError),
  `MarketingSuppression` (active suppression blocks resubscription without
  fresh affirmative action). Invoice fields live on `StudentPaymentRequest`:
  `initiated_by`, `recipient_*`, `quotation_requested(+_note)`,
  `marketing_allowed` (snapshot), `shared_at`, `share_count`.
- **Admin** (superuser-only, `portal/admin.py` SchoolAdmin): Master Schools row
  action (sticky-right Actions column) → `/admin/portal/school/<id>/whatsapp-invoice/`
  composer (recipient verification, quotation-request attestation, learner
  picker with search/grade/stream filters, live total) → detail page with
  preview + manual click-to-chat share/resend endpoint. History at
  `…/invoices/`. `CommunicationProfile` is a READ-ONLY inline on User admin —
  staff cannot fabricate consent.
- **User flows** (`portal/communication_views.py`): `/account/privacy-update/`
  (versioned notice review; "remind me later" defers per session only),
  `/account/communications/` (permanent settings), `/communications/stop/`
  (public no-login STOP), `/communication-policy/`.
  `PrivacyNoticeMiddleware` redirects users whose migration-created profile
  lacks the active notice acknowledgement; users with no profile (new/test
  accounts) are not locked out.
- **Migration `0133`**: seeds notice version `2026-12` and blank UNCONFIRMED
  profiles for existing school users — marketing consent FALSE, nothing
  backdated. Registration (`setup_wizard`/`school_setup`) records privacy
  acknowledgement + contact authorization + optional unchecked marketing
  opt-in via `registration_preferences`.
- **Lawful bases** (documented in templates/communication_policy):
  administrative = contract/legitimate interest; marketing = prior consent.
- **Tests**: `portal/tests_communications.py` (25 tests). NOTE: new templates
  use Tailwind classes — after editing templates rebuild
  `static/css/tailwind.css` with
  `npx -y tailwindcss@3.4.10 -c tailwind.config.js -i <input> -o static/css/tailwind.css --minify`
  (see scripts/build_landing_css.sh for the input.css pattern) or new classes
  silently render unstyled.

## Selective Student Payments (`portal` app)

Per-learner premium purchases on top of the school-wide `School.is_paid`
Pro flag. School pays for N picked learners; WhatsApp remains the
(only) payment channel — opening it is never proof of payment.

- Models (`portal/models.py`): `PaidFeature` (platform config — `code`,
  `unit_price`, `billing_days`, `enforce_paywall`; NOT school-owned),
  `PaymentReferenceSequence` (global `SPR-YYYY-NNNNN`),
  `StudentPaymentRequest` (PENDING → AWAITING_VERIFICATION → PAID /
  REJECTED / CANCELLED / EXPIRED; prices snapshotted server-side),
  `StudentPaymentRequestItem` (name/adm snapshot per learner),
  `StudentEntitlement` (unique per student+feature; re-verification
  updates in place — duplicates impossible).
- Services (`portal/payments.py`): `create_payment_request` (validates
  tenant + eligibility, rejects covered/on-open-request learners;
  `select_all_eligible=True` picks server-side), `verify_payment`
  (`select_for_update`, atomic + idempotent activation, skips
  transferred/alumni learners), `reject_payment`, `cancel_request`,
  `build_whatsapp_url`, `student_has_feature` (Pro school → always
  True; feature absent/not enforced → True = legacy behaviour),
  `coverage_summary`.
- Default feature: migration `0111` seeds `PaidFeature(code='pro',
  name='Pro Features (per learner)', unit_price=110, billing_days=None,
  enforce_paywall=True)` — a one-off KES 110 purchase that never expires.
  The Student Payments dashboard is never empty by default.
- Access gates: `student_has_feature(student, 'pro')` gates
  `assessments/exam_views.learner_login` (paid learners only at free
  schools). `student_is_pro(student)` = school `is_paid` OR live 'pro'
  entitlement — drives per-learner benefits:
  `add_pdf_watermark_and_footer(c, school, student)` skips the
  "TEST ONLY" watermark for a paid learner's report card even when the
  school isn't Pro (school-wide outputs like the student registry stay
  school-gated). `enforce_paywall=False` remains the opt-in default for
  other `PaidFeature` rows.
- **PDF paywall**: every PDF endpoint is gated for free accounts.
  `pdf_gate_school(request)` (school-level docs: registry, staff ID
  cards, calendar, clearance, admission letters, result schedules,
  election results/winner certs, cert template samples, generic certs,
  `export_borrow_policies?fmt=pdf`) and
  `pdf_gate_students(request, students)` (learner docs: report cards,
  `generate_reports_html`, transcripts, progress reports, student ID
  cards, result slips, official/leaving certificates incl. batch+bulk)
  both render `portal/pro_required.html` (403) with a "Pay for
  students" CTA → `/payments/pro/select/`. Learner docs open when every
  learner in scope has a live 'pro' entitlement; school docs need
  `is_paid`. Timetable PDFs keep their own `_timetable_pdf_paywall`
  (template updated with the same CTA). Mobile report endpoints use
  `_learner_report_denied` (JSON 403 `pro_required`).
- Views (`portal/payment_views.py`, admin role only): `/payments/`
  dashboard, `/payments/<feature>/select/` picker (search/grade/stream
  filters, per-row covered/pending/eligible badges, sticky summary),
  `students.json` (500-row display cap — use select_all for full
  coverage), `/payments/r/<ref>/` detail + WhatsApp CTA + cancel.
- Verification desk: Django admin `StudentPaymentRequestAdmin`
  (`mark_paid`/`mark_rejected` actions) — superuser-only like the
  feedback admins. `PaidFeature` rows are also created there (pricing
  is platform config, never hardcoded in templates).
- Nav: "Student Payments" under School Settings (admins).
- Tests: `portal/tests_payments.py` (36 tests) — run with
  `DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings venv/bin/python
  manage.py test portal.tests_payments`.

## Health (`health` app) — school clinic / nurse station

Server-side copy of the cbcsms `/dashboard/nurse` feature set, at `/health/`:

- `HealthRecord` — clinic visit/incident log. Types ILLNESS/INJURY/CHECKUP/
  MEDICATION/INCIDENT/EMERGENCY/OTHER; severity MILD→CRITICAL; outcome
  (ONGOING_TREATMENT/IMPROVING/RECOVERED/SENT_HOME/REFERRED); complaint,
  symptoms, diagnosis, treatment, medication given, hospital referral,
  follow-up required/date/notes, parent-notified block
  (notified_at/contacted_by/response), attended_by. SEVERE/CRITICAL records
  notify all school admins via `notify()`.
- `Vital` — temp/pulse/BP/weight/height/SpO2 captures, linkable to a record.
- `MedicalProfile` — per-student (OneToOne) blood group, genotype, allergies,
  chronic conditions, emergency notes; edited inline at `/health/profiles/`.
- `MedicationLog` — dose log; `ClinicSupply` — inventory with
  `reorder_level` → `is_low` and a ±adjust action; `Immunization` — vaccine
  tracker with `next_due` → due/overdue alerts.
- Dashboard stats mirror the SPA: today's visits, active cases, follow-ups
  due, critical alerts, checkups this month, vitals, meds today,
  immunizations, emergencies, referrals.

## Meals (`meals` app) — at `/meals/`

Server-side copy of the cbcsms `/dashboard/meals` feature set:

- `MealPlan` — name/code, `plan_type` (BREAKFAST_ONLY…FULL_BOARD/CUSTOM;
  `PLAN_MEALS` maps type→meal list, CUSTOM uses `custom_meals` CSV),
  `term_fee` + `daily_rate`, `is_active`. Deleting a plan with assignments
  deactivates instead.
- `MealAssignment` — student + plan + optional `AcademicTerm`, allergy flag +
  details; duplicate (student, plan, term) actives are blocked.
- `MealAttendance` — daily register; unique (school, student, date, meal_type).
  `/meals/daily/` renders one checkbox grid (assignments × the plan's meal
  types); saving replaces the day's ticks.
- `/meals/kitchen/` — expected-vs-served per meal + allergy watch list.
  `/meals/export/` — CSV/XLSX of assignments (filterable).

## Support Staff Operations (`staffops` app) — at `/ops/`

Six operational roles for support staff. `OpsRole` lives on
`SupportStaffProfile.ops_role` (SECRETARY / BURSAR / WATCHMAN / STOREKEEPER /
LIBRARIAN / COOK) plus `revoked_at` — `is_revoked` or an inactive user removes
every ops capability immediately. `OPS_SINGLE_ROLES = (SECRETARY,)`; admins
assign/edit roles under the existing `/support-staff/` pages and the
single-secretary rule is enforced there (`_ops_role_conflict` in
portal/views.py). Admins pass every ops gate.

- `staffops/permissions.py` — `ops_role(user)`, `has_ops_role`, capability
  helpers (`can_finance`, `can_library`, `can_newsletters`, `can_leaveout`,
  `can_gate`, `can_inventory`, `can_kitchen`, `can_kitchen_review`) and the
  `ops_required(*roles)` decorator. portal/views.py wraps the same checks in
  `_finance_admin`, `_library_admin`, `_newsletter_editor` so the existing
  finance/library/newsletter guards admit the mapped roles without
  duplicating those modules.
- `staffops/context_processors.py` — exposes `user_ops_role`; the
  SUPPORT_STAFF branch of `navbar_mobile.html` renders per-role menu
  sections off it. `support_staff_home` redirects assigned staff to
  `staffops:dashboard`; unassigned staff keep the legacy dashboard.
- Models: `LeaveOutSheet` (`LOS-YYYY-NNNNN` ref; PENDING→APPROVED→RELEASED→
  RETURNED/CANCELLED), `Visitor` (check-in/out), `StudentMovement` (IN/OUT,
  5-min duplicate suppression, `is_adjusted`), `MovementCorrection` (admin-
  only audit of edited movement fields), `InventoryDepartment`,
  `InventoryItem` (`is_low`), `InventoryTransaction` (RECEIVE/ISSUE/ADJUST
  with balance_before/after; ADJUST requires a reason; issue is capped at
  available stock under `select_for_update`), `ShortageRequest`
  (PENDING→REVIEWED→APPROVED/PARTIAL→FULFILLED/REJECTED).
- Gate: `OUT` movements require a covering approved `LeaveOutSheet` unless an
  admin overrides. Watchmen cannot edit student biodata or delete movements.
- Kitchen: cooks create `ShortageRequest`s (notifies storekeepers,
  dedupe-keyed), storekeepers review/issue from the shortage queue and the
  ledger updates in the same transaction; cooks get status notifications.
- Newsletter (portal `Newsletter`, still `/reports/newsletters/`): gained
  `author`, `image`, `attachment`, `is_archived`, `scheduled_for`,
  `published_at`, `target_grades` M2M and `live_qs(school)`/`is_live`/
  `status_label` (DRAFT/SCHEDULED/PUBLISHED/ARCHIVED). Scheduled issues go
  live lazily via `live_qs` — no cron job needed. Editors = admins +
  secretaries.
- `datetime-local` form inputs are parsed as `TIME_ZONE`
  (Africa/Nairobi) wall-clock — tests must post `timezone.localtime()`
  values.
- Templates: `templates/staffops/` — `base_ops.html` + `partials/subnav.html`
  + per-role `dash_*.html`; shared `cm-*` styles come from
  `templates/certificates/manage/partials/styles.html`.
- Tests: `staffops/tests.py` (30 tests — permission matrix, tenant
  isolation, secretary uniqueness, revocation, ledger, shortage cycle,
  gate/leave-out flow). Run with the shared test command:
  `DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings venv/bin/python
  manage.py test staffops`.

## Visual Feedback & Testing (`feedback` app)

In-app bug/suggestion capture for selected tester accounts, plus a developer
triage surface and a scoped API for Devin handoff.

- `FeedbackAccess` — per-account enable flag. Managed at
  `/admin/feedback/feedbackaccess/manage/` (school → user → enable/disable;
  site superusers only — all feedback admin classes are superuser-gated).
- `FeedbackSubmission` — immutable reporter fields (category, title,
  description, captured page/element context; the `screenshot` column
  remains for old submissions but the widget no longer captures one);
  `reference_id` = `FB-YYYY-NNNNN` via `FeedbackNumberSequence`.
  `FeedbackDeveloperMetadata` (1:1) holds all developer-owned fields so the
  original is never overwritten. `FeedbackAttachment`, `FeedbackComment`
  (`is_internal` hides developer notes from teachers), `FeedbackAuditLog`.
- Tester UI: `templates/feedback/widget.html` + `static/feedback/widget.js/css`
  mounted from `portal/base.html` via the `feedback_flags` context processor.
  Element picker highlights on hover, click selects. Reporter pages at
  `/feedback/my/`.
- Developer dashboard at `/developer/feedback/` — superusers plus users with
  an active `DeveloperAccess` grant (`can_read`/`can_write`; manage at
  `/developer/feedback/tokens/`, superuser only).
- Devin handoff: `feedback/devin.py` builds a Markdown/JSON implementation
  brief; copy/download buttons on the dev detail page. Generating a brief
  never changes status — IMPLEMENTED is a deliberate developer action.
- API: `/api/developer/feedback/` list|detail|PATCH|comments|export|task.
  Auth = `Authorization: Bearer fbk_…` (`DeveloperApiToken`, SHA-256 stored,
  `can_write` scope required for mutations, optional `expires_at`, revocable).
  A session-authenticated developer may GET (reads only — writes go through
  the CSRF-protected HTML views).
- Attachments served through `feedback:attachment_file` (owner or developer);
  15 MB cap, extension whitelist (no executables).
- Tests: `feedback/tests.py` (34 tests). Shared test command:
  `DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings venv/bin/python
  manage.py test feedback`.
- **Production access**: mwalimuease.com sits behind Imunify360
  bot-protection — plain `curl`/HTTP clients get a JS challenge (403 "IPs
  used for automation should be whitelisted"). Use `scripts/fb_api.py`
  instead: it drives a headless Chromium through the challenge, then calls
  the API from inside the page with a bearer token. Token lives in `.env`
  as `FEEDBACK_DEV_API_TOKEN` (gitignored).
- **Read workflow**: run `venv/bin/python scripts/fb_api.py sync` ONCE —
  it pulls the full export (every submission with details/comments) into
  `.feedback_cache.json` (gitignored, 10-min TTL). `list` and `get`
  then answer instantly from the cache; pass `--fresh` to force a fetch.
  Writes (`patch`, `comment`) always hit the API live.
- Commands: `sync`, `list [query]`, `get <REF>`, `patch <REF> '{...}'`,
  `comment <REF> '{...}'`, `task <REF>`, `export`.
- **"sync" command workflow (standing rule)**: when the user says "sync" (or
  "sync feedback"), always run the full cycle automatically — sync the cache,
  implement/fix every SUBMITTED item, run relevant tests, commit and push,
  then PATCH each resolved item (`status=IMPLEMENTED` + internal comment
  noting the commit). Do this every time without asking.

## Conventions

- Multi-tenancy: models inherit `SchoolOwnedModel` (`school` FK); always scope
  queries by `request.user.school`.
- Notifications: use `portal.notifications.notify(school, recipients, title=...,
  kind=..., link=..., dedupe_key=...)` — dedupe_key makes repeat triggers
  idempotent. Recipients may be `User`, `TeacherProfile`, or `SupportStaffProfile`.
- Templates use pre-compiled `static/css/tailwind.css` — there is no build step;
  only classes already in that file work. Arbitrary values
  (e.g. `xl:col-span-3`, `py-2.5`, `min-w-[10rem]`) may be missing — check with
  `grep` against the file or use scoped custom classes in `{% block extra_css %}`.

## Portal Update Blueprint (update.pdf, v1.0)

Implements the Timetable/Finance/Library update blueprint. Highlights:

- **Library policy engine** — `BorrowPolicy` resolves most-specific-first
  (borrower type + grade category → type only → system default 3/14/10).
  Auto-seeds starter rules on first visit to `/library/policies/` and via
  `venv/bin/python manage.py seed_borrow_policies`. Holds queue at
  `/library/holds/`, fines at `/library/fines/` — overdue fines post to the
  student's `LedgerEntry` on return; waiving (reason required) posts a WAIVER
  reversal. Renewal honors `renewals_allowed`. Row actions:
  edit/activate/duplicate/delete; policy list exports to PDF + Excel
  (`/library/policies/export/?fmt=`). All mutations hit the ActivityLog.
- **Finance** — `LedgerEntry` is the single per-student ledger
  (CHARGE/PAYMENT/WAIVER/CREDIT/REFUND/FINE + running balance); fees post a
  CHARGE on assignment, verified `Transaction`s post PAYMENT. `record_payment`
  is now a browse-first flow: `/finance/student-search/` lists students
  (`all=1`, `grade`, `stream` params; capped at 60, balances via grouped
  aggregates) and still accepts `q` for admission no./name/guardian
  phone; the page shows grade + stream toggles with the list loaded on
  open, splits across invoices (`pay_<fee_id>` fields),
  caps applied amount at the invoice total — excess becomes a CREDIT ledger
  entry (`Transaction.credited_amount`), groups transactions via
  `payment_group`, and lands on a printable receipt
  (`/finance/receipt/<group>/`). Unverified deposits (verified=0) stay out of
  income until `/finance/transactions/<id>/verify/`. Dashboard Outstanding is
  now Σ positive balances with Credits and Unverified on their own lines;
  monthly trend is a labelled column chart. `/finance/expenses/` and
  `/finance/routes/` (test-route flag + archive) are new.
- **Timetable** — `Period` gained `kind` (LESSON/BREAK/ASSEMBLY/ACTIVITY —
  `is_break` kept in sync both ways), `period_no`, `double_pair`, `locked`.
  `SubjectAssignment` gained `max_per_day`, `double_mode`,
  `spread_across_week`, `allow_parallel` (generator honours max_per_day and
  spread). `TeacherAvailability` rows now carry a 3-state `state`; the generic
  `Availability` model backs the new selection-mode grid at
  `/timetable/availability/` (teacher/stream/subject cells, A/C/N, drag-paint,
  row/column headers, "Set for more" copy, grey = placed lesson). Generator
  treats N as hard, C as a soft penalty. Publishing a `TimetableBatch` now
  records `published_by` and locks entries + the covered period grid.
  New PDFs: lesson grid (`/timetable/lesson-grid/pdf/`), subject timetable
  (`/timetable/subject/<id>/` + `/pdf/`), matrix & constraints
  (`/timetable/matrix/pdf/`).
- Tests: `portal/tests_update_blueprint.py` (26 tests).

## Mwalimu Ease Upgrade Blueprint (update.pdf, v2)

Five modules — tests in `portal/tests_upgrade_v2.py` and `assessments/tests_links.py`:

- **Exam links** (`assessments/link_views.py`): staff create a secret link at
  `/assessments/links/` — pick a published paper or upload a file (PDF/Word/image),
  choose streams + window + duration + shuffle/late-join/hide-results flags.
  Generating creates `ExamLink` + one `PaperAssignment(exam_link=…)` per stream +
  one `ExamLinkPin` (6-digit, hashed + `pin_lookup` for blind lookup, shown once
  via a session batch + printable slips). Learners use `/exam/<token>/` (public,
  at root level) → PIN gate (5 session tries then lock) → briefing → the shared
  exam engine (`exam_take`/`exam_save`/`exam_submit`). `hide_results=False` +
  fully objective → auto-`RELEASED` in `finalize_attempt`. Pause/resume/close/
  delete on the detail page; close auto-submits open sittings. Uploaded papers
  get `answer_mode`: `ANSWER_SHEET` (numbered boxes built as scratch questions)
  or `PHOTO_UPLOAD` (learner uploads `ExamAttempt.work_upload`). Reusing a PIN on
  a second device flags `ExamAttempt.second_device`.
- **Student ID cards** (`portal/idcards_pdf.py`): `/students/id-cards/pdf/` —
  true CR80 (85.6×54 mm) fronts/backs on A4 portrait, 10/sheet (2×5, 6 mm
  gutters) or safer 8/sheet (2×4). Back pages mirror each row's columns for
  long-edge duplex. Front: school ribbon+logo, photo (square-cropped, grey
  initials placeholder when missing), fields, valid-until, Code 128 barcode.
  Back: property notice, contact, principal signature, QR → public
  `/students/id-verify/<signed-token>/`. `?preview=1` shows a confirmation page
  with the missing-photo warning list; scope by `student`/`students`/`stream`/
  `grade`/all; `order=pairs|separate`; `primary`/`secondary` hex colours.
- **Menu** (`templates/portal/partials/navbar_mobile.html` — the real nav on all
  screens): regrouped into Home / School / People / Assessment / Academics /
  Student Portfolios / Finance & Operations / System & Help. Timetable and
  Library groups expose their page tabs as menu links; accordion open state is
  remembered per user in `localStorage['mn-open-groups']`; the search box filters
  sub-headings too. The old `sidebar.html` is dead code.
- **Student Portfolios**: section + group renamed ("Assessments & Reports" →
  "Student Portfolios", "Report Cards & Analytics" → "Academic Portfolio",
  "Broadsheet View" → "Raw Marks"). `/reports/broadsheet/` already redirected to
  `raw_marks` (kept for `?format=json` consumers).
- **Administrator roles**: `AdminRole` enum (7 posts: Head, Deputy Head,
  Principal, DP Academics, DP Admin, Director of Studies, Dean of Studies) on
  `TeacherProfile.admin_role` + `extra_duties` JSON + `phone`/`photo`.
  Admin-post holders get `User.role=ADMIN`. `role_avatar.html` partial draws the
  diagonal corner ribbon (works for photo AND initials avatar); ribbon text/
  colour per role is editable in Branding (`RoleRibbonStyle` +
  `role_ribbon_styles(school)`, merged defaults cached on the school instance).
  Shown in teacher list, edit form, and both nav avatars. Staff ID cards
  (`/teachers/id-cards/pdf/`, admin only) reuse the CR80/A4 generator —
  `build_staff_id_cards_pdf` in `portal/idcards_pdf.py` prints the ribbon as a
  diagonal band on the photo badge plus a colour chip; `?preview=1` warns on
  missing photos; `?teacher=<pk>` prints one card.
- **Voting station links** (`elections/link_views.py`, model `VotingLink`):
  admins create a `/vote/<token>/` link on the election detail page, assign a
  teacher + label; a 6-digit personal teacher PIN is hashed (`sha256(pk:pin)`)
  and shown once. The teacher opens the link, enters the PIN (5 tries then
  session lockout) → the device unlocks into kiosk mode: students enter their
  `VoterCode` and vote on the shared ballot; "Next Voter" on the done page
  returns to the code entry until the teacher hits "End voting session".
  Admin actions on the detail card: pause/resume/close/delete + PIN reset.

## Public Docs (`/docs/`)

Tutorial pages live under `/docs/` (index) and `/docs/<slug>/` —
login-required, `X-Robots-Tag: noindex`, excluded from the sitemap and
`Disallow`ed in robots.txt.
Articles are DATA, not templates — they live in `portal/docs_content.py`
(`DOCS_ARTICLES`; views import it). Each entry: slug, title, description,
category, minutes, optional `updated`, and either `body` (rendered by the
generic `templates/portal/docs/article.html`) or `template` for a fully
custom page (the three original articles still use that). `DocsSitemap`
covers every entry automatically.

Body blocks — one key per dict: `h2`, `h3`, `p` (HTML ok), `ul`, `ol`,
`img` (`'finance/record'` -> `static/docs/finance/record.webp`; optional
`caption`/`alt`), `video`, `callout` (`'text'` or `('Title','text')`).

Screenshots are manifest-driven: `scripts/docs_manifest.py` lists every
shot (name = `img` path, url, optional `role`/`actions`/`full`/`optional`).
One run captures all to `static/docs/**.webp`:

    venv/bin/python manage.py runserver 127.0.0.1:8010 --noreload &
    python scripts/capture_docs_screenshots.py [--only finance] [--list] [--crawl]

`--crawl` also walks every internal link from the seed pages into
`static/docs/_crawl/` for instant page coverage (denylist skips
mutating/binary URLs). Playwright + Pillow are required in whichever
env runs it (`pip install playwright pillow && playwright install
chromium` — browser binaries already in `~/.cache/ms-playwright`).
Logs in as `admin@demo`/demo1234/DEMO01; the `setup` shot flips
`has_completed_setup` temporarily. New doc for a feature = manifest
lines + a body block — no new template.

## Update Blueprint v2 (update2.pdf)

- **Level-scoped subjects** — `_grade_subject_map(school)` (portal/views.py)
  feeds `templates/portal/partials/grade_subject_filter.html`, a shared
  partial exposing `bindGradeSubjects(gradeSel, subjectSel)` that hides
  irrelevant subject options when the grade changes. Wired into the paper
  form, question form, assessments library filters, bank picker, exam-link
  upload form and Progress Insights. The subject→level mapping is editable
  per subject via `grade_categories` in `/setup/subjects/` (one subject can
  belong to multiple levels).
- **Progress report PDFs** — `portal/progress_pdf.py`, served by
  `portal:progress_report_pdf` (`/reports/progress/pdf/`): `type=student|
  class|subject`, `preview=1` confirmation page with missing-logo/details
  warning, `bulk=1` one-learner-per-page merged PDF, `zip=1` per-learner
  ZIP. A4 portrait branded header (logo/name/motto/address/phone/email/
  website/county+sub-county/reg code — the extra admin fields live on
  `School` and are edited at `/profile/address/`). `TrendChart` flowable
  draws the per-assessment mean sparkline on student/class/subject
  reports; student cards show BOTH stream and class positions.
- `_grade_subject_map` is cached per school (`gsmap:<pk>`, 5 min) and
  invalidated by `invalidate_grade_subject_map` in subject_setup,
  save_structure, initialize_standard_structure and
  save_grade_subject_configuration.
- **Shareable voting link** — `Election.vote_token` + `vote_link_enabled`;
  public booth at `/v/<token>/` (`vote_booth`, code-only, no login, 5-bad-
  code device lockout). Admin toggles/regenerates from the election detail
  card (`elections:vote_link_action`) which also shows QR + WhatsApp/SMS/
  email share links and live turnout. Legacy `/elections/<pk>/vote/`
  redirects to the booth. Teacher-PIN station links still live at
  `/vote/<token>/` — different feature (polling stations).
- **Elections admin-only** — menu link is `{% if user.role == 'ADMIN' %}`
  in `navbar_mobile.html`; every staff-facing view calls
  `_admin_or_redirect` (teachers are bounced to dashboard).
- **Timetable review** — `/timetable/review/<id>/` groups actions into
  Build / Set-up / Output / Publish rows, with a conflict summary
  (`_timetable_conflicts`: teacher double-bookings, unplaced lessons,
  constraint violations) and a status chip incl. ARCHIVED
  (`portal:archive_timetable` — archived batches vanish from non-admin
  views since only PUBLISHED are visible to them). Downloads dropdown adds
  per-grade (`download_grade_timetable_pdf`) and per-subject/per-teacher
  PDFs. Parents get a "Class Timetable" link per child on
  `portal:parent_dashboard` → `timetable_stream` (published batches only).

## Platform Update v1.2

- **Mwalimu Ease Learning** — `learning` app at `/learning/` groups dashboard,
  Learn, Assignments, Notes, Mwalimu Ease Academy, Examinations, My School and
  Saved Items behind staff login. It reuses school-scoped Darasa/assessment
  data; learner bookmarks remain private and are not exposed to staff.
- **Student administration** — deleting a learner is now a recoverable removal:
  `Student.is_removed`, removal metadata and `StudentRemovalLog` preserve the
  record, hide the learner from active registers, and power
  `/students/removed/` restore flows. `/students/move/` moves selected active
  learners to another stream and updates grade/previous-stream fields.
- **Boarding** — `BoardingHouse` plus `/students/boarding/` manages houses,
  supervisors, occupancy assignment and safe deletion (occupied houses cannot
  be removed).
- **Fee statement uploads** — `/students/fee-statements/` accepts the
  `admission_number,balance` CSV template, records a `FeeStatementUpload` batch
  and per-row `FeeBalanceRow` review outcomes, and exposes error CSVs plus the
  latest balance view at `/students/fee-balance/`.
- **Platform updates** — `PlatformUpdateEntry` is a platform-wide editorial
  changelog managed in Django admin and shown at `/updates/`; migration `0130`
  seeds the published v1.2 entries. Use `record_change(auto_key=...)` for
  idempotent draft creation from future release automation.
- **Opportunities** — `/swap/` now opens the opportunities marketplace
  (`swap:opportunities_home`) with teaching/BOM vacancy listings; the classic
  swap interface moved to `/swap/classic/`.
- Tests: `portal/tests_platform_update_v12.py` — run with
  `DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings venv/bin/python
  manage.py test portal.tests_platform_update_v12`.

## SEO canonicals

One canonical host: `mwalimuease.com` (apex, https). `CanonicalHostMiddleware`
301s www/subdomain variants in production (inert in DEBUG and for unrelated
hosts). `portal.seo.canonical_url` — exposed to all templates as
`{{ canonical_url }}` via context processor — is canonical host + path with the
query string dropped except `?page=`; use it (never
`request.build_absolute_uri`) for canonical/og:url/twitter:url tags.
Tests: `portal.tests_canonical`. After deploying SEO fixes, click
"Validate fix" in GSC Page-indexing drilldowns.
