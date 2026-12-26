from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.services import enqueue_outbox_event
from orders.models import Dispensation, ServiceDelivery

from .models import (
    BillingAdjustment,
    Contract,
    Invoice,
    InvoiceItem,
    InvoiceItemAllocation,
    InvoiceParty,
    Payment,
    PaymentAllocation,
    Receivable,
)


class BillingRuleError(ValueError):
    """Violación de regla de facturación o cartera (HTTP 400)."""


class BillingConflictError(ValueError):
    """Exceso de cantidad, pago o estado incompatible (HTTP 409)."""


def recalculate_invoice_total(invoice: Invoice) -> Decimal:
    total = (
        InvoiceItem.objects.filter(tenant=invoice.tenant, invoice=invoice)
        .aggregate(s=Sum('net_amount'))
        .get('s')
        or Decimal('0.00')
    )
    Invoice.objects.filter(pk=invoice.pk).update(total_amount=total)
    invoice.total_amount = total
    return total


def compute_receivable_balance(receivable: Receivable) -> Decimal:
    credits = (
        BillingAdjustment.objects.filter(
            tenant=receivable.tenant,
            invoice=receivable.invoice,
            adjustment_type=BillingAdjustment.AdjustmentType.CREDIT,
            status=BillingAdjustment.Status.VALIDATED,
        )
        .aggregate(s=Sum('amount'))
        .get('s')
        or Decimal('0.00')
    )
    debits = (
        BillingAdjustment.objects.filter(
            tenant=receivable.tenant,
            invoice=receivable.invoice,
            adjustment_type=BillingAdjustment.AdjustmentType.DEBIT,
            status=BillingAdjustment.Status.VALIDATED,
        )
        .aggregate(s=Sum('amount'))
        .get('s')
        or Decimal('0.00')
    )
    paid = (
        PaymentAllocation.objects.filter(
            tenant=receivable.tenant,
            receivable=receivable,
            payment__status=Payment.Status.CONFIRMED,
        )
        .aggregate(s=Sum('amount'))
        .get('s')
        or Decimal('0.00')
    )
    return (receivable.initial_amount + debits - credits - paid).quantize(Decimal('0.01'))


def sync_receivable_status(receivable: Receivable) -> Decimal:
    balance = compute_receivable_balance(receivable)
    if balance <= Decimal('0.00'):
        new_status = Receivable.Status.PAID
    elif balance < receivable.initial_amount:
        new_status = Receivable.Status.PARTIAL
    else:
        new_status = Receivable.Status.OPEN
    if receivable.status != new_status:
        receivable.status = new_status
        receivable.save(update_fields=['status', 'updated_at'])
    return balance


@transaction.atomic
def allocate_source_to_invoice_item(
    *,
    tenant,
    invoice_item: InvoiceItem,
    allocated_quantity: Decimal,
    unit_code: str,
    allocated_amount: Decimal,
    service_delivery: ServiceDelivery | None = None,
    dispensation: Dispensation | None = None,
) -> InvoiceItemAllocation:
    """DB-14 & DB-15: bloquea padre en orden determinístico y evita exceder cantidad confirmada."""
    locked_item = InvoiceItem.objects.select_for_update().select_related('invoice').get(
        pk=invoice_item.pk
    )
    if locked_item.invoice.is_locked:
        raise BillingRuleError('No pueden agregarse asignaciones a una factura emitida (DB-13).')

    is_event_modality = (
        locked_item.invoice.contract_id is None
        or locked_item.invoice.contract.modality in (Contract.Modality.EVENT, Contract.Modality.PRIVATE)
    )

    if service_delivery is not None and dispensation is not None:
        raise BillingRuleError(
            'Cada asignación debe referenciar exactamente una fuente: prestación O dispensación (DB-14).'
        )
    if service_delivery is None and dispensation is None:
        raise BillingRuleError('Debe indicar service_delivery o dispensation (DB-14).')

    if service_delivery is not None:
        locked_source = ServiceDelivery.objects.select_for_update().get(pk=service_delivery.pk)
        if locked_source.status != ServiceDelivery.Status.CONFIRMED or locked_source.reverses_id is not None:
            raise BillingRuleError('Solo pueden asignarse prestaciones confirmadas no reversadas.')
        already_allocated = (
            InvoiceItemAllocation.objects.filter(
                tenant=tenant,
                service_delivery=locked_source,
            )
            .exclude(invoice_item__invoice__status=Invoice.Status.REJECTED)
            .aggregate(s=Sum('allocated_quantity'))
            .get('s')
            or Decimal(0)
        )
        if is_event_modality and already_allocated + allocated_quantity > locked_source.quantity:
            raise BillingConflictError(
                f'La asignación ({already_allocated + allocated_quantity}) excede la cantidad '
                f'confirmada de la prestación ({locked_source.quantity}) (DB-15).'
            )
    else:
        locked_source = Dispensation.objects.select_for_update().get(pk=dispensation.pk)
        if locked_source.status != Dispensation.Status.CONFIRMED or locked_source.reverses_id is not None:
            raise BillingRuleError('Solo pueden asignarse dispensaciones confirmadas no reversadas.')
        already_allocated = (
            InvoiceItemAllocation.objects.filter(
                tenant=tenant,
                dispensation=locked_source,
            )
            .exclude(invoice_item__invoice__status=Invoice.Status.REJECTED)
            .aggregate(s=Sum('allocated_quantity'))
            .get('s')
            or Decimal(0)
        )
        if is_event_modality and already_allocated + allocated_quantity > locked_source.quantity:
            raise BillingConflictError(
                f'La asignación ({already_allocated + allocated_quantity}) excede la cantidad '
                f'confirmada de la dispensación ({locked_source.quantity}) (DB-15).'
            )

    return InvoiceItemAllocation.objects.create(
        tenant=tenant,
        invoice_item=locked_item,
        service_delivery=service_delivery,
        dispensation=dispensation,
        allocated_quantity=allocated_quantity,
        unit_code=unit_code,
        allocated_amount=allocated_amount,
    )


