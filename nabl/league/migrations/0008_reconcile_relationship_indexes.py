from django.db import migrations


def reconcile_relationship_indexes(apps, schema_editor):
    """Supply missing FK indexes and match Django's deferred FK enforcement."""
    connection = schema_editor.connection
    quote = schema_editor.quote_name
    with connection.cursor() as cursor:
        for app_label in ("league", "player", "draft", "stats", "rotowire"):
            for model in apps.get_app_config(app_label).get_models():
                table = model._meta.db_table
                constraints = connection.introspection.get_constraints(cursor, table)
                for field in model._meta.local_fields:
                    if not field.is_relation or not field.db_constraint:
                        continue
                    target = (
                        field.related_model._meta.db_table,
                        field.target_field.column,
                    )
                    matching = [
                        name
                        for name, constraint in constraints.items()
                        if constraint["columns"] == [field.column]
                        if constraint["foreign_key"] == target
                    ]
                    if not matching:
                        raise RuntimeError(
                            f"Missing foreign key: {table}.{field.column}"
                        )
                    for name in matching:
                        # PostgreSQL's default for legacy FKs was immediate;
                        # Django creates deferred FKs on a clean migration.
                        cursor.execute(
                            "SELECT condeferrable, condeferred FROM pg_constraint "
                            "WHERE conrelid = to_regclass(%s) AND conname = %s",
                            [table, name],
                        )
                        if cursor.fetchone() != (True, True):
                            schema_editor.execute(
                                f"ALTER TABLE {quote(table)} ALTER CONSTRAINT "
                                f"{quote(name)} DEFERRABLE INITIALLY DEFERRED"
                            )
                    leading_indexes = [
                        constraint["columns"][0]
                        for constraint in constraints.values()
                        if constraint["columns"]
                        if any(
                            constraint[key]
                            for key in ("index", "unique", "primary_key")
                        )
                    ]
                    if field.db_index and field.column not in leading_indexes:
                        index_name = f"{table}_{field.column}_fk_idx"
                        schema_editor.execute(
                            f"CREATE INDEX {quote(index_name)} ON {quote(table)} "
                            f"({quote(field.column)})"
                        )


class Migration(migrations.Migration):
    dependencies = [
        ("league", "0007_alter_divisions_leagueid_and_more"),
        ("player", "0009_assignments_alter_players_bats_and_more"),
        ("draft", "0007_alter_draftpicks_ownerteam_alter_draftpicks_slotteam"),
        ("stats", "0005_alter_teamresults_unique_together_and_more"),
        ("rotowire", "0002_alter_rotowire_options_alter_rotowiremissing_options"),
    ]

    operations = [migrations.RunPython(reconcile_relationship_indexes)]
