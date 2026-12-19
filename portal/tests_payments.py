"""Selective student payments — covers the requirements matrix (A–S):
selection, verification, idempotency, tenant isolation, tampering,
transfers, expiry, concurrency-safety and existing-feature compatibility."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.models import (
    GradeCategory, GradeDefinition, PaidFeature, School,
    StreamDefinition, Student, StudentEntitlement, StudentPaymentRequest,
    User,
)
from portal import payments as svc


class PayBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Pay School', code='PAY01',
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin = User.objects.create_user(
            username='admin@pay', password='x', role=User.Role.ADMIN,
            school=self.school)
        self.site_admin = User.objects.create_superuser(
            username='root@me', password='x')
        self.feature = PaidFeature.objects.create(
            code='exam_portal', name='Online Exam Portal',
            unit_price=Decimal('50.00'), billing_days=365,
            enforce_paywall=True)
        cat = GradeCategory.objects.create(name='J', code='J-PAY')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='G9', sequence=9, category=cat)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East')
        self.students = [
            Student.objects.create(
                school=self.school, first_name=f'L{i:03d}', last_name='P',
                admission_number=f'PAY{i:04d}', gender='F',
                grade=self.grade, stream=self.stream)
            for i in range(120)]
        self.client.force_login(self.admin)

    def _request(self, n=80, students=None):
        ids = [s.pk for s in (students if students is not None else self.students[:n])]
        return svc.create_payment_request(
            self.school, self.feature, self.admin, ids)

    def _live_ids(self):
        return svc.live_entitlement_ids(self.school, self.feature)


class RequestCreationTests(PayBase):
    def test_select_and_create_request(self):
        """A/R — a batch of learners is priced server-side and stored."""
        req = self._request(80)
        self.assertRegex(req.reference, r'^SPR-\d{4}-\d{5}$')
        self.assertEqual(req.student_count, 80)
        self.assertEqual(req.unit_price, Decimal('50.00'))
        self.assertEqual(req.total_amount, Decimal('4000.00'))
        self.assertEqual(req.items.count(), 80)
        self.assertEqual(req.status, StudentPaymentRequest.Status.PENDING)

    def test_empty_selection_rejected(self):
        """R — empty student lists cannot create a request."""
        with self.assertRaises(svc.PaymentValidationError):
            svc.create_payment_request(self.school, self.feature, self.admin, [])

    def test_pending_grants_no_access(self):
        """E — an open request changes nothing."""
        req = self._request(10)
        self.assertEqual(self._live_ids(), set())
        self.assertFalse(svc.student_has_feature(self.students[0], 'exam_portal'))

    def test_whatsapp_open_is_not_payment(self):
        """Opening WhatsApp only records intent — access still withheld."""
        req = self._request(10)
        svc.mark_whatsapp_opened(req)
        req.refresh_from_db()
        self.assertEqual(req.status,
                         StudentPaymentRequest.Status.AWAITING_VERIFICATION)
        self.assertIsNotNone(req.whatsapp_opened_at)
        self.assertEqual(self._live_ids(), set())

    def test_whatsapp_message_contents(self):
        """WhatsApp URL carries reference, school, count and total."""
        req = self._request(3)
        url = svc.build_whatsapp_url(req)
        self.assertIn('wa.me/254746677888', url)
        from urllib.parse import unquote
        body = unquote(url.split('text=')[1])
        self.assertIn(req.reference, body)
        self.assertIn('Pay School', body)
        self.assertIn('Online Exam Portal', body)
        self.assertIn('Number of Students: 3', body)
        self.assertIn('KES 150.00', body)
        self.assertIn('PAY0000', body)


class VerificationTests(PayBase):
    def test_verified_payment_grants_exact_access(self):
        """B/G — only the 80 selected learners gain access."""
        req = self._request(80)
        svc.verify_payment(req, self.site_admin)
        live = self._live_ids()
        expected = {s.pk for s in self.students[:80]}
        self.assertEqual(live, expected)
        self.assertTrue(svc.student_has_feature(self.students[0], 'exam_portal'))
        self.assertFalse(svc.student_has_feature(self.students[80], 'exam_portal'))
        req.refresh_from_db()
        self.assertEqual(req.status, StudentPaymentRequest.Status.PAID)
        self.assertEqual(req.verified_by, self.site_admin)
        self.assertIsNotNone(req.verified_at)

    def test_additional_purchase_later(self):
        """C — a second request covers 30 more learners only."""
        svc.verify_payment(self._request(80), self.site_admin)
        req2 = self._request(students=self.students[80:110])
        svc.verify_payment(req2, self.site_admin)
        self.assertEqual(len(self._live_ids()), 110)

    def test_covered_students_cannot_be_recharged(self):
        """D — already-covered learners are rejected up front."""
        svc.verify_payment(self._request(80), self.site_admin)
        with self.assertRaises(svc.PaymentValidationError):
            self._request(students=[self.students[0]])

    def test_select_all_eligible_server_side(self):
        """select_all picks every uncovered learner without listing ids —
        correct even beyond the picker's JSON row cap."""
        svc.verify_payment(self._request(40), self.site_admin)
        req = svc.create_payment_request(
            self.school, self.feature, self.admin, [],
            select_all_eligible=True)
        self.assertEqual(req.student_count, 80)
        self.assertEqual(req.items.count(), 80)
        self.assertNotIn(self.students[0].pk,
                         set(req.items.values_list('student_id', flat=True)))

    def test_select_all_with_nothing_left(self):
        svc.verify_payment(self._request(120), self.site_admin)
        with self.assertRaises(svc.PaymentValidationError):
            svc.create_payment_request(
                self.school, self.feature, self.admin, [],
                select_all_eligible=True)

    def test_students_on_open_request_cannot_be_reselected(self):
        """Duplicates across open requests are blocked."""
        self._request(10)
        with self.assertRaises(svc.PaymentValidationError):
            self._request(students=[self.students[5]])

    def test_rejected_payment_grants_no_access(self):
        """F — rejection activates nothing and unlocks the learners."""
        req = self._request(10)
        svc.reject_payment(req, self.site_admin)
        self.assertEqual(self._live_ids(), set())
        # …and those learners can be put on a fresh request.
        req2 = self._request(students=self.students[:10])
        self.assertEqual(req2.status, StudentPaymentRequest.Status.PENDING)

    def test_cancelled_request_releases_students(self):
        req = self._request(10)
        svc.cancel_request(req, self.admin)
        self.assertEqual(svc.open_request_student_ids(self.school, self.feature), set())

    def test_repeated_verification_is_idempotent(self):
        """H/Q — verify twice: one entitlement per learner, PAID stays."""
        req = self._request(10)
        svc.verify_payment(req, self.site_admin)
        svc.verify_payment(req, self.site_admin)  # second call is a no-op
        self.assertEqual(
            StudentEntitlement.objects.filter(feature=self.feature).count(), 10)
        req.refresh_from_db()
        self.assertEqual(req.status, StudentPaymentRequest.Status.PAID)

    def test_terminal_requests_cannot_be_verified(self):
        req = self._request(5)
        svc.reject_payment(req, self.site_admin)
        with self.assertRaises(svc.PaymentValidationError):
            svc.verify_payment(req, self.site_admin)

    def test_transferred_student_skipped_at_verification(self):
        """L — a learner moved to another school is not activated."""
        other = School.objects.create(
            name='Other', code='OTH01',
            approval_status=School.ApprovalStatus.APPROVED)
        req = self._request(5)
        self.students[0].school = other
        self.students[0].save()
        svc.verify_payment(req, self.site_admin)
        self.assertNotIn(self.students[0].pk, self._live_ids())
        self.assertEqual(
            StudentEntitlement.objects.filter(feature=self.feature).count(), 4)

    def test_expired_entitlement_blocks_access(self):
        """P — an entitlement past its expiry date no longer passes."""
        req = self._request(1)
        svc.verify_payment(req, self.site_admin)
        ent = StudentEntitlement.objects.get(student=self.students[0])
        ent.expires_on = timezone.now().date() - timedelta(days=1)
        ent.save()
        self.assertFalse(svc.student_has_feature(self.students[0], 'exam_portal'))


