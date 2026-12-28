from rest_framework.routers import SimpleRouter

from .views import (
    ClinicalAmendmentViewSet,
    ClinicalHistoryViewSet,
    ClinicalNoteViewSet,
    ClinicalTemplateViewSet,
    DiagnosisViewSet,
    EncounterSnapshotViewSet,
    EncounterViewSet,
    MedicalRecordViewSet,
    ObservationViewSet,
)

router = SimpleRouter()
router.register('medical-records', MedicalRecordViewSet, basename='medical-record')
router.register('clinical-templates', ClinicalTemplateViewSet, basename='clinical-template')
router.register('encounters', EncounterViewSet, basename='encounter')
router.register('encounter-snapshots', EncounterSnapshotViewSet, basename='encounter-snapshot')
router.register('clinical-notes', ClinicalNoteViewSet, basename='clinical-note')
router.register('clinical-amendments', ClinicalAmendmentViewSet, basename='clinical-amendment')
router.register('clinical-history', ClinicalHistoryViewSet, basename='clinical-history')
router.register('observations', ObservationViewSet, basename='observation')
router.register('diagnoses', DiagnosisViewSet, basename='diagnosis')

urlpatterns = router.urls
