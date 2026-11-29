from django.db import migrations


def archive_heavy_arenas(apps, schema_editor):
    Arena = apps.get_model("arenas", "Arena")
    Arena.objects.using(schema_editor.connection.alias).filter(
        slug__in=("battle", "bridge"), status="published",
    ).update(status="archived")


class Migration(migrations.Migration):
    dependencies = [("arenas", "0003_arenaversion_sample_replays")]

    operations = [migrations.RunPython(archive_heavy_arenas, migrations.RunPython.noop)]
