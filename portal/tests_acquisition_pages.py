from django.core import signing
from django.test import TestCase
from django.urls import reverse

from portal.acquisition import COOKIE_MAX_AGE, COOKIE_NAME, SIGNING_SALT, capture_acquisition
from portal.activation import activation_metrics
from portal.models import ActivationEvent, BlogCategory, BlogPost, School, User


class AcquisitionPageTests(TestCase):
    def test_administrator_hub_renders(self):
        response = self.client.get(reverse('portal:school_administrators'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Practical resources for school administrators')
        self.assertContains(response, reverse('portal:admissions_records_checklist'))
        self.assertContains(response, 'admin_resource_view')

    def test_admissions_checklist_renders_download_and_privacy_guidance(self):
        response = self.client.get(reverse('portal:admissions_records_checklist'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Admissions and learner records, captured once')
        self.assertContains(response, 'school-admissions-learner-records-checklist.pdf')
        self.assertContains(response, 'No account, no email gate')
        self.assertContains(response, 'admin_resource_download')

    def test_commercial_page_renders_product_truth_and_registration_cta(self):
        response = self.client.get(reverse('portal:school_management_system'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'A school management system for Kenyan school offices')
        self.assertContains(response, 'KSh')
        self.assertContains(response, '110')
        self.assertContains(response, '40-day free trial')
        self.assertContains(response, 'product_page_view')
        self.assertContains(response, 'mode=register')

    def test_administrator_hub_guides_are_database_driven(self):
        category = BlogCategory.objects.create(name='School Management', slug='school-management')
        post = BlogPost.objects.create(
            title='How to Keep a Clean Learner Register',
            slug='clean-learner-register',
            category=category,
            summary='Practical register guidance.',
            content='<p>Guide body.</p>',
            status=BlogPost.Status.PUBLISHED,
        )
        response = self.client.get(reverse('portal:school_administrators'))
        self.assertContains(response, post.title)
        self.assertContains(response, post.get_absolute_url())

    def test_public_page_captures_first_touch_acquisition_context(self):
        response = self.client.get(
            reverse('portal:admissions_records_checklist') + '?utm_source=newsletter&utm_campaign=admissions',
            HTTP_REFERER='https://www.google.com/search?q=admissions',
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(COOKIE_NAME, response.cookies)
        acquisition = signing.loads(
            response.cookies[COOKIE_NAME].value,
            salt=SIGNING_SALT,
            max_age=COOKIE_MAX_AGE,
        )
        self.assertEqual(acquisition['landing_path'], reverse('portal:admissions_records_checklist'))
        self.assertEqual(acquisition['source'], 'newsletter')
        self.assertEqual(acquisition['campaign'], 'admissions')

        # First-touch wins: a later page does not overwrite the original landing context.
        later = self.client.get(reverse('portal:school_management_system'))
        self.assertNotIn(COOKIE_NAME, later.cookies)
        acquisition = signing.loads(
            self.client.cookies[COOKIE_NAME].value,
            salt=SIGNING_SALT,
            max_age=COOKIE_MAX_AGE,
        )
        self.assertEqual(acquisition['landing_path'], reverse('portal:admissions_records_checklist'))

    def test_acquisition_cookie_stays_within_browser_limits_for_long_tracking_values(self):
        long_value = 'x' * 700
        response = self.client.get(
            reverse('portal:school_administrators') + '?' + '&'.join(
                f'{key}={long_value}' for key in (
                    'utm_source', 'utm_medium', 'utm_campaign', 'utm_term',
                    'utm_content', 'acq_source', 'acq_medium', 'acq_campaign', 'ref',
                )
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertLess(len(response.cookies[COOKIE_NAME].value), 3000)

    def test_capture_acquisition_skips_authenticated_user_with_school(self):
        from django.test import RequestFactory
        from django.contrib.sessions.middleware import SessionMiddleware
        from django.contrib.auth import get_user_model
        school = School.objects.create(name='Existing School', code='EXSCH')
        u = get_user_model().objects.create_user(username='acq-user', password='pass', school=school)
        request = RequestFactory().get('/school-administrators/')
        SessionMiddleware(lambda r: None).process_request(request)
        request.session.save()
        request.user = u
        capture_acquisition(request)
        self.assertFalse(hasattr(request, '_acquisition_attribution'))

    def test_capture_acquisition_keeps_prospect_without_school(self):
        from django.test import RequestFactory
        from django.contrib.sessions.middleware import SessionMiddleware
        from django.contrib.auth import get_user_model
        u = get_user_model().objects.create_user(username='acq-prospect', password='pass')
        request = RequestFactory().get('/school-administrators/')
        SessionMiddleware(lambda r: None).process_request(request)
        request.session.save()
        request.user = u
        capture_acquisition(request)
        self.assertTrue(hasattr(request, '_acquisition_attribution'))


    def test_school_registration_stores_first_touch_acquisition_metadata(self):
        user = User.objects.create_user(
            username='new-admin', password='password', role=User.Role.ADMIN,
            email='new-admin@example.com',
        )
        self.client.force_login(user)
        self.client.cookies[COOKIE_NAME] = signing.dumps({
            'landing_path': '/school-administrators/admissions-learner-records-checklist/',
            'source': 'google',
            'medium': 'organic',
            'campaign': '',
        }, salt=SIGNING_SALT)

        response = self.client.post(reverse('portal:setup_wizard') + '?step=school&intent=register', {
            'school_name': 'Acquisition Test School',
            'school_code': 'ACQTEST',
            'recovery_email': 'new-admin@example.com',
            'school_phone': '0712345678',
            'accept_terms': 'on',
            'acknowledge_privacy': 'on',
            'phone_owner': 'mine',
            'authorize_contact': 'on',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'School Created')
        school = School.objects.get(code='ACQTEST')
        event = ActivationEvent.objects.get(
            school=school,
            event_type=ActivationEvent.EventType.SCHOOL_REGISTERED,
        )
        self.assertEqual(
            event.metadata['acquisition']['landing_path'],
            '/school-administrators/admissions-learner-records-checklist/',
        )
        self.assertEqual(event.metadata['acquisition']['source'], 'google')
        metrics = activation_metrics()
        self.assertEqual(metrics['acquisition_sources']['google']['registrations'], 1)
        self.assertEqual(
            metrics['acquisition_landing_paths']['/school-administrators/admissions-learner-records-checklist/']['registrations'],
            1,
        )
        self.assertEqual(response.cookies[COOKIE_NAME].value, '')

    def test_login_register_mode_contains_registration_start_tracking(self):
        response = self.client.get(reverse('portal:login') + '?mode=register')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'school_registration_start')
        self.assertContains(response, 'direct_register_link')
