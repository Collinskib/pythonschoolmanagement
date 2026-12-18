# Mwalimu Ease onboarding activation plan

Date: 18 December 2026  
Source: registration-flow code review plus ChatGPT UX audit collected through the open Chromium/CDP session.

## Problem

Admins are registering schools but many never proceed to add students or teachers. The result is an empty school shell: registration technically succeeds, but the school never reaches the activation moment where Mwalimu Ease becomes useful.

Primary activation definition proposed by ChatGPT:

> Percentage of registered schools that successfully add at least one teacher and one student within seven days of registration.

## Current registration and onboarding flow

1. Public CTAs lead to the login page's **Join/Register** tab.
2. Web registration is Google-only: **Register with Google** continues to `/setup/?intent=register`.
3. After Google sign-in, a setup gate confirms that the user really wants to register a new school.
4. The school step collects:
   - official school name;
   - unique school code;
   - recovery/admin email;
   - school WhatsApp number;
   - whether the number belongs to the user or an authorized contact;
   - contact-person name when needed;
   - privacy acknowledgement;
   - terms acceptance;
   - optional marketing consent.
5. The backend creates the school as `PENDING` approval.
6. It also creates a separate local admin username and temporary password, links the Google user as an admin, stores credentials temporarily, records communication consent, and emails site admins.
7. The success page says **Setup Complete**, auto-downloads a credentials image, warns that approval is pending, and offers **Enter Dashboard**.
8. Because the school is pending, `SchoolApprovalMiddleware` blocks nearly every portal page. The user lands on a holding page with credentials, a WhatsApp support link, and logout.
9. After approval, the first dashboard visit activates the 40-day Pro trial. Google users are automatically marked setup-complete.
10. If the school has no grades, an admin opening the dashboard is redirected to the general School Structure page with the message: “Welcome! Let's start by defining which grades are in your school.”
11. A separate wizard exists: school details → grades/streams → subjects → optional senior-school pathways → finish.
12. The wizard does not create or import teachers or students. Its finish step says “You're all set!” and merely links to the dashboard.
13. Existing student/teacher creation features are present but must be discovered separately:
    - Add Student;
    - bulk student upload;
    - scan paper register;
    - Add Teacher;
    - bulk/AI teacher upload.

## What already exists in the codebase

These assets should be reused rather than rebuilt:

- Dashboard header already has a prominent **Add Student** button.
- Command palette includes **Add Student** and **Add Teacher**.
- Student onboarding utilities already exist:
  - `/students/add/`
  - `/students/bulk-upload/`
  - `/students/scan-register/`
- Teacher onboarding utilities already exist:
  - `/teachers/add/`
  - `/teachers/bulk-upload/`
  - `/teachers/bulk-upload/ai/`
- The school structure editor already exists and is where empty schools are redirected.
- The approval system already tracks `PENDING`, `APPROVED`, and `REJECTED`.
- The master-school admin has a WhatsApp approval message link, but approval does not appear to trigger an automatic onboarding email/WhatsApp sequence.

## Main diagnosis from ChatGPT

Mwalimu Ease currently optimizes for successful registration, not successful onboarding.

A school can complete registration, receive credentials, configure its structure, and still have zero students and zero teachers. Registration and activation are disconnected experiences.

The onboarding objective should be:

> Get every new school to add its first teacher and first student as quickly as possible.

## Highest-priority improvements for tomorrow

### P0 — persistent first-run checklist

Add a persistent onboarding checklist/empty-state panel for new schools, driven by real database state rather than wizard completion.

Suggested checklist:

1. Register school — complete.
2. Configure grades and streams.
3. Add first teacher.
4. Add first student.
5. Import the rest of the students.
6. Assign teachers to classes/subjects — optional.
7. Configure senior-school pathways — conditional/optional.

Each item should link directly to the relevant existing workflow.

Important distinction:

