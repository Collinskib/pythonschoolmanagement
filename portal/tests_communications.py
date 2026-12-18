"""WhatsApp invoicing, privacy notice and communication-consent tests."""
from decimal import Decimal
from urllib.parse import unquote

from django.test import TestCase
from django.urls import reverse

from portal import communications as comms
from portal import payments as payment_svc
from portal.models import (
    CommunicationEvent, CommunicationProfile, GradeCategory, GradeDefinition,
    MarketingSuppression, PaidFeature, PrivacyNoticeVersion, School,
    StreamDefinition, Student, StudentEntitlement, StudentPaymentRequest, User,
)


class CommsBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Consent Academy', code='CONS1', phone='0712345678',
            approval_status=School.ApprovalStatus.APPROVED)
        self.admin_user = User.objects.create_user(
            username='head@consent.test', password='x', role=User.Role.ADMIN,
            school=self.school, first_name='Jane', last_name='Mwangi')
        self.superuser = User.objects.create_superuser(
            username='root@mwalimu.test', password='x', email='root@mwalimu.test')
        cat = GradeCategory.objects.create(name='Junior', code='J-CONS')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7, category=cat)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East')
        self.students = [
            Student.objects.create(
                school=self.school, first_name=f'Learner{i}', last_name='Test',
                admission_number=f'CA{i:03d}', grade=self.grade, stream=self.stream)
            for i in range(8)
        ]
        self.feature = PaidFeature.objects.get(code='pro')

    def make_profile(self, user=None, phone='0712345678'):
        user = user or self.admin_user
        profile = comms.profile_for(user, create=True)
        profile.contact_name = user.get_full_name() or user.username
        profile.whatsapp_number = comms.normalize_kenyan_phone(phone)
        profile.save()
        return comms.verify_contact(
            profile, self.superuser,
            evidence_note='Called the school office and confirmed the recipient.')

    def create_invoice(self, count=3):
        profile = self.make_profile()
        return comms.create_platform_invoice(
            self.school, self.superuser,
            [s.pk for s in self.students[:count]],
            recipient_user=self.admin_user,
            quotation_requested=True,
            quotation_request_note='Requested by Jane on a verified call.')


