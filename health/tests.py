from datetime import date, timedelta

from unittest import mock

from django.test import TestCase
from django.urls import reverse

from portal.models import (
    GradeDefinition, OpsRole, School, SchoolBranding, StreamDefinition, Student,
    SupportStaffProfile, User,
)

from .models import (
    ClinicSupply, HealthRecord, Immunization, MedicalProfile, MedicationLog, Vital,
)


class HealthBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(code='H01', name='Health School',
                                            approval_status='APPROVED')
        self.other = School.objects.create(code='H02', name='Other School',
                                           approval_status='APPROVED')
        self.admin = User.objects.create_user(username='h_admin', password='x',
                                              role='ADMIN', school=self.school)
        self.parent = User.objects.create_user(username='h_parent', password='x',
                                               role='PARENT', school=self.school)
        grade = GradeDefinition.objects.create(school=self.school, name='Grade 4', sequence=4)
        stream = StreamDefinition.objects.create(school=self.school, grade=grade, name='A')
        self.student = Student.objects.create(
            school=self.school, first_name='Amina', last_name='Kamau',
            admission_number='ADM-1', grade=grade, stream=stream)


class HealthRecordTests(HealthBase):
    def test_login_required(self):
        self.assertNotEqual(self.client.get(reverse('health:dashboard')).status_code, 200)

    def test_parent_blocked(self):
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(reverse('health:dashboard')).status_code, 302)

    def test_dashboard_and_lists_load(self):
        self.client.force_login(self.admin)
        for url in ['health:dashboard', 'health:records', 'health:vitals',
                    'health:profiles', 'health:medications', 'health:supplies',
                    'health:immunizations']:
            self.assertEqual(self.client.get(reverse(url)).status_code, 200, url)

    def test_create_record(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse('health:record_new'), {
            'student': self.student.pk, 'record_type': 'INJURY', 'severity': 'SEVERE',
            'complaint': 'Broken arm', 'outcome': 'REFERRED',
            'hospital_name': 'KNH', 'parent_notified': 'on',
            'incident_at': '2026-02-02T10:00',
        })
        self.assertEqual(r.status_code, 302)
        rec = HealthRecord.objects.get(student=self.student)
        self.assertEqual(rec.hospital_name, 'KNH')
        self.assertIsNotNone(rec.notified_at)
        self.assertTrue(rec.is_active_case or rec.outcome == 'REFERRED')

    def test_record_detail_and_edit(self):
        rec = HealthRecord.objects.create(school=self.school, student=self.student,
                                          complaint='Fever')
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(
            reverse('health:record_detail', args=[rec.pk])).status_code, 200)
        self.client.post(reverse('health:record_edit', args=[rec.pk]), {
            'record_type': 'ILLNESS', 'severity': 'MILD', 'outcome': 'RECOVERED',
            'complaint': 'Fever resolved', 'incident_at': '2026-02-02T10:00',
        })
        rec.refresh_from_db()
        self.assertEqual(rec.outcome, 'RECOVERED')

    def test_school_isolation(self):
        rec = HealthRecord.objects.create(school=self.other, student=self.student,
                                          complaint='X')
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(
            reverse('health:record_detail', args=[rec.pk])).status_code, 404)

    def test_record_pdf_downloads_branded_pdf(self):
        """FB-2026-00187 — one health record can be downloaded as an official PDF."""
        rec = HealthRecord.objects.create(
            school=self.school, student=self.student, complaint='Fever',
            symptoms='High temperature', treatment_provided='Rest and fluids',
            attended_by='Nurse Mary')
        Vital.objects.create(
            school=self.school, student=self.student, record=rec,
            temperature_c='38.2', pulse_bpm=96)
        self.client.force_login(self.admin)
        with mock.patch('portal.pdf_brand.add_pdf_watermark_and_footer') as watermark:
            resp = self.client.get(reverse('health:record_pdf', args=[rec.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertTrue(resp.content.startswith(b'%PDF'))
        self.assertIn('health_record_ADM-1', resp['Content-Disposition'])
        self.assertTrue(watermark.called)
        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn('OFFICIAL HEALTH RECORD', text)
        self.assertIn('Amina Kamau', text)
        self.assertIn('Fever', text)


    def test_record_pdf_signature_strip_is_nurse_and_head_not_generator(self):
        """FB-2026-00200 — health PDFs are signed by the nurse and head of
        institution, not whichever admin generated the document."""
        nurse_user = User.objects.create_user(
            username='nurse@h01', password='x', role='SUPPORT_STAFF',
            school=self.school)
        SupportStaffProfile.objects.create(
            school=self.school, user=nurse_user, full_name='Mary Nurse',
            role='Nurse', ops_role=OpsRole.NURSE, phone_number='+254700000002')
        SchoolBranding.objects.create(
            school=self.school, head_name='Jane Principal')
        rec = HealthRecord.objects.create(
            school=self.school, student=self.student, complaint='Fever',
            attended_by='Fallback Nurse')

        self.client.force_login(self.admin)
        resp = self.client.get(reverse('health:record_pdf', args=[rec.pk]))
        self.assertEqual(resp.status_code, 200)
        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn('Mary Nurse — Nurse', text)
        self.assertIn('Jane Principal — Head of Institution', text)
        self.assertNotIn('h_admin — Generated By', text)

    def test_record_pdf_nurse_signature_falls_back_to_attended_by(self):
        """Schools without a designated nurse still get the attending nurse's
        name in the nurse signature column."""
        rec = HealthRecord.objects.create(
            school=self.school, student=self.student, complaint='Fever',
            attended_by='Fallback Nurse')
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('health:record_pdf', args=[rec.pk]))
        self.assertEqual(resp.status_code, 200)
        from io import BytesIO
        from pypdf import PdfReader
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(resp.content)).pages)
        self.assertIn('Fallback Nurse — Nurse', text)

    def test_record_pdf_links_and_permissions(self):
        rec = HealthRecord.objects.create(
            school=self.school, student=self.student, complaint='Fever')
        self.client.force_login(self.admin)
        page = self.client.get(reverse('health:records'))
        self.assertContains(page, reverse('health:record_pdf', args=[rec.pk]))
        detail = self.client.get(reverse('health:record_detail', args=[rec.pk]))
        self.assertContains(detail, 'Download PDF')

        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(
            reverse('health:record_pdf', args=[rec.pk])).status_code, 302)

    def test_record_pdf_school_isolation(self):
        rec = HealthRecord.objects.create(
            school=self.other, student=self.student, complaint='X')
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(
            reverse('health:record_pdf', args=[rec.pk])).status_code, 404)

    def test_vital_new(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse('health:vital_new'), {
            'student': self.student.pk, 'temperature_c': '37.4', 'pulse_bpm': '88',
            'weight_kg': '30.5'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Vital.objects.get(student=self.student).temperature_c, __import__("decimal").Decimal("37.4"))

    def test_profile_upsert(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('health:profiles'), {
            'student': self.student.pk, 'blood_group': 'O+',
            'allergies': 'Peanuts', 'chronic_conditions': 'Asthma'})
        self.assertEqual(MedicalProfile.objects.get(student=self.student).allergies,
                         'Peanuts')

    def test_medication_log(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('health:medication_new'), {
            'student': self.student.pk, 'medication_name': 'Ibuprofen', 'dosage': '200mg'})
        self.assertEqual(MedicationLog.objects.count(), 1)

    def test_supply_add_and_adjust(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('health:supply_new'),
                         {'name': 'Plasters', 'quantity': '10', 'reorder_level': '15'})
        item = ClinicSupply.objects.get(name='Plasters')
        self.assertTrue(item.is_low)
        self.client.post(reverse('health:supply_edit', args=[item.pk]), {'adjust': '20'})
        item.refresh_from_db()
        self.assertEqual(float(item.quantity), 30.0)
        self.assertFalse(item.is_low)

    def test_immunization_new(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('health:immunization_new'), {
            'student': self.student.pk, 'vaccine': 'Measles', 'dose': 'Dose 2',
            'given_on': '2026-01-15', 'next_due': '2026-06-01'})
        self.assertEqual(Immunization.objects.count(), 1)

    def test_dashboard_counts(self):
        HealthRecord.objects.create(
            school=self.school, student=self.student, severity='CRITICAL',
            follow_up_required=True, follow_up_date=date.today() + timedelta(days=1))
        self.client.force_login(self.admin)
        r = self.client.get(reverse('health:dashboard'))
        self.assertContains(r, 'Critical alerts')
