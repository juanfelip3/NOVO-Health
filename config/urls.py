from csp.constants import UNSAFE_INLINE
from csp.decorators import csp_update
from django.conf import settings
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from django.views.generic import RedirectView
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)


def health_check(_request):
    return JsonResponse({'status': 'ok'})


swagger_ui_view = csp_update(
    {
        'script-src': [UNSAFE_INLINE],
        'style-src': [UNSAFE_INLINE],
    }
)(SpectacularSwaggerView.as_view(url_name='schema'))

redoc_ui_view = csp_update(
    {
        'script-src': [UNSAFE_INLINE],
        'style-src': [UNSAFE_INLINE],
        'worker-src': ['blob:'],
    }
)(SpectacularRedocView.as_view(url_name='schema'))


urlpatterns = [
    path('admin/', admin.site.urls),
    path('health/', health_check, name='health-check'),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', swagger_ui_view, name='swagger-ui'),
    path('api/redoc/', redoc_ui_view, name='redoc'),
    path('api/v1/', include('accounts.urls')),
    path('api/v1/', include('tenants.urls')),
    path('api/v1/', include('audit.urls')),
    path('api/v1/', include('documents.urls')),
    path('api/v1/', include('events.urls')),
    path('api/v1/', include('terminology.urls')),
    path('api/v1/', include('practitioners.urls')),
    path('api/v1/', include('patients.urls')),
    path('api/v1/', include('scheduling.urls')),
    path('api/v1/', include('clinical.urls')),
    path('api/v1/', include('orders.urls')),
    path('api/v1/', include('billing.urls')),
    path('api/v1/', include('regulatory.urls')),
    path('api/v1/', include('trace.urls')),
]

if settings.DEBUG:
    urlpatterns.insert(0, path('', RedirectView.as_view(pattern_name='swagger-ui', permanent=False)))
