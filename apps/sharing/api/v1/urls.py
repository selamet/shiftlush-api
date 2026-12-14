from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.sharing.api.v1 import views

router = DefaultRouter()
router.register("document-links", views.DocumentLinkViewSet, basename="document-link")

urlpatterns = [
    *router.urls,
    path("print/qr/", views.QrSvgView.as_view(), name="print-qr"),
    path(
        "public/documents/<str:token>/",
        views.PublicDocumentView.as_view(),
        name="public-document",
    ),
    path(
        "public/documents/<str:token>/document.pdf",
        views.PublicDocumentPdfView.as_view(),
        name="public-document-pdf",
    ),
]