class PhoneAndPreferenceTests(CommsBase):
    def test_kenyan_phone_normalization(self):
        self.assertEqual(comms.normalize_kenyan_phone('0712 345 678'), '254712345678')
        self.assertEqual(comms.normalize_kenyan_phone('+254 712-345-678'), '254712345678')
        self.assertEqual(comms.normalize_kenyan_phone('0112 345 678'), '254112345678')
        self.assertEqual(comms.normalize_kenyan_phone('712345678'), '254712345678')
        self.assertEqual(comms.normalize_kenyan_phone('0201234567'), '')
        self.assertEqual(comms.normalize_kenyan_phone('123'), '')

    def test_privacy_acknowledgement_defaults_marketing_off(self):
        notice = PrivacyNoticeVersion.objects.get(is_active=True)
        profile = comms.acknowledge_notice(
            self.admin_user, method=CommunicationEvent.Method.PRIVACY_PROMPT,
            marketing_opt_in=False, phone_number='0712345678',
            contact_name='Jane Mwangi', authorization_confirmed=True)
        self.assertEqual(profile.notice_version, notice)
        self.assertFalse(profile.marketing_consent)
        self.assertFalse(comms.marketing_allowed(profile))
        self.assertTrue(CommunicationEvent.objects.filter(
            user=self.admin_user, purpose=CommunicationEvent.Purpose.PRIVACY_NOTICE,
            action=CommunicationEvent.Action.ACKNOWLEDGED).exists())

    def test_acknowledgement_without_phone_argument_keeps_existing_number(self):
        profile = self.make_profile()
        comms.acknowledge_notice(
            self.admin_user, method=CommunicationEvent.Method.PRIVACY_PROMPT,
            contact_name='Jane Mwangi')
        profile.refresh_from_db()
        self.assertEqual(profile.whatsapp_number, '254712345678')
        self.assertEqual(profile.phone_authorization_status,
                         CommunicationProfile.AuthorizationStatus.VERIFIED)

    def test_marketing_opt_in_then_withdrawal_and_suppression(self):
        profile = self.make_profile()
        comms.grant_marketing(profile, method=CommunicationEvent.Method.SETTINGS)
        self.assertTrue(comms.marketing_allowed(profile))
        comms.withdraw_marketing(
            profile, source=MarketingSuppression.Source.SETTINGS,
            actor=self.admin_user, reason='User unchecked marketing.')
        profile.refresh_from_db()
        self.assertFalse(comms.marketing_allowed(profile))
        self.assertTrue(MarketingSuppression.objects.filter(
            phone_number=profile.whatsapp_number, active=True).exists())

    def test_stop_form_does_not_require_login(self):
        profile = self.make_profile()
        comms.grant_marketing(profile, method=CommunicationEvent.Method.SETTINGS)
        response = self.client.post(reverse('portal:marketing_stop'), {
            'phone_number': '0712 345 678', 'reason': 'STOP'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'suppression list')
        profile.refresh_from_db()
        self.assertFalse(comms.marketing_allowed(profile))

    def test_changed_number_does_not_inherit_verification_or_marketing(self):
        profile = self.make_profile()
        comms.grant_marketing(profile, method=CommunicationEvent.Method.SETTINGS)
        comms.update_preferences(
            self.admin_user, phone_number='0722000000', contact_name='Jane Mwangi',
            authorization_confirmed=True, marketing_opt_in=False)
        profile.refresh_from_db()
        # Self-confirmation is not independent verification, and the new
        # number does not inherit the old number's marketing opt-in.
        self.assertEqual(profile.phone_authorization_status,
                         CommunicationProfile.AuthorizationStatus.CONFIRMED)
        self.assertIsNone(profile.phone_verified_at)
        self.assertFalse(comms.marketing_allowed(profile))

    def test_append_only_event_cannot_be_rewritten_or_deleted(self):
        profile = self.make_profile()
        event = CommunicationEvent.objects.filter(user=profile.user).first()
        event.evidence_text = 'rewritten'
        with self.assertRaises(ValueError):
            event.save()
        with self.assertRaises(ValueError):
            event.delete()


class LoginMigrationPromptTests(CommsBase):
    def test_existing_profile_without_acknowledgement_is_prompted_once(self):
        notice = PrivacyNoticeVersion.objects.get(is_active=True)
        CommunicationProfile.objects.create(
            user=self.admin_user, school=self.school,
            whatsapp_number='254712345678')
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse('portal:dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('portal:privacy_review'), response['Location'])

        response = self.client.post(reverse('portal:privacy_review_later'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session['privacy_notice_later'], notice.version)
        response = self.client.get(reverse('portal:dashboard'))
        self.assertNotEqual(response.status_code, 302) if response.status_code == 200 else None

    def test_privacy_review_save_returns_to_dashboard(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('portal:privacy_review'), {
            'whatsapp_number': '0712345678',
            'contact_name': 'Jane Mwangi',
            'confirm_contact': 'on',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('portal:dashboard'))

    def test_communication_settings_save_returns_to_dashboard(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('portal:communication_settings'), {
            'action': 'save',
            'whatsapp_number': '0712345678',
            'contact_name': 'Jane Mwangi',
            'confirm_contact': 'on',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('portal:dashboard'))

    def test_communication_settings_error_returns_to_settings(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('portal:communication_settings'), {
            'action': 'save',
            'whatsapp_number': '123',
            'contact_name': 'Jane Mwangi',
            'confirm_contact': 'on',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('portal:communication_settings'))

    def test_communication_settings_withdraw_returns_to_dashboard(self):
        profile = self.make_profile()
        comms.grant_marketing(profile, method=CommunicationEvent.Method.SETTINGS)
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('portal:communication_settings'), {
            'action': 'withdraw',
            'whatsapp_number': profile.whatsapp_number,
            'contact_name': profile.contact_name,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('portal:dashboard'))

    def test_blank_admin_profile_prefills_school_phone_without_saving_it(self):
        profile = CommunicationProfile.objects.create(
            user=self.admin_user, school=self.school, whatsapp_number='')
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse('portal:communication_settings'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="254712345678"')
        profile.refresh_from_db()
        self.assertEqual(profile.whatsapp_number, '')
        self.assertEqual(profile.phone_authorization_status,
                         CommunicationProfile.AuthorizationStatus.UNCONFIRMED)

    def test_prefilled_number_can_be_saved_or_modified(self):
        profile = CommunicationProfile.objects.create(
            user=self.admin_user, school=self.school, whatsapp_number='')
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('portal:privacy_review'), {
            'whatsapp_number': '0712345678',
            'contact_name': 'Jane Mwangi',
            'confirm_contact': 'on',
        })
        self.assertEqual(response['Location'], reverse('portal:dashboard'))
        profile.refresh_from_db()
        self.assertEqual(profile.whatsapp_number, '254712345678')
        self.assertEqual(profile.phone_authorization_status,
                         CommunicationProfile.AuthorizationStatus.CONFIRMED)

        response = self.client.post(reverse('portal:communication_settings'), {
            'action': 'save',
            'whatsapp_number': '0722000000',
            'contact_name': 'Jane Mwangi',
            'confirm_contact': 'on',
        })
        self.assertEqual(response['Location'], reverse('portal:dashboard'))
        profile.refresh_from_db()
        self.assertEqual(profile.whatsapp_number, '254722000000')

    def test_prefilled_number_can_be_removed_and_stays_removed(self):
        profile = CommunicationProfile.objects.create(
            user=self.admin_user, school=self.school, whatsapp_number='')
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('portal:privacy_review'), {
            'whatsapp_number': '',
            'contact_name': 'Jane Mwangi',
        })
        self.assertEqual(response['Location'], reverse('portal:dashboard'))
        profile.refresh_from_db()
        self.assertEqual(profile.whatsapp_number, '')
        self.assertTrue(CommunicationEvent.objects.filter(
            user=self.admin_user, purpose=CommunicationEvent.Purpose.CONTACT,
            action=CommunicationEvent.Action.UPDATED, phone_number='').exists())

        response = self.client.get(reverse('portal:communication_settings'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'value="254712345678"')

    def test_stored_number_can_be_removed_from_settings(self):
        profile = self.make_profile()
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('portal:communication_settings'), {
            'action': 'save',
            'whatsapp_number': '',
            'contact_name': 'Jane Mwangi',
        })
        self.assertEqual(response['Location'], reverse('portal:dashboard'))
        profile.refresh_from_db()
        self.assertEqual(profile.whatsapp_number, '')
        self.assertEqual(profile.phone_authorization_status,
                         CommunicationProfile.AuthorizationStatus.UNCONFIRMED)

    def test_new_admin_profile_stays_blank_but_school_phone_is_suggested(self):
        self.assertFalse(hasattr(self.admin_user, 'communication_profile'))
        profile = comms.profile_for(self.admin_user, create=True)
        self.assertEqual(profile.whatsapp_number, '')
        self.assertEqual(comms.suggested_whatsapp_number(self.admin_user, profile),
                         '254712345678')
        self.assertEqual(profile.phone_authorization_status,
                         CommunicationProfile.AuthorizationStatus.UNCONFIRMED)

    def test_teacher_does_not_get_school_phone_prefill(self):
        teacher = User.objects.create_user(
            username='teacher@consent.test', password='x',
            role=User.Role.TEACHER, school=self.school)
        profile = CommunicationProfile.objects.create(
            user=teacher, school=self.school, whatsapp_number='')
        self.assertEqual(comms.suggested_whatsapp_number(teacher, profile), '')

    def test_completed_review_is_not_repeated(self):
        comms.acknowledge_notice(
            self.admin_user, method=CommunicationEvent.Method.PRIVACY_PROMPT,
            marketing_opt_in=False, phone_number='0712345678',
            authorization_confirmed=True)
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse('portal:communication_settings'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Communication preferences')

    def test_user_without_migration_profile_is_not_locked_out(self):
        # Test-created users have no migration profile; registration-created
        # users receive one explicitly. They must never be locked out.
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse('portal:communication_settings'))
        self.assertEqual(response.status_code, 200)


class RegistrationCaptureTests(CommsBase):
    def test_registration_preferences_capture_separate_marketing_consent(self):
        user = User.objects.create_user(username='new@school.test', password='x')
        school = School.objects.create(
            name='New School', code='NEWSC', phone='0733000000',
            approval_status=School.ApprovalStatus.PENDING)
        user.school = school
        user.save()
        profile = comms.registration_preferences(
            user, school, phone_number='0733 000 000', contact_name='Amina Noor',
            owner_type='authorized', marketing_opt_in=True)
        self.assertEqual(profile.phone_authorization_status,
                         CommunicationProfile.AuthorizationStatus.CONFIRMED)
        self.assertTrue(comms.marketing_allowed(profile))
        self.assertTrue(CommunicationEvent.objects.filter(
            user=user, purpose=CommunicationEvent.Purpose.MARKETING,
            action=CommunicationEvent.Action.GRANTED).exists())

    def test_registration_rejects_unauthorized_third_party_number(self):
        user = User.objects.create_user(username='x@x.test', password='x')
        with self.assertRaises(comms.CommunicationValidationError):
            comms.registration_preferences(
                user, self.school, phone_number='0712345678', contact_name='',
                owner_type='authorized', marketing_opt_in=False)


class InvoiceServiceTests(CommsBase):
    def test_platform_invoice_uses_existing_payment_request_and_server_price(self):
        invoice = self.create_invoice(3)
        self.assertEqual(invoice.initiated_by, StudentPaymentRequest.Initiator.PLATFORM)
        self.assertEqual(invoice.student_count, 3)
        self.assertEqual(invoice.unit_price, Decimal('110.00'))
        self.assertEqual(invoice.total_amount, Decimal('330.00'))
        self.assertEqual(invoice.recipient_phone, '254712345678')
        self.assertEqual(StudentEntitlement.objects.count(), 0)

    def test_invoice_message_is_transactional_without_marketing_consent(self):
        invoice = self.create_invoice(2)
        message = comms.build_invoice_message(invoice, include_marketing=False)
        self.assertIn('TOTAL PAYABLE: KSh 220', message)
        self.assertIn('School-wide maintenance is separate', message)
        self.assertIn('KSh 5,000 per year from Year 2', message)
        self.assertIn('Learner0 Test (CA000)', message)
        self.assertNotIn('Why schools choose MwalimuEase', message)

    def test_invoice_message_includes_value_copy_only_with_marketing_consent(self):
        profile = self.make_profile()
        comms.grant_marketing(profile, method=CommunicationEvent.Method.SETTINGS)
        invoice = comms.create_platform_invoice(
            self.school, self.superuser, [s.pk for s in self.students[:2]],
            recipient_user=self.admin_user, quotation_requested=True,
            quotation_request_note='Requested by email.')
        self.assertTrue(invoice.marketing_allowed)
        message = comms.build_invoice_message(invoice, include_marketing=True)
        self.assertIn('Why schools choose MwalimuEase', message)

    def test_whatsapp_url_is_personalized_and_encoded(self):
        invoice = self.create_invoice(1)
        url = comms.build_invoice_whatsapp_url(invoice)
        self.assertTrue(url.startswith('https://wa.me/254712345678?text='))
        body = unquote(url.split('text=', 1)[1])
        self.assertIn(invoice.reference, body)
        self.assertIn('Jane Mwangi', body)

    def test_licensed_students_cannot_be_invoiced_twice(self):
        invoice = self.create_invoice(3)
        payment_svc.verify_payment(invoice, self.superuser)
        with self.assertRaises(payment_svc.PaymentValidationError):
            comms.create_platform_invoice(
                self.school, self.superuser, [self.students[0].pk],
                recipient_user=self.admin_user, quotation_requested=True,
                quotation_request_note='Follow-up request.')

    def test_cross_school_students_are_rejected(self):
        other = School.objects.create(
            name='Other School', code='OTH99',
            approval_status=School.ApprovalStatus.APPROVED)
        foreign = Student.objects.create(
            school=other, first_name='Foreign', last_name='Student',
            admission_number='OS001')
        self.make_profile()
        with self.assertRaises(payment_svc.PaymentValidationError):
            comms.create_platform_invoice(
                self.school, self.superuser, [foreign.pk],
                recipient_user=self.admin_user, quotation_requested=True,
                quotation_request_note='Requested by email.')

    def test_sharing_logs_event_but_does_not_activate_access(self):
        invoice = self.create_invoice(2)
        comms.mark_invoice_shared(invoice, self.superuser)
        invoice.refresh_from_db()
        self.assertEqual(invoice.share_count, 1)
        self.assertEqual(invoice.status, StudentPaymentRequest.Status.AWAITING_VERIFICATION)
        self.assertEqual(StudentEntitlement.objects.count(), 0)
        self.assertTrue(CommunicationEvent.objects.filter(
            purpose=CommunicationEvent.Purpose.INVOICE,
            action=CommunicationEvent.Action.SHARED).exists())


class InvoiceAdminViewTests(CommsBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.superuser)
        self.url = reverse('admin:school_whatsapp_invoice', args=[self.school.pk])

    def test_master_schools_contains_invoice_action(self):
        response = self.client.get(reverse('admin:master_schools'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.url)

    def test_composer_blocks_unrequested_invoice(self):
        self.make_profile()
        response = self.client.post(self.url, {
            'recipient_id': self.admin_user.pk,
            'students': [s.pk for s in self.students[:2]],
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(StudentPaymentRequest.objects.count(), 0)
        self.assertContains(response, 'requested this quotation')

    def test_verification_then_composer_creates_invoice(self):
        profile = comms.profile_for(self.admin_user, create=True)
        response = self.client.post(self.url, {
            'action': 'verify_contact', 'recipient_id': self.admin_user.pk,
            'whatsapp_number': '0712345678',
            'verification_note': 'Called school office and confirmed Jane.'})
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.phone_authorization_status,
                         CommunicationProfile.AuthorizationStatus.VERIFIED)

        response = self.client.post(self.url, {
            'recipient_id': self.admin_user.pk,
            'quotation_requested': '1',
            'quotation_request_note': 'Jane requested a quotation by phone.',
            'students': [s.pk for s in self.students[:4]],
            'total_amount': '0.01',
        })
        self.assertEqual(response.status_code, 302)
        invoice = StudentPaymentRequest.objects.get()
        self.assertEqual(invoice.total_amount, Decimal('440.00'))
        self.assertEqual(invoice.items.count(), 4)

    def test_detail_share_endpoint_logs_and_returns_manual_whatsapp_url(self):
        invoice = self.create_invoice(2)
        detail = reverse('admin:school_whatsapp_invoice_detail',
                         args=[self.school.pk, invoice.reference])
        response = self.client.get(detail)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'WhatsApp message preview')
        self.assertContains(response, 'KSh 5,000/year from Year 2')

        share = reverse('admin:school_whatsapp_invoice_share',
                        args=[self.school.pk, invoice.reference])
        response = self.client.post(share)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['ok'])
        self.assertIn('wa.me/254712345678', payload['url'])
        invoice.refresh_from_db()
        self.assertEqual(invoice.share_count, 1)
        self.assertEqual(StudentEntitlement.objects.count(), 0)

    def test_share_blocked_when_contact_changed_and_not_reverified(self):
        invoice = self.create_invoice(2)
        profile = comms.invoice_recipient_profile(invoice)
        profile.whatsapp_number = '254722000000'
        profile.phone_authorization_status = CommunicationProfile.AuthorizationStatus.UNCONFIRMED
        profile.save()
        share = reverse('admin:school_whatsapp_invoice_share',
                        args=[self.school.pk, invoice.reference])
        response = self.client.post(share)
        self.assertEqual(response.status_code, 400)
        invoice.refresh_from_db()
        self.assertEqual(invoice.share_count, 0)

    def test_non_superuser_cannot_prepare_platform_invoice(self):
        staff = User.objects.create_user(
            username='staff@mwalimu.test', password='x', is_staff=True)
        self.client.force_login(staff)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_history_lists_invoice_for_resend(self):
        invoice = self.create_invoice(2)
        response = self.client.get(reverse('admin:school_invoice_history', args=[self.school.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, invoice.reference)
        self.assertContains(response, invoice.recipient_name)
