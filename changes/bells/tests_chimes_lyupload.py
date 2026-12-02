"""Add a tune from a .ly file: the plain-words check report, the choice
(replace / new version), the detached check and build jobs, the admin pages and
the chime_lyupload command.  Everything is stubbed except one real build at
the end, which is skipped where LilyPond or pdftoppm is missing."""

import io
import json
import os
import shutil
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse

from bells import chime_lyupload as up
from bells import chime_rebuild
from bells.models import ChimeTune
from bells.tests_chimes import ChimesRootMixin

ADMIN_PW = "pw-for-tests-only"
NEEDS_REAL = unittest.skipUnless(
    shutil.which("lilypond") and shutil.which("pdftoppm"),
    "LilyPond and pdftoppm are needed for the real build")
PLAIN_LY = ('\\version "2.24.0"\n\\language "english"\n\\header { title = "Tiny Tune" }\n'
            "\\relative c'' { \\time 4/4 f4 e d c | bf a g f | f1 | }\n")

SOURCE = ('\\version "2.24.0"\n\\header { title = "Song" }\n'
          "melody = { \\time 3/4 c4 d e | \\time 4/4 r4 d'8 c'8 c'8 a4 | f8  g4 | }\n"
          "f g a\n")
COL = SOURCE.splitlines()[2].index("a4 |") + 2 + 3     # just after the | that follows a4

# What ly2chime --check-only prints (a decorated file repeats step 1's warnings).
REPORT = """\
ly2chime: /tmp/x/song.ly
step 1: LilyPond reads song.ly as it is ...
  warning, line 3, column %(col)d: a bar check | is not on a bar line (LilyPond: barcheck failed at: 7/8)
      3 | r4 d'8 c'8 c'8 a4 | f8  g4 |
  warning, line 3, column %(col)d: a bar check | is not on a bar line (LilyPond: barcheck failed at: 7/8)
      3 | r4 d'8 c'8 c'8 a4 | f8  g4 |
  OK (2 warning(s))
step 2: LilyPond reads the music and lists every note ...
  warning, line 3, column %(col)d: a bar check | is not on a bar line (LilyPond: barcheck failed at: 7/8)
      3 | r4 d'8 c'8 c'8 a4 | f8  g4 |
  warning, bar 2 beat 1, line 4, column 3: F#4 is not spelled like its bell
  47 notes, 2 warning(s), tune: melody, title: Song
  folded -12 semitones into the tower range (F4 E4 D4 C4 Bb3 A3 G3 F3)
NOT ON THE 8 BELLS (2 notes):
  bar 5 beat 2, line 9, column 4: B5
  bar 6 beat 1, line 10, column 2: C6
    advice: lower the tune by an octave
check only: song.ly is fine for ly2chime; nothing written
""" % {"col": COL}
ERROR_REPORT = """\
ly2chime: /tmp/x/bad.ly
step 1: LilyPond reads bad.ly as it is ...
  ERROR, line 2, column 5: a } that closes nothing (LilyPond: unbalanced braces)
      2 | c4 d }
  failed
"""


def _ready_ok(_self=None):
    return True, "LilyPond 2.24.4"


class WordsTests(unittest.TestCase):
    def test_beats_words(self):
        self.assertEqual(up.beats_words(Fraction(1)), "1 beat")
        self.assertEqual(up.beats_words(Fraction(7, 2)), "3½ beats")
        self.assertEqual(up.beats_words(Fraction(1, 2)), "½ beat")
        self.assertEqual(up.beats_words(Fraction(5, 4)), "1¼ beats")

    def test_barcheck_words_short_or_long(self):
        words = up.barcheck_words(Fraction(7, 8), (4, 4))
        self.assertIn("3½ beats after the start of a 4/4 bar", words)
        self.assertIn("½ beat too short", words)
        self.assertIn("3½ beats too long", words)

    def test_barcheck_words_other_time(self):
        words = up.barcheck_words(Fraction(1, 2), (6, 4))
        self.assertIn("2 beats after the start of a 6/4 bar", words)
        self.assertIn("4 beats too short", words)

    def test_time_signature_follows_the_file(self):
        self.assertEqual(up.time_signature_at(SOURCE, 3, 8), (4, 4))
        self.assertEqual(up.time_signature_at(SOURCE, 3, 25), (3, 4))
        self.assertEqual(up.time_signature_at(SOURCE, 3, COL), (4, 4))
        self.assertEqual(up.time_signature_at("c4 d4 |\n", 1, 8), (4, 4))
        self.assertEqual(up.time_signature_at("% \\time 2/2\nc4\n", 2, 3), (4, 4))

    def test_header_title(self):
        self.assertEqual(up.header_title(SOURCE), "Song")
        self.assertEqual(up.header_title('title = "outside"\n'), "")
        self.assertEqual(up.header_title('\\header { title = "A \\"B\\" C" }'), 'A "B" C')

    def test_title_from_name(self):
        self.assertEqual(up.title_from_name("father-christmas.ly"), "Father Christmas")


