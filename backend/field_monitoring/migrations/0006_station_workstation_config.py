from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('field_monitoring', '0005_station_injection_machine_number')]

    operations = [
        migrations.AddField(
            model_name='fieldstation', name='workstation',
            field=models.JSONField(blank=True, null=True),
        ),
    ]
