from datetime import date

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Membership
from practitioners.models import Practitioner, PractitionerService, Service
from tenants.models import Branch, Tenant


class Command(BaseCommand):
    help = 'Crea profesionales, servicios y asignaciones sintéticas en IPS Caribe Demo.'

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                'seed_dev_practitioners solo puede ejecutarse en desarrollo (DEBUG=True).'
            )

        tenant = Tenant.objects.filter(tax_id='900000001-1').first()
        if tenant is None:
            raise CommandError(
                'Ejecute primero seed_dev_users para crear IPS Caribe Demo.'
            )

        sede_norte = Branch.objects.get(tenant=tenant, name='Sede Norte')
        sede_sur = Branch.objects.get(tenant=tenant, name='Sede Sur')

        srv_mg_norte, _ = Service.objects.get_or_create(
            tenant=tenant,
            branch=sede_norte,
            service_code='MG-01',
            defaults={
                'name': 'Consulta Externa Medicina General',
                'reps_service_ref': '328-NORTE',
                'modality_code': 'intramural',
                'active': True,
            },
        )
        srv_fisio_norte, _ = Service.objects.get_or_create(
            tenant=tenant,
            branch=sede_norte,
            service_code='FT-01',
            defaults={
                'name': 'Terapia Física Ambulatoria',
                'reps_service_ref': '739-NORTE',
                'modality_code': 'intramural',
                'active': True,
            },
        )
        srv_mg_sur, _ = Service.objects.get_or_create(
            tenant=tenant,
            branch=sede_sur,
            service_code='MG-01',
            defaults={
                'name': 'Consulta Externa Medicina General',
                'reps_service_ref': '328-SUR',
                'modality_code': 'intramural',
                'active': True,
            },
        )

        medico_membership = Membership.objects.filter(
            tenant=tenant, user__email='medico@novohealth.local'
        ).first()

        dr_carlos, _ = Practitioner.objects.get_or_create(
            tenant=tenant,
            id_type='CC',
            id_number='1000000101',
            defaults={
                'membership': medico_membership,
                'display_name': 'Dr. Carlos Medicina General',
                'registration_ref': 'RETHUS-DEMO-001',
                'specialty_code': 'MED-GEN',
                'status': Practitioner.Status.ACTIVE,
            },
        )
        ft_elena, _ = Practitioner.objects.get_or_create(
            tenant=tenant,
            id_type='CC',
            id_number='1000000102',
            defaults={
                'display_name': 'Elena Fisioterapia Demo',
                'registration_ref': 'RETHUS-DEMO-002',
                'specialty_code': 'FISIOT',
                'status': Practitioner.Status.ACTIVE,
            },
        )

        for pract, srv in (
            (dr_carlos, srv_mg_norte),
            (dr_carlos, srv_mg_sur),
            (ft_elena, srv_fisio_norte),
        ):
            if not PractitionerService.objects.filter(
                tenant=tenant, practitioner=pract, service=srv
            ).exists():
                PractitionerService.objects.create(
                    tenant=tenant,
                    practitioner=pract,
                    service=srv,
                    valid_from=date(2026, 1, 1),
                )

        self.stdout.write(
            self.style.SUCCESS(
                f'Profesionales y servicios demo listos en "{tenant.legal_name}".'
            )
        )
