"""Tests for the Certificate Management Portal (blueprint Certmanager.pdf v1.1)."""
import io
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from portal.models import (
    GradeCategory, GradeDefinition, School, StreamDefinition, Student, User,
)
from .models import (
    AssessmentCohort, AssessmentRecord, Certificate, CertificateBatch,
    LeavingCertificate,
    Discrepancy, OfficialTemplate, Signatory,
)
from .official import ensure_number, render_certificate_pdf, render_merged_pdf
from .leaving import eligibility


class CertBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Cert School', code='CRT01', approval_status='APPROVED', is_paid=True)
        self.admin = User.objects.create_user(
            username='admin@crt', password='password',
            role=User.Role.ADMIN, school=self.school)
        self.teacher = User.objects.create_user(
            username='teach@crt', password='password',
            role=User.Role.TEACHER, school=self.school)
        self.cat = GradeCategory.objects.create(name='Primary', code='PRI')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 6', sequence=6, category=self.cat)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East')
        self.student = Student.objects.create(
            school=self.school, first_name='Amina', last_name='K',
            admission_number='ADM001', grade=self.grade, stream=self.stream)
        self.student2 = Student.objects.create(
            school=self.school, first_name='Brian', last_name='M',
            admission_number='ADM002', grade=self.grade, stream=self.stream)
        self.template = OfficialTemplate.objects.create(
            school=self.school, name='Academic', category='ACADEMIC',
            code='ACH', title_text='APPRECIATION')
        self.sig = Signatory.objects.create(
            school=self.school, name='Jane Mwangi', title='Head Teacher')
        self.template.signatories.add(self.sig)

    def make_cert(self, **kw):
        defaults = dict(
            school=self.school, template=self.template, category='ACADEMIC',
            student=self.student, recipient_name='Amina K',
            admission_no='ADM001', issue_date=date(2026, 10, 11))
        defaults.update(kw)
        return Certificate.objects.create(**defaults)


class NumberingTests(CertBase):
    def test_number_format_and_sequence(self):
        c1, c2 = self.make_cert(), self.make_cert()
        n1, n2 = ensure_number(c1), ensure_number(c2)
        self.assertEqual(n1, 'SCH-2026-ACH-000001')
        self.assertEqual(n2, 'SCH-2026-ACH-000002')

    def test_number_globally_unique_across_schools(self):
        other = School.objects.create(name='Other', code='OTH', approval_status='APPROVED')
        tpl2 = OfficialTemplate.objects.create(
            school=other, name='Academic', category='ACADEMIC', code='ACH')
        mine = ensure_number(self.make_cert())
        theirs = ensure_number(Certificate.objects.create(
            school=other, template=tpl2, category='ACADEMIC',
            recipient_name='X Y', issue_date=date(2026, 10, 11)))
        self.assertNotEqual(mine, theirs)
        self.assertEqual(theirs, 'SCH-2026-ACH-000002')


