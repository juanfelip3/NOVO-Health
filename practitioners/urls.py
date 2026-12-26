from rest_framework.routers import SimpleRouter

from .views import PractitionerServiceViewSet, PractitionerViewSet, ServiceViewSet

router = SimpleRouter()
router.register('practitioners', PractitionerViewSet, basename='practitioner')
router.register('services', ServiceViewSet, basename='service')
router.register('practitioner-services', PractitionerServiceViewSet, basename='practitioner-service')

urlpatterns = router.urls
