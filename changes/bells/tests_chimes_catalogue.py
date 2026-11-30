"""Possible-song catalogue: seed, versions, chime_load, starter .ly, packs."""

import io
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from bells import chime_catalogue
from bells import chimes as chime_files
from bells.models import ChimeBook, ChimeSong, ChimeSheetImage, ChimeTune
from bells.tests_chimes import ChimesRootMixin, png_bytes, SMALL_IMAGE_SIDE as SMALL
from bells.tests_chimes_play import make_bundle


LILYPOND = shutil.which("lilypond")
NEEDS_LILYPOND = "lilypond is not on PATH here"
COLOURS_ILY = (Path(__file__).resolve().parents[2] / "tools" / "chimes" /
               chime_catalogue.COLOURS_ILY)
needs_lilypond = unittest.skipUnless(LILYPOND and COLOURS_ILY.is_file(), NEEDS_LILYPOND)

# Typed numbers for God Rest, from the melody in god-rest-plays-ok.ly
# (and the numbers-only sheet).  A written g inside \\transpose c c' is
# bell 7 (G3); f' is bell 1 (F4); ? is an E flat off the 8 bells.
GOD_REST_NUMBERS = """
---7
7334
5678
7654
37
7334
5678
7654
33
?43?
1734
5765
454
3?3
3456
7(56)7
454
3?1734567
"""
GOD_REST_PITCHES = [
    "r", "r", "r", "g",
    "g", "d'", "d'", "c'",
    "bf", "a", "g", "f",
    "g", "a", "bf", "c'",
    "d'", "g",
    "g", "d'", "d'", "c'",
    "bf", "a", "g", "f",
    "g", "a", "bf", "c'",
    "d'", "d'",
    "?", "c'", "d'", "?",
    "f'", "g", "d'", "c'",
    "bf", "g", "a", "bf",
    "c'", "bf", "c'",
    "d'", "?", "d'",
    "d'", "c'", "bf", "a",
    "g", "bf", "a", "g",
    "c'", "bf", "c'",
    "d'", "?", "f'", "g", "d'", "c'", "bf", "a", "g",
]

O_CHRISTMAS_TREE = "7 4443 222 | 2 3(21) 7 344"
O_CHRISTMAS_TREE_PITCHES = [
    "g",
    "c'", "c'", "c'", "d'",
    "e'", "e'", "e'",
    "e'",
    "d'", "e'", "f'",
    "g",
    "d'", "c'", "c'",
]


