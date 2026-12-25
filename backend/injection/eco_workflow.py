"""ECO editor. Drafts are client-only. A confirmed save is one transaction."""
import hashlib
import json

from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
from django.db.models.functions import Trim, Upper
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from .eco_lookup import SHANGHAI, lookup_numbers, normalize_part, part_options, search_parts
from .models import EcoDetail, EcoPartSpec, EngineeringChangeOrder


class EcoAccess(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        if not user.is_authenticated or not user.is_active:
            return False
        if user.is_staff:
            return True
        profile = getattr(user, 'profile', None)
        if getattr(profile, 'can_edit_development', False):
            return True
        read_only = getattr(view, 'read_only', request.method in ('GET', 'HEAD'))
        return read_only and (profile is None or profile.can_view_development)


class Conflict(APIException):
    status_code = 409


class EcoView(APIView):
    permission_classes = [EcoAccess]
    read_only = True


class PartOptions(EcoView):
    def get(self, request):
        query = serializers.CharField(allow_blank=True, max_length=200).run_validation(request.query_params.get('q', ''))
        page = serializers.IntegerField(min_value=1, max_value=1000000).run_validation(request.query_params.get('page', 1))
        return Response(search_parts(query, page))

    def post(self, request):
        numbers = serializers.ListField(
            child=serializers.CharField(max_length=100), max_length=200
        ).run_validation(request.data.get('numbers') if isinstance(request.data, dict) else None)
        return Response(lookup_numbers(numbers))


class Header(serializers.ModelSerializer):
    class Meta:
        model = EngineeringChangeOrder
        fields = (
            'eco_no', 'customer', 'eco_model', 'received_date', 'applicable_date',
            'applicable_work_order', 'prepared_date', 'issued_date', 'due_date',
            'change_reason', 'change_details', 'inventory_finished', 'inventory_material', 'storage_action',
        )
        extra_kwargs = {
            'inventory_finished': {'min_value': 0}, 'inventory_material': {'min_value': 0},
            'change_reason': {'trim_whitespace': False}, 'change_details': {'trim_whitespace': False},
        }

    def validate_eco_no(self, value):
        matches = EngineeringChangeOrder.objects.annotate(number=Upper(Trim('eco_no'))).filter(number=value.upper())
        if self.instance:
            matches = matches.exclude(pk=self.instance.pk)
        if matches.exists():
            raise ValidationError('duplicate')
        return value


class Row(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True, min_value=1)
    part_id = serializers.IntegerField(allow_null=True, min_value=1)
    part_no = serializers.CharField(max_length=100)
    description = serializers.CharField(max_length=200, required=False, allow_blank=True)
    model_code = serializers.CharField(max_length=100, required=False, allow_blank=True)
    status = serializers.ChoiceField(choices=['OPEN', 'CLOSED'])
    change_details = serializers.CharField(allow_blank=True, trim_whitespace=False)

    def validate(self, attrs):
        number = normalize_part(attrs['part_no'])
        if len(number) > 100 or any(ord(ch) < 32 for ch in number):
            raise ValidationError('invalid_part')
        attrs['part_no'] = number
        if attrs['part_id'] is None and (
            attrs['id'] or not attrs.get('description') or any(ch.isspace() or ch in ',，;；' for ch in number)
        ):
            raise ValidationError('invalid_new_part')
        return attrs


class SaveRequest(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True, min_value=1)
    version = serializers.CharField(allow_null=True, max_length=64)
    header = serializers.DictField()
    details = Row(many=True, min_length=1, max_length=500)
    removed_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), max_length=500)

    def validate(self, data):
        if bool(data['id']) != bool(data['version']):
            raise ValidationError('invalid_version')
        if set(data['header']) - set(Header.Meta.fields):
            raise ValidationError('unknown_header_field')
        numbers = [row['part_no'] for row in data['details']]
        if len(set(numbers)) != len(numbers):
            raise ValidationError('duplicate_part')
        return data


