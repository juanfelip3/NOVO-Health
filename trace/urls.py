from rest_framework.routers import SimpleRouter

from .views import (
    CareAlertViewSet,
    CareJourneyViewSet,
    CareRequirementEvidenceViewSet,
    CareRequirementViewSet,
    MetricSnapshotViewSet,
    ReconciliationViewSet,
    SourceCoverageViewSet,
    TraceEventViewSet,
)

router = SimpleRouter()
router.register('source-coverages', SourceCoverageViewSet, basename='source-coverage')
router.register('care-journeys', CareJourneyViewSet, basename='care-journey')
router.register('care-requirements', CareRequirementViewSet, basename='care-requirement')
router.register(
    'care-requirement-evidences',
    CareRequirementEvidenceViewSet,
    basename='care-requirement-evidence',
)
router.register('trace-events', TraceEventViewSet, basename='trace-event')
router.register('reconciliations', ReconciliationViewSet, basename='reconciliation')
router.register('care-alerts', CareAlertViewSet, basename='care-alert')
router.register('metric-snapshots', MetricSnapshotViewSet, basename='metric-snapshot')

urlpatterns = router.urls
