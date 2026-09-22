from django.db import models
from django.contrib.auth import get_user_model

from portal.image_utils import optimize_image_upload

User = get_user_model()


class CertificateTemplate(models.Model):
    LAYOUTS = [
        ('classic', 'Classic Border'),
        ('modern', 'Modern Minimal'),
        ('elegant', 'Elegant Blue'),
        ('sporty', 'Sporty Laurel'),
        ('academic', 'Academic Seal'),
        ('premium', 'Premium Achievement'),
        ('bordered', 'Bordered Certificate'),
    ]

    name = models.CharField(max_length=120)
    slug = models.SlugField(unique=True)
    layout = models.CharField(max_length=20, choices=LAYOUTS, default='classic')
    title = models.CharField(max_length=200, default='Certificate of Achievement')
    subtitle = models.CharField(max_length=300, blank=True)
    primary_color = models.CharField(max_length=7, default='#1a3c6c')
    accent_color = models.CharField(max_length=7, default='#c9a227')
    font_family = models.CharField(max_length=80, default='Helvetica')
    show_seal = models.BooleanField(default=True)
    logo = models.ImageField(upload_to='certificates/logos/', blank=True, null=True)
    border = models.ImageField(upload_to='certificates/borders/', blank=True, null=True)
    signatory_name = models.CharField(max_length=120, blank=True)
    signatory_title = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        for field in ('logo', 'border'):
            optimized = optimize_image_upload(getattr(self, field))
            if optimized:
                setattr(self, field, optimized)
        super().save(*args, **kwargs)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class GeneratedCertificate(models.Model):
    template = models.ForeignKey(CertificateTemplate, on_delete=models.CASCADE)
    recipient_name = models.CharField(max_length=200)
    certificate_type = models.CharField(max_length=200, default='Certificate of Achievement')
    description = models.TextField(blank=True)
    issued_date = models.DateField()
    additional_line = models.CharField(max_length=300, blank=True)
    image = models.ImageField(upload_to='certificates/cert_images/', blank=True, null=True)
    border = models.ImageField(upload_to='certificates/borders/', blank=True, null=True)
    seal = models.CharField(max_length=255, blank=True)
    pdf_file = models.FileField(upload_to='certificates/generated/', blank=True, null=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.certificate_type} - {self.recipient_name}"


class ReceiptsIndex(models.Model):
    """Navigation index for the receipt / document generator admin section."""
    label = models.CharField(max_length=80, default='Receipts & Documents')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Receipts & Documents'
        verbose_name_plural = 'Receipts & Documents'

    def __str__(self):
        return self.label
