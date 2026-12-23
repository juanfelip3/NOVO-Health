import uuid
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import ProgrammingError, connection, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Membership, MembershipGrant, Role, User
from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import InboxEvent, OutboxEvent
from events.services import (
    claim_pending_outbox_events,
    consume_event_idempotently,
    dispatch_outbox_batch_sync,
    enqueue_outbox_event,
    mark_outbox_failed,
    register_event_consumer,
)
from tenants.models import Branch, Tenant
from tenants.rls import clear_rls_tenant, set_rls_tenant


@pytest.fixture(autouse=True)
def events_test_settings(settings):
    settings.MFA_ENABLED = False
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def two_tenants_events(db):
    tenant_a = Tenant.objects.create(legal_name='IPS Caribe', tax_id='900111222-1')
    tenant_b = Tenant.objects.create(legal_name='IPS Andina', tax_id='900333444-2')
    branch_a = Branch.objects.create(
        tenant=tenant_a, name='Sede Norte', reps_code='08001001', municipality_code='08001'
    )
    branch_b = Branch.objects.create(
        tenant=tenant_b, name='Sede Centro', reps_code='11001001', municipality_code='11001'
    )
    return {
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'branch_a': branch_a,
        'branch_b': branch_b,
    }


@pytest.mark.django_db
class TestOutboxAndInboxDurability:
    def test_idempotent_consumption_and_atomic_rollback_on_handler_failure(self, two_tenants_events):
        tenant_a = two_tenants_events['tenant_a']
        event = enqueue_outbox_event(
            tenant=tenant_a,
            event_type='DemoEventRecorded',
            aggregate_type='demo',
            aggregate_id=uuid.uuid4(),
            payload={'count': 1},
        )

        # 1. Si el handler falla, ni el efecto ni InboxEvent deben persistir
        def failing_handler(ev):
            Role.objects.create(
                tenant=ev.tenant,
                name='Rol No Debe Persistir',
                permissions=['core.branch.view'],
            )
            raise RuntimeError('Error transitorio simulado')

        with pytest.raises(RuntimeError):
            consume_event_idempotently(
                event=event,
                consumer_key='consumer.test',
                handler=failing_handler,
            )

        assert not Role.objects.filter(tenant=tenant_a, name='Rol No Debe Persistir').exists()
        assert not InboxEvent.objects.filter(event=event, consumer_key='consumer.test').exists()

        # 2. Al reintentar y tener éxito, ejecuta exactamente una vez
        executed = []

        def ok_handler(ev):
            executed.append(ev.id)

        first = consume_event_idempotently(
            event=event,
            consumer_key='consumer.test',
            handler=ok_handler,
        )
        second = consume_event_idempotently(
            event=event,
            consumer_key='consumer.test',
            handler=ok_handler,
        )
        other_consumer = consume_event_idempotently(
            event=event,
            consumer_key='consumer.other',
            handler=ok_handler,
        )

        assert first is True
        assert second is False
        assert other_consumer is True
        assert len(executed) == 2

    def test_claim_expired_lease_dead_letter_and_replay_api(self, two_tenants_events):
        tenant_a = two_tenants_events['tenant_a']
        tenant_b = two_tenants_events['tenant_b']

        event_a = enqueue_outbox_event(
            tenant=tenant_a,
            event_type='TestLeaseEvent',
            aggregate_type='demo',
            aggregate_id=uuid.uuid4(),
        )
        event_b = enqueue_outbox_event(
            tenant=tenant_b,
            event_type='TestLeaseEvent',
            aggregate_type='demo',
            aggregate_id=uuid.uuid4(),
        )

        # Reclamo inicial toma ambos eventos
        claimed = claim_pending_outbox_events(batch_size=10, lease_seconds=30)
        assert len(claimed) == 2
        assert all(ev.publish_status == OutboxEvent.PublishStatus.LEASED for ev in claimed)

        # Mientras lease siga vigente, no se vuelven a reclamar
        assert claim_pending_outbox_events(batch_size=10, lease_seconds=30) == []

        # Si el lease expira, se recuperan automáticamente
        future = timezone.now() + timedelta(seconds=60)
        reclaimed = claim_pending_outbox_events(batch_size=10, lease_seconds=30, now=future)
        assert len(reclaimed) == 2

        # Marcar fallo permanente (dead) en event_a
        event_a.refresh_from_db()
        mark_outbox_failed(event_a, error_message='Error simulado', max_attempts=2)
        event_a.refresh_from_db()
        assert event_a.publish_status == OutboxEvent.PublishStatus.DEAD

        # API: admin de Tenant A ve solo event_a, puede hacer replay y NO ve event_b
        admin_a = User.objects.create_user(email='admin_evt@ips.co', password='ClaveSegura!2026')
        role_a = Role.objects.create(
            tenant=tenant_a,
            name='Admin Eventos',
            permissions=['core.audit.view', 'core.tenant.manage'],
        )
        mem_a = Membership.objects.create(tenant=tenant_a, user=admin_a)
        MembershipGrant.objects.create(tenant=tenant_a, membership=mem_a, role=role_a)

        client = APIClient()
        client.post(
            '/api/v1/auth/login/',
            {'email': 'admin_evt@ips.co', 'password': 'ClaveSegura!2026'},
            format='json',
        )

        assert client.get(f'/api/v1/outbox-events/{event_b.id}/').status_code == 404

        replay_res = client.post(f'/api/v1/outbox-events/{event_a.id}/replay/')
        assert replay_res.status_code == 200
        assert replay_res.data['publish_status'] == OutboxEvent.PublishStatus.PENDING
        assert AuditEvent.objects.filter(
            tenant=tenant_a,
            action='outbox.replay',
            target_id=event_a.id,
        ).exists()

        # Dispatch procesa el evento reencolado
        received = []
        register_event_consumer('TestLeaseEvent', 'test.dispatcher', lambda ev: received.append(ev.id))
        stats = dispatch_outbox_batch_sync(batch_size=10)
        assert stats['published'] >= 1
        assert event_a.id in received

    def test_inbox_rejects_cross_tenant_event(self, two_tenants_events):
        event_a = enqueue_outbox_event(
            tenant=two_tenants_events['tenant_a'],
            event_type='CrossTenantCheck',
            aggregate_type='demo',
            aggregate_id=uuid.uuid4(),
        )
        with pytest.raises(ValidationError):
            InboxEvent.objects.create(
                tenant=two_tenants_events['tenant_b'],
                event=event_a,
                consumer_key='consumer.bad',
            )


