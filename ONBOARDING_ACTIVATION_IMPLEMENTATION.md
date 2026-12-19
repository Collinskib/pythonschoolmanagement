# Onboarding Activation Implementation Plan

Date: 19 December 2026
Source: ChatGPT onboarding audit collected through the local Chromium/CDP session, plus the existing Mwalimu Ease activation implementation.

## Objective

Increase the percentage of legitimate approved schools that become operational without weakening the school approval gate.

A school is **activated** when it has at least one valid teacher and one valid active learner. Registration and academic configuration are necessary preparation, but they are not activation.

## Non-negotiable constraints

- `PENDING` schools must not access the operational portal.
- `PENDING` schools must not create operational teacher accounts or learner records.
- Only `APPROVED` schools may use operational school-management features.
- Existing tenant isolation, communication-consent and authorization rules remain intact.
- Notifications and lifecycle emails must be idempotent.
- Service notifications must remain separate from optional marketing communication.
- Existing onboarding progress must resume instead of forcing administrators to repeat completed steps.

## Journey model

The onboarding journey has three distinct milestones:

1. **Registration** — school details submitted and approval requested.
2. **Configuration** — grades/streams and academic setup are in place.
3. **Activation** — first valid teacher and first valid learner exist.

The approval gate remains the authorization boundary. Onboarding state is only a product-progress state; it must never grant operational access by itself.

## Step-by-step implementation checklist

### Step 1 — Lifecycle notification completion

Implement or complete idempotent service messages for:

- registration submitted;
- approved but configuration incomplete after 24 hours;
- approved with no teacher after 24 hours;
- approved with no learners after 48 hours;
- approved but still inactive after 7 days;
- activation achieved.

Rules:

- Re-check school state immediately before sending.
- Send each lifecycle message once per school using stable dedupe keys.
- Skip messages whose milestone has already been completed.
- Prefer one state-aware next action over multiple contradictory reminders.
- Keep approval as a hard boundary.

### Step 2 — First-post-approval resume experience

Add a focused continuation page for newly approved schools:

- detect the first post-approval admin dashboard visit;
- record the first-return milestone;
- show setup progress and the single best next action;
- route structure-incomplete schools to structure setup;
- route configured schools without teachers to teacher creation;
- route schools without learners to manual add, bulk upload, or paper-register scanning;
- allow the admin to continue to the normal dashboard without trapping them.

### Step 3 — Strengthen wizard completion handoff

Redesign the wizard finish state as an activation handoff rather than a generic completion message:

- separate “configuration complete” from “school activated”;
- make **Add first teacher** the dominant action;
- offer learner creation and register import as secondary routes;
- keep the dashboard activation checklist as the persistent fallback;
- do not make teacher/student creation mandatory wizard steps.

### Step 4 — Funnel instrumentation

Record first-time onboarding funnel milestones for:

- first post-approval login;
- setup wizard started;
- structure configured;
- teacher creation started;
- student creation started;
- student import started;
- student import completed;
- activation achieved.

Extend activation metrics with:

- approval-to-return rate;
- configuration completion rate;
- configuration-to-activation rate;
- seven-day activation rate;
- median time to first teacher and first learner.

### Step 5 — Internal onboarding-health management

Add master-school onboarding health states and filters for:

- approved but never returned;
- configuration incomplete;
- needs first teacher;
- needs first learner;
- inactive after seven days;
- activated.

This lets the platform team identify schools needing help without inspecting every tenant manually.

### Step 6 — Approval-safe preparation while pending

Keep the approval gate strict, but make the waiting period useful:

- improve the pending page status explanation;
- offer student register template download;
- add teacher register template download;
- explain exactly what will happen after approval;
- do not create operational records before approval.

Quarantined pre-approval draft uploads are intentionally deferred. ChatGPT recommended them only as a possible later enhancement, and learner/teacher personal data uploaded before approval requires additional privacy, validation, retention and tenant-isolation design. The immediate implementation uses templates and instructions rather than storing school data pre-approval.

### Step 7 — Regression coverage and browser verification

Add or update tests covering:

- idempotent lifecycle notifications;
- first post-approval return detection;
- resume routing for each onboarding state;
- wizard finish CTAs;
- funnel milestone recording;
- onboarding-health filters;
- continued blocking of pending schools from operational routes;
- pending-page template downloads.

Browser-verify every changed user-facing page at desktop and mobile widths before committing.

## Implementation order

1. Backend event types, notification helpers and reminder logic.
2. First-return detection and continuation page.
3. Wizard finish UI.
4. Funnel instrumentation.
5. Master-school onboarding health filters.
6. Pending-page preparation improvements.
7. Tests.
8. Browser verification.

## Success measure

Primary metric:

> Percentage of approved schools that become activated within seven days of approval.

Supporting metrics:

- approval-to-return rate;
- configuration completion rate;
- configuration-to-activation rate;
- median time from approval to first teacher;
- median time from approval to first learner;
- count of approved schools inactive after seven days.

## Implementation status — 19 December 2026

Implemented in the working tree:

- registration, approval, activation, pending-review, setup-incomplete, no-teacher, no-learner and seven-day-inactive lifecycle notifications with stable dedupe keys;
- approval emails that link directly to `/onboarding/continue/` rather than the generic dashboard;
- first-post-approval return detection plus a focused resume page showing real database progress and one dominant next action;
- stronger wizard finish handoff with one primary activation CTA and secondary learner-import/manual/scan routes;
- funnel events for first return, wizard start, teacher/student creation starts, student import start/completion and activation;
- activation metrics for approval-to-return, configuration completion, configuration-to-activation, import completion and seven-day activation from approval;
- activation congratulation notification and transactional email when the first teacher + learner milestone is reached;
- master-school onboarding health badges, activation metric cards and filters for never-returned, setup-incomplete, teacher/learner gaps, seven-day inactivity and activated schools;
- master-school WhatsApp welcome messages with a standalone direct link to `/onboarding/continue/`;
- approval-safe pending-page preparation with student and teacher register template downloads;
- persistent dashboard checklist link back into the guided setup page;
- regression tests covering the lifecycle notifications, approval gate, resume routing, funnel instrumentation, metrics, health filters and template downloads.

Browser verification completed in Chromium at desktop (~1440px) and mobile (~390px) widths for:

- `/onboarding/continue/`, including the primary teacher CTA click-through;
- `/setup/?step=finish`, including verification that there is one dominant activation CTA;
- the dashboard onboarding checklist;
- `/pending-approval/`, including both template links;
- `/admin/portal/school/master-schools/`, including onboarding health filtering.

Verification screenshots are retained under `/tmp` on the development machine.

Still intentionally deferred:

- teacher-first versus learner-first CTA experiments;
- quarantined pre-approval teacher/learner draft uploads;
- any operational write access for pending schools.
