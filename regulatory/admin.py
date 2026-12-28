from django.contrib import admin

from .models import (
    IntegrationAttempt,
    IntegrationConfig,
    IntegrationOperation,
    RdaDocument,
    RdaSubmission,
    RegulatoryRelease,
    RipsDocument,
    RipsSubmission,
    ValidationResult,
    ValidationRule,
    ValidationRun,
)

for model_cls in (
    RegulatoryRelease,
    ValidationRule,
    IntegrationConfig,
    IntegrationOperation,
    IntegrationAttempt,
    RipsDocument,
    RipsSubmission,
    RdaDocument,
    RdaSubmission,
    ValidationRun,
    ValidationResult,
):
    admin.site.register(model_cls)
