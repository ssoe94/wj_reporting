from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('production', '0018_mes_create_diagnostic_permit')]

    operations = [
        migrations.CreateModel(
            name='PlanMaterialSourceSnapshot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('plan_type', models.CharField(max_length=20)),
                ('part_no', models.CharField(max_length=100)),
                ('payload', models.JSONField(default=dict)),
                ('refreshed_at', models.DateTimeField(auto_now=True)),
            ],
            options={'constraints': [models.UniqueConstraint(fields=('plan_type', 'part_no'), name='plan_material_source_uniq')]},
        ),
        migrations.AddField(model_name='planworkorder', name='dispatch_state',
                            field=models.CharField(default='not_sent', max_length=24)),
        migrations.AddField(model_name='planworkorder', name='dispatch_attempt',
                            field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name='planworkorder', name='dispatch_evidence', field=models.JSONField(default=dict)),
    ]
