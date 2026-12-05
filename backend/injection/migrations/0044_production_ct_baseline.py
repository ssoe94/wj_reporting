from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('injection', '0043_production_part_history')]

    operations = [
        migrations.AddField(
            model_name='injectionproductionparthistory', name='baseline_ct',
            field=models.FloatField(null=True),
        ),
        migrations.AddField(
            model_name='injectionproductionparthistory', name='baseline_sample_count',
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='injectionproductionpartday', name='standard_sample_count',
            field=models.PositiveSmallIntegerField(default=0),
        ),
    ]