class ParseReportTests(unittest.TestCase):
    def test_prefers_step_two_and_dedupes(self):
        r = up.parse_report(REPORT, "", 0, SOURCE)
        self.assertTrue(r["ok"])
        self.assertEqual(r["errors"], [])
        kinds = [p["kind"] for p in r["problems"]]
        self.assertEqual(kinds, ["barcheck", "spelling"])
        self.assertEqual(r["barchecks"], 1)

    def test_barcheck_in_plain_words_with_line_and_bar(self):
        r = up.parse_report(REPORT, "", 0, SOURCE)
        bc = r["problems"][0]
        self.assertEqual((bc["line"], bc["col"]), (3, COL))
        self.assertIn("3½ beats after the start of a 4/4 bar", bc["words"])
        self.assertEqual(bc["bar_text"], "\\time 4/4 r4 d'8 c'8 c'8 a4")
        self.assertIn("r4 d'8", bc["text"])

    def test_notes_and_off_bells(self):
        r = up.parse_report(REPORT, "", 0, SOURCE)
        self.assertEqual(r["summary"]["notes"], 47)
        self.assertEqual(r["summary"]["title"], "Song")
        self.assertEqual(r["summary"]["fold"], -12)
        self.assertEqual([o["name"] for o in r["off_bells"]], ["B5", "C6"])
        self.assertEqual(r["off_bells"][0]["line"], 9)
        self.assertEqual(r["off_advice"], "lower the tune by an octave")

    def test_error_means_not_ok(self):
        r = up.parse_report(ERROR_REPORT, "ly2chime: bad.ly: LilyPond cannot read it\n", 1, SOURCE)
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["errors"]), 1)
        self.assertEqual(r["errors"][0]["line"], 2)
        self.assertIn("closes nothing", r["errors"][0]["words"])

    def test_failure_without_a_line_uses_stderr(self):
        r = up.parse_report("", "ly2chime: song.ly: no music found\n", 1, SOURCE)
        self.assertFalse(r["ok"])
        self.assertIn("no music found", r["errors"][0]["words"])

    def test_missing_include_is_explained(self):
        out = ("step 1: LilyPond reads a.ly as it is ...\n"
               "  ERROR, line 4, column 1: cannot find file (LilyPond: cannot find file: `mine.ily')\n"
               "      4 | \\include \"mine.ily\"\n")
        r = up.parse_report(out, "", 1, SOURCE)
        self.assertIn("mine.ily", r["errors"][0]["words"])
        self.assertIn("extra file", r["errors"][0]["words"])


class StoreTests(ChimesRootMixin, TestCase):
    def test_create_upload_keeps_files_and_prefills_the_title(self):
        token = up.create_upload("song.ly", PLAIN_LY.encode(), [("mine.ily", b"x = 1\n")])
        self.assertTrue(up.valid_token(token))
        info = up.read_upload(token)
        self.assertEqual(info["title"], "Tiny Tune")
        self.assertEqual(info["extras"], ["mine.ily"])
        self.assertEqual((up.upload_dir(token) / "song.ly").read_text(), PLAIN_LY)

    def test_typed_title_wins_and_name_is_the_last_resort(self):
        t1 = up.create_upload("song.ly", PLAIN_LY.encode(), title="  My   Name ")
        self.assertEqual(up.read_upload(t1)["title"], "My Name")
        t2 = up.create_upload("old-bells.ly", b'\\version "2.24.0"\n{ c\' }\n')
        self.assertEqual(up.read_upload(t2)["title"], "Old Bells")

    def test_refusals_are_plain(self):
        for name, data, word in [
                ("song.txt", b"{ c' }", "ends in .ly"),
                ("song.ly", b"", "empty"),
                ("song.ly", b"x" * (up.MAX_LY_BYTES + 1), "too big"),
                ("song.ly", b"\xff\xfe\x00{", "not a text file"),
                ("song.ly", "\\version \"2.24.0\"\n#(system \"rm -rf x\")\n".encode(), "runs programs"),
                ("song.ly", b"\xe9 { c' }", "UTF-8")]:
            with self.subTest(name=name, word=word):
                with self.assertRaises(up.UploadError) as cm:
                    up.create_upload(name, data)
                self.assertIn(word, str(cm.exception))

    def test_token_cannot_climb_out(self):
        for bad in ("../x", "abc", "G" * 16, "", None):
            with self.assertRaises(up.UploadError):
                up.upload_dir(bad)

    def test_old_uploads_are_purged(self):
        token = up.create_upload("song.ly", PLAIN_LY.encode())
        old = up.upload_dir(token)
        long_ago = os.stat(old).st_mtime - (up.KEEP_DAYS + 1) * 86400
        os.utime(old, (long_ago, long_ago))
        up.create_upload("other.ly", PLAIN_LY.encode())
        self.assertFalse(old.exists())