def _details(eco, lock=False):
    qs = EcoDetail.objects.filter(eco_header=eco).order_by('pk')
    if lock:
        # PostgreSQL cannot FOR UPDATE the nullable side of an outer join.
        qs = qs.select_for_update(of=('self',))
    rows = list(qs.select_related('eco_part_spec'))
    numbers = {normalize_part(row.eco_part_spec.part_no) for row in rows if row.eco_part_spec_id}
    if len(numbers) != len(rows) or '' in numbers:
        raise Conflict('legacy_details')
    return rows


def _version(eco, details):
    # Includes edits made through the older bulk endpoint, which can leave
    # header.updated_at unchanged. Live inventory is deliberately not an edit.
    snapshot = [eco.updated_at, eco.status, eco.close_date, Header(eco).data, [
        (d.pk, d.updated_at, d.status, d.change_details, d.change_reason, d.part_spec_id,
         d.eco_part_spec_id, d.eco_part_spec.updated_at)
        for d in details
    ]]
    return hashlib.sha256(json.dumps(snapshot, default=str, sort_keys=True).encode()).hexdigest()


class Editor(EcoView):
    def get(self, request, pk):
        eco = get_object_or_404(EngineeringChangeOrder, pk=pk)
        details = _details(eco)
        parts = part_options(d.eco_part_spec for d in details)
        record = {
            **Header(eco).data, 'id': eco.pk, 'status': eco.status, 'close_date': eco.close_date,
            'details': [
                {'id': d.pk, 'part': part, 'change_details': d.change_details, 'status': d.status}
                for d, part in zip(details, parts)
            ],
        }
        if request.query_params.get('lang') == 'ko':
            from .eco_translation import attach_translations
            record['note'] = eco.note
            attach_translations([record], include_details=True)
        rows = record.pop('details')
        return Response({'header': record, 'details': rows, 'version': _version(eco, details)})


class Translate(EcoView):
    read_only = False

    def post(self, request, pk):
        from .eco_translation import enqueue
        if request.data != {}:
            raise ValidationError('Only a saved ECO can be translated.')
        eco = get_object_or_404(EngineeringChangeOrder, pk=pk)
        return Response({'created_count': enqueue(eco.pk, reason='manual')})


# Use the existing server audit log. Only this editor's structured entries
# are shown in the ECO history, never unrelated admin messages.
LOG_PREFIX = 'ECO.v1 '


def _values(eco, details):
    values = {**Header(eco).data, 'status': eco.status, 'close_date': eco.close_date}
    for d in details:
        number = normalize_part(d.eco_part_spec.part_no)
        if d.change_reason:
            values[f'{number} · change_reason'] = d.change_reason
        if d.part_spec_id:
            values[f'{number} · part_spec_id'] = d.part_spec_id
        values[f'{number} · status'] = d.status
        values[f'{number} · change_details'] = d.change_details
    return {k: str(v) if v is not None else None for k, v in values.items()}


def _log(user, eco, created, before, after):
    from django.contrib.admin.models import ADDITION, CHANGE, LogEntry

    changes = [{'field': k, 'before': before.get(k), 'after': after.get(k)}
               for k in sorted(before.keys() | after.keys()) if before.get(k) != after.get(k)]
    message = json.dumps({'actor': user.get_username(), 'changes': changes}, ensure_ascii=False)
    LogEntry.objects.create(
        user=user, content_type=ContentType.objects.get_for_model(eco), object_id=str(eco.pk),
        object_repr=eco.eco_no, action_flag=ADDITION if created else CHANGE,
        change_message=LOG_PREFIX + message,
    )


class History(EcoView):
    def get(self, request, pk):
        from django.contrib.admin.models import ADDITION, LogEntry

        eco = get_object_or_404(EngineeringChangeOrder, pk=pk)
        logs = LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(eco), object_id=str(eco.pk),
            change_message__startswith=LOG_PREFIX,
        ).order_by('-action_time', '-id')
        return Response({'results': [
            {**json.loads(entry.change_message[len(LOG_PREFIX):]), 'at': entry.action_time,
             'action': 'create' if entry.action_flag == ADDITION else 'update'}
            for entry in logs
        ]})


