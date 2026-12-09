"""manage.py sandbells_import_heads FILE.json -- add head records from a
sandbells-heads-*.json file.  Adds only rows that are not already there;
never changes or removes a row (the page's "Add records from a file")."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from heads import records


class Command(BaseCommand):
    help = "Add head records from a file (nothing already there is changed)."

    def add_arguments(self, parser):
        parser.add_argument("file")

    def handle(self, *args, **opts):
        try:
            rep = records.add_from_bytes(Path(opts["file"]).read_bytes())
        except (OSError, records.RecordsError) as e:
            raise CommandError(str(e))
        for name, n in rep["tables"].items():
            self.stdout.write("%-20s added %d, already there %d" % (name, n["added"], n["already"]))
        for name in rep["left_out"]:
            self.stdout.write("%-20s not on this Sandbells, left out" % name)
