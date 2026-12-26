from django.core.exceptions import PermissionDenied
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import HasTenantPermission
from accounts.serializers import DetailResponseSerializer

from .models import (
    BillingAdjustment,
    BillingAdjustmentItem,
    Claim,
    ClaimResponse,
    Contract,
    Filing,
    Invoice,
    InvoiceItem,
    InvoiceItemAllocation,
    Payment,
    PaymentAllocation,
    Receivable,
    Tariff,
)
from .serializers import (
    BillingAdjustmentItemSerializer,
    BillingAdjustmentSerializer,
    ClaimResponseSerializer,
    ClaimSerializer,
    ContractSerializer,
    FilingSerializer,
    InvoiceItemAllocationSerializer,
    InvoiceItemSerializer,
    InvoiceSerializer,
    IssueInvoiceResponseSerializer,
    IssueInvoiceSerializer,
    PaymentAllocationSerializer,
    PaymentSerializer,
    ReceivableSerializer,
    TariffSerializer,
)
from .services import (
    BillingConflictError,
    BillingRuleError,
    allocate_payment_to_receivable,
    allocate_source_to_invoice_item,
    issue_invoice,
    recalculate_invoice_total,
    validate_billing_adjustment,
)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar contratos y acuerdos tarifarios'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar contrato'),
    create=extend_schema(tags=['Billing'], summary='Crear contrato o acuerdo particular'),
    partial_update=extend_schema(tags=['Billing'], summary='Actualizar contrato'),
)
class ContractViewSet(viewsets.ModelViewSet):
    serializer_class = ContractSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('payer', 'modality', 'status')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'partial_update': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Contract.objects.none()
        return Contract.objects.select_related('payer').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar tarifas contractuales versionadas'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar tarifa'),
    create=extend_schema(tags=['Billing'], summary='Crear tarifa sin solapamiento (DB-12)'),
    partial_update=extend_schema(tags=['Billing'], summary='Actualizar tarifa'),
)
class TariffViewSet(viewsets.ModelViewSet):
    serializer_class = TariffSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('contract', 'code')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'partial_update': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Tariff.objects.none()
        return Tariff.objects.select_related('contract', 'code').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar prefacturas y facturas'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar detalle de factura'),
    create=extend_schema(tags=['Billing'], summary='Crear prefactura en borrador'),
    partial_update=extend_schema(tags=['Billing'], summary='Editar prefactura (bloqueada tras emisión)'),
)
class InvoiceViewSet(viewsets.ModelViewSet):
    serializer_class = InvoiceSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('payer', 'contract', 'status')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'partial_update': ('billing.manage',),
        'issue': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Invoice.objects.none()
        return (
            Invoice.objects.select_related('payer', 'contract')
            .prefetch_related('items__code', 'items__patient', 'parties')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)

    @extend_schema(
        tags=['Billing'],
        summary='Emitir factura: congela partes, reconcilia total y crea cuenta por cobrar (DB-13)',
        request=IssueInvoiceSerializer,
        responses={
            200: IssueInvoiceResponseSerializer,
            400: DetailResponseSerializer,
            409: DetailResponseSerializer,
        },
    )
    @action(detail=True, methods=['post'], url_path='issue')
    def issue(self, request, pk=None):
        invoice = self.get_object()
        serializer = IssueInvoiceSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            issued, receivable = issue_invoice(
                invoice=invoice,
                actor_membership=request.tenant_context.membership,
                buyer_snapshot=serializer.validated_data.get('buyer_snapshot'),
                due_days=serializer.validated_data.get('due_days', 30),
                request=request,
            )
        except BillingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except BillingRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'invoice': InvoiceSerializer(issued, context={'request': request}).data,
                'receivable': ReceivableSerializer(receivable, context={'request': request}).data,
            },
            status=status.HTTP_200_OK,
        )


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar conceptos de factura'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar concepto de factura'),
    create=extend_schema(tags=['Billing'], summary='Agregar concepto a prefactura'),
    partial_update=extend_schema(tags=['Billing'], summary='Editar concepto en prefactura'),
    destroy=extend_schema(tags=['Billing'], summary='Eliminar concepto en prefactura'),
)
class InvoiceItemViewSet(viewsets.ModelViewSet):
    serializer_class = InvoiceItemSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']
    filterset_fields = ('invoice', 'patient')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'partial_update': ('billing.manage',),
        'destroy': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return InvoiceItem.objects.none()
        return InvoiceItem.objects.select_related('code', 'patient', 'invoice').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        item = serializer.save(tenant=self.request.tenant_context.tenant)
        recalculate_invoice_total(item.invoice)

    def perform_update(self, serializer):
        item = serializer.save()
        recalculate_invoice_total(item.invoice)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        invoice = instance.invoice
        try:
            instance.delete()
        except PermissionDenied as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        recalculate_invoice_total(invoice)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar asignaciones concepto -> prestación/dispensación'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar asignación de concepto'),
    create=extend_schema(
        tags=['Billing'],
        summary='Asignar prestación o dispensación a concepto con control de sumas (DB-14/DB-15)',
        responses={201: InvoiceItemAllocationSerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    ),
)
class InvoiceItemAllocationViewSet(viewsets.ModelViewSet):
    serializer_class = InvoiceItemAllocationSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('invoice_item', 'service_delivery', 'dispensation')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return InvoiceItemAllocation.objects.none()
        return InvoiceItemAllocation.objects.filter(tenant=self.request.tenant_context.tenant)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            alloc = allocate_source_to_invoice_item(
                tenant=request.tenant_context.tenant,
                invoice_item=d['invoice_item'],
                allocated_quantity=d['allocated_quantity'],
                unit_code=d['unit_code'],
                allocated_amount=d['allocated_amount'],
                service_delivery=d.get('service_delivery'),
                dispensation=d.get('dispensation'),
            )
        except BillingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except BillingRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(alloc).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar notas crédito/débito y ajustes'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar ajuste'),
    create=extend_schema(tags=['Billing'], summary='Crear ajuste independiente en borrador (DB-16)'),
)
class BillingAdjustmentViewSet(viewsets.ModelViewSet):
    serializer_class = BillingAdjustmentSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('invoice', 'adjustment_type', 'status')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'validate_adjustment': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return BillingAdjustment.objects.none()
        return (
            BillingAdjustment.objects.select_related('invoice')
            .prefetch_related('items')
            .filter(tenant=self.request.tenant_context.tenant)
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)

    @extend_schema(
        tags=['Billing'],
        summary='Validar/emitir nota de ajuste y recalcular saldo de cartera (DB-16)',
        request=None,
        responses={200: BillingAdjustmentSerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    )
    @action(detail=True, methods=['post'], url_path='validate')
    def validate_adjustment(self, request, pk=None):
        adjustment = self.get_object()
        try:
            updated = validate_billing_adjustment(
                adjustment=adjustment,
                actor_membership=request.tenant_context.membership,
                request=request,
            )
        except BillingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except BillingRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(updated).data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar detalles de ajustes'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar detalle de ajuste'),
    create=extend_schema(tags=['Billing'], summary='Agregar detalle vinculado a factura original (DB-16)'),
)
class BillingAdjustmentItemViewSet(viewsets.ModelViewSet):
    serializer_class = BillingAdjustmentItemSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('adjustment', 'invoice_item')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return BillingAdjustmentItem.objects.none()
        return BillingAdjustmentItem.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar radicaciones ante pagador'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar radicación'),
    create=extend_schema(tags=['Billing'], summary='Registrar radicación'),
    partial_update=extend_schema(tags=['Billing'], summary='Actualizar radicación'),
)
class FilingViewSet(viewsets.ModelViewSet):
    serializer_class = FilingSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('invoice', 'status')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'partial_update': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Filing.objects.none()
        return Filing.objects.select_related('invoice').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar glosas y devoluciones'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar glosa'),
    create=extend_schema(tags=['Billing'], summary='Registrar glosa'),
    partial_update=extend_schema(tags=['Billing'], summary='Actualizar estado de glosa'),
)
class ClaimViewSet(viewsets.ModelViewSet):
    serializer_class = ClaimSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('filing', 'status')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'partial_update': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Claim.objects.none()
        return Claim.objects.select_related('filing').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar respuestas a glosas'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar respuesta a glosa'),
    create=extend_schema(tags=['Billing'], summary='Crear respuesta a glosa'),
    partial_update=extend_schema(tags=['Billing'], summary='Actualizar respuesta en borrador'),
)
class ClaimResponseViewSet(viewsets.ModelViewSet):
    serializer_class = ClaimResponseSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('claim', 'status')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'partial_update': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ClaimResponse.objects.none()
        return ClaimResponse.objects.filter(tenant=self.request.tenant_context.tenant)

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar cuentas por cobrar con saldo calculado'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar cuenta por cobrar'),
)
class ReceivableViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ReceivableSerializer
    permission_classes = [HasTenantPermission]
    filterset_fields = ('invoice', 'status')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Receivable.objects.none()
        return Receivable.objects.select_related('invoice__payer').filter(
            tenant=self.request.tenant_context.tenant
        )


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar pagos recibidos'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar pago'),
    create=extend_schema(tags=['Billing'], summary='Registrar pago recibido'),
    partial_update=extend_schema(tags=['Billing'], summary='Actualizar estado del pago'),
)
class PaymentViewSet(viewsets.ModelViewSet):
    serializer_class = PaymentSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'patch', 'head', 'options']
    filterset_fields = ('payer', 'status')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
        'partial_update': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Payment.objects.none()
        return Payment.objects.select_related('payer').filter(
            tenant=self.request.tenant_context.tenant
        )

    def perform_create(self, serializer):
        serializer.save(tenant=self.request.tenant_context.tenant)


