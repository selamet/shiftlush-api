from rest_framework.routers import DefaultRouter

from apps.projects.api.v1.views import ProjectViewSet

router = DefaultRouter()
router.register("projects", ProjectViewSet, basename="project")

urlpatterns = router.urls
