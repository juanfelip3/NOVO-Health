from rest_framework.routers import SimpleRouter

from .views import OutboxEventViewSet

router = SimpleRouter()
router.register('outbox-events', OutboxEventViewSet, basename='outbox-event')

urlpatterns = router.urls
