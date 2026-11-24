# Sandchime: earlier .ly versions (revert) and the sha of the .ly the sheet
# was made from.

import bells.chimes
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def built_from_current(apps, schema_editor):
    """Tunes loaded before this: their sheet was made from the stored .ly."""
    ChimeTune = apps.get_model("bells", "ChimeTune")
    for tune in ChimeTune.objects.exclude(ly_sha256=""):
        tune.ly_built_sha256 = tune.ly_sha256
        tune.save(update_fields=["ly_built_sha256"])


class Migration(migrations.Migration):

    dependencies = [
        ('bells', '0008_chimetune_ly'),
    ]

    operations = [
        migrations.AddField(
            model_name='chimetune',
            name='ly_built_sha256',
            field=models.CharField(blank=True, editable=False, help_text="sha256 of the .ly the sheet, MIDI and note map were made from (the bundle's); differs from ly_sha256 after a revert", max_length=64),
        ),
        migrations.CreateModel(
            name='ChimeLyVersion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('file', models.FileField(max_length=255, storage=bells.chimes.ChimeStorage(), upload_to=bells.chimes.ly_history_upload_to)),
                ('sha256', models.CharField(max_length=64)),
                ('saved_at', models.DateTimeField(default=django.utils.timezone.now, help_text='When it stopped being the current .ly')),
                ('note', models.CharField(blank=True, max_length=200)),
                ('tune', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='ly_versions', to='bells.chimetune')),
            ],
            options={
                'verbose_name': 'earlier LilyPond version',
                'ordering': ['-saved_at', '-pk'],
            },
        ),
        migrations.RunPython(built_from_current, migrations.RunPython.noop),
    ]
