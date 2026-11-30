"""Rebuild tune sheets from each ChimeTune's stored .ly (LilyPond on this Pi).

    python manage.py chime_rebuild --all
    python manage.py chime_rebuild god-rest the-bells-of-st-marys

The admin "Rebuild all tunes" button starts this same command in the
background.  The desk-Pi ly2chime + copy + chime_load path remains a
fallback when LilyPond is not installed here.
"""

from django.core.management.base import BaseCommand, CommandError

from bells import chime_rebuild


class Command(BaseCommand):
    help = "Rebuild Chimes sheets from each tune's stored .ly, keeping the slugs."

    def add_arguments(self, parser):
        parser.add_argument(
            "slugs", nargs="*",
            help="tune slugs to rebuild (default: all tunes with a stored .ly, with --all)")
        parser.add_argument(
            "--all", action="store_true",
            help="rebuild every tune that has a stored .ly")

    def handle(self, *args, **opts):
        slugs = list(opts.get("slugs") or [])
        if slugs and opts.get("all"):
            raise CommandError("give either --all or a list of slugs, not both")
        if not slugs and not opts.get("all"):
            raise CommandError("give --all, or one or more tune slugs")
        ready, msg = chime_rebuild.rebuild_ready()
        if not ready:
            raise CommandError(msg)
        data = chime_rebuild.run_job(None if opts.get("all") else slugs)
        failed = [r for r in data.get("tunes") or [] if r.get("status") == chime_rebuild.TUNE_FAILED]
        self.stdout.write(data.get("message") or "finished")
        for row in data.get("tunes") or []:
            self.stdout.write("  %s  %s  %s" % (
                (row.get("status") or "").upper(),
                row.get("slug") or "",
                row.get("message") or ""))
        if failed:
            raise CommandError("%d tune(s) failed" % len(failed))
