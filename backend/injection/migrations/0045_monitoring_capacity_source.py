from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('injection', '0044_production_ct_baseline')]

    # Deploy the database columns before any app or cron process references them.
    operations = [migrations.SeparateDatabaseAndState(database_operations=[
            migrations.AddField('injectionmonitoringrecord', 'capacity_source_timestamp', models.DateTimeField(null=True)),
            migrations.AddField('injectionmonitoringrecord', 'capacity_collected_at', models.DateTimeField(null=True)),
            migrations.AddField('injectionmonitoringrecord', 'capacity_source_value', models.FloatField(null=True)),
    ])]
