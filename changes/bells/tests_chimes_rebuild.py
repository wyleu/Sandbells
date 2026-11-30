"""Admin and CLI rebuild of stored .ly masters (no LilyPond run in these tests),
and install step 22 (LilyPond 2.24): bash -n and a stubbed sandbox, nothing
installed on the host.  Step-22 tests live here so the patch does not need
changes/bells/tests_chimes_install.py (that module is missing on some kiosks).
"""

import io
import os
import re
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from bells import chime_rebuild
from bells.models import ChimeTune
from bells.tests_chimes import ChimesRootMixin


ADMIN_PW = "pw-for-tests-only"
TINY_LY = '\\version "2.24.0"\n{ c\'1 }\n'


def _ready_ok(_self=None):
    return True, "LilyPond 2.24.4"


class RebuildReadyTests(ChimesRootMixin, TestCase):
    def test_parse_lilypond_version(self):
        self.assertEqual(
            chime_rebuild.parse_lilypond_version("GNU LilyPond 2.24.4 (running Guile 2.2)\n"),
            (2, 24, 4))
        self.assertEqual(
            chime_rebuild.parse_lilypond_version("GNU LilyPond 2.22.0\n"),
            (2, 22, 0))
        self.assertIsNone(chime_rebuild.parse_lilypond_version("not lilypond"))

    def test_missing_lilypond_is_not_ready(self):
        with mock.patch("bells.chime_rebuild.shutil.which", return_value=None), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LILYPOND", None)
            ok, msg = chime_rebuild.lilypond_ready()
        self.assertFalse(ok)
        self.assertIn("22-lilypond.sh", msg)

    def test_old_lilypond_is_not_ready(self):
        with mock.patch("bells.chime_rebuild.lilypond_version", return_value=(2, 22, 1)), \
             mock.patch("bells.chime_rebuild.shutil.which", return_value="/usr/bin/lilypond"):
            ok, msg = chime_rebuild.lilypond_ready()
        self.assertFalse(ok)
        self.assertIn("2.22.1", msg)
        self.assertIn("22-lilypond.sh", msg)

    def test_lilypond_224_is_ready(self):
        with mock.patch("bells.chime_rebuild.lilypond_version", return_value=(2, 24, 4)), \
             mock.patch("bells.chime_rebuild.shutil.which", return_value="/usr/bin/lilypond"):
            ok, msg = chime_rebuild.lilypond_ready()
        self.assertTrue(ok)
        self.assertIn("2.24.4", msg)

    def test_rebuild_ready_needs_poppler_too(self):
        with mock.patch("bells.chime_rebuild.lilypond_ready", return_value=(True, "LilyPond 2.24.4")), \
             mock.patch("bells.chime_rebuild.poppler_ready",
                        return_value=(False, "pdftoppm is not installed")):
            ok, msg = chime_rebuild.rebuild_ready()
        self.assertFalse(ok)
        self.assertIn("pdftoppm", msg)


class RebuildJobTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.carol = self._tune_with_ly("Carol", "god-rest", order=3, enable=True)
        self.mary = self._tune_with_ly("St Marys", "the-bells-of-st-marys", order=4, enable=False)
        self.pdf_only = ChimeTune.objects.create(title="PDF only", slug="pdf-only", order=5)

    def _tune_with_ly(self, title, slug, **kw):
        t = ChimeTune(title=title, slug=slug, song_version=1, **kw)
        t.save(render=False)
        t.ly.save("source.ly", ContentFile(TINY_LY.encode()), save=True)
        return t

    def test_run_job_records_ok_and_failed_and_keeps_slugs(self):
        def fake_one(tune):
            if tune.slug == "god-rest":
                return True, "rebuilt, slug god-rest kept"
            return False, "lilypond exploded"

        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.rebuild_one", side_effect=fake_one):
            data = chime_rebuild.run_job(None)

        self.assertEqual(data["state"], chime_rebuild.STATE_FINISHED)
        by_slug = {r["slug"]: r for r in data["tunes"]}
        self.assertEqual(by_slug["god-rest"]["status"], "ok")
        self.assertEqual(by_slug["the-bells-of-st-marys"]["status"], "failed")
        self.assertEqual(by_slug["pdf-only"]["status"], "skipped")
        self.assertEqual(ChimeTune.objects.get(pk=self.carol.pk).slug, "god-rest")
        self.assertEqual(ChimeTune.objects.get(pk=self.mary.pk).slug, "the-bells-of-st-marys")
        self.assertIn("1 OK, 1 FAILED", data["message"])
        self.assertIn("1 skipped", data["message"])
        status = chime_rebuild.read_status()
        self.assertEqual(status["state"], "finished")
        self.assertTrue(chime_rebuild.log_tail())

    def test_run_job_missing_slug_is_failed(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.rebuild_one", return_value=(True, "ok")):
            data = chime_rebuild.run_job(["no-such-tune"])
        self.assertEqual(data["tunes"][0]["status"], "failed")
        self.assertIn("no tune with this slug", data["tunes"][0]["message"])

    def test_start_job_returns_quickly_and_spawns_a_session(self):
        seen = {}

        def fake_popen(cmd, **kw):
            seen["cmd"] = cmd
            seen["kw"] = kw
            time.sleep(0.2)  # a slow spawn is still not a LilyPond run
            return SimpleNamespace(pid=4242)

        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.subprocess.Popen", side_effect=fake_popen):
            started_at = time.monotonic()
            started, msg = chime_rebuild.start_job(None)
            elapsed = time.monotonic() - started_at
        self.assertTrue(started, msg)
        self.assertLess(elapsed, 2.0)
        self.assertTrue(seen["kw"].get("start_new_session"))
        self.assertIn("chime_rebuild", seen["cmd"])
        self.assertIn("--all", seen["cmd"])
        self.assertEqual(chime_rebuild.read_status()["pid"], 4242)

    def test_start_job_refuses_a_second_start(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.job_is_running", return_value=True):
            started, msg = chime_rebuild.start_job(None)
        self.assertFalse(started)
        self.assertIn("already running", msg)

    def test_start_job_refuses_when_lilypond_is_missing(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready",
                        return_value=(False, chime_rebuild.MISSING_LILYPOND)), \
             mock.patch("bells.chime_rebuild.subprocess.Popen") as popen:
            started, msg = chime_rebuild.start_job(None)
        self.assertFalse(started)
        self.assertIn("22-lilypond.sh", msg)
        popen.assert_not_called()

    def test_rebuild_one_passes_slug_title_version_allow_and_keeps_order(self):
        captured = {}

        def fake_run(cmd, **kw):
            captured["cmd"] = cmd
            out = Path(cmd[cmd.index("-o") + 1])
            (out / "god-rest.chime.zip").write_bytes(b"PK\x00")
            return SimpleNamespace(returncode=0, stdout="built\n", stderr="")

        def fake_load(name, path, **opts):
            captured["load"] = (name, path, opts)

        # chime_build_path is checked with is_file(); point at a real file.
        fake_build = Path(self.root) / "chime-build"
        fake_build.write_text("#!/bin/sh\n")
        with mock.patch("bells.chime_rebuild.subprocess.run", side_effect=fake_run), \
             mock.patch("bells.chime_rebuild.call_command", side_effect=fake_load), \
             mock.patch("bells.chime_rebuild.chime_build_path", return_value=fake_build):
            ok, message = chime_rebuild.rebuild_one(self.carol)

        self.assertTrue(ok, message)
        cmd = [str(c) for c in captured["cmd"]]
        self.assertIn("--slug", cmd)
        self.assertEqual(cmd[cmd.index("--slug") + 1], "god-rest")
        self.assertEqual(cmd[cmd.index("--title") + 1], "Carol")
        self.assertEqual(cmd[cmd.index("--song-version") + 1], "1")
        self.assertIn("--allow", cmd)
        name, _path, opts = captured["load"]
        self.assertEqual(name, "chime_load")
        self.assertEqual(opts["title"], "Carol")
        self.assertEqual(opts["song_version"], 1)
        self.assertEqual(opts["order"], 3)
        self.assertEqual(opts["disable"], False)
        self.assertIn("slug god-rest kept", message)

    def test_command_requires_all_or_slugs(self):
        with self.assertRaises(CommandError):
            call_command("chime_rebuild")

    def test_command_reports_failures(self):
        data = {
            "message": "Finished: 0 OK, 1 FAILED.",
            "tunes": [{"status": "failed", "slug": "god-rest", "message": "boom"}],
        }
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.run_job", return_value=data):
            out = io.StringIO()
            with self.assertRaises(CommandError):
                call_command("chime_rebuild", "--all", stdout=out)
        self.assertIn("FAILED", out.getvalue())


class RebuildAdminTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        User.objects.create_superuser("admin", "a@example.invalid", ADMIN_PW)
        self.client.login(username="admin", password=ADMIN_PW)
        self.tune = ChimeTune(title="Carol", slug="god-rest", order=3)
        self.tune.save(render=False)
        self.tune.ly.save("source.ly", ContentFile(TINY_LY.encode()), save=True)

    def test_changelist_shows_the_big_button(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            r = self.client.get(reverse("admin:bells_chimetune_changelist"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Rebuild all tunes")
        self.assertContains(r, reverse("admin:bells_chimetune_rebuild_all"))
        self.assertContains(r, "Rebuild status")

    def test_changelist_explains_when_lilypond_is_missing(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready",
                        return_value=(False, chime_rebuild.MISSING_LILYPOND)):
            r = self.client.get(reverse("admin:bells_chimetune_changelist"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "22-lilypond.sh")
        self.assertContains(r, "Rebuild all tunes")  # heading still there

    def test_post_rebuild_all_returns_quickly_and_does_not_build(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.start_job",
                        return_value=(True, "The rebuild has started.")) as start, \
             mock.patch("bells.chime_rebuild.rebuild_one") as build:
            started_at = time.monotonic()
            r = self.client.post(reverse("admin:bells_chimetune_rebuild_all"))
            elapsed = time.monotonic() - started_at
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, reverse("admin:bells_chimetune_rebuild_status"))
        self.assertLess(elapsed, 2.0)
        start.assert_called_once_with(None)
        build.assert_not_called()

    def test_post_rebuild_one_starts_just_that_slug(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.start_job",
                        return_value=(True, "The rebuild has started.")) as start:
            r = self.client.post(
                reverse("admin:bells_chimetune_rebuild_one", args=[self.tune.pk]))
        self.assertEqual(r.status_code, 302)
        start.assert_called_once_with(["god-rest"])

    def test_status_page_shows_ok_and_failed(self):
        chime_rebuild.write_status({
            "state": "finished",
            "started_at": "2026-11-30T15:00:00+00:00",
            "finished_at": "2026-11-30T15:02:00+00:00",
            "pid": None,
            "command": "all",
            "message": "Finished: 1 OK, 1 FAILED.",
            "tunes": [
                {"slug": "god-rest", "title": "Carol", "status": "ok",
                 "message": "rebuilt, slug god-rest kept", "seconds": 12.0},
                {"slug": "other", "title": "Other", "status": "failed",
                 "message": "lilypond exploded", "seconds": 3.0},
            ],
        })
        r = self.client.get(reverse("admin:bells_chimetune_rebuild_status"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "OK")
        self.assertContains(r, "FAILED")
        self.assertContains(r, "god-rest")
        self.assertContains(r, "lilypond exploded")
        self.assertNotContains(r, 'http-equiv="refresh"')

    def test_status_page_refreshes_while_running(self):
        with mock.patch("bells.chime_rebuild.job_is_running", return_value=True):
            chime_rebuild.write_status({
                "state": "running", "started_at": "now", "finished_at": None,
                "pid": os.getpid(), "command": "all", "message": "Building…",
                "tunes": [{"slug": "god-rest", "title": "Carol", "status": "running",
                           "message": "Building…", "seconds": None}],
            })
            r = self.client.get(reverse("admin:bells_chimetune_rebuild_status"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'http-equiv="refresh"')

    def test_get_rebuild_all_is_not_allowed(self):
        r = self.client.get(reverse("admin:bells_chimetune_rebuild_all"))
        self.assertEqual(r.status_code, 405)

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        r = self.client.get(reverse("admin:bells_chimetune_rebuild_status"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("login", r.url)



# Install step 22 lives here (not in tests_chimes_install.py) so a checkout
# without that older module can still test the LilyPond step.
REPO = Path(__file__).resolve().parents[2]
STEP22 = REPO / "install-steps" / "22-lilypond.sh"
SANDBOX22 = REPO / "install-steps" / "tests" / "test-22-lilypond.sh"


class LilypondInstallStepTests(SimpleTestCase):
    def test_executable_and_syntax(self):
        self.assertTrue(STEP22.is_file())
        self.assertTrue(os.access(STEP22, os.X_OK))
        self.assertEqual(subprocess.run(["bash", "-n", str(STEP22)], check=False).returncode, 0)

    def test_named_constants_and_version_gate(self):
        text = STEP22.read_text()
        self.assertIn("REQUIRED_PACKAGES=", text)
        self.assertIn("lilypond", text)
        self.assertIn("fonts-texgyre", text)
        self.assertIn("LILYPOND_MIN_MAJOR=2", text)
        self.assertIn("LILYPOND_MIN_MINOR=24", text)
        self.assertIn("lilypond_version_ok", text)
        self.assertIn("candidate_lilypond_version", text)
        self.assertIn("Bookworm", text)
        self.assertIn("will not install", text)
        self.assertIn("--no-install-recommends", text)
        self.assertIn("does not edit /etc/sandbells/settings.json", text.lower())
        # lilypond-doc is large; the comment may mention it, but it must
        # not appear on a line that is not a comment.
        self.assertIn("lilypond-doc is large and is not installed", text)
        code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        self.assertNotIn("lilypond-doc", code)
        self.assertIsNone(re.search(
            r"""(?:\bcp\b|\binstall\b|\btee\b|\bsed\b|\bjq\b)\s+[^
]*settings\.json""",
            text,
        ))

    def test_sandbox_with_stubbed_apt(self):
        self.assertTrue(os.access(SANDBOX22, os.X_OK))
        p = subprocess.run(
            ["bash", str(SANDBOX22)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
