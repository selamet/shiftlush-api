from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.messaging.api.v1 import views

router = DefaultRouter()
router.register("messaging/messages", views.SmsMessageViewSet, basename="sms-message")

urlpatterns = [
    *router.urls,
    path("messaging/settings/", views.MessagingSettingsView.as_view(), name="messaging-settings"),
    path("messaging/balance/", views.BalanceView.as_view(), name="messaging-balance"),
    path("messaging/test/", views.TestSmsView.as_view(), name="messaging-test"),
    path("messaging/bulk/", views.BulkSmsView.as_view(), name="messaging-bulk"),
]