@transaction.atomic
def issue_invoice(
    *,
    invoice: Invoice,
    actor_membership,
    buyer_snapshot: dict | None = None,
    due_days: int = 30,
    request=None,
) -> tuple[Invoice, Receivable]:
    """DB-13: congela emisor/comprador, reconcilia total, asigna consecutivo interno sin fabricar CUFE."""
    locked = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if locked.status != Invoice.Status.DRAFT:
        raise BillingConflictError('Solo pueden emitirse facturas en estado draft (DB-13).')

    if not locked.items.exists():
        raise BillingRuleError('La factura debe tener al menos un concepto facturable antes de emitir.')

    total = recalculate_invoice_total(locked)
    if total <= Decimal('0.00'):
        raise BillingRuleError('El total liquidado de la factura debe ser mayor a cero.')

    # Snapshot de emisor (Tenant)
    InvoiceParty.objects.get_or_create(
        tenant=locked.tenant,
        invoice=locked,
        party_role=InvoiceParty.PartyRole.ISSUER,
        defaults={
            'id_type': 'NIT',
            'id_value': locked.tenant.tax_id,
            'legal_name': locked.tenant.legal_name,
            'address_snapshot': {'timezone': locked.tenant.timezone},
        },
    )

    # Snapshot de comprador/adquirente (nunca inferir silenciosamente del paciente sin datos)
    has_buyer = InvoiceParty.objects.filter(
        tenant=locked.tenant, invoice=locked, party_role=InvoiceParty.PartyRole.BUYER
    ).exists()
    if not has_buyer:
        if buyer_snapshot:
            InvoiceParty.objects.create(
                tenant=locked.tenant,
                invoice=locked,
                party_role=InvoiceParty.PartyRole.BUYER,
                id_type=buyer_snapshot['id_type'],
                id_value=buyer_snapshot['id_value'],
                legal_name=buyer_snapshot['legal_name'],
                address_snapshot=buyer_snapshot.get('address_snapshot'),
                payer=locked.payer,
            )
        elif locked.payer is not None:
            InvoiceParty.objects.create(
                tenant=locked.tenant,
                invoice=locked,
                party_role=InvoiceParty.PartyRole.BUYER,
                id_type='NIT' if locked.payer.tax_id else 'PAYER_CODE',
                id_value=locked.payer.tax_id or locked.payer.payer_code,
                legal_name=locked.payer.name,
                payer=locked.payer,
            )
        elif locked.buyer_snapshot_required:
            raise BillingRuleError(
                'Debe indicar pagador o buyer_snapshot explícito antes de emitir la factura (DB-13).'
            )

    now = timezone.now()
    seq = Invoice.objects.filter(tenant=locked.tenant, invoice_number__isnull=False).count() + 1
    locked.invoice_number = locked.invoice_number or f'FEV-{seq:06d}'
    locked.issue_date = locked.issue_date or now.date()
    locked.issued_at = now
    # Sin CUFE oficial fabricado: queda en estado issuing hasta validación/respuesta oficial DIAN
    locked.status = Invoice.Status.ISSUING
    locked.save()

    receivable, _ = Receivable.objects.get_or_create(
        tenant=locked.tenant,
        invoice=locked,
        defaults={
            'initial_amount': total,
            'due_date': locked.issue_date + timedelta(days=due_days),
            'status': Receivable.Status.OPEN,
        },
    )

    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action='invoice.issue',
        target_type='invoice',
        target_id=locked.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'invoice_number': locked.invoice_number,
            'total_amount': str(total),
            'status': locked.status,
        },
        request=request,
    )
    enqueue_outbox_event(
        tenant=locked.tenant,
        event_type='billing.invoice.issued',
        aggregate_type='invoice',
        aggregate_id=locked.id,
        payload={
            'invoice_id': str(locked.id),
            'invoice_number': locked.invoice_number,
            'total_amount': str(total),
        },
    )
    return locked, receivable


