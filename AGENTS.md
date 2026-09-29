# Project Notes

## Tests

Run tests against the in-memory SQLite settings module (production defaults to
MySQL via `.env`):

```bash
DJANGO_SETTINGS_MODULE=schoolmanagement.test_settings venv/bin/python manage.py test portal.tests_clearance portal.tests_calendar portal.tests_notifications elections
```

Older suites (`portal/tests.py`, `portal/tests_promotion.py`) were written before
`SchoolApprovalMiddleware` and fail because their test schools default to
`approval_status=PENDING` — new tests must create schools with
`approval_status='APPROVED'`.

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