def _tune(title, slug, version=1, order=7, enable=True):
    t = ChimeTune(title=title, slug=slug, song_version=version, order=order, enable=enable)
    t.save(render=False)
    t.ly.save("source.ly", ContentFile(b'\\version "2.24.0"\n{ c\'1 }\n'), save=True)
    return t


class PlanTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.token = up.create_upload("song.ly", PLAIN_LY.encode())

    def test_new_tune_defaults(self):
        plan = up.make_plan(self.token, "Brand New", "create")
        self.assertEqual((plan["mode"], plan["title"], plan["song_version"], plan["slug"]),
                         ("create", "Brand New", 1, "brand-new"))
        self.assertTrue(plan["enable"])
        self.assertEqual(plan["order"], 100)
        self.assertFalse(up.make_plan(self.token, "Brand New", "create", enable=False)["enable"])
        self.assertEqual(up.read_plan(self.token)["title"], "Brand New")

    def test_a_match_must_be_answered(self):
        _tune("Gaudete", "gaudete")
        with self.assertRaises(up.UploadError) as cm:
            up.make_plan(self.token, "gaudete", "create")
        self.assertIn("already there", str(cm.exception))
        self.assertEqual([t.slug for t in up.find_matches("GAUDETE")], ["gaudete"])
        self.assertEqual([t.slug for t in up.find_matches("Gaudete!")], ["gaudete"])

    def test_replace_keeps_title_version_order_slug_and_enable(self):
        t = _tune("Gaudete", "gaudete", order=3, enable=False)
        plan = up.make_plan(self.token, "gaudete", "replace:%d" % t.pk, enable=True)
        self.assertEqual((plan["title"], plan["song_version"], plan["order"],
                          plan["enable"], plan["slug"]), ("Gaudete", 1, 3, False, "gaudete"))

    def test_new_version_is_the_next_number_and_hidden(self):
        t = _tune("Gaudete", "gaudete", order=3)
        _tune("Gaudete", "gaudete-v2", version=2, order=3)
        plan = up.make_plan(self.token, "Gaudete", "new:%d" % t.pk)
        self.assertEqual((plan["title"], plan["song_version"], plan["order"], plan["enable"]),
                         ("Gaudete", 3, 3, False))
        self.assertEqual(plan["slug"], "gaudete-v3")
        self.assertTrue(up.make_plan(self.token, "Gaudete", "new:%d" % t.pk, enable=True)["enable"])

    def test_choice_of_an_unrelated_tune_is_refused(self):
        _tune("Gaudete", "gaudete")
        other = _tune("Other", "other")
        with self.assertRaises(up.UploadError):
            up.make_plan(self.token, "Gaudete", "replace:%d" % other.pk)

    def test_blank_title_is_refused(self):
        with self.assertRaises(up.UploadError):
            up.make_plan(self.token, "  !!  ", "create")


class JobTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.token = up.create_upload("song.ly", PLAIN_LY.encode())

    def test_start_check_is_detached_and_records_the_pid(self):
        seen = {}

        def fake_popen(cmd, **kw):
            seen.update(cmd=cmd, kw=kw)
            return SimpleNamespace(pid=4242)

        with mock.patch("bells.chime_lyupload.subprocess.Popen", side_effect=fake_popen):
            started, _ = up.start_check(self.token)
        self.assertTrue(started)
        self.assertTrue(seen["kw"]["start_new_session"])
        self.assertEqual(seen["cmd"][-3:], ["chime_lyupload", "--run-check", self.token])
        self.assertEqual(up.read_check(self.token)["pid"], 4242)
        self.assertEqual(up.read_check(self.token)["state"], "checking")

    def test_a_check_whose_process_died_is_a_failure(self):
        up.start_check_state = None
        with mock.patch("bells.chime_lyupload.subprocess.Popen",
                        return_value=SimpleNamespace(pid=99999999)):
            up.start_check(self.token)
        state = up.check_state(self.token)
        self.assertEqual(state["state"], "failed")
        self.assertIn("stopped", state["message"])

    def test_run_check_writes_the_parsed_report(self):
        done = SimpleNamespace(stdout=REPORT, stderr="", returncode=0)
        with mock.patch("bells.chime_lyupload.subprocess.run", return_value=done) as run:
            data = up.run_check(self.token)
        cmd = run.call_args[0][0]
        self.assertIn("--check-only", cmd)
        self.assertIn("--allow", cmd)
        self.assertEqual(data["state"], "done")
        self.assertEqual(up.read_check(self.token)["barchecks"], 1)
        self.assertIn("barcheck failed", up.read_check(self.token)["raw"])

    def test_run_check_timeout_is_a_failure(self):
        import subprocess
        with mock.patch("bells.chime_lyupload.subprocess.run",
                        side_effect=subprocess.TimeoutExpired("x", 1)):
            data = up.run_check(self.token)
        self.assertEqual(data["state"], "failed")

    def test_start_build_uses_the_rebuild_status_log_and_lock(self):
        tune = _tune("Song", "song")
        up.make_plan(self.token, "Song", "replace:%d" % tune.pk)
        seen = {}

        def fake_popen(cmd, **kw):
            seen.update(cmd=cmd, kw=kw)
            return SimpleNamespace(pid=4243)

        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.subprocess.Popen", side_effect=fake_popen):
            started, msg = up.start_build(self.token)
        self.assertTrue(started, msg)
        self.assertTrue(seen["kw"]["start_new_session"])
        self.assertEqual(seen["cmd"][-3:], ["chime_lyupload", "--run-build", self.token])
        status = chime_rebuild.read_status()
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["pid"], 4243)
        self.assertEqual(status["upload_token"], self.token)
        self.assertEqual(status["tunes"][0]["slug"], "song")

    def test_start_build_refuses_while_a_rebuild_runs(self):
        up.make_plan(self.token, "Song", "create")
        chime_rebuild.write_status(chime_rebuild._empty_status(
            state="running", pid=os.getpid(), started_at=chime_rebuild._now()))
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            started, msg = up.start_build(self.token)
        self.assertFalse(started)
        self.assertEqual(msg, chime_rebuild.ALREADY_RUNNING)

    def _fake_run(self, calls, bundle_slug):
        def fake(cmd, cwd, what):
            calls.append((what, list(cmd), Path(cwd)))
            if what == "ly2chime":
                out = Path(cmd[cmd.index("--ly-out") + 1])
                out.write_text("% sheet\n")
            else:
                folder = Path(cmd[cmd.index("-o") + 1]) / bundle_slug
                folder.mkdir(parents=True)
                (folder / "tune.json").write_text("{}")
            return True, "", ""
        return fake

    def test_run_build_runs_ly2chime_then_chime_build_then_chime_load(self):
        token = up.create_upload("song.ly", PLAIN_LY.encode(), [("mine.ily", b"x = 1\n")])
        up.make_plan(token, "Fresh Tune", "create", enable=False)
        calls, loads = [], []

        def fake_load(name, *args, **kw):
            loads.append((name, args, kw))
            ChimeTune.objects.create(title=kw["title"], song_version=kw["song_version"],
                                     order=kw["order"], enable=not kw["disable"])

        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_lyupload._run_logged", self._fake_run(calls, "fresh-tune")), \
             mock.patch("bells.chime_lyupload.call_command", side_effect=fake_load):
            data = up.run_build(token)
        self.assertEqual([c[0] for c in calls], ["ly2chime", "chime-build"])
        ly_cmd, build_cmd = calls[0][1], calls[1][1]
        self.assertIn("--no-build", ly_cmd)
        self.assertEqual(ly_cmd[ly_cmd.index("--title") + 1], "Fresh Tune")
        self.assertIn("--allow", build_cmd)
        self.assertEqual(build_cmd[build_cmd.index("--song-version") + 1], "1")
        self.assertEqual(build_cmd[build_cmd.index("--slug") + 1], "fresh-tune")
        self.assertEqual(loads[0][2]["title"], "Fresh Tune")
        self.assertTrue(loads[0][2]["disable"])
        self.assertEqual(data["state"], "finished")
        row = data["tunes"][0]
        self.assertEqual(row["status"], "ok")
        self.assertIn("switched off", row["message"])
        self.assertIn("/admin/", row["admin_url"])
        self.assertEqual(chime_rebuild.read_status()["tunes"][0]["status"], "ok")
        self.assertFalse(up.upload_dir(token).exists(), "kept files are cleared after success")

    def test_the_extra_file_goes_next_to_the_sheet(self):
        token = up.create_upload("song.ly", PLAIN_LY.encode(), [("mine.ily", b"x = 1\n")])
        up.make_plan(token, "Fresh Tune", "create")
        seen = {}

        def fake(cmd, cwd, what):
            if what == "ly2chime":
                out = Path(cmd[cmd.index("--ly-out") + 1])
                out.write_text("% sheet\n")
                seen["sheet_dir"] = out.parent
                seen["in_has"] = sorted(p.name for p in Path(cwd).iterdir())
                return True, "", ""
            seen["sheet_has"] = sorted(p.name for p in seen["sheet_dir"].iterdir())
            return False, "", "stop here"

        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_lyupload._run_logged", side_effect=fake):
            up.run_build(token)
        self.assertEqual(seen["in_has"], ["mine.ily", "song.ly"])
        self.assertIn("mine.ily", seen["sheet_has"])

    def test_failed_build_changes_nothing_and_keeps_the_upload(self):
        tune = _tune("Song", "song")
        token = up.create_upload("song.ly", PLAIN_LY.encode())
        up.make_plan(token, "Song", "replace:%d" % tune.pk)
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_lyupload._run_logged", return_value=(False, "", "lilypond exploded")), \
             mock.patch("bells.chime_lyupload.call_command") as load:
            data = up.run_build(token)
        load.assert_not_called()
        self.assertEqual(data["tunes"][0]["status"], "failed")
        self.assertIn("lilypond exploded", data["tunes"][0]["message"])
        self.assertIn("NOT added", data["message"])
        self.assertTrue(up.upload_dir(token).exists())

    def test_run_build_without_lilypond_says_so(self):
        up.make_plan(self.token, "Song", "create")
        with mock.patch("bells.chime_rebuild.rebuild_ready", return_value=(False, "no LilyPond")):
            data = up.run_build(self.token)
        self.assertEqual(data["tunes"][0]["status"], "failed")
        self.assertEqual(data["message"], "no LilyPond")

    def test_run_build_when_locked_is_already_running(self):
        up.make_plan(self.token, "Song", "create")
        lock = chime_rebuild._try_lock(0)
        try:
            with mock.patch("bells.chime_rebuild.LOCK_WAIT_S", 0):
                data = up.run_build(self.token)
        finally:
            chime_rebuild._unlock(lock)
        self.assertEqual(data["message"], chime_rebuild.ALREADY_RUNNING)


