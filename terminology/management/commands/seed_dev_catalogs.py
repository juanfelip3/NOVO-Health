import hashlib
import json
from datetime import date

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from terminology.models import CatalogRelease
from terminology.services import import_catalog_items

DEV_CATALOGS: list[dict] = [
    {
        'catalog_key': 'CIE10',
        'version': '2026-dev-sintetico',
        'valid_from': date(2026, 1, 1),
        'source_url': 'https://www.sispro.gov.co/ (muestra sintética de desarrollo)',
        'items': [
            {'code': 'I10X', 'label': 'Hipertensión esencial (primaria)'},
            {'code': 'E119', 'label': 'Diabetes mellitus tipo 2, sin mención de complicación'},
            {'code': 'J00X', 'label': 'Rinofaringitis aguda (resfriado común)'},
            {'code': 'J069', 'label': 'Infección aguda de las vías respiratorias superiores, no especificada'},
            {'code': 'K297', 'label': 'Gastritis, no especificada'},
            {'code': 'M545', 'label': 'Lumbago no especificado'},
            {'code': 'R51X', 'label': 'Cefalea'},
            {'code': 'Z000', 'label': 'Examen médico general'},
        ],
    },
    {
        'catalog_key': 'CUPS',
        'version': '2026-dev-sintetico',
        'valid_from': date(2026, 1, 1),
        'source_url': 'https://www.minsalud.gov.co/ (muestra sintética de desarrollo)',
        'items': [
            {'code': '890201', 'label': 'Consulta de primera vez por medicina general'},
            {'code': '890301', 'label': 'Consulta de control o de seguimiento por medicina general'},
            {'code': '902210', 'label': 'Hemograma IV (hemoglobina, hematocrito, recuento)'},
            {'code': '903841', 'label': 'Glucosa en suero u otro fluido'},
            {'code': '903818', 'label': 'Colesterol total'},
            {'code': '931001', 'label': 'Terapia física integral'},
        ],
    },
    {
        'catalog_key': 'MEDICAMENTOS',
        'version': '2026-dev-sintetico',
        'valid_from': date(2026, 1, 1),
        'source_url': 'https://www.invima.gov.co/ (muestra sintética de desarrollo)',
        'items': [
            {'code': 'CUM-ACET-500', 'label': 'Acetaminofén 500 mg tableta', 'metadata': {'unit': 'tableta'}},
            {'code': 'CUM-LOSA-050', 'label': 'Losartán potásico 50 mg tableta', 'metadata': {'unit': 'tableta'}},
            {'code': 'CUM-METF-850', 'label': 'Metformina clorhidrato 850 mg tableta', 'metadata': {'unit': 'tableta'}},
            {'code': 'CUM-OMEP-020', 'label': 'Omeprazol 20 mg cápsula', 'metadata': {'unit': 'capsula'}},
        ],
    },
    {
        'catalog_key': 'TERRITORIO',
        'version': 'DIVIPOLA-2026-dev',
        'valid_from': date(2026, 1, 1),
        'source_url': 'https://www.dane.gov.co/ (muestra sintética de desarrollo)',
        'items': [
            {'code': '08001', 'label': 'Barranquilla, Atlántico'},
            {'code': '08758', 'label': 'Soledad, Atlántico'},
            {'code': '08573', 'label': 'Puerto Colombia, Atlántico'},
            {'code': '11001', 'label': 'Bogotá, D.C.'},
            {'code': '05001', 'label': 'Medellín, Antioquia'},
            {'code': '76001', 'label': 'Cali, Valle del Cauca'},
        ],
    },
    {
        'catalog_key': 'ESPECIALIDAD',
        'version': '2026-dev-sintetico',
        'valid_from': date(2026, 1, 1),
        'source_url': 'https://www.minsalud.gov.co/ (muestra sintética de desarrollo)',
        'items': [
            {'code': 'MED-GEN', 'label': 'Medicina General'},
            {'code': 'MED-INT', 'label': 'Medicina Interna'},
            {'code': 'FISIOT', 'label': 'Fisioterapia'},
            {'code': 'ENF-GEN', 'label': 'Enfermería'},
        ],
    },
]


class Command(BaseCommand):
    help = 'Carga versiones sintéticas aprobadas de catálogos base para desarrollo local.'

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('seed_dev_catalogs solo puede ejecutarse en desarrollo (DEBUG=True).')

        for spec in DEV_CATALOGS:
            raw_json = json.dumps(spec['items'], sort_keys=True, ensure_ascii=False).encode('utf-8')
            sha = hashlib.sha256(raw_json).hexdigest()

            release, created = CatalogRelease.objects.get_or_create(
                catalog_key=spec['catalog_key'],
                version=spec['version'],
                defaults={
                    'valid_from': spec['valid_from'],
                    'source_url': spec['source_url'],
                    'sha256': sha,
                    'status': CatalogRelease.Status.DRAFT,
                },
            )
            if created:
                count = import_catalog_items(release, spec['items'])
                release.status = CatalogRelease.Status.APPROVED
                release.save()
                self.stdout.write(
                    f"  OK: {release.catalog_key} {release.version} ({count} códigos, approved)"
                )
            else:
                self.stdout.write(f"  SKIP (ya existe): {release.catalog_key} {release.version}")

        self.stdout.write(self.style.SUCCESS('Catálogos sintéticos de desarrollo listos.'))
