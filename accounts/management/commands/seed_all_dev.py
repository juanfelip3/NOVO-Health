import os

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Membership, MembershipGrant, Role, User
from audit.models import AuditEvent
from audit.services import record_audit_event
from documents.models import Document
from documents.storage import store_private_document
from events.models import InboxEvent, OutboxEvent
from events.services import enqueue_outbox_event, mark_outbox_published
from patients.models import (
    Affiliation,
    Patient,
    PatientAuthorization,
    PatientIdentifier,
    PatientIdentityCase,
    Payer,
)
from practitioners.models import Practitioner, PractitionerService, Service
from tenants.models import Branch, Tenant
from terminology.models import CatalogItem, CatalogRelease

SAMPLE_PDF_BYTES = (
    b'%PDF-1.4\n'
    b'1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n'
    b'2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n'
    b'%%EOF\n'
)
SAMPLE_JSON_BYTES = (
    b'{"demo": true, "tipo": "muestra_sintetica", "codigo_servicio": "890201", "cantidad": 1}\n'
)


class Command(BaseCommand):
    help = (
        'Ejecuta de forma idempotente todos los seeders sintéticos de desarrollo '
        'y garantiza datos de muestra en las 21 tablas de negocio.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--password',
            default=None,
            help='Contraseña de desarrollo para los usuarios (o variable DEV_SEED_PASSWORD).',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('seed_all_dev solo puede ejecutarse en desarrollo (DEBUG=True).')

        password = options['password'] or os.environ.get('DEV_SEED_PASSWORD')
        if not password:
            raise CommandError(
                'Debe especificar --password o definir la variable DEV_SEED_PASSWORD.'
            )

        call_command('seed_dev_users', password=password, stdout=self.stdout)
        call_command('seed_dev_catalogs', stdout=self.stdout)
        call_command('seed_dev_practitioners', stdout=self.stdout)
        call_command('seed_dev_patients', stdout=self.stdout)

        tenant = Tenant.objects.get(tax_id='900000001-1')
        admin_membership = Membership.objects.get(
            tenant=tenant, user__email='admin@novohealth.local'
        )
        demo_patient = PatientIdentifier.objects.select_related('patient').get(
            tenant=tenant, id_type='CC', issuer='CO', id_value='DEMO001', valid_to__isnull=True
        ).patient

        # 1. Documentos privados sintéticos (document)
        consent_doc = Document.objects.filter(
            tenant=tenant, original_filename='consentimiento_demo_001.pdf'
        ).first()
        if consent_doc is None:
            stored_pdf = store_private_document(
                tenant_id=tenant.id,
                data=SAMPLE_PDF_BYTES,
                filename='consentimiento_demo_001.pdf',
                declared_content_type='application/pdf',
            )
            consent_doc = Document.objects.create(
                tenant=tenant,
                storage_key=stored_pdf.storage_key,
                original_filename=stored_pdf.original_filename,
                media_type=stored_pdf.media_type,
                size_bytes=stored_pdf.size_bytes,
                sha256=stored_pdf.sha256,
                classification=Document.Classification.CLINICAL,
                legal_hold=True,
            )

        if not Document.objects.filter(
            tenant=tenant, original_filename='muestra_rips_demo.json'
        ).exists():
            stored_json = store_private_document(
                tenant_id=tenant.id,
                data=SAMPLE_JSON_BYTES,
                filename='muestra_rips_demo.json',
                declared_content_type='application/json',
            )
            Document.objects.create(
                tenant=tenant,
                storage_key=stored_json.storage_key,
                original_filename=stored_json.original_filename,
                media_type=stored_json.media_type,
                size_bytes=stored_json.size_bytes,
                sha256=stored_json.sha256,
                classification=Document.Classification.REGULATORY,
            )

        # 2. Autorización / consentimiento documentado (patient_authorization)
        PatientAuthorization.objects.get_or_create(
            tenant=tenant,
            patient=demo_patient,
            purpose='tratamiento_asistencial_y_seguimiento',
            defaults={
                'representative_ref': 'TITULAR-DEMO001',
                'legal_basis': 'ley_1581_autorizacion_sintetica',
                'document': consent_doc,
            },
        )

        # 3. Caso de revisión de duplicidad sin fusión (patient_identity_case)
        if not PatientIdentityCase.objects.filter(tenant=tenant).exists():
            candidate = Patient.objects.create(
                tenant=tenant,
                given_names='Maria',
                family_names='Demo Caribe (Candidato)',
                municipality_code='08001',
                status=Patient.Status.REVIEW,
            )
            PatientIdentityCase.objects.create(
                tenant=tenant,
                patient=demo_patient,
                candidate=candidate,
                status=PatientIdentityCase.Status.OPEN,
                decision_reason=(
                    'Caso sintético de muestra: posible coincidencia con CC DEMO001 para '
                    'probar la bandeja de revisión manual.'
                ),
            )

        # 4. Eventos durables (outbox_event / inbox_event)
        published_event = OutboxEvent.objects.filter(
            tenant=tenant, event_type='PatientRegisteredDemo'
        ).first()
        if published_event is None:
            published_event = enqueue_outbox_event(
                tenant=tenant,
                event_type='PatientRegisteredDemo',
                aggregate_type='patient',
                aggregate_id=demo_patient.id,
                payload={'demo': True, 'patient_id': str(demo_patient.id)},
            )
            mark_outbox_published(published_event)

        if not InboxEvent.objects.filter(
            tenant=tenant, event=published_event, consumer_key='trace.projection'
        ).exists():
            InboxEvent.objects.create(
                tenant=tenant,
                event=published_event,
                consumer_key='trace.projection',
            )

        if not OutboxEvent.objects.filter(
            tenant=tenant, event_type='DocumentStoredDemo'
        ).exists():
            enqueue_outbox_event(
                tenant=tenant,
                event_type='DocumentStoredDemo',
                aggregate_type='document',
                aggregate_id=consent_doc.id,
                payload={'demo': True, 'classification': consent_doc.classification},
            )

        # 5. Eventos de auditoría inicial (audit_event)
        if not AuditEvent.objects.filter(tenant=tenant, action='seed.dev.bootstrap').exists():
            record_audit_event(
                tenant=tenant,
                actor=admin_membership,
                action='seed.dev.bootstrap',
                target_type='tenant',
                target_id=tenant.id,
                purpose='carga_datos_sinteticos_desarrollo',
                outcome=AuditEvent.Outcome.ALLOWED,
                metadata={'source': 'seed_all_dev'},
            )
            record_audit_event(
                tenant=tenant,
                actor=admin_membership,
                action='document.upload',
                target_type='document',
                target_id=consent_doc.id,
                outcome=AuditEvent.Outcome.ALLOWED,
                metadata={'media_type': consent_doc.media_type, 'size_bytes': consent_doc.size_bytes},
            )
            record_audit_event(
                tenant=tenant,
                actor=admin_membership,
                action='patient.create',
                target_type='patient',
                target_id=demo_patient.id,
                outcome=AuditEvent.Outcome.ALLOWED,
                metadata={'has_identifier': True},
            )

        summary_models = [
            ('tenant', Tenant),
            ('branch', Branch),
            ('app_user', User),
            ('role', Role),
            ('membership', Membership),
            ('membership_grant', MembershipGrant),
            ('audit_event', AuditEvent),
            ('document', Document),
            ('outbox_event', OutboxEvent),
            ('inbox_event', InboxEvent),
            ('catalog_release', CatalogRelease),
            ('catalog_item', CatalogItem),
            ('practitioner', Practitioner),
            ('service', Service),
            ('practitioner_service', PractitionerService),
            ('payer', Payer),
            ('patient', Patient),
            ('patient_identifier', PatientIdentifier),
            ('patient_identity_case', PatientIdentityCase),
            ('affiliation', Affiliation),
            ('patient_authorization', PatientAuthorization),
        ]

        self.stdout.write('')
        self.stdout.write('Resumen de registros por tabla:')
        for table_name, model_cls in summary_models:
            self.stdout.write(f'  {table_name:24s}: {model_cls.objects.count()}')

        self.stdout.write(self.style.SUCCESS('Seeder maestro seed_all_dev completado.'))
