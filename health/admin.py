from django.contrib import admin
from .models import (
    ClinicSupply, HealthRecord, Immunization, MedicalProfile, MedicationLog, Vital,
)


@admin.register(HealthRecord)
class HealthRecordAdmin(admin.ModelAdmin):
    list_display = ['student', 'record_type', 'severity', 'outcome', 'incident_at', 'school']
    list_filter = ['record_type', 'severity', 'outcome', 'school']
    search_fields = ['student__first_name', 'student__last_name', 'complaint', 'diagnosis']


@admin.register(MedicalProfile)
class MedicalProfileAdmin(admin.ModelAdmin):
    list_display = ['student', 'blood_group', 'genotype', 'school']
    search_fields = ['student__first_name', 'student__last_name']


@admin.register(Vital)
class VitalAdmin(admin.ModelAdmin):
    list_display = ['student', 'recorded_at', 'temperature_c', 'pulse_bpm', 'school']
    list_filter = ['school']


@admin.register(MedicationLog)
class MedicationLogAdmin(admin.ModelAdmin):
    list_display = ['student', 'medication_name', 'dosage', 'given_at', 'given_by']
    list_filter = ['school']
    search_fields = ['medication_name', 'student__first_name']


@admin.register(ClinicSupply)
class ClinicSupplyAdmin(admin.ModelAdmin):
    list_display = ['name', 'category', 'quantity', 'unit', 'reorder_level', 'school']
    list_filter = ['school', 'category']


@admin.register(Immunization)
class ImmunizationAdmin(admin.ModelAdmin):
    list_display = ['student', 'vaccine', 'dose', 'given_on', 'next_due']
    list_filter = ['school', 'vaccine']