- **School configuration** means grades/streams/subjects exist.
- **School activation** means first teacher + first student exist.

Do not treat configuration as activation.

### P0 — make the next action explicit after structure setup

Currently, an empty school is redirected to `/structure/`. After the admin saves grades/streams, there is no strong guided next step.

Add one or both of:

- a success banner/CTA: “Structure saved. Next: add your first teacher or import students”;
- a post-save redirect to an onboarding checklist rather than leaving the user on the structure editor.

Suggested CTAs:

- **Add first teacher** → `/teachers/add/`
- **Add students individually** → `/students/add/`
- **Upload Excel register** → `/students/bulk-upload/`
- **Scan paper register** → `/students/scan-register/`

### P0 — change the misleading wizard finish

Current copy: “You're all set! Continue to the dashboard to start using the app.”

That is false when the school has zero teachers and zero students.

Replace with something like:

> School configuration is saved. Your school is not operational yet — next add your first teacher and students.

Include direct buttons for:

- Add Teacher;
- Add Student;
- Bulk Upload Students;
- Scan Paper Register.

### P0 — add an Add Teacher path as prominent as Add Student

The dashboard header currently emphasizes **Add Student** only. For a new school, teacher creation is equally important.

Options:

- Add a secondary **Add Teacher** header button when `teacher_count == 0`.
- Show a first-run hero/checklist above the KPI strip until activation is reached.
- Use empty states in dashboard panels to route the admin to teacher/student creation.

### P1 — improve the pending-approval experience

Current pending page is a dead end. ChatGPT's strongest structural recommendation was to let admins prepare safely while waiting.

Possible policy:

Allow while pending:

- configure grades/streams;
- configure subjects;
- add teachers;
- import/add students;
- explore dashboard/setup.

Keep restricted until approval:

- official reports/certificates/transcripts;
- external communications;
- public verification;
- sensitive/paid operations;
- anything spam-prone or externally visible.

If allowing writes before approval is too risky, at least improve the holding page with:

- expected next step;
- approval status;
- credential backup link;
- downloadable student/teacher templates;
- “we’ll notify you when approved” message;
- support CTA.

### P1 — notify the admin when approval happens

Currently, site admins are notified when a school registers, but the school admin does not appear to receive an automatic approval notification. The master admin screen has a manual WhatsApp message link.

Add an event-driven approval message:

> Your school has been approved. Continue setup: configure classes, add your first teacher, then import students.

Use approved service-message logic and respect the communication-consent infrastructure.

### P1 — activation metrics/events

Add measurable onboarding events or derive them from existing records:

- school registered;
- school approved;
- first grade/stream configured;
- first teacher created;
- first student created;
- student bulk import started;
- student bulk import completed;
- activation achieved.

Track:

- registration → approval conversion;
- approval → first teacher conversion;
- approval → first student conversion;
- percent adding both within 24 hours;
- percent activating within 7 days;
- median time from registration to activation;
- schools still empty after 7 days.

### P1 — event-driven onboarding reminders

Suggested triggers:

| Trigger | Message |
|---|---|
| Registration completed | Welcome + setup link |
| School approved | Approval confirmation + next steps |
| No teacher after 24h | Reminder to add first teacher |
| No students after 48h | Offer Excel import or paper-register scanning |
| Import started but unfinished | Help completing import |
| Activation achieved | Celebrate + suggest next useful feature |

Keep essential service messages separate from marketing messages.

### P2 — reconsider trial start timing

The 40-day trial starts on first dashboard visit after approval. This can waste trial time while the school is still preparing data.

Consider starting the full Pro trial when:

- the school reaches activation; or
- the admin explicitly starts the trial; or
- a grace setup period ends.

This is a business decision, not just UX.

### P2 — simplify identity/credential model

Registration currently creates both:

- a Google-linked admin identity; and
- a separate local admin username/password.

This may confuse admins and increase support burden.