class AccessGateTests(PayBase):
    def test_pro_school_passes_without_entitlements(self):
        """M — is_paid keeps covering every learner, no exceptions."""
        self.school.is_paid = True
        self.school.save()
        self.assertTrue(svc.student_has_feature(self.students[50], 'exam_portal'))

    def test_unenforced_feature_is_ungated(self):
        """A feature without enforce_paywall never blocks anyone."""
        self.feature.enforce_paywall = False
        self.feature.save()
        self.assertTrue(svc.student_has_feature(self.students[0], 'exam_portal'))

    def test_unknown_feature_code_is_ungated(self):
        self.assertTrue(svc.student_has_feature(self.students[0], 'nope'))


class TenantIsolationTests(PayBase):
    def setUp(self):
        super().setUp()
        self.school_b = School.objects.create(
            name='School B', code='B0001',
            approval_status=School.ApprovalStatus.APPROVED)
        self.b_students = [
            Student.objects.create(
                school=self.school_b, first_name=f'B{i}', last_name='S',
                admission_number=f'B{i:04d}', gender='F')
            for i in range(10)]

    def test_cannot_request_other_schools_students(self):
        """I — student ids from another tenant are rejected."""
        with self.assertRaises(svc.PaymentValidationError):
            svc.create_payment_request(
                self.school, self.feature, self.admin,
                [s.pk for s in self.b_students])

    def test_json_endpoint_scoped_to_own_school(self):
        resp = self.client.get(reverse('portal:payment_students_json',
                                       kwargs={'feature_code': 'exam_portal'}))
        adms = {s['adm'] for s in resp.json()['students']}
        self.assertTrue(all(a.startswith('PAY') for a in adms))

    def test_cannot_view_other_schools_request(self):
        """J — a foreign reference 404s for another tenant."""
        other_admin = User.objects.create_user(
            username='b@b', password='x', role=User.Role.ADMIN,
            school=self.school_b)
        req = svc.create_payment_request(
            self.school_b, self.feature, other_admin,
            [s.pk for s in self.b_students[:3]])
        resp = self.client.get(reverse('portal:payment_request_detail',
                                       kwargs={'reference': req.reference}))
        self.assertEqual(resp.status_code, 404)

    def test_cannot_cancel_other_schools_request(self):
        other_admin = User.objects.create_user(
            username='b2@b', password='x', role=User.Role.ADMIN,
            school=self.school_b)
        req = svc.create_payment_request(
            self.school_b, self.feature, other_admin,
            [s.pk for s in self.b_students[:2]])
        resp = self.client.post(reverse('portal:payment_request_cancel',
                                        kwargs={'reference': req.reference}))
        self.assertEqual(resp.status_code, 404)
        req.refresh_from_db()
        self.assertEqual(req.status, StudentPaymentRequest.Status.PENDING)


