from datetime import date

import pytest
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from tenants.models import Tenant
from terminology.models import CatalogItem, CatalogRelease
from terminology.services import resolve_code


@pytest.fixture(autouse=True)
def terminology_test_settings(settings):
    settings.MFA_ENABLED = False
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def catalog_client(db):
    tenant = Tenant.objects.create(legal_name='IPS Caribe', tax_id='900111222-1')
    user = User.objects.create_user(email='cat@ips.co', password='ClaveSegura!2026')
    role = Role.objects.create(
        tenant=tenant,
        name='Gestor Catálogos',
        permissions=['core.catalog.view', 'core.catalog.manage'],
    )
    mem = Membership.objects.create(tenant=tenant, user=user)
    MembershipGrant.objects.create(tenant=tenant, membership=mem, role=role)

    client = APIClient()
    client.post(
        '/api/v1/auth/login/',
        {'email': 'cat@ips.co', 'password': 'ClaveSegura!2026'},
        format='json',
    )
    return client


@pytest.mark.django_db
class TestTerminologyCatalogs:
    def test_release_lifecycle_immutability_and_date_resolution(self, catalog_client):
        sha = 'a' * 64
        create_res = catalog_client.post(
            '/api/v1/catalog-releases/',
            {
                'catalog_key': 'CIE10',
                'version': '2026.1',
                'valid_from': '2026-01-01',
                'valid_to': '2026-12-31',
                'source_url': 'https://www.sispro.gov.co/',
                'sha256': sha,
            },
            format='json',
        )
        assert create_res.status_code == 201
        release_id = create_res.data['id']

        # No permite aprobar sin ítems
        assert catalog_client.post(f'/api/v1/catalog-releases/{release_id}/approve/').status_code == 400

        # Importar códigos en borrador
        import_res = catalog_client.post(
            f'/api/v1/catalog-releases/{release_id}/import-items/',
            {
                'items': [
                    {'code': 'i10x', 'label': 'Hipertensión esencial'},
                    {'code': 'E119', 'label': 'Diabetes tipo 2'},
                ]
            },
            format='json',
        )
        assert import_res.status_code == 201
        assert import_res.data['imported_count'] == 2

        # Aprobar versión
        approve_res = catalog_client.post(f'/api/v1/catalog-releases/{release_id}/approve/')
        assert approve_res.status_code == 200
        assert approve_res.data['status'] == 'approved'

        # Publicado es inmutable: no deja importar más ni editar ítem ni borrar release
        assert (
            catalog_client.post(
                f'/api/v1/catalog-releases/{release_id}/import-items/',
                {'items': [{'code': 'J00X', 'label': 'Resfriado'}]},
                format='json',
            ).status_code
            == 400
        )

        release_obj = CatalogRelease.objects.get(id=release_id)
        item_obj = CatalogItem.objects.get(release=release_obj, code='I10X')
        with pytest.raises(PermissionDenied):
            item_obj.label = 'Alterado'
            item_obj.save()
        with pytest.raises(PermissionDenied):
            release_obj.delete()

        # Resolución por fecha y catálogo correcto (DB-29)
        assert resolve_code('CIE10', 'I10X', on_date=date(2026, 6, 15)) is not None
        assert resolve_code('CUPS', 'I10X', on_date=date(2026, 6, 15)) is None
        assert resolve_code('CIE10', 'I10X', on_date=date(2025, 12, 31)) is None

        # Búsqueda por API filtrada por vigencia
        search_res = catalog_client.get(
            '/api/v1/catalog-items/?catalog_key=CIE10&search=hiper&on_date=2026-06-15'
        )
        assert search_res.status_code == 200
        assert search_res.data['count'] == 1
        assert search_res.data['results'][0]['code'] == 'I10X'

        # No permite aprobar segunda versión con vigencia solapada
        overlap_res = catalog_client.post(
            '/api/v1/catalog-releases/',
            {
                'catalog_key': 'CIE10',
                'version': '2026.2',
                'valid_from': '2026-07-01',
                'source_url': 'https://www.sispro.gov.co/',
                'sha256': 'b' * 64,
            },
            format='json',
        )
        overlap_id = overlap_res.data['id']
        catalog_client.post(
            f'/api/v1/catalog-releases/{overlap_id}/import-items/',
            {'items': [{'code': 'I10X', 'label': 'Hipertensión'}]},
            format='json',
        )
        assert (
            catalog_client.post(f'/api/v1/catalog-releases/{overlap_id}/approve/').status_code
            == 400
        )

        # Retirar versión aprobada conserva histórico
        retire_res = catalog_client.post(f'/api/v1/catalog-releases/{release_id}/retire/')
        assert retire_res.status_code == 200
        assert retire_res.data['status'] == 'retired'
        assert CatalogItem.objects.filter(release_id=release_id).count() == 2

    def test_seed_dev_catalogs_is_idempotent(self, settings):
        settings.DEBUG = True
        call_command('seed_dev_catalogs')
        call_command('seed_dev_catalogs')
        assert CatalogRelease.objects.filter(status=CatalogRelease.Status.APPROVED).count() == 5
        assert resolve_code('CIE10', 'I10X', on_date=date(2026, 6, 1)) is not None
        assert resolve_code('CUPS', '890201', on_date=date(2026, 6, 1)) is not None
