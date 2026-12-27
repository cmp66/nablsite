from django.db import migrations, models
import django.db.models.deletion


def adopt_news_tables(apps, schema_editor):
    """Create news tables on clean installs, and preserve restored news rows."""
    tables = schema_editor.connection.introspection.table_names()
    for model_name in ("Rotowire", "Rotowiremissing"):
        model = apps.get_model("rotowire", model_name)
        if model._meta.db_table not in tables:
            schema_editor.create_model(model)


class Migration(migrations.Migration):
    dependencies = [
        ("rotowire", "0001_initial"),
        ("player", "0009_assignments_alter_players_bats_and_more"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterModelOptions(
                    name="rotowire",
                    options={
                        "verbose_name": "Rotowire Record",
                        "verbose_name_plural": "Rotowire Records",
                    },
                ),
                migrations.AlterModelOptions(
                    name="rotowiremissing",
                    options={
                        "verbose_name": "Rotowire Missing Record",
                        "verbose_name_plural": "Rotowire Missing Records",
                    },
                ),
                migrations.AddField(
                    model_name="rotowire",
                    name="player",
                    field=models.ForeignKey(
                        db_column="player",
                        db_constraint=False,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        to="player.players",
                    ),
                ),
                migrations.AlterField(
                    model_name="rotowiremissing",
                    name="active_mlb",
                    field=models.IntegerField(db_default=0),
                ),
            ],
        ),
        migrations.RunPython(adopt_news_tables),
    ]
