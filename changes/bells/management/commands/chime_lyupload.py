"""Add a tune from a .ly file: check the bars, then build and load it.

  manage.py chime_lyupload tune.ly                 check, then build (a new tune)
  manage.py chime_lyupload tune.ly --check-only    just the plain-words check
  manage.py chime_lyupload tune.ly --replace SLUG  rebuild that tune from this file
  manage.py chime_lyupload tune.ly --new-version SLUG
                                                   a new version of that tune (hidden;
                                                   --show to switch it on)
  manage.py chime_lyupload tune.ly --build-anyway  build although the check found things
  --title "Name" (default: the \\header title, else the file name),
  --include other.ily (an extra file the tune \\includes; repeat it)

It is the same check and the same build as the admin's "Add tune from .ly"
button.  --run-check TOKEN and --run-build TOKEN are what the admin starts in
the background; you do not need them.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from bells import chime_lyupload as up
from bells import chime_rebuild
from bells.models import ChimeTune


class Command(BaseCommand):
    help = "Add a tune from a .ly file (check the bars, then build and load)."

    def add_arguments(self, parser):
        parser.add_argument("ly", nargs="?", help="the tune's .ly file")
        parser.add_argument("--title", default="", help="menu title (default: the \\header title)")
        parser.add_argument("--include", action="append", default=[], metavar="FILE",
                            help="an extra .ly/.ily the tune includes (repeat)")
        parser.add_argument("--replace", metavar="SLUG", help="replace this existing tune")
        parser.add_argument("--new-version", metavar="SLUG",
                            help="add as a new version of this existing tune")
        parser.add_argument("--show", action="store_true", help="show the new tune in the menu")
        parser.add_argument("--hide", action="store_true", help="hide the new tune")
        parser.add_argument("--check-only", action="store_true",
                            help="only check; build nothing")
        parser.add_argument("--build-anyway", action="store_true",
                            help="build although the check found things to look at")
        parser.add_argument("--run-check", metavar="TOKEN", help=argparse_suppress())
        parser.add_argument("--run-build", metavar="TOKEN", help=argparse_suppress())

    def handle(self, *args, **opts):
        if opts["run_check"]:
            data = up.run_check(opts["run_check"])
            self.stdout.write(data.get("state", ""))
            return
        if opts["run_build"]:
            data = up.run_build(opts["run_build"])
            self.stdout.write(data.get("message", ""))
            return
        if not opts["ly"]:
            raise CommandError("give the .ly file to add")
        if opts["replace"] and opts["new_version"]:
            raise CommandError("use --replace or --new-version, not both")
        try:
            token = self._upload(opts)
            report = up.run_check(token)
            self._print_report(report)
            if report.get("state") != up.CHECK_STATE_DONE or not report.get("ok"):
                raise CommandError("the file cannot be built; fix the errors above")
            if opts["check_only"]:
                self.stdout.write("Check only: nothing was written.")
                up.discard_upload(token)
                return
            found = up.read_upload(token)
            title = opts["title"] or found["title"]
            if (report.get("problems") or report.get("off_bells")) and not opts["build_anyway"]:
                raise CommandError(
                    "the check found things to look at (above); fix the file, or "
                    "run again with --build-anyway")
            plan = up.make_plan(token, title, self._choice(title, opts),
                                enable=self._enable(opts))
        except up.UploadError as e:
            raise CommandError(str(e))
        ready, msg = chime_rebuild.rebuild_ready()
        if not ready:
            raise CommandError(msg)
        self.stdout.write("Building “%s” (%s) - this takes a minute or more..." % (
            plan["title"], plan["mode"]))
        data = up.run_build(token)
        row = (data.get("tunes") or [{}])[0]
        if row.get("status") != "ok":
            raise CommandError("%s: %s" % (data.get("message", "failed"), row.get("message", "")))
        self.stdout.write(self.style.SUCCESS("OK, %s" % row.get("message", "")))

    def _upload(self, opts):
        path = Path(opts["ly"])
        try:
            data = path.read_bytes()
        except OSError as e:
            raise CommandError("cannot read %s: %s" % (path, e))
        extras = []
        for name in opts["include"]:
            p = Path(name)
            try:
                extras.append((p.name, p.read_bytes()))
            except OSError as e:
                raise CommandError("cannot read %s: %s" % (p, e))
        return up.create_upload(path.name, data, extras, opts["title"])

    def _choice(self, title, opts):
        matches = up.find_matches(title)
        for flag, kind in (("replace", up.CHOICE_REPLACE), ("new_version", up.CHOICE_NEW)):
            if opts[flag]:
                tune = ChimeTune.objects.filter(slug=opts[flag]).first()
                if tune is None:
                    raise CommandError("no tune with the slug %s" % opts[flag])
                if tune not in matches:
                    matches.append(tune)
                return "%s:%d" % (kind, tune.pk)
        if matches:
            raise CommandError(
                "a tune like this is already there (%s). Add --replace SLUG or "
                "--new-version SLUG." % ", ".join(
                    "%s [%s]" % (t, t.slug) for t in matches))
        return up.CHOICE_CREATE

    def _enable(self, opts):
        if opts["show"]:
            return True
        if opts["hide"]:
            return False
        return None

    def _print_report(self, report):
        if report.get("state") != up.CHECK_STATE_DONE:
            self.stdout.write(report.get("message", "The check did not finish."))
            return
        for e in report["errors"]:
            self.stdout.write(self.style.ERROR("ERROR%s: %s" % (self._at(e), e["words"])))
            if e.get("text"):
                self.stdout.write("      %s" % e["text"])
        for p in report["problems"]:
            self.stdout.write(self.style.WARNING("Problem%s: %s" % (self._at(p), p["words"])))
            if p.get("bar_text"):
                self.stdout.write("      the bar: %s" % p["bar_text"])
            elif p.get("text"):
                self.stdout.write("      %s" % p["text"])
        for o in report.get("off_bells", []):
            self.stdout.write(self.style.WARNING(
                "Not on the 8 bells (%s): %s" % (o["where"], o["name"])))
        if report.get("off_advice"):
            self.stdout.write("      %s" % report["off_advice"])
        s = report.get("summary") or {}
        if s.get("notes"):
            self.stdout.write("%d notes read; %d bar-check problem(s)." % (
                s["notes"], report.get("barchecks", 0)))

    @staticmethod
    def _at(item):
        return (" at line %s" % item["line"]) if item.get("line") else ""


def argparse_suppress():
    import argparse
    return argparse.SUPPRESS
