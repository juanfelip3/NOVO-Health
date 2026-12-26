from django.contrib import admin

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
    InvoiceParty,
    Payment,
    PaymentAllocation,
    Receivable,
    Tariff,
)

for model_cls in (
    Contract,
    Tariff,
    Invoice,
    InvoiceParty,
    InvoiceItem,
    InvoiceItemAllocation,
    BillingAdjustment,
    BillingAdjustmentItem,
    Filing,
    Claim,
    ClaimResponse,
    Receivable,
    Payment,
    PaymentAllocation,
):
    admin.site.register(model_cls)
