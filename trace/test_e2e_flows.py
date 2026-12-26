from datetime import UTC, datetime

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from events.models import OutboxEvent
from events.services import claim_pending_outbox_events, mark_outbox_published
from patients.models import Patient, Payer
from practitioners.models import Practitioner, Service
from regulatory.models import RegulatoryRelease, ValidationRule
from scheduling.models import Admission
from tenants.models import Branch
from terminology.models import CatalogItem


def _login(email: str, password: str) -> APIClient:
    client = APIClient()
    res = client.post(
        '/api/v1/auth/login/',
        {'email': email, 'password': password},
        format='json',
    )
    assert res.status_code == 200, res.data
    return client


@pytest.mark.django_db
class TestEndToEndMvpFlows:
    """Pruebas integradas end-to-end de los 3 flujos principales del MVP (F-01, F-02, F-03)."""

    def test_e2e_flows_f01_f02_f03_and_outbox_dispatch(self, settings, tmp_path):
        settings.DEBUG = True
        settings.MFA_ENABLED = False
        settings.PRIVATE_STORAGE_ROOT = str(tmp_path / 'e2e_storage')
        seed_pass = 'E2eSeedPass!2026'

        call_command('seed_all_dev', password=seed_pass)

        # Clientes con roles segregados reales
        c_recep = _login('recepcion@novohealth.local', seed_pass)
        c_med = _login('medico@novohealth.local', seed_pass)
        c_fact = _login('facturador@novohealth.local', seed_pass)
        c_gest = _login('gestor@novohealth.local', seed_pass)
        c_aud = _login('auditor@novohealth.local', seed_pass)

        sede_norte = Branch.objects.get(name='Sede Norte')
        dr_carlos = Practitioner.objects.get(id_type='CC', id_number='1000000101')
        srv_mg = Service.objects.get(branch=sede_norte, service_code='MG-01')
        eps_demo = Payer.objects.get(payer_code='EPS-DEMO-01')
        cie_i10 = CatalogItem.objects.filter(release__catalog_key='CIE10').first()
        cups_item = CatalogItem.objects.filter(release__catalog_key='CUPS').first()
        rips_rel = RegulatoryRelease.objects.get(
            standard=RegulatoryRelease.Standard.RIPS, status=RegulatoryRelease.Status.APPROVED
        )
        fhir_rel = RegulatoryRelease.objects.get(
            standard=RegulatoryRelease.Standard.FHIR, status=RegulatoryRelease.Status.APPROVED
        )
        trace_rule = ValidationRule.objects.get(rule_code='TRC_OBS_VS_BILLED')

        # =====================================================================
        # F-01: Paciente -> Cita -> Admisión -> Atención -> Cierre -> Adenda -> RDA
        # =====================================================================
        pat_res = c_recep.post(
            '/api/v1/patients/',
            {
                'given_names': 'Valeria',
                'family_names': 'Flujo E2E',
                'id_type': 'CC',
                'id_value': 'E2E-99001',
                'municipality_code': '08001',
            },
            format='json',
        )
        assert pat_res.status_code == 201
        pat_id = pat_res.data['id']

        # Crear bloque disponible y reservar cita
        blk = c_recep.post(
            '/api/v1/schedule-blocks/',
            {
                'practitioner': str(dr_carlos.id),
                'service': str(srv_mg.id),
                'starts_at': datetime(2026, 12, 30, 13, 0, tzinfo=UTC).isoformat(),
                'ends_at': datetime(2026, 12, 30, 17, 0, tzinfo=UTC).isoformat(),
                'kind': 'available',
            },
            format='json',
        )
        assert blk.status_code == 201

        appt = c_recep.post(
            '/api/v1/appointments/',
            {
                'patient': pat_id,
                'practitioner': str(dr_carlos.id),
                'service': str(srv_mg.id),
                'starts_at': datetime(2026, 12, 30, 14, 0, tzinfo=UTC).isoformat(),
                'ends_at': datetime(2026, 12, 30, 14, 30, tzinfo=UTC).isoformat(),
                'reason': 'Consulta E2E',
            },
            format='json',
        )
        assert appt.status_code == 201

        adm = c_recep.post(
            '/api/v1/admissions/',
            {
                'patient': pat_id,
                'appointment': appt.data['id'],
                'branch': str(sede_norte.id),
                'payer': str(eps_demo.id),
                'coverage_status': Admission.CoverageStatus.VERIFIED,
            },
            format='json',
        )
        assert adm.status_code == 201

        enc = c_med.post(
            '/api/v1/encounters/',
            {
                'patient': pat_id,
                'admission': adm.data['id'],
                'practitioner': str(dr_carlos.id),
                'service': str(srv_mg.id),
            },
            format='json',
        )
        assert enc.status_code == 201
        enc_id = enc.data['id']

        tmpl_id = c_med.get('/api/v1/clinical-templates/?status=approved').data['results'][0]['id']
        note = c_med.post(
            '/api/v1/clinical-notes/',
            {
                'encounter': enc_id,
                'template': tmpl_id,
                'author': str(dr_carlos.id),
                'note_type': 'anamnesis',
                'content': {
                    'motivo_consulta': 'Seguimiento E2E',
                    'enfermedad_actual': 'Evolución estable',
                    'plan': 'Orden de 12 sesiones de terapia',
                },
            },
            format='json',
        )
        assert note.status_code == 201

        dx = c_med.post(
            '/api/v1/diagnoses/',
            {
                'encounter': enc_id,
                'code': str(cie_i10.id),
                'diagnosis_role': 'primary',
                'diagnosis_type': 'confirmed_new',
                'author': str(dr_carlos.id),
            },
            format='json',
        )
        assert dx.status_code == 201

        closed = c_med.post(f'/api/v1/encounters/{enc_id}/close/', {'expected_version': 1}, format='json')
        assert closed.status_code == 200
        assert closed.data['snapshot']['version'] == 1

        amend = c_med.post(
            '/api/v1/clinical-amendments/',
            {
                'note': note.data['id'],
                'author': str(dr_carlos.id),
                'reason': 'Complemento E2E',
                'content': {'nota': 'Recomendaciones complementarias'},
            },
            format='json',
        )
        assert amend.status_code == 201
        assert amend.data['snapshot']['version'] == 2

        rda = c_aud.post(
            '/api/v1/rda-documents/',
            {
                'patient': pat_id,
                'encounter': enc_id,
                'release': str(fhir_rel.id),
                'kind': 'outpatient',
            },
            format='json',
        )
        assert rda.status_code == 201
        rda_val = c_aud.post(f"/api/v1/rda-documents/{rda.data['id']}/prevalidate/", {}, format='json')
        assert rda_val.status_code == 200
        assert rda_val.data['status'] == 'passed'

        # =====================================================================
        # F-02 & F-03: Orden (12) -> Prestación (5) -> Prefactura/FEV (8) -> RIPS -> Trace/Integrity
        # =====================================================================
        ord_res = c_med.post(
            '/api/v1/medical-orders/',
            {'encounter': enc_id, 'author': str(dr_carlos.id)},
            format='json',
        )
        assert ord_res.status_code == 201
        ord_item = c_med.post(
            '/api/v1/order-items/',
            {
                'order': ord_res.data['id'],
                'code': str(cups_item.id),
                'kind': 'service',
                'quantity': '12',
                'unit_code': 'SESION',
            },
            format='json',
        )
        assert ord_item.status_code == 201
        assert c_med.post(f"/api/v1/medical-orders/{ord_res.data['id']}/issue/", {}, format='json').status_code == 200

        source_int_id = c_med.get('/api/v1/source-systems/?source_type=internal').data['results'][0]['id']
        deliv = c_med.post(
            '/api/v1/service-deliveries/',
            {
                'encounter': enc_id,
                'patient': pat_id,
                'order_item': ord_item.data['id'],
                'code': str(cups_item.id),
                'quantity': '5',
                'unit_code': 'SESION',
                'source': source_int_id,
                'external_event_key': 'E2E-DELIV-5',
            },
            format='json',
        )
        assert deliv.status_code == 201

        contract_id = c_fact.get('/api/v1/contracts/').data['results'][0]['id']
        inv = c_fact.post(
            '/api/v1/invoices/',
            {'payer': str(eps_demo.id), 'contract': contract_id, 'currency': 'COP'},
            format='json',
        )
        assert inv.status_code == 201
        inv_item = c_fact.post(
            '/api/v1/invoice-items/',
            {
                'invoice': inv.data['id'],
                'code': str(cups_item.id),
                'quantity': '8',
                'unit_code': 'SESION',
                'unit_price': '50000.0000',
                'patient': pat_id,
            },
            format='json',
        )
        assert inv_item.status_code == 201
        issued_inv = c_fact.post(f"/api/v1/invoices/{inv.data['id']}/issue/", {}, format='json')
        assert issued_inv.status_code == 200

        rips = c_fact.post(
            '/api/v1/rips-documents/',
            {'invoice': inv.data['id'], 'release': str(rips_rel.id)},
            format='json',
        )
        assert rips.status_code == 201
        rips_val = c_fact.post(f"/api/v1/rips-documents/{rips.data['id']}/prevalidate/", {}, format='json')
        assert rips_val.status_code == 200
        assert rips_val.data['status'] == 'passed'

        # NOVO Trace & Integrity: cobertura desconocida -> insufficient; completa -> discrepancy + alerta
        jrn = c_gest.post(
            '/api/v1/care-journeys/',
            {'patient': pat_id, 'encounter': enc_id, 'title': 'Journey E2E 12/5/8'},
            format='json',
        )
        assert jrn.status_code == 201
        req = c_gest.post(
            '/api/v1/care-requirements/',
            {
                'journey': jrn.data['id'],
                'order_item': ord_item.data['id'],
                'expected_quantity': '12',
                'unit_code': 'SESION',
                'coverage_status': 'unknown',
            },
            format='json',
        )
        assert req.status_code == 201
        assert req.data['status'] == 'unknown'

        ev = c_gest.post(
            '/api/v1/care-requirement-evidences/',
            {
                'requirement': req.data['id'],
                'service_delivery': deliv.data['id'],
                'quantity': '5',
                'unit_code': 'SESION',
            },
            format='json',
        )
        assert ev.status_code == 201

        rec_unk = c_aud.post(
            '/api/v1/reconciliations/',
            {
                'requirement': req.data['id'],
                'invoice_item': inv_item.data['id'],
                'rule': str(trace_rule.id),
                'period_start': '2026-12-01',
                'period_end': '2026-12-31',
            },
            format='json',
        )
        assert rec_unk.status_code == 201
        assert rec_unk.data['reconciliation']['status'] == 'insufficient'

        cov_complete_id = c_aud.get('/api/v1/source-coverages/?coverage_status=complete').data['results'][0]['id']
        assert (
            c_gest.patch(
                f"/api/v1/care-requirements/{req.data['id']}/",
                {'coverage_status': 'complete'},
                format='json',
            ).status_code
            == 200
        )
        rec_diff = c_aud.post(
            '/api/v1/reconciliations/',
            {
                'requirement': req.data['id'],
                'invoice_item': inv_item.data['id'],
                'rule': str(trace_rule.id),
                'period_start': '2026-12-01',
                'period_end': '2026-12-31',
                'coverage': cov_complete_id,
                'supersedes': rec_unk.data['reconciliation']['id'],
            },
            format='json',
        )
        assert rec_diff.status_code == 201
        assert rec_diff.data['reconciliation']['status'] == 'discrepancy'
        alert_id = rec_diff.data['alert']['id']

        resolved = c_gest.post(
            f'/api/v1/care-alerts/{alert_id}/act/',
            {'action_type': 'resolve', 'reason': 'Diferencia de 3 sesiones documentada en revisión E2E.'},
            format='json',
        )
        assert resolved.status_code == 200
        assert resolved.data['alert']['status'] == 'resolved'

        # Verificar despacho durable del Outbox generado por todo el flujo
        claimed = claim_pending_outbox_events(batch_size=50)
        assert len(claimed) >= 4
        for event in claimed:
            mark_outbox_published(event)
        assert OutboxEvent.objects.filter(publish_status=OutboxEvent.PublishStatus.PUBLISHED).count() >= 4
        assert Patient.objects.filter(id=pat_id).exists()
