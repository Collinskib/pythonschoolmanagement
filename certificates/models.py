from django.db import models
from django.contrib.auth import get_user_model

from portal.image_utils import optimize_image_upload
from portal.models import School

User = get_user_model()


class SchoolOwnedModel(models.Model):
    """Local equivalent of portal.SchoolOwnedModel (mirrors assessments)."""
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True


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


# ----------------------------------------------------------------------
# Certificate Management Portal (blueprint: Certmanager.pdf v1.1)
# ----------------------------------------------------------------------

class Signatory(SchoolOwnedModel):
    """Approved signatory whose name/title/signature may appear on certificates."""
    name = models.CharField(max_length=120)
    title = models.CharField(max_length=120)
    signature_image = models.ImageField(upload_to='certificates/signatures/', blank=True, null=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.title})"


class OfficialTemplate(SchoolOwnedModel):
    """Locked-layout certificate template. Controls title, wording, palette and
    signatories only — zones A–F and K are fixed by the renderer."""
    class Category(models.TextChoices):
        ACADEMIC = 'ACADEMIC', 'Academic'
        COCURRICULAR = 'COCURRICULAR', 'Co-Curricular'
        GRADUATION = 'GRADUATION', 'Graduation'
        LEADERSHIP = 'LEADERSHIP', 'Leadership'
        OTHER = 'OTHER', 'Other'

    class Orientation(models.TextChoices):
        LANDSCAPE = 'LANDSCAPE', 'A4 Landscape'
        PORTRAIT = 'PORTRAIT', 'A4 Portrait'

    class Palette(models.TextChoices):
        KENYA = 'KENYA', 'Kenya (green/red/black)'
        BLUE = 'BLUE', 'Blue (navy/sky/white)'
        GOLD = 'GOLD', 'Gold (brown/gold/cream)'

    CATEGORY_CODES = {
        'ACADEMIC': 'ACH',
        'COCURRICULAR': 'CCA',
        'GRADUATION': 'GRA',
        'LEADERSHIP': 'LEA',
        'OTHER': 'CRT',
    }

    name = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.ACADEMIC)
    code = models.CharField(
        max_length=3, default='ACH',
        help_text='3-letter code used in certificate numbers, e.g. SCH-2026-ACH-000001')
    title_text = models.CharField(
        max_length=60, default='APPRECIATION',
        help_text='Printed as "CERTIFICATE OF {title}" in spaced capitals')
    achievement_label = models.CharField(
        max_length=200, blank=True,
        help_text='Optional default for the bold "IN RECOGNITION OF ..." line')
    wording = models.TextField(
        blank=True,
        default='has successfully completed {{award}} and is hereby awarded this certificate '
                'on {{date}}, with the best wishes of the school community.',
        help_text='Citation paragraph. Variables: {{award}} {{date}} {{name}}')
    orientation = models.CharField(max_length=10, choices=Orientation.choices, default=Orientation.LANDSCAPE)
    palette = models.CharField(max_length=10, choices=Palette.choices, default=Palette.KENYA)
    body_color = models.CharField(max_length=7, blank=True,
                                  help_text='Override: ribbon/frame + school name colour (hex, blank = palette)')
    trim_color = models.CharField(max_length=7, blank=True,
                                  help_text='Override: accent trim colour (hex, blank = palette)')
    accent_color = models.CharField(max_length=7, blank=True,
                                    help_text='Override: dark trim colour (hex, blank = palette)')
    title_color = models.CharField(max_length=7, blank=True,
                                   help_text='"CERTIFICATE" colour (hex, blank = dark ink)')
    name_color = models.CharField(max_length=7, default='#B01E24', help_text='Recipient name colour (hex)')
    title_font = models.CharField(max_length=80, default='Times-Bold',
                                  help_text='CERTIFICATE / header lines font')
    name_font = models.CharField(max_length=80, default='Dancing Script Bold',
                                 help_text='Recipient name brush-script font')
    body_font = models.CharField(max_length=80, default='Helvetica',
                                 help_text='Citation, labels and small print font')
    signatories = models.ManyToManyField(Signatory, blank=True, related_name='templates')
    is_active = models.BooleanField(default=True)
    locked_layout_version = models.CharField(max_length=10, default='1.1')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['category', 'name']

    def save(self, *args, **kwargs):
        self.code = (self.code or '').strip().upper()[:3] or 'CRT'
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.get_category_display()})"


