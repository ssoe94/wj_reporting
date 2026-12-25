from rest_framework.routers import DefaultRouter

from .eco_workflow import urlpatterns as editor_urls
from .views import EngineeringChangeOrderViewSet

router = DefaultRouter()
router.register(r'', EngineeringChangeOrderViewSet, basename='ecos')

urlpatterns = editor_urls + router.urls
