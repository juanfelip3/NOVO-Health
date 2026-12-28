from django.contrib import admin

from .models import (
    Affiliation,
    Patient,
    PatientAuthorization,
    PatientIdentifier,
    PatientIdentityCase,
    Payer,
)


@admin.register(Payer)
class PayerAdmin(admin.ModelAdmin):
    list_display = ('name', 'payer_code', 'tax_id', 'tenant', 'active')
    list_filter = ('active', 'tenant')
    search_fields = ('name', 'payer_code', 'tax_id')


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ('family_names', 'given_names', 'tenant', 'status', 'municipality_code')
    list_filter = ('status', 'tenant')
    search_fields = ('given_names', 'family_names')


@admin.register(PatientIdentifier)
class PatientIdentifierAdmin(admin.ModelAdmin):
    list_display = ('id_type', 'id_value', 'issuer', 'patient', 'verification_status', 'valid_to')
    list_filter = ('id_type', 'verification_status', 'tenant')
    search_fields = ('id_value',)


@admin.register(PatientIdentityCase)
class PatientIdentityCaseAdmin(admin.ModelAdmin):
    list_display = ('id', 'tenant', 'patient', 'candidate', 'status', 'reviewed_at')
    list_filter = ('status', 'tenant')


@admin.register(Affiliation)
class AffiliationAdmin(admin.ModelAdmin):
    list_display = ('patient', 'payer', 'regime_code', 'verification_status', 'valid_from', 'valid_to')
    list_filter = ('verification_status', 'tenant')


@admin.register(PatientAuthorization)
class PatientAuthorizationAdmin(admin.ModelAdmin):
    list_display = ('patient', 'purpose', 'legal_basis', 'valid_from', 'valid_to', 'revoked_at')
    list_filter = ('tenant',)
