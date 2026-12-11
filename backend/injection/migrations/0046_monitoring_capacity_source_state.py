from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('injection', '0045_monitoring_capacity_source')]

    # 0045 created the physical columns before the new collector was deployed.
    operations = [migrations.SeparateDatabaseAndState(state_operations=[
        migrations.AddField('injectionmonitoringrecord', 'capacity_source_timestamp', models.DateTimeField(null=True)),
        migrations.AddField('injectionmonitoringrecord', 'capacity_collected_at', models.DateTimeField(null=True)),
        migrations.AddField('injectionmonitoringrecord', 'capacity_source_value', models.FloatField(null=True)),
    ])]