DONE_CLEAN = {"state": "done", "ok": True, "errors": [], "problems": [], "off_bells": [],
              "summary": {"notes": 12}, "barchecks": 0, "raw": "raw lilypond text"}


def _done_with_problems():
    return up.parse_report(REPORT, "", 0, SOURCE) | {
        "state": "done", "raw": "raw lilypond text"}


class AdminTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("boss", "b@example.com", ADMIN_PW)
        self.client.login(username="boss", password=ADMIN_PW)
        self.form_url = reverse("admin:bells_chimetune_add_from_ly")

    def _review(self, token):
        return reverse("admin:bells_chimetune_add_from_ly_review", args=[token])

    def _stored(self, check, name="song.ly", data=PLAIN_LY):
        token = up.create_upload(name, data.encode())
        up._write_json(up.upload_dir(token) / up.CHECK_JSON, check)
        return token

    def test_changelist_has_a_big_button(self):
        r = self.client.get(reverse("admin:bells_chimetune_changelist"))
        self.assertContains(r, "Add tune from .ly")
        self.assertContains(r, self.form_url)

    def test_form_is_plain_and_asks_for_file_and_title(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            r = self.client.get(self.form_url)
        self.assertContains(r, 'type="file" name="ly"')
        self.assertContains(r, 'name="tune_title"')
        self.assertContains(r, "Check my file")
        self.assertContains(r, 'enctype="multipart/form-data"')

    def test_form_explains_when_lilypond_is_missing(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", return_value=(False, "Install LilyPond")):
            r = self.client.get(self.form_url)
        self.assertContains(r, "Install LilyPond")
        self.assertContains(r, "disabled")

    def test_post_file_starts_the_check_and_goes_to_the_review_page(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_lyupload.subprocess.Popen",
                        return_value=SimpleNamespace(pid=77)) as popen:
            r = self.client.post(self.form_url, {
                "tune_title": "", "ly": SimpleUploadedFile("song.ly", PLAIN_LY.encode())})
        self.assertEqual(r.status_code, 302)
        token = r["Location"].rstrip("/").rsplit("/", 1)[1]
        self.assertTrue(up.valid_token(token))
        self.assertEqual(up.read_upload(token)["title"], "Tiny Tune")
        self.assertIn("--run-check", popen.call_args[0][0])

    def test_post_bad_file_shows_the_reason_on_the_form(self):
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            r = self.client.post(self.form_url, {
                "ly": SimpleUploadedFile("song.txt", b"hello")})
        self.assertContains(r, "ends in .ly")
        r = self.client.post(self.form_url, {})
        self.assertContains(r, "Please choose the .ly file")

    def test_review_while_checking_refreshes_itself(self):
        token = self._stored({"state": "checking", "pid": os.getpid(), "started_at": chime_rebuild._now()})
        r = self.client.get(self._review(token))
        self.assertContains(r, 'http-equiv="refresh"')
        self.assertContains(r, "Checking your file")

    def test_review_check_that_died_says_so(self):
        token = self._stored({"state": "checking", "pid": 99999999, "started_at": chime_rebuild._now()})
        r = self.client.get(self._review(token))
        self.assertContains(r, "The check did not finish")
        self.assertNotContains(r, 'http-equiv="refresh"')

    def test_review_errors_block_building(self):
        report = up.parse_report(ERROR_REPORT, "", 1, SOURCE) | {"state": "done", "raw": "x"}
        token = self._stored(report)
        r = self.client.get(self._review(token))
        self.assertContains(r, "LilyPond cannot read this file")
        self.assertContains(r, "Line 2, column 5")
        self.assertContains(r, "closes nothing")
        self.assertNotContains(r, "Build anyway")
        self.assertNotContains(r, "Build the tune")
        with mock.patch("bells.chime_lyupload.start_build") as sb:
            r = self.client.post(self._review(token), {"choice": "create", "tune_title": "x"})
        self.assertEqual(r.status_code, 403)
        sb.assert_not_called()

    def test_review_warnings_show_line_bar_and_build_anyway(self):
        token = self._stored(_done_with_problems())
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            r = self.client.get(self._review(token))
        self.assertContains(r, "Line 3, column %d" % COL)
        self.assertContains(r, "3½ beats after the start of a 4/4 bar")
        self.assertContains(r, "r4 d&#x27;8 c&#x27;8 c&#x27;8 a4")
        self.assertContains(r, "Build anyway")
        self.assertContains(r, "Go back")
        self.assertContains(r, "B5")
        self.assertContains(r, "not on the 8 bells")
        self.assertContains(r, "raw lilypond text")

    def test_review_clean_says_fine_and_builds(self):
        token = self._stored(DONE_CLEAN)
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            r = self.client.get(self._review(token))
        self.assertContains(r, "Your file looks fine")
        self.assertContains(r, "Build the tune")
        self.assertNotContains(r, "Build anyway")

    def test_review_offers_replace_or_new_version_when_the_tune_exists(self):
        _tune("Tiny Tune", "tiny-tune", order=4)
        token = self._stored(DONE_CLEAN)
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            r = self.client.get(self._review(token))
        self.assertContains(r, "There is already a tune with this name")
        self.assertContains(r, "Replace</b>")
        self.assertContains(r, "Make a new version</b>")
        self.assertNotContains(r, 'value="create"')

    def test_two_versions_get_two_replaces_and_one_new_version(self):
        _tune("Tiny Tune", "tiny-tune")
        v2 = _tune("Tiny Tune", "tiny-tune-2", version=2)
        token = self._stored(DONE_CLEAN)
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            r = self.client.get(self._review(token))
        self.assertContains(r, "Replace</b>", count=2)
        self.assertContains(r, "Make a new version</b>", count=1)
        self.assertContains(r, 'value="new:%d"' % v2.pk)
        self.assertContains(r, "version 3")

    def test_post_without_an_answer_to_the_match_is_refused(self):
        _tune("Tiny Tune", "tiny-tune")
        token = self._stored(DONE_CLEAN)
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_lyupload.start_build") as sb:
            r = self.client.post(self._review(token), {"tune_title": "Tiny Tune", "choice": "create"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already there")
        sb.assert_not_called()

    def test_post_build_starts_the_job_and_shows_the_status_page(self):
        tune = _tune("Tiny Tune", "tiny-tune", order=4)
        token = self._stored(DONE_CLEAN)
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok), \
             mock.patch("bells.chime_rebuild.subprocess.Popen",
                        return_value=SimpleNamespace(pid=555)) as popen:
            r = self.client.post(self._review(token), {
                "tune_title": "Tiny Tune", "choice": "new:%d" % tune.pk,
                "enable_sent": "1", "enable": "1"})
        self.assertRedirects(r, reverse("admin:bells_chimetune_rebuild_status"))
        self.assertIn("--run-build", popen.call_args[0][0])
        plan = up.read_plan(token)
        self.assertEqual((plan["mode"], plan["song_version"], plan["enable"]), ("new", 2, True))
        page = self.client.get(reverse("admin:bells_chimetune_rebuild_status"))
        self.assertContains(page, "Adding a tune from a .ly file")

    def test_post_while_a_rebuild_runs_is_explained(self):
        token = self._stored(DONE_CLEAN)
        chime_rebuild.write_status(chime_rebuild._empty_status(
            state="running", pid=os.getpid(), started_at=chime_rebuild._now()))
        with mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            r = self.client.post(self._review(token), {
                "tune_title": "Tiny Tune", "choice": "create", "enable_sent": "1", "enable": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, chime_rebuild.ALREADY_RUNNING.split(".")[0][:30])

    def test_status_page_links_the_new_tune_and_offers_try_again_on_failure(self):
        token = self._stored(DONE_CLEAN)
        tune = _tune("Tiny Tune", "tiny-tune")
        chime_rebuild.write_status(chime_rebuild._empty_status(
            state="finished", started_at=chime_rebuild._now(), finished_at=chime_rebuild._now(),
            upload_token=token, message="done",
            tunes=[{"slug": "tiny-tune", "title": "Tiny Tune", "status": "failed",
                    "message": "lilypond exploded", "seconds": 3.0,
                    "admin_url": reverse("admin:bells_chimetune_change", args=[tune.pk])}]))
        r = self.client.get(reverse("admin:bells_chimetune_rebuild_status"))
        self.assertContains(r, "Go back and try again")
        self.assertContains(r, self._review(token))
        self.assertContains(r, reverse("admin:bells_chimetune_change", args=[tune.pk]))

    def test_unknown_token_goes_back_to_the_form(self):
        r = self.client.get(self._review("0123456789abcdef"))
        self.assertRedirects(r, self.form_url)
        r = self.client.get(self._review("not-a-token"))
        self.assertRedirects(r, self.form_url)

    def test_anonymous_and_non_staff_cannot_reach_it(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.form_url).status_code, 302)
        User.objects.create_user("plain", "p@example.com", ADMIN_PW, is_staff=True)
        self.client.login(username="plain", password=ADMIN_PW)
        self.assertEqual(self.client.get(self.form_url).status_code, 403)


class CommandTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ly = Path(self.tmp) / "song.ly"
        self.ly.write_text(PLAIN_LY)

    def run_cmd(self, *args, report=None, **kw):
        out = io.StringIO()
        report = report or (DONE_CLEAN | {"summary": {"notes": 12}})
        with mock.patch("bells.chime_lyupload.run_check", return_value=report), \
             mock.patch("bells.chime_rebuild.rebuild_ready", _ready_ok):
            call_command("chime_lyupload", str(self.ly), *args, stdout=out, **kw)
        return out.getvalue()

    def test_check_only_builds_nothing(self):
        with mock.patch("bells.chime_lyupload.run_build") as rb:
            text = self.run_cmd("--check-only")
        rb.assert_not_called()
        self.assertIn("Check only", text)

    def test_errors_stop_it(self):
        report = up.parse_report(ERROR_REPORT, "", 1, SOURCE) | {"state": "done"}
        with self.assertRaises(CommandError) as cm:
            self.run_cmd(report=report)
        self.assertIn("cannot be built", str(cm.exception))

    def test_things_to_look_at_need_build_anyway(self):
        with mock.patch("bells.chime_lyupload.run_build") as rb:
            with self.assertRaises(CommandError) as cm:
                self.run_cmd(report=_done_with_problems())
        self.assertIn("--build-anyway", str(cm.exception))
        rb.assert_not_called()

    def test_existing_tune_needs_replace_or_new_version(self):
        _tune("Tiny Tune", "tiny-tune")
        with self.assertRaises(CommandError) as cm:
            self.run_cmd()
        self.assertIn("--replace", str(cm.exception))

    def test_builds_a_new_tune_and_reports_ok(self):
        ok = {"tunes": [{"status": "ok", "message": "added as a new tune"}], "message": "done"}
        with mock.patch("bells.chime_lyupload.run_build", return_value=ok) as rb:
            text = self.run_cmd("--hide")
        self.assertIn("OK, added as a new tune", text)
        self.assertEqual(up.read_plan(rb.call_args[0][0])["enable"], False)

    def test_replace_and_new_version_flags(self):
        t = _tune("Tiny Tune", "tiny-tune", order=9)
        ok = {"tunes": [{"status": "ok", "message": "m"}], "message": "done"}
        with mock.patch("bells.chime_lyupload.run_build", return_value=ok) as rb:
            self.run_cmd("--new-version", "tiny-tune", "--show")
            plan = up.read_plan(rb.call_args[0][0])
            self.assertEqual((plan["mode"], plan["song_version"], plan["enable"], plan["order"]),
                             ("new", 2, True, 9))
            self.run_cmd("--replace", "tiny-tune")
            plan = up.read_plan(rb.call_args[0][0])
            self.assertEqual((plan["mode"], plan["tune_pk"]), ("replace", t.pk))

    def test_failed_build_is_a_command_error(self):
        bad = {"tunes": [{"status": "failed", "message": "lilypond exploded"}], "message": "NOT added"}
        with mock.patch("bells.chime_lyupload.run_build", return_value=bad):
            with self.assertRaises(CommandError) as cm:
                self.run_cmd()
        self.assertIn("lilypond exploded", str(cm.exception))

    def test_title_and_include_options(self):
        inc = Path(self.tmp) / "mine.ily"
        inc.write_text("x = 1\n")
        ok = {"tunes": [{"status": "ok", "message": "m"}], "message": "done"}
        with mock.patch("bells.chime_lyupload.run_build", return_value=ok) as rb:
            self.run_cmd("--title", "Other Name", "--include", str(inc))
        token = rb.call_args[0][0]
        self.assertEqual(up.read_plan(token)["title"], "Other Name")
        self.assertEqual(up.read_upload(token)["extras"], ["mine.ily"])


@NEEDS_REAL
class RealBuildTests(ChimesRootMixin, TestCase):
    """A real file through the real check and the real build, onto a tune that
    is already there: a new version, then a replace (slow: LilyPond runs)."""

    def add(self, choice, **plan):
        token = up.create_upload("tiny.ly", PLAIN_LY.encode())
        report = up.run_check(token)
        self.assertEqual(report["state"], "done", report)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["barchecks"], 0, report["problems"])
        self.assertEqual(report["summary"]["notes"], 9)
        up.make_plan(token, "Tiny Tune", choice, **plan)
        return up.run_build(token)

    def test_new_version_then_replace(self):
        tune = _tune("Tiny Tune", "tiny-tune", order=4, enable=False)
        data = self.add("new:%d" % tune.pk)
        self.assertEqual(data["tunes"][0]["status"], "ok", data)
        v2 = ChimeTune.objects.get(title="Tiny Tune", song_version=2)
        self.assertFalse(v2.enable)
        self.assertEqual(v2.order, 4)
        self.assertNotEqual(v2.slug, "tiny-tune")
        self.assertIn("Tiny Tune", v2.ly.read().decode())
        v2.ly.close()

        data = self.add("replace:%d" % tune.pk)
        self.assertEqual(data["tunes"][0]["status"], "ok", data)
        again = ChimeTune.objects.get(pk=tune.pk)
        self.assertEqual((again.slug, again.order, again.enable), ("tiny-tune", 4, False))
        self.assertEqual(ChimeTune.objects.filter(title="Tiny Tune").count(), 2)
        self.assertGreaterEqual(again.ly_versions.count(), 1)
