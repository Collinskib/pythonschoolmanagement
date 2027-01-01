import re
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.utils import timezone

from .models import RefundRequest, School, User

class PasswordResetRequestForm(forms.Form):
    school_code = forms.CharField(
        max_length=20,
        widget=forms.TextInput(attrs={
            'class': 'app-input w-full px-5 py-4 rounded-2xl outline-none transition-all text-sm',
            'placeholder': 'SCH/1234',
            'style': 'text-transform: uppercase;'
        })
    )
    username = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={
            'class': 'app-input w-full px-5 py-4 rounded-2xl outline-none transition-all text-sm',
            'placeholder': 'username@schoolcode'
        })
    )

    def clean_school_code(self):
        return self.cleaned_data['school_code'].upper()


class RefundApplicationForm(forms.Form):
    full_name = forms.CharField(max_length=160, min_length=2)
    email = forms.EmailField(max_length=254)
    phone = forms.CharField(max_length=30)
    school_name = forms.CharField(max_length=255)
    payment_reference = forms.CharField(max_length=120, min_length=4)
    payment_date = forms.DateField(input_formats=['%Y-%m-%d'])
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('1.00'))
    payment_method = forms.ChoiceField(choices=RefundRequest.PaymentMethod.choices)
    refund_destination = forms.CharField(max_length=160, min_length=4)
    reason = forms.ChoiceField(choices=RefundRequest.Reason.choices)
    details = forms.CharField(max_length=1500, min_length=20, widget=forms.Textarea)
    privacy_acknowledged = forms.BooleanField(required=True)
    idempotency_key = forms.CharField(max_length=64, widget=forms.HiddenInput)
    website = forms.CharField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        common = 'rf-input'
        for field in self.fields.values():
            if isinstance(field.widget, (forms.HiddenInput, forms.CheckboxInput)):
                continue
            field.widget.attrs['class'] = common
        self.fields['full_name'].widget.attrs.update({
            'autocomplete': 'name', 'enterkeyhint': 'next',
            'aria-describedby': 'full-name-help full-name-error',
        })
        self.fields['email'].widget.attrs.update({
            'autocomplete': 'email', 'autocorrect': 'off', 'autocapitalize': 'none',
            'spellcheck': 'false', 'enterkeyhint': 'next',
            'aria-describedby': 'email-help email-error',
        })
        self.fields['phone'].widget.attrs.update({
            'autocomplete': 'tel', 'inputmode': 'tel', 'enterkeyhint': 'next',
            'aria-describedby': 'phone-help phone-error',
        })
        self.fields['school_name'].widget.attrs.update({
            'autocomplete': 'organization', 'enterkeyhint': 'next',
            'aria-describedby': 'school-name-help school-name-error',
        })
        self.fields['payment_reference'].widget.attrs.update({
            'autocomplete': 'off', 'autocorrect': 'off', 'autocapitalize': 'characters',
            'spellcheck': 'false', 'enterkeyhint': 'next',
            'aria-describedby': 'payment-reference-help payment-reference-error',
        })
        today = timezone.localdate()
        self.fields['payment_date'].widget.attrs.update({
            'enterkeyhint': 'next', 'aria-describedby': 'payment-date-help payment-date-error',
            'max': today.isoformat(), 'min': (today - timedelta(days=7)).isoformat(),
        })
        self.fields['amount'].widget.attrs.update({
            'inputmode': 'decimal', 'enterkeyhint': 'next', 'min': '1', 'step': '0.01',
            'aria-describedby': 'amount-help amount-error',
        })
        self.fields['payment_method'].widget.attrs.update({
            'enterkeyhint': 'next', 'aria-describedby': 'payment-method-help payment-method-error',
        })
        self.fields['refund_destination'].widget.attrs.update({
            'enterkeyhint': 'next', 'aria-describedby': 'refund-destination-help refund-destination-error',
        })
        self.fields['reason'].widget.attrs.update({
            'enterkeyhint': 'next', 'aria-describedby': 'reason-help reason-error',
        })
        self.fields['details'].widget.attrs.update({
            'rows': '5', 'enterkeyhint': 'done', 'aria-describedby': 'details-help details-error',
        })
        self.fields['privacy_acknowledged'].widget.attrs.update({
            'aria-describedby': 'privacy-note privacy-error',
        })
        self.fields['website'].widget.attrs.update({
            'tabindex': '-1', 'autocomplete': 'off', 'aria-hidden': 'true',
        })

    def clean_email(self):
        return (self.cleaned_data.get('email') or '').strip().lower()

    def clean_full_name(self):
        return ' '.join((self.cleaned_data.get('full_name') or '').split())

    def clean_phone(self):
        value = self.cleaned_data.get('phone') or ''
        value = re.sub(r'[\u200B-\u200D\uFEFF]', '', value)
        compact = re.sub(r'[\s\-().]+', '', value)
        if not re.fullmatch(r'\+?\d{7,15}', compact):
            raise forms.ValidationError('Enter one reachable phone number using 7 to 15 digits.')
        return compact

    def clean_school_name(self):
        return ' '.join((self.cleaned_data.get('school_name') or '').split())

    def clean_payment_reference(self):
        return ' '.join((self.cleaned_data.get('payment_reference') or '').split()).upper()

    def clean_refund_destination(self):
        return ' '.join((self.cleaned_data.get('refund_destination') or '').split())

    def clean_details(self):
        return (self.cleaned_data.get('details') or '').strip()

    def clean_idempotency_key(self):
        key = (self.cleaned_data.get('idempotency_key') or '').strip()
        if not re.fullmatch(r'[a-f0-9]{32}', key):
            raise forms.ValidationError('The form session expired. Please reload the page and try again.')
        return key

    def clean_payment_date(self):
        payment_date = self.cleaned_data.get('payment_date')
        if payment_date is None:
            return payment_date
        today = timezone.localdate()
        if payment_date > today:
            raise forms.ValidationError('Payment date cannot be in the future.')
        if (today - payment_date).days > 7:
            raise forms.ValidationError(
                'Refund applications must be submitted within 7 calendar days of payment. '
                'For an exceptional case, contact support instead.'
            )
        return payment_date

    def clean_privacy_acknowledged(self):
        acknowledged = self.cleaned_data.get('privacy_acknowledged')
        if not acknowledged:
            raise forms.ValidationError('Please acknowledge how these details will be used.')
        return acknowledged
