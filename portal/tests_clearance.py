from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, StreamDefinition, Student, GradeCategory,
    Subject, TeacherProfile, SubjectAssignment, FeeCategory, FeeStructure,
    StudentFee, BookCategory, Book, Borrowing, SupportStaffProfile,
    Department, ClearanceSession, DepartmentalClearance, RoleClearance,
    ClearanceAuditLog, StaffMessage, Notification,
)
from portal.management.commands.seed_clearance_departments import (
    seed_clearance_departments_for_school,
)

User = get_user_model()


class ClearanceTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Clearance School", code="CLR001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@clr001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.admin.first_name = "Amina"
        self.admin.last_name = "Otieno"
        self.admin.save()

        self.cat = GradeCategory.objects.create(name="Senior", code="SS")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Form 4", sequence=12, category=self.cat,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East",
        )

        # Subjects + seed departments so subject->department links exist.
        self.math = Subject.objects.create(school=self.school, name="Mathematics")
        self.english = Subject.objects.create(school=self.school, name="English")
        self.agriculture = Subject.objects.create(school=self.school, name="Agriculture")
        seed_clearance_departments_for_school(self.school)

        self.dept_math = Department.objects.get(school=self.school, code="MATH")
        self.dept_farm = Department.objects.get(school=self.school, code="FARM")

        # Subject teacher for Mathematics on this stream.
        self.math_teacher_user = User.objects.create_user(
            username="teacher@clr001", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.math_teacher = TeacherProfile.objects.create(
            school=self.school, user=self.math_teacher_user,
            first_name="Baraka", last_name="Mwangi",
        )
        SubjectAssignment.objects.create(
            school=self.school, teacher=self.math_teacher,
            subject=self.math, stream=self.stream,
        )

        # Student enrolled in Mathematics + Agriculture via stream assignments.
        self.student = Student.objects.create(
            school=self.school, first_name="Jane", last_name="Wanjiku",
            admission_number="ADM100", grade=self.grade, stream=self.stream,
        )
        SubjectAssignment.objects.create(
            school=self.school, teacher=self.math_teacher,
            subject=self.agriculture, stream=self.stream,
        )
        self.student_plain = Student.objects.create(
            school=self.school, first_name="Peter", last_name="Kamau",
            admission_number="ADM101", grade=self.grade, stream=self.stream,
        )

    def login_admin(self):
        self.client.login(username="admin@clr001", password="password")

    def initiate(self, student, **extra):
        data = {
            'student_ids': [str(student.id)],
            'reason': 'GRADUATING',
            'academic_year': '2026',
            'term': 'Term 3',
            'roles': ['BOARDING', 'KITCHEN', 'GAMES'],
            'farm_mode': 'auto',
        }
        data.update(extra)
        return self.client.post(reverse('portal:clearance_initiate'), data)


class SeedDepartmentsTests(ClearanceTestBase):
    def test_seeds_standard_departments_idempotently(self):
        other = School.objects.create(
            name="Other", code="OTH01", approval_status='APPROVED',
        )
        created, _ = seed_clearance_departments_for_school(other)
        self.assertEqual(Department.objects.filter(school=other).count(), 11)
        self.assertEqual(created, 11)

        # Re-run — no duplicates, no extra links
        created2, _ = seed_clearance_departments_for_school(other)
        self.assertEqual(created2, 0)
        self.assertEqual(Department.objects.filter(school=other).count(), 11)

    def test_subject_auto_linking(self):
        self.assertIn(self.math, self.dept_math.subjects.all())
        self.assertIn(self.agriculture, self.dept_farm.subjects.all())


class InitiationTests(ClearanceTestBase):
    def test_initiate_generates_checkpoints(self):
        self.login_admin()
        resp = self.initiate(self.student)
        self.assertEqual(resp.status_code, 302)

        session = ClearanceSession.objects.get(student=self.student)
        roles = set(session.role_items.values_list('role', flat=True))
        self.assertIn(RoleClearance.Role.CLASS_TEACHER, roles)
        self.assertIn(RoleClearance.Role.LIBRARIAN, roles)
        self.assertIn(RoleClearance.Role.FINANCE, roles)
        self.assertIn(RoleClearance.Role.BOARDING, roles)
        # Student takes Agriculture -> Farm checkpoint auto-attached
        self.assertIn(RoleClearance.Role.FARM, roles)
        # Mathematics subject -> Mathematics department item
        self.assertTrue(
            session.departmental_items.filter(department=self.dept_math).exists()
        )

    def test_farm_skipped_for_non_agriculture_student(self):
        # Peter takes no agriculture — remove his enrollment source? He shares
        # the stream, so the farm subject link comes via stream assignments.
        # Use a different grade/stream without agriculture.
        grade2 = GradeDefinition.objects.create(
            school=self.school, name="Grade 6", sequence=6, category=self.cat,
        )
        stream2 = StreamDefinition.objects.create(school=self.school, grade=grade2, name="W")
        student2 = Student.objects.create(
            school=self.school, first_name="No", last_name="Agri",
            admission_number="ADM200", grade=grade2, stream=stream2,
        )
        SubjectAssignment.objects.create(
            school=self.school, teacher=self.math_teacher,
            subject=self.math, stream=stream2,
        )
        self.login_admin()
        self.initiate(student2)
        session = ClearanceSession.objects.get(student=student2)
        roles = set(session.role_items.values_list('role', flat=True))
        self.assertNotIn(RoleClearance.Role.FARM, roles)

    def test_duplicate_active_session_skipped(self):
        self.login_admin()
        self.initiate(self.student)
        self.initiate(self.student)
        self.assertEqual(
            ClearanceSession.objects.filter(student=self.student).count(), 1
        )

    def test_initiate_requires_admin(self):
        self.client.login(username="teacher@clr001", password="password")
        resp = self.initiate(self.student)
        # teacher gets bounced to dashboard
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(ClearanceSession.objects.filter(student=self.student).exists())


class AutoCheckTests(ClearanceTestBase):
    def test_finance_auto_flag_and_clear(self):
        cat = FeeCategory.objects.create(school=self.school, name="Tuition")
        fs = FeeStructure.objects.create(
            school=self.school, category=cat, grade=self.grade,
            amount=Decimal('5000'), term='Term 3 2026',
        )
        StudentFee.objects.create(
            school=self.school, student=self.student_plain,
            fee_structure=fs, amount_due=Decimal('5000'), amount_paid=Decimal('0'),
        )
        self.login_admin()
        self.initiate(self.student_plain)

        fin = RoleClearance.objects.get(
            session__student=self.student_plain, role=RoleClearance.Role.FINANCE
        )
        self.assertEqual(fin.status, RoleClearance.Status.FLAGGED)
        self.assertIn('5,000', fin.remarks)

        # Student with no fees -> auto-cleared
        self.initiate(self.student)
        fin2 = RoleClearance.objects.get(
            session__student=self.student, role=RoleClearance.Role.FINANCE
        )
        self.assertEqual(fin2.status, RoleClearance.Status.CLEARED)

    def test_library_auto_flag(self):
        bcat = BookCategory.objects.create(school=self.school, name="Textbooks")
        book = Book.objects.create(
            school=self.school, title="Kiswahili Mufti", author="X", category=bcat,
        )
        Borrowing.objects.create(
            school=self.school, book=book, student=self.student,
            due_date='2026-01-01',
        )
        self.login_admin()
        self.initiate(self.student)
        lib = RoleClearance.objects.get(
            session__student=self.student, role=RoleClearance.Role.LIBRARIAN
        )
        self.assertEqual(lib.status, RoleClearance.Status.FLAGGED)
        self.assertIn('Kiswahili Mufti', lib.remarks)


class WorkflowTests(ClearanceTestBase):
    def _open_session(self, student=None):
        self.login_admin()
        self.initiate(student or self.student)
        self.client.logout()
        return ClearanceSession.objects.get(student=student or self.student)

    def test_session_approves_only_when_all_cleared(self):
        session = self._open_session()
        self.assertNotEqual(session.status, ClearanceSession.Status.APPROVED)

        items = session.all_items()
        self.assertTrue(items)
        # Clear all but the last
        self.login_admin()
        for item in items[:-1]:
            self.client.post(
                reverse('portal:clearance_update_item',
                        args=['dept' if isinstance(item, DepartmentalClearance) else 'role', item.pk]),
                {'action': 'clear'},
            )
        session.refresh_from_db()
        self.assertEqual(session.status, ClearanceSession.Status.IN_PROGRESS)

        last = items[-1]
        self.client.post(
            reverse('portal:clearance_update_item',
                    args=['dept' if isinstance(last, DepartmentalClearance) else 'role', last.pk]),
            {'action': 'clear'},
        )
        session.refresh_from_db()
        self.assertEqual(session.status, ClearanceSession.Status.APPROVED)
        self.assertIsNotNone(session.completed_at)

    def test_flag_requires_remark(self):
        session = self._open_session()
        item = session.role_items.get(role=RoleClearance.Role.GAMES)
        self.login_admin()
        self.client.post(
            reverse('portal:clearance_update_item', args=['role', item.pk]),
            {'action': 'flag', 'remarks': ''},
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RoleClearance.Status.PENDING)

        self.client.post(
            reverse('portal:clearance_update_item', args=['role', item.pk]),
            {'action': 'flag', 'remarks': 'Missing football'},
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RoleClearance.Status.FLAGGED)

    def test_audit_log_records_ip_and_user(self):
        session = self._open_session()
        item = session.role_items.get(role=RoleClearance.Role.GAMES)
        self.login_admin()
        self.client.post(
            reverse('portal:clearance_update_item', args=['role', item.pk]),
            {'action': 'clear'},
        )
        log = ClearanceAuditLog.objects.filter(session=session, action__icontains='cleared').last()
        self.assertIsNotNone(log)
        self.assertEqual(log.user, self.admin)
        self.assertIsNotNone(log.ip_address)

    def test_override_requires_reason(self):
        session = self._open_session()
        item = session.role_items.get(role=RoleClearance.Role.GAMES)

        # Teacher clears it first — make math teacher the Games dept head so he can act.
        games_dept = Department.objects.get(school=self.school, code='GAMES')
        games_dept.head_of_department = self.math_teacher
        games_dept.save()
        self.client.login(username="teacher@clr001", password="password")
        self.client.post(
            reverse('portal:clearance_update_item', args=['role', item.pk]),
            {'action': 'flag', 'remarks': 'Missing bib'},
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RoleClearance.Status.FLAGGED)

        # Admin override without reason -> refused
        self.login_admin()
        self.client.post(
            reverse('portal:clearance_update_item', args=['role', item.pk]),
            {'action': 'clear'},
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RoleClearance.Status.FLAGGED)

        # With reason -> applied + audited
        self.client.post(
            reverse('portal:clearance_update_item', args=['role', item.pk]),
            {'action': 'clear', 'override_reason': 'Bib recovered and paid for'},
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RoleClearance.Status.CLEARED)
        self.assertTrue(
            ClearanceAuditLog.objects.filter(
                session=session, action__icontains='override'
            ).exists()
        )

    def test_subject_teacher_scoped_to_own_department(self):
        session = self._open_session()
        math_item = session.departmental_items.get(department=self.dept_math)
        lang_dept = Department.objects.get(school=self.school, code='LANG')

        # Attach Languages manually and try to clear as the math teacher
        lang_item = DepartmentalClearance.objects.create(
            school=self.school, session=session, department=lang_dept
        )
        self.client.login(username="teacher@clr001", password="password")

        # Math teacher CAN clear the Mathematics dept item
        resp = self.client.post(
            reverse('portal:clearance_update_item', args=['dept', math_item.pk]),
            {'action': 'clear'},
        )
        math_item.refresh_from_db()
        self.assertEqual(math_item.status, DepartmentalClearance.Status.CLEARED)

        # ...but NOT the Languages item (doesn't teach English etc.)
        self.client.post(
            reverse('portal:clearance_update_item', args=['dept', lang_item.pk]),
            {'action': 'clear'},
        )
        lang_item.refresh_from_db()
        self.assertEqual(lang_item.status, DepartmentalClearance.Status.PENDING)

    def test_support_staff_role_scoping(self):
        session = self._open_session()
        lib_item = session.role_items.get(role=RoleClearance.Role.LIBRARIAN)
        kit_item = session.role_items.get(role=RoleClearance.Role.KITCHEN)

        staff_user = User.objects.create_user(
            username="librarian@clr001", password="password",
            role=User.Role.SUPPORT_STAFF, school=self.school,
        )
        SupportStaffProfile.objects.create(
            school=self.school, user=staff_user,
            full_name="Lydia Librarian", role="Librarian",
            phone_number="0700000000",
        )
        self.client.login(username="librarian@clr001", password="password")

        # Can clear library, not kitchen
        self.client.post(
            reverse('portal:clearance_update_item', args=['role', lib_item.pk]),
            {'action': 'clear', 'remarks': 'All books returned'},
        )
        lib_item.refresh_from_db()
        self.assertEqual(lib_item.status, RoleClearance.Status.CLEARED)

        self.client.post(
            reverse('portal:clearance_update_item', args=['role', kit_item.pk]),
            {'action': 'clear'},
        )
        kit_item.refresh_from_db()
        self.assertEqual(kit_item.status, RoleClearance.Status.PENDING)

    def test_soft_delete_guard(self):
        # student_plain has no finance flag -> deletable
        session = self._open_session(student=self.student_plain)
        self.login_admin()
        self.client.post(reverse('portal:clearance_session_delete', args=[session.pk]))
        session.refresh_from_db()
        self.assertTrue(session.is_deleted)

        # Flag the finance item -> deletion blocked
        session2 = self._open_session()
        fin = session2.role_items.get(role=RoleClearance.Role.FINANCE)
        fin.status = RoleClearance.Status.FLAGGED
        fin.remarks = 'Balance due'
        fin.save()
        self.login_admin()
        self.client.post(reverse('portal:clearance_session_delete', args=[session2.pk]))
        session2.refresh_from_db()
        self.assertFalse(session2.is_deleted)

    def test_notification_on_flag_and_complete(self):
        session = self._open_session()
        other_admin = User.objects.create_user(
            username="admin2@clr001", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        item = session.role_items.get(role=RoleClearance.Role.GAMES)
        self.login_admin()
        self.client.post(
            reverse('portal:clearance_update_item', args=['role', item.pk]),
            {'action': 'flag', 'remarks': 'Lost jersey'},
        )
        self.assertTrue(
            Notification.objects.filter(
                school=self.school, title__icontains='flag'
            ).exists()
        )

    def test_print_and_export_views(self):
        session = self._open_session()
        self.login_admin()
        resp = self.client.get(reverse('portal:clearance_print', args=[session.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Student Clearance Certificate')
        self.assertContains(resp, 'Jane Wanjiku')

        resp = self.client.get(reverse('portal:clearance_export'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

    def test_print_list_view(self):
        session = self._open_session()
        self.login_admin()

        resp = self.client.get(reverse('portal:clearance_print_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Student Clearance Register')
        self.assertContains(resp, 'Jane Wanjiku')
        self.assertContains(resp, 'Clearance School')

        # Status filter: a fresh session is not APPROVED — excluded from that list.
        resp = self.client.get(reverse('portal:clearance_print_list') + '?status=APPROVED')
        self.assertNotContains(resp, 'Jane Wanjiku')
        resp = self.client.get(
            reverse('portal:clearance_print_list') + f'?status={session.status}'
        )
        self.assertContains(resp, 'Jane Wanjiku')

        # Once fully cleared the session appears on the approved list.
        session.status = ClearanceSession.Status.APPROVED
        session.save()
        resp = self.client.get(reverse('portal:clearance_print_list') + '?status=APPROVED')
        self.assertContains(resp, 'Jane Wanjiku')

    def test_clearance_pdf_register(self):
        session = self._open_session()
        self.login_admin()

        resp = self.client.get(reverse('portal:clearance_pdf'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertTrue(resp.content.startswith(b'%PDF'))

        for status in ['APPROVED', 'IN_PROGRESS', 'PENDING', 'NOT_CLEARED', 'REJECTED']:
            resp = self.client.get(
                reverse('portal:clearance_pdf') + f'?status={status}'
            )
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.content.startswith(b'%PDF'))

        # grade + reason filters combine cleanly
        resp = self.client.get(
            reverse('portal:clearance_pdf')
            + f'?grade={self.grade.pk}&reason=GRADUATING'
        )
        self.assertEqual(resp.status_code, 200)

    def test_print_form_auto_places_signatures(self):
        session = self._open_session()
        self.login_admin()

        self.math_teacher.signature = 'signatures/math.png'
        self.math_teacher.save()
        item = session.role_items.get(role=RoleClearance.Role.CLASS_TEACHER)
        item.status = item.Status.CLEARED
        item.cleared_by = self.math_teacher_user
        item.cleared_by_name = "Baraka Mwangi"
        item.save()

        resp = self.client.get(reverse('portal:clearance_print', args=[session.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'signatures/math.png')
        self.assertContains(resp, 'Baraka Mwangi')

    def test_print_form_prefills_assigned_class_teacher(self):
        # Baraka is assigned to Jane's stream — the certificate prefills his
        # name and signature even before the checkpoint is signed.
        self.math_teacher.assigned_stream = self.stream
        self.math_teacher.signature = 'signatures/math.png'
        self.math_teacher.save()

        session = self._open_session()
        self.login_admin()
        resp = self.client.get(reverse('portal:clearance_print', args=[session.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'signatures/math.png')
        self.assertContains(resp, 'Baraka Mwangi')

    def test_status_views(self):
        session = self._open_session()
        self.login_admin()
        self.assertEqual(
            self.client.get(reverse('portal:clearance_dashboard')).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse('portal:clearance_initiate')).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse('portal:clearance_session_detail', args=[session.pk])).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse('portal:clearance_departments')).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse('portal:student_clearance_status', args=[self.student.pk])).status_code, 200
        )

        # Teacher sees worklist
        self.client.login(username="teacher@clr001", password="password")
        resp = self.client.get(reverse('portal:clearance_worklist'))
        self.assertEqual(resp.status_code, 200)
