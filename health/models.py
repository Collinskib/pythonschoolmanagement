"""School clinic / nurse station (mirrors cbcsms /dashboard/nurse)."""
from django.db import models
from django.contrib.auth import get_user_model
from django.utils import timezone

from portal.models import School

User = get_user_model()


class SchoolOwnedModel(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True


class MedicalProfile(SchoolOwnedModel):
    """Long-term medical info for a learner (allergies, conditions, blood group)."""
    class BloodGroup(models.TextChoices):
        A_POS = 'A+', 'A+'; A_NEG = 'A-', 'A-'
        B_POS = 'B+', 'B+'; B_NEG = 'B-', 'B-'
        AB_POS = 'AB+', 'AB+'; AB_NEG = 'AB-', 'AB-'
        O_POS = 'O+', 'O+'; O_NEG = 'O-', 'O-'
        UNKNOWN = 'UNKNOWN', 'Unknown'

    student = models.OneToOneField('portal.Student', on_delete=models.CASCADE,
                                   related_name='medical_profile')
    blood_group = models.CharField(max_length=10, choices=BloodGroup.choices,
                                   default=BloodGroup.UNKNOWN)
    genotype = models.CharField(max_length=10, blank=True)
    allergies = models.TextField(blank=True)
    chronic_conditions = models.TextField(blank=True)
    emergency_notes = models.TextField(blank=True,
                                       help_text='Emergency instructions, insurer, regular medication')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Medical profile: {self.student}'


class HealthRecord(SchoolOwnedModel):
    """One clinic visit / incident. Status mirrors the nurse dashboard."""
    class RecordType(models.TextChoices):
        ILLNESS = 'ILLNESS', 'Illness'
        INJURY = 'INJURY', 'Injury'
        CHECKUP = 'CHECKUP', 'Checkup'
        MEDICATION = 'MEDICATION', 'Medication'
        INCIDENT = 'INCIDENT', 'Incident'
        EMERGENCY = 'EMERGENCY', 'Emergency'
        OTHER = 'OTHER', 'Other'

    class Severity(models.TextChoices):
        MILD = 'MILD', 'Mild'
        MODERATE = 'MODERATE', 'Moderate'
        SEVERE = 'SEVERE', 'Severe'
        CRITICAL = 'CRITICAL', 'Critical'

    class Outcome(models.TextChoices):
        ONGOING_TREATMENT = 'ONGOING_TREATMENT', 'Ongoing Treatment'
        IMPROVING = 'IMPROVING', 'Improving'
        RECOVERED = 'RECOVERED', 'Recovered'
        SENT_HOME = 'SENT_HOME', 'Sent Home'
        REFERRED = 'REFERRED', 'Referred to Hospital'

    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='health_records')
    record_type = models.CharField(max_length=12, choices=RecordType.choices,
                                   default=RecordType.ILLNESS)
    severity = models.CharField(max_length=10, choices=Severity.choices,
                                default=Severity.MILD)
    incident_at = models.DateTimeField(default=timezone.now)
    complaint = models.CharField(max_length=300, blank=True,
                               help_text='Chief complaint / reason for visit')
    symptoms = models.TextField(blank=True)
    diagnosis = models.TextField(blank=True)
    treatment_provided = models.TextField(blank=True)
    medication_given = models.CharField(max_length=300, blank=True)
    outcome = models.CharField(max_length=20, choices=Outcome.choices,
                               default=Outcome.ONGOING_TREATMENT)
    hospital_name = models.CharField(max_length=200, blank=True)
    follow_up_required = models.BooleanField(default=False)
    follow_up_date = models.DateField(null=True, blank=True)
    follow_up_notes = models.TextField(blank=True)
    parent_notified = models.BooleanField(default=False)
    notified_at = models.DateTimeField(null=True, blank=True)
    contacted_by = models.CharField(max_length=120, blank=True)
    parent_response = models.TextField(blank=True)
    attended_by = models.CharField(max_length=120, blank=True,
                                   help_text='Nurse / staff member who attended')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-incident_at']
        indexes = [models.Index(fields=['school', 'record_type', 'severity'])]

    @property
    def is_active_case(self):
        return (self.outcome in (self.Outcome.ONGOING_TREATMENT,)
                or (self.follow_up_required and self.outcome != self.Outcome.RECOVERED))

    def __str__(self):
        return f'{self.student} · {self.get_record_type_display()} {self.incident_at:%d %b %Y}'


class Vital(SchoolOwnedModel):
    """Vital-signs capture (temperature, pulse, BP, weight, SpO2)."""
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='vitals')
    record = models.ForeignKey(HealthRecord, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='vitals')
    recorded_at = models.DateTimeField(default=timezone.now)
    temperature_c = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    pulse_bpm = models.PositiveSmallIntegerField(null=True, blank=True)
    bp_systolic = models.PositiveSmallIntegerField(null=True, blank=True)
    bp_diastolic = models.PositiveSmallIntegerField(null=True, blank=True)
    weight_kg = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    height_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    spo2 = models.PositiveSmallIntegerField(null=True, blank=True, help_text='Oxygen saturation %')
    notes = models.CharField(max_length=300, blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-recorded_at']

    def __str__(self):
        return f'Vitals: {self.student} {self.recorded_at:%d %b %H:%M}'


class MedicationLog(SchoolOwnedModel):
    """Every dose administered at the clinic."""
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='medication_logs')
    record = models.ForeignKey(HealthRecord, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='medication_logs')
    medication_name = models.CharField(max_length=200)
    dosage = models.CharField(max_length=120, blank=True)
    given_at = models.DateTimeField(default=timezone.now)
    given_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    notes = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['-given_at']

    def __str__(self):
        return f'{self.medication_name} → {self.student}'


class ClinicSupply(SchoolOwnedModel):
    """Clinic supplies inventory with low-stock flag."""
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=80, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=1, default=0)
    unit = models.CharField(max_length=30, default='pcs')
    reorder_level = models.DecimalField(max_digits=10, decimal_places=1, default=5)
    notes = models.CharField(max_length=300, blank=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    @property
    def is_low(self):
        return self.quantity <= self.reorder_level

    def __str__(self):
        return f'{self.name} ({self.quantity} {self.unit})'


class Immunization(SchoolOwnedModel):
    """Vaccine tracker — doses given and next-due dates."""
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='immunizations')
    vaccine = models.CharField(max_length=120)
    dose = models.CharField(max_length=40, blank=True, help_text='e.g. Dose 1, Booster')
    given_on = models.DateField()
    next_due = models.DateField(null=True, blank=True)
    given_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    notes = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['-given_on']

    def __str__(self):
        return f'{self.vaccine} → {self.student}'
