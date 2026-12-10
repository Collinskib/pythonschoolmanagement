"""Tests for update.pdf modules 2–5: ID-card PDFs, menu restructure,
Student Portfolios renames, and Administrator roles/ribbons."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.models import (
    AdminRole, GradeCategory, GradeDefinition, RoleRibbonStyle, School,
    StreamDefinition, Student, TeacherProfile, User, role_ribbon_styles,
)


class UpgradeBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Upgrade School', code='UPG01',
            approval_status=School.ApprovalStatus.APPROVED,
            is_paid=True,)
        self.admin = User.objects.create_user(
            username='admin@upg', password='password',
            role=User.Role.ADMIN, school=self.school,
        )
        self.cat = GradeCategory.objects.create(name='Junior', code='JNR-U')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 9', sequence=9, category=self.cat,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East',
        )
        self.students = [
            Student.objects.create(
                school=self.school, first_name=f'L{i}', last_name='M',
                admission_number=f'UPG{i:03d}', gender='F',
                grade=self.grade, stream=self.stream,
            ) for i in range(1, 6)
        ]
        self.client.force_login(self.admin)


# ----------------------------------------------------------------------
# Module 2 — Student ID card PDFs
# ----------------------------------------------------------------------
class IdCardPdfTests(UpgradeBase):
    def test_single_card_pdf(self):
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'),
            {'student': self.students[0].pk},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertTrue(resp.content.startswith(b'%PDF'))

    def test_bulk_pdf_page_math(self):
        """10-per-sheet: 5 learners -> 1 front + 1 back = 2 pages."""
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'), {'grade': self.grade.pk})
        self.assertEqual(resp.status_code, 200)
        # 2 pages (front + back) for <=10 learners ('/Type /Pages' root excluded)
        self.assertEqual(
            resp.content.count(b'/Type /Page') - resp.content.count(b'/Type /Pages'), 2)

    def test_bulk_pdf_8_layout(self):
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'),
            {'grade': self.grade.pk, 'layout': '8'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.content.count(b'/Type /Page') - resp.content.count(b'/Type /Pages'), 2)

    def test_preview_lists_missing_photos(self):
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'),
            {'grade': self.grade.pk, 'preview': '1'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'no photo')
        self.assertContains(resp, 'UPG001')

    def test_verify_token_public(self):
        from portal.views import _student_id_token
        token = _student_id_token(self.students[0])
        resp = self.client.get(reverse('portal:student_id_verify', args=[token]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Verified Student ID')
        self.assertContains(resp, 'L1')

    def test_verify_bad_token_404(self):
        resp = self.client.get(reverse('portal:student_id_verify', args=['bogus:xx']))
        self.assertEqual(resp.status_code, 404)

    def test_id_cards_page_has_pdf_buttons(self):
        resp = self.client.get(reverse('portal:student_id_cards'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Bulk PDF')


# ----------------------------------------------------------------------
# Module 5 — Administrator roles & ribbons
# ----------------------------------------------------------------------
class AdminRoleTests(UpgradeBase):
    def test_add_teacher_with_admin_role(self):
        resp = self.client.post(reverse('portal:add_teacher'), {
            'first_name': 'Jane', 'last_name': 'Mwangi',
            'system_role': AdminRole.DP_ACADEMICS,
            'extra_duties': [AdminRole.DEAN_STUDIES],
            'phone': '0712000000', 'email': 'jane@upg.ke',
        })
        self.assertEqual(resp.status_code, 200)  # success screen shows credentials
        profile = TeacherProfile.objects.get(first_name='Jane')
        self.assertEqual(profile.admin_role, AdminRole.DP_ACADEMICS)
        self.assertIn(AdminRole.DEAN_STUDIES, profile.extra_duties)
        self.assertEqual(profile.user.role, User.Role.ADMIN)
        self.assertEqual(profile.role_title, 'Deputy Principal Academics')

    def test_plain_teacher_has_no_ribbon(self):
        t = User.objects.create_user(
            username='plain@upg', password='x', role=User.Role.TEACHER,
            school=self.school)
        profile = TeacherProfile.objects.create(
            user=t, school=self.school, first_name='Tim', last_name='Otis')
        self.assertEqual(profile.role_title, 'Teacher')
        self.assertIsNone(profile.ribbon)

    def test_ribbon_defaults_and_custom_labels(self):
        styles = role_ribbon_styles(self.school)
        self.assertEqual(styles[AdminRole.HEAD]['label'], 'HEAD')
        RoleRibbonStyle.objects.create(
            school=self.school, role=AdminRole.HEAD,
            short_label='PRINCIPAL', colour='#123456')
        # cache busted on fresh call
        styles = role_ribbon_styles(School.objects.get(pk=self.school.pk))
        self.assertEqual(styles[AdminRole.HEAD]['label'], 'PRINCIPAL')
        self.assertEqual(styles[AdminRole.HEAD]['colour'], '#123456')

    def test_branding_page_edits_ribbon(self):
        resp = self.client.post(reverse('portal:branding_setup'), {
            'ribbon_label_%s' % AdminRole.DEAN_STUDIES: 'DEAN',
            'ribbon_colour_%s' % AdminRole.DEAN_STUDIES: '#ff0000',
        })
        self.assertEqual(resp.status_code, 302)
        style = RoleRibbonStyle.objects.get(
            school=self.school, role=AdminRole.DEAN_STUDIES)
        self.assertEqual(style.short_label, 'DEAN')
        self.assertEqual(style.colour, '#ff0000')

    def test_teacher_list_shows_ribbon(self):
        t = User.objects.create_user(
            username='dep@upg', password='x', role=User.Role.ADMIN,
            school=self.school)
        TeacherProfile.objects.create(
            user=t, school=self.school, first_name='Dep', last_name='Uty',
            admin_role=AdminRole.HEAD)
        resp = self.client.get(reverse('portal:teacher_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'HEAD')
        self.assertContains(resp, 'Head of Institution')

    def test_edit_teacher_updates_role(self):
        t = User.objects.create_user(
            username='edit@upg', password='x', role=User.Role.TEACHER,
            school=self.school)
        profile = TeacherProfile.objects.create(
            user=t, school=self.school, first_name='Ed', last_name='Itor')
        resp = self.client.post(reverse('portal:edit_teacher', args=[profile.pk]), {
            'first_name': 'Ed', 'last_name': 'Itor',
            'system_role': AdminRole.DEAN_STUDIES,
        })
        profile.refresh_from_db()
        self.assertEqual(profile.admin_role, AdminRole.DEAN_STUDIES)
        self.assertEqual(profile.user.role, User.Role.ADMIN)

    def _legacy_admin(self):
        """Pre-AdminRole account: ADMIN login, no named post."""
        t = User.objects.create_user(
            username='legacy@upg', password='x', role=User.Role.ADMIN,
            school=self.school)
        return TeacherProfile.objects.create(
            user=t, school=self.school, first_name='Leg', last_name='Adm')

    def test_legacy_admin_title_and_ribbon(self):
        profile = self._legacy_admin()
        self.assertEqual(profile.role_title, 'Administrator')
        self.assertIsNotNone(profile.ribbon)
        self.assertEqual(profile.ribbon['label'], 'ADMIN')

    def test_legacy_admin_edit_page_keeps_state(self):
        profile = self._legacy_admin()
        resp = self.client.get(reverse('portal:edit_teacher', args=[profile.pk]))
        self.assertContains(resp, 'Administrator (legacy)')
        resp = self.client.post(reverse('portal:edit_teacher', args=[profile.pk]), {
            'first_name': 'Leg', 'last_name': 'Adm',
            'system_role': 'ADMIN', 'phone': '0700000000',
        })
        profile.refresh_from_db()
        self.assertEqual(profile.user.role, User.Role.ADMIN)
        self.assertEqual(profile.admin_role, '')

    def test_legacy_admin_not_demoted_by_plain_post(self):
        """A POST without system_role (old form/client) must not strip ADMIN."""
        profile = self._legacy_admin()
        self.client.post(reverse('portal:edit_teacher', args=[profile.pk]), {
            'first_name': 'Leg', 'last_name': 'Adm', 'phone': '0711111111',
        })
        profile.refresh_from_db()
        self.assertEqual(profile.user.role, User.Role.ADMIN)

    def test_unknown_admin_role_does_not_crash(self):
        t = User.objects.create_user(
            username='stale@upg', password='x', role=User.Role.ADMIN,
            school=self.school)
        profile = TeacherProfile.objects.create(
            user=t, school=self.school, first_name='St', last_name='Ale',
            admin_role='OLD_POST')
        self.assertEqual(profile.role_title, 'Administrator')
        self.assertEqual(profile.ribbon['label'], 'OLD POST')
        resp = self.client.get(reverse('portal:teacher_list'))
        self.assertEqual(resp.status_code, 200)

    def test_cannot_remove_own_admin_access(self):
        profile = TeacherProfile.objects.create(
            user=self.admin, school=self.school,
            first_name='Self', last_name='Admin')
        self.client.post(reverse('portal:edit_teacher', args=[profile.pk]), {
            'first_name': 'Self', 'last_name': 'Admin',
            'system_role': 'TEACHER',
        })
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, User.Role.ADMIN)


class StaffIdCardTests(UpgradeBase):
    def setUp(self):
        super().setUp()
        t = User.objects.create_user(
            username='head@upg', password='x', role=User.Role.ADMIN,
            school=self.school)
        self.head = TeacherProfile.objects.create(
            user=t, school=self.school, first_name='Heady', last_name='Boss',
            admin_role=AdminRole.HEAD)
        t2 = User.objects.create_user(
            username='plain2@upg', password='x', role=User.Role.TEACHER,
            school=self.school)
        TeacherProfile.objects.create(
            user=t2, school=self.school, first_name='Plain', last_name='Teach')

    def test_bulk_staff_pdf(self):
        resp = self.client.get(reverse('portal:staff_id_cards_pdf'))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))
        self.assertEqual(
            resp.content.count(b'/Type /Page') - resp.content.count(b'/Type /Pages'), 2)

    def test_single_staff_pdf(self):
        resp = self.client.get(
            reverse('portal:staff_id_cards_pdf'), {'teacher': self.head.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))

    def test_staff_pdf_preview_warns_missing_photos(self):
        resp = self.client.get(
            reverse('portal:staff_id_cards_pdf'), {'preview': '1'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'no photo')
        self.assertContains(resp, 'Heady')

    def test_staff_pdf_admin_only(self):
        t = User.objects.create_user(
            username='noacc@upg', password='x', role=User.Role.TEACHER,
            school=self.school)
        TeacherProfile.objects.create(
            user=t, school=self.school, first_name='No', last_name='Access')
        self.client.force_login(t)
        resp = self.client.get(reverse('portal:staff_id_cards_pdf'))
        self.assertEqual(resp.status_code, 302)


# ----------------------------------------------------------------------
# Modules 3+4 — menu restructure & portfolio renames
# ----------------------------------------------------------------------
class MenuAndPortfolioTests(UpgradeBase):
    def test_nav_has_new_groups(self):
        # teacher_list extends base.html → renders the full drawer nav
        resp = self.client.get(reverse('portal:teacher_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Student Portfolios')
        self.assertContains(resp, 'Academic Portfolio')
        self.assertContains(resp, 'Raw Marks')
        # FB-2026-00165 — Raw Marks is not labelled as “Score sheets”.
        self.assertNotContains(resp, 'Score sheets')
        self.assertContains(resp, 'Exam Links')
        self.assertContains(resp, 'Availability')
        self.assertContains(resp, 'Borrowing Limits')
        self.assertNotContains(resp, 'Broadsheet View')

    def test_broadsheet_redirects_to_raw_marks(self):
        resp = self.client.get(reverse('portal:broadsheet'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('portal:raw_marks'), resp.url)

    def test_progress_pdf_student(self):
        from portal.models import Assessment, Mark, Subject
        sub = Subject.objects.create(school=self.school, name='Maths', code='M')
        sub.grade_categories.add(self.cat)
        a = Assessment.objects.create(
            school=self.school, name='Opener', academic_year=2026, term='TERM_1')
        for s in self.students:
            Mark.objects.create(school=self.school, student=s, assessment=a, subject=sub,
                                score=70, max_score=100)
        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'student', 'student': self.students[0].pk})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))

    def test_progress_pdf_class_summary_bulk_zip(self):
        from portal.models import Assessment, Mark, Subject
        sub = Subject.objects.create(school=self.school, name='Sci', code='S')
        a = Assessment.objects.create(
            school=self.school, name='Mid', academic_year=2026, term='TERM_1')
        for s in self.students:
            Mark.objects.create(school=self.school, student=s, assessment=a, subject=sub,
                                score=65, max_score=100)
        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'class', 'grade_id': self.grade.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))
        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'class', 'grade_id': self.grade.pk, 'bulk': '1'})
        self.assertTrue(resp.content.startswith(b'%PDF'))
        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'class', 'grade_id': self.grade.pk, 'zip': '1'})
        self.assertEqual(resp['Content-Type'], 'application/zip')
        self.assertTrue(resp.content.startswith(b'PK'))

    def test_progress_pdf_stream_only_scope(self):
        """FB-2026-00185: a stream is enough to generate whole-class PDFs;
        the stream scope excludes learners from sibling streams."""
        import io
        import zipfile
        from portal.models import Assessment, Mark, Subject
        west = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='West')
        west_student = Student.objects.create(
            school=self.school, first_name='West', last_name='Learner',
            admission_number='UPGW01', gender='M',
            grade=self.grade, stream=west)
        sub = Subject.objects.create(school=self.school, name='SciS', code='SS')
        a = Assessment.objects.create(
            school=self.school, name='StreamMid', academic_year=2026, term='TERM_1')
        for st in self.students + [west_student]:
            Mark.objects.create(school=self.school, student=st, assessment=a,
                                subject=sub, score=65, max_score=100)

        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'class', 'stream_id': self.stream.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))

        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'class', 'stream_id': self.stream.pk, 'zip': '1'})
        self.assertEqual(resp['Content-Type'], 'application/zip')
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        self.assertEqual(len(names), len(self.students))
        self.assertFalse(any('UPGW01' in name for name in names))

    def test_progress_report_class_stream_filter(self):
        """FB-2026-00186: the class report can narrow a grade to one stream,
        and the printable report links carry that stream through."""
        from portal.models import Assessment, Mark, Subject
        west = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='West')
        west_student = Student.objects.create(
            school=self.school, first_name='West', last_name='Learner',
            admission_number='UPGW02', gender='M',
            grade=self.grade, stream=west)
        sub = Subject.objects.create(school=self.school, name='MathsS', code='MS')
        a = Assessment.objects.create(
            school=self.school, name='StreamOpener', academic_year=2026, term='TERM_1')
        Mark.objects.create(school=self.school, student=self.students[0],
                            assessment=a, subject=sub, score=80, max_score=100)
        Mark.objects.create(school=self.school, student=west_student,
                            assessment=a, subject=sub, score=40, max_score=100)

        resp = self.client.get(reverse('portal:progress_report'), {
            'type': 'class', 'stream_id': self.stream.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['selected_stream'], self.stream)
        self.assertEqual(resp.context['selected_grade_id'], str(self.grade.pk))
        self.assertEqual(len(resp.context['data']), 1)
        self.assertEqual(resp.context['data'][0]['avg'], 80.0)
        self.assertContains(resp, 'name="stream_id"')
        self.assertContains(resp, f'stream_id={self.stream.pk}')

        resp = self.client.get(reverse('portal:progress_report'), {
            'type': 'class', 'grade_id': self.grade.pk})
        self.assertEqual(resp.context['data'][0]['avg'], 60.0)

    def test_progress_pdf_subject_and_preview(self):
        from portal.models import Assessment, Mark, Subject
        sub = Subject.objects.create(school=self.school, name='Eng', code='E')
        a = Assessment.objects.create(
            school=self.school, name='End', academic_year=2026, term='TERM_1')
        Mark.objects.create(school=self.school, student=self.students[0], assessment=a,
                            subject=sub, score=80, max_score=100)
        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'subject', 'subject_id': sub.pk})
        self.assertTrue(resp.content.startswith(b'%PDF'))
        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'student', 'student': self.students[0].pk, 'preview': '1'})
        self.assertContains(resp, 'school logo is missing')

    def test_progress_pdf_trend_chart_and_positions(self):
        """Two+ assessments draw the TrendChart sparkline; the student card
        prints stream + class positions (update2 §1.1)."""
        from portal.models import Assessment, Mark, Subject
        from portal.progress_pdf import build_student_progress_pdf
        sub = Subject.objects.create(school=self.school, name='Maths2', code='M2')
        a1 = Assessment.objects.create(
            school=self.school, name='Opener', academic_year=2026, term='TERM_1')
        a2 = Assessment.objects.create(
            school=self.school, name='Midterm', academic_year=2026, term='TERM_1')
        for i, s in enumerate(self.students):
            Mark.objects.create(school=self.school, student=s, assessment=a1,
                                subject=sub, score=60 + i, max_score=100)
            Mark.objects.create(school=self.school, student=s, assessment=a2,
                                subject=sub, score=70 + i, max_score=100)
        pdf = build_student_progress_pdf(self.school, None, self.students[0])
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertGreater(len(pdf), 3000)

    def test_admin_line_includes_new_school_fields(self):
        from portal.progress_pdf import _admin_line
        self.school.website = 'https://upg.ac.ke'
        self.school.county = 'Nairobi'
        self.school.sub_county = 'Westlands'
        self.school.registration_code = 'MOE-12345'
        self.school.address = 'P.O. Box 1\nNairobi'
        line = _admin_line(self.school)
        self.assertIn('Westlands / Nairobi', line)
        self.assertIn('upg.ac.ke', line)
        self.assertIn('Reg: MOE-12345', line)

    def test_admin_line_uses_public_contact_email(self):
        """FB-2026-00017: the letterhead shows the public school email, not
        the private recovery email used for password resets."""
        from portal.progress_pdf import _admin_line
        self.school.contact_email = 'info@upg.ac.ke'
        self.school.recovery_email = 'head.personal@gmail.com'
        line = _admin_line(self.school)
        self.assertIn('info@upg.ac.ke', line)
        self.assertNotIn('head.personal@gmail.com', line)

    def test_sig_columns_autofill_names(self):
        """FB-2026-00017: signature footer fills the class teacher's and the
        head of institution's names automatically."""
        from portal.models import SchoolBranding
        from portal.progress_pdf import _sig_columns
        t_user = User.objects.create_user(
            username='ct@upg', password='x', role=User.Role.TEACHER,
            school=self.school)
        TeacherProfile.objects.create(
            school=self.school, user=t_user, first_name='Jane',
            last_name='Mwalimu', is_class_teacher=True,
            assigned_stream=self.stream)
        branding = SchoolBranding.objects.create(
            school=self.school, head_name='Dr. Kamau')
        cols = _sig_columns(self.school, branding, student=self.students[0])
        self.assertEqual(cols[0][1], 'Jane Mwalimu')
        self.assertEqual(cols[0][3], None)
        self.assertEqual(cols[1][1], 'Dr. Kamau')
        self.assertIn('HEAD OF INSTITUTION', cols[1][0])
        self.assertEqual(cols[2][0], 'OFFICIAL STAMP')

        # No class teacher assigned -> blank name, still renders labels
        other = Student.objects.create(
            school=self.school, first_name='Z', last_name='Z',
            admission_number='UPG099', gender='F', grade=self.grade)
        cols = _sig_columns(self.school, branding, student=other)
        self.assertEqual(cols[0][1], '')
        self.assertEqual(cols[1][1], 'Dr. Kamau')

    def _pdf_text(self, content):
        import base64, re, zlib
        text = b''
        for m in re.finditer(rb'stream\r?\n(.*?)endstream', content, re.S):
            try:
                text += zlib.decompress(
                    base64.a85decode(m.group(1).strip(), adobe=True))
            except Exception:
                pass
        return text

    def test_progress_pdf_jss_pathway_block(self):
        """FB-2026-00017: JSS learners get the Grade 10 pathway
        recommendation section inside the PDF, like the web report."""
        from portal.models import Assessment, Mark, SchoolBranding, Subject
        from portal.progress_pdf import build_student_progress_pdf
        jss = GradeDefinition.objects.create(
            school=self.school, name='Grade 9 JS', sequence=9,
            category=self.cat, learning_stage='JUNIOR_SCHOOL')
        student = Student.objects.create(
            school=self.school, first_name='JS', last_name='Learner',
            admission_number='UPG050', gender='F', grade=jss)
        sci = Subject.objects.create(
            school=self.school, name='Integrated Science', code='ISC')
        mat = Subject.objects.create(
            school=self.school, name='Mathematics', code='MAT')
        a = Assessment.objects.create(
            school=self.school, name='Opener', academic_year=2026, term='TERM_1')
        Mark.objects.create(school=self.school, student=student, assessment=a,
                            subject=sci, score=88, max_score=100)
        Mark.objects.create(school=self.school, student=student, assessment=a,
                            subject=mat, score=80, max_score=100)
        pdf = build_student_progress_pdf(self.school, None, student)
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertIn(b'Pathway Recommendation', self._pdf_text(pdf))

    def test_progress_pdf_class_teacher_name_on_footer(self):
        """The student's class teacher name is drawn under the signature
        line in the rendered PDF."""
        from portal.models import Assessment, Mark, SchoolBranding, Subject
        t_user = User.objects.create_user(
            username='ct2@upg', password='x', role=User.Role.TEACHER,
            school=self.school)
        TeacherProfile.objects.create(
            school=self.school, user=t_user, first_name='Jane',
            last_name='Mwalimu', is_class_teacher=True,
            assigned_stream=self.stream)
        SchoolBranding.objects.create(school=self.school, head_name='Dr. Kamau')
        sub = Subject.objects.create(school=self.school, name='Hist', code='H')
        a = Assessment.objects.create(
            school=self.school, name='Opener', academic_year=2026, term='TERM_1')
        Mark.objects.create(school=self.school, student=self.students[0],
                            assessment=a, subject=sub, score=70, max_score=100)
        resp = self.client.get(reverse('portal:progress_report_pdf'), {
            'type': 'student', 'student': self.students[0].pk})
        self.assertEqual(resp.status_code, 200)
        text = self._pdf_text(resp.content)
        self.assertIn(b'Jane Mwalimu', text)
        self.assertIn(b'Dr. Kamau', text)

    def test_mobile_nav_drawer_is_light_blue(self):
        """FB-2026-00140 — the slide-in navigation menu is light blue
        (#add8e6), replacing the 'Ease' green (#50B030) background."""
        resp = self.client.get(reverse('portal:teacher_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '--mw-panel:#add8e6')

    def test_progress_reports_show_subject_codes(self):
        """FB-2026-00136 — progress reports carry the subject code like the
        report card does: a Code column on the PDF matrices (only when a
        subject has a code) and a code prefix in the subject picker."""
        from portal.models import Assessment, Mark, Subject
        from portal.progress_pdf import (
            build_class_summary_pdf, build_student_progress_pdf,
            build_subject_progress_pdf)
        coded = Subject.objects.create(
            school=self.school, name='Mathematics', code='QZX7')
        plain = Subject.objects.create(school=self.school, name='History')
        a = Assessment.objects.create(
            school=self.school, name='Opener', academic_year=2026,
            term='TERM_1')
        for s in self.students[:2]:
            Mark.objects.create(school=self.school, student=s, assessment=a,
                                subject=coded, score=70, max_score=100)
            Mark.objects.create(school=self.school, student=s, assessment=a,
                                subject=plain, score=60, max_score=100)

        student_pdf = build_student_progress_pdf(
            self.school, None, self.students[0])
        student_text = self._pdf_text(student_pdf)
        self.assertIn(b'QZX7', student_text)
        self.assertIn(b'Mathematics', student_text)

        class_pdf = build_class_summary_pdf(
            self.school, None, self.students[:2], 'Grade 9 East')
        self.assertIn(b'QZX7', self._pdf_text(class_pdf))

        subj_pdf = build_subject_progress_pdf(self.school, None, coded)
        self.assertIn(b'QZX7', self._pdf_text(subj_pdf))

        resp = self.client.get(reverse('portal:progress_report'), {
            'type': 'subject'})
        self.assertContains(resp, 'QZX7 — Mathematics')

    def test_school_address_saves_admin_details(self):
        resp = self.client.post(reverse('portal:school_address'), {
            'address': 'P.O. Box 9', 'website': 'https://x.ac.ke',
            'county': 'Mombasa', 'sub_county': 'Nyali',
            'registration_code': 'REG-77'})
        self.assertEqual(resp.status_code, 302)
        self.school.refresh_from_db()
        self.assertEqual(self.school.county, 'Mombasa')
        self.assertEqual(self.school.sub_county, 'Nyali')
        self.assertEqual(self.school.website, 'https://x.ac.ke')
        self.assertEqual(self.school.registration_code, 'REG-77')

    def test_grade_subject_map_cached(self):
        from django.core.cache import cache
        from portal.views import _grade_subject_map, _grade_subject_map_key
        key = _grade_subject_map_key(self.school)
        cache.delete(key)
        m1 = _grade_subject_map(self.school)
        self.assertIsNotNone(cache.get(key))  # populated the cache
        m2 = _grade_subject_map(self.school)
        self.assertEqual(m1, m2)
        cache.delete(key)

    def test_teacher_nav_lacks_admin_items(self):
        t = User.objects.create_user(
            username='teach@upg', password='x', role=User.Role.TEACHER,
            school=self.school)
        TeacherProfile.objects.create(
            user=t, school=self.school, first_name='T', last_name='Eacher')
        self.client.force_login(t)
        resp = self.client.get(reverse('portal:timetable_public'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Dashboard')
        self.assertNotContains(resp, f'href="{reverse("portal:structure")}"')
        self.assertNotContains(resp, f'href="{reverse("portal:parent_list")}"')
        # teacher still sees their own schedule link
        self.assertContains(resp, 'My Schedule')
        # no Elections management link or access for teachers
        self.assertNotContains(resp, 'elections:list')
        self.assertNotContains(resp, '>Elections<')


class TimetableReviewTests(UpgradeBase):
    def setUp(self):
        super().setUp()
        from portal.models import AcademicTerm, TimetableBatch, TimetableEntry, \
            Period, Subject, SubjectAssignment
        self.term = AcademicTerm.objects.create(
            school=self.school, name='Term 1', year=2026)
        self.batch = TimetableBatch.objects.create(
            school=self.school, academic_term=self.term,
            learning_stage='JUNIOR_SCHOOL', status='DRAFT',
            generated_at=timezone.now())
        self.t = TeacherProfile.objects.create(
            school=self.school, first_name='TT', last_name='Ch',
            user=User.objects.create_user(
                username='tt@upg', password='x', role='TEACHER',
                school=self.school))
        self.sub = Subject.objects.create(school=self.school, name='Mat', code='M')
        self.p1 = Period.objects.create(
            school=self.school, name='P1', start_time='08:00', end_time='08:40',
            learning_stage='JUNIOR_SCHOOL')
        self.p2 = Period.objects.create(
            school=self.school, name='P2', start_time='08:40', end_time='09:20',
            learning_stage='JUNIOR_SCHOOL')
        self.asg = SubjectAssignment.objects.create(
            school=self.school, teacher=self.t, subject=self.sub,
            grade=self.grade, stream=self.stream, lessons_per_week=2)

    def test_review_page_groups_and_conflicts(self):
        from portal.models import TimetableEntry
        TimetableEntry.objects.create(
            school=self.school, batch=self.batch, day='MON', period=self.p1,
            stream=self.stream, grade=self.grade, assignment=self.asg)
        resp = self.client.get(reverse('portal:timetable_review',
                                       args=[self.batch.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Build')
        self.assertContains(resp, 'Set-up')
        self.assertContains(resp, 'Output')
        self.assertContains(resp, 'Publish')
        self.assertContains(resp, 'Unplaced lessons')
        # one of 2 allocated lessons unplaced
        self.assertContains(resp, '>1<')
        # regenerate confirm mentions published state
        self.assertContains(resp, 'Regenerate')

    def test_publish_archive_cycle(self):
        self.client.post(reverse('portal:publish_timetable', args=[self.batch.pk]))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'PUBLISHED')
        self.client.post(reverse('portal:archive_timetable', args=[self.batch.pk]),
                         {'action': 'archive'})
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'ARCHIVED')
        self.client.post(reverse('portal:archive_timetable', args=[self.batch.pk]),
                         {'action': 'restore'})
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, 'DRAFT')

    def test_grade_timetable_pdf(self):
        from portal.models import TimetableEntry
        self.school.is_paid = True
        self.school.save()
        TimetableEntry.objects.create(
            school=self.school, batch=self.batch, day='MON', period=self.p1,
            stream=self.stream, grade=self.grade, assignment=self.asg)
        resp = self.client.get(reverse('portal:download_grade_timetable_pdf',
                                       args=[self.batch.pk, self.grade.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))
