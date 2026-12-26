import hashlib
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from billing.models import Contract, InvoiceItem, InvoiceItemAllocation
from orders.models import Dispensation, ServiceDelivery
from regulatory.models import ValidationRule

from .models import (
    AlertAction,
    CareAlert,
    CareRequirement,
    CareRequirementEvidence,
    Reconciliation,
    ReconciliationEvidence,
    SourceCoverage,
)


class TraceRuleError(ValueError):
    """Violación de regla de trazabilidad o conciliación (HTTP 400)."""


class TraceConflictError(ValueError):
    """Exceso de evidencia o alerta duplicada (HTTP 409)."""


def _compute_alert_fingerprint(*, rule_code: str, requirement_id=None, reconciliation_id=None) -> str:
    raw = f'{rule_code}|{requirement_id or ""}|{reconciliation_id or ""}'
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def refresh_requirement_status(requirement: CareRequirement) -> CareRequirement:
    """DB-21: si cobertura no es complete, nunca concluir incumplimiento; dejar unknown."""
    if requirement.coverage_status in (
        CareRequirement.CoverageStatus.UNKNOWN,
        CareRequirement.CoverageStatus.PARTIAL,
    ):
        requirement.status = CareRequirement.Status.UNKNOWN
        requirement.status_reason = 'coverage_not_complete'
        requirement.save(update_fields=['status', 'status_reason', 'updated_at'])
        return requirement

    if requirement.coverage_status == CareRequirement.CoverageStatus.NOT_APPLICABLE:
        requirement.status = CareRequirement.Status.NOT_APPLICABLE
        requirement.status_reason = 'coverage_not_applicable'
        requirement.save(update_fields=['status', 'status_reason', 'updated_at'])
        return requirement

    verified_sum = (
        CareRequirementEvidence.objects.filter(
            tenant=requirement.tenant,
            requirement=requirement,
            status=CareRequirementEvidence.Status.VERIFIED,
        )
        .aggregate(s=Sum('quantity'))
        .get('s')
        or Decimal(0)
    )
    if verified_sum >= requirement.expected_quantity:
        requirement.status = CareRequirement.Status.COMPLETED
        requirement.status_reason = 'verified_quantity_reached'
    elif verified_sum > Decimal(0):
        requirement.status = CareRequirement.Status.PARTIAL
        requirement.status_reason = 'partial_verified_delivery'
    else:
        requirement.status = CareRequirement.Status.PENDING
        requirement.status_reason = 'no_verified_evidence_yet'

    requirement.save(update_fields=['status', 'status_reason', 'updated_at'])
    return requirement


@transaction.atomic
def attach_requirement_evidence(
    *,
    tenant,
    actor_membership,
    requirement: CareRequirement,
    quantity: Decimal,
    unit_code: str,
    service_delivery: ServiceDelivery | None = None,
    dispensation: Dispensation | None = None,
    reason: str | None = None,
    request=None,
) -> CareRequirementEvidence:
    """DB-20: valida XOR, paciente/unidad y que suma verificada no exceda la fuente."""
    locked_req = CareRequirement.objects.select_for_update().get(pk=requirement.pk)
    if (service_delivery is None) == (dispensation is None):
        raise TraceRuleError(
            'Debe vincular exactamente una fuente: service_delivery O dispensation (DB-20).'
        )

    if service_delivery is not None:
        locked_src = ServiceDelivery.objects.select_for_update().get(pk=service_delivery.pk)
        used = (
            CareRequirementEvidence.objects.filter(
                tenant=tenant,
                service_delivery=locked_src,
                status=CareRequirementEvidence.Status.VERIFIED,
            )
            .aggregate(s=Sum('quantity'))
            .get('s')
            or Decimal(0)
        )
        if used + quantity > locked_src.quantity:
            raise TraceConflictError(
                f'La cantidad verificada ({used + quantity}) excede la cantidad confirmada '
                f'de la prestación ({locked_src.quantity}) (DB-20).'
            )
    else:
        locked_src = Dispensation.objects.select_for_update().get(pk=dispensation.pk)
        used = (
            CareRequirementEvidence.objects.filter(
                tenant=tenant,
                dispensation=locked_src,
                status=CareRequirementEvidence.Status.VERIFIED,
            )
            .aggregate(s=Sum('quantity'))
            .get('s')
            or Decimal(0)
        )
        if used + quantity > locked_src.quantity:
            raise TraceConflictError(
                f'La cantidad verificada ({used + quantity}) excede la cantidad confirmada '
                f'de la dispensación ({locked_src.quantity}) (DB-20).'
            )

    ev = CareRequirementEvidence.objects.create(
        tenant=tenant,
        requirement=locked_req,
        service_delivery=service_delivery,
        dispensation=dispensation,
        quantity=quantity,
        unit_code=unit_code,
        status=CareRequirementEvidence.Status.VERIFIED,
        verified_by=actor_membership,
        verified_at=timezone.now(),
        reason=reason,
    )
    refresh_requirement_status(locked_req)

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='care_requirement_evidence.create',
        target_type='care_requirement_evidence',
        target_id=ev.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'requirement_id': str(locked_req.id), 'quantity': str(quantity)},
        request=request,
    )
    return ev


