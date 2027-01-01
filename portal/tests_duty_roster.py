from datetime import date
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import TestCase
from django.urls import reverse

from elections.models import Election, ElectionCandidate, ElectionPosition
from portal.models import (
    DutyRosterWeek, GradeCategory, GradeDefinition, School, StreamDefinition,
    Student, StudentCouncilMember, TeacherProfile,
)

User = get_user_model()


class DutyRosterTestCase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Duty School', code='DUTY01', is_paid=True,
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.other_school = School.objects.create(
            name='Other School', code='DUTY02', is_paid=True,
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username='admin@duty', password='password',
            role=User.Role.ADMIN, school=self.school,
        )
        self.teacher_user = User.objects.create_user(
            username='teacher@duty', password='password',
            role=User.Role.TEACHER, school=self.school,
        )
        self.teacher = TeacherProfile.objects.create(
            school=self.school, user=self.teacher_user,
            first_name='Amina', last_name='Otieno',
        )
        self.teacher2_user = User.objects.create_user(
            username='teacher2@duty', password='password',
            role=User.Role.TEACHER, school=self.school,
        )
        self.teacher2 = TeacherProfile.objects.create(
            school=self.school, user=self.teacher2_user,
            first_name='Baraka', last_name='Mwangi',
        )
        cat = GradeCategory.objects.create(name='Senior Duty', code='SDT')
        self.grade = GradeDefinition.objects.create(
            school=self.school, category=cat, name='Form 3', sequence=11,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East',
        )
        self.student = Student.objects.create(
            school=self.school, first_name='Jane', last_name='Wanjiku',
            admission_number='D001', grade=self.grade, stream=self.stream,
        )
        self.student2 = Student.objects.create(
            school=self.school, first_name='Peter', last_name='Kamau',
            admission_number='D002', grade=self.grade, stream=self.stream,
        )
        self.member = StudentCouncilMember.objects.create(
            school=self.school, student=self.student, position='School Captain',
        )

    def login_admin(self):
        self.client.login(username='admin@duty', password='password')

    def login_teacher(self):
        self.client.login(username='teacher@duty', password='password')

    def create_roster(self, start=date(2026, 1, 5), end=date(2026, 1, 11), teachers=True, prefects=True):
        roster = DutyRosterWeek.objects.create(
            school=self.school, week_start=start, week_end=end,
        )
        if teachers:
            roster.teacher_assignments.create(school=self.school, teacher=self.teacher, order=0)
            roster.teacher_assignments.create(school=self.school, teacher=self.teacher2, order=1)
        if prefects:
            roster.prefect_assignments.create(school=self.school, member=self.member, order=0)
        return roster

    def test_admin_creates_week_with_multiple_teachers_and_prefects(self):
        self.login_admin()
        response = self.client.post(reverse('portal:duty_roster_new'), {
            'week_start': '2026-01-12',
            'week_end': '2026-01-18',
            'notes': 'Assembly and gate duty',
            'teacher_ids': [str(self.teacher.pk), str(self.teacher2.pk)],
            'member_ids': [str(self.member.pk)],
        })
        self.assertEqual(response.status_code, 302)
        roster = DutyRosterWeek.objects.get(school=self.school)
        self.assertEqual(roster.teacher_assignments.count(), 2)
        self.assertEqual(roster.prefect_assignments.count(), 1)
        self.assertEqual(roster.created_by, self.admin)
        self.assertEqual(roster.teacher_assignments.get(teacher=self.teacher).school, self.school)

    def test_overlapping_week_is_rejected(self):
        self.create_roster()
        self.login_admin()
        response = self.client.post(reverse('portal:duty_roster_new'), {
            'week_start': '2026-01-07',
            'week_end': '2026-01-14',
            'teacher_ids': [str(self.teacher.pk)],
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(DutyRosterWeek.objects.filter(school=self.school).count(), 1)

    def test_teacher_can_view_but_not_manage(self):
        self.create_roster()
        self.login_teacher()
        response = self.client.get(reverse('portal:duty_roster'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Amina')
        self.assertContains(response, 'School Captain')

        response = self.client.get(reverse('portal:duty_roster_new'))
        self.assertEqual(response.status_code, 302)
        response = self.client.post(reverse('portal:duty_roster_new'), {
            'week_start': '2026-01-12',
            'week_end': '2026-01-18',
            'teacher_ids': [str(self.teacher.pk)],
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(DutyRosterWeek.objects.filter(school=self.school).count(), 1)

    def test_roster_list_numbers_weeks_chronologically(self):
        self.create_roster()
        self.create_roster(date(2026, 1, 12), date(2026, 1, 18), prefects=False)
        self.login_teacher()

        response = self.client.get(reverse('portal:duty_roster'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual([r.week_number for r in response.context['rosters']], [2, 1])
        self.assertContains(response, 'Week 1')
        self.assertContains(response, 'Week 2')
        self.assertContains(response, '<th>Dates</th>', html=True)

    def test_filters_can_extract_teachers_and_prefects_independently(self):
        self.create_roster(teachers=True, prefects=False)
        self.login_teacher()
        response = self.client.get(reverse('portal:duty_roster'), {'view': 'teachers'})
        self.assertEqual(len(response.context['rosters']), 1)
        response = self.client.get(reverse('portal:duty_roster'), {'view': 'prefects'})
        self.assertEqual(len(response.context['rosters']), 0)
        response = self.client.get(reverse('portal:duty_roster'), {'q': 'amina'})
        self.assertEqual(len(response.context['rosters']), 1)
        response = self.client.get(reverse('portal:duty_roster'), {'q': 'captain'})
        self.assertEqual(len(response.context['rosters']), 0)

    def test_tenant_isolation_for_rosters_and_council(self):
        own = self.create_roster()
        other_student = Student.objects.create(
            school=self.other_school, first_name='Other', last_name='Student',
            admission_number='O001',
        )
        other_member = StudentCouncilMember.objects.create(
            school=self.other_school, student=other_student, position='Other Captain',
        )
        other_roster = DutyRosterWeek.objects.create(
            school=self.other_school, week_start=date(2026, 2, 2), week_end=date(2026, 2, 8),
        )
        other_roster.prefect_assignments.create(school=self.other_school, member=other_member)

        self.login_admin()
        response = self.client.get(reverse('portal:duty_roster'))
        self.assertEqual([r.pk for r in response.context['rosters']], [own.pk])
        response = self.client.get(reverse('portal:duty_roster_edit', args=[other_roster.pk]))
        self.assertEqual(response.status_code, 404)
        response = self.client.get(reverse('portal:duty_council'))
        self.assertNotContains(response, 'Other Captain')

    def test_manual_council_entry_and_pdf(self):
        self.login_admin()
        response = self.client.post(reverse('portal:duty_council_add'), {
            'admission_number': 'D002',
            'position': 'Dining Hall Prefect',
        })
        self.assertEqual(response.status_code, 302)
        member = StudentCouncilMember.objects.get(student=self.student2)
        self.assertEqual(member.position, 'Dining Hall Prefect')
        self.assertEqual(member.class_label, 'Form 3 EAST')

        response = self.client.get(reverse('portal:duty_council_pdf'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(b'%PDF' in response.content[:20])

    def test_branded_roster_pdf_download(self):
        self.create_roster()
        self.login_teacher()
        for view in ('all', 'teachers', 'prefects'):
            response = self.client.get(reverse('portal:duty_roster_pdf'), {'view': view})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Type'], 'application/pdf')
            self.assertTrue(b'%PDF' in response.content[:20])
            self.assertIn('Duty_Roster_DUTY01', response['Content-Disposition'])

    def test_roster_pdf_renders_readable_roster_content(self):
        roster = self.create_roster()
        roster.notes = 'Exams supervision week'
        roster.save(update_fields=['notes'])
        self.login_teacher()

        response = self.client.get(reverse('portal:duty_roster_pdf'))

        self.assertEqual(response.status_code, 200)
        from pypdf import PdfReader
        text = '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(BytesIO(response.content)).pages
        )
        text = ' '.join(text.split())
        for expected in (
            'WEEKLY DUTY ROSTER', 'Week 1', '05 Jan 2026',
            'Exams supervision week', 'Amina Otieno', 'School Captain',
            'Jane Wanjiku',
        ):
            self.assertIn(expected, text)

    def test_roster_pdf_includes_week_number_column_and_notes(self):
        roster = self.create_roster()
        roster.notes = 'Exams supervision week'
        roster.save(update_fields=['notes'])
        self.login_teacher()
        captured = {}

        def fake_pdf(request, title, headers, rows, filename, col_widths=None):
            captured.update(headers=headers, rows=rows, col_widths=col_widths)
            return HttpResponse(b'%PDF fake', content_type='application/pdf')

        with patch('portal.duty_views._branded_duty_pdf', fake_pdf):
            response = self.client.get(reverse('portal:duty_roster_pdf'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(captured['headers'][:4], ['Week', 'Week from', 'Week to', 'Notes'])
        self.assertEqual(captured['rows'][0][0], 'Week 1')
        self.assertEqual(captured['rows'][0][3], 'Exams supervision week')
        self.assertEqual(len(captured['rows'][0]), len(captured['headers']))
        self.assertEqual(len(captured['col_widths']), len(captured['headers']))

    def test_roster_pdf_is_chronological_and_includes_future_weeks(self):
        self.create_roster()
        self.create_roster(date(2026, 1, 12), date(2026, 1, 18))
        future_start = date(2099, 1, 5)
        self.create_roster(future_start, date(2099, 1, 11))
        self.login_teacher()
        captured = {}

        def fake_pdf(request, title, headers, rows, filename, col_widths=None):
            captured.update(headers=headers, rows=rows)
            return HttpResponse(b'%PDF fake', content_type='application/pdf')

        with patch('portal.duty_views._branded_duty_pdf', fake_pdf):
            response = self.client.get(reverse('portal:duty_roster_pdf'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [row[0] for row in captured['rows']],
            ['Week 1', 'Week 2', 'Week 3'],
        )

    def test_roster_form_can_add_new_prefect_directly(self):
        self.login_admin()

        response = self.client.post(reverse('portal:duty_roster_new'), {
            'week_start': '2026-01-12',
            'week_end': '2026-01-18',
            'notes': 'Gate duty',
            'new_prefect_admission': 'D002',
            'new_prefect_position': 'Games Prefect',
        })

        self.assertEqual(response.status_code, 302)
        member = StudentCouncilMember.objects.get(student=self.student2)
        self.assertEqual(member.position, 'Games Prefect')
        self.assertTrue(member.is_active)
        roster = DutyRosterWeek.objects.get(school=self.school, week_start=date(2026, 1, 12))
        self.assertEqual(roster.prefect_assignments.get().member, member)

    def test_direct_prefect_entry_requires_admission_and_position(self):
        self.login_admin()

        response = self.client.post(reverse('portal:duty_roster_new'), {
            'week_start': '2026-01-12',
            'week_end': '2026-01-18',
            'new_prefect_admission': 'D002',
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(DutyRosterWeek.objects.filter(school=self.school).exists())
        self.assertFalse(StudentCouncilMember.objects.filter(student=self.student2).exists())
        self.assertContains(response, 'Enter both the admission number and leadership position')

    def test_deputy_head_is_selected_as_roster_signatory(self):
        from portal.duty_views import _duty_officer
        from portal.models import AdminRole
        self.teacher.admin_role = AdminRole.DEPUTY_HEAD
        self.teacher.save(update_fields=['admin_role'])
        self.teacher2.admin_role = AdminRole.PRINCIPAL
        self.teacher2.save(update_fields=['admin_role'])

        officer = _duty_officer(self.school)
        self.assertEqual(officer['name'], 'Amina Otieno')
        self.assertEqual(officer['role'], 'Deputy Head of Institution')

    def test_import_declared_election_winners_without_duplicates(self):
        election = Election.objects.create(
            school=self.school, title='2026 Council Election',
            status=Election.Status.DECLARED,
        )
        school_pos = ElectionPosition.objects.create(
            school=self.school, election=election,
            name='School Captain', scope=ElectionPosition.Scope.SCHOOL,
        )
        class_pos = ElectionPosition.objects.create(
            school=self.school, election=election,
            name='Class Representative', scope=ElectionPosition.Scope.STATION,
        )
        ElectionCandidate.objects.create(
            school=self.school, election=election, position=school_pos,
            student=self.student, status=ElectionCandidate.Status.SHORTLISTED,
            declared_unopposed=True,
        )
        ElectionCandidate.objects.create(
            school=self.school, election=election, position=class_pos,
            student=self.student2, status=ElectionCandidate.Status.SHORTLISTED,
            declared_unopposed=True,
        )
        # Clear the manually-created captain so import proves it creates both rows.
        self.member.delete()

        self.login_admin()
        response = self.client.post(reverse('portal:duty_council_import'), {'election_id': election.pk})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            StudentCouncilMember.objects.filter(school=self.school, is_active=True).count(), 2,
        )
        self.assertTrue(StudentCouncilMember.objects.filter(
            student=self.student, position='School Captain',
            source=StudentCouncilMember.Source.ELECTION,
        ).exists())

        response = self.client.post(reverse('portal:duty_council_import'), {'election_id': election.pk})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(StudentCouncilMember.objects.filter(school=self.school).count(), 2)
