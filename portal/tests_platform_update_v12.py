"""Smoke tests for the Platform Update v1.2 student/admin surfaces."""
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from portal.models import (
    BoardingHouse, FeeBalanceRow, FeeStatementUpload, GradeCategory,
    GradeDefinition, PlatformUpdateEntry, School, StreamDefinition, Student,
    StudentRemovalLog, User,
)
from swap.models import OpportunityVacancy, SwapperUser, SwapRequest


class PlatformUpdateV12Base(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Platform School', code='PLAT01',
            approval_status=School.ApprovalStatus.APPROVED,
            is_paid=True,
        )
        self.admin = User.objects.create_user(
            username='admin@plat', password='password',
            role=User.Role.ADMIN, school=self.school,
        )
        self.cat = GradeCategory.objects.create(name='Junior', code='JNR-P12')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7, category=self.cat,
        )
        self.grade2 = GradeDefinition.objects.create(
            school=self.school, name='Grade 8', sequence=8, category=self.cat,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East',
        )
        self.stream2 = StreamDefinition.objects.create(
            school=self.school, grade=self.grade2, name='West',
        )
        self.student = Student.objects.create(
            school=self.school, first_name='Amina', last_name='Njoroge',
            admission_number='PL001', gender='F',
            grade=self.grade, stream=self.stream,
        )
        self.client.force_login(self.admin)


class StudentAdministrationTests(PlatformUpdateV12Base):
    def test_move_students_switches_stream_and_grade(self):
        resp = self.client.post(reverse('portal:move_students'), {
            'source_stream': str(self.stream.pk),
            'destination_stream': str(self.stream2.pk),
            'student_ids': [str(self.student.pk)],
        })
        self.assertEqual(resp.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.stream, self.stream2)
        self.assertEqual(self.student.grade, self.grade2)
        self.assertEqual(self.student.previous_stream, self.stream)

    def test_delete_marks_student_removed_and_restore_recovers_them(self):
        resp = self.client.post(reverse('portal:delete_student', args=[self.student.pk]), {
            'reason': 'Transferred',
        })
        self.assertEqual(resp.status_code, 302)
        self.student.refresh_from_db()
        self.assertTrue(self.student.is_removed)
        self.assertEqual(self.student.removal_reason, 'Transferred')
        self.assertEqual(self.student.removal_logs.get().action, StudentRemovalLog.ACTION_REMOVE)

        resp = self.client.post(reverse('portal:restore_student', args=[self.student.pk]))
        self.assertEqual(resp.status_code, 302)
        self.student.refresh_from_db()
        self.assertFalse(self.student.is_removed)
        self.assertIsNotNone(self.student.restored_at)
        self.assertEqual(self.student.removal_logs.latest('created_at').action, StudentRemovalLog.ACTION_RESTORE)

    def test_boarding_house_assign_and_unassign(self):
        resp = self.client.post(reverse('portal:boarding_section'), {
            'name': 'Kilimanjaro', 'supervisor_name': 'Mrs. Odhiambo',
        })
        self.assertEqual(resp.status_code, 302)
        house = BoardingHouse.objects.get(school=self.school, name='Kilimanjaro')

        resp = self.client.post(reverse('portal:boarding_house_detail', args=[house.pk]), {
            'action': 'assign', 'student_ids': [str(self.student.pk)],
        })
        self.assertEqual(resp.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.boarding_house, house)

        resp = self.client.post(reverse('portal:boarding_house_detail', args=[house.pk]), {
            'action': 'unassign', 'student_ids': [str(self.student.pk)],
        })
        self.assertEqual(resp.status_code, 302)
        self.student.refresh_from_db()
        self.assertIsNone(self.student.boarding_house)

    def test_fee_statement_upload_records_review_rows(self):
        upload = SimpleUploadedFile(
            'balances.csv',
            b'admission_number,balance\nPL001,1250.50\nUNKNOWN,300\n',
            content_type='text/csv',
        )
        resp = self.client.post(reverse('portal:fee_statement_upload'), {
            'fee_option': 'Term 1 fees',
            'as_at': '2026-12-07T12:00',
            'statement_file': upload,
        })
        self.assertEqual(resp.status_code, 200)
        batch = FeeStatementUpload.objects.get(school=self.school)
        self.assertEqual(batch.rows_read, 2)
        self.assertEqual(batch.rows_updated, 1)
        self.assertEqual(batch.rows_errors, 1)
        rows = list(FeeBalanceRow.objects.filter(upload=batch).order_by('admission_number'))
        self.assertEqual(len(rows), 2)
        good = FeeBalanceRow.objects.get(upload=batch, admission_number='PL001')
        self.assertEqual(good.student, self.student)
        self.assertEqual(good.balance, Decimal('1250.50'))


class PlatformUpdateSurfaceTests(PlatformUpdateV12Base):
    def test_platform_updates_lists_only_published_entries(self):
        PlatformUpdateEntry.objects.create(
            release_date=date(2026, 12, 4), module='Students', category='STUDENTS_FEES',
            title='Removed students can be restored', summary='Recovery workflow',
            status=PlatformUpdateEntry.Status.PUBLISHED,
        )
        PlatformUpdateEntry.objects.create(
            release_date=date(2026, 12, 4), module='Internal', category='GENERAL_FIX',
            title='Unpublished internal note', summary='Hidden',
            status=PlatformUpdateEntry.Status.DRAFT,
        )
        resp = self.client.get(reverse('portal:platform_updates'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Removed students can be restored')
        self.assertNotContains(resp, 'Unpublished internal note')

    def test_learning_dashboard_smoke(self):
        resp = self.client.get(reverse('learning:dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Mwalimu Ease')

    def test_opportunities_home_lists_active_vacancies(self):
        OpportunityVacancy.objects.create(
            category=OpportunityVacancy.Category.TEACHING,
            title='Mathematics teacher', subjects='Mathematics',
            school_name='Platform School', county='Nairobi', posted_by='Principal',
        )
        resp = self.client.get(reverse('swap:opportunities_home'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Mathematics teacher')

    def _make_swap(self):
        swapper = SwapperUser.objects.create(
            full_name='Jane Njeri', email='jane@example.com', raw_password='x',
        )
        return SwapRequest.objects.create(
            swapper=swapper, current_county='Nairobi', preferred_county='Kiambu',
            current_sub_county='Westlands', preferred_sub_county='Kikuyu',
            subjects='Mathematics/Physics',
        )

    def test_opportunities_swap_tab_blurs_names_for_anonymous(self):
        self._make_swap()
        self.client.logout()
        resp = self.client.get(reverse('swap:opportunities_home') + '?tab=swap')
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'Jane Njeri')
        self.assertContains(resp, 'Jane *****')

    def test_opportunities_swap_tab_shows_names_when_authenticated(self):
        self._make_swap()
        resp = self.client.get(reverse('swap:opportunities_home') + '?tab=swap')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Jane Njeri')
