from django import forms
from .models import School, User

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
