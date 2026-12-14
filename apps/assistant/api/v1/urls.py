from django.urls import path

from apps.assistant.api.v1 import views

urlpatterns = [
    path("assistant/ask/", views.AskView.as_view(), name="assistant-ask"),
    path("assistant/settings/", views.AssistantSettingsView.as_view(), name="assistant-settings"),
]
