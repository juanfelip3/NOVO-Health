from rest_framework.routers import SimpleRouter

from .views import CatalogItemViewSet, CatalogReleaseViewSet

router = SimpleRouter()
router.register('catalog-releases', CatalogReleaseViewSet, basename='catalog-release')
router.register('catalog-items', CatalogItemViewSet, basename='catalog-item')

urlpatterns = router.urls
