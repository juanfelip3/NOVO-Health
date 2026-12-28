from rest_framework.routers import SimpleRouter

from .views import (
    AffiliationViewSet,
    PatientAuthorizationViewSet,
    PatientIdentifierViewSet,
    PatientIdentityCaseViewSet,
    PatientViewSet,
    PayerViewSet,
)

router = SimpleRouter()
router.register('payers', PayerViewSet, basename='payer')
router.register('patients', PatientViewSet, basename='patient')
router.register('patient-identifiers', PatientIdentifierViewSet, basename='patient-identifier')
router.register(
    'patient-identity-cases', PatientIdentityCaseViewSet, basename='patient-identity-case'
)
router.register('affiliations', AffiliationViewSet, basename='affiliation')
router.register(
    'patient-authorizations', PatientAuthorizationViewSet, basename='patient-authorization'
)

urlpatterns = router.urls
