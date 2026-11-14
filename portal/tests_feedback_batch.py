"""Regression tests for the feedback-sync batch:
FB-45 Gazette→Blog rename, FB-44 /news/ pagination,
FB-25 class-picker learner endpoint, FB-19 freemail suppression,
FB-18 certificate logo containment / photo box / real emblem."""
import datetime
import io

from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from portal.models import (
    BlogCategory, BlogPost, GradeCategory, GradeDefinition, School,
    StreamDefinition, Student, User,
)
from portal.progress_pdf import _admin_line, _public_email


def _school(code='FBS1'):
    return School.objects.create(
        name='Feedback School', code=code,
        approval_status=School.ApprovalStatus.APPROVED)


class BlogHomeTests(TestCase):
    def setUp(self):
        self.cat = BlogCategory.objects.create(name='Updates')
        for i in range(12):
            BlogPost.objects.create(
                title=f'Post {i:02d}', slug=f'post-{i:02d}', category=self.cat,
                content='Body', summary='Sum',
                status=BlogPost.Status.PUBLISHED)

    def test_homepage_paginates_and_shows_pager(self):
        resp = self.client.get(reverse('portal:blog_home'))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['is_paginated'])
        self.assertEqual(resp.context['page_obj'].number, 1)
        self.assertIsNotNone(resp.context['lead_post'])
        self.assertEqual(len(resp.context['index_posts']), 9)
        self.assertContains(resp, 'nw-pager')

    def test_page_two_has_no_lead_story(self):
        resp = self.client.get(reverse('portal:blog_home'), {'page': 2})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.context['lead_post'])
        self.assertEqual(len(resp.context['index_posts']), 2)

    def test_public_copy_says_blog_not_gazette(self):
        urls = [
            reverse('portal:blog_home'),
            reverse('portal:blog_category', kwargs={'slug': self.cat.slug}),
            reverse('portal:blog_detail', kwargs={'slug': 'post-00'}),
        ]
        for url in urls:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200)
            self.assertNotContains(resp, 'Gazette')
            self.assertNotContains(resp, 'gazette')


class ProgressStudentOptionsTests(TestCase):
    def setUp(self):
        self.school = _school()
        self.admin = User.objects.create_user(
            username='a@fbs', password='x', role=User.Role.ADMIN,
            school=self.school)
        cat = GradeCategory.objects.create(name='J', code='J-FB')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='G9', sequence=9, category=cat)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='E')
        self.student = Student.objects.create(
            school=self.school, first_name='Jane', last_name='Doe',
            admission_number='F001', gender='F',
            grade=self.grade, stream=self.stream)
        self.alumnus = Student.objects.create(
            school=self.school, first_name='Old', last_name='Boy',
            admission_number='F002', gender='M', grade=self.grade,
            is_alumni=True)
        # cross-tenant noise
        other_school = _school('FBS2')
        Student.objects.create(
            school=other_school, first_name='Nosy', last_name='Neighbour',
            admission_number='X001', gender='F')
        self.client.force_login(self.admin)

    def _get(self, **params):
        return self.client.get(
            reverse('portal:progress_student_options'), params)

    def test_grade_filter_returns_active_learners_only(self):
        data = self._get(grade_id=self.grade.pk).json()['students']
        adms = {s['adm'] for s in data}
        self.assertEqual(adms, {'F001'})  # alumnus + other-school excluded

    def test_stream_filter(self):
        data = self._get(stream_id=self.stream.pk).json()['students']
        self.assertEqual([s['adm'] for s in data], ['F001'])
        self.assertIn('G9 E', data[0]['cls'])

    def test_no_filter_returns_empty(self):
        self.assertEqual(self._get().json()['students'], [])

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self._get(grade_id=self.grade.pk).status_code, 302)

    def test_progress_page_renders_picker(self):
        resp = self.client.get(reverse('portal:progress_report'),
                               {'type': 'student'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'pickGrade')
        self.assertContains(resp, 'pickStudent')
        self.assertContains(resp, 'Or pick from a class')


class FreemailHeaderTests(TestCase):
    def test_personal_freemail_is_suppressed(self):
        for addr in ('mrkariuki@gmail.com', 'x@YAHOO.COM',
                     'teacher@outlook.com', 't@proton.me'):
            self.assertEqual(_public_email(addr), '')

    def test_institutional_domain_survives(self):
        self.assertEqual(
            _public_email('office@mwalimuease.ac.ke'),
            'office@mwalimuease.ac.ke')

    def test_admin_line_omits_gmail(self):
        school = School(name='S', code='S1', contact_email='boss@gmail.com',
                        phone='0700')
        self.assertNotIn('gmail', _admin_line(school))
        school.contact_email = 'info@school.ac.ke'
        self.assertIn('info@school.ac.ke', _admin_line(school))


class CertificateRenderTests(TestCase):
    def setUp(self):
        self.school = _school('FBC1')
        from certificates.models import OfficialTemplate
        self.template = OfficialTemplate.objects.create(
            school=self.school, name='T', code='TST',
            title_text='Appreciation',
            wording='has completed {{award}} on {{date}}.')

    def test_wide_logo_is_contained_not_cropped(self):
        """FB-18: a non-square logo must fit inside the badge circle —
        transparent letterbox above/below, full width visible."""
        from certificates.official import _contain_circle
        img = Image.new('RGBA', (400, 120), (30, 60, 150, 255))
        buf = io.BytesIO()
        img.save(buf, 'PNG')
        out = _contain_circle(io.BytesIO(buf.getvalue()), 200)
        bbox = out.getchannel('A').getbbox()
        # visible logo spans the inner content width, letterboxed height
        self.assertGreater(bbox[2] - bbox[0], int(200 * 0.85))
        self.assertLess(bbox[3] - bbox[1], int(200 * 0.6))

    def test_certificate_renders_with_photo(self):
        from certificates.models import Certificate
        from certificates.official import render_certificate_pdf
        photo = Image.new('RGB', (300, 400), (200, 150, 100))
        buf = io.BytesIO()
        photo.save(buf, 'JPEG')
        cert = Certificate(
            school=self.school, template=self.template,
            recipient_name='Chepkorir Faith', award_line='Grade 9',
            issue_date=datetime.date.today())
        cert.photo = ContentFile(buf.getvalue(), name='p.jpg')
        data = render_certificate_pdf(cert, 'https://example.com')
        self.assertTrue(data.startswith(b'%PDF'))

    def test_certificate_renders_without_photo_or_logo(self):
        from certificates.models import Certificate
        from certificates.official import render_certificate_pdf
        cert = Certificate(
            school=self.school, template=self.template,
            recipient_name='Jane Doe',
            issue_date=datetime.date.today())
        data = render_certificate_pdf(cert, 'https://example.com')
        self.assertTrue(data.startswith(b'%PDF'))