class ChimeNumbersParserTests(TestCase):
    def test_o_christmas_tree_groups_and_a_quaver_pair(self):
        bars = chime_catalogue.parse_bell_numbers(O_CHRISTMAS_TREE)
        self.assertEqual(len(bars), 7)
        self.assertEqual(chime_catalogue.event_pitches(bars), O_CHRISTMAS_TREE_PITCHES)
        pair = bars[4]
        self.assertEqual(pair[1].duration, chime_catalogue.DURATION_QUAVER)
        self.assertEqual(pair[2].duration, chime_catalogue.DURATION_QUAVER)
        self.assertTrue(pair[1].pair_start and pair[2].pair_end)

    def test_a_pipe_or_a_space_starts_a_new_bar(self):
        a = chime_catalogue.parse_bell_numbers("7 4443")
        b = chime_catalogue.parse_bell_numbers("7 | 4443")
        self.assertEqual(chime_catalogue.event_pitches(a),
                         chime_catalogue.event_pitches(b))

    def test_a_rest_is_a_dash(self):
        bars = chime_catalogue.parse_bell_numbers("---7")
        self.assertEqual(chime_catalogue.event_pitches(bars), ["r", "r", "r", "g"])

    def test_bad_characters_are_refused(self):
        with self.assertRaises(chime_catalogue.ChimeNumbersError):
            chime_catalogue.parse_bell_numbers("7 x 4")
        with self.assertRaises(chime_catalogue.ChimeNumbersError):
            chime_catalogue.parse_bell_numbers("7 (3")
        with self.assertRaises(chime_catalogue.ChimeNumbersError):
            chime_catalogue.parse_bell_numbers("7 (3)")

    def test_god_rest_pitches_match_the_known_melody(self):
        bars = chime_catalogue.parse_bell_numbers(GOD_REST_NUMBERS)
        self.assertEqual(chime_catalogue.event_pitches(bars), GOD_REST_PITCHES)

    def test_starter_ly_uses_the_usual_template_and_god_rest_pitches(self):
        text = chime_catalogue.starter_ly_from_text(
            "God Rest Ye Merry Gentlemen", GOD_REST_NUMBERS)
        self.assertIn('title = "God Rest Ye Merry Gentlemen"', text)
        self.assertIn("melody = \\transpose c c' {", text)
        self.assertIn('\\clef "treble_8"', text)
        self.assertIn("\\transpose c c, { \\melody }", text)
        self.assertIn("\\bellEnd \\melody", text)
        self.assertIn('\\include "bell-colours.ily"', text)
        self.assertIn("\\tempo 4 = 140", text)
        self.assertIn("\\key f \\major", text)
        self.assertIn("g4 d'4 d'4 c'4", text)
        self.assertIn("f'4", text)
        self.assertIn("bf8( a8)", text)

    def test_bundle_song_version_ignores_the_format_field(self):
        # Existing bundles have "version": 2 as the bundle format, not v2 of the tune.
        meta = {"format": "sandbells-chime-bundle", "version": 2, "title": "God Rest"}
        self.assertEqual(chime_catalogue.song_version_from_bundle(meta), 1)
        meta["song_version"] = 3
        self.assertEqual(chime_catalogue.song_version_from_bundle(meta), 3)
        self.assertEqual(chime_catalogue.song_version_from_bundle(meta, explicit=2), 2)
        self.assertEqual(chime_catalogue.display_title("Jerusalem", 1), "Jerusalem")
        self.assertEqual(chime_catalogue.display_title("Jerusalem", 2), "Jerusalem (v2)")


class ChimeStarterLilypondTests(TestCase):
    @needs_lilypond
    def test_o_christmas_tree_engraves(self):
        text = chime_catalogue.starter_ly_from_text("O Christmas Tree", O_CHRISTMAS_TREE)
        folder = Path(tempfile.mkdtemp(prefix="chime-starter-"))
        try:
            (folder / chime_catalogue.COLOURS_ILY).write_bytes(COLOURS_ILY.read_bytes())
            ly = folder / "o-christmas-tree.ly"
            ly.write_text(text)
            result = subprocess.run(
                [LILYPOND, "--pdf", "-o", str(folder / "out"), str(ly)],
                capture_output=True, text=True,
                timeout=chime_files.PDFTOPPM_TIMEOUT_S)
            if result.returncode != 0:
                self.fail("lilypond failed:\n%s\n%s" % (result.stdout, result.stderr))
            self.assertTrue((folder / "out.pdf").is_file(),
                            "lilypond wrote no PDF: %s" % list(folder.iterdir()))
        finally:
            shutil.rmtree(folder, ignore_errors=True)


