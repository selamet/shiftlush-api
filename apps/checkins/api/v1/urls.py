from rest_framework.routers import DefaultRouter

from apps.checkins.api.v1.views import CheckInViewSet

router = DefaultRouter()
router.register("check-ins", CheckInViewSet, basename="check-in")

urlpatterns = router.urls
