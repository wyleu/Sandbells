"""manage.py chime_load [FILE] [--title T] [--order N] [--disable]

Add (or update, by title and version) a handbell tune for the Chimes page from a PDF or
an image, and make its page images.  With no FILE it loads the sample tune
kept in the repo (The Boars Head Carol).  Running it again with the same
file changes nothing.

Matching is by title and version.  --song-version N, or the bundle's
song_version field, selects the arrangement (Congratulations v1 and v2
stay separate).  An older bundle with no song_version is version 1, so a
tune already loaded (God Rest, St Mary's) is updated, not duplicated.
The bundle format field "version" is not used for this.

FILE may also be a chime-build bundle (tools/chimes/chime-build): its folder
or its .chime.zip.  The bundle's score.pdf becomes the sheet, and its MIDI
and note map make Play and the dot work.  Its source.ly (the tune's LilyPond
master copy) and the files that includes, such as bell-colours.ily, are kept
too, in the tune's ly/ folder.  An older bundle without source.ly still
loads; a warning says so.

When the bundle's .ly differs from the one already stored, the old one is
kept as an earlier version (admin, or  manage.py chime_ly_revert).  Each
.ly is reported as made by Sandchime (it has the SANDCHIME-LY marker that
tools/chimes/ly2chime writes) or foreign; a foreign .ly loads the same."""

import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError

from bells import chime_catalogue
from bells import chime_marker
from bells import chime_styles
from bells import chimes as chime_files
from bells.models import ChimeTune, CHIME_ORDER_DEFAULT

SAMPLE_FILE = Path(__file__).resolve().parents[2] / "chimes_samples" / "boars-head-carol.pdf"
SAMPLE_TITLE = "The Boars Head Carol"
PDFINFO = "pdfinfo"
PDFINFO_TIMEOUT_S = 30
PDFINFO_TITLE_KEY = "Title:"
BUNDLE_META = "tune.json"
BUNDLE_FORMAT = "sandbells-chime-bundle"
BUNDLE_ZIP_SUFFIX = ".zip"
BUNDLE_LY_KEY = "ly"                    # tune.json: "ly": "source.ly"
BUNDLE_LY_SHA_KEY = "ly_sha256"
BUNDLE_LY_INCLUDES_KEY = "ly_includes"  # tune.json: ["bell-colours.ily", ...]


def pdf_title(path: Path) -> str:
    """The PDF's own Title, or '' (pdfinfo comes with pdftoppm in poppler-utils)."""
    try:
        out = subprocess.run([PDFINFO, str(path)], capture_output=True, text=True,
                             timeout=PDFINFO_TIMEOUT_S).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in out.splitlines():
        if line.startswith(PDFINFO_TITLE_KEY):
            return line[len(PDFINFO_TITLE_KEY):].strip()
    return ""


