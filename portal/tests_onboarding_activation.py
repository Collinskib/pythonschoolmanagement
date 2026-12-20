import json
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone

from portal.dashboard_utils import build_dashboard_context
from portal.models import (
    ActivationEvent, GradeCategory, GradeDefinition, Notification, School, StreamDefinition,
    Student, TeacherProfile,
)
from portal.activation import activation_metrics, send_onboarding_reminders
from portal.notifications import notify_school_approved, notify_school_registered

User = get_user_model()


class OnboardingActivationTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Activation School', code='ACT01', approval_status='APPROVED',
            recovery_email='admin@example.com',
        )
        self.admin = User.objects.create_user(
            username='act-admin', password='password', role=User.Role.ADMIN,
            school=self.school, has_completed_setup=True,
        )
        self.category = GradeCategory.objects.create(code='PRI-ACT', name='Primary')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 1', sequence=1, category=self.category,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='A',
        )

    def _add_teacher(self):
        teacher_user = User.objects.create_user(
            username='act-teacher', password='password', role=User.Role.TEACHER,
            school=self.school,
        )
        return TeacherProfile.objects.create(
            school=self.school, user=teacher_user,
            first_name='Ada', last_name='Teacher',
        )

    def _add_student(self):
        return Student.objects.create(
            school=self.school, first_name='Sam', last_name='Student',
            admission_number='A001', grade=self.grade, stream=self.stream,
        )

    def test_dashboard_renders_persistent_checklist_for_empty_school(self):
        empty = School.objects.create(name='Empty School', code='EMPTY1', approval_status='APPROVED')
        self.admin.school = empty
        self.admin.save(update_fields=['school'])
        self.client.force_login(self.admin)

        response = self.client.get(reverse('portal:dashboard'))
        self.assertRedirects(response, reverse('portal:onboarding_continue'), fetch_redirect_response=False)
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty,
            event_type=ActivationEvent.EventType.FIRST_POST_APPROVAL_LOGIN,
        ).exists())

        response = self.client.get(reverse('portal:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Finish setting up your school')
        self.assertContains(response, reverse('portal:add_teacher'))
        self.assertContains(response, reverse('portal:add_student'))
        self.assertContains(response, reverse('portal:bulk_upload'))
        self.assertContains(response, reverse('portal:scan_student_register'))
        self.assertContains(response, reverse('portal:onboarding_continue'))
        self.assertContains(response, 'Guided setup')
        self.assertContains(response, 'Add Teacher')

    def test_onboarding_state_reflects_database_records(self):
        empty = School.objects.create(name='State School', code='STATE1', approval_status='APPROVED')
        self.admin.school = empty
        self.admin.save(update_fields=['school'])

        context = build_dashboard_context(self.admin, empty)
        onboarding = context['onboarding']
        self.assertTrue(onboarding['show'])
        self.assertEqual(onboarding['completed'], 1)
        self.assertFalse(onboarding['steps'][1]['done'])

        GradeDefinition.objects.create(
            school=empty, name='Grade 1', sequence=1, category=self.category,
        ).streams.create(school=empty, name='A')
        teacher_user = User.objects.create_user(
            username='state-teacher', password='password', role=User.Role.TEACHER,
            school=empty,
        )
        TeacherProfile.objects.create(
            school=empty, user=teacher_user, first_name='T', last_name='One',
        )
        context = build_dashboard_context(self.admin, empty)
        onboarding = context['onboarding']
        self.assertTrue(onboarding['show'])
        self.assertEqual(onboarding['completed'], 3)
        self.assertTrue(onboarding['steps'][1]['done'])
        self.assertTrue(onboarding['steps'][2]['done'])

    def test_checklist_hides_once_teacher_and_student_exist(self):
        self._add_teacher()
        self._add_student()

        context = build_dashboard_context(self.admin, self.school)

        self.assertFalse(context['onboarding']['show'])
        self.assertTrue(context['onboarding']['activated'])

    def test_save_structure_reports_activation_need(self):
        empty = School.objects.create(name='Structure School', code='STRACT', approval_status='APPROVED')
        self.admin.school = empty
        self.admin.save(update_fields=['school'])
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse('portal:save_structure'),
            data=json.dumps({'grades': [{
                'name': 'Grade 1', 'category_code': self.category.code,
                'streams': [{'name': 'A'}],
            }]}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['success'])
        self.assertTrue(payload['needs_activation'])

    def test_wizard_finish_routes_to_people_activation(self):
        self.admin.has_completed_setup = False
        self.admin.save(update_fields=['has_completed_setup'])
        self.client.force_login(self.admin)

        response = self.client.get(reverse('portal:setup_wizard') + '?step=finish')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Configuration saved')
        self.assertContains(response, 'not operational yet')
        self.assertContains(response, reverse('portal:add_teacher'))
        self.assertContains(response, reverse('portal:add_student'))
        self.assertContains(response, reverse('portal:bulk_upload'))
        self.assertContains(response, reverse('portal:scan_student_register'))

    def test_school_registration_notification_is_idempotent_and_emails_admin(self):
        created_1 = notify_school_registered(self.school)
        created_2 = notify_school_registered(self.school)

        self.assertEqual(created_1, 1)
        self.assertEqual(created_2, 0)
        self.assertEqual(Notification.objects.filter(
            school=self.school, recipient=self.admin,
            dedupe_key=f'school-registered-{self.school.pk}',
        ).count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('school registration', mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ['admin@example.com'])

    def test_school_approval_notification_is_idempotent_and_emails_admin(self):
        created_1 = notify_school_approved(self.school)
        created_2 = notify_school_approved(self.school)

        self.assertEqual(created_1, 1)
        self.assertEqual(created_2, 0)
        self.assertEqual(Notification.objects.filter(
            school=self.school, recipient=self.admin,
            dedupe_key=f'school-approved-{self.school.pk}',
        ).count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('approved on Mwalimu Ease', mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ['admin@example.com'])

        pending = School.objects.create(
            name='Bulk Approval School', code='BULKAP', approval_status='PENDING',
        )
        notify_school_approved(pending)
        self.assertTrue(ActivationEvent.objects.filter(
            school=pending, event_type=ActivationEvent.EventType.SCHOOL_APPROVED,
        ).exists())

    def test_master_schools_page_shows_activation_metrics(self):
        self.school.phone = '0712345678'
        self.school.save(update_fields=['phone'])
        root = User.objects.create_superuser(
            username='activation-root', password='password', email='root@example.com',
        )
        self.client.force_login(root)

        response = self.client.get(reverse('admin:master_schools'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Overall activation rate')
        self.assertContains(response, 'Inactive after 7 days')
        self.assertContains(response, 'First learner')
        self.assertContains(response, 'WhatsApp welcome with direct setup link')
        self.assertContains(response, '@media (max-width: 900px)')
        self.assertContains(response, 'data-label="School"')
        self.assertContains(response, 'mobile-details-toggle')
        self.assertContains(response, 'data-label="Actions"')

        row = next(row for row in response.context['rows'] if row['school'] == self.school)
        whatsapp_text = parse_qs(urlparse(row['welcome_wa']).query)['text'][0]
        self.assertIn('Continue setup directly here:', whatsapp_text)
        self.assertIn('https://mwalimuease.com/onboarding/continue/', whatsapp_text)

    def test_activation_events_are_recorded_from_first_records(self):
        empty = School.objects.create(name='Events School', code='EVENT1', approval_status='APPROVED')
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.SCHOOL_REGISTERED,
        ).exists())
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.SCHOOL_APPROVED,
        ).exists())

        grade = GradeDefinition.objects.create(
            school=empty, name='Grade 1', sequence=1, category=self.category,
        )
        teacher_user = User.objects.create_user(
            username='events-teacher', password='password', role=User.Role.TEACHER,
            school=empty,
        )
        TeacherProfile.objects.create(
            school=empty, user=teacher_user, first_name='Ev', last_name='Teacher',
        )
        self.assertFalse(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.STRUCTURE_CONFIGURED,
        ).exists())
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.FIRST_TEACHER,
        ).exists())
        self.assertFalse(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.ACTIVATED,
        ).exists())

        stream = StreamDefinition.objects.create(
            school=empty, grade=grade, name='A',
        )
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.STRUCTURE_CONFIGURED,
        ).exists())
        Student.objects.create(
            school=empty, first_name='Ev', last_name='Student',
            admission_number='EV001', grade=grade, stream=stream,
        )
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.FIRST_STUDENT,
        ).exists())
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.ACTIVATED,
        ).exists())

    def test_onboarding_reminders_are_idempotent_and_email_recovery_contact(self):
        self._add_teacher()
        self._add_student()
        mail.outbox.clear()
        empty = School.objects.create(
            name='Remind School', code='REMIND', approval_status='APPROVED',
            recovery_email='remind@example.com',
        )
        User.objects.create_user(
            username='remind-admin', password='password', role=User.Role.ADMIN,
            school=empty,
        )
        remind_grade = GradeDefinition.objects.create(
            school=empty, name='Grade 1', sequence=1, category=self.category,
        )
        StreamDefinition.objects.create(school=empty, grade=remind_grade, name='A')
        old = timezone.now() - timedelta(hours=49)
        ActivationEvent.objects.filter(
            school=empty,
            event_type__in=[
                ActivationEvent.EventType.SCHOOL_REGISTERED,
                ActivationEvent.EventType.SCHOOL_APPROVED,
            ],
        ).update(created_at=old)

        sent, checked = send_onboarding_reminders()

        self.assertEqual(sent, 1)
        self.assertEqual(checked, 1)
        self.assertEqual(Notification.objects.filter(
            school=empty, dedupe_key=f'onboarding-no-teacher-24h-{empty.pk}',
        ).count(), 1)
        self.assertFalse(Notification.objects.filter(
            school=empty, dedupe_key=f'onboarding-no-students-48h-{empty.pk}',
        ).exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual({m.to[0] for m in mail.outbox}, {'remind@example.com'})

        remind_teacher_user = User.objects.create_user(
            username='remind-teacher', password='password', role=User.Role.TEACHER,
            school=empty,
        )
        TeacherProfile.objects.create(
            school=empty, user=remind_teacher_user,
            first_name='Remind', last_name='Teacher',
        )
        sent_after_teacher, _ = send_onboarding_reminders()
        self.assertEqual(sent_after_teacher, 1)
        self.assertEqual(Notification.objects.filter(
            school=empty, dedupe_key=f'onboarding-no-students-48h-{empty.pk}',
        ).count(), 1)
        self.assertEqual(len(mail.outbox), 2)

        sent_again, _ = send_onboarding_reminders()
        self.assertEqual(sent_again, 0)
        self.assertEqual(len(mail.outbox), 2)

    def test_activation_metrics_reports_activation_within_windows(self):
        metrics = activation_metrics()
        self.assertEqual(metrics['schools_registered'], School.objects.count())
        self.assertIn('activation_rate', metrics)
        self.assertIn('median_hours_registration_to_activation', metrics)

        self._add_teacher()
        student = self._add_student()
        self.assertIsNotNone(student)
        activated = ActivationEvent.objects.get(
            school=self.school, event_type=ActivationEvent.EventType.ACTIVATED,
        )
        registered = ActivationEvent.objects.get(
            school=self.school, event_type=ActivationEvent.EventType.SCHOOL_REGISTERED,
        )
        ActivationEvent.objects.filter(pk=registered.pk).update(
            created_at=activated.created_at - timedelta(hours=12),
        )

        metrics = activation_metrics()
        self.assertEqual(metrics['schools_activated'], 1)
        self.assertEqual(metrics['activated_within_24h'], 1)
        self.assertEqual(metrics['activated_within_7d'], 1)
        self.assertEqual(metrics['median_hours_registration_to_activation'], 12.0)

    def test_password_login_returns_admin_to_onboarding_next_url(self):
        target = reverse('portal:onboarding_continue')
        response = self.client.get(target)

        self.assertEqual(response.status_code, 302)
        login_url = response['Location']
        self.assertIn('next=', login_url)

        response = self.client.post(login_url, {
            'school_code': self.school.code,
            'username': self.admin.username,
            'password': 'password',
        })

        self.assertRedirects(response, target, fetch_redirect_response=False)

    def test_login_page_google_button_preserves_onboarding_next_url(self):
        target = reverse('portal:onboarding_continue')
        response = self.client.get(reverse('portal:login') + '?next=' + target)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'next=%2Fonboarding%2Fcontinue%2F')

    @patch('portal.views.authenticate')
    def test_passkey_login_returns_admin_to_safe_next_url(self, mock_authenticate):
        self.admin.backend = 'django.contrib.auth.backends.ModelBackend'
        mock_authenticate.return_value = self.admin

        response = self.client.post(reverse('portal:passkey_login'), {
            'passkeys': '{}',
            'next': reverse('portal:onboarding_continue'),
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'OK')
        self.assertEqual(response.json()['redirect'], reverse('portal:onboarding_continue'))

    @patch('portal.views.authenticate')
    def test_passkey_login_rejects_external_next_url(self, mock_authenticate):
        self.admin.backend = 'django.contrib.auth.backends.ModelBackend'
        mock_authenticate.return_value = self.admin

        response = self.client.post(reverse('portal:passkey_login'), {
            'passkeys': '{}',
            'next': 'https://evil.example/phish',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['redirect'], reverse('portal:dashboard'))

    def test_onboarding_continue_guides_to_first_teacher(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse('portal:onboarding_continue'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Welcome back')
        self.assertContains(response, 'Recommended next step')
        self.assertContains(response, 'Add your first teacher')
        self.assertContains(response, reverse('portal:add_teacher'))
        self.assertTrue(ActivationEvent.objects.filter(
            school=self.school,
            event_type=ActivationEvent.EventType.FIRST_POST_APPROVAL_LOGIN,
        ).exists())

    def test_wizard_finish_has_single_dominant_activation_cta(self):
        self.admin.has_completed_setup = False
        self.admin.save(update_fields=['has_completed_setup'])
        self.client.force_login(self.admin)

        response = self.client.get(reverse('portal:setup_wizard') + '?step=finish')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Recommended next step')
        self.assertContains(response, 'Add your first teacher')
        self.assertContains(response, 'Upload student register')
        self.assertContains(response, reverse('portal:onboarding_continue'))

    def test_funnel_start_events_are_recorded_from_activation_surfaces(self):
        empty = School.objects.create(name='Funnel School', code='FUNNEL', approval_status='APPROVED')
        self.admin.school = empty
        self.admin.save(update_fields=['school'])
        grade = GradeDefinition.objects.create(
            school=empty, name='Grade 1', sequence=1, category=self.category,
        )
        StreamDefinition.objects.create(school=empty, grade=grade, name='A')
        self.client.force_login(self.admin)

        self.client.get(reverse('portal:add_teacher'))
        self.client.get(reverse('portal:add_student'))
        self.client.get(reverse('portal:bulk_upload'))
        self.client.get(reverse('portal:scan_student_register'))

        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.TEACHER_CREATION_STARTED,
        ).exists())
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.STUDENT_CREATION_STARTED,
        ).exists())
        self.assertTrue(ActivationEvent.objects.filter(
            school=empty, event_type=ActivationEvent.EventType.STUDENT_IMPORT_STARTED,
        ).exists())

    def test_bulk_student_import_completion_event_is_recorded(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse('portal:bulk_upload'), {
            'confirm_save': '1',
            'first_name': ['Bulk'],
            'last_name': ['Learner'],
            'gender': ['M'],
            'admission_number': ['BULK001'],
            'assessment_number': [''],
            'stream_id': [str(self.stream.id)],
            'grade_id': [''],
            'pathway_id': [''],
        })

        self.assertRedirects(
            response, reverse('portal:student_list'),
            fetch_redirect_response=False,
        )
        event = ActivationEvent.objects.get(
            school=self.school,
            event_type=ActivationEvent.EventType.STUDENT_IMPORT_COMPLETED,
        )
        self.assertEqual(event.metadata['method'], 'excel')
        self.assertEqual(event.metadata['created_count'], 1)

    def test_activation_congratulates_school_once(self):
        self._add_teacher()
        self._add_student()

        self.assertEqual(Notification.objects.filter(
            school=self.school, recipient=self.admin,
            dedupe_key=f'school-activated-{self.school.pk}',
        ).count(), 1)
        self.assertTrue(any('activated on Mwalimu Ease' in m.subject for m in mail.outbox))

    def test_master_school_health_filter_isolates_never_returned_schools(self):
        empty = School.objects.create(name='Never Returned', code='NEVER1', approval_status='APPROVED')
        User.objects.create_user(
            username='never-admin', password='password', role=User.Role.ADMIN,
            school=empty,
        )
        root = User.objects.create_superuser(
            username='health-root', password='password', email='health@example.com',
        )
        self.client.force_login(root)

        response = self.client.get(reverse('admin:master_schools') + '?health=never_returned')

        self.assertEqual(response.status_code, 200)
        rows = list(response.context['rows'])
        self.assertTrue(rows)
        self.assertTrue(all(row['onboarding']['key'] == 'never_returned' for row in rows))
        self.assertContains(response, 'Approved — never returned')
        self.assertContains(response, '7-day activation')

    def test_setup_incomplete_reminder_replaces_person_reminders(self):
        empty = School.objects.create(
            name='Setup Remind School', code='SETUPREM', approval_status='APPROVED',
            recovery_email='setup-remind@example.com',
        )
        User.objects.create_user(
            username='setup-remind-admin', password='password', role=User.Role.ADMIN,
            school=empty,
        )
        old = timezone.now() - timedelta(hours=49)
        ActivationEvent.objects.filter(
            school=empty,
            event_type__in=[
                ActivationEvent.EventType.SCHOOL_REGISTERED,
                ActivationEvent.EventType.SCHOOL_APPROVED,
            ],
        ).update(created_at=old)

        sent, _ = send_onboarding_reminders()

        self.assertEqual(sent, 1)
        self.assertEqual(Notification.objects.filter(
            school=empty, dedupe_key=f'onboarding-setup-incomplete-24h-{empty.pk}',
        ).count(), 1)
        self.assertFalse(Notification.objects.filter(
            school=empty, dedupe_key=f'onboarding-no-teacher-24h-{empty.pk}',
        ).exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('https://mwalimuease.com/onboarding/continue/', mail.outbox[0].body)

    def test_inactive_after_seven_days_reminder_is_sent_once(self):
        empty = School.objects.create(
            name='Inactive School', code='INACT7', approval_status='APPROVED',
            recovery_email='inactive@example.com',
        )
        User.objects.create_user(
            username='inactive-admin', password='password', role=User.Role.ADMIN,
            school=empty,
        )
        grade = GradeDefinition.objects.create(
            school=empty, name='Grade 1', sequence=1, category=self.category,
        )
        StreamDefinition.objects.create(school=empty, grade=grade, name='A')
        old = timezone.now() - timedelta(days=8)
        ActivationEvent.objects.filter(
            school=empty,
            event_type__in=[
                ActivationEvent.EventType.SCHOOL_REGISTERED,
                ActivationEvent.EventType.SCHOOL_APPROVED,
            ],
        ).update(created_at=old)

        send_onboarding_reminders()
        first_count = Notification.objects.filter(
            school=empty, dedupe_key=f'onboarding-inactive-7d-{empty.pk}',
        ).count()
        send_onboarding_reminders()
        second_count = Notification.objects.filter(
            school=empty, dedupe_key=f'onboarding-inactive-7d-{empty.pk}',
        ).count()

        self.assertEqual(first_count, 1)
        self.assertEqual(second_count, 1)
        self.assertTrue(any('Need help getting' in m.subject for m in mail.outbox))


class PendingApprovalPreparationTests(TestCase):
    def test_pending_page_explains_next_steps_and_allows_template_download(self):
        school = School.objects.create(
            name='Pending School', code='PEND01', approval_status='PENDING',
            recovery_email='pending@example.com',
        )
        admin = User.objects.create_user(
            username='pending-admin', password='password', role=User.Role.ADMIN,
            school=school,
        )
        self.client.force_login(admin)

        response = self.client.get(reverse('portal:pending_approval'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "We'll email")
        self.assertContains(response, 'Download the student and teacher register templates')
        self.assertContains(response, reverse('portal:download_template'))

        template = self.client.get(reverse('portal:download_template'))
        self.assertEqual(template.status_code, 200)
        self.assertIn('spreadsheetml', template['Content-Type'])


    def test_pending_teacher_template_download_is_approval_safe(self):
        school = School.objects.create(
            name='Pending Teacher School', code='PENDT1', approval_status='PENDING',
        )
        admin = User.objects.create_user(
            username='pending-teacher-admin', password='password', role=User.Role.ADMIN,
            school=school,
        )
        self.client.force_login(admin)

        response = self.client.get(reverse('portal:pending_approval'))
        self.assertContains(response, reverse('portal:download_teacher_template'))

        template = self.client.get(reverse('portal:download_teacher_template'))
        self.assertEqual(template.status_code, 200)
        self.assertIn('spreadsheetml', template['Content-Type'])
        self.assertIn('teachers_upload_template.xlsx', template['Content-Disposition'])


    def test_pending_admin_cannot_access_operational_people_routes(self):
        school = School.objects.create(
            name='Gate School', code='GATE01', approval_status='PENDING',
        )
        admin = User.objects.create_user(
            username='gate-admin', password='password', role=User.Role.ADMIN,
            school=school,
        )
        self.client.force_login(admin)

        for url_name in ('portal:add_teacher', 'portal:add_student', 'portal:bulk_upload'):
            response = self.client.get(reverse(url_name))
            self.assertRedirects(
                response, reverse('portal:pending_approval'),
                fetch_redirect_response=False,
            )
