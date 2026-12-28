import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Membership, MembershipGrant, Role, User
from tenants.models import Branch, Tenant

ROLE_SPECS: list[dict] = [
    {
        'name': 'Administrador IPS',
        'email': 'admin@novohealth.local',
        'full_name': 'Ana Administrador IPS',
        'branch_name': None,
        'permissions': [
            'core.tenant.view',
            'core.tenant.manage',
            'core.branch.view',
            'core.branch.manage',
            'core.role.view',
            'core.role.manage',
            'core.membership.view',
            'core.membership.manage',
            'core.grant.view',
            'core.grant.manage',
            'core.document.view',
            'core.document.manage',
            'core.catalog.view',
            'core.catalog.manage',
            'core.practitioner.view',
            'core.practitioner.manage',
        ],
    },
    {
        'name': 'Médico',
        'email': 'medico@novohealth.local',
        'full_name': 'Dr. Carlos Medicina General',
        'branch_name': 'Sede Norte',
        'permissions': [
            'core.catalog.view',
            'core.practitioner.view',
            'patients.view',
            'patients.record.view',
            'scheduling.view',
            'clinical.encounter.view',
            'clinical.encounter.manage',
            'clinical.order.manage',
            'clinical.delivery.manage',
            'core.document.view',
        ],
    },
    {
        'name': 'Recepción',
        'email': 'recepcion@novohealth.local',
        'full_name': 'Laura Recepción',
        'branch_name': 'Sede Norte',
        'permissions': [
            'core.catalog.view',
            'core.practitioner.view',
            'patients.view',
            'patients.manage',
            'scheduling.view',
            'scheduling.manage',
            'admissions.manage',
        ],
    },
    {
        'name': 'Facturador RIPS',
        'email': 'facturador@novohealth.local',
        'full_name': 'Mateo Facturación RIPS',
        'branch_name': None,
        'permissions': [
            'core.catalog.view',
            'patients.view',
            'billing.view',
            'billing.manage',
            'rips.manage',
            'core.document.view',
            'core.document.manage',
        ],
    },
    {
        'name': 'Gestor de Casos',
        'email': 'gestor@novohealth.local',
        'full_name': 'Sofía Gestora Trace',
        'branch_name': None,
        'permissions': [
            'patients.view',
            'pharmacy.dispensation.manage',
            'clinical.delivery.manage',
            'trace.view',
            'trace.alert.manage',
            'core.document.view',
            'core.document.manage',
        ],
    },
    {
        'name': 'Auditor / Director IPS',
        'email': 'auditor@novohealth.local',
        'full_name': 'Jorge Auditoría y Dirección',
        'branch_name': None,
        'permissions': [
            'core.branch.view',
            'core.role.view',
            'core.membership.view',
            'core.grant.view',
            'core.audit.view',
            'billing.view',
            'trace.view',
            'integrity.view',
            'integrity.manage',
            'analytics.view',
            'interoperability.manage',
        ],
    },
]


class Command(BaseCommand):
    help = 'Crea institución demo, sedes, roles y usuarios sintéticos para desarrollo local.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--password',
            default=None,
            help='Contraseña de desarrollo para los usuarios creados (o variable DEV_SEED_PASSWORD).',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                'seed_dev_users solo puede ejecutarse en desarrollo (DEBUG=True).'
            )

        password = options['password'] or os.environ.get('DEV_SEED_PASSWORD')
        if not password:
            raise CommandError(
                'Debe especificar --password o definir la variable DEV_SEED_PASSWORD.'
            )

        tenant, _ = Tenant.objects.get_or_create(
            tax_id='900000001-1',
            defaults={
                'legal_name': 'IPS Caribe Demo',
                'status': Tenant.Status.ACTIVE,
                'timezone': 'America/Bogota',
            },
        )

        branches_by_name: dict[str, Branch] = {}
        for branch_data in (
            {
                'name': 'Sede Norte',
                'reps_code': '080010001',
                'municipality_code': '08001',
            },
            {
                'name': 'Sede Sur',
                'reps_code': '080010002',
                'municipality_code': '08001',
            },
        ):
            branch, _ = Branch.objects.get_or_create(
                tenant=tenant,
                reps_code=branch_data['reps_code'],
                defaults={
                    'name': branch_data['name'],
                    'municipality_code': branch_data['municipality_code'],
                    'status': Branch.Status.ACTIVE,
                },
            )
            branches_by_name[branch.name] = branch

        for spec in ROLE_SPECS:
            role, created_role = Role.objects.get_or_create(
                tenant=tenant,
                name=spec['name'],
                defaults={
                    'permissions': spec['permissions'],
                    'active': True,
                },
            )
            if not created_role:
                role.permissions = spec['permissions']
                role.active = True
                role.save()

            user, created_user = User.objects.get_or_create(
                email=spec['email'],
                defaults={
                    'full_name': spec['full_name'],
                    'is_active': True,
                },
            )
            if created_user:
                user.set_password(password)
                user.save(update_fields=['password', 'updated_at'])

            membership, _ = Membership.objects.get_or_create(
                tenant=tenant,
                user=user,
                defaults={'status': Membership.Status.ACTIVE},
            )

            branch = branches_by_name[spec['branch_name']] if spec['branch_name'] else None
            existing_grant = MembershipGrant.objects.filter(
                tenant=tenant,
                membership=membership,
                role=role,
                branch=branch,
                revoked_at__isnull=True,
            ).first()
            if existing_grant is None:
                MembershipGrant.objects.create(
                    tenant=tenant,
                    membership=membership,
                    role=role,
                    branch=branch,
                )

            scope_label = branch.name if branch else 'Institucional'
            self.stdout.write(f'  OK: {user.email} -> {role.name} ({scope_label})')

        operator, created_op = User.objects.get_or_create(
            email='operador@novohealth.local',
            defaults={
                'full_name': 'Operador Técnico NOVO',
                'is_active': True,
                'is_staff': True,
                'is_superuser': True,
            },
        )
        if created_op:
            operator.set_password(password)
            operator.save(update_fields=['password', 'updated_at'])
        self.stdout.write(f'  OK: {operator.email} -> Superusuario técnico (sin acceso clínico)')

        self.stdout.write(
            self.style.SUCCESS(
                f'Datos sintéticos de desarrollo listos en "{tenant.legal_name}".'
            )
        )
