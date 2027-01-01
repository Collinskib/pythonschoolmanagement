from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from portal.forms import RefundApplicationForm
from portal.models import RefundRequest, School, User


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RefundPageTests(TestCase):
    def setUp(self):
        cache.clear()

    def valid_data(self, **overrides):
        data = {
            'full_name': 'Jane Mwangi',
            'email': 'Jane@Example.com',
            'phone': '0712 345 678',
            'school_name': 'Refund Test School',
            'payment_reference': 'spr-2027-00001',
            'payment_date': timezone.localdate().isoformat(),
            'amount': '110.00',
            'payment_method': RefundRequest.PaymentMethod.MPESA,
            'refund_destination': '0712987654',
            'reason': RefundRequest.Reason.DUPLICATE,
            'details': 'The same subscription payment was accidentally sent twice today.',
            'privacy_acknowledged': 'on',
            'idempotency_key': 'a' * 32,
            'website': '',
        }
        data.update(overrides)
        return data

    def test_refund_policy_renders_policy_window_and_application_link(self):
        response = self.client.get(reverse('portal:refund_policy'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '7 calendar days')
        self.assertContains(response, reverse('portal:refund_apply'))
        self.assertContains(response, 'Platform payments only')
        self.assertContains(response, 'class="lp-drop-link">Refunds</a>')

    def test_refund_apply_renders_secure_accessible_form(self):
        response = self.client.get(reverse('portal:refund_apply'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="idempotency_key"')
        self.assertContains(response, 'name="website"')
        self.assertContains(response, 'autocomplete="email"')
        self.assertContains(response, 'inputmode="tel"')
        self.assertContains(response, reverse('portal:privacy'))
        self.assertContains(response, 'Do not enter an M-Pesa PIN')

    def test_refund_success_requires_a_session_reference(self):
        response = self.client.get(reverse('portal:refund_success'))
        self.assertRedirects(response, reverse('portal:refund_apply'))

    def test_valid_guest_submission_creates_request_and_redirects_to_reference(self):
        response = self.client.post(reverse('portal:refund_apply'), self.valid_data())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('portal:refund_success'))
        refund = RefundRequest.objects.get()
        self.assertIsNone(refund.user)
        self.assertIsNone(refund.school)
        self.assertEqual(refund.email, 'jane@example.com')
        self.assertEqual(refund.payment_reference, 'SPR-2027-00001')
        self.assertEqual(refund.phone, '0712345678')
        self.assertTrue(refund.reference.startswith('RFD-'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(refund.reference, mail.outbox[0].subject)
        self.assertNotIn('0712987654', mail.outbox[0].body)
        self.assertIn('****7654', mail.outbox[0].body)

        success = self.client.get(reverse('portal:refund_success'))
        self.assertContains(success, refund.reference)
        self.assertNotContains(success, '0712345678')
        self.assertNotContains(success, 'jane@example.com')

    def test_repeated_submission_with_same_idempotency_key_creates_one_record_and_one_email(self):
        data = self.valid_data()
        first = self.client.post(reverse('portal:refund_apply'), data)
        second = self.client.post(reverse('portal:refund_apply'), data)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(RefundRequest.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_honeypot_submission_does_not_create_record_or_send_email(self):
        response = self.client.post(
            reverse('portal:refund_apply'),
            self.valid_data(idempotency_key='b' * 32, website='https://spam.example'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(RefundRequest.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_payment_outside_seven_day_window_is_rejected(self):
        old_date = (timezone.localdate() - timedelta(days=8)).isoformat()
        response = self.client.post(
            reverse('portal:refund_apply'),
            self.valid_data(payment_date=old_date, idempotency_key='c' * 32),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'within 7 calendar days')
        self.assertEqual(RefundRequest.objects.count(), 0)

        boundary = RefundApplicationForm(data=self.valid_data(
            payment_date=(timezone.localdate() - timedelta(days=7)).isoformat(),
            idempotency_key='2' * 32,
        ))
        self.assertTrue(boundary.is_valid(), boundary.errors)

    def test_invalid_input_is_normalized_or_rejected_without_losing_entered_values(self):
        response = self.client.post(
            reverse('portal:refund_apply'),
            self.valid_data(
                full_name='  Jane   Mwangi  ',
                email='   ',
                details='short',
                idempotency_key='d' * 32,
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="  Jane   Mwangi  "', html=False)
        self.assertContains(response, 'This field is required')
        self.assertEqual(RefundRequest.objects.count(), 0)

        form = RefundApplicationForm(data=self.valid_data(
            full_name='  Jane   Mwangi  ', idempotency_key='e' * 32,
        ))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['full_name'], 'Jane Mwangi')
        self.assertEqual(form.cleaned_data['email'], 'jane@example.com')
        self.assertEqual(form.cleaned_data['phone'], '0712345678')
        pasted = RefundApplicationForm(data=self.valid_data(
            phone='+254\u200b712-345-678', idempotency_key='3' * 32,
        ))
        self.assertTrue(pasted.is_valid(), pasted.errors)
        self.assertEqual(pasted.cleaned_data['phone'], '+254712345678')

        bad_phone = RefundApplicationForm(data=self.valid_data(
            phone='not a phone number', idempotency_key='1' * 32,
        ))
        self.assertFalse(bad_phone.is_valid())
        self.assertIn('phone', bad_phone.errors)

    def test_authenticated_submission_is_linked_to_user_and_school(self):
        school = School.objects.create(name='Linked School', code='LINKEDRF', approval_status='APPROVED')
        user = User.objects.create_user(
            username='refund-admin', password='pass', email='admin@example.com', school=school,
        )
        self.client.force_login(user)
        response = self.client.post(
            reverse('portal:refund_apply'),
            self.valid_data(idempotency_key='f' * 32, email='admin@example.com'),
        )
        self.assertEqual(response.status_code, 302)
        refund = RefundRequest.objects.get()
        self.assertEqual(refund.user, user)
        self.assertEqual(refund.school, school)

    def test_rate_limit_blocks_submission_before_validation_or_creation(self):
        with patch('portal.views._refund_rate_limit_allowed', return_value=False):
            response = self.client.post(
                reverse('portal:refund_apply'),
                self.valid_data(idempotency_key='0' * 32),
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Too many refund applications')
        self.assertEqual(RefundRequest.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_cross_links_and_sitemap_include_refund_pages(self):
        terms = self.client.get(reverse('portal:terms'))
        pricing = self.client.get(reverse('portal:pricing'))
        privacy = self.client.get(reverse('portal:privacy'))
        sitemap = self.client.get(reverse('sitemap'))
        self.assertContains(terms, reverse('portal:refund_policy'))
        self.assertContains(pricing, reverse('portal:refund_policy'))
        self.assertContains(privacy, 'refund application details')
        self.assertContains(sitemap, reverse('portal:refund_policy'), html=False)
        self.assertContains(sitemap, reverse('portal:refund_apply'), html=False)
