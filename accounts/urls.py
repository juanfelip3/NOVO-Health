from rest_framework.routers import SimpleRouter

from .views import (
    AuthViewSet,
    MembershipGrantViewSet,
    MembershipViewSet,
    MfaViewSet,
    RoleViewSet,
)

router = SimpleRouter()
router.register('auth/mfa', MfaViewSet, basename='mfa')
router.register('auth', AuthViewSet, basename='auth')
router.register('roles', RoleViewSet, basename='role')
router.register('memberships', MembershipViewSet, basename='membership')
router.register('grants', MembershipGrantViewSet, basename='grant')

urlpatterns = router.urls
