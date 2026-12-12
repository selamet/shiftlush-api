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
    path("maintenance/checklist-template/periods/", template_views.PeriodCollectionView.as_view()),
    path(
        "maintenance/checklist-template/periods/<uuid:pk>/",
        template_views.PeriodDetailView.as_view(),
    ),
    path(
        "maintenance/checklist-template/periods/<uuid:pk>/archive/",
        template_views.PeriodArchiveView.as_view(),
    ),
    path(
        "maintenance/checklist-template/periods/<uuid:pk>/reorder/",
        template_views.PeriodReorderView.as_view(),
    ),
    path("maintenance/checklist-template/items/", template_views.ItemCollectionView.as_view()),
    path(
        "maintenance/checklist-template/items/<uuid:pk>/",
        template_views.ItemDetailView.as_view(),
    ),
    path(
        "maintenance/checklist-template/items/<uuid:pk>/archive/",
        template_views.ItemArchiveView.as_view(),
    ),
    *router.urls,
]
