from datetime import date

from django.db.models import Q
from django.utils import timezone

from tenants.models import Branch

from .models import Practitioner, PractitionerService


def is_practitioner_authorized_for_service(
    *,
    tenant_id,
    practitioner_id,
    service_id,
    on_date: date | None = None,
) -> bool:
    """Verifica profesional activo, servicio activo, sede activa y asignación vigente."""
    target_date = on_date or timezone.localdate()
    return (
        PractitionerService.objects.filter(
            tenant_id=tenant_id,
            practitioner_id=practitioner_id,
            service_id=service_id,
            practitioner__status=Practitioner.Status.ACTIVE,
            service__active=True,
            service__branch__status=Branch.Status.ACTIVE,
            valid_from__lte=target_date,
        )
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=target_date))
        .exists()
    )
