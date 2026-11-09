"""Screenshot manifest for the docs capture runner.

Each shot:

    {
        'name': 'finance/record',            # -> static/docs/finance/record.webp
        'url': '/finance/payment/record/',   # GET-able page
        'role': 'admin',                     # login from ROLES (default 'admin')
        'actions': [('click', 'text=Save'),  # optional playwright steps
                    ('wait', 500)],
        'full': False,                       # full-page screenshot
        'optional': False,                   # failure logs SKIP, not FAIL
    }

Action kinds: click <sel> | fill <sel> <val> | press <sel> <key> |
              hover <sel> | select <sel> <val> | wait <ms> |
              waitfor <sel> | eval <js>

Keep 'name' in sync with {'img': '...'} blocks in portal/docs_content.py.
"""

import os

ROLES = {
    'admin': {
        'username': os.environ.get('DOCS_USER', 'admin@demo'),
        'password': os.environ.get('DOCS_PASS', 'demo1234'),
        'school_code': os.environ.get('DOCS_SCHOOL', 'DEMO01'),
    },
    # 'teacher': {'username': '...', 'password': '...', 'school_code': 'DEMO01'},
    # 'parent':  {'username': '...', 'password': '...', 'school_code': 'DEMO01'},
}

SHOTS = [
    # ------------------------------------------------------------------
    # Legacy flat shots (referenced by the three hand-written articles)
    # ------------------------------------------------------------------
    {'name': 'register', 'url': '/login/?mode=register', 'role': None},
    {'name': 'setup', 'url': '/setup/?step=structure', 'setup_flip': True},
    {'name': 'dashboard', 'url': '/dashboard/'},
    {'name': 'notifications', 'url': '/notifications/'},
    {'name': 'students', 'url': '/students/'},
    {'name': 'teachers', 'url': '/teachers/'},
    {'name': 'finance', 'url': '/finance/'},
    {'name': 'timetable', 'url': '/timetable/generate/'},
    {'name': 'library', 'url': '/library/'},
    {'name': 'assessments', 'url': '/academics/assessments/'},
    {'name': 'marks_entry', 'url': '/marks/entry/'},
    {'name': 'completion', 'url': '/reports/completion/'},
    {'name': 'reports', 'url': '/reports/'},
    {'name': 'branding', 'url': '/reports/branding/'},
    {'name': 'generate', 'url': '/reports/generate/'},
    {'name': 'raw_marks', 'url': '/reports/raw-marks/'},
    {'name': 'rankings', 'url': '/reports/view-rankings/'},
    {'name': 'progress', 'url': '/reports/progress/'},
    {'name': 'transcripts', 'url': '/reports/transcripts/'},
    {'name': 'newsletters', 'url': '/reports/newsletters/'},

    # ------------------------------------------------------------------
    # academics-setup
    # ------------------------------------------------------------------
    {'name': 'academics/subjects', 'url': '/academics/subjects/'},
    {'name': 'academics/pathways', 'url': '/academics/senior-school-pathway-selector/'},
    {'name': 'academics/electives', 'url': '/elective-groups/'},
    {'name': 'academics/assessments', 'url': '/academics/assessments/'},
    {'name': 'academics/calendar', 'url': '/academics/calendar/'},
    {'name': 'academics/schedule', 'url': '/schedule/'},

    # ------------------------------------------------------------------
    # exam-portal
    # ------------------------------------------------------------------
    {'name': 'exam/questions', 'url': '/assessments/library/questions/'},
    {'name': 'exam/question_new', 'url': '/assessments/questions/new/'},
    {'name': 'exam/papers', 'url': '/assessments/library/papers/'},
    {'name': 'exam/downloads', 'url': '/assessments/downloads/'},
    {'name': 'exam/pins', 'url': '/assessments/pins/'},
    {'name': 'exam/marking', 'url': '/assessments/marking/'},

    # ------------------------------------------------------------------
    # exam-links
    # ------------------------------------------------------------------
    {'name': 'links/new', 'url': '/assessments/links/new/'},
    {'name': 'links/detail', 'url': '/assessments/links/', 'optional': True,
     'actions': [('click', 'a[href^="/assessments/links/"]:not([href$="new/"])'), ('wait', 800)]},

    # ------------------------------------------------------------------
    # students-and-admissions
    # ------------------------------------------------------------------
    {'name': 'students/list', 'url': '/students/'},
    {'name': 'students/bulk', 'url': '/students/bulk-upload/'},
    {'name': 'students/idcards', 'url': '/students/id-cards/'},
    {'name': 'students/promote', 'url': '/students/promote/'},
    {'name': 'students/admissions', 'url': '/admissions/'},
    {'name': 'students/clearance', 'url': '/clearance/'},
    # admissions (shots to capture; not yet referenced by img blocks)
    {'name': 'admissions/new', 'url': '/admissions/new/', 'optional': True},
    {'name': 'admissions/bulk', 'url': '/admissions/bulk-upload/', 'optional': True},

    # ------------------------------------------------------------------
    # teachers-and-staff
    # ------------------------------------------------------------------
    {'name': 'teachers/list', 'url': '/teachers/'},
    {'name': 'teachers/subject_teachers', 'url': '/reports/subject-teachers/'},
    {'name': 'teachers/signatures', 'url': '/teachers/signatures/'},
    {'name': 'staff/list', 'url': '/support-staff/list/'},
    {'name': 'staff/messages', 'url': '/support-staff/messages/'},

    # ------------------------------------------------------------------
    # parents
    # ------------------------------------------------------------------
    {'name': 'parents/list', 'url': '/parents/'},
    {'name': 'parents/activate', 'url': '/parent/activate/', 'role': None},
    {'name': 'parents/dashboard', 'url': '/parent/', 'optional': True},

    # ------------------------------------------------------------------
    # finance
    # ------------------------------------------------------------------
    {'name': 'finance/structure', 'url': '/finance/structure/'},
    {'name': 'finance/record', 'url': '/finance/payment/record/'},
    {'name': 'finance/dashboard', 'url': '/finance/'},
    {'name': 'finance/stream', 'url': '/finance/stream-view/'},
    {'name': 'finance/expenses', 'url': '/finance/expenses/'},
    {'name': 'finance/categories', 'url': '/finance/categories/'},
    {'name': 'finance/assign', 'url': '/finance/assign-bulk/'},
    {'name': 'finance/routes', 'url': '/finance/routes/'},

    # ------------------------------------------------------------------
    # timetable
    # ------------------------------------------------------------------
    {'name': 'timetable/settings', 'url': '/timetable/settings/'},
    {'name': 'timetable/allocations', 'url': '/timetable/time-allocations/'},
    {'name': 'timetable/availability', 'url': '/timetable/availability/'},
    {'name': 'timetable/generate', 'url': '/timetable/generate/'},
    {'name': 'timetable/teachers', 'url': '/timetable/teachers/'},
    {'name': 'timetable/master', 'url': '/timetable/master/', 'optional': True},

    # ------------------------------------------------------------------
    # library
    # ------------------------------------------------------------------
    {'name': 'library/dashboard', 'url': '/library/'},
    {'name': 'library/books', 'url': '/library/books/'},
    {'name': 'library/borrowings', 'url': '/library/borrowings/'},
    {'name': 'library/issue', 'url': '/library/issue/'},
    {'name': 'library/policies', 'url': '/library/policies/'},
    {'name': 'library/holds', 'url': '/library/holds/'},
    {'name': 'library/fines', 'url': '/library/fines/'},

    # ------------------------------------------------------------------
    # meals
    # ------------------------------------------------------------------
    {'name': 'meals/plans', 'url': '/meals/plans/'},
    {'name': 'meals/assignments', 'url': '/meals/assignments/'},
    {'name': 'meals/daily', 'url': '/meals/daily/'},
    {'name': 'meals/kitchen', 'url': '/meals/kitchen/'},

    # ------------------------------------------------------------------
    # health
    # ------------------------------------------------------------------
    {'name': 'health/dashboard', 'url': '/health/'},
    {'name': 'health/records', 'url': '/health/records/'},
    {'name': 'health/record_new', 'url': '/health/records/new/'},
    {'name': 'health/profiles', 'url': '/health/profiles/'},
    {'name': 'health/supplies', 'url': '/health/supplies/'},
    {'name': 'health/immunizations', 'url': '/health/immunizations/'},

    # ------------------------------------------------------------------
    # elections
    # ------------------------------------------------------------------
    {'name': 'elections/list', 'url': '/elections/'},
    {'name': 'elections/codes', 'url': '/elections/', 'optional': True,
     'actions': [('click', 'a[href^="/elections/"]:not([href="/elections/"])'), ('wait', 800)]},
    {'name': 'elections/results', 'url': '/elections/', 'optional': True,
     'actions': [('click', 'a[href^="/elections/"]:not([href="/elections/"])'), ('wait', 600),
                 ('click', 'a[href$="/results/"]'), ('wait', 800)]},

    # ------------------------------------------------------------------
    # payroll
    # ------------------------------------------------------------------
    {'name': 'payroll/staff', 'url': '/payroll/staff/'},
    {'name': 'payroll/attendance', 'url': '/payroll/attendance/'},
    {'name': 'payroll/clock', 'url': '/payroll/clock/', 'role': None},
    {'name': 'payroll/leaves', 'url': '/payroll/leaves/'},
    {'name': 'payroll/records', 'url': '/payroll/records/'},

    # ------------------------------------------------------------------
    # certificates
    # ------------------------------------------------------------------
    {'name': 'certs/manage', 'url': '/certificates/manage/'},
    {'name': 'certs/templates', 'url': '/certificates/manage/templates/'},
    {'name': 'certs/generate', 'url': '/certificates/manage/generate/'},
    {'name': 'certs/bulk', 'url': '/certificates/manage/bulk/'},
    {'name': 'certs/signatories', 'url': '/certificates/manage/signatories/'},
    {'name': 'certs/modules', 'url': '/certificates/manage/modules/kpsea/', 'optional': True},
    {'name': 'certs/leaving', 'url': '/certificates/leaving/KPSEA/', 'optional': True},
    {'name': 'certs/audit', 'url': '/certificates/manage/audit/'},

    # ------------------------------------------------------------------
    # communication
    # ------------------------------------------------------------------
    {'name': 'comms/notifications', 'url': '/notifications/'},
    {'name': 'comms/newsletters', 'url': '/reports/newsletters/'},
    {'name': 'comms/announcements', 'url': '/support-staff/announcements/'},

    # ------------------------------------------------------------------
    # administration
    # ------------------------------------------------------------------
    {'name': 'admin/branding', 'url': '/reports/branding/'},
    {'name': 'admin/structure', 'url': '/structure/'},
    {'name': 'admin/activity', 'url': '/activity-logs/'},
    {'name': 'admin/security', 'url': '/account/security/'},
    {'name': 'admin/profile', 'url': '/profile/'},
    {'name': 'admin/upgrade', 'url': '/upgrade/'},
]
