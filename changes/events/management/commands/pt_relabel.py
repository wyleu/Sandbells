"""manage.py pt_relabel --from ... --to ... --location tower [--dry-run]

Correct the location of existing light readings.  Times are UK local time.
--from is included; --to is not.  Only PtSample.location changes: the current
rig location and its history stay as they are.
"""

from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from events import constants as C
from events import localtime
from events.models import PtSample


def parse_time(text):
    for fmt in C.PT_RELABEL_TIME_FORMATS:
        try:
            parsed = datetime.strptime(text.strip(), fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=localtime.display_tz())
    raise CommandError(
        "not a UK date or time: %r (use 2027-01-01 or \"2027-01-01 18:30\")" % text)


class Command(BaseCommand):
    help = ("Relabel light readings from --from (included) to --to (not included) "
            "as tower or desk. Times are UK local time.")

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="start", required=True,
                            help='first time, UK: 2027-01-01 or "2027-01-01 18:30"')
        parser.add_argument("--to", dest="end", required=True,
                            help="end time, UK; readings at this time are not changed")
        parser.add_argument("--location", required=True, choices=C.PT_LOCATION_KEYS)
        parser.add_argument("--dry-run", action="store_true",
                            help="show the readings that would change, without changing them")

    def handle(self, *args, **opts):
        start = parse_time(opts["start"])
        end = parse_time(opts["end"])
        if start >= end:
            raise CommandError("--from must be before --to")
        location = opts["location"]
        with transaction.atomic():
            rows = (PtSample.objects.filter(at__gte=start, at__lt=end)
                    .exclude(location=location).order_by("at", "id"))
            if opts["dry_run"]:
                count = 0
                for s in rows:
                    self.stdout.write("%s  channel %s  %s -> %s" % (
                        s.at.astimezone(localtime.display_tz()).strftime(C.PT_RELABEL_SHOW_FORMAT),
                        s.channel, C.PT_LOCATION_LABELS.get(s.location, s.location),
                        C.PT_LOCATION_LABELS[location]))
                    count += 1
            else:
                count = rows.update(location=location)
        self.stdout.write("%s %d light reading(s) to %s (%s up to, but not including, %s UK time)." % (
            "Would relabel" if opts["dry_run"] else "Relabelled",
            count, C.PT_LOCATION_LABELS[location],
            start.strftime(C.PT_RELABEL_SHOW_FORMAT),
            end.strftime(C.PT_RELABEL_SHOW_FORMAT)))
