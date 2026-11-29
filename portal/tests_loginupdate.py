"""Regression tests — Login Update blueprint (PIN portals, student portal,
Mwalimu Hub, document verification) and the payroll-approver feedback."""
import uuid

from django.test import TestCase
from django.urls import reverse

from payroll.models import LeaveRequest, PayrollApprover
from portal.models import (
    GradeCategory, GradeDefinition, OpsRole, School, StreamDefinition,
    Student, SupportStaffProfile, User,
)
from portal.models_portals import (
    HubMember, HubResource, PortalAccount, VerifyLog, VerifyToken,
)


def make_school(code):
    return School.objects.create(
        name=f"School {code}", code=code,
        approval_status=School.ApprovalStatus.APPROVED)


def make_admin(school, username="admin"):
    return User.objects.create_user(
        username=username, password="password",
        role=User.Role.ADMIN, school=school)


def make_ops_user(school, username, ops):
    user = User.objects.create_user(
        username=username, password="password",
        role=User.Role.SUPPORT_STAFF, school=school)
    SupportStaffProfile.objects.create(
        school=school, user=user, full_name=username, ops_role=ops)
    return user


class Base(TestCase):
    def setUp(self):
        self.school = make_school("LU001")
        self.other = make_school("LU002")
        self.admin = make_admin(self.school)
        self.cat = GradeCategory.objects.create(name="Primary", code="PP")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 6", sequence=6, category=self.cat)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="Blue")
        self.student = Student.objects.create(
            school=self.school, first_name="Asha", last_name="Mola",
            admission_number="LU01", grade=self.grade, stream=self.stream)


class PortalAccountTests(Base):
    def _issue(self, role=OpsRole.BURSAR, username="bursar1", pin="4321"):
        user = make_ops_user(self.school, username, role)
        acct = PortalAccount(school=self.school, user=user, portal_role=role,
                             created_by=self.admin)
        acct.set_pin(pin)
        acct.save()
        return acct

    def test_pin_signin_logs_user_in_and_redirects_to_ops(self):
        self._issue()
        resp = self.client.post(reverse('portal:module_signin', args=['bursar']), {
            'school_code': 'LU001', 'username': 'bursar1', 'pin': '4321'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('staffops:dashboard'))

    def test_wrong_pin_rejected(self):
        self._issue()
        resp = self.client.post(reverse('portal:module_signin', args=['bursar']), {
            'school_code': 'LU001', 'username': 'bursar1', 'pin': '9999'})
        self.assertEqual(resp.status_code, 200)

    def test_wrong_portal_role_rejected(self):
        self._issue(role=OpsRole.BURSAR)
        resp = self.client.post(reverse('portal:module_signin', args=['nurse']), {
            'school_code': 'LU001', 'username': 'bursar1', 'pin': '4321'})
        self.assertEqual(resp.status_code, 200)  # stays on form

    def test_disabled_account_rejected(self):
        acct = self._issue()
        acct.status = PortalAccount.Status.DISABLED
        acct.save()
        resp = self.client.post(reverse('portal:module_signin', args=['bursar']), {
            'school_code': 'LU001', 'username': 'bursar1', 'pin': '4321'})
        self.assertEqual(resp.status_code, 200)

    def test_admin_can_create_toggle_and_reset(self):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('portal:portal_accounts'), {
            'portal_role': OpsRole.NURSE, 'username': 'nurse1', 'pin': '2468'})
        self.assertEqual(resp.status_code, 302)
        acct = PortalAccount.objects.get(school=self.school)
        self.assertTrue(acct.check_pin('2468'))
        self.assertEqual(acct.user.support_staff_profile.ops_role, OpsRole.NURSE)

        resp = self.client.post(
            reverse('portal:portal_account_reset_pin', args=[acct.pk]), {'pin': ''})
        self.assertEqual(resp.status_code, 302)
        acct.refresh_from_db()
        self.assertFalse(acct.check_pin('2468'))

        self.client.post(reverse('portal:portal_account_toggle', args=[acct.pk]))
        acct.refresh_from_db()
        self.assertEqual(acct.status, PortalAccount.Status.DISABLED)

    def test_accounts_page_admin_only(self):
        staff = make_ops_user(self.school, 'staff1', OpsRole.BURSAR)
        self.client.force_login(staff)
        resp = self.client.get(reverse('portal:portal_accounts'))
        self.assertEqual(resp.status_code, 302)


