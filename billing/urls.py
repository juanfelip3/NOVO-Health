from rest_framework.routers import SimpleRouter

from .views import (
    BillingAdjustmentItemViewSet,
    BillingAdjustmentViewSet,
    ClaimResponseViewSet,
    ClaimViewSet,
    ContractViewSet,
    FilingViewSet,
    InvoiceItemAllocationViewSet,
    InvoiceItemViewSet,
    InvoiceViewSet,
    PaymentAllocationViewSet,
    PaymentViewSet,
    ReceivableViewSet,
    TariffViewSet,
)

router = SimpleRouter()
router.register('contracts', ContractViewSet, basename='contract')
router.register('tariffs', TariffViewSet, basename='tariff')
router.register('invoices', InvoiceViewSet, basename='invoice')
router.register('invoice-items', InvoiceItemViewSet, basename='invoice-item')
router.register('invoice-item-allocations', InvoiceItemAllocationViewSet, basename='invoice-item-allocation')
router.register('billing-adjustments', BillingAdjustmentViewSet, basename='billing-adjustment')
router.register('billing-adjustment-items', BillingAdjustmentItemViewSet, basename='billing-adjustment-item')
router.register('filings', FilingViewSet, basename='filing')
router.register('claims', ClaimViewSet, basename='claim')
router.register('claim-responses', ClaimResponseViewSet, basename='claim-response')
router.register('receivables', ReceivableViewSet, basename='receivable')
router.register('payments', PaymentViewSet, basename='payment')
router.register('payment-allocations', PaymentAllocationViewSet, basename='payment-allocation')

urlpatterns = router.urls