class CertNumberSequence(models.Model):
    """Global per year/code counter — certificate numbers are platform-unique
    so public verification by number is unambiguous."""
    year = models.IntegerField()
    code = models.CharField(max_length=3)
    last = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ('year', 'code')


class CertificateBatch(SchoolOwnedModel):
    """One bulk-generation run, approved (or rejected) as a unit."""
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        PENDING = 'PENDING', 'Pending approval'
        APPROVED = 'APPROVED', 'Approved'

    template = models.ForeignKey(OfficialTemplate, on_delete=models.PROTECT, related_name='batches')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='certificate_batches')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Batch #{self.pk} · {self.template.name}"


class Certificate(SchoolOwnedModel):
    """An official-layout certificate moving Draft → Pending → Approved → Issued
    (Revoked reachable from Approved or Issued)."""
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        PENDING = 'PENDING', 'Pending approval'
        APPROVED = 'APPROVED', 'Approved'
        ISSUED = 'ISSUED', 'Issued'
        REVOKED = 'REVOKED', 'Revoked'

    class Category(models.TextChoices):
        ACADEMIC = 'ACADEMIC', 'Academic'
        COCURRICULAR = 'COCURRICULAR', 'Co-Curricular'
        GRADUATION = 'GRADUATION', 'Graduation'
        LEADERSHIP = 'LEADERSHIP', 'Leadership'
        OTHER = 'OTHER', 'Other'

    number = models.CharField(max_length=30, unique=True, blank=True, null=True,
                              help_text='Assigned on first render: SCH-YYYY-CAT-000001')
    qr_token = models.CharField(max_length=32, unique=True, blank=True)
    student = models.ForeignKey('portal.Student', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='official_certificates')
    recipient_name = models.CharField(max_length=200)
    photo = models.ImageField(upload_to='certificates/photos/', blank=True,
                              help_text='Recipient passport photo — falls back to the linked learner’s photo')
    admission_no = models.CharField(max_length=50, blank=True)
    class_label = models.CharField(max_length=80, blank=True)
    template = models.ForeignKey(OfficialTemplate, on_delete=models.PROTECT, related_name='certificates')
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.ACADEMIC)
    achievement = models.CharField(max_length=200, blank=True,
                                   help_text='Bold "IN RECOGNITION OF ..." caption text')
    award_line = models.CharField(max_length=300, blank=True,
                                  help_text='Award / course / grade completed (citation variable)')
    issue_date = models.DateField(help_text='Date printed on the certificate')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    batch = models.ForeignKey(CertificateBatch, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='certificates')
    signatories = models.ManyToManyField(Signatory, blank=True, related_name='certificates')
    collector_name = models.CharField(max_length=120, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=255, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    reissued_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='reissues')
    pdf_file = models.FileField(upload_to='certificates/official/', blank=True, null=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='certificates_created')
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='certificates_approved')
    issued_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='certificates_issued')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        if not self.qr_token:
            import secrets
            self.qr_token = secrets.token_hex(8)
        super().save(*args, **kwargs)

    @property
    def is_revoked(self):
        return self.status == self.Status.REVOKED

    def __str__(self):
        return f"{self.number or 'unnumbered'} · {self.recipient_name}"


# ----------------------------------------------------------------------
# National assessment document registers (KPSEA / KJSEA / KSSEA)
# ----------------------------------------------------------------------

