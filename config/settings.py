import socket
import warnings
from pathlib import Path
from urllib.parse import urlparse

import environ
from csp.constants import NONE, SELF

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / '.env')

SECRET_KEY = env('SECRET_KEY', default='django-insecure-change-me-in-local-env')

DEBUG = env.bool('DEBUG', default=False)

ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['localhost', '127.0.0.1'])

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'corsheaders',
    'django_filters',
    'rest_framework',
    'drf_spectacular',
    'drf_spectacular_sidecar',
    'tenants',
    'accounts',
    'audit',
    'documents',
    'events',
    'terminology',
    'practitioners',
    'patients',
    'scheduling',
    'clinical',
    'orders',
    'billing',
    'regulatory',
    'trace',
]

AUTH_USER_MODEL = 'accounts.User'

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'tenants.middleware.TenantRlsCleanupMiddleware',
    'audit.middleware.CorrelationIdMiddleware',
    'csp.middleware.CSPMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

def _is_tcp_port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_postgres_available(db_config: dict) -> bool:
    import psycopg

    try:
        conn = psycopg.connect(
            host=db_config.get('HOST') or 'localhost',
            port=int(db_config.get('PORT') or 5432),
            dbname=db_config.get('NAME') or '',
            user=db_config.get('USER') or '',
            password=db_config.get('PASSWORD') or '',
            connect_timeout=1,
        )
        conn.close()
        return True
    except psycopg.Error:
        return False


def _is_redis_available(redis_url: str) -> bool:
    parsed = urlparse(redis_url)
    host = parsed.hostname or 'localhost'
    port = parsed.port or 6379
    return _is_tcp_port_open(host, port)


SQLITE_DATABASE = {
    'ENGINE': 'django.db.backends.sqlite3',
    'NAME': BASE_DIR / 'db.sqlite3',
}

ALLOW_SQLITE_FALLBACK = env.bool('ALLOW_SQLITE_FALLBACK', default=DEBUG)
DATABASE_URL = env('DATABASE_URL', default='')

if DATABASE_URL:
    _configured_db = env.db('DATABASE_URL')
    if (
        _configured_db.get('ENGINE') == 'django.db.backends.postgresql'
        and ALLOW_SQLITE_FALLBACK
        and not _is_postgres_available(_configured_db)
    ):
        warnings.warn(
            'PostgreSQL no disponible; usando SQLite local como fallback.',
            RuntimeWarning,
            stacklevel=1,
        )
        DATABASES = {'default': SQLITE_DATABASE}
    else:
        DATABASES = {'default': _configured_db}
else:
    DATABASES = {'default': SQLITE_DATABASE}

USING_POSTGRES = DATABASES['default'].get('ENGINE') == 'django.db.backends.postgresql'

if USING_POSTGRES:
    INSTALLED_APPS.append('django.contrib.postgres')
    if env.bool('DB_CONN_POOL', default=False):
        DATABASES['default'].setdefault('OPTIONS', {})['pool'] = True

REDIS_URL = env('REDIS_URL', default='')
if REDIS_URL and (not DEBUG or _is_redis_available(REDIS_URL)):
    CACHES = {
        'default': {
            'BACKEND': 'django_redis.cache.RedisCache',
            'LOCATION': REDIS_URL,
            'OPTIONS': {
                'CLIENT_CLASS': 'django_redis.client.DefaultClient',
            },
        }
    }
else:
    if REDIS_URL and DEBUG:
        warnings.warn(
            'Redis no disponible; usando LocMemCache local como fallback.',
            RuntimeWarning,
            stacklevel=1,
        )
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        }
    }

PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
    'django.contrib.auth.hashers.ScryptPasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 12},
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

LANGUAGE_CODE = 'es-co'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MAILERS = {
    'default': {
        'BACKEND': 'django.core.mail.backends.console.EmailBackend',
    },
}

