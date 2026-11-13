"""Tests for the Visual Feedback & Debugging system."""
import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from portal.models import School, User

from .models import (
    DeveloperAccess, DeveloperApiToken, FeedbackAccess, FeedbackAttachment,
    FeedbackAuditLog, FeedbackComment, FeedbackDeveloperMetadata,
    FeedbackSubmission,
)


class FeedbackBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Test School', code='TST01', approval_status='APPROVED')
        self.other_school = School.objects.create(
            name='Other School', code='OTH01', approval_status='APPROVED')
        self.teacher = User.objects.create_user(
            username='teach@tst', password='pw', role=User.Role.TEACHER,
            school=self.school)
        self.teacher2 = User.objects.create_user(
            username='teach2@tst', password='pw', role=User.Role.TEACHER,
            school=self.school)
        self.other_teacher = User.objects.create_user(
            username='teach@oth', password='pw', role=User.Role.TEACHER,
            school=self.other_school)
        self.site_admin = User.objects.create_superuser(
            username='root', password='pw', email='root@x.dev')

    def enable_tester(self, user):
        return FeedbackAccess.objects.create(
            user=user, enabled=True, enabled_by=self.site_admin)

    def submit(self, user=None, **kw):
        user = user or self.teacher
        defaults = dict(
            school=user.school, submitted_by=user, category='BUG',
            title='Save button broken', description='Nothing happens on click.',
            page_url='/dashboard/', element_type='button',
            element_identifier='data-feedback-id=save-btn')
        defaults.update(kw)
        return FeedbackSubmission.objects.create(**defaults)

    def make_dev(self, username='dev@x', write=True):
        user = User.objects.create_user(
            username=username, password='pw', role=User.Role.TEACHER,
            school=self.school)
        DeveloperAccess.objects.create(
            user=user, can_read=True, can_write=write,
            granted_by=self.site_admin)
        return user


class AccessModelTests(FeedbackBase):
    def test_is_enabled_toggle(self):
        self.assertFalse(FeedbackAccess.is_enabled(self.teacher))
        access = self.enable_tester(self.teacher)
        self.assertTrue(FeedbackAccess.is_enabled(self.teacher))
        access.enabled = False
        access.save()
        self.assertFalse(FeedbackAccess.is_enabled(self.teacher))

    def test_reference_id_sequence(self):
        a, b = self.submit(), self.submit(title='second')
        self.assertTrue(a.reference_id.startswith('FB-'))
        self.assertNotEqual(a.reference_id, b.reference_id)

    def test_dev_metadata_separate(self):
        fb = self.submit()
        FeedbackDeveloperMetadata.objects.create(
            feedback=fb, internal_title='Internal', priority='HIGH')
        self.assertEqual(fb.title, 'Save button broken')
        self.assertEqual(fb.dev_metadata.internal_title, 'Internal')

    def test_api_token_issue_and_resolve(self):
        token, plaintext = DeveloperApiToken.issue(
            name='devin', user=self.site_admin, can_write=True)
        resolved = DeveloperApiToken.resolve(plaintext)
        self.assertEqual(resolved.pk, token.pk)
        self.assertTrue(resolved.can_write)
        token.revoked_at = token.created_at
        token.save()
        self.assertIsNone(DeveloperApiToken.resolve(plaintext))
        self.assertIsNone(DeveloperApiToken.resolve('fbk_wrongtoken'))