class AssessmentCohort(SchoolOwnedModel):
    """A yearly national-assessment cohort whose result documents the school tracks."""
    class Level(models.TextChoices):
        KPSEA = 'KPSEA', 'KPSEA (Grade 6)'
        KJSEA = 'KJSEA', 'KJSEA (Grade 9)'
        KSSEA = 'KSSEA', 'KSSEA (Grade 12)'

    level = models.CharField(max_length=10, choices=Level.choices)
    year = models.IntegerField()
    grade = models.ForeignKey('portal.GradeDefinition', on_delete=models.SET_NULL, null=True, blank=True)
    delivery_note = models.FileField(upload_to='certificates/delivery_notes/', blank=True, null=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('school', 'level', 'year')
        ordering = ['-year']

    def __str__(self):
        return f"{self.level} {self.year}"


class AssessmentRecord(SchoolOwnedModel):
    """One learner's national assessment document, tracked Register → Received →
    Verified → Issued → Archived."""
    class Status(models.TextChoices):
        REGISTERED = 'REGISTERED', 'Registered'
        RECEIVED = 'RECEIVED', 'Received'
        VERIFIED = 'VERIFIED', 'Verified'
        ISSUED = 'ISSUED', 'Issued'
        ARCHIVED = 'ARCHIVED', 'Archived'

    class IdType(models.TextChoices):
        NATIONAL_ID = 'NATIONAL_ID', 'National ID'
        PASSPORT = 'PASSPORT', 'Passport'
        BIRTH_CERT = 'BIRTH_CERT', 'Birth Certificate'
        OTHER = 'OTHER', 'Other'

    cohort = models.ForeignKey(AssessmentCohort, on_delete=models.CASCADE, related_name='records')
    student = models.ForeignKey('portal.Student', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='assessment_records')
    learner_name = models.CharField(max_length=200)
    index_no = models.CharField(max_length=50, blank=True)
    admission_no = models.CharField(max_length=50, blank=True)
    stream_label = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.REGISTERED, db_index=True)

    received_on = models.DateField(null=True, blank=True)
    received_by = models.CharField(max_length=120, blank=True)
    receive_condition = models.CharField(max_length=120, blank=True)

    verified_on = models.DateField(null=True, blank=True)
    verified_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='verified_assessment_records')

    issued_on = models.DateField(null=True, blank=True)
    collector_name = models.CharField(max_length=120, blank=True)
    collector_relation = models.CharField(max_length=60, blank=True)
    collector_id_type = models.CharField(max_length=20, choices=IdType.choices, blank=True)
    proof_file = models.FileField(upload_to='certificates/collection_proofs/', blank=True, null=True)

    notes = models.TextField(blank=True)
    is_replacement = models.BooleanField(default=False)
    replaces = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='replacements')
    replacement_requested = models.BooleanField(default=False)
    replacement_reason = models.CharField(max_length=255, blank=True)
    archived_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['learner_name']
        indexes = [models.Index(fields=['cohort', 'status'])]

    def __str__(self):
        return f"{self.learner_name} · {self.cohort}"


class Discrepancy(SchoolOwnedModel):
    """A mismatch found while verifying national assessment documents."""
    class Status(models.TextChoices):
        OPEN = 'OPEN', 'Open'
        RESOLVED = 'RESOLVED', 'Resolved'

    record = models.ForeignKey(AssessmentRecord, on_delete=models.CASCADE, related_name='discrepancies')
    description = models.CharField(max_length=300)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    resolved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_status_display()}: {self.description[:60]}"


# ----------------------------------------------------------------------
# KPSEA / KJSEA Leaving Certificates (kjsea blueprint v1.0)
# Locked master PDF + overlay stamping. Every printed value lives in
# payload_json; issued certs are frozen forever (reprint = same file).
# ----------------------------------------------------------------------
class LeavingCertTemplate(SchoolOwnedModel):
    """A locked master PDF + field map for one certificate type."""
    class Kind(models.TextChoices):
        KPSEA = 'KPSEA', 'KPSEA Transition Leaving Certificate'
        KJSEA = 'KJSEA', 'KJSEA School Leaving Certificate'

    kind = models.CharField(max_length=8, choices=Kind.choices)
    version = models.CharField(max_length=20, default='v1')
    master_pdf = models.FileField(upload_to='leaving_masters/')
    checksum = models.CharField(max_length=64, blank=True)
    field_map = models.JSONField(default=dict, blank=True)
    active = models.BooleanField(default=True)
    calibrated_at = models.DateTimeField(null=True, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (('school', 'kind', 'version'),)
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_kind_display()} {self.version} ({'active' if self.active else 'archived'})"


