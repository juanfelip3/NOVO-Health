from django.contrib import admin

from .models import (
    AlertAction,
    CareAlert,
    CareJourney,
    CareRequirement,
    CareRequirementEvidence,
    MetricSnapshot,
    Reconciliation,
    ReconciliationEvidence,
    SourceCoverage,
    TraceEvent,
)

for model_cls in (
    SourceCoverage,
    CareJourney,
    CareRequirement,
    CareRequirementEvidence,
    TraceEvent,
    Reconciliation,
    ReconciliationEvidence,
    CareAlert,
    AlertAction,
    MetricSnapshot,
):
    admin.site.register(model_cls)