class TesterViewTests(FeedbackBase):
    def test_widget_flag_via_context(self):
        # Plain (non-tester) user gets no widget flag
        self.client.force_login(self.teacher)
        resp = self.client.get('/feedback/my/')
        self.assertEqual(resp.status_code, 302)  # redirected: not a tester

        self.enable_tester(self.teacher)
        resp = self.client.get('/feedback/my/')
        self.assertEqual(resp.status_code, 200)

    def test_submit_requires_tester(self):
        self.client.force_login(self.teacher2)
        resp = self.client.post('/feedback/submit/', {
            'category': 'BUG', 'title': 'x', 'description': 'y'})
        self.assertIn(resp.status_code, (302, 403))
        self.assertEqual(FeedbackSubmission.objects.count(), 0)

    def test_submit_creates_submission(self):
        self.enable_tester(self.teacher)
        self.client.force_login(self.teacher)
        resp = self.client.post('/feedback/submit/', {
            'category': 'BUG', 'title': 'Broken nav', 'description': 'Click does nothing',
            'suggested_priority': 'HIGH', 'page_url': '/dashboard/',
            'page_title': 'Dashboard', 'element_type': 'a',
            'element_identifier': 'data-feedback-id=nav-home',
            'element_selector': 'nav > a.nav-home',
            'element_metadata': json.dumps({'tag': 'a'}),
            'client_metadata': json.dumps({'viewport': {'w': 1280, 'h': 800}}),
        })
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        fb = FeedbackSubmission.objects.get(reference_id=data['reference_id'])
        self.assertEqual(fb.submitted_by, self.teacher)
        self.assertEqual(fb.school, self.school)
        self.assertEqual(fb.element_identifier, 'data-feedback-id=nav-home')
        self.assertEqual(fb.client_metadata['viewport']['w'], 1280)
        self.assertTrue(
            FeedbackAuditLog.objects.filter(
                feedback=fb, action='SUBMITTED').exists())

    def test_submit_by_schoolless_tester(self):
        """Platform-level testers (e.g. a superuser with no school) must be
        able to submit — regression: school used to be NOT NULL and the
        IntegrityError surfaced to the widget as a generic network error."""
        no_school = User.objects.create_user(
            username='platform-tester', password='pw',
            role=User.Role.ADMIN, school=None)
        FeedbackAccess.objects.create(user=no_school, enabled=True)
        self.client.force_login(no_school)
        resp = self.client.post('/feedback/submit/', {
            'category': 'OTHER', 'title': 'Platform-wide suggestion',
            'description': 'No school attached', 'page_url': '/'})
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        fb = FeedbackSubmission.objects.get(reference_id=data['reference_id'])
        self.assertIsNone(fb.school)
        # API summary must not crash on a null school
        _, token = DeveloperApiToken.issue(
            name='t', user=self.site_admin, can_write=False)
        detail = self.client.get(
            f'/api/developer/feedback/{fb.reference_id}/',
            HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(detail.status_code, 200)
        self.assertIsNone(detail.json()['school'])

    def test_submit_sanitizes_json_metadata(self):
        """Regression: captured JSON containing a lone surrogate (JS .slice()
        splitting an astral char) or NaN passed the form but failed MySQL's
        json_valid() CHECK constraint → generic 500. Values must be
        normalized server-side instead."""
        self.enable_tester(self.teacher)
        self.client.force_login(self.teacher)
        resp = self.client.post('/feedback/submit/', {
            'category': 'BUG', 'title': 'x', 'description': 'y',
            'element_metadata': '{"tag":"div","text":"half emoji \\ud83d","v":NaN}',
            'client_metadata': '{"zoom":Infinity}'})
        self.assertEqual(resp.status_code, 200, resp.content)
        fb = FeedbackSubmission.objects.get()
        self.assertNotIn('\ud83d', fb.element_metadata['text'])
        self.assertIsNone(fb.element_metadata['v'])
        self.assertIsNone(fb.client_metadata['zoom'])

    def test_submit_with_attachments(self):
        self.enable_tester(self.teacher)
        self.client.force_login(self.teacher)
        resp = self.client.post('/feedback/submit/', {
            'category': 'DESIGN', 'title': 'x', 'description': 'y',
            'attachments': [
                SimpleUploadedFile('shot.png', b'\x89PNG\r\n\x1a\n' + b'0' * 100,
                                   content_type='image/png'),
                SimpleUploadedFile('notes.pdf', b'%PDF-1.4 fake',
                                   content_type='application/pdf'),
            ]})
        self.assertEqual(resp.status_code, 200, resp.content)
        fb = FeedbackSubmission.objects.get()
        self.assertEqual(fb.attachments.count(), 2)

    def test_submit_rejects_executable(self):
        self.enable_tester(self.teacher)
        self.client.force_login(self.teacher)
        resp = self.client.post('/feedback/submit/', {
            'category': 'BUG', 'title': 'x', 'description': 'y',
            'attachments': [SimpleUploadedFile('evil.exe', b'MZ' + b'0' * 10)]})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(FeedbackSubmission.objects.count(), 0)

    def test_general_feedback_without_element(self):
        self.enable_tester(self.teacher)
        self.client.force_login(self.teacher)
        resp = self.client.post('/feedback/submit/', {
            'category': 'FEATURE', 'title': 'Dark mode', 'description': 'Please add.',
            'suggested_priority': 'LOW'})
        self.assertEqual(resp.status_code, 200)
        fb = FeedbackSubmission.objects.get()
        self.assertEqual(fb.element_type, '')

    def test_my_detail_ownership(self):
        fb = self.submit()
        self.enable_tester(self.teacher)
        self.enable_tester(self.teacher2)
        self.client.force_login(self.teacher2)  # different teacher, same school
        resp = self.client.get(f'/feedback/my/{fb.reference_id}/')
        self.assertEqual(resp.status_code, 404)
        resp = self.client.post(f'/feedback/my/{fb.reference_id}/',
                                {'action': 'comment', 'body': 'hijack'})
        self.assertEqual(resp.status_code, 404)

    def test_teacher_can_comment_and_attach(self):
        fb = self.submit()
        self.enable_tester(self.teacher)
        self.client.force_login(self.teacher)
        resp = self.client.post(f'/feedback/my/{fb.reference_id}/',
                                {'action': 'comment', 'body': 'more info'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(fb.comments.count(), 1)
        self.assertFalse(fb.comments.first().is_internal)

        resp = self.client.post(f'/feedback/my/{fb.reference_id}/', {
            'action': 'attach',
            'attachments': [SimpleUploadedFile('a.png', b'\x89PNG\r\n\x1a\n' + b'0' * 20,
                                               content_type='image/png')]})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(fb.attachments.count(), 1)

    def test_attachment_access_control(self):
        fb = self.submit()
        att = FeedbackAttachment.objects.create(
            feedback=fb,
            file=SimpleUploadedFile('a.png', b'\x89PNG\r\n\x1a\n'),
            original_filename='a.png', uploaded_by=self.teacher)

        # anonymous — redirected to login (FileResponse not reached)
        resp = self.client.get(f'/feedback/file/{att.pk}/')
        self.assertEqual(resp.status_code, 403)

        # other teacher — forbidden
        self.enable_tester(self.teacher2)
        self.client.force_login(self.teacher2)
        self.assertEqual(self.client.get(f'/feedback/file/{att.pk}/').status_code, 403)

        # owner — allowed
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(f'/feedback/file/{att.pk}/').status_code, 200)

        # developer — allowed
        dev = self.make_dev()
        self.client.force_login(dev)
        self.assertEqual(self.client.get(f'/feedback/file/{att.pk}/').status_code, 200)


class DeveloperViewTests(FeedbackBase):
    def test_dashboard_requires_developer(self):
        self.client.force_login(self.teacher)
        resp = self.client.get('/developer/feedback/')
        self.assertEqual(resp.status_code, 302)  # bounced to dashboard

    def test_dashboard_lists_across_schools(self):
        self.submit()
        self.submit(user=self.other_teacher)
        dev = self.make_dev()
        self.client.force_login(dev)
        resp = self.client.get('/developer/feedback/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'FB-')
        self.assertContains(resp, 'Test School')
        self.assertContains(resp, 'Other School')

    def test_superuser_is_developer(self):
        self.client.force_login(self.site_admin)
        resp = self.client.get('/developer/feedback/')
        self.assertEqual(resp.status_code, 200)

    def test_revoked_developer_denied(self):
        dev = self.make_dev()
        dev.developer_access.revoked_at = dev.developer_access.granted_at
        dev.developer_access.save()
        self.client.force_login(dev)
        resp = self.client.get('/developer/feedback/')
        self.assertEqual(resp.status_code, 302)

    def test_developer_updates_status_and_metadata(self):
        fb = self.submit()
        dev = self.make_dev()
        self.client.force_login(dev)
        resp = self.client.post(f'/developer/feedback/{fb.reference_id}/', {
            'action': 'update',
            'status': 'IN_PROGRESS', 'priority': 'HIGH',
            'internal_title': 'Nav click handler missing',
            'internal_description': '', 'developer_notes': 'check onclick',
            'assigned_to': str(dev.pk), 'tags': 'nav, urgent',
            'estimated_complexity': 'SMALL', 'resolution_notes': ''})
        self.assertEqual(resp.status_code, 302)
        fb.refresh_from_db()
        self.assertEqual(fb.status, 'IN_PROGRESS')
        self.assertEqual(fb.dev_metadata.priority, 'HIGH')
        self.assertEqual(fb.dev_metadata.assigned_to, dev)
        self.assertEqual(set(fb.dev_metadata.tags), {'nav', 'urgent'})
        self.assertEqual(fb.title, 'Save button broken')  # original untouched
        # audit trail recorded
        self.assertTrue(FeedbackAuditLog.objects.filter(
            feedback=fb, action='STATUS').exists())
        # teacher got a notification
        self.assertTrue(self.teacher.notifications.filter(
            title__icontains=fb.reference_id).exists())

    def test_readonly_developer_cannot_edit(self):
        fb = self.submit()
        dev = self.make_dev(username='reader@x', write=False)
        self.client.force_login(dev)
        resp = self.client.post(f'/developer/feedback/{fb.reference_id}/', {
            'action': 'update', 'status': 'IMPLEMENTED', 'priority': 'LOW',
            'internal_title': '', 'internal_description': '', 'developer_notes': '',
            'assigned_to': '', 'tags': '', 'estimated_complexity': 'UNKNOWN',
            'resolution_notes': ''})
        self.assertEqual(resp.status_code, 302)
        fb.refresh_from_db()
        self.assertEqual(fb.status, 'SUBMITTED')  # unchanged

    def test_internal_comment_hidden_from_teacher(self):
        fb = self.submit()
        dev = self.make_dev()
        self.client.force_login(dev)
        self.client.post(f'/developer/feedback/{fb.reference_id}/', {
            'action': 'comment', 'body': 'internal thread', 'is_internal': 'on'})
        self.client.post(f'/developer/feedback/{fb.reference_id}/', {
            'action': 'comment', 'body': 'public reply'})
        self.assertEqual(fb.comments.count(), 2)

        self.enable_tester(self.teacher)
        self.client.force_login(self.teacher)
        resp = self.client.get(f'/feedback/my/{fb.reference_id}/')
        self.assertContains(resp, 'public reply')
        self.assertNotContains(resp, 'internal thread')

    def test_devin_task_export(self):
        fb = self.submit()
        dev = self.make_dev()
        self.client.force_login(dev)
        resp = self.client.get(
            f'/developer/feedback/{fb.reference_id}/task/?format=md')
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Devin Task', resp.content)
        self.assertIn(fb.title.encode(), resp.content)
        resp = self.client.get(
            f'/developer/feedback/{fb.reference_id}/task/?format=json')
        payload = resp.json()
        self.assertEqual(payload['reference_id'], fb.reference_id)
        # generating the task does NOT mark it implemented
        fb.refresh_from_db()
        self.assertEqual(fb.status, 'SUBMITTED')

    def test_token_management_superuser_only(self):
        dev = self.make_dev()
        self.client.force_login(dev)
        resp = self.client.get('/developer/feedback/tokens/')
        self.assertEqual(resp.status_code, 302)  # non-superuser denied
        self.client.force_login(self.site_admin)
        resp = self.client.get('/developer/feedback/tokens/')
        self.assertEqual(resp.status_code, 200)


class ApiTests(FeedbackBase):
    def setUp(self):
        super().setUp()
        self.token_obj, self.token = DeveloperApiToken.issue(
            name='devin', user=self.site_admin, can_write=True)
        self.ro_token_obj, self.ro_token = DeveloperApiToken.issue(
            name='devin-ro', user=self.site_admin, can_write=False)
        self.fb = self.submit()

    def _auth(self, token):
        return {'HTTP_AUTHORIZATION': f'Bearer {token}'}

    def test_no_token_unauthorized(self):
        self.assertEqual(
            self.client.get('/api/developer/feedback/').status_code, 401)
        self.assertEqual(
            self.client.get(
                f'/api/developer/feedback/{self.fb.reference_id}/').status_code, 401)

    def test_list_and_detail(self):
        resp = self.client.get('/api/developer/feedback/', **self._auth(self.token))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['count'], 1)
        self.assertEqual(
            data['results'][0]['reference_id'], self.fb.reference_id)

        resp = self.client.get(
            f'/api/developer/feedback/{self.fb.reference_id}/',
            **self._auth(self.token))
        detail = resp.json()
        self.assertEqual(detail['title'], 'Save button broken')
        self.assertEqual(detail['page_url'], '/dashboard/')

    def test_list_filters(self):
        self.submit(user=self.other_teacher, category='FEATURE')
        resp = self.client.get('/api/developer/feedback/?category=FEATURE',
                               **self._auth(self.token))
        self.assertEqual(resp.json()['count'], 1)
        resp = self.client.get(f'/api/developer/feedback/?school={self.school.pk}',
                               **self._auth(self.token))
        self.assertEqual(resp.json()['count'], 1)

    def test_patch_requires_write_scope(self):
        url = f'/api/developer/feedback/{self.fb.reference_id}/'
        resp = self.client.patch(
            url, json.dumps({'status': 'IN_PROGRESS'}),
            content_type='application/json', **self._auth(self.ro_token))
        self.assertEqual(resp.status_code, 403)

        resp = self.client.patch(
            url, json.dumps({'status': 'IN_PROGRESS', 'priority': 'CRITICAL'}),
            content_type='application/json', **self._auth(self.token))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.fb.refresh_from_db()
        self.assertEqual(self.fb.status, 'IN_PROGRESS')
        self.assertEqual(self.fb.dev_metadata.priority, 'CRITICAL')

    def test_comment_endpoint(self):
        resp = self.client.post(
            f'/api/developer/feedback/{self.fb.reference_id}/comments/',
            json.dumps({'body': 'investigating', 'is_internal': True}),
            content_type='application/json', **self._auth(self.token))
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(self.fb.comments.filter(is_internal=True).exists())

    def test_export(self):
        resp = self.client.get('/api/developer/feedback/export/',
                               **self._auth(self.token))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['count'], 1)
        resp = self.client.get('/api/developer/feedback/export/?format=markdown',
                               **self._auth(self.token))
        self.assertIn('Devin Task', resp.json()['document'])

    def test_task_endpoint(self):
        resp = self.client.get(
            f'/api/developer/feedback/{self.fb.reference_id}/task/',
            **self._auth(self.token))
        self.assertIn('Devin Task', resp.json()['markdown'])

    def test_expired_token_rejected(self):
        from django.utils import timezone
        self.token_obj.expires_at = timezone.now()
        self.token_obj.save()
        resp = self.client.get('/api/developer/feedback/',
                               **self._auth(self.token))
        self.assertEqual(resp.status_code, 401)

    def test_session_developer_can_read(self):
        dev = self.make_dev()
        self.client.force_login(dev)
        resp = self.client.get('/api/developer/feedback/')
        self.assertEqual(resp.status_code, 200)


class AdminTests(FeedbackBase):
    def test_manage_view_superuser_only(self):
        self.client.force_login(self.teacher)
        self.assertEqual(
            self.client.get('/admin/feedback/feedbackaccess/manage/').status_code, 302)
        self.client.force_login(self.site_admin)
        resp = self.client.get(
            f'/admin/feedback/feedbackaccess/manage/?school={self.school.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'teach@tst')

    def test_toggle_enable_disable(self):
        self.client.force_login(self.site_admin)
        url = '/admin/feedback/feedbackaccess/manage/toggle/'
        resp = self.client.post(url, {'user_id': self.teacher.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(FeedbackAccess.is_enabled(self.teacher))
        self.assertTrue(FeedbackAuditLog.objects.filter(
            action='ACCESS_ENABLED').exists())

        resp = self.client.post(url, {'user_id': self.teacher.pk})
        self.assertFalse(FeedbackAccess.is_enabled(self.teacher))
        self.assertTrue(FeedbackAuditLog.objects.filter(
            action='ACCESS_DISABLED').exists())

    def test_disabled_teacher_loses_access(self):
        access = self.enable_tester(self.teacher)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get('/feedback/my/').status_code, 200)
        access.enabled = False
        access.save()
        self.assertEqual(self.client.get('/feedback/my/').status_code, 302)