class StudentPortalTests(Base):
    def test_signin_with_exam_pin_and_home(self):
        self.student.set_exam_pin('12345')
        self.student.save()
        resp = self.client.post(reverse('portal:student_signin'), {
            'school_code': 'LU001', 'admission_number': 'LU01', 'pin': '12345'})
        self.assertEqual(resp.status_code, 302)
        resp = self.client.get(reverse('portal:student_home'))
        self.assertContains(resp, 'Asha')
        self.assertContains(resp, 'My Results')

    def test_home_requires_signin(self):
        resp = self.client.get(reverse('portal:student_home'))
        self.assertEqual(resp.status_code, 302)

    def test_home_sets_no_cache_headers(self):
        # Regression: _learner_required must return the response it decorates
        # (add_never_cache_headers returns None — returning it 500'd every
        # learner page).
        self.student.set_exam_pin('12345')
        self.student.save()
        self.client.post(reverse('portal:student_signin'), {
            'school_code': 'LU001', 'admission_number': 'LU01', 'pin': '12345'})
        resp = self.client.get(reverse('portal:student_home'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('no-store', resp['Cache-Control'])
        self.assertIn('no-cache', resp['Cache-Control'])


class HubTests(Base):
    def test_register_approve_pay_flow(self):
        resp = self.client.post(reverse('portal:hub_landing'), {
            'mode': 'register', 'name': 'Jane Public',
            'email': 'jane@public.com', 'pin': '1122'})
        self.assertEqual(resp.status_code, 302)
        member = HubMember.objects.get(email='jane@public.com')
        self.assertEqual(member.status, HubMember.Status.PENDING)
        self.assertFalse(member.has_access)

        # member sees pending state, not resources
        resp = self.client.get(reverse('portal:hub_home'))
        self.assertContains(resp, 'pending approval')

        # superuser approves
        su = User.objects.create_superuser(username='root', password='pw',
                                           email='r@x.com')
        self.client.force_login(su)
        self.client.post(reverse('portal:hub_manage'),
                         {'member_id': member.pk, 'action': 'approve'})
        member.refresh_from_db()
        self.assertEqual(member.status, HubMember.Status.APPROVED)

        # member submits reference, admin marks paid
        self.client.force_login(self.admin)  # session swap; hub session intact
        resp = self.client.post(reverse('portal:hub_landing'), {
            'mode': 'login', 'email': 'jane@public.com', 'pin': '1122'})
        self.client.post(reverse('portal:hub_confirm_payment'),
                         {'reference': 'MPESA-XYZ'})
        self.client.force_login(su)
        self.client.post(reverse('portal:hub_manage'),
                         {'member_id': member.pk, 'action': 'pay'})
        member.refresh_from_db()
        self.assertTrue(member.has_access)
        self.assertEqual(member.amount, 100)

    def test_publish_to_hub_creates_resource(self):
        from assessments.models import AssessmentPaper, Subject
        subj = Subject.objects.create(school=self.school, name='Maths')
        paper = AssessmentPaper.objects.create(
            school=self.school, title='End Term', subject=subj,
            grade=self.grade, status='PUBLISHED')
        self.client.force_login(self.admin)
        self.client.post(reverse('portal:publish_to_hub', args=[paper.pk]))
        self.assertTrue(
            HubResource.objects.filter(school=self.school, assessment=paper).exists())

    def test_publish_requires_published(self):
        from assessments.models import AssessmentPaper, Subject
        subj = Subject.objects.create(school=self.school, name='Sci')
        paper = AssessmentPaper.objects.create(
            school=self.school, title='Draft', subject=subj,
            grade=self.grade, status='DRAFT')
        self.client.force_login(self.admin)
        self.client.post(reverse('portal:publish_to_hub', args=[paper.pk]))
        self.assertFalse(HubResource.objects.filter(assessment=paper).exists())


class VerifyTests(Base):
    def test_authentic_lookup_and_log(self):
        tok = VerifyToken.objects.create(
            school=self.school, doc_type='transcript',
            document_ref='1-2026', label='Asha Mola — Transcript 2026')
        resp = self.client.get(f'/verify/transcript/{tok.token}/')
        self.assertContains(resp, 'AUTHENTIC')
        self.assertContains(resp, 'Asha Mola')
        self.assertTrue(VerifyLog.objects.filter(token=tok, result='AUTHENTIC').exists())

    def test_qr_method_logged(self):
        tok = VerifyToken.objects.create(
            school=self.school, doc_type='progress',
            document_ref='9', label='Test')
        self.client.get(f'/verify/progress/{tok.token}/?m=qr')
        self.assertTrue(VerifyLog.objects.filter(token=tok, method='QR').exists())

    def test_invalid_token(self):
        resp = self.client.get(f'/verify/transcript/{uuid.uuid4()}/')
        self.assertContains(resp, 'INVALID')


class PayrollApproverTests(Base):
    def setUp(self):
        super().setUp()
        self.teacher = User.objects.create_user(
            username='teach1', password='password',
            role=User.Role.TEACHER, school=self.school)
        self.approver = make_ops_user(self.school, 'approver1', OpsRole.SECRETARY)
        PayrollApprover.objects.create(
            school=self.school, user=self.approver, approve_leaves=True)

    def _leave(self):
        return LeaveRequest.objects.create(
            school=self.school, employee=self.teacher,
            start_date='2026-03-02', end_date='2026-03-04',
            reason='Family matter')

    def test_approver_can_decide(self):
        leave = self._leave()
        self.client.force_login(self.approver)
        self.client.post(reverse('payroll:leave_decide', args=[leave.pk]),
                         {'action': 'approve'})
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.APPROVED)
        self.assertEqual(leave.decided_by, self.approver)

    def test_non_approver_cannot_decide(self):
        leave = self._leave()
        self.client.force_login(self.teacher)
        self.client.post(reverse('payroll:leave_decide', args=[leave.pk]),
                         {'action': 'approve'})
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.PENDING)

    def test_approver_sees_all_leaves(self):
        self._leave()
        self.client.force_login(self.approver)
        resp = self.client.get(reverse('payroll:leave_list'))
        self.assertTrue(resp.context['can_decide'])
        self.assertEqual(len(resp.context['leaves']), 1)

    def test_leave_letter_pdf(self):
        leave = self._leave()
        leave.status = LeaveRequest.Status.APPROVED
        leave.save()
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('payroll:leave_letter', args=[leave.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')

    def test_leave_letter_blocked_for_others(self):
        leave = self._leave()
        leave.status = LeaveRequest.Status.APPROVED
        leave.save()
        other = User.objects.create_user(
            username='teach2', password='password',
            role=User.Role.TEACHER, school=self.school)
        self.client.force_login(other)
        resp = self.client.get(reverse('payroll:leave_letter', args=[leave.pk]))
        self.assertEqual(resp.status_code, 302)


class NurseRoleTests(Base):
    def test_nurse_reaches_health_dashboard(self):
        nurse = make_ops_user(self.school, 'nurse1', OpsRole.NURSE)
        self.client.force_login(nurse)
        resp = self.client.get('/health/')
        self.assertEqual(resp.status_code, 200)

    def test_bursar_cannot_reach_health(self):
        bursar = make_ops_user(self.school, 'bur1', OpsRole.BURSAR)
        self.client.force_login(bursar)
        resp = self.client.get('/health/')
        self.assertEqual(resp.status_code, 302)

    def test_farm_manager_student_list_viewonly(self):
        farm = make_ops_user(self.school, 'farm1', OpsRole.FARM_MANAGER)
        self.client.force_login(farm)
        resp = self.client.get(reverse('staffops:student_directory'))
        self.assertContains(resp, 'Asha')


class LoginMenuTests(TestCase):
    def test_login_page_has_six_tabs_and_menu(self):
        resp = self.client.get(reverse('portal:login'))
        self.assertContains(resp, "mode === 'menu'")
        self.assertContains(resp, "mode === 'student'")
        self.assertContains(resp, 'Bursar')
        self.assertContains(resp, 'Verify Assessment Report')
        self.assertContains(resp, 'Election Portal')
        self.assertContains(resp, 'Assessment Portal')
        # Internal screens are not portals — they must not appear in the
        # login menu (FB-2026-00102, FB-2026-00103).
        self.assertNotContains(resp, 'Leave-Out Sheets')
        self.assertNotContains(resp, 'Hub Approvals')
        self.assertEqual(resp.content.count(b'class="tab-btn"'), 6)
