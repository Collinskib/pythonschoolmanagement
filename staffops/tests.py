"""Permission matrix, tenant isolation and workflow tests for staffops."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.models import (
    GradeCategory, GradeDefinition, Newsletter, Notification, OpsRole,
    School, SchoolBranding, StreamDefinition, Student, SupportStaffProfile,
    User,
)
from .models import (
    InventoryDepartment, InventoryItem, InventoryTransaction, LeaveOutSheet,
    StudentMovement, Visitor, ShortageRequest,
)
from .permissions import has_ops_role, ops_role


def make_school(code):
    return School.objects.create(
        name=f"School {code}", code=code,
        approval_status=School.ApprovalStatus.APPROVED)


def make_staff(school, username, ops='', name="Staff Member"):
    user = User.objects.create_user(
        username=username, password="password",
        role=User.Role.SUPPORT_STAFF, school=school)
    profile = SupportStaffProfile.objects.create(
        school=school, user=user, full_name=name,
        role="Support", ops_role=ops)
    return profile


class StaffOpsBase(TestCase):
    def setUp(self):
        self.school = make_school("OPSA1")
        self.other = make_school("OPSB1")
        self.admin = User.objects.create_user(
            username="admin@opsa1", password="password",
            role=User.Role.ADMIN, school=self.school)

        self.cat = GradeCategory.objects.create(name="Primary", code="PP")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 6", sequence=6, category=self.cat)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="Blue")
        self.student = Student.objects.create(
            school=self.school, first_name="Asha", last_name="Mola",
            admission_number="OPS001", grade=self.grade, stream=self.stream)
        self.other_student = Student.objects.create(
            school=self.other, first_name="Brian", last_name="Otis",
            admission_number="OTH001")

        self.secretary = make_staff(self.school, "sec@opsa1", OpsRole.SECRETARY)
        self.bursar = make_staff(self.school, "bur@opsa1", OpsRole.BURSAR)
        self.watchman = make_staff(self.school, "watch@opsa1", OpsRole.WATCHMAN)
        self.keeper = make_staff(self.school, "keep@opsa1", OpsRole.STOREKEEPER)
        self.librarian = make_staff(self.school, "lib@opsa1", OpsRole.LIBRARIAN)
        self.cook = make_staff(self.school, "cook@opsa1", OpsRole.COOK)
        self.plain = make_staff(self.school, "plain@opsa1", "")
        # a second storekeeper — low-stock alerts skip the acting user
        self.keeper2 = make_staff(self.school, "keep2@opsa1", OpsRole.STOREKEEPER)

    def login(self, username):
        self.client.login(username=username, password="password")

    def assert_denied(self, response, msg=''):
        """ops_required denies via redirect with an error message."""
        self.assertEqual(response.status_code, 302, msg)


# ----------------------------------------------------------------------
# Permission matrix
# ----------------------------------------------------------------------
class PermissionMatrixTests(StaffOpsBase):
    URLS = {
        'finance': 'portal:finance_dashboard',
        'record_payment': 'portal:record_payment',
        'library': 'portal:library_dashboard',
        'leaveout': 'staffops:leaveout_list',
        'gate': 'staffops:gate_visitors',
        'movement': 'staffops:gate_movement',
        'inventory': 'staffops:inv_receive',
        'issue': 'staffops:inv_issue',
        'shortage_queue': 'staffops:shortage_queue',
        'kitchen_new': 'staffops:kitchen_new',
        'newsletter_create': 'portal:newsletter_create',
        'admin_dash': 'staffops:admin_dashboard',
    }

    def _get(self, name):
        return self.client.get(reverse(self.URLS[name]))

    def test_secretary_cannot_access_finance(self):
        self.login("sec@opsa1")
        self.assert_denied(self._get('finance'))
        self.assert_denied(self._get('record_payment'))

    def test_secretary_can_edit_newsletters_but_not_inventory(self):
        self.login("sec@opsa1")
        self.assertEqual(self._get('newsletter_create').status_code, 200)
        self.assertEqual(self._get('leaveout').status_code, 200)
        self.assert_denied(self._get('inventory'))
        self.assert_denied(self._get('issue'))
        self.assert_denied(self._get('shortage_queue'))

    def test_bursar_has_finance_access(self):
        self.login("bur@opsa1")
        resp = self._get('finance')
        self.assertEqual(resp.status_code, 200)
        self.assert_denied(self._get('library'))
        self.assert_denied(self._get('inventory'))

    def test_watchman_cannot_edit_students_or_finance(self):
        self.login("watch@opsa1")
        self.assertEqual(self._get('gate').status_code, 200)
        self.assertEqual(self._get('movement').status_code, 200)
        self.assert_denied(self._get('finance'))
        self.assert_denied(
            self.client.get(reverse('portal:edit_student', args=[self.student.pk])))

    def test_storekeeper_cannot_access_finance(self):
        self.login("keep@opsa1")
        self.assertEqual(self._get('inventory').status_code, 200)
        self.assert_denied(self._get('finance'))
        self.assert_denied(self._get('library'))
        self.assert_denied(self._get('kitchen_new'))

    def test_librarian_access_is_scoped(self):
        self.login("lib@opsa1")
        self.assertEqual(self._get('library').status_code, 200)
        self.assert_denied(self._get('finance'))
        self.assert_denied(self._get('inventory'))
        self.assert_denied(self._get('admin_dash'))

    def test_cook_can_only_report_shortages(self):
        self.login("cook@opsa1")
        self.assertEqual(self._get('kitchen_new').status_code, 200)
        # read-only catalogue is allowed, mutations are not
        self.assertEqual(self.client.get(reverse('staffops:inv_items')).status_code, 200)
        for name in ('inventory', 'issue', 'shortage_queue', 'finance', 'library', 'leaveout', 'gate'):
            self.assert_denied(self._get(name), name)

    def test_unassigned_staff_have_no_ops_access(self):
        self.login("plain@opsa1")
        for name in self.URLS.values():
            if name in ('portal:newsletter_create',):
                continue
            self.assert_denied(self.client.get(reverse(name)), name)

    def test_admin_passes_every_ops_gate(self):
        self.login("admin@opsa1")
        for name in ('leaveout', 'gate', 'inventory', 'shortage_queue', 'kitchen_new'):
            self.assertEqual(self._get(name).status_code, 200, name)


# ----------------------------------------------------------------------
# Tenant isolation
# ----------------------------------------------------------------------
class TenantIsolationTests(StaffOpsBase):
    def test_student_search_is_school_scoped(self):
        self.login("watch@opsa1")
        resp = self.client.get(reverse('staffops:student_search') + "?q=")
        names = [s['admission_number'] for s in resp.json()['students']]
        self.assertIn("OPS001", names)
        self.assertNotIn("OTH001", names)

    def test_leaveout_detail_404s_across_schools(self):
        sheet = LeaveOutSheet.objects.create(
            school=self.other, student=self.other_student, reason="x",
            departure_at=timezone.now(), collected_by="Mum", authorized_by="HM")
        self.login("sec@opsa1")
        resp = self.client.get(reverse('staffops:leaveout_detail', args=[sheet.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_inventory_is_school_scoped(self):
        InventoryItem.objects.create(school=self.other, name="Foreign Rice", quantity=10)
        InventoryItem.objects.create(school=self.school, name="Local Beans", quantity=5)
        self.login("keep@opsa1")
        resp = self.client.get(reverse('staffops:inv_items'))
        self.assertContains(resp, "Local Beans")
        self.assertNotContains(resp, "Foreign Rice")

    def test_storekeeper_cannot_touch_other_school_item(self):
        item = InventoryItem.objects.create(school=self.other, name="X", quantity=10)
        self.login("keep@opsa1")
        resp = self.client.post(reverse('staffops:inv_receive'),
                                {'item_id': item.pk, 'quantity': 5})
        self.assertEqual(resp.status_code, 404)
        item.refresh_from_db()
        self.assertEqual(item.quantity, 10)


# ----------------------------------------------------------------------
# Workflows
# ----------------------------------------------------------------------
class LeaveOutWorkflowTests(StaffOpsBase):
    def _create_sheet(self, approve=False):
        self.login("sec@opsa1")
        # datetime-local inputs are interpreted in the school timezone —
        # post wall-clock local time, same as a real browser.
        resp = self.client.post(reverse('staffops:leaveout_new'), {
            'student_id': self.student.pk,
            'reason': 'Medical appointment',
            'departure_at': (timezone.localtime() - timedelta(minutes=10)).strftime('%Y-%m-%dT%H:%M'),
            'expected_return_at': (timezone.localtime() + timedelta(hours=3)).strftime('%Y-%m-%dT%H:%M'),
            'collected_by': 'Jane Mola (mother)',
            'authorized_by': 'Deputy Principal',
            'action': 'approve' if approve else 'draft',
        })
        self.assertEqual(resp.status_code, 302)
        return LeaveOutSheet.objects.get(student=self.student)

    def test_new_sheet_rejects_blank_student_id(self):
        """A submitted-but-unpicked student (empty hidden input) must not 500."""
        self.login("sec@opsa1")
        resp = self.client.post(reverse('staffops:leaveout_new'), {
            'student_id': '',
            'reason': 'Medical appointment',
            'departure_at': timezone.localtime().strftime('%Y-%m-%dT%H:%M'),
            'collected_by': 'Jane Mola',
            'authorized_by': 'Deputy Principal',
            'action': 'draft',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(LeaveOutSheet.objects.count(), 0)

    def test_new_sheet_rejects_malformed_student_id(self):
        self.login("sec@opsa1")
        resp = self.client.post(reverse('staffops:leaveout_new'), {
            'student_id': 'not-a-number',
            'reason': 'Medical appointment',
            'departure_at': timezone.localtime().strftime('%Y-%m-%dT%H:%M'),
            'collected_by': 'Jane Mola',
            'authorized_by': 'Deputy Principal',
            'action': 'draft',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(LeaveOutSheet.objects.count(), 0)

    def test_sheet_gets_unique_reference(self):
        s1 = self._create_sheet()
        self.assertTrue(s1.reference.startswith("LOS-"))
        s2 = LeaveOutSheet.objects.create(
            school=self.school, student=self.student, reason="x",
            departure_at=timezone.now(), collected_by="y", authorized_by="z")
        self.assertNotEqual(s1.reference, s2.reference)

    def test_approval_then_gate_release_then_return(self):
        sheet = self._create_sheet(approve=True)
        self.assertEqual(sheet.status, LeaveOutSheet.Status.APPROVED)

        # watchman records the exit — sheet is picked up automatically
        self.login("watch@opsa1")
        resp = self.client.post(reverse('staffops:gate_movement'), {
            'student_id': self.student.pk, 'direction': 'OUT', 'remarks': ''})
        self.assertEqual(resp.status_code, 302)
        mv = StudentMovement.objects.get(student=self.student, direction='OUT')
        self.assertEqual(mv.leave_out_id, sheet.pk)
        self.assertFalse(mv.no_authorization_override)
        sheet.refresh_from_db()
        self.assertEqual(sheet.status, LeaveOutSheet.Status.RELEASED)

        # student comes back — sheet closes
        self.client.post(reverse('staffops:gate_movement'), {
            'student_id': self.student.pk, 'direction': 'IN', 'remarks': ''})
        sheet.refresh_from_db()
        self.assertEqual(sheet.status, LeaveOutSheet.Status.RETURNED)

    def test_unapproved_exit_requires_override_and_notifies(self):
        self.login("watch@opsa1")
        # first attempt — warned, no record written
        resp = self.client.post(reverse('staffops:gate_movement'), {
            'student_id': self.student.pk, 'direction': 'OUT'})
        self.assertContains(resp, "WITHOUT an approved leave-out")
        self.assertFalse(StudentMovement.objects.exists())

        # confirmed override — record written, secretary + admin notified
        self.client.post(reverse('staffops:gate_movement'), {
            'student_id': self.student.pk, 'direction': 'OUT', 'override': '1'})
        mv = StudentMovement.objects.get(direction='OUT')
        self.assertTrue(mv.no_authorization_override)
        notified = Notification.objects.filter(
            school=self.school, title__icontains="without leave-out")
        recipients = set(notified.values_list('recipient', flat=True))
        self.assertIn(self.secretary.user_id, recipients)
        self.assertIn(self.admin.pk, recipients)

    def test_duplicate_movement_within_window_ignored(self):
        self.login("watch@opsa1")
        for _ in range(2):
            self.client.post(reverse('staffops:gate_movement'), {
                'student_id': self.student.pk, 'direction': 'IN'})
        self.assertEqual(StudentMovement.objects.filter(direction='IN').count(), 1)


class InventoryWorkflowTests(StaffOpsBase):
    def setUp(self):
        super().setUp()
        self.item = InventoryItem.objects.create(
            school=self.school, name="Rice", unit='KG',
            quantity=Decimal('20'), min_level=Decimal('15'))

    def test_receive_issue_adjust_ledger(self):
        self.login("keep@opsa1")
        self.client.post(reverse('staffops:inv_receive'),
                         {'item_id': self.item.pk, 'quantity': '10'})
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, Decimal('30'))
        tx = self.item.transactions.get()
        self.assertEqual(tx.kind, 'RECEIVE')
        self.assertEqual(tx.balance_after, Decimal('30'))

        dept = InventoryDepartment.objects.create(school=self.school, name="Kitchen")
        self.client.post(reverse('staffops:inv_issue'), {
            'item_id': self.item.pk, 'quantity': '5',
            'department_id': dept.pk, 'requested_by': 'Head Cook'})
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, Decimal('25'))

    def test_cannot_issue_more_than_stock(self):
        self.login("keep@opsa1")
        dept = InventoryDepartment.objects.create(school=self.school, name="Kitchen")
        self.client.post(reverse('staffops:inv_issue'), {
            'item_id': self.item.pk, 'quantity': '999',
            'department_id': dept.pk, 'requested_by': 'x'})
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, Decimal('20'))
        self.assertFalse(InventoryTransaction.objects.exists())

    def test_adjustment_requires_reason(self):
        self.login("keep@opsa1")
        self.client.post(reverse('staffops:inv_adjust'), {
            'item_id': self.item.pk, 'quantity': '-3', 'reason': ''})
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, Decimal('20'))
        self.client.post(reverse('staffops:inv_adjust'), {
            'item_id': self.item.pk, 'quantity': '-3', 'reason': 'damaged'})
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, Decimal('17'))

    def test_low_stock_notifies_storekeeper(self):
        dept = InventoryDepartment.objects.create(school=self.school, name="Kitchen")
        self.login("keep@opsa1")
        self.client.post(reverse('staffops:inv_issue'), {
            'item_id': self.item.pk, 'quantity': '10',
            'department_id': dept.pk, 'requested_by': 'x'})
        self.assertTrue(Notification.objects.filter(
            school=self.school, title__icontains="Low stock",
            recipient=self.keeper2.user).exists())


class ShortageWorkflowTests(StaffOpsBase):
    def setUp(self):
        super().setUp()
        self.item = InventoryItem.objects.create(
            school=self.school, name="Cooking Oil", unit='L', quantity=Decimal('30'))

    def test_full_fulfilment_cycle(self):
        # cook reports
        self.login("cook@opsa1")
        self.client.post(reverse('staffops:kitchen_new'), {
            'item_id': self.item.pk, 'kitchen_quantity': '2',
            'quantity_requested': '20', 'reason': 'Running out',
            'urgency': 'HIGH'})
        req = ShortageRequest.objects.get()
        self.assertEqual(req.status, 'PENDING')
        # storekeeper notified
        self.assertTrue(Notification.objects.filter(
            school=self.school, recipient=self.keeper.user,
            title__icontains="Kitchen shortage").exists())

        # storekeeper issues the stock
        self.login("keep@opsa1")
        self.client.post(reverse('staffops:shortage_review', args=[req.pk]), {
            'action': 'issue', 'issue_quantity': '20', 'remarks': 'Issued'})
        req.refresh_from_db()
        self.assertEqual(req.status, 'FULFILLED')
        self.assertEqual(req.issued_quantity, Decimal('20'))
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, Decimal('10'))
        # cook notified of fulfilment
        self.assertTrue(Notification.objects.filter(
            school=self.school, recipient=self.cook.user,
            title__icontains="fulfilled").exists())

    def test_partial_fulfilment_then_reject(self):
        self.login("cook@opsa1")
        self.client.post(reverse('staffops:kitchen_new'), {
            'item_id': self.item.pk, 'quantity_requested': '20',
            'reason': 'x', 'urgency': 'NORMAL'})
        req = ShortageRequest.objects.get()
        self.login("keep@opsa1")
        self.client.post(reverse('staffops:shortage_review', args=[req.pk]), {
            'action': 'issue', 'issue_quantity': '5'})
        req.refresh_from_db()
        self.assertEqual(req.status, 'PARTIAL')
        self.assertEqual(req.issued_quantity, Decimal('5'))

    def test_cook_cannot_bypass_to_stock_ledger(self):
        self.login("cook@opsa1")
        resp = self.client.post(reverse('staffops:inv_issue'), {
            'item_id': self.item.pk, 'quantity': '5',
            'department_id': 1, 'requested_by': 'me'})
        self.assert_denied(resp)
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, Decimal('30'))


class RoleAssignmentTests(StaffOpsBase):
    def test_only_one_secretary_per_school(self):
        other = make_staff(self.school, "sec2@opsa1", "")
        self.login("admin@opsa1")
        resp = self.client.post(
            reverse('portal:edit_support_staff', args=[other.pk]),
            {'full_name': 'Second Sec', 'role': 'x',
             'phone_number': '', 'ops_role': OpsRole.SECRETARY})
        other.refresh_from_db()
        self.assertEqual(other.ops_role, '')  # conflict — assignment rejected

        # free-text roles like a second cook are fine
        cook2 = make_staff(self.school, "cook2@opsa1", "")
        self.client.post(reverse('portal:edit_support_staff', args=[cook2.pk]),
                         {'full_name': 'Cook Two', 'role': 'Cook',
                          'phone_number': '', 'ops_role': OpsRole.COOK})
        cook2.refresh_from_db()
        self.assertEqual(cook2.ops_role, OpsRole.COOK)

    def test_revocation_immediately_removes_capabilities(self):
        self.assertTrue(has_ops_role(self.bursar.user, OpsRole.BURSAR))
        self.login("admin@opsa1")
        self.client.post(reverse('portal:toggle_support_staff_access',
                                 args=[self.bursar.pk]))
        self.bursar.refresh_from_db()
        self.bursar.user.refresh_from_db()
        self.assertTrue(self.bursar.is_revoked)
        self.assertFalse(self.bursar.user.is_active)
        self.assertFalse(has_ops_role(self.bursar.user, OpsRole.BURSAR))
        self.assertEqual(ops_role(self.bursar.user), '')

        # restore brings the role back
        self.client.post(reverse('portal:toggle_support_staff_access',
                                 args=[self.bursar.pk]))
        self.bursar.refresh_from_db()
        self.assertFalse(self.bursar.is_revoked)
        self.assertTrue(has_ops_role(self.bursar.user, OpsRole.BURSAR))


class NewsletterAccessTests(StaffOpsBase):
    def test_secretary_publish_and_draft_visibility(self):
        self.login("sec@opsa1")
        self.client.post(reverse('portal:newsletter_create'), {
            'title': 'Draft Memo', 'content': '<p>hello</p>',
            'target_audience': 'ALL', 'action': 'draft'})
        self.client.post(reverse('portal:newsletter_create'), {
            'title': 'Live Memo', 'content': '<p>world</p>',
            'target_audience': 'ALL', 'action': 'publish'})
        draft = Newsletter.objects.get(title='Draft Memo')
        live = Newsletter.objects.get(title='Live Memo')
        self.assertEqual(draft.status_label, 'DRAFT')
        self.assertEqual(live.status_label, 'PUBLISHED')
        self.assertEqual(live.author, self.secretary.user)

        # a teacher-reader sees only the live one
        teacher = User.objects.create_user(
            username="t@opsa1", password="password",
            role=User.Role.TEACHER, school=self.school)
        self.client.login(username="t@opsa1", password="password")
        resp = self.client.get(reverse('portal:newsletter_list'))
        self.assertContains(resp, 'Live Memo')
        self.assertNotContains(resp, 'Draft Memo')
        self.assert_denied(self.client.get(
            reverse('portal:newsletter_detail', args=[draft.pk])))

    def test_cook_cannot_create_newsletters(self):
        self.login("cook@opsa1")
        self.assert_denied(self.client.get(reverse('portal:newsletter_create')))

    def test_scheduled_newsletter_hidden_until_due(self):
        self.login("sec@opsa1")
        future = (timezone.now() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M')
        self.client.post(reverse('portal:newsletter_create'), {
            'title': 'Future Memo', 'content': '<p>later</p>',
            'target_audience': 'ALL', 'action': 'schedule',
            'scheduled_for': future})
        n = Newsletter.objects.get(title='Future Memo')
        self.assertEqual(n.status_label, 'SCHEDULED')
        self.assertFalse(n.is_live)
        self.assertFalse(Newsletter.live_qs(self.school).filter(pk=n.pk).exists())

    def test_preview_shows_school_logo_watermark(self):
        """FB-2026-00134 — the printable newsletter watermarks the page with
        the school logo when SchoolBranding.logo is set."""
        self.login("sec@opsa1")
        n = Newsletter.objects.create(
            school=self.school, title='Watermark Memo',
            content='<p>body</p>', is_published=True,
            published_at=timezone.now())
        url = reverse('portal:newsletter_preview', args=[n.pk])

        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, '<img class="watermark-logo"')

        SchoolBranding.objects.create(
            school=self.school, logo='logos/test-logo.png')
        resp = self.client.get(url)
        self.assertContains(resp, '<img class="watermark-logo"')
        self.assertContains(resp, 'test-logo.png')


class VisitorRegisterTests(StaffOpsBase):
    def test_checkin_checkout(self):
        self.login("watch@opsa1")
        self.client.post(reverse('staffops:visitor_checkin'), {
            'full_name': 'John Visitor', 'phone': '0700',
            'person_visiting': 'Principal', 'purpose': 'Meeting'})
        v = Visitor.objects.get()
        self.assertTrue(v.is_inside)
        self.client.post(reverse('staffops:visitor_checkout', args=[v.pk]))
        v.refresh_from_db()
        self.assertFalse(v.is_inside)
        # second checkout is a no-op
        self.client.post(reverse('staffops:visitor_checkout', args=[v.pk]))
        self.assertEqual(Visitor.objects.filter(time_out__isnull=False).count(), 1)
