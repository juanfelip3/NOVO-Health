from rest_framework.routers import SimpleRouter

from .views import (
    IntegrationConfigViewSet,
    IntegrationOperationViewSet,
    RdaDocumentViewSet,
    RdaSubmissionViewSet,
    RegulatoryReleaseViewSet,
    RipsDocumentViewSet,
    RipsSubmissionViewSet,
    ValidationRuleViewSet,
    ValidationRunViewSet,
)

router = SimpleRouter()
router.register('regulatory-releases', RegulatoryReleaseViewSet, basename='regulatory-release')
router.register('validation-rules', ValidationRuleViewSet, basename='validation-rule')
router.register('integration-configs', IntegrationConfigViewSet, basename='integration-config')
router.register('integration-operations', IntegrationOperationViewSet, basename='integration-operation')
router.register('rips-documents', RipsDocumentViewSet, basename='rips-document')
router.register('rips-submissions', RipsSubmissionViewSet, basename='rips-submission')
router.register('rda-documents', RdaDocumentViewSet, basename='rda-document')
router.register('rda-submissions', RdaSubmissionViewSet, basename='rda-submission')
router.register('validation-runs', ValidationRunViewSet, basename='validation-run')

urlpatterns = router.urls
