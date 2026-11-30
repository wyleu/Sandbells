"""manage.py chime_ly_revert SLUG [VERSION]

List a tune's earlier .ly versions (no VERSION), or make one of them the
current .ly again (VERSION = the number in the list).  The .ly it replaces
is kept as an earlier version too, so a revert can itself be undone.

The sheet pictures, MIDI and note map are NOT remade by this command.
On sandbells2, use Rebuild this tune in the Django admin (or
manage.py chime_rebuild SLUG) once LilyPond 2.24 is installed.  Or build
the bundle again on the desk Pi (raspberrypi) and load it with chime_load."""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from bells import chime_marker
from bells.models import ChimeLyVersion, ChimeTune, CHIME_LY_TIME_FORMAT

REBUILD_NOTE = ("The pictures, MIDI and note map were not remade.  "
                "Use Rebuild this tune in the Django admin, or manage.py chime_rebuild, "
                "or rebuild the bundle on raspberrypi and load it again.")


class Command(BaseCommand):
    help = "List or put back an earlier .ly version of a Chimes tune."

    def add_arguments(self, parser):
        parser.add_argument("slug", help="the tune's slug (its page address, e.g. little-donkey)")
        parser.add_argument("version", nargs="?", type=int,
                            help="the version number from the list; leave out to list")

    def handle(self, *args, **opts):
        tune = ChimeTune.objects.filter(slug=opts["slug"]).first()
        if tune is None:
            raise CommandError("no tune with slug %r (see the Chimes admin)" % opts["slug"])
        if opts["version"] is None:
            return self._list(tune)
        version = ChimeLyVersion.objects.filter(tune=tune, pk=opts["version"]).first()
        if version is None:
            raise CommandError("%s has no earlier version %d; run without a number to list them"
                               % (tune.slug, opts["version"]))
        if not tune.revert_ly(version):
            self.stdout.write("version %d is already the current .ly; nothing changed" % version.pk)
            return
        self.stdout.write("%s: version %d (saved %s) is the current .ly again; the one it "
                          "replaced is kept as an earlier version." % (
                              tune.title, version.pk,
                              timezone.localtime(version.saved_at).strftime(CHIME_LY_TIME_FORMAT)))
        self.stdout.write(REBUILD_NOTE)

    def _list(self, tune):
        current = tune.ly_marker()
        self.stdout.write("%s (%s)" % (tune.title, tune.slug))
        if tune.ly:
            self.stdout.write("  current .ly  sha256 %s  %s" % (
                tune.ly_sha256[:8], chime_marker.describe(current or {})))
        else:
            self.stdout.write("  no current .ly")
        versions = list(tune.ly_versions.all())
        if not versions:
            self.stdout.write("  no earlier versions")
            return
        for v in versions:
            self.stdout.write("  %4d  saved %s  sha256 %s  %s%s" % (
                v.pk, timezone.localtime(v.saved_at).strftime(CHIME_LY_TIME_FORMAT),
                v.sha256[:8], "Sandchime" if v.marker()["ours"] else "foreign",
                "  (%s)" % v.note if v.note else ""))
        self.stdout.write("Put one back with:  manage.py chime_ly_revert %s NUMBER" % tune.slug)