@transaction.atomic
def evaluate_reconciliation(
    *,
    tenant,
    actor_membership,
    rule: ValidationRule,
    period_start,
    period_end,
    requirement: CareRequirement | None = None,
    invoice_item: InvoiceItem | None = None,
    coverage: SourceCoverage | None = None,
    supersedes: Reconciliation | None = None,
    request=None,
) -> tuple[Reconciliation, CareAlert | None]:
    """DB-21/DB-22/DB-23: compara cantidades solo si cobertura completa, modalidad y unidad coinciden."""
    if requirement is None and invoice_item is None:
        raise TraceRuleError('Debe indicar al menos un requirement o un invoice_item.')

    observed_qty: Decimal | None = None
    billed_qty: Decimal | None = None
    unit_code: str | None = None
    expected_amount: Decimal | None = None
    billed_amount: Decimal | None = None
    req_evidences: list[CareRequirementEvidence] = []
    allocations: list[InvoiceItemAllocation] = []

    if requirement is not None:
        req_evidences = list(
            CareRequirementEvidence.objects.filter(
                tenant=tenant,
                requirement=requirement,
                status=CareRequirementEvidence.Status.VERIFIED,
            )
        )
        observed_qty = sum((e.quantity for e in req_evidences), Decimal(0))
        unit_code = requirement.unit_code

    if invoice_item is not None:
        allocations = list(
            InvoiceItemAllocation.objects.filter(tenant=tenant, invoice_item=invoice_item)
        )
        billed_qty = invoice_item.quantity
        billed_amount = invoice_item.net_amount
        unit_code = unit_code or invoice_item.unit_code

    # Determinar comparabilidad (DB-21 y DB-22)
    cov_complete = (
        coverage is not None
        and coverage.coverage_status == SourceCoverage.CoverageStatus.COMPLETE
        and (
            requirement is None
            or requirement.coverage_status == CareRequirement.CoverageStatus.COMPLETE
        )
    )
    modality_comparable = True
    if (
        invoice_item is not None
        and invoice_item.invoice.contract_id is not None
        and invoice_item.invoice.contract.modality not in (Contract.Modality.EVENT, Contract.Modality.PRIVATE)
    ):
        modality_comparable = False

    unit_comparable = (
        requirement is None
        or invoice_item is None
        or requirement.unit_code == invoice_item.unit_code
    )

    if not modality_comparable or not unit_comparable:
        rec_status = Reconciliation.Status.NOT_APPLICABLE
        reason_code = 'incomparable_modality_or_unit'
    elif not cov_complete:
        rec_status = Reconciliation.Status.INSUFFICIENT
        reason_code = 'coverage_partial_or_unknown'
    elif observed_qty is not None and billed_qty is not None:
        if invoice_item is not None:
            expected_amount = (observed_qty * invoice_item.unit_price).quantize(Decimal('0.01'))
        if observed_qty == billed_qty:
            rec_status = Reconciliation.Status.MATCH
            reason_code = 'quantities_match'
        else:
            rec_status = Reconciliation.Status.DISCREPANCY
            reason_code = 'observed_vs_billed_difference'
    else:
        rec_status = Reconciliation.Status.INSUFFICIENT
        reason_code = 'missing_comparison_side'

    rec = Reconciliation.objects.create(
        tenant=tenant,
        requirement=requirement,
        invoice_item=invoice_item,
        rule=rule,
        period_start=period_start,
        period_end=period_end,
        unit_code=unit_code,
        observed_quantity=observed_qty,
        billed_quantity=billed_qty,
        status=rec_status,
        evidence_refs={
            'reason_code': reason_code,
            'coverage_complete': cov_complete,
            'modality_comparable': modality_comparable,
            'unit_comparable': unit_comparable,
        },
        supersedes=supersedes,
        coverage=coverage,
        expected_amount=expected_amount,
        billed_amount=billed_amount,
    )

    for ev in req_evidences:
        ReconciliationEvidence.objects.create(
            tenant=tenant,
            reconciliation=rec,
            requirement_evidence=ev,
            evidence_role=ReconciliationEvidence.EvidenceRole.CLINICAL,
        )
    for alloc in allocations:
        ReconciliationEvidence.objects.create(
            tenant=tenant,
            reconciliation=rec,
            allocation=alloc,
            evidence_role=ReconciliationEvidence.EvidenceRole.FINANCIAL,
        )

    alert: CareAlert | None = None
    if rec_status == Reconciliation.Status.DISCREPANCY:
        fp = _compute_alert_fingerprint(
            rule_code=rule.rule_code,
            requirement_id=requirement.id if requirement else None,
            reconciliation_id=None if requirement else rec.id,
        )
        existing_open = CareAlert.objects.filter(
            tenant=tenant,
            fingerprint=fp,
            status__in=[
                CareAlert.Status.OPEN,
                CareAlert.Status.ASSIGNED,
                CareAlert.Status.INVESTIGATING,
            ],
        ).first()
        if existing_open is None:
            alert = CareAlert.objects.create(
                tenant=tenant,
                requirement=requirement,
                reconciliation=rec,
                rule=rule,
                fingerprint=fp,
                severity=rule.severity,
                reason=(
                    f'Diferencia para revisión (cobertura completa): documentado={observed_qty} '
                    f'vs facturado={billed_qty} {unit_code or ""}. No implica conclusión automática.'
                ),
                status=CareAlert.Status.OPEN,
            )
        else:
            alert = existing_open

    record_audit_event(
        tenant=tenant,
        actor=actor_membership,
        action='reconciliation.evaluate',
        target_type='reconciliation',
        target_id=rec.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'status': rec.status, 'reason_code': reason_code},
        request=request,
    )
    return rec, alert


