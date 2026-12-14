from django.urls import path

from apps.onboarding.api.v1 import views

urlpatterns = [
    path("imports/", views.ImportView.as_view(), name="import"),
    path("imports/template/", views.ImportTemplateView.as_view(), name="import-template"),
]
