from rest_framework.routers import DefaultRouter

from apps.quotes.api.v1 import views

router = DefaultRouter()
router.register("repair-quotes", views.RepairQuoteViewSet, basename="repair-quote")
router.register(
    "portal/repair-quotes", views.PortalRepairQuoteViewSet, basename="portal-repair-quote"
)

urlpatterns = router.urls
