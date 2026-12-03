from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.maintenance.api.v1 import template_views, views

router = DefaultRouter()
router.register("maintenance-visits", views.MaintenanceVisitViewSet, basename="maintenance-visit")
router.register("planned-visits", views.PlannedVisitViewSet, basename="planned-visit")

urlpatterns = [
    path(
        "maintenance/checklist-template/",
        template_views.ChecklistTemplateView.as_view(),
        name="checklist-template",
    ),
    *router.urls,
]
