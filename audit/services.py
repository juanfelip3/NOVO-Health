import uuid

from django.utils import timezone

from .models import AuditEvent

FORBIDDEN_METADATA_FRAGMENTS = (
    'password',
    'secret',
    'token',
    'credential',
    'clinical_note',
    'narrative',
    'diagnosis_text',
)


def _sanitize_metadata(metadata: dict | None) -> dict:
    if not isinstance(metadata, dict):
        return {}
    cleaned = {}
    for key, value in metadata.items():
        key_str = str(key)
        lowered = key_str.lower()
        if any(fragment in lowered for fragment in FORBIDDEN_METADATA_FRAGMENTS):
            continue
        if isinstance(value, dict):
            cleaned[key_str] = _sanitize_metadata(value)
        elif isinstance(value, (str, int, float, bool)) or value is None:
            cleaned[key_str] = value
        elif isinstance(value, uuid.UUID):
            cleaned[key_str] = str(value)
        elif isinstance(value, (list, tuple)):
            cleaned[key_str] = [str(item) for item in value[:25]]
        else:
            cleaned[key_str] = str(value)
    return cleaned


def get_correlation_id(request=None) -> uuid.UUID:
    if request is not None:
        raw = getattr(request, 'correlation_id', None)
        if isinstance(raw, uuid.UUID):
            return raw
        if isinstance(raw, str):
            try:
                return uuid.UUID(raw)
            except ValueError:
                pass
    return uuid.uuid4()


def record_audit_event(
    *,
    tenant,
    action: str,
    target_type: str,
    outcome: str = AuditEvent.Outcome.ALLOWED,
    actor=None,
    target_id=None,
    purpose: str | None = None,
    metadata: dict | None = None,
    request=None,
) -> AuditEvent:
    safe_actor = actor if (actor is not None and actor.tenant_id == tenant.id) else None
    return AuditEvent.objects.create(
        tenant=tenant,
        actor=safe_actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        purpose=purpose,
        outcome=outcome,
        correlation_id=get_correlation_id(request),
        occurred_at=timezone.now(),
        metadata=_sanitize_metadata(metadata),
    )
