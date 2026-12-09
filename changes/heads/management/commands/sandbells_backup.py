"""manage.py sandbells_backup [--daily] -- one dated copy of the whole
database and the head records into ~/sandbells-backups.

--daily: do nothing if a copy was already made today (UK date).  The
sandbells-backup.timer runs this 10 minutes after boot and every hour, so a
Sandbells that is only switched on now and then still gets one copy per day
it is on."""

from django.core.management.base import BaseCommand, CommandError

from heads import backup
from heads import constants as C


class Command(BaseCommand):
    help = "Back up the Sandbells database and head records (dated copies)."

    def add_arguments(self, parser):
        parser.add_argument("--daily", action="store_true",
                            help="skip if a copy was already made today")

    def handle(self, *args, **opts):
        if opts["daily"] and backup.has_backup_today():
            self.stdout.write("already backed up today: %s" % backup.db_backups()[0])
            return
        try:
            out = backup.make_backup(C.WHY_DAILY if opts["daily"] else C.WHY_MANUAL)
        except backup.BackupError as e:
            raise CommandError(str(e))
        self.stdout.write("database copy: %s" % out["db"])
        self.stdout.write("head records:  %s" % (
            out["records"] or "not made (run manage.py migrate first)"))
