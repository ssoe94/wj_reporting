import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('production', '0019_daily_order_material_sources'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.AlterField(model_name='mestaskactionlog', name='action',
            field=models.CharField(choices=[('start', 'Start'), ('resume', 'Resume'), ('pause', 'Pause'),
                ('finish', 'Finish'), ('close_work_order', 'Close work order')], max_length=30)),
        migrations.CreateModel(name='PlanOrderObservation', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('order_version', models.PositiveIntegerField()),
            ('payload', models.JSONField(default=dict)),
            ('checked_at', models.DateTimeField(auto_now=True, db_index=True)),
            ('order', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='tracking_snapshot', to='production.planworkorder')),
        ]),
        migrations.CreateModel(name='PlanOrderAction', fields=[
            ('uid', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
            ('business_date', models.DateField(db_index=True)),
            ('kind', models.CharField(max_length=24)),
            ('dedupe_key', models.CharField(max_length=64, unique=True)),
            ('state', models.CharField(db_index=True, default='checking', max_length=24)),
            ('attempt', models.PositiveSmallIntegerField(default=0)),
            ('intent', models.JSONField(default=dict)),
            ('evidence', models.JSONField(default=dict)),
            ('reason', models.CharField(max_length=500)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('actor', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
            ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lifecycle_actions', to='production.planworkorder')),
        ]),
        migrations.CreateModel(name='PlanOrderActionEvent', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('state', models.CharField(max_length=24)),
            ('evidence', models.JSONField(default=dict)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('action', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events', to='production.planorderaction')),
        ]),
    ]
