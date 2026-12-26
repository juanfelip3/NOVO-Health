from datetime import date

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from patients.models import Affiliation, Patient, PatientIdentifier, Payer
from tenants.models import Tenant

DEMO_PATIENTS = [
    {
        'given_names': 'María',
        'family_names': 'Demo Caribe',
        'birth_date': date(1988, 5, 14),
        'sex_code': 'F',
        'municipality_code': '08001',
        'id_type': 'CC',
        'id_value': 'DEMO001',
        'regime_code': 'contributivo',
    },
    {
        'given_names': 'Juan',
        'family_names': 'Demo Atlántico',
        'birth_date': date(1975, 11, 3),
        'sex_code': 'M',
        'municipality_code': '08758',
        'id_type': 'CC',
        'id_value': 'DEMO002',
        'regime_code': 'subsidiado',
    },
    {
        'given_names': 'Lucía',
        'family_names': 'Demo Particular',
        'birth_date': date(1996, 2, 22),
        'sex_code': 'F',
        'municipality_code': '08001',
        'id_type': 'CC',
        'id_value': 'DEMO003',
        'regime_code': 'particular',
    },
]


class Command(BaseCommand):
    help = 'Crea pagadores y pacientes sintéticos de demostración en IPS Caribe Demo.'

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('seed_dev_patients solo puede ejecutarse en desarrollo (DEBUG=True).')

        tenant = Tenant.objects.filter(tax_id='900000001-1').first()
        if tenant is None:
            raise CommandError('Ejecute primero seed_dev_users para crear IPS Caribe Demo.')

        eps_demo, _ = Payer.objects.get_or_create(
            tenant=tenant,
            payer_code='EPS-DEMO-01',
            defaults={'name': 'EPS Caribe Demo', 'tax_id': '900888001-1', 'active': True},
        )
        particular, _ = Payer.objects.get_or_create(
            tenant=tenant,
            payer_code='PARTICULAR',
            defaults={'name': 'Atención Particular', 'tax_id': None, 'active': True},
        )

        for spec in DEMO_PATIENTS:
            existing_id = PatientIdentifier.objects.filter(
                tenant=tenant,
                id_type=spec['id_type'],
                issuer='CO',
                id_value=spec['id_value'],
                valid_to__isnull=True,
            ).first()
            if existing_id is not None:
                continue

            patient = Patient.objects.create(
                tenant=tenant,
                given_names=spec['given_names'],
                family_names=spec['family_names'],
                birth_date=spec['birth_date'],
                sex_code=spec['sex_code'],
                municipality_code=spec['municipality_code'],
                status=Patient.Status.ACTIVE,
            )
            PatientIdentifier.objects.create(
                tenant=tenant,
                patient=patient,
                id_type=spec['id_type'],
                id_value=spec['id_value'],
                issuer='CO',
                verification_status=PatientIdentifier.VerificationStatus.VERIFIED,
            )
            Affiliation.objects.create(
                tenant=tenant,
                patient=patient,
                payer=particular if spec['regime_code'] == 'particular' else eps_demo,
                regime_code=spec['regime_code'],
                valid_from=date(2026, 1, 1),
                source='seed_dev_sintetico',
                verification_status=Affiliation.VerificationStatus.DECLARED,
            )
            self.stdout.write(f"  OK: {patient.full_name} ({spec['id_type']} {spec['id_value']})")

        self.stdout.write(
            self.style.SUCCESS(f'Pacientes sintéticos listos en "{tenant.legal_name}".')
        )