class Command(BaseCommand):
    help = "Add or update a Chimes tune from a PDF or image (no FILE: the bundled sample)."

    def add_arguments(self, parser):
        parser.add_argument("file", nargs="?", help="PDF or image; default: the sample tune")
        parser.add_argument("--title", help="menu title (default: the PDF's title, else the file name)")
        parser.add_argument("--order", type=int, default=CHIME_ORDER_DEFAULT,
                            help="menu position, lowest first (default %(default)s)")
        parser.add_argument("--disable", action="store_true", help="load it hidden from the menu")
        parser.add_argument("--song-version", type=int,
                            help="arrangement version for this title "
                                 "(default: the bundle's song_version, else 1)")

    def _tune_for(self, title, song_version):
        """The existing ChimeTune with this title and version, or a new one."""
        tune = ChimeTune.objects.filter(title=title, song_version=song_version).first()
        created = tune is None
        if created:
            tune = ChimeTune(title=title, song_version=song_version)
        return tune, created

    def _link_catalogue(self, tune):
        """If exactly one unmatched catalogue song has this title and version,
        point it at this tune.  Several matches are left for admin."""
        from bells.models import ChimeSong
        matches = ChimeSong.objects.filter(
            title=tune.title, song_version=tune.song_version, tune__isnull=True)
        count = matches.count()
        if count == 1:
            song = matches.get()
            song.tune = tune
            song.advance_status(chime_catalogue.STATUS_BUILT, save=False)
            song.save()
            self.stdout.write("  linked catalogue song: %s" % song)
        elif count > 1:
            self.stdout.write(
                "  NOTE: %d catalogue songs share this title and version; "
                "link the right one in admin (if they are the same tune, "
                "turn the poorer one off; do not delete it)." % count)

    def handle(self, *args, **opts):
        path = Path(opts["file"]) if opts["file"] else SAMPLE_FILE
        if path.is_dir() or path.suffix.lower() == BUNDLE_ZIP_SUFFIX:
            return self.load_bundle(path, opts)
        if not path.is_file():
            raise CommandError("no such file: %s" % path)
        kind = chime_files.source_kind(path.name)
        if not kind:
            raise CommandError("%s: use a PDF or an image (%s)"
                               % (path.name, ", ".join(chime_files.ALLOWED_EXTENSIONS)))
        if kind == "pdf" and not chime_files.pdftoppm_path():
            raise CommandError(chime_files.MISSING_POPPLER_MESSAGE)

        title = opts["title"] or (SAMPLE_TITLE if path == SAMPLE_FILE else "")
        if not title and kind == "pdf":
            title = pdf_title(path)
        title = title or path.stem.replace("-", " ").replace("_", " ")
        song_version = chime_catalogue.song_version_from_bundle({}, opts.get("song_version"))

        tune, created = self._tune_for(title, song_version)
        tune.order = opts["order"]
        tune.enable = not opts["disable"]

        sha = chime_files.file_sha256(path)
        try:
            if created or sha != tune.source_sha256:
                with open(path, "rb") as f:
                    tune.source.save(path.name, File(f), save=False)
            tune.save()
        except chime_files.ChimeRenderError as e:
            raise CommandError(str(e))

        self.stdout.write("%s %s: %d page(s), /chimes/%s/"
                          % ("added" if created else "updated",
                             chime_catalogue.display_title(tune.title, tune.song_version),
                             tune.page_count, tune.slug))
        self._link_catalogue(tune)

    def load_bundle(self, path, opts):
        if path.is_dir():
            return self._load_bundle_dir(path, opts)
        if not path.is_file():
            raise CommandError("no such file: %s" % path)
        try:
            with tempfile.TemporaryDirectory(prefix="chime-bundle-") as tmp:
                with zipfile.ZipFile(path) as z:
                    root = Path(tmp).resolve()
                    for name in z.namelist():           # nothing outside the folder
                        if not (root / name).resolve().is_relative_to(root):
                            raise CommandError("unsafe path in %s: %s" % (path.name, name))
                    z.extractall(root)
                metas = sorted(root.rglob(BUNDLE_META))
                if not metas:
                    raise CommandError("%s has no %s: not a chime-build bundle"
                                       % (path.name, BUNDLE_META))
                return self._load_bundle_dir(metas[0].parent, opts)
        except zipfile.BadZipFile as e:
            raise CommandError("%s: %s" % (path.name, e))

    def _load_bundle_dir(self, folder, opts):
        meta_path = folder / BUNDLE_META
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError) as e:
            raise CommandError("%s: %s" % (meta_path, e))
        if meta.get("format") != BUNDLE_FORMAT:
            raise CommandError("%s is not a chime-build bundle" % meta_path)
        files = {k: folder / meta.get(k, "") for k in ("pdf", "midi", "notemap")}
        for k, f in files.items():
            if not meta.get(k) or not f.is_file():
                raise CommandError("bundle %s lacks its %s file" % (folder.name, k))
        if not chime_files.pdftoppm_path():
            raise CommandError(chime_files.MISSING_POPPLER_MESSAGE)
        title = opts["title"] or meta.get("title") or folder.name
        song_version = chime_catalogue.song_version_from_bundle(meta, opts.get("song_version"))
        tune, created = self._tune_for(title, song_version)
        tune.order = opts["order"]
        tune.enable = not opts["disable"]
        slug = meta.get("slug") or ""
        for field, f in (("source", files["pdf"]), ("midi", files["midi"]),
                         ("notemap", files["notemap"])):
            with open(f, "rb") as fh:
                getattr(tune, field).save("%s-%s" % (slug, f.name) if slug else f.name,
                                          File(fh), save=False)
        self._store_style_pdfs(tune, folder, meta, slug, files["pdf"])
        ly_path, includes = self._bundle_ly(folder, meta)
        old_ly_dir = tune.ly_dir()
        if ly_path:
            tune.slug = tune.slug or tune._unique_slug()   # the ly/<slug>/ folder
            self._store_ly(tune, ly_path)
            tune.ly_built_sha256 = chime_files.file_sha256(ly_path)
        try:
            tune.save()
        except chime_files.ChimeRenderError as e:
            raise CommandError(str(e))
        if ly_path:
            self._store_includes(tune, includes)
            if old_ly_dir and old_ly_dir != tune.ly_dir():
                shutil.rmtree(old_ly_dir, ignore_errors=True)
        extras = [s for s in tune.available_styles() if s != chime_styles.SHEET_STYLE_COLOURED]
        style_note = (", styles: %s" % ", ".join(tune.available_styles())) if extras else ""
        self.stdout.write("%s %s from bundle: %d page(s), MIDI and note map%s%s, /chimes/%s/"
                          % ("added" if created else "updated",
                             chime_catalogue.display_title(tune.title, tune.song_version),
                             tune.page_count,
                             ", LilyPond source" if ly_path else "", style_note, tune.slug))
        self._link_catalogue(tune)
        missing = chime_styles.missing_styles_note(tune.available_styles())
        if missing:
            self.stdout.write("  NOTE: %s" % missing)
        if ly_path:
            found = chime_marker.read_marker(ly_path.read_text(errors="replace"))
            if found["ours"]:
                self.stdout.write("  LilyPond source: %s" % chime_marker.describe(found))
            else:
                self.stdout.write("  NOTE: this tune's .ly was not made by Sandchime (no %s "
                                  "marker at its top); it is loaded as it is."
                                  % chime_marker.MARKER_TAG)
        if tune.bell_problems:
            lines = tune.bell_problems.splitlines()
            self.stdout.write("WARNING: %d note(s) are not on the 8 bells, e.g. %s. "
                              "Rebuild with ly2chime."
                              % (len(lines), lines[0]))


    def _store_style_pdfs(self, tune, folder, meta, slug, coloured_pdf):
        """Keep the extra style PDFs (bundle v2/v3) so the sheet can
        be re-made on this Pi.  A v1 bundle has none; those fields are cleared."""
        styles = meta.get(chime_styles.BUNDLE_STYLES_KEY) or {}
        extra = [s for s in chime_styles.SHEET_STYLES if s != chime_styles.SHEET_STYLE_COLOURED]
        for style in extra:
            field_name = chime_styles.STYLE_SOURCE_FIELD[style]
            field = getattr(tune, field_name)
            info = styles.get(style) if isinstance(styles, dict) else None
            name = (info or {}).get("pdf") if isinstance(info, dict) else ""
            path = folder / name if name else None
            if not (path and path.is_file() and path.resolve() != coloured_pdf.resolve()):
                if field:
                    field.delete(save=False)
                setattr(tune, field_name, "")
                continue
            save_as = "%s-%s" % (slug, path.name) if slug else path.name
            with open(path, "rb") as fh:
                field.save(save_as, File(fh), save=False)

    def _bundle_ly(self, folder, meta):
        """(path of the bundle's source.ly, [(name, path) of its includes]),
        or (None, []) with a warning when the bundle has no source.ly."""
        name = meta.get(BUNDLE_LY_KEY) or ""
        path = folder / name if name else None
        if not (path and chime_files.ly_include_name_ok(name) and path.is_file()):
            self.stdout.write("WARNING: %s has no source.ly (made before chime-build "
                              "kept the LilyPond source); the sheet, MIDI and note map "
                              "are loaded, the .ly is not." % folder.name)
            return None, []
        want = meta.get(BUNDLE_LY_SHA_KEY) or ""
        got = chime_files.file_sha256(path)
        if want and want != got:
            raise CommandError("%s: %s does not match its sha256 in %s; rebuild the "
                               "bundle with chime-build" % (folder.name, name, BUNDLE_META))
        includes = []
        for inc in meta.get(BUNDLE_LY_INCLUDES_KEY) or []:
            inc_path = folder / str(inc)
            if not chime_files.ly_include_name_ok(str(inc)) or not inc_path.is_file():
                self.stdout.write("WARNING: %s: the included file %s is missing; "
                                  "the .ly is kept without it." % (folder.name, inc))
                continue
            includes.append((str(inc), inc_path))
        return path, includes

    def _store_ly(self, tune, path):
        """Put the bundle's .ly in the tune (unchanged: left as it is)."""
        sha = chime_files.file_sha256(path)
        storage = chime_files.chime_storage
        if tune.ly and sha == tune.ly_sha256 and storage.exists(tune.ly.name):
            return
        if tune.ly and storage.exists(tune.ly.name):
            kept = tune.keep_ly_version("replaced by a bundle load")
            if kept:
                self.stdout.write("  the previous .ly is kept as an earlier version (%s)" % kept)
        target = chime_files.ly_upload_to(tune, chime_files.LY_FILE)
        if storage.exists(target):          # keep the plain name, no _abc123 copies
            storage.delete(target)
        with open(path, "rb") as fh:
            tune.ly.save(chime_files.LY_FILE, File(fh), save=False)

    def _store_includes(self, tune, includes):
        """Copy the included files next to the .ly; drop ones no longer used."""
        folder = tune.ly_dir()
        main = Path(tune.ly.name).name
        keep = {name for name, _ in includes}
        for old in folder.iterdir():
            if old.is_file() and old.name != main and old.name not in keep:
                old.unlink()
        for name, src in includes:
            shutil.copyfile(src, folder / name)