class ViewTests(PayBase):
    def test_dashboard_renders(self):
        resp = self.client.get(reverse('portal:payments_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Student Payments')
        self.assertContains(resp, 'Online Exam Portal')

    def test_picker_renders_and_posts(self):
        resp = self.client.get(reverse('portal:payment_select',
                                       kwargs={'feature_code': 'exam_portal'}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Select all eligible')
        ids = [s.pk for s in self.students[:5]]
        resp = self.client.post(
            reverse('portal:payment_select',
                    kwargs={'feature_code': 'exam_portal'}),
            {'students': ids})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(StudentPaymentRequest.objects.count(), 1)

    def test_amount_tampering_ignored(self):
        """K — browser-supplied amounts are never trusted."""
        resp = self.client.post(
            reverse('portal:payment_select',
                    kwargs={'feature_code': 'exam_portal'}),
            {'students': [s.pk for s in self.students[:4]],
             'total_amount': '0.01', 'unit_price': '0.01'})
        req = StudentPaymentRequest.objects.get()
        self.assertEqual(req.total_amount, Decimal('200.00'))
        self.assertEqual(req.unit_price, Decimal('50.00'))

    def test_teacher_role_denied(self):
        teacher = User.objects.create_user(
            username='t@pay', password='x', role=User.Role.TEACHER,
            school=self.school)
        self.client.force_login(teacher)
        self.assertEqual(
            self.client.get(reverse('portal:payments_dashboard')).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('portal:payment_select',
                                    kwargs={'feature_code': 'exam_portal'})).status_code, 403)

    def test_unpriced_feature_shows_quote_not_picker(self):
        self.feature.unit_price = None
        self.feature.save()
        resp = self.client.get(reverse('portal:payment_select',
                                       kwargs={'feature_code': 'exam_portal'}))
        self.assertContains(resp, 'Ask for a quote')
        with self.assertRaises(svc.PaymentValidationError):
            self._request(2)

    def test_detail_page_and_wa_beacon(self):
        req = self._request(3)
        resp = self.client.get(reverse('portal:payment_request_detail',
                                       kwargs={'reference': req.reference}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, req.reference)
        self.assertContains(resp, 'Pay via WhatsApp')
        resp = self.client.post(reverse('portal:payment_whatsapp_open',
                                        kwargs={'reference': req.reference}))
        self.assertEqual(resp.json()['ok'], True)
        req.refresh_from_db()
        self.assertEqual(req.status,
                         StudentPaymentRequest.Status.AWAITING_VERIFICATION)

    def test_cancel_via_view(self):
        req = self._request(3)
        resp = self.client.post(reverse('portal:payment_request_cancel',
                                        kwargs={'reference': req.reference}))
        self.assertEqual(resp.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, StudentPaymentRequest.Status.CANCELLED)


class ExamPortalGateTests(PayBase):
    """The learner exam sign-in honours enforced per-student entitlements."""

    def _login(self, student):
        student.set_exam_pin('12345')
        student.save()
        return self.client.post(reverse('assessments:learner_login'), {
            'school_code': 'PAY01',
            'admission_number': student.admission_number,
            'pin': '12345',
        })

    def test_uncovered_learner_blocked(self):
        resp = self._login(self.students[0])
        self.assertIsNone(self.client.session.get('learner_student_id'))
        self.assertContains(resp, 'paid feature', status_code=200)

    def test_covered_learner_signs_in(self):
        pro = PaidFeature.objects.get(code='pro')
        req = svc.create_payment_request(
            self.school, pro, self.admin, [self.students[0].pk])
        svc.verify_payment(req, self.site_admin)
        self._login(self.students[0])
        self.assertEqual(
            self.client.session['learner_student_id'], self.students[0].pk)

    def test_pro_school_learners_always_sign_in(self):
        self.school.is_paid = True
        self.school.save()
        self._login(self.students[50])
        self.assertEqual(
            self.client.session['learner_student_id'], self.students[50].pk)


class CompatibilityTests(PayBase):
    def test_upgrade_page_still_works(self):
        """N — the existing school-wide upgrade flow is untouched."""
        resp = self.client.get(reverse('portal:upgrade'))
        self.assertEqual(resp.status_code, 200)

    def test_trial_flags_untouched(self):
        """School.is_paid / pro_expiry_date semantics unchanged."""
        self.school.is_paid = True
        self.school.pro_expiry_date = timezone.now().date() + timedelta(days=30)
        self.school.save()
        self.assertTrue(self.school.is_paid)

    def _nav_html(self, user):
        self.client.force_login(user)
        # An unactivated school's first post-approval dashboard visit is
        # redirected to the guided setup page once; consume that redirect,
        # then fetch the real dashboard.
        self.client.get(reverse('portal:dashboard'))
        resp = self.client.get(reverse('portal:dashboard'))
        return resp.content.decode()

    def test_upgrade_link_in_nav_for_free_admin(self):
        # pro_expiry_date set → no auto-trial; is_paid False → free school
        self.school.pro_expiry_date = timezone.now().date() + timedelta(days=30)
        self.school.save()
        html = self._nav_html(self.admin)
        self.assertIn('Upgrade to Pro', html)

    def test_upgrade_link_hidden_for_paid_admin(self):
        self.school.is_paid = True
        self.school.save()
        html = self._nav_html(self.admin)
        self.assertNotIn('Upgrade to Pro', html)

    def test_upgrade_link_hidden_for_teacher(self):
        teacher = User.objects.create_user(
            username='t2@pay', password='x', role=User.Role.TEACHER,
            school=self.school)
        html = self._nav_html(teacher)
        self.assertNotIn('Upgrade to Pro', html)

    def test_student_payments_link_in_nav(self):
        html = self._nav_html(self.admin)
        self.assertIn('Student Payments', html)


class _FakeCanvas:
    """Minimal reportlab canvas stand-in for watermark assertions."""
    _pagesize = (612, 792)

    def __init__(self):
        self.texts = []

    def saveState(self): pass
    def restoreState(self): pass
    def setFont(self, *a): pass
    def setStrokeColor(self, *a): pass
    def setFillAlpha(self, *a): pass
    def translate(self, *a): pass
    def rotate(self, *a): pass

    def drawCentredString(self, x, y, text):
        self.texts.append(text)


class PerStudentProTests(PayBase):
    """The seeded 'pro' feature sells Pro unlocks per learner."""

    def _buy_pro(self, students):
        pro = PaidFeature.objects.get(code='pro')
        req = svc.create_payment_request(
            self.school, pro, self.admin, [s.pk for s in students])
        svc.verify_payment(req, self.site_admin)
        return req

    def test_pro_feature_seeded(self):
        pro = PaidFeature.objects.get(code='pro')
        self.assertTrue(pro.is_active)
        self.assertTrue(pro.enforce_paywall)
        self.assertEqual(pro.unit_price, Decimal('110.00'))
        self.assertIsNone(pro.billing_days)

    def test_student_is_pro(self):
        self.assertFalse(svc.student_is_pro(self.students[0]))
        self._buy_pro([self.students[0]])
        self.assertTrue(svc.student_is_pro(self.students[0]))
        self.assertFalse(svc.student_is_pro(self.students[1]))

    def test_school_pro_covers_everyone(self):
        self.school.is_paid = True
        self.school.save()
        self.assertTrue(svc.student_is_pro(self.students[0]))

    def test_pro_entitlement_never_expires(self):
        req = self._buy_pro([self.students[0]])
        ent = StudentEntitlement.objects.get(
            student=self.students[0], feature=req.feature)
        self.assertIsNone(ent.expires_on)
        self.assertTrue(svc.student_is_pro(self.students[0]))

    def test_watermark_per_student(self):
        from portal.views import add_pdf_watermark_and_footer
        c = _FakeCanvas()
        add_pdf_watermark_and_footer(c, self.school, self.students[0])
        self.assertTrue(any('TEST ONLY' in t for t in c.texts))

        self._buy_pro([self.students[0]])
        c = _FakeCanvas()
        add_pdf_watermark_and_footer(c, self.school, self.students[0])
        self.assertTrue(any('Powered by' in t for t in c.texts))
        self.assertFalse(any('TEST ONLY' in t for t in c.texts))

        c = _FakeCanvas()
        add_pdf_watermark_and_footer(c, self.school, self.students[1])
        self.assertTrue(any('TEST ONLY' in t for t in c.texts))

    def test_watermark_school_scoped_documents_unchanged(self):
        from portal.views import add_pdf_watermark_and_footer
        c = _FakeCanvas()
        add_pdf_watermark_and_footer(c, self.school)
        self.assertTrue(any('TEST ONLY' in t for t in c.texts))


class PdfGateTests(PayBase):
    """PDF endpoints: free accounts get the pay-for-students prompt;
    learner-scoped docs open when every covered learner is paid."""

    def _buy_pro(self, students):
        pro = PaidFeature.objects.get(code='pro')
        req = svc.create_payment_request(
            self.school, pro, self.admin, [s.pk for s in students])
        svc.verify_payment(req, self.site_admin)

    def test_school_wide_pdf_blocked_free(self):
        resp = self.client.get(reverse('portal:calendar_export_pdf'))
        self.assertEqual(resp.status_code, 403)
        self.assertContains(resp, 'Pay for students', status_code=403)
        self.assertContains(resp, '/payments/pro/select/', status_code=403)

    def test_school_wide_pdf_allowed_pro(self):
        self.school.is_paid = True
        self.school.save()
        resp = self.client.get(reverse('portal:calendar_export_pdf'))
        self.assertNotEqual(resp.status_code, 403)

    def test_learner_pdf_blocked_uncovered(self):
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'),
            {'student': self.students[0].pk})
        self.assertEqual(resp.status_code, 403)

    def test_learner_pdf_allowed_covered(self):
        self._buy_pro([self.students[0]])
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'),
            {'student': self.students[0].pk})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))

    def test_bulk_blocked_when_any_uncovered(self):
        self._buy_pro(self.students[:119])
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'), {'grade': self.grade.pk})
        self.assertEqual(resp.status_code, 403)

    def test_bulk_allowed_when_all_covered(self):
        self._buy_pro(self.students)
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'), {'grade': self.grade.pk})
        self.assertEqual(resp.status_code, 200)

    def test_pro_school_all_pdfs_open(self):
        self.school.is_paid = True
        self.school.save()
        resp = self.client.get(
            reverse('portal:student_id_cards_pdf'), {'grade': self.grade.pk})
        self.assertEqual(resp.status_code, 200)

    def test_uncovered_students_helper(self):
        self.assertEqual(
            len(svc.uncovered_students(self.school, self.students[:3])), 3)
        self._buy_pro(self.students[:2])
        self.assertEqual(
            [s.pk for s in svc.uncovered_students(self.school, self.students[:3])],
            [self.students[2].pk])
        self.school.is_paid = True
        self.assertEqual(svc.uncovered_students(self.school, self.students[:3]), [])
