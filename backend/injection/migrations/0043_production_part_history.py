from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('injection', '0042_production_overview_marts')]
    operations = [
        migrations.CreateModel(
            name='InjectionProductionPartHistory',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('business_date', models.DateField()),
                ('part_no', models.CharField(max_length=100)),
                ('points', models.JSONField(default=list)),
                ('calc_version', models.CharField(max_length=64)),
            ],
            options={'constraints': [models.UniqueConstraint(fields=('business_date', 'part_no'), name='inj_history_date_part_unique')]},
        ),
    ]