def _resolve_parts(rows, after):
    # Order locks and inserts by part number even if different ECOs submit
    # overlapping selections in opposite order.
    numbers = [row['part_no'] for row in rows]
    existing = EcoPartSpec.objects.annotate(number=Upper(Trim('part_no'))).filter(
        number__in=numbers
    ).select_for_update().order_by('pk')
    by_number = {}
    for spec in existing:
        if spec.number in by_number:
            raise Conflict('ambiguous_part')
        by_number[spec.number] = spec
    for row in sorted(rows, key=lambda r: r['part_no']):
        number = row['part_no']
        spec = by_number.get(number)
        if row['part_id'] is not None:
            if not spec or spec.pk != row['part_id']:
                raise Conflict('part_changed')
        elif spec:
            raise Conflict('part_exists')
        else:
            spec = EcoPartSpec.objects.create(
                part_no=number, description=row['description'], model_code=row.get('model_code', '')
            )
            by_number[number] = spec
            after[f'{number} · description'] = spec.description
            after[f'{number} · model_code'] = spec.model_code
    return by_number


@transaction.atomic
def _save(user, data):
    creating = data['id'] is None
    eco = None if creating else get_object_or_404(EngineeringChangeOrder.objects.select_for_update(), pk=data['id'])
    current = _details(eco, lock=True) if eco else []
    if eco and _version(eco, current) != data['version']:
        raise Conflict('stale')
    before = _values(eco, current) if eco else {}
    header = Header(eco, data=data['header'], partial=not creating)
    header.is_valid(raise_exception=True)
    rows = data['details']
    by_id = {d.pk: d for d in current}
    accounted = [r['id'] for r in rows if r['id']] + data['removed_ids']
    if sorted(accounted) != sorted(by_id):
        raise Conflict('check_removals')
    original = {d.eco_part_spec_id: d.pk for d in current}
    if any(original.get(r['part_id']) != r['id'] for r in rows):
        raise Conflict('part_changed')

    closed = sum(r['status'] == 'CLOSED' for r in rows)
    status = 'CLOSED' if closed == len(rows) else 'WIP' if closed else 'OPEN'
    defaults = {'status': status}
    if status == 'CLOSED' and not (eco and eco.close_date):
        defaults['close_date'] = timezone.localdate(timezone=SHANGHAI)
    eco = header.save(**defaults)
    after = {}
    parts = _resolve_parts(rows, after)
    if data['removed_ids']:
        eco.details.filter(pk__in=data['removed_ids']).delete()
    added, modified, saved = [], [], []
    for row in rows:
        part = parts[row['part_no']]
        detail = by_id.get(row['id'])
        if not detail:
            detail = EcoDetail(eco_header=eco, eco_part_spec=part)
            added.append(detail)
        elif detail.status != row['status'] or detail.change_details != row['change_details']:
            detail.updated_at = timezone.now()
            modified.append(detail)
        detail.status = row['status']
        detail.change_details = row['change_details']
        saved.append(detail)
    EcoDetail.objects.bulk_create(added)
    EcoDetail.objects.bulk_update(modified, ['status', 'change_details', 'updated_at'])
    after.update(_values(eco, saved))
    _log(user, eco, creating, before, after)
    from .eco_translation import enqueue_after_commit
    transaction.on_commit(lambda: enqueue_after_commit(eco.pk))
    return eco


class Save(EcoView):
    read_only = False

    def post(self, request):
        serializer = SaveRequest(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            eco = _save(request.user, serializer.validated_data)
        except IntegrityError as exc:
            raise Conflict('concurrent_change') from exc
        return Response({'id': eco.pk, 'status': eco.status}, status=201 if not request.data['id'] else 200)


urlpatterns = [
    path('part-options/', PartOptions.as_view(), name='eco-part-options'),
    path('<int:pk>/editor/', Editor.as_view(), name='eco-editor'),
    path('<int:pk>/translate/', Translate.as_view(), name='eco-translate'),
    path('<int:pk>/history/', History.as_view(), name='eco-history'),
    path('save/', Save.as_view(), name='eco-save'),
]
