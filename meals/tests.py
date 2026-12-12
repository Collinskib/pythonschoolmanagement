from datetime import date

from django.test import TestCase
from django.urls import reverse

from portal.models import (
    AcademicTerm, GradeDefinition, School, StreamDefinition, Student, User,
)

from .models import MealAssignment, MealAttendance, MealPlan


class MealsBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(code='M01', name='Meals School',
                                            approval_status='APPROVED')
        self.admin = User.objects.create_user(username='m_admin', password='x',
                                              role='ADMIN', school=self.school)
        self.parent = User.objects.create_user(username='m_parent', password='x',
                                               role='PARENT', school=self.school)
        grade = GradeDefinition.objects.create(school=self.school, name='Grade 5', sequence=5)
        stream = StreamDefinition.objects.create(school=self.school, grade=grade, name='B')
        self.term = AcademicTerm.objects.create(school=self.school, name='Term 1',
                                                year=2026, is_active=True)
        self.student = Student.objects.create(
            school=self.school, first_name='Brian', last_name='Otieno',
            admission_number='ADM-9', grade=grade, stream=stream)
        self.plan = MealPlan.objects.create(
            school=self.school, name='Standard Day Meals', plan_type='LUNCH_ONLY',
            term_fee=4500, is_active=True)


class MealPlanTests(MealsBase):
    def test_login_required(self):
        self.assertNotEqual(self.client.get(reverse('meals:dashboard')).status_code, 200)

    def test_parent_blocked(self):
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(reverse('meals:dashboard')).status_code, 302)

    def test_pages_load(self):
        self.client.force_login(self.admin)
        for url in ['meals:dashboard', 'meals:plans', 'meals:assignments',
                    'meals:daily', 'meals:kitchen_report']:
            self.assertEqual(self.client.get(reverse(url)).status_code, 200, url)

    def test_plan_meal_types(self):
        self.assertEqual(self.plan.meal_types, ['LUNCH'])
        fb = MealPlan.objects.create(school=self.school, name='Boarders',
                                     plan_type='FULL_BOARD')
        self.assertEqual(set(fb.meal_types), {'BREAKFAST', 'LUNCH', 'DINNER', 'TEA'})
        custom = MealPlan.objects.create(school=self.school, name='Tea Club',
                                         plan_type='CUSTOM', custom_meals='TEA,BREAKFAST')
        self.assertEqual(set(custom.meal_types), {'TEA', 'BREAKFAST'})

    def test_plan_create_and_delete(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('meals:plan_new'), {
            'name': 'Breakfast Club', 'plan_type': 'BREAKFAST_ONLY',
            'term_fee': '2000', 'is_active': 'on'})
        p = MealPlan.objects.get(name='Breakfast Club')
        self.client.post(reverse('meals:plan_delete', args=[p.pk]))
        self.assertFalse(MealPlan.objects.filter(pk=p.pk).exists())

    def test_plan_with_assignments_deactivates(self):
        MealAssignment.objects.create(school=self.school, student=self.student,
                                      plan=self.plan, term=self.term)
        self.client.force_login(self.admin)
        self.client.post(reverse('meals:plan_delete', args=[self.plan.pk]))
        self.plan.refresh_from_db()
        self.assertFalse(self.plan.is_active)

    def test_assignment_create_and_dupe_blocked(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('meals:assignment_new'), {
            'student': self.student.pk, 'plan': self.plan.pk, 'term': self.term.pk,
            'has_allergy': 'on', 'allergy_details': 'Nuts', 'is_active': 'on'})
        self.assertEqual(MealAssignment.objects.count(), 1)
        self.client.post(reverse('meals:assignment_new'), {
            'student': self.student.pk, 'plan': self.plan.pk, 'term': self.term.pk,
            'is_active': 'on'})
        self.assertEqual(MealAssignment.objects.count(), 1)

    def test_daily_register(self):
        a = MealAssignment.objects.create(school=self.school, student=self.student,
                                          plan=self.plan, term=self.term)
        self.client.force_login(self.admin)
        day = str(date.today())
        self.client.post(reverse('meals:daily_save'), {
            'date': day, 'served': [f'{self.student.pk}:LUNCH']})
        self.assertEqual(MealAttendance.objects.count(), 1)
        # Saving without the tick un-serves
        self.client.post(reverse('meals:daily_save'), {'date': day, 'served': []})
        self.assertEqual(MealAttendance.objects.count(), 0)

    def test_kitchen_report_expected(self):
        MealAssignment.objects.create(school=self.school, student=self.student,
                                      plan=self.plan, term=self.term,
                                      has_allergy=True, allergy_details='Nuts')
        self.client.force_login(self.admin)
        r = self.client.get(reverse('meals:kitchen_report'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Nuts')

    def test_kitchen_report_has_pdf_tab(self):
        self.client.force_login(self.admin)
        day = str(date.today())
        r = self.client.get(reverse('meals:kitchen_report'), {'date': day})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'PDF Report')
        self.assertContains(r, reverse('meals:pdf_export', args=['kitchen']))

    def test_kitchen_pdf_uses_official_branded_layout(self):
        from io import BytesIO
        from unittest import mock

        from pypdf import PdfReader

        MealAssignment.objects.create(school=self.school, student=self.student,
                                      plan=self.plan, term=self.term)
        self.client.force_login(self.admin)
        with mock.patch('portal.pdf_brand.add_pdf_watermark_and_footer') as watermark:
            r = self.client.get(reverse('meals:pdf_export', args=['kitchen']))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertIn('kitchen_report_', r['Content-Disposition'])
        self.assertTrue(watermark.called)
        text = ''.join(page.extract_text() or ''
                       for page in PdfReader(BytesIO(r.content)).pages)
        self.assertIn('Meals School', text)
        self.assertIn('Kitchen report', text)
        self.assertIn('Brian Otieno', text)

    def test_export_csv(self):
        MealAssignment.objects.create(school=self.school, student=self.student,
                                      plan=self.plan, term=self.term)
        self.client.force_login(self.admin)
        r = self.client.get(reverse('meals:export'), {'format': 'csv'})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Standard Day Meals', r.content)

    def test_school_isolation(self):
        other = School.objects.create(code='M02', name='Other',
                                      approval_status='APPROVED')
        other_plan = MealPlan.objects.create(school=other, name='X')
        self.client.force_login(self.admin)
        self.client.post(reverse('meals:plan_delete', args=[other_plan.pk]))
        self.assertTrue(MealPlan.objects.filter(pk=other_plan.pk).exists())
