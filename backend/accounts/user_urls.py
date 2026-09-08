from rest_framework.routers import DefaultRouter

from .views import FamilyViewSet, UserViewSet

router = DefaultRouter()
router.register("users", UserViewSet, basename="user")
router.register("families", FamilyViewSet, basename="family")

urlpatterns = router.urls
