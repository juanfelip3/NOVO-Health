from django.contrib import admin

from .models import (
    ClinicalAmendment,
    ClinicalHistory,
    ClinicalNote,
    ClinicalTemplate,
    Diagnosis,
    Encounter,
    EncounterSnapshot,
    MedicalRecord,
    Observation,
)


@admin.register(MedicalRecord)
class MedicalRecordAdmin(admin.ModelAdmin):
    list_display = ('record_number', 'patient', 'tenant', 'opened_at', 'last_attention_at')
    search_fields = ('record_number', 'patient__given_names', 'patient__family_names')


@admin.register(ClinicalTemplate)
class ClinicalTemplateAdmin(admin.ModelAdmin):
    list_display = ('name', 'specialty_code', 'version', 'status', 'tenant')
    list_filter = ('status', 'specialty_code')


@admin.register(Encounter)
class EncounterAdmin(admin.ModelAdmin):
    list_display = ('patient', 'practitioner', 'service', 'status', 'version', 'started_at', 'closed_at')
    list_filter = ('status',)


@admin.register(EncounterSnapshot)
class EncounterSnapshotAdmin(admin.ModelAdmin):
    list_display = ('encounter', 'version', 'finalized_by', 'finalized_at', 'schema_version')


@admin.register(ClinicalNote)
class ClinicalNoteAdmin(admin.ModelAdmin):
    list_display = ('encounter', 'note_type', 'version', 'author', 'finalized_at')


@admin.register(ClinicalAmendment)
class ClinicalAmendmentAdmin(admin.ModelAdmin):
    list_display = ('note', 'author', 'recorded_at', 'snapshot')


@admin.register(ClinicalHistory)
class ClinicalHistoryAdmin(admin.ModelAdmin):
    list_display = ('record', 'category', 'status', 'recorded_by', 'created_at')
    list_filter = ('category', 'status')


@admin.register(Observation)
class ObservationAdmin(admin.ModelAdmin):
    list_display = ('encounter', 'local_code', 'value_numeric', 'value_text', 'unit_code', 'observed_at')


@admin.register(Diagnosis)
class DiagnosisAdmin(admin.ModelAdmin):
    list_display = ('encounter', 'code', 'diagnosis_role', 'diagnosis_type', 'recorded_at')
    list_filter = ('diagnosis_role',)
