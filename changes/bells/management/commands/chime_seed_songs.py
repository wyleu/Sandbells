"""manage.py chime_seed_songs

Load the four printed book lists into the possible-song catalogue
(Book 1, Book 2, Hymns, Christmas).  Safe to run again: existing rows are
left alone, including any photos, status, version, notes or linked tune.
It never deletes a song.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

from bells import chime_catalogue
from bells.models import ChimeBook, ChimeSong


class Command(BaseCommand):
    help = "Load the four printed book lists into the possible-song catalogue."

    def add_arguments(self, parser):
        parser.add_argument(
            "--file", help="JSON book list (default: the list shipped with Sandbells)")

    def handle(self, *args, **opts):
        path = Path(opts["file"]) if opts.get("file") else chime_catalogue.SEED_FILE
        if not path.is_file():
            raise CommandError("no book list at %s" % path)
        books = chime_catalogue.load_seed(path)
        added_books = added_songs = skipped = 0
        for item in books:
            name = (item.get("name") or "").strip()
            slug = (item.get("slug") or slugify(name) or "").strip()
            if not name or not slug:
                raise CommandError("each book needs a name and a slug (%s)" % path)
            book, book_created = ChimeBook.objects.get_or_create(
                slug=slug, defaults={"name": name, "order": item.get("order") or 0})
            if book_created:
                added_books += 1
            for song in item.get("songs") or []:
                title = (song.get("title") or "").strip()
                page = song.get("page")
                if not title:
                    raise CommandError("a song in %s has no title" % name)
                existing = ChimeSong.objects.filter(
                    book=book, page=page, title=title).first()
                if existing is not None:
                    skipped += 1
                    continue
                ChimeSong.objects.create(
                    book=book, page=page, title=title,
                    song_version=chime_catalogue.SONG_VERSION_DEFAULT,
                    enable=True,
                    status=chime_catalogue.STATUS_DEFAULT)
                added_songs += 1
        self.stdout.write(
            "catalogue: %d book(s) added, %d song(s) added, %d already there"
            % (added_books, added_songs, skipped))
