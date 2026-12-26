from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("player", "0007_transactions_transactions_id_type_idx_and_more"),
        ("league", "0006_independent_id_allocation"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="transactions",
                    name="id",
                    field=models.AutoField(primary_key=True, serialize=False),
                ),
                migrations.AlterField(
                    model_name="rosters",
                    name="id",
                    field=models.AutoField(primary_key=True, serialize=False),
                ),
            ],
        ),
    ]
