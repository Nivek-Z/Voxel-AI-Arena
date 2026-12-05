from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("arenas", "0004_archive_heavy_builtins")]
    operations = [
        migrations.AddField(
            model_name="arenaversion",
            name="smoke_bot_order",
            field=models.JSONField(default=list, editable=False),
        ),
    ]