class ChimeSeedTests(ChimesRootMixin, TestCase):
    def test_seed_loads_the_four_books_and_is_safe_to_run_again(self):
        out = io.StringIO()
        call_command("chime_seed_songs", stdout=out)
        self.assertEqual(ChimeBook.objects.count(), 4)
        self.assertEqual(ChimeSong.objects.count(), chime_catalogue.EXPECTED_SEED_SONGS)
        self.assertEqual(ChimeSong.objects.count(), chime_catalogue.seed_song_count())
        hymns = ChimeBook.objects.get(slug="hymns")
        page22 = list(ChimeSong.objects.filter(book=hymns, page=22).order_by("title"))
        self.assertEqual(len(page22), 2)
        self.assertEqual([s.title for s in page22],
                         ["Lead Us Heavenly Father", "Love Divine – Hyfrydol"])
        jerusalem = ChimeSong.objects.filter(book=hymns, title="Jerusalem")
        self.assertEqual(jerusalem.count(), 2)
        self.assertEqual(set(jerusalem.values_list("page", flat=True)), {15, 18})
        congrats = ChimeSong.objects.filter(title="Congratulations")
        self.assertEqual(congrats.count(), 2)
        self.assertTrue(all(s.song_version == 1 and s.enable for s in congrats))

        # A change made by hand is kept, and a second run adds nothing.
        song = ChimeSong.objects.get(title="Ode to Joy")
        song.enable = False
        song.song_version = 2
        song.notes = "keep me"
        song.status = chime_catalogue.STATUS_PHOTO
        song.save()
        out = io.StringIO()
        call_command("chime_seed_songs", stdout=out)
        self.assertIn("0 song(s) added", out.getvalue())
        self.assertEqual(ChimeSong.objects.count(), chime_catalogue.EXPECTED_SEED_SONGS)
        song.refresh_from_db()
        self.assertFalse(song.enable)
        self.assertEqual(song.song_version, 2)
        self.assertEqual(song.notes, "keep me")
        self.assertEqual(song.status, chime_catalogue.STATUS_PHOTO)

    def test_an_unlisted_song_can_be_added_and_a_duplicate_is_disabled_not_deleted(self):
        call_command("chime_seed_songs", stdout=io.StringIO())
        extra = ChimeSong.objects.create(title="Gaudete", song_version=1)
        self.assertIsNone(extra.book_id)
        # Two Congratulations stay in the list; one is turned off.
        first, second = ChimeSong.objects.filter(title="Congratulations").order_by("pk")
        second.enable = False
        second.save()
        self.assertTrue(ChimeSong.objects.filter(pk=second.pk).exists())
        self.assertFalse(second.enable)
        self.assertTrue(first.enable)


class ChimeLoadVersionTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="chime-cat-load-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_same_title_two_versions_are_two_tunes(self):
        v1 = make_bundle(self.tmp / "v1", title="Congratulations", slug="congratulations")
        call_command("chime_load", str(v1), stdout=io.StringIO())
        v2 = make_bundle(self.tmp / "v2", title="Congratulations", slug="congratulations-v2")
        call_command("chime_load", str(v2), "--song-version", "2", stdout=io.StringIO())
        self.assertEqual(ChimeTune.objects.filter(title="Congratulations").count(), 2)
        self.assertEqual(ChimeTune.objects.get(title="Congratulations", song_version=1).slug,
                         "congratulations")
        self.assertEqual(ChimeTune.objects.get(title="Congratulations", song_version=2).song_version,
                         2)

    def test_a_bundle_without_song_version_updates_version_one(self):
        folder = make_bundle(self.tmp / "god", title="God Rest Ye Merry Gentlemen",
                             slug="god-rest-ye-merry-gentlemen")
        call_command("chime_load", str(folder), stdout=io.StringIO())
        first = ChimeTune.objects.get(title="God Rest Ye Merry Gentlemen")
        self.assertEqual(first.song_version, 1)
        pk = first.pk
        # Load again: still one row, the same pk (not a second God Rest).
        call_command("chime_load", str(folder), stdout=io.StringIO())
        self.assertEqual(ChimeTune.objects.filter(title="God Rest Ye Merry Gentlemen").count(), 1)
        self.assertEqual(ChimeTune.objects.get().pk, pk)
        # A format version of 2 in tune.json must not create a v2 tune.
        self.assertFalse(ChimeTune.objects.filter(song_version=2).exists())

    def test_one_matching_catalogue_song_is_linked(self):
        call_command("chime_seed_songs", stdout=io.StringIO())
        folder = make_bundle(self.tmp / "ode", title="Ode to Joy", slug="ode-to-joy")
        out = io.StringIO()
        call_command("chime_load", str(folder), stdout=out)
        song = ChimeSong.objects.get(title="Ode to Joy")
        self.assertEqual(song.tune, ChimeTune.objects.get(title="Ode to Joy"))
        self.assertEqual(song.status, chime_catalogue.STATUS_BUILT)
        self.assertIn("linked catalogue song", out.getvalue())

    def test_two_listings_of_the_same_title_are_not_auto_linked(self):
        call_command("chime_seed_songs", stdout=io.StringIO())
        folder = make_bundle(self.tmp / "c", title="Congratulations", slug="congratulations")
        out = io.StringIO()
        call_command("chime_load", str(folder), stdout=out)
        self.assertTrue(all(s.tune_id is None for s in
                            ChimeSong.objects.filter(title="Congratulations")))
        self.assertIn("2 catalogue songs share this title", out.getvalue())


class ChimeCatalogueUploadTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.song = ChimeSong.objects.create(title="Gaudete", song_version=1)

    def test_photos_and_a_recording_can_be_stored(self):
        photo = ChimeSheetImage.objects.create(
            song=self.song,
            image=SimpleUploadedFile("sheet.jpg", png_bytes(SMALL, SMALL),
                                     content_type="image/jpeg"),
            kind=chime_catalogue.SHEET_KIND_NUMBERS)
        self.song.recording = SimpleUploadedFile(
            "gaudete.mp3", b"ID3fake", content_type="audio/mpeg")
        self.song.save()
        self.song.advance_status(chime_catalogue.STATUS_PHOTO)
        self.song.refresh_from_db()
        self.assertEqual(self.song.images.count(), 1)
        self.assertTrue(Path(photo.image.path).is_file())
        self.assertTrue(Path(self.song.recording.path).is_file())
        self.assertEqual(self.song.status, chime_catalogue.STATUS_PHOTO)

    def test_pack_zip_holds_the_photo_and_the_starter_ly(self):
        ChimeSheetImage.objects.create(
            song=self.song,
            image=SimpleUploadedFile("sheet.png", png_bytes(SMALL, SMALL)))
        starter = chime_catalogue.starter_ly_from_text(self.song.title, "7 4443")
        data = chime_catalogue.build_pack_zip(
            self.song.title, self.song.song_version, self.song.short_name(),
            starter, b"% colours\n", [("sheet.png", b"png")], None)
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        root = self.song.short_name()
        self.assertIn("%s/%s" % (root, chime_catalogue.README_NAME), names)
        self.assertIn("%s/%s" % (root, chime_catalogue.STARTER_LY_NAME), names)
        self.assertIn("%s/%s" % (root, chime_catalogue.COLOURS_ILY), names)
        self.assertIn("%s/%s/sheet.png" % (root, chime_catalogue.PHOTOS_DIR_NAME), names)

    def test_admin_makes_a_starter_and_offers_the_pack(self):
        user = User.objects.create_superuser("admin", "a@b.c", "x")
        self.client.force_login(user)
        url = reverse("admin:bells_chimesong_change", args=[self.song.pk])
        response = self.client.post(url, {
            "title": "Gaudete",
            "song_version": 1,
            "enable": "on",
            "status": chime_catalogue.STATUS_LISTED,
            "bell_numbers": O_CHRISTMAS_TREE,
            "images-TOTAL_FORMS": 0,
            "images-INITIAL_FORMS": 0,
            "images-MIN_NUM_FORMS": 0,
            "images-MAX_NUM_FORMS": 1000,
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.song.refresh_from_db()
        self.assertTrue(self.song.starter_ly)
        self.assertIn("melody = \\transpose c c'", self.song.starter_ly.read().decode())
        ChimeSheetImage.objects.create(
            song=self.song,
            image=SimpleUploadedFile("sheet.png", png_bytes(SMALL, SMALL)))
        pack = self.client.get(reverse("admin:bells_chimesong_pack", args=[self.song.pk]))
        self.assertEqual(pack.status_code, 200)
        self.assertEqual(pack["Content-Type"], "application/zip")
        names = zipfile.ZipFile(io.BytesIO(pack.content)).namelist()
        self.assertTrue(any(n.endswith(chime_catalogue.STARTER_LY_NAME) for n in names))
        self.assertTrue(any(n.endswith("sheet.png") for n in names))
