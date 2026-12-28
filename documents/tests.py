import hashlib
from pathlib import Path

import pytest
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from audit.models import AuditEvent
from documents.models import Document
from tenants.models import Tenant

MINIMAL_PDF = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n'


@pytest.fixture(autouse=True)
def documents_test_settings(settings, tmp_path):
    settings.MFA_ENABLED = False
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    settings.PRIVATE_STORAGE_ROOT = str(tmp_path / 'private_storage')
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def doc_setup(db):
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe', tax_id='900111222-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andina', tax_id='900333444-2')

    user_a = User.objects.create_user(email='docs_a@ips.co', password='ClaveSegura!2026')
    user_b = User.objects.create_user(email='docs_b@ips.co', password='ClaveSegura!2026')

    role_a = Role.objects.create(
        tenant=tenant_a,
        name='Gestor Documental A',
        permissions=['core.document.view', 'core.document.manage'],
    )
    role_b = Role.objects.create(
        tenant=tenant_b,
        name='Gestor Documental B',
        permissions=['core.document.view', 'core.document.manage'],
    )

    mem_a = Membership.objects.create(tenant=tenant_a, user=user_a)
    mem_b = Membership.objects.create(tenant=tenant_b, user=user_b)

    MembershipGrant.objects.create(tenant=tenant_a, membership=mem_a, role=role_a)
    MembershipGrant.objects.create(tenant=tenant_b, membership=mem_b, role=role_b)

    client_a = APIClient()
    client_a.post(
        '/api/v1/auth/login/',
        {'email': 'docs_a@ips.co', 'password': 'ClaveSegura!2026'},
        format='json',
    )
    client_b = APIClient()
    client_b.post(
        '/api/v1/auth/login/',
        {'email': 'docs_b@ips.co', 'password': 'ClaveSegura!2026'},
        format='json',
    )

    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'client_a': client_a,
        'client_b': client_b,
    }


@pytest.mark.django_db
class TestPrivateDocuments:
    def test_upload_download_versioning_and_cross_tenant_isolation(self, doc_setup):
        client_a = doc_setup['client_a']
        client_b = doc_setup['client_b']

        pdf_file = SimpleUploadedFile('consentimiento.pdf', MINIMAL_PDF, content_type='application/pdf')
        upload_res = client_a.post(
            '/api/v1/documents/',
            {'file': pdf_file, 'classification': 'clinical'},
            format='multipart',
        )
        assert upload_res.status_code == 201
        doc_id = upload_res.data['id']
        expected_hash = hashlib.sha256(MINIMAL_PDF).hexdigest()
        assert upload_res.data['sha256'] == expected_hash
        assert upload_res.data['media_type'] == 'application/pdf'
        assert upload_res.data['size_bytes'] == len(MINIMAL_PDF)

        # Descarga autorizada en Tenant A coincide con bytes y SHA-256
        dl_res = client_a.get(f'/api/v1/documents/{doc_id}/download/')
        assert dl_res.status_code == 200
        assert dl_res.content == MINIMAL_PDF
        assert dl_res.headers['X-Document-SHA256'] == expected_hash

        # Tenant B no puede ver metadatos ni descargar aunque conozca el UUID
        assert client_b.get(f'/api/v1/documents/{doc_id}/').status_code == 404
        assert client_b.get(f'/api/v1/documents/{doc_id}/download/').status_code == 404

        # Nueva versión enlazada en Tenant A funciona; en Tenant B falla
        v2_file = SimpleUploadedFile(
            'rips.json', b'{"version": 2}', content_type='application/json'
        )
        v2_res = client_a.post(
            '/api/v1/documents/',
            {
                'file': v2_file,
                'classification': 'regulatory',
                'previous_version': doc_id,
            },
            format='multipart',
        )
        assert v2_res.status_code == 201
        assert str(v2_res.data['previous_version']) == doc_id

        cross_v2 = SimpleUploadedFile(
            'rips_b.json', b'{"version": 2}', content_type='application/json'
        )
        cross_res = client_b.post(
            '/api/v1/documents/',
            {
                'file': cross_v2,
                'classification': 'regulatory',
                'previous_version': doc_id,
            },
            format='multipart',
        )
        assert cross_res.status_code == 400

        # Política legal_hold editable vía PATCH; borrado y mutación de hash prohibidos
        patch_res = client_a.patch(
            f'/api/v1/documents/{doc_id}/',
            {'legal_hold': True},
            format='json',
        )
        assert patch_res.status_code == 200
        assert patch_res.data['legal_hold'] is True

        doc_obj = Document.objects.get(id=doc_id)
        with pytest.raises(PermissionDenied):
            doc_obj.delete()

        doc_obj.sha256 = '0' * 64
        with pytest.raises(PermissionDenied):
            doc_obj.save()

    def test_rejects_xxe_xml_html_and_detects_storage_tampering(self, doc_setup, settings):
        client_a = doc_setup['client_a']

        # XXE bloqueado por defusedxml
        xxe_payload = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b'<root>&xxe;</root>'
        )
        xxe_file = SimpleUploadedFile('factura.xml', xxe_payload, content_type='application/xml')
        xxe_res = client_a.post(
            '/api/v1/documents/',
            {'file': xxe_file, 'classification': 'financial'},
            format='multipart',
        )
        assert xxe_res.status_code == 400

        # HTML / script rechazado
        html_file = SimpleUploadedFile(
            'malicioso.html', b'<html><script>alert(1)</script></html>', content_type='text/html'
        )
        html_res = client_a.post(
            '/api/v1/documents/',
            {'file': html_file, 'classification': 'other'},
            format='multipart',
        )
        assert html_res.status_code == 400

        # Alteración en disco detectada al descargar
        valid_xml = SimpleUploadedFile(
            'soporte.xml', b'<Invoice><Id>123</Id></Invoice>', content_type='application/xml'
        )
        ok_res = client_a.post(
            '/api/v1/documents/',
            {'file': valid_xml, 'classification': 'financial'},
            format='multipart',
        )
        assert ok_res.status_code == 201
        doc = Document.objects.get(id=ok_res.data['id'])

        stored_file = Path(settings.PRIVATE_STORAGE_ROOT) / doc.storage_key
        stored_file.write_bytes(b'<Invoice><Id>ALTERADO</Id></Invoice>')

        tampered_res = client_a.get(f'/api/v1/documents/{doc.id}/download/')
        assert tampered_res.status_code == 500
        assert AuditEvent.objects.filter(
            tenant=doc_setup['tenant_a'],
            action='document.download',
            target_id=doc.id,
            outcome=AuditEvent.Outcome.FAILED,
        ).exists()
