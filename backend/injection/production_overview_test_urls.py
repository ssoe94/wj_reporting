from django.urls import path
from .production_overview_views import InjectionProductionOverviewView
urlpatterns = [path('api/injection/production-overview/', InjectionProductionOverviewView.as_view())]