@pytest.mark.django_db(transaction=True)
class TestPostgresRowLevelSecurity:
    def test_rls_enforces_fail_closed_and_tenant_isolation_for_runtime_role(
        self, two_tenants_events
    ):
        if connection.vendor != 'postgresql':
            pytest.skip('Prueba exclusiva de PostgreSQL con RLS.')

        with connection.cursor() as cur:
            cur.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'novo_health_app'"
            )
            role_row = cur.fetchone()
            if role_row is None:
                pytest.skip('Rol runtime novo_health_app no provisionado en esta instancia.')
            assert role_row == (False, False)

        tenant_a = two_tenants_events['tenant_a']
        tenant_b = two_tenants_events['tenant_b']
        branch_a = two_tenants_events['branch_a']
        branch_b = two_tenants_events['branch_b']

        audit_a = record_audit_event(
            tenant=tenant_a,
            action='rls.test',
            target_type='branch',
            target_id=branch_a.id,
        )
        record_audit_event(
            tenant=tenant_b,
            action='rls.test',
            target_type='branch',
            target_id=branch_b.id,
        )

        # 1. Fail-closed: sin app.current_tenant_id, el rol runtime no ve ninguna fila
        clear_rls_tenant(local=False)
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            cur.execute('SELECT count(*) FROM branch;')
            assert cur.fetchone()[0] == 0
            cur.execute('SELECT count(*) FROM audit_event;')
            assert cur.fetchone()[0] == 0

        # 2. Con contexto de Tenant A, solo ve Tenant A y no puede insertar en Tenant B
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            set_rls_tenant(tenant_a.id, local=True)

            cur.execute('SELECT id FROM branch;')
            visible_branches = {row[0] for row in cur.fetchall()}
            assert visible_branches == {branch_a.id}
            assert branch_b.id not in visible_branches

            cur.execute('SELECT id FROM audit_event WHERE id = %s;', [audit_a.id])
            assert cur.fetchone() is not None

            # Intentar insertar una sede en Tenant B con contexto de Tenant A debe fallar por RLS
            with pytest.raises(ProgrammingError), transaction.atomic():
                cur.execute(
                    'INSERT INTO branch (id, tenant_id, name, municipality_code, status, created_at, updated_at) '
                    'VALUES (%s, %s, %s, %s, %s, now(), now());',
                    [uuid.uuid4(), tenant_b.id, 'Sede Ilegal', '11001', 'active'],
                )

            # Intentar borrar auditoría debe fallar por privilegios/trigger
            with pytest.raises(ProgrammingError), transaction.atomic():
                cur.execute('DELETE FROM audit_event WHERE id = %s;', [audit_a.id])

        # 3. Al terminar la transacción, SET LOCAL expiró -> vuelve a fail-closed en la misma conexión
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('SET LOCAL ROLE novo_health_app;')
            cur.execute('SELECT count(*) FROM branch;')
            assert cur.fetchone()[0] == 0
