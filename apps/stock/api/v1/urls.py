from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.stock.api.v1 import views

router = DefaultRouter()
router.register("stock/parts", views.PartViewSet, basename="stock-part")
router.register("stock/stores", views.StoreViewSet, basename="stock-store")
router.register("stock/levels", views.StockLevelViewSet, basename="stock-level")
router.register("stock/movements", views.StockMovementViewSet, basename="stock-movement")
router.register("stock/purchases", views.PurchaseViewSet, basename="stock-purchase")
router.register("stock/part-usages", views.PartUsageViewSet, basename="part-usage")

urlpatterns = [
    *router.urls,
    path("stock/transfers/", views.TransferView.as_view(), name="stock-transfer"),
    path("stock/adjustments/", views.AdjustmentView.as_view(), name="stock-adjustment"),
    path("stock/counts/", views.CountView.as_view(), name="stock-count"),
    path("stock/report/", views.StockReportView.as_view(), name="stock-report"),
]