@transaction.atomic
def act_on_care_alert(
    *,
    alert: CareAlert,
    actor_membership,
    action_type: str,
    reason: str,
    assigned_to=None,
    evidence=None,
    request=None,
) -> tuple[CareAlert, AlertAction]:
    """DB-23: toda transición/cierre de alerta exige responsable, acción y motivo trazado."""
    locked = CareAlert.objects.select_for_update().get(pk=alert.pk)
    cleaned_reason = (reason or '').strip()
    if not cleaned_reason:
        raise TraceRuleError('Toda acción sobre una alerta requiere motivo documentado (DB-23).')

    if action_type == AlertAction.ActionType.ASSIGN:
        if assigned_to is None:
            raise TraceRuleError('La acción assign requiere indicar el responsable (assigned_to).')
        locked.assigned_to = assigned_to
        locked.status = CareAlert.Status.ASSIGNED
    elif action_type == AlertAction.ActionType.INVESTIGATE:
        if locked.assigned_to_id is None:
            locked.assigned_to = actor_membership
        locked.status = CareAlert.Status.INVESTIGATING
    elif action_type == AlertAction.ActionType.ESCALATE:
        if assigned_to is not None:
            locked.assigned_to = assigned_to
        locked.status = CareAlert.Status.INVESTIGATING
    elif action_type == AlertAction.ActionType.RESOLVE:
        if locked.assigned_to_id is None:
            locked.assigned_to = actor_membership
        locked.status = CareAlert.Status.RESOLVED
    elif action_type == AlertAction.ActionType.DISMISS:
        if locked.assigned_to_id is None:
            locked.assigned_to = actor_membership
        locked.status = CareAlert.Status.DISMISSED
    else:
        raise TraceRuleError(f'Tipo de acción no soportado: {action_type}.')

    action_obj = AlertAction.objects.create(
        tenant=locked.tenant,
        alert=locked,
        actor=actor_membership,
        action_type=action_type,
        reason=cleaned_reason,
        evidence=evidence,
        occurred_at=timezone.now(),
    )
    locked.save()

    record_audit_event(
        tenant=locked.tenant,
        actor=actor_membership,
        action=f'care_alert.{action_type}',
        target_type='care_alert',
        target_id=locked.id,
        outcome=AuditEvent.Outcome.ALLOWED,
        metadata={'new_status': locked.status},
        request=request,
    )
    return locked, action_obj