class RenderTests(CertBase):
    def test_pdf_renders(self):
        cert = self.make_cert()
        cert.signatories.add(self.sig)
        data = render_certificate_pdf(cert, 'https://t.test')
        self.assertTrue(data.startswith(b'%PDF'))

    def test_custom_theme_renders(self):
        self.template.body_color = '#7C3AED'
        self.template.trim_color = '#F59E0B'
        self.template.accent_color = '#1E293B'
        self.template.title_color = '#0B2E63'
        self.template.name_color = '#7C3AED'
        self.template.title_font = 'Cinzel Decorative Bold'
        self.template.name_font = 'Great Vibes'
        self.template.body_font = 'Courier'
        self.template.save()
        data = render_certificate_pdf(self.make_cert(), 'https://t.test')
        self.assertTrue(data.startswith(b'%PDF'))

    def test_template_form_saves_theme(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('certificates:template_edit', args=[self.template.pk]), {
            'name': 'Academic', 'category': 'ACADEMIC', 'code': 'ACH',
            'title_text': 'APPRECIATION', 'wording': 'w {{award}}',
            'orientation': 'LANDSCAPE', 'palette': 'BLUE',
            'body_color': '#123456', 'name_color': '#654321',
            'title_font': 'Cinzel Decorative Bold', 'name_font': 'Pacifico',
            'body_font': 'Courier', 'is_active': 'on',
        })
        self.template.refresh_from_db()
        self.assertEqual(self.template.body_color, '#123456')
        self.assertEqual(self.template.name_font, 'Pacifico')
        self.assertEqual(self.template.palette, 'BLUE')

    def test_template_preview_draft(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse('certificates:template_preview_draft'), {
            'category': 'ACADEMIC', 'code': 'ACH', 'title_text': 'MERIT',
            'palette': 'GOLD', 'name_font': 'Lobster'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_merged_pdf(self):
        c1, c2 = self.make_cert(), self.make_cert()
        data = render_merged_pdf([c1, c2], 'https://t.test')
        self.assertTrue(data.startswith(b'%PDF'))
        self.assertGreater(len(data), 5000)


class LifecycleTests(CertBase):
    def test_full_lifecycle(self):
        cert = self.make_cert()
        self.client.force_login(self.admin)
        for action, status in [('submit', 'PENDING'), ('approve', 'APPROVED'),
                               ('issue', 'ISSUED')]:
            r = self.client.post(
                reverse('certificates:cert_action', args=[cert.pk, action]))
            cert.refresh_from_db()
            self.assertEqual(cert.status, status, action)
        r = self.client.post(
            reverse('certificates:cert_action', args=[cert.pk, 'revoke']),
            {'reason': 'Name typo'})
        cert.refresh_from_db()
        self.assertEqual(cert.status, 'REVOKED')
        self.assertEqual(cert.revoked_reason, 'Name typo')

    def test_revoke_requires_reason(self):
        cert = self.make_cert(status='APPROVED')
        self.client.force_login(self.admin)
        self.client.post(reverse('certificates:cert_action', args=[cert.pk, 'revoke']))
        cert.refresh_from_db()
        self.assertEqual(cert.status, 'APPROVED')

    def test_teacher_cannot_approve(self):
        cert = self.make_cert(status='PENDING')
        self.client.force_login(self.teacher)
        self.client.post(reverse('certificates:cert_action', args=[cert.pk, 'approve']))
        cert.refresh_from_db()
        self.assertEqual(cert.status, 'PENDING')

    def test_reissue_creates_linked_draft(self):
        cert = self.make_cert(status='ISSUED')
        self.client.force_login(self.admin)
        self.client.post(reverse('certificates:cert_reissue', args=[cert.pk]))
        cert.refresh_from_db()
        self.assertEqual(cert.status, 'REVOKED')
        new = Certificate.objects.get(reissued_from=cert)
        self.assertEqual(new.status, 'DRAFT')


class GeneratorTests(CertBase):
    def test_generate_single_submits_pending(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse('certificates:manage_generate'), {
            'template': self.template.pk, 'student_id': self.student.pk,
            'issue_date': '2026-10-11', 'submit': '1'})
        cert = Certificate.objects.get(student=self.student)
        self.assertEqual(cert.status, 'PENDING')
        self.assertEqual(cert.recipient_name, 'Amina K')
        self.assertIn(self.sig, cert.signatories.all())

    def test_bulk_by_stream_creates_batch(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse('certificates:manage_bulk'), {
            'stage': 'review', 'template': self.template.pk,
            'mode': 'stream', 'stream': self.stream.pk,
            'issue_date': '2026-10-11'})
        self.assertEqual(r.status_code, 200)
        r = self.client.post(reverse('certificates:manage_bulk'), {'stage': 'confirm'})
        batch = CertificateBatch.objects.get()
        self.assertEqual(batch.certificates.count(), 2)
        self.assertTrue(all(c.status == 'PENDING' for c in batch.certificates.all()))

    def test_batch_approve(self):
        batch = CertificateBatch.objects.create(
            school=self.school, template=self.template, created_by=self.admin)
        self.make_cert(batch=batch, status='PENDING')
        self.client.force_login(self.admin)
        self.client.post(reverse('certificates:batch_approve', args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'APPROVED')
        self.assertEqual(batch.certificates.first().status, 'APPROVED')


class VerifyTests(CertBase):
    def test_verify_valid_and_revoked(self):
        cert = self.make_cert(status='ISSUED')
        ensure_number(cert)
        r = self.client.get(reverse('certificates:verify', args=[cert.qr_token]))
        self.assertContains(r, 'VALID')
        self.assertContains(r, 'Amina K')
        cert.status = 'REVOKED'
        cert.save()
        r = self.client.get(reverse('certificates:verify', args=[cert.qr_token]))
        self.assertContains(r, 'REVOKED')

    def test_verify_by_number_and_unknown(self):
        cert = self.make_cert(status='ISSUED')
        ensure_number(cert)
        r = self.client.get(reverse('certificates:verify_lookup') + f'?number={cert.number}')
        self.assertContains(r, 'VALID')
        r = self.client.get(reverse('certificates:verify', args=['NOPE123']))
        self.assertContains(r, 'Not found')


class RegistryTests(CertBase):
    def setUp(self):
        super().setUp()
        self.cohort = AssessmentCohort.objects.create(
            school=self.school, level='KPSEA', year=2026, grade=self.grade)
        self.record = AssessmentRecord.objects.create(
            school=self.school, cohort=self.cohort, student=self.student,
            learner_name='Amina K', index_no='123456',
            admission_no='ADM001', stream_label='East')

    def test_receive_verify_issue_lifecycle(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('certificates:cohort_receive',
                                 args=['KPSEA', self.cohort.pk]),
                         {'records': [self.record.pk]})
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'RECEIVED')

        self.client.post(reverse('certificates:cohort_verify',
                                 args=['KPSEA', self.cohort.pk]),
                         {'records': [self.record.pk]})
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'VERIFIED')

        self.client.post(reverse('certificates:record_issue',
                                 args=['KPSEA', self.record.pk]),
                         {'collector_name': 'Mrs K', 'collector_relation': 'Mother'})
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'ISSUED')
        self.assertEqual(self.record.collector_name, 'Mrs K')

    def test_verify_flags_name_mismatch(self):
        self.record.status = 'RECEIVED'
        self.record.learner_name = 'Wrong Name'
        self.record.save()
        self.client.force_login(self.admin)
        self.client.post(reverse('certificates:cohort_verify',
                                 args=['KPSEA', self.cohort.pk]),
                         {'records': [self.record.pk]})
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, 'RECEIVED')
        self.assertTrue(self.record.discrepancies.exists())

    def test_replacement_flow(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('certificates:record_replace_request',
                                 args=['KPSEA', self.record.pk]),
                         {'reason': 'Lost in transit'})
        self.record.refresh_from_db()
        self.assertTrue(self.record.replacement_requested)
        self.client.post(reverse('certificates:record_replace_approve',
                                 args=['KPSEA', self.record.pk]))
        new = AssessmentRecord.objects.get(replaces=self.record)
        self.assertTrue(new.is_replacement)
        self.assertEqual(new.status, 'REGISTERED')

    def test_module_dashboard_renders(self):
        self.client.force_login(self.admin)
        r = self.client.get(reverse('certificates:module_dashboard', args=['KPSEA']))
        self.assertEqual(r.status_code, 200)


