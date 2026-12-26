import os
from datetime import UTC, date, datetime
from decimal import Decimal

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Membership, MembershipGrant, Role, User
from audit.models import AuditEvent
from audit.services import record_audit_event
from billing.models import (
    BillingAdjustment,
    BillingAdjustmentItem,
    Claim,
    ClaimResponse,
    Contract,
    Filing,
    Invoice,
    InvoiceItem,
    InvoiceItemAllocation,
    InvoiceParty,
    Payment,
    PaymentAllocation,
    Receivable,
    Tariff,
)
from billing.services import (
    allocate_payment_to_receivable,
    allocate_source_to_invoice_item,
    issue_invoice,
    recalculate_invoice_total,
    validate_billing_adjustment,
)
from clinical.models import (
    ClinicalAmendment,
    ClinicalHistory,
    ClinicalNote,
    ClinicalTemplate,
    Diagnosis,
    Encounter,
    EncounterSnapshot,
    MedicalRecord,
    Observation,
)
from clinical.services import close_encounter, create_clinical_amendment, open_encounter
from documents.models import Document
from documents.storage import store_private_document
from events.models import InboxEvent, OutboxEvent
from events.services import enqueue_outbox_event, mark_outbox_published
from orders.models import (
    Authorization,
    Dispensation,
    ExternalIdentifier,
    MedicalOrder,
    OrderItem,
    ServiceDelivery,
    SourceSystem,
)
from orders.services import issue_medical_order, record_dispensation, record_service_delivery
from patients.models import (
    Affiliation,
    Patient,
    PatientAuthorization,
    PatientIdentifier,
    PatientIdentityCase,
    Payer,
)
from practitioners.models import Practitioner, PractitionerService, Service
from regulatory.models import (
    IntegrationAttempt,
    IntegrationConfig,
    IntegrationOperation,
    RdaDocument,
    RdaSubmission,
    RegulatoryRelease,
    RipsDocument,
    RipsSubmission,
    ValidationResult,
    ValidationRule,
    ValidationRun,
)
from regulatory.services import (
    create_idempotent_operation,
    generate_rda_document,
    generate_rips_document,
    prevalidate_rda_document,
    prevalidate_rips_document,
)
from scheduling.models import Admission, Appointment, ScheduleBlock
from tenants.models import Branch, Tenant
from terminology.models import CatalogItem, CatalogRelease
from trace.models import (
    AlertAction,
    CareAlert,
    CareJourney,
    CareRequirement,
    CareRequirementEvidence,
    MetricSnapshot,
    Reconciliation,
    ReconciliationEvidence,
    SourceCoverage,
    TraceEvent,
)
from trace.services import act_on_care_alert, attach_requirement_evidence, evaluate_reconciliation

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
        'y garantiza datos de muestra en todas las tablas de negocio.'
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

        # 5. Agenda y admisión sintéticas (schedule_block, appointment, admission)
        dr_carlos = Practitioner.objects.get(tenant=tenant, id_type='CC', id_number='1000000101')
        sede_norte = Branch.objects.get(tenant=tenant, name='Sede Norte')
        srv_mg_norte = Service.objects.get(tenant=tenant, branch=sede_norte, service_code='MG-01')
        eps_demo = Payer.objects.get(tenant=tenant, payer_code='EPS-DEMO-01')

        if not ScheduleBlock.objects.filter(tenant=tenant, practitioner=dr_carlos).exists():
            ScheduleBlock.objects.create(
                tenant=tenant,
                practitioner=dr_carlos,
                service=srv_mg_norte,
                starts_at=datetime(2026, 12, 28, 13, 0, tzinfo=UTC),
                ends_at=datetime(2026, 12, 28, 17, 0, tzinfo=UTC),
                kind=ScheduleBlock.Kind.AVAILABLE,
                reason='Jornada consulta externa mañana (UTC-5)',
            )

        demo_appt = Appointment.objects.filter(tenant=tenant, patient=demo_patient).first()
        if demo_appt is None:
            demo_appt = Appointment.objects.create(
                tenant=tenant,
                patient=demo_patient,
                practitioner=dr_carlos,
                service=srv_mg_norte,
                starts_at=datetime(2026, 12, 28, 14, 0, tzinfo=UTC),
                ends_at=datetime(2026, 12, 28, 14, 30, tzinfo=UTC),
                status=Appointment.Status.SCHEDULED,
                reason='Control medicina general (sintético)',
            )

        demo_admission = Admission.objects.filter(tenant=tenant, patient=demo_patient).first()
        if demo_admission is None:
            demo_admission = Admission.objects.create(
                tenant=tenant,
                patient=demo_patient,
                appointment=demo_appt,
                branch=sede_norte,
                payer=eps_demo,
                coverage_status=Admission.CoverageStatus.VERIFIED,
                status=Admission.Status.OPEN,
            )

        # 6. Historia clínica sintética (9 tablas de clinical)
        medico_membership = Membership.objects.get(
            tenant=tenant, user__email='medico@novohealth.local'
        )
        template_mg, _ = ClinicalTemplate.objects.get_or_create(
            tenant=tenant,
            name='Consulta Externa Medicina General',
            version=1,
            defaults={
                'specialty_code': 'MG',
                'schema': {
                    'required': ['motivo_consulta', 'enfermedad_actual', 'plan'],
                    'fields': [
                        'motivo_consulta',
                        'enfermedad_actual',
                        'examen_fisico',
                        'analisis',
                        'plan',
                    ],
                },
                'status': ClinicalTemplate.Status.APPROVED,
            },
        )
        if not Encounter.objects.filter(tenant=tenant, patient=demo_patient).exists():
            cie_item = CatalogItem.objects.filter(
                release__catalog_key='CIE10', release__status=CatalogRelease.Status.APPROVED
            ).first()
            enc = open_encounter(
                tenant=tenant,
                actor_membership=medico_membership,
                patient=demo_patient,
                practitioner=dr_carlos,
                service=srv_mg_norte,
                admission=demo_admission,
                clinical_context={'modality': 'ambulatoria', 'origin': 'seed_all_dev'},
            )
            note = ClinicalNote.objects.create(
                tenant=tenant,
                encounter=enc,
                template=template_mg,
                author=dr_carlos,
                note_type=ClinicalNote.NoteType.ANAMNESIS,
                content={
                    'motivo_consulta': 'Control ambulatorio preventivo (dato sintético).',
                    'enfermedad_actual': 'Paciente asintomático en seguimiento periódico.',
                    'examen_fisico': 'Signos vitales estables, sin hallazgos patológicos.',
                    'analisis': 'Evolución favorable en control preventivo.',
                    'plan': 'Continuar hábitos saludables y control programado.',
                },
            )
            Observation.objects.create(
                tenant=tenant,
                encounter=enc,
                local_code='BP_SYSTOLIC',
                value_numeric=118,
                unit_code='mmHg',
                author=dr_carlos,
            )
            ClinicalHistory.objects.create(
                tenant=tenant,
                record=enc.record,
                encounter=enc,
                category=ClinicalHistory.Category.ALLERGY,
                description='Sin alergias medicamentosas conocidas (registro sintético).',
                status=ClinicalHistory.Status.ACTIVE,
                recorded_by=dr_carlos,
            )
            Diagnosis.objects.create(
                tenant=tenant,
                encounter=enc,
                code=cie_item,
                diagnosis_role=Diagnosis.Role.PRIMARY,
                diagnosis_type=Diagnosis.DiagnosisType.CONFIRMED_NEW,
                author=dr_carlos,
            )
            close_encounter(encounter=enc, actor_membership=medico_membership)
            note.refresh_from_db()
            create_clinical_amendment(
                tenant=tenant,
                actor_membership=medico_membership,
                note=note,
                author=dr_carlos,
                reason='Aclaración sintética de recomendaciones preventivas.',
                content={'aclaracion': 'Se refuerza hidratación y signos de alarma generales.'},
            )

        # 7. Órdenes médicas, prestaciones efectivas y dispensación (7 tablas de orders)
        internal_source, _ = SourceSystem.objects.get_or_create(
            tenant=tenant,
            external_namespace='novo.ips.caribe.internal',
            defaults={
                'name': 'NOVO Health Interno (IPS Caribe)',
                'source_type': SourceSystem.SourceType.INTERNAL,
            },
        )
        pharmacy_source, _ = SourceSystem.objects.get_or_create(
            tenant=tenant,
            external_namespace='farmacia.demo.caribe',
            defaults={
                'name': 'Gestor Farmacéutico Demo',
                'source_type': SourceSystem.SourceType.PHARMACY,
            },
        )
        demo_encounter = Encounter.objects.filter(tenant=tenant, patient=demo_patient).first()
        if demo_encounter is not None and not MedicalOrder.objects.filter(tenant=tenant).exists():
            cups_item = CatalogItem.objects.filter(
                release__catalog_key='CUPS', release__status=CatalogRelease.Status.APPROVED
            ).first()
            med_item = CatalogItem.objects.filter(
                release__catalog_key='MEDICAMENTOS', release__status=CatalogRelease.Status.APPROVED
            ).first()
            gestor_membership = Membership.objects.get(
                tenant=tenant, user__email='gestor@novohealth.local'
            )

            order = MedicalOrder.objects.create(
                tenant=tenant,
                encounter=demo_encounter,
                author=dr_carlos,
            )
            srv_order_item = OrderItem.objects.create(
                tenant=tenant,
                order=order,
                code=cups_item,
                kind=OrderItem.Kind.SERVICE,
                quantity=1,
                unit_code='SESION',
            )
            med_order_item = OrderItem.objects.create(
                tenant=tenant,
                order=order,
                code=med_item,
                kind=OrderItem.Kind.MEDICATION,
                quantity=30,
                unit_code='TABLETA',
                dosage_instructions='1 tableta cada 24 horas vía oral (sintético).',
            )
            issue_medical_order(order=order, actor_membership=medico_membership)

            Authorization.objects.create(
                tenant=tenant,
                order_item=srv_order_item,
                payer=eps_demo,
                reference='AUT-DEMO-2026-0001',
                quantity=1,
                unit_code='SESION',
                status=Authorization.Status.APPROVED,
            )
            ExternalIdentifier.objects.get_or_create(
                tenant=tenant,
                source=pharmacy_source,
                entity_type='patient',
                external_id='FAR-PAT-DEMO001',
                defaults={'internal_id': demo_patient.id},
            )
            record_service_delivery(
                tenant=tenant,
                actor_membership=medico_membership,
                data={
                    'encounter': demo_encounter,
                    'patient': demo_patient,
                    'order_item': srv_order_item,
                    'code': cups_item,
                    'quantity': 1,
                    'unit_code': 'SESION',
                    'source': internal_source,
                    'external_event_key': 'DEMO-SRV-DELIV-001',
                },
            )
            record_dispensation(
                tenant=tenant,
                actor_membership=gestor_membership,
                data={
                    'order_item': med_order_item,
                    'patient': demo_patient,
                    'medication_code': med_item,
                    'source': pharmacy_source,
                    'quantity': 30,
                    'unit_code': 'TABLETA',
                    'lot_ref': 'LOTE-SYN-2026A',
                    'external_event_key': 'DEMO-DISP-001',
                },
            )

        # 8. Facturación (FEV) y Cartera/Glosas (14 tablas de billing)
        facturador_membership = Membership.objects.get(
            tenant=tenant, user__email='facturador@novohealth.local'
        )
        demo_contract, _ = Contract.objects.get_or_create(
            tenant=tenant,
            reference='CTR-EPS-DEMO-2026',
            defaults={
                'payer': eps_demo,
                'modality': Contract.Modality.EVENT,
                'valid_from': date(2026, 1, 1),
                'status': Contract.Status.ACTIVE,
            },
        )
        cups_item = CatalogItem.objects.filter(
            release__catalog_key='CUPS', release__status=CatalogRelease.Status.APPROVED
        ).first()
        demo_tariff, _ = Tariff.objects.get_or_create(
            tenant=tenant,
            contract=demo_contract,
            code=cups_item,
            unit_code='SESION',
            version=1,
            defaults={
                'unit_price': Decimal('85000.0000'),
                'valid_from': date(2026, 1, 1),
            },
        )
        if not Invoice.objects.filter(tenant=tenant).exists():
            demo_delivery = ServiceDelivery.objects.filter(
                tenant=tenant, status=ServiceDelivery.Status.CONFIRMED
            ).first()
            inv = Invoice.objects.create(
                tenant=tenant,
                payer=eps_demo,
                contract=demo_contract,
                currency='COP',
            )
            inv_item = InvoiceItem.objects.create(
                tenant=tenant,
                invoice=inv,
                tariff=demo_tariff,
                code=cups_item,
                quantity=Decimal(1),
                unit_code='SESION',
                unit_price=demo_tariff.unit_price,
                patient=demo_patient,
            )
            recalculate_invoice_total(inv)
            if demo_delivery is not None:
                allocate_source_to_invoice_item(
                    tenant=tenant,
                    invoice_item=inv_item,
                    service_delivery=demo_delivery,
                    allocated_quantity=Decimal(1),
                    unit_code='SESION',
                    allocated_amount=inv_item.net_amount,
                )
            issued_inv, receivable = issue_invoice(
                invoice=inv,
                actor_membership=facturador_membership,
            )
            adj = BillingAdjustment.objects.create(
                tenant=tenant,
                invoice=issued_inv,
                adjustment_type=BillingAdjustment.AdjustmentType.CREDIT,
                reason_code='DESC-DEMO',
                amount=Decimal('5000.00'),
            )
            BillingAdjustmentItem.objects.create(
                tenant=tenant,
                adjustment=adj,
                invoice_item=inv_item,
                quantity=Decimal(1),
                unit_code='SESION',
                amount=Decimal('5000.00'),
                reason_code='DESC-DEMO',
            )
            validate_billing_adjustment(adjustment=adj, actor_membership=facturador_membership)

            filing = Filing.objects.create(
                tenant=tenant,
                invoice=issued_inv,
                reference='RAD-DEMO-2026-001',
                filed_at=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
                status=Filing.Status.FILED,
            )
            claim = Claim.objects.create(
                tenant=tenant,
                filing=filing,
                invoice_item=inv_item,
                cause_code='GL-SOPORTE-01',
                disputed_amount=Decimal('10000.00'),
                status=Claim.Status.ANSWERED,
            )
            ClaimResponse.objects.create(
                tenant=tenant,
                claim=claim,
                response_text='Se adjunta soporte sintético de atención confirmada.',
                status=ClaimResponse.Status.SENT,
                responded_at=datetime(2026, 12, 28, 18, 0, tzinfo=UTC),
            )
            payment = Payment.objects.create(
                tenant=tenant,
                payer=eps_demo,
                reference='PAG-EPS-DEMO-001',
                amount=Decimal('40000.00'),
                status=Payment.Status.CONFIRMED,
            )
            allocate_payment_to_receivable(
                tenant=tenant,
                actor_membership=facturador_membership,
                payment=payment,
                receivable=receivable,
                amount=Decimal('40000.00'),
            )

        # 9. Regulación, RIPS JSON, FHIR/RDA e Integraciones (11 tablas de regulatory)
        rips_rel = RegulatoryRelease.objects.filter(
            standard=RegulatoryRelease.Standard.RIPS, version='2026.1-dev-sintetico'
        ).first()
        if rips_rel is None:
            rips_rel = RegulatoryRelease.objects.create(
                standard=RegulatoryRelease.Standard.RIPS,
                version='2026.1-dev-sintetico',
                norm_ref='Resolución 948 de 2026 (perfil conceptual de desarrollo)',
                effective_from=date(2026, 1, 1),
                manifest={'conceptual': True, 'catalogs': ['CIE10', 'CUPS', 'MEDICAMENTOS']},
                status=RegulatoryRelease.Status.DRAFT,
            )
            ValidationRule.objects.create(
                release=rips_rel,
                rule_code='RIPS_INV_DRAFT',
                origin=ValidationRule.Origin.INTERNAL,
                severity=ValidationRule.Severity.ERROR,
                description='La factura asociada debe estar emitida antes de presentar RIPS.',
            )
            ValidationRule.objects.create(
                release=rips_rel,
                rule_code='RIPS_MISSING_PATIENT',
                origin=ValidationRule.Origin.INTERNAL,
                severity=ValidationRule.Severity.WARNING,
                description='Concepto facturado sin paciente individual asignado.',
            )
            rips_rel.status = RegulatoryRelease.Status.APPROVED
            rips_rel.save()

        fhir_rel = RegulatoryRelease.objects.filter(
            standard=RegulatoryRelease.Standard.FHIR, version='IHCE-RDA-2026-dev'
        ).first()
        if fhir_rel is None:
            fhir_rel = RegulatoryRelease.objects.create(
                standard=RegulatoryRelease.Standard.FHIR,
                version='IHCE-RDA-2026-dev',
                norm_ref='Ley 2015 de 2020 / Resoluciones 866 y 1888 (perfil conceptual)',
                effective_from=date(2026, 1, 1),
                manifest={'fhir_version': 'R4', 'conceptual': True},
                status=RegulatoryRelease.Status.DRAFT,
            )
            ValidationRule.objects.create(
                release=fhir_rel,
                rule_code='RDA_ENC_NOT_CLOSED',
                origin=ValidationRule.Origin.INTERNAL,
                severity=ValidationRule.Severity.ERROR,
                description='La atención clínica debe estar cerrada antes de emitir un RDA.',
            )
            fhir_rel.status = RegulatoryRelease.Status.APPROVED
            fhir_rel.save()

        gov_source, _ = SourceSystem.objects.get_or_create(
            tenant=tenant,
            external_namespace='sandbox.minsalud.muv.ihce',
            defaults={
                'name': 'Ambiente Pruebas MUV / IHCE (Sandbox)',
                'source_type': SourceSystem.SourceType.GOVERNMENT,
            },
        )
        muv_cfg, _ = IntegrationConfig.objects.get_or_create(
            tenant=tenant,
            source=gov_source,
            environment=IntegrationConfig.Environment.SANDBOX,
            adapter_key='muv_rips_sandbox',
            defaults={
                'endpoint_ref': 'https://sandbox.sispro.example.co/muv/rips',
                'secret_ref': 'env://MUV_SANDBOX_CREDENTIALS',  # nosec B105 — referencia lógica, no secreto
                'enabled': False,
            },
        )
        ihce_cfg, _ = IntegrationConfig.objects.get_or_create(
            tenant=tenant,
            source=gov_source,
            environment=IntegrationConfig.Environment.SANDBOX,
            adapter_key='ihce_fhir_sandbox',
            defaults={
                'endpoint_ref': 'https://sandbox.ihce.example.co/fhir/r4',
                'secret_ref': 'env://IHCE_SANDBOX_CREDENTIALS',  # nosec B105 — referencia lógica, no secreto
                'enabled': False,
            },
        )
        auditor_membership = Membership.objects.get(
            tenant=tenant, user__email='auditor@novohealth.local'
        )
        if not RipsDocument.objects.filter(tenant=tenant).exists():
            demo_inv = Invoice.objects.filter(tenant=tenant).first()
            rips_doc = generate_rips_document(
                tenant=tenant,
                actor_membership=facturador_membership,
                release=rips_rel,
                invoice=demo_inv,
            )
            run_rips = prevalidate_rips_document(
                tenant=tenant,
                actor_membership=facturador_membership,
                rips_doc=rips_doc,
            )
            # Guardar al menos un hallazgo informativo para validar la tabla validation_result
            if not ValidationResult.objects.filter(tenant=tenant).exists():
                ValidationResult.objects.create(
                    tenant=tenant,
                    run=run_rips,
                    rule_code='RIPS_PREVAL_OK',
                    severity='info',
                    path='$',
                    message='Prevalidación local sin errores bloqueantes (no reemplaza MUV oficial).',
                )
            op_rips = create_idempotent_operation(
                tenant=tenant,
                actor_membership=facturador_membership,
                config=muv_cfg,
                operation_type='rips.submit_sandbox',
                idempotency_key=f'rips-{rips_doc.id}',
                request_document=rips_doc.json_document,
            )
            IntegrationAttempt.objects.create(
                tenant=tenant,
                operation=op_rips,
                attempt_number=1,
                outcome='queued_sandbox',
            )
            RipsSubmission.objects.create(
                tenant=tenant,
                rips=rips_doc,
                operation=op_rips,
                status=RipsSubmission.Status.PENDING,
            )

        if not RdaDocument.objects.filter(tenant=tenant).exists() and demo_encounter is not None:
            rda_doc = generate_rda_document(
                tenant=tenant,
                actor_membership=auditor_membership,
                release=fhir_rel,
                patient=demo_patient,
                kind=RdaDocument.Kind.OUTPATIENT,
                encounter=demo_encounter,
            )
            prevalidate_rda_document(
                tenant=tenant,
                actor_membership=auditor_membership,
                rda_doc=rda_doc,
            )
            op_rda = create_idempotent_operation(
                tenant=tenant,
                actor_membership=auditor_membership,
                config=ihce_cfg,
                operation_type='rda.submit_sandbox',
                idempotency_key=f'rda-{rda_doc.id}',
                request_document=rda_doc.payload_document,
            )
            RdaSubmission.objects.create(
                tenant=tenant,
                rda=rda_doc,
                operation=op_rda,
                status=RdaSubmission.Status.PENDING,
            )

        # 10. NOVO Trace, NOVO Integrity y Analítica (10 tablas finales de trace -> 75/75 del DER)
        trace_rel = RegulatoryRelease.objects.filter(
            standard=RegulatoryRelease.Standard.TRACE, version='2026.1-trace-dev'
        ).first()
        if trace_rel is None:
            trace_rel = RegulatoryRelease.objects.create(
                standard=RegulatoryRelease.Standard.TRACE,
                version='2026.1-trace-dev',
                norm_ref='Reglas internas NOVO Trace / Integrity v0.2',
                effective_from=date(2026, 1, 1),
                manifest={'rules': ['TRC_OBS_VS_BILLED']},
                status=RegulatoryRelease.Status.DRAFT,
            )
            ValidationRule.objects.create(
                release=trace_rel,
                rule_code='TRC_OBS_VS_BILLED',
                origin=ValidationRule.Origin.INTERNAL,
                severity=ValidationRule.Severity.WARNING,
                description='Compara prestaciones confirmadas verificables vs cantidad facturada en modalidad por evento.',
            )
            trace_rel.status = RegulatoryRelease.Status.APPROVED
            trace_rel.save()

        trace_rule = ValidationRule.objects.get(release=trace_rel, rule_code='TRC_OBS_VS_BILLED')
        gestor_membership = Membership.objects.get(
            tenant=tenant, user__email='gestor@novohealth.local'
        )
        demo_cov = SourceCoverage.objects.filter(tenant=tenant, source=internal_source).first()
        if demo_cov is None:
            demo_cov = SourceCoverage.objects.create(
                tenant=tenant,
                source=internal_source,
                data_kind=SourceCoverage.DataKind.DELIVERY,
                period_start=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
                period_end=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
                scope={'branch': 'Sede Norte', 'modality': 'ambulatoria'},
                coverage_status=SourceCoverage.CoverageStatus.COMPLETE,
            )

        if not CareJourney.objects.filter(tenant=tenant).exists():
            journey = CareJourney.objects.create(
                tenant=tenant,
                patient=demo_patient,
                encounter=demo_encounter,
                title='Seguimiento ambulatorio medicina general (sintético)',
                status=CareJourney.Status.OPEN,
            )
            srv_ord_item = OrderItem.objects.filter(
                tenant=tenant, kind=OrderItem.Kind.SERVICE
            ).first()
            demo_deliv = ServiceDelivery.objects.filter(
                tenant=tenant, status=ServiceDelivery.Status.CONFIRMED
            ).first()
            demo_inv_item = InvoiceItem.objects.filter(tenant=tenant).first()
            if srv_ord_item is not None:
                req = CareRequirement.objects.create(
                    tenant=tenant,
                    journey=journey,
                    order_item=srv_ord_item,
                    expected_quantity=srv_ord_item.quantity,
                    unit_code=srv_ord_item.unit_code,
                    coverage_status=CareRequirement.CoverageStatus.COMPLETE,
                )
                if demo_deliv is not None:
                    attach_requirement_evidence(
                        tenant=tenant,
                        actor_membership=gestor_membership,
                        requirement=req,
                        service_delivery=demo_deliv,
                        quantity=demo_deliv.quantity,
                        unit_code=demo_deliv.unit_code,
                        reason='Verificación inicial en seeder sintético.',
                    )
                    TraceEvent.objects.create(
                        tenant=tenant,
                        journey=journey,
                        requirement=req,
                        domain_event_id=demo_deliv.id,
                        source=internal_source,
                        event_type='orders.service_delivery.recorded',
                        reference_type='service_delivery',
                        reference_id=demo_deliv.id,
                    )
                rec, alert = evaluate_reconciliation(
                    tenant=tenant,
                    actor_membership=auditor_membership,
                    rule=trace_rule,
                    period_start=date(2026, 12, 1),
                    period_end=date(2026, 12, 31),
                    requirement=req,
                    invoice_item=demo_inv_item,
                    coverage=demo_cov,
                )
                if alert is None:
                    alert = CareAlert.objects.create(
                        tenant=tenant,
                        requirement=req,
                        reconciliation=rec,
                        rule=trace_rule,
                        fingerprint='0' * 64,
                        severity='low',
                        reason='Revisión operativa de control sintético en NOVO Trace.',
                        status=CareAlert.Status.OPEN,
                    )
                act_on_care_alert(
                    alert=alert,
                    actor_membership=gestor_membership,
                    action_type=AlertAction.ActionType.ASSIGN,
                    reason='Asignación inicial de seguimiento sintético.',
                    assigned_to=gestor_membership,
                )

        if not MetricSnapshot.objects.filter(tenant=tenant).exists():
            MetricSnapshot.objects.create(
                tenant=tenant,
                metric_key='continuity_verified_rate',
                metric_version=1,
                period_start=date(2026, 12, 1),
                period_end=date(2026, 12, 31),
                dimensions={'branch': 'Sede Norte'},
                numerator=Decimal('18.0000'),
                denominator=Decimal('20.0000'),
                unknown_count=2,
            )

        # 11. Eventos de auditoría inicial (audit_event)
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
            ('schedule_block', ScheduleBlock),
            ('appointment', Appointment),
            ('admission', Admission),
            ('medical_record', MedicalRecord),
            ('clinical_template', ClinicalTemplate),
            ('encounter', Encounter),
            ('encounter_snapshot', EncounterSnapshot),
            ('clinical_note', ClinicalNote),
            ('clinical_amendment', ClinicalAmendment),
            ('clinical_history', ClinicalHistory),
            ('observation', Observation),
            ('diagnosis', Diagnosis),
            ('medical_order', MedicalOrder),
            ('order_item', OrderItem),
            ('authorization', Authorization),
            ('source_system', SourceSystem),
            ('external_identifier', ExternalIdentifier),
            ('service_delivery', ServiceDelivery),
            ('dispensation', Dispensation),
            ('contract', Contract),
            ('tariff', Tariff),
            ('invoice', Invoice),
            ('invoice_party', InvoiceParty),
            ('invoice_item', InvoiceItem),
            ('invoice_item_allocation', InvoiceItemAllocation),
            ('billing_adjustment', BillingAdjustment),
            ('billing_adjustment_item', BillingAdjustmentItem),
            ('filing', Filing),
            ('claim', Claim),
            ('claim_response', ClaimResponse),
            ('receivable', Receivable),
            ('payment', Payment),
            ('payment_allocation', PaymentAllocation),
            ('regulatory_release', RegulatoryRelease),
            ('validation_rule', ValidationRule),
            ('integration_config', IntegrationConfig),
            ('integration_operation', IntegrationOperation),
            ('integration_attempt', IntegrationAttempt),
            ('rips_document', RipsDocument),
            ('rips_submission', RipsSubmission),
            ('rda_document', RdaDocument),
            ('rda_submission', RdaSubmission),
            ('validation_run', ValidationRun),
            ('validation_result', ValidationResult),
            ('source_coverage', SourceCoverage),
            ('care_journey', CareJourney),
            ('care_requirement', CareRequirement),
            ('care_requirement_evidence', CareRequirementEvidence),
            ('trace_event', TraceEvent),
            ('reconciliation', Reconciliation),
            ('reconciliation_evidence', ReconciliationEvidence),
            ('care_alert', CareAlert),
            ('alert_action', AlertAction),
            ('metric_snapshot', MetricSnapshot),
        ]

        self.stdout.write('')
        self.stdout.write('Resumen de registros por tabla:')
        for table_name, model_cls in summary_models:
            self.stdout.write(f'  {table_name:24s}: {model_cls.objects.count()}')

        self.stdout.write(self.style.SUCCESS('Seeder maestro seed_all_dev completado.'))