Consider making Google the primary login and treating the local admin credential as optional/secondary recovery access. Do not remove it without checking operational requirements.

### P2 — reduce registration friction where safe

Keep essential fields, but review anything that can be completed later:

- contact authorization is probably necessary because WhatsApp/service messaging is core;
- marketing consent must stay optional and unchecked by default;
- contact-person name should remain conditional;
- school code should stay, but its purpose should be clearer;
- avoid collecting setup details that are only needed much later.

## Recommended implementation order

### Phase 1 — quick wins

1. Build a database-driven onboarding checklist component.
2. Show it on the dashboard until first teacher + first student exist.
3. Add CTAs for existing Add Teacher/Add Student/Bulk Upload/Scan Register flows.
4. Change the wizard finish copy and CTAs.
5. Add a next-step CTA after structure save.
6. Add minimal activation metrics/events.
7. Improve the pending-approval page copy and preparation guidance.

### Phase 2 — guided onboarding

1. Integrate teacher creation into the wizard or immediately after structure setup.
2. Integrate student creation/import into the wizard or immediately after teacher creation.
3. Add progress persistence/resume behavior.
4. Add contextual prompts:
   - after grade creation → add/import students;
   - after stream creation → import students into stream;
   - after teacher creation → assign class/subject;
   - after student import → add class teachers.
5. Decide whether pending schools can safely prepare data before approval.

### Phase 3 — optimization

1. Improve Excel/CSV import validation and preview.
2. Make paper-register scanning a prominent onboarding differentiator.
3. Add automated onboarding reminders.
4. Reconsider trial activation timing.
5. Experiment with wizard order, checklist copy, and default CTAs.

## ChatGPT's strongest recommendation

> Don't make school registration and school activation two disconnected experiences.
>
> The administrator should feel that they are progressively building their school inside MwalimuEase, rather than registering an account and subsequently having to discover how to use it.
>
> The first-run experience should answer three questions:
>
> 1. Is my school configured?
> 2. Have I added my teachers?
> 3. Have I added my students?

## Suggested tomorrow execution checklist

- [ ] Decide activation definition: first teacher + first student, possibly within 7 days.
- [ ] Decide whether pending schools can write setup data before approval.
- [ ] Design the smallest onboarding checklist UI that fits the current dashboard.
- [ ] Implement backend checklist state using existing counts: grades, streams, teachers, students.
- [ ] Add checklist to dashboard and/or empty structure flow.
- [ ] Update wizard finish copy and CTAs.
- [ ] Add post-structure-save next-step prompt.
- [ ] Add approval notification trigger.
- [ ] Add/verify activation analytics events.
- [ ] Browser-test desktop and mobile before committing.

## Source

ChatGPT audit conversation: <https://chatgpt.com/c/6b243ca0-c390-83ea-85b1-5b09537ad018>

The substance of the audit is incorporated above so this file can be used directly as tomorrow's implementation brief.

## Implementation status — 18 December 2026

Implemented in the working tree:

- persistent database-driven dashboard checklist until first teacher + first student exist;
- prominent Add Teacher path for empty schools;
- post-structure-save activation panel and direct next-step CTAs;
- honest wizard finish copy with teacher/student/import/scan CTAs;
- no forced dashboard redirect away from activation progress;
- improved pending-approval page with preparation steps and student-template access;
- automatic in-app + email approval notification;
- `ActivationEvent` milestone tracking, backfill migration, read-only admin listing, Master Schools funnel panel, and `onboarding_metrics` JSON command;
- idempotent 24h no-teacher / 48h no-learner reminder service and `send_onboarding_reminders` command.

Not implemented here because they need separate product/business decisions or a larger workflow change:

- allowing pending schools to write setup data before approval;
- starting the Pro trial at activation instead of first dashboard visit;
- simplifying the dual Google/local credential model;
- persistent multi-step import-progress tracking;
- assign-teacher-after-import guidance beyond the existing CTAs.