class PermissionTests(CertBase):
    def test_manage_pages_require_staff(self):
        r = self.client.get(reverse('certificates:manage_dashboard'))
        self.assertEqual(r.status_code, 302)  # redirects to login

    def test_teacher_sees_dashboard_but_not_admin_actions(self):
        self.client.force_login(self.teacher)
        r = self.client.get(reverse('certificates:manage_dashboard'))
        self.assertEqual(r.status_code, 200)
        r = self.client.get(reverse('certificates:template_new'))
        self.assertNotEqual(r.status_code, 200)  # admin_required redirects

class LeavingCertTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='LC', code='LC1', approval_status='APPROVED', is_paid=True)
        self.admin = User.objects.create_user(username='a@lc', password='x', role='ADMIN', school=self.school)
        g = GradeDefinition.objects.create(school=self.school, name='Grade 6', sequence=6)
        self.stu = Student.objects.create(school=self.school, first_name='Wan', last_name='Mwangi',
            admission_number='L1', grade=g, assessment_number='K001',
            date_of_birth='2014-01-01')
        self.client.force_login(self.admin)

    def test_generate_and_issue_flow(self):
        r = self.client.post('/certificates/leaving/KPSEA/generate/', {'student_ids': [self.stu.id]})
        self.assertEqual(r.status_code, 302)
        cert = LeavingCertificate.objects.get(student=self.stu)
        self.assertEqual(cert.status, 'DRAFT')
        # edit -> pending
        self.client.post(f'/certificates/leaving/certs/{cert.pk}/edit/', {'learner_name': 'WAN MWANGI', 'cc_report': 'Good'})
        cert.refresh_from_db(); self.assertEqual(cert.status, 'PENDING')
        # approve requires head — admin lacks admin_role -> denied
        self.client.post(f'/certificates/leaving/certs/{cert.pk}/approve/')
        cert.refresh_from_db(); self.assertEqual(cert.status, 'PENDING')

    def test_preview_pdf_renders(self):
        cert = LeavingCertificate.objects.create(
            school=self.school, student=self.stu, kind='KPSEA',
            serial_no='KPSEA-1', assessment_no='K001',
            payload={'learner_name': 'WAN MWANGI'})
        r = self.client.get(f'/certificates/leaving/certs/{cert.pk}/preview/')
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_bulk_details_upload_updates_missing_fields_csv(self):
        grade9 = GradeDefinition.objects.create(
            school=self.school, name='Grade 9', sequence=9)
        learner = Student.objects.create(
            school=self.school, first_name='', last_name='',
            admission_number='KJ1', grade=grade9)
        other_school = School.objects.create(
            name='Other LC', code='LC2', approval_status='APPROVED')
        other_grade = GradeDefinition.objects.create(
            school=other_school, name='Grade 9', sequence=9)
        outsider = Student.objects.create(
            school=other_school, first_name='', last_name='',
            admission_number='KJ1', grade=other_grade)

        dashboard = self.client.get(reverse('certificates:leaving', args=['KJSEA']))
        self.assertContains(dashboard, 'Bulk upload missing details')

        upload = SimpleUploadedFile(
            'details.csv',
            b'admission_number,first_name,last_name,date_of_birth,assessment_number,upi\n'
            b'KJ1,John,Kinoo,31/01/2014,KJSEA001,UPI001\n',
            content_type='text/csv')
        response = self.client.post(
            reverse('certificates:leaving_details_upload', args=['KJSEA']),
            {'details_file': upload})
        self.assertEqual(response.status_code, 302)

        learner.refresh_from_db()
        self.assertEqual(learner.first_name, 'John')
        self.assertEqual(learner.last_name, 'Kinoo')
        self.assertEqual(learner.date_of_birth, date(2014, 1, 31))
        self.assertEqual(learner.assessment_number, 'KJSEA001')
        self.assertEqual(learner.upi, 'UPI001')
        self.assertEqual(eligibility(learner, 'KJSEA')[0], [])

        self.client.post(reverse('certificates:leaving_generate', args=['KJSEA']),
                         {'student_ids': [learner.id]})
        cert = LeavingCertificate.objects.get(student=learner, kind='KJSEA')
        self.assertEqual(cert.assessment_no, 'KJSEA001')
        self.assertEqual(cert.upi, 'UPI001')

        outsider.refresh_from_db()
        self.assertEqual(outsider.first_name, '')
        self.assertIsNone(outsider.date_of_birth)

    def test_bulk_details_upload_reads_xlsx(self):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Admission No', 'Assessment No', 'UPI'])
        ws.append(['L1', 'K002', 'UPI-L1'])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        upload = SimpleUploadedFile(
            'details.xlsx', buf.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response = self.client.post(
            reverse('certificates:leaving_details_upload', args=['KPSEA']),
            {'details_file': upload})
        self.assertEqual(response.status_code, 302)
        self.stu.refresh_from_db()
        self.assertEqual(self.stu.assessment_number, 'K002')
        self.assertEqual(self.stu.upi, 'UPI-L1')

    def test_bulk_details_upload_rejects_invalid_date_row(self):
        original_name = self.stu.first_name
        upload = SimpleUploadedFile(
            'details.csv',
            b'admission_number,first_name,date_of_birth\n'
            b'L1,Changed,31-02-2014\n',
            content_type='text/csv')
        response = self.client.post(
            reverse('certificates:leaving_details_upload', args=['KPSEA']),
            {'details_file': upload})
        self.assertEqual(response.status_code, 302)
        self.stu.refresh_from_db()
        self.assertEqual(self.stu.first_name, original_name)
