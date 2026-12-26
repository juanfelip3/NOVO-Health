from rest_framework.routers import SimpleRouter

from .views import (
    AuthorizationViewSet,
    DispensationViewSet,
    ExternalIdentifierViewSet,
    MedicalOrderViewSet,
    OrderItemViewSet,
    ServiceDeliveryViewSet,
    SourceSystemViewSet,
)

router = SimpleRouter()
router.register('medical-orders', MedicalOrderViewSet, basename='medical-order')
router.register('order-items', OrderItemViewSet, basename='order-item')
router.register('authorizations', AuthorizationViewSet, basename='authorization')
router.register('source-systems', SourceSystemViewSet, basename='source-system')
router.register('external-identifiers', ExternalIdentifierViewSet, basename='external-identifier')
router.register('service-deliveries', ServiceDeliveryViewSet, basename='service-delivery')
router.register('dispensations', DispensationViewSet, basename='dispensation')

urlpatterns = router.urls
