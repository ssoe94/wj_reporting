from datetime import date
import re

from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .cycle_time_history import business_date_at
from .permissions import InjectionPermission
from .production_overview import get_production_overview


class InjectionProductionOverviewView(APIView):
    permission_classes = [IsAuthenticated, InjectionPermission]
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        if not request.user.is_active:
            self.permission_denied(request)
        raw = request.query_params.get('date', '')
        try:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw):
                raise ValueError()
            day = date.fromisoformat(raw)
        except (TypeError, ValueError):
            raise ValidationError({'date': 'A YYYY-MM-DD business date is required.'})
        if day > business_date_at(timezone.now()):
            raise ValidationError({'date': 'Future business dates are unavailable.'})
        machine = request.query_params.get('machine_no')
        if machine is not None:
            try:
                machine = int(machine)
                if not 1 <= machine <= 17:
                    raise ValueError()
            except (TypeError, ValueError):
                raise ValidationError({'machine_no': 'Use a machine number from 1 to 17.'})
        return Response(get_production_overview(day, machine))