@extend_schema_view(
    list=extend_schema(tags=['Billing'], summary='Listar imputaciones de pago a cuentas'),
    retrieve=extend_schema(tags=['Billing'], summary='Consultar imputación de pago'),
    create=extend_schema(
        tags=['Billing'],
        summary='Imputar pago a cuenta por cobrar sin exceder saldo disponible (DB-24)',
        responses={201: PaymentAllocationSerializer, 400: DetailResponseSerializer, 409: DetailResponseSerializer},
    ),
)
class PaymentAllocationViewSet(viewsets.ModelViewSet):
    serializer_class = PaymentAllocationSerializer
    permission_classes = [HasTenantPermission]
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = ('payment', 'receivable')
    required_permissions_by_action = {
        'list': ('billing.view',),
        'retrieve': ('billing.view',),
        'create': ('billing.manage',),
    }

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return PaymentAllocation.objects.none()
        return PaymentAllocation.objects.select_related('payment', 'receivable__invoice').filter(
            tenant=self.request.tenant_context.tenant
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        try:
            alloc = allocate_payment_to_receivable(
                tenant=request.tenant_context.tenant,
                actor_membership=request.tenant_context.membership,
                payment=d['payment'],
                receivable=d['receivable'],
                amount=d['amount'],
                request=request,
            )
        except BillingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except BillingRuleError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(alloc).data, status=status.HTTP_201_CREATED)