@transaction.atomic
def validate_billing_adjustment(
    *,
    adjustment: BillingAdjustment,
    actor_membership,
    request=None,
) -> BillingAdjustment:
    locked = BillingAdjustment.objects.select_for_update().select_related('invoice').get(
        pk=adjustment.pk
    )
    if locked.status != BillingAdjustment.Status.DRAFT:
        raise BillingConflictError('Solo pueden emitirse ajustes en estado draft.')

    items_sum = (
        locked.items.aggregate(s=Sum('amount')).get('s')
        if locked.items.exists()
        else locked.amount
    ) or Decimal('0.00')
    if items_sum <= Decimal('0.00'):
        raise BillingRuleError('El ajuste debe tener un monto positivo mayor a cero (DB-16).')

    locked.amount = items_sum
    locked.status = BillingAdjustment.Status.VALIDATED
    locked.issued_at = timezone.now()
    locked.save()

    receivable = Receivable.objects.select_for_update().filter(
        tenant=locked.tenant, invoice=locked.invoice
    ).first()
    if receivable is not None:
        sync_receivable_status(receivable)

    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action='billing_adjustment.validate',
        target_type='billing_adjustment',
        target_id=locked.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'invoice_id': str(locked.invoice_id),
            'adjustment_type': locked.adjustment_type,
            'amount': str(locked.amount),
        },
        request=request,
    )
    return locked


@transaction.atomic
def allocate_payment_to_receivable(
    *,
    tenant,
    actor_membership,
    payment: Payment,
    receivable: Receivable,
    amount: Decimal,
    request=None,
) -> PaymentAllocation:
    """DB-24: bloquea pago y cuenta por cobrar evitando exceder el monto disponible del pago."""
    locked_payment = Payment.objects.select_for_update().get(pk=payment.pk)
    locked_receivable = Receivable.objects.select_for_update().get(pk=receivable.pk)

    if locked_payment.status != Payment.Status.CONFIRMED:
        raise BillingRuleError('Solo pueden imputarse pagos en estado confirmed (DB-24).')
    if amount <= Decimal('0.00'):
        raise BillingRuleError('El monto imputado debe ser positivo (DB-24).')

    allocated_so_far = (
        PaymentAllocation.objects.filter(tenant=tenant, payment=locked_payment)
        .aggregate(s=Sum('amount'))
        .get('s')
        or Decimal('0.00')
    )
    if allocated_so_far + amount > locked_payment.amount:
        raise BillingConflictError(
            f'La imputación acumulada ({allocated_so_far + amount}) excede el monto '
            f'disponible del pago ({locked_payment.amount}) (DB-24).'
        )

    allocation = PaymentAllocation.objects.create(
        tenant=tenant,
        payment=locked_payment,
        receivable=locked_receivable,
        amount=amount,
    )
    sync_receivable_status(locked_receivable)

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='payment_allocation.create',
        target_type='payment_allocation',
        target_id=allocation.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={
            'payment_id': str(locked_payment.id),
            'receivable_id': str(locked_receivable.id),
            'amount': str(amount),
        },
        request=request,
    )
    return allocation
