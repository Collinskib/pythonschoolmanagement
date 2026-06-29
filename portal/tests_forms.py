from django.test import TestCase
from portal.forms import PasswordResetRequestForm


class PasswordResetRequestFormTests(TestCase):
    """Tests for PasswordResetRequestForm."""

    def test_valid_form(self):
        form = PasswordResetRequestForm(data={
            'school_code': 'TST001',
            'username': 'admin@tst001'
        })
        self.assertTrue(form.is_valid())

    def test_school_code_uppercased(self):
        form = PasswordResetRequestForm(data={
            'school_code': 'tst001',
            'username': 'admin@tst001'
        })
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['school_code'], 'TST001')

    def test_mixed_case_school_code(self):
        form = PasswordResetRequestForm(data={
            'school_code': 'Tst001',
            'username': 'user'
        })
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['school_code'], 'TST001')

    def test_missing_school_code(self):
        form = PasswordResetRequestForm(data={
            'school_code': '',
            'username': 'admin'
        })
        self.assertFalse(form.is_valid())
        self.assertIn('school_code', form.errors)

    def test_missing_username(self):
        form = PasswordResetRequestForm(data={
            'school_code': 'TST001',
            'username': ''
        })
        self.assertFalse(form.is_valid())
        self.assertIn('username', form.errors)

    def test_both_fields_missing(self):
        form = PasswordResetRequestForm(data={
            'school_code': '',
            'username': ''
        })
        self.assertFalse(form.is_valid())

    def test_school_code_max_length(self):
        form = PasswordResetRequestForm(data={
            'school_code': 'A' * 21,  # exceeds max_length=20
            'username': 'admin'
        })
        self.assertFalse(form.is_valid())
        self.assertIn('school_code', form.errors)
