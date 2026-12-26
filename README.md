# NOVO Health — Backend (Django + DRF + PostgreSQL RLS)

Backend modular para la plataforma institucional **NOVO Health** (HIS ambulatorio, FEV-RIPS, IHCE/FHIR RDA, NOVO Trace y NOVO Integrity). Implementa las **75 entidades del DER v0.2** con arquitectura Django convencional, `ModelViewSet` + `SimpleRouter`, integridad relacional multi-tenant (FKs compuestas, PostgreSQL RLS, triggers de inmutabilidad y exclusión GiST) y documentación OpenAPI 3 / Swagger UI local.

## Módulos instalados

| App | Alcance funcional |
|---|---|
| `tenants` | Instituciones (`Tenant`), sedes (`Branch`), helpers y middleware de PostgreSQL RLS |
| `accounts` | `User` (UUID/email/Argon2), `Role`, `Membership`, `MembershipGrant`, sesión + CSRF + MFA TOTP cifrado |
| `audit` | `AuditEvent` append-only con trigger SQL, sanitización de metadatos y `X-Correlation-ID` |
| `documents` | Almacenamiento privado versionado, validación MIME/XXE (`defusedxml`), SHA-256 y `legal_hold` |
| `events` | Transactional Outbox / Inbox durable con lease, reintentos y tarea Celery |
| `terminology` | Catálogos globales versionados e inmutables (CIE-10, CUPS, medicamentos, territorios, especialidades) |
| `practitioners` | Talento humano, servicios por sede y asignaciones sin solapamiento |
| `patients` | Directorio institucional, normalización de documentos, deduplicación manual (409), pagadores y afiliaciones |
| `scheduling` | Bloques de agenda, citas con exclusión GiST (DB-05) y admisiones con/sin cita (DB-06) |
| `clinical` | Expediente, atenciones, notas, cierre atómico con snapshot SHA-256 (DB-07) y adendas encadenadas (DB-08) |
| `orders` | Órdenes emitidas inmutables (DB-09), prestaciones/dispensaciones con deduplicación (DB-10) y reversos únicos (DB-11) |
| `billing` | Contratos, tarifas (DB-12), prefacturas/FEV (DB-13), asignaciones XOR (DB-14/15), ajustes (DB-16) y cartera/glosas (DB-24) |
| `regulatory` | Releases normativos, RIPS JSON sin CUV fabricado (DB-17), FHIR RDA (DB-18), prevalidaciones XOR (DB-19) e integraciones idempotentes (DB-25) |
| `trace` | NOVO Trace, cobertura de fuentes (DB-21), NOVO Integrity (DB-22), alertas deduplicadas (DB-23) y métricas protegidas (DB-30) |

## Arranque local (Windows PowerShell)

```powershell
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env   # Ajustar credenciales locales
python manage.py migrate
$env:DEV_SEED_PASSWORD = "<tu-clave-dev>"
python manage.py seed_all_dev
Remove-Item Env:\DEV_SEED_PASSWORD
python manage.py runserver 127.0.0.1:8000
```

- **PostgreSQL / SQLite:** Si PostgreSQL responde en `DATABASE_URL`, se usa PostgreSQL (incluyendo RLS, GiST y triggers). Si no está disponible y `ALLOW_SQLITE_FALLBACK=True` (por defecto en `DEBUG=True`), cae automáticamente a SQLite local.
- **Redis / LocMemCache:** En `DEBUG=True`, si Redis no está levantado, usa `LocMemCache` como fallback.
- **Swagger UI:** `http://127.0.0.1:8000/api/docs/` · **ReDoc:** `http://127.0.0.1:8000/api/redoc/` · **Health:** `http://127.0.0.1:8000/health/`.
- **MFA:** desactivado por defecto en desarrollo (`MFA_ENABLED=False` cuando `DEBUG=True`). Activar en staging/producción con `MFA_ENABLED=True` y `MFA_ENCRYPTION_KEY`.

## Arranque con Docker Compose (PostgreSQL + Redis + Django + Celery)

```powershell
docker compose up --build
```

## Verificaciones y calidad

```powershell
python manage.py check
python manage.py spectacular --validate --fail-on-warn --file NUL
pytest -v
ruff check .
bandit -r config accounts tenants audit documents events terminology practitioners patients scheduling clinical orders billing regulatory trace -x "**/tests.py,**/test_*.py" -q
```
