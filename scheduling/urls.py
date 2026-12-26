from rest_framework.routers import SimpleRouter

from .views import AdmissionViewSet, AppointmentViewSet, ScheduleBlockViewSet

router = SimpleRouter()
router.register('schedule-blocks', ScheduleBlockViewSet, basename='schedule-block')
router.register('appointments', AppointmentViewSet, basename='appointment')
router.register('admissions', AdmissionViewSet, basename='admission')

urlpatterns = router.urls