REST_FRAMEWORK = {
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 25,
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'NOVO Health API',
    'DESCRIPTION': 'API institucional de NOVO Health — Autenticación, tenancy y RBAC',
    'VERSION': '0.1.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'SERVE_PERMISSIONS': (
        ['rest_framework.permissions.AllowAny']
        if DEBUG
        else ['rest_framework.permissions.IsAdminUser']
    ),
    'SWAGGER_UI_DIST': 'SIDECAR',
    'SWAGGER_UI_FAVICON_HREF': 'SIDECAR',
    'REDOC_DIST': 'SIDECAR',
    'COMPONENT_SPLIT_REQUEST': True,
    'ENUM_NAME_OVERRIDES': {
        'FulfillmentStatusEnum': 'orders.models.ServiceDelivery.Status',
        'PaymentStatusEnum': 'billing.models.Payment.Status',
        'BillingAdjustmentStatusEnum': 'billing.models.BillingAdjustment.Status',
        'InvoiceStatusEnum': 'billing.models.Invoice.Status',
        'FilingStatusEnum': 'billing.models.Filing.Status',
        'ClaimStatusEnum': 'billing.models.Claim.Status',
        'ClaimResponseStatusEnum': 'billing.models.ClaimResponse.Status',
        'ContractStatusEnum': 'billing.models.Contract.Status',
        'ReceivableStatusEnum': 'billing.models.Receivable.Status',
        'RegulatoryReleaseStatusEnum': 'regulatory.models.RegulatoryRelease.Status',
        'IntegrationOperationStatusEnum': 'regulatory.models.IntegrationOperation.Status',
        'RipsDocumentStatusEnum': 'regulatory.models.RipsDocument.Status',
        'RipsSubmissionStatusEnum': 'regulatory.models.RipsSubmission.Status',
        'RdaDocumentStatusEnum': 'regulatory.models.RdaDocument.Status',
        'RdaSubmissionStatusEnum': 'regulatory.models.RdaSubmission.Status',
        'ValidationRunStatusEnum': 'regulatory.models.ValidationRun.Status',
        'ValidationRuleOriginEnum': 'regulatory.models.ValidationRule.Origin',
        'ValidationRunOriginEnum': 'regulatory.models.ValidationRun.Origin',
        'SourceCoverageStatusEnum': 'trace.models.SourceCoverage.CoverageStatus',
        'CareJourneyStatusEnum': 'trace.models.CareJourney.Status',
        'CareRequirementCoverageStatusEnum': 'trace.models.CareRequirement.CoverageStatus',
        'CareRequirementStatusEnum': 'trace.models.CareRequirement.Status',
        'CareRequirementEvidenceStatusEnum': 'trace.models.CareRequirementEvidence.Status',
        'ReconciliationStatusEnum': 'trace.models.Reconciliation.Status',
        'CareAlertStatusEnum': 'trace.models.CareAlert.Status',
    },
    'SWAGGER_UI_SETTINGS': {
        'deepLinking': True,
        'persistAuthorization': True,
        'withCredentials': True,
    },
    'TAGS': [
        {'name': 'Auth', 'description': 'Sesión, CSRF, contexto institucional y catálogo de permisos'},
        {'name': 'MFA', 'description': 'Autenticación multifactor TOTP'},
        {'name': 'Branches', 'description': 'Gestión de sedes de la institución activa'},
        {'name': 'Roles', 'description': 'Gestión de roles y permisos granulares'},
        {'name': 'Memberships', 'description': 'Membresías de usuarios en la institución'},
        {'name': 'Grants', 'description': 'Asignación y revocación de roles por sede o institución'},
        {'name': 'Audit', 'description': 'Bitácora de auditoría institucional append-only'},
        {'name': 'Documents', 'description': 'Almacenamiento privado versionado con hash SHA-256'},
        {'name': 'Events', 'description': 'Eventos durables Transactional Outbox / Inbox'},
        {'name': 'Catalogs', 'description': 'Catálogos versionados globales (CIE, CUPS, medicamentos, territorios)'},
        {'name': 'Practitioners', 'description': 'Profesionales de salud, servicios por sede y asignaciones'},
        {'name': 'Patients', 'description': 'Identidad institucional de pacientes, deduplicación, afiliaciones y autorizaciones'},
        {'name': 'Scheduling', 'description': 'Bloques de agenda, citas concurrentes y admisiones'},
        {'name': 'Clinical', 'description': 'Expedientes, atenciones, notas, diagnósticos, snapshots inmutables y adendas'},
        {'name': 'Orders', 'description': 'Órdenes médicas, autorizaciones, prestaciones efectivas, dispensaciones y reversos'},
        {'name': 'Billing', 'description': 'Contratos, tarifas, prefacturas/FEV, asignaciones, ajustes, radicación, glosas y cartera'},
        {'name': 'Regulatory', 'description': 'Versiones normativas, RIPS JSON, FHIR/RDA, prevalidaciones e integraciones externas'},
        {'name': 'Trace', 'description': 'NOVO Trace (continuidad asistencial), NOVO Integrity (conciliación), alertas y métricas'},
    ],
}

CORS_ALLOWED_ORIGINS = env.list(
    'CORS_ALLOWED_ORIGINS',
    default=['http://localhost:5173'],
)
CORS_ALLOW_CREDENTIALS = True

CSRF_TRUSTED_ORIGINS = env.list(
    'CSRF_TRUSTED_ORIGINS',
    default=['http://localhost:5173'],
)

CONTENT_SECURITY_POLICY = {
    'DIRECTIVES': {
        'default-src': [SELF],
        'script-src': [SELF],
        'style-src': [SELF],
        'img-src': [SELF, 'data:'],
        'object-src': [NONE],
        'frame-ancestors': [NONE],
        'base-uri': [SELF],
        'form-action': [SELF],
    },
}

SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
SECURE_REFERRER_POLICY = 'same-origin'
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = env.bool('SESSION_COOKIE_SECURE', default=not DEBUG)
CSRF_COOKIE_SECURE = env.bool('CSRF_COOKIE_SECURE', default=not DEBUG)
SECURE_SSL_REDIRECT = env.bool('SECURE_SSL_REDIRECT', default=False)
SECURE_HSTS_SECONDS = env.int('SECURE_HSTS_SECONDS', default=0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool('SECURE_HSTS_INCLUDE_SUBDOMAINS', default=False)
SECURE_HSTS_PRELOAD = env.bool('SECURE_HSTS_PRELOAD', default=False)

MFA_ENABLED = env.bool('MFA_ENABLED', default=not DEBUG)
MFA_ENCRYPTION_KEY = env('MFA_ENCRYPTION_KEY', default='')
RATELIMIT_ENABLE = env.bool('RATELIMIT_ENABLE', default=True)

PRIVATE_STORAGE_ROOT = env('PRIVATE_STORAGE_ROOT', default=str(BASE_DIR / 'private_storage'))
MAX_DOCUMENT_UPLOAD_BYTES = env.int('MAX_DOCUMENT_UPLOAD_BYTES', default=10 * 1024 * 1024)

CELERY_BROKER_URL = env('CELERY_BROKER_URL', default='redis://localhost:6379/0')
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND', default='redis://localhost:6379/1')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
