"""manage.py sandbells_restore_db FILE -- put a whole-database copy back.

Stop Sandbells first (gunicorn and the ingest services) so nothing writes
while the copy goes in.  Before replacing anything this makes a dated
"before-restore" copy of the database as it is now, so the restore can
itself be undone.  Asks you to type RESTORE unless --yes."""

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from heads import backup

CONFIRM_WORD = "RESTORE"


class Command(BaseCommand):
    help = "Replace the Sandbells database with a backup copy (saves the current one first)."

    def add_arguments(self, parser):
        parser.add_argument("file", help="a sandbells-db-*.sqlite3.gz (or .sqlite3) copy")
        parser.add_argument("--yes", action="store_true", help="do not ask")

    def handle(self, *args, **opts):
        try:
            tmp = backup.check_copy(opts["file"])
        except backup.BackupError as e:
            raise CommandError(str(e))
        tmp.unlink()
        self.stdout.write("%s is a good Sandbells database copy." % opts["file"])
        if not opts["yes"]:
            answer = input("This REPLACES the whole database (a copy of it is saved first).\n"
                           "Type %s to go on: " % CONFIRM_WORD)
            if answer.strip() != CONFIRM_WORD:
                raise CommandError("not restored: nothing was changed")
        try:
            safety = backup.restore_db(opts["file"])
        except backup.BackupError as e:
            raise CommandError(str(e))
        self.stdout.write("the database as it was is saved in %s" % safety["db"])
        call_command("migrate", interactive=False, verbosity=0)
        self.stdout.write("restored from %s; start Sandbells again" % opts["file"])
