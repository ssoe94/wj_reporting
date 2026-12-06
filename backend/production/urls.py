from django.urls import path
from .plan_workflow_views import PlanWorkflowView
from .plan_lifecycle_views import PlanLifecycleView
from .mes_create_diagnostic_views import MesCreateDiagnosticView
from .mes_task_actions_views import MesTaskActionView
from .mes_task_reconciliation_views import MesTaskReconciliationView
from .views import (
    ProductionConsoleView,
    ProductionDashboardView,
    ProductionOverviewBoardView,
    ProductionOverviewClosedWeekView,
    ProductionAiBriefingView,
    ProductionAiAskView,
    ProductionExecutionUpsertView,
    InjectionActivityConfirmationView,
    InjectionDowntimeConfirmationView,
    ProductionMesReportStatsView,
    ProductionPlanChangeLogView,
    ProductionPlanDatesView,
    ProductionPlanSummaryView,
    ProductionStatusView,
    ProductionPartCavityView,
    DebugPlanView,
    MachiningManualReportConfirmMatchView,
    MachiningManualReportView,
    MachiningProvisionView,
    MachiningReconciliationView,
    ProductionPlanListView,
    ProductionPlanDetailView,
    ProductionPlanPartSearchView,
)
from .field_kanban_views import (
    FieldDefectCheckpointView,
    FieldDowntimeConfirmationView,
    FieldKanbanView,
    FieldMaterialConversionWebhookView,
    FieldMaterialPreviewRepairView,
    FieldMaterialShareView,
    FieldMaterialsView,
)
from .mes_delivery_views import MesDeliveryReadinessView
from .mes_read_status_views import MesProductionReadStatusView

urlpatterns = [
    path('mes-create-diagnostic/', MesCreateDiagnosticView.as_view(), name='production-mes-create-diagnostic'),
    path('plan-workflow/', PlanWorkflowView.as_view(), name='production-plan-workflow'),
    path('plan-lifecycle/', PlanLifecycleView.as_view(), name='production-plan-lifecycle'),
    path('mes-task-reconciliation/', MesTaskReconciliationView.as_view(), name='mes-task-reconciliation'),
    path('mes-task-actions/', MesTaskActionView.as_view(), name='mes-task-actions'),
    path('mes-read-status/', MesProductionReadStatusView.as_view(), name='production-mes-read-status'),
    path('mes-delivery-readiness/', MesDeliveryReadinessView.as_view(), name='production-mes-delivery-readiness'),
    path('field-kanban/', FieldKanbanView.as_view(), name='production-field-kanban'),
    path(
        'field-kanban/defects/',
        FieldDefectCheckpointView.as_view(),
        name='production-field-kanban-defects',
    ),
    path(
        'field-kanban/confirmations/',
        FieldDowntimeConfirmationView.as_view(),
        name='production-field-kanban-confirmations',
    ),
    path('field-materials/', FieldMaterialsView.as_view(), name='production-field-materials'),
    path(
        'field-materials/<str:document_id>/repair-preview/',
        FieldMaterialPreviewRepairView.as_view(),
        name='production-field-material-repair-preview',
    ),
    path(
        'field-materials/<str:document_id>/share/',
        FieldMaterialShareView.as_view(),
        name='production-field-material-share',
    ),
    path(
        'field-materials/conversion-callback/',
        FieldMaterialConversionWebhookView.as_view(),
        name='production-field-material-conversion-webhook',
    ),
    path('console/', ProductionConsoleView.as_view(), name='production-console'),
    path('ai/briefing/', ProductionAiBriefingView.as_view(), name='production-ai-briefing'),
    path('ai/ask/', ProductionAiAskView.as_view(), name='production-ai-ask'),
    path('dashboard/', ProductionDashboardView.as_view(), name='production-dashboard'),
    path('overview-board/', ProductionOverviewBoardView.as_view(), name='production-overview-board'),
    path('overview-board/closed-week/', ProductionOverviewClosedWeekView.as_view(), name='production-overview-closed-week'),
    path('executions/upsert/', ProductionExecutionUpsertView.as_view(), name='production-execution-upsert'),
    path(
        'injection-downtime-confirmations/',
        InjectionDowntimeConfirmationView.as_view(),
        name='injection-downtime-confirmations',
    ),
    path(
        'injection-activity-confirmations/',
        InjectionActivityConfirmationView.as_view(),
        name='injection-activity-confirmations',
    ),
    path('mes-report-stats/', ProductionMesReportStatsView.as_view(), name='production-mes-report-stats'),
    path('machining/provision/', MachiningProvisionView.as_view(), name='machining-provision'),
    path('machining/manual-reports/', MachiningManualReportView.as_view(), name='machining-manual-reports'),
    path('machining/reconciliation/', MachiningReconciliationView.as_view(), name='machining-reconciliation'),
    path(
        'machining/reconciliation/<int:manual_report_id>/confirm/',
        MachiningManualReportConfirmMatchView.as_view(),
        name='machining-reconciliation-confirm',
    ),
    path('plan-dates/', ProductionPlanDatesView.as_view(), name='production-plan-dates'),
    path('plan-change-logs/', ProductionPlanChangeLogView.as_view(), name='production-plan-change-logs'),
    path('plan-summary/', ProductionPlanSummaryView.as_view(), name='production-plan-summary'),
    path('plans/', ProductionPlanListView.as_view(), name='production-plan-list'),
    path('plans/<int:pk>/', ProductionPlanDetailView.as_view(), name='production-plan-detail'),
    path('plan-parts/', ProductionPlanPartSearchView.as_view(), name='production-plan-part-search'),
    path('part-cavity/', ProductionPartCavityView.as_view(), name='production-part-cavity'),
    path('status/', ProductionStatusView.as_view(), name='production-status'),
    path('debug-plan/', DebugPlanView.as_view(), name='debug-plan'),
]
