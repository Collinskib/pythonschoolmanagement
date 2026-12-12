"""Regression tests for the feedback-sync batch:
FB-2026-00123 sections nav on article pages,
FB-45 Gazette→Blog rename, FB-44 /news/ pagination,
FB-25 class-picker learner endpoint, FB-19 freemail suppression,
FB-18 certificate logo containment / photo box / real emblem."""
import datetime
import io

import os

from django.conf import settings
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from assessments.models import generate_exam_pin
from elections.models import Election, VoterCode
from portal.models import (
    BlogCategory, BlogPost, GradeCategory, GradeDefinition, School,
    SchoolBranding, StreamDefinition, Student, SupportStaffProfile, User,
)
from portal.models_portals import AdmissionApplication, PortalAccount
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


class LockedSidebarMenuTests(TestCase):
    """FB-2026-00195 — desktop locked sidebar keeps a hamburger and explains clicks."""

    def setUp(self):
        self.school = _school('FB195')
        self.admin = User.objects.create_user(
            username='admin@fb195', password='x', role=User.Role.ADMIN,
            school=self.school)
        self.client.force_login(self.admin)

    def test_news_nav_has_lock_tooltip_and_desktop_hamburger_logic(self):
        resp = self.client.get(reverse('portal:blog_home'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="menu-lock-tip"')
        self.assertContains(resp, 'data-message="Side menu is locked"')
        self.assertContains(resp, 'role="status"')
        content = resp.content.decode()
        self.assertIn("menuToggle.classList.remove('menu-open');", content)
        self.assertIn('function mwShowMenuLockTip()', content)
        self.assertIn('mwShowMenuLockTip();', content)
        self.assertNotIn("menuToggle.classList.add('menu-open');", content)


class BlogDetailSectionsNavTests(TestCase):
    """FB-2026-00123: the nw-sections nav must appear on article pages too."""

    def setUp(self):
        self.cat = BlogCategory.objects.create(name='Updates', slug='updates')
        self.other = BlogCategory.objects.create(name='Guides', slug='guides')
        BlogPost.objects.create(
            title='Post', slug='post-1', category=self.cat,
            content='Body', summary='Sum',
            status=BlogPost.Status.PUBLISHED)
        BlogPost.objects.create(
            title='Guide', slug='guide-1', category=self.other,
            content='Body', summary='Sum',
            status=BlogPost.Status.PUBLISHED)

    def test_detail_page_shows_sections_nav(self):
        resp = self.client.get(
            reverse('portal:blog_detail', kwargs={'slug': 'post-1'}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'class="nw-sections"')
        self.assertContains(resp, reverse('portal:blog_home'))
        self.assertContains(
            resp, reverse('portal:blog_category', kwargs={'slug': 'guides'}))
        self.assertIn('categories', resp.context)

    def test_detail_nav_marks_current_category(self):
        resp = self.client.get(
            reverse('portal:blog_detail', kwargs={'slug': 'post-1'}))
        self.assertEqual(resp.status_code, 200)
        updates_url = reverse('portal:blog_category', kwargs={'slug': 'updates'})
        self.assertContains(resp, f'href="{updates_url}" aria-current="page"')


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
    def test_configured_email_is_shown(self):
        for addr in ('mrkariuki@gmail.com', 'office@mwalimuease.ac.ke',
                     'teacher@outlook.com', 't@proton.me'):
            self.assertEqual(_public_email(addr), addr)

    def test_invalid_email_is_suppressed(self):
        for addr in ('', 'not-an-email', 'missing-at-sign.com'):
            self.assertEqual(_public_email(addr), '')

    def test_admin_line_shows_gmail(self):
        school = School(name='S', code='S1', contact_email='boss@gmail.com',
                        phone='0700')
        self.assertIn('boss@gmail.com', _admin_line(school))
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


# ----------------------------------------------------------------------
# FB-2026-00086..00093 batch — letters one page, stamp size, nav links,
# student/staff credentials, harmonized PIN logins.
# ----------------------------------------------------------------------
def _stamp_file():
    """Write a real PNG stamp under MEDIA_ROOT so reportlab can read it."""
    rel = os.path.join('stamps', 'test_stamp.png')
    path = os.path.join(settings.MEDIA_ROOT, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new('RGBA', (400, 400), (200, 30, 30, 255)).save(path)
    return rel


class FBBaseCase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Feedback School", code="FB001",
            approval_status=School.ApprovalStatus.APPROVED, is_paid=True)
        self.admin = User.objects.create_user(
            username="admin@fb001", password="password",
            role=User.Role.ADMIN, school=self.school)
        self.client.force_login(self.admin)
        self.category = GradeCategory.objects.create(name="Junior School", code="JSS")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 7", sequence=7, category=self.category)


class AdmissionLetterTests(FBBaseCase):
    def _application(self):
        return AdmissionApplication.objects.create(
            school=self.school, first_name="Amani", last_name="Otieno",
            guardian_name="Guardian", guardian_phone="0700000000",
            grade_sought=self.grade, status='OFFERED')

    def _page_count(self, resp):
        from pypdf import PdfReader
        return len(PdfReader(io.BytesIO(resp.content)).pages)

    def test_letter_is_one_page(self):
        app = self._application()
        resp = self.client.get(reverse('portal:admission_letter_pdf', args=[app.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._page_count(resp), 1)

    def test_letter_with_stamp_is_one_page(self):
        """The old 104mm stamp pushed the letter onto a second page (FB-93)."""
        branding = SchoolBranding.objects.create(school=self.school)
        branding.school_stamp.name = _stamp_file()
        branding.save()
        app = self._application()
        resp = self.client.get(reverse('portal:admission_letter_pdf', args=[app.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._page_count(resp), 1)

    def test_blank_letter_is_one_page(self):
        branding = SchoolBranding.objects.create(school=self.school)
        branding.school_stamp.name = _stamp_file()
        branding.save()
        app = self._application()
        resp = self.client.get(
            reverse('portal:admission_letter_pdf', args=[app.pk]) + '?blank=1')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._page_count(resp), 1)


class NavLinkTests(FBBaseCase):
    def test_admin_nav_has_library_letters_and_reminder_slips(self):
        resp = self.client.get(reverse('portal:dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse('portal:library_letter'))
        self.assertContains(resp, reverse('portal:fee_reminder_slips_pdf'))
        self.assertContains(resp, reverse('assessments:learner_pins'))
        self.assertContains(resp, reverse('portal:staff_credentials'))

    def test_library_letter_page_renders(self):
        resp = self.client.get(reverse('portal:library_letter'))
        self.assertIn(resp.status_code, (200, 302))

    def test_reminder_slips_pdf_renders(self):
        resp = self.client.get(reverse('portal:fee_reminder_slips_pdf'))
        self.assertIn(resp.status_code, (200, 302))


class StudentCredentialTests(FBBaseCase):
    def test_add_student_issues_portal_pin(self):
        resp = self.client.post(reverse('portal:add_student'), {
            'first_name': 'Baraka', 'last_name': 'Kimani',
            'gender': 'M', 'admission_number': 'FB100',
            'grade_id': self.grade.id,
        })
        self.assertEqual(resp.status_code, 302)
        student = Student.objects.get(admission_number='FB100')
        self.assertTrue(student.exam_pin_hash)
        self.assertIsNotNone(student.exam_pin_issued_at)


class StaffCredentialTests(FBBaseCase):
    def _staff(self, username="bursar1", ops_role='BURSAR', revoked=False):
        from django.utils import timezone
        user = User.objects.create_user(
            username=username, password="password",
            role=User.Role.SUPPORT_STAFF, school=self.school)
        profile = SupportStaffProfile.objects.create(
            school=self.school, user=user, full_name="Bursar One",
            role="Bursar", ops_role=ops_role, phone_number="0700000000",
            revoked_at=timezone.now() if revoked else None)
        return user, profile

    def test_generate_credentials_creates_portal_accounts(self):
        user, _ = self._staff()
        resp = self.client.post(reverse('portal:staff_credentials'), follow=True)
        self.assertEqual(resp.status_code, 200)
        account = PortalAccount.objects.get(school=self.school, user=user)
        self.assertTrue(account.pin_hash)
        self.assertEqual(account.status, PortalAccount.Status.ACTIVE)
        self.assertIn('staff_pin_batch', self.client.session)
        self.assertContains(resp, 'staff_credentials_print')

    def test_skips_revoked_and_unroled_staff(self):
        user, _ = self._staff(username="gone", revoked=True)
        user2, _ = self._staff(username="norole", ops_role='')
        self.client.post(reverse('portal:staff_credentials'))
        self.assertFalse(PortalAccount.objects.filter(user__in=[user, user2]).exists())

    def test_credentials_print_consumes_batch(self):
        user, _ = self._staff()
        self.client.post(reverse('portal:staff_credentials'))
        resp = self.client.get(reverse('portal:staff_credentials_print'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'bursar1')
        resp = self.client.get(reverse('portal:staff_credentials_print'))
        self.assertEqual(resp.status_code, 302)

    def test_non_admin_denied(self):
        teacher = User.objects.create_user(
            username="t1", password="pw", role=User.Role.TEACHER, school=self.school)
        self.client.force_login(teacher)
        resp = self.client.get(reverse('portal:staff_credentials'))
        self.assertEqual(resp.status_code, 302)


class SupportPinLoginTests(TestCase):
    """Login page Support tab — school code + username + PIN (FB-2026-00092)."""
    def setUp(self):
        self.school = School.objects.create(
            name="PIN School", code="PIN01",
            approval_status=School.ApprovalStatus.APPROVED)
        self.user = User.objects.create_user(
            username="sec1", password="secretpw",
            role=User.Role.SUPPORT_STAFF, school=self.school)
        SupportStaffProfile.objects.create(
            school=self.school, user=self.user, full_name="Sec Retary",
            role="Secretary", ops_role='SECRETARY', phone_number="0700000000")
        self.account = PortalAccount.objects.create(
            school=self.school, user=self.user, portal_role='SECRETARY')
        self.account.set_pin('4455')
        self.account.save()

    def _post(self, **kw):
        data = {'login_type': 'support_staff', 'school_code': 'PIN01',
                'username': 'sec1', 'password': '4455'}
        data.update(kw)
        return self.client.post(reverse('portal:login'), data)

    def test_pin_login_redirects_to_ops_dashboard(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('staffops:dashboard'))

    def test_wrong_pin_rejected(self):
        resp = self._post(password='9999')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('mode=support', resp.url)

    def test_wrong_school_code_rejected(self):
        resp = self._post(school_code='OTHER')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('mode=support', resp.url)

    def test_legacy_password_fallback(self):
        resp = self._post(password='secretpw')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('portal:support_staff_home'))


class ElectionPinGateTests(FBBaseCase):
    def setUp(self):
        super().setUp()
        self.client.logout()
        self.student = Student.objects.create(
            school=self.school, first_name="Voter", last_name="One",
            admission_number="VO1", grade=self.grade)
        self.pin = generate_exam_pin()
        self.student.set_exam_pin(self.pin)
        self.student.save(update_fields=['exam_pin_hash'])
        self.election = Election.objects.create(
            school=self.school, title="Prefects", status=Election.Status.OPEN)
        self.vc = VoterCode.objects.create(
            school=self.school, election=self.election,
            student=self.student, code=VoterCode.generate_code())

    def _booth(self, **kw):
        return self.client.post(
            reverse('vote_booth', args=[self.election.ensure_vote_token()]), kw)

    def test_voter_code_still_works(self):
        resp = self._booth(code=self.vc.code)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('elections:ballot', args=[self.election.pk]))

    def test_admission_plus_pin_resolves_voter_code(self):
        resp = self._booth(admission_number='VO1', pin=self.pin)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('elections:ballot', args=[self.election.pk]))

    def test_wrong_pin_rejected(self):
        resp = self._booth(admission_number='VO1', pin='0000')
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('vote_code_id', self.client.session)
