import os
from pathlib import Path

from django import forms
from django.conf import settings

from .models import CertificateTemplate
from .fonts import FONT_CHOICES


def _border_choices():
    border_dir = Path(settings.MEDIA_ROOT) / 'certificates' / 'borders'
    if not border_dir.exists():
        return [('', '— Select existing border —')]
    files = sorted(
        f for f in os.listdir(border_dir)
        if f.lower().endswith(('.png', '.jpg', '.jpeg'))
    )
    return [('', '— Select existing border —')] + [(f, f) for f in files]


class CertificateTemplateForm(forms.ModelForm):
    font_family = forms.ChoiceField(
        choices=FONT_CHOICES,
        widget=forms.Select(attrs={'class': 'app-input'}),
        label='Font Family',
    )
    primary_color = forms.CharField(
        widget=forms.TextInput(attrs={'type': 'color', 'class': 'w-16 h-10 rounded-xl border border-slate-200 cursor-pointer'}),
        label='Primary Color',
    )
    accent_color = forms.CharField(
        widget=forms.TextInput(attrs={'type': 'color', 'class': 'w-16 h-10 rounded-xl border border-slate-200 cursor-pointer'}),
        label='Accent Color',
    )
    border_select = forms.ChoiceField(
        choices=[('', '— Select existing border —')],
        required=False,
        widget=forms.Select(attrs={'class': 'app-input'}),
        label='Select Existing Border',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['border_select'].choices = _border_choices()

    class Meta:
        model = CertificateTemplate
        fields = [
            'name', 'title', 'subtitle', 'layout', 'font_family',
            'primary_color', 'accent_color', 'logo', 'border', 'show_seal',
            'signatory_name', 'signatory_title', 'is_active',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'class': 'app-input'}),
            'title': forms.TextInput(attrs={'class': 'app-input'}),
            'subtitle': forms.TextInput(attrs={'class': 'app-input'}),
            'layout': forms.Select(attrs={'class': 'app-input'}),
            'signatory_name': forms.TextInput(attrs={'class': 'app-input'}),
            'signatory_title': forms.TextInput(attrs={'class': 'app-input'}),
            'logo': forms.ClearableFileInput(attrs={'class': 'app-input'}),
            'border': forms.ClearableFileInput(attrs={'class': 'app-input'}),
            'show_seal': forms.CheckboxInput(attrs={'class': 'w-5 h-5 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'w-5 h-5 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500'}),
        }