class LeavingCertificate(SchoolOwnedModel):
    """One leaving certificate record per learner per type (locked on ISSUED)."""
    class Kind(models.TextChoices):
        KPSEA = 'KPSEA', 'KPSEA Transition Leaving Certificate'
        KJSEA = 'KJSEA', 'KJSEA School Leaving Certificate'

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        PENDING = 'PENDING', 'Pending approval'
        APPROVED = 'APPROVED', 'Approved'
        ISSUED = 'ISSUED', 'Issued'
        REVOKED = 'REVOKED', 'Revoked'

    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE, related_name='leaving_certs')
    kind = models.CharField(max_length=8, choices=Kind.choices)
    serial_no = models.CharField(max_length=30, unique=True)
    assessment_no = models.CharField(max_length=50, blank=True,
        help_text="KPSEA assessment number (KJSEA: KPSEA index)")
    upi = models.CharField(max_length=50, blank=True, help_text="Unique Personal Identifier (KJSEA)")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    issue_date = models.DateField(null=True, blank=True)
    payload = models.JSONField(default=dict, blank=True,
        help_text="Every value printed on the certificate (names, dates, remarks, ticks, pci comments)")
    template_version = models.CharField(max_length=20, default='v1')
    pdf = models.FileField(upload_to='leaving_certs/', null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='leaving_certs_created')
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    issued_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.TextField(blank=True)
    replaces = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='replacements')
    print_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.kind} {self.serial_no} — {self.student}"

    @property
    def is_editable(self):
        return self.status in (self.Status.DRAFT, self.Status.PENDING)

    @property
    def is_issued(self):
        return self.status == self.Status.ISSUED


class LeavingCertSetting(SchoolOwnedModel):
    """Per-school options for leaving certificates."""
    kpsea_course_text = models.CharField(max_length=255, blank=True,
        default="Primary Education under the Competency Based Curriculum")
    use_signature_image = models.BooleanField(default=False)
    use_stamp_image = models.BooleanField(default=False)
    signature_image = models.ImageField(upload_to='leaving_signatures/', null=True, blank=True)
    stamp_image = models.ImageField(upload_to='leaving_stamps/', null=True, blank=True)
    letter_to_a4 = models.BooleanField(default=False,
        help_text="Centre KJSEA Letter page on A4 at 100% (no scaling)")
    updated_at = models.DateTimeField(auto_now=True)


class LeavingCertPrintLog(SchoolOwnedModel):
    """Every reprint/download of an issued certificate."""
    certificate = models.ForeignKey(LeavingCertificate, on_delete=models.CASCADE, related_name='print_log')
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    printed_at = models.DateTimeField(auto_now_add=True)
    copies = models.PositiveIntegerField(default=1)
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['-printed_at']


class IssuedDocument(models.Model):
    """One saved copy of every receipt / note / license the system issues —
    kept here so management can retrieve issued documents from the admin."""
    DOC_TYPES = [
        ('payment', 'Payment Receipt'),
        ('acknowledgment', 'Acknowledgment Note'),
        ('license', 'Certificate of License'),
    ]
    school = models.ForeignKey(School, on_delete=models.SET_NULL,
                               null=True, blank=True,
                               related_name='issued_documents')
    doc_type = models.CharField(max_length=20, choices=DOC_TYPES)
    reference = models.CharField(max_length=80)
    label = models.CharField(max_length=200)
    file = models.FileField(upload_to='issued_docs/')
    issued_by = models.ForeignKey(User, on_delete=models.SET_NULL,
                                  null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = [('doc_type', 'reference')]
        verbose_name = 'Issued Document'
        verbose_name_plural = 'Issued Documents'

    def __str__(self):
        return f'{self.label} ({self.get_doc_type_display()})'
