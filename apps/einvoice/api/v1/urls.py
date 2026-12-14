from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.einvoice.api.v1 import views

router = DefaultRouter()
router.register("e-invoices", views.EInvoiceViewSet, basename="e-invoice")
router.register("portal/e-invoices", views.PortalEInvoiceViewSet, basename="portal-e-invoice")

urlpatterns = [
    *router.urls,
    path("e-invoice/settings/", views.EInvoiceSettingsView.as_view(), name="e-invoice-settings"),
]
