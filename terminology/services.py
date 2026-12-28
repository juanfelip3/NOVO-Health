from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import CatalogItem, CatalogRelease


def get_active_release(catalog_key: str, on_date: date | None = None) -> CatalogRelease | None:
    target_date = on_date or timezone.localdate()
    return (
        CatalogRelease.objects.filter(
            catalog_key=catalog_key.strip().upper(),
            status=CatalogRelease.Status.APPROVED,
            valid_from__lte=target_date,
        )
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=target_date))
        .order_by('-valid_from')
        .first()
    )


def resolve_code(
    catalog_key: str,
    code: str,
    *,
    on_date: date | None = None,
) -> CatalogItem | None:
    """Resuelve un código contra la versión aprobada y vigente del catálogo en la fecha dada."""
    release = get_active_release(catalog_key, on_date=on_date)
    if release is None:
        return None
    return CatalogItem.objects.select_related('release').filter(
        release=release,
        code=(code or '').strip().upper(),
    ).first()


@transaction.atomic
def import_catalog_items(release: CatalogRelease, items: list[dict]) -> int:
    if release.status != CatalogRelease.Status.DRAFT:
        raise PermissionDenied('Solo pueden importarse códigos en un catálogo en estado draft.')

    seen_codes: set[str] = set()
    to_create: list[CatalogItem] = []

    for row in items:
        raw_code = (row.get('code') or '').strip().upper()
        raw_label = (row.get('label') or '').strip()
        if not raw_code or not raw_label:
            raise ValidationError('Cada ítem debe incluir code y label no vacíos.')
        if raw_code in seen_codes:
            raise ValidationError(f'Código duplicado en el lote de importación: {raw_code}')
        seen_codes.add(raw_code)
        to_create.append(
            CatalogItem(
                release=release,
                code=raw_code,
                label=raw_label,
                metadata=row.get('metadata') or {},
            )
        )

    existing = set(
        CatalogItem.objects.filter(release=release, code__in=seen_codes).values_list(
            'code', flat=True
        )
    )
    if existing:
        raise ValidationError(
            f'Los siguientes códigos ya existen en esta versión: {", ".join(sorted(existing))}'
        )

    CatalogItem.objects.bulk_create(to_create)
    return len(to_create)
