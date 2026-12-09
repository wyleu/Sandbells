"""backup.py -- dated copies of the whole Sandbells database, made safely
while Sandbells is running, plus the head records as JSON beside each one.

Why the whole database and not just the head tables: SQLite's backup API
copies a consistent snapshot even while ingest is writing (the DB is in WAL
mode, so copying db.sqlite3 by hand can miss the newest writes), and a
whole-DB copy can be put back exactly.  The head records JSON beside it can
be added to any Sandbells without replacing anything (records.py).

Copies go to ~/sandbells-backups (or $SANDBELLS_BACKUP_DIR), named by host
and UK local time, written to a new name each time (never over an old one).
Only the newest BACKUP_KEEP of each kind are kept; only files with these
names are ever removed.
"""

import gzip
import os
import shutil
import socket
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path

from django.conf import settings
from django.db import DatabaseError, connection
from django.utils import timezone

from events.localtime import display_tz

from . import constants as C
from . import records


class BackupError(RuntimeError):
    pass


def backup_dir():
    env = os.environ.get(C.BACKUP_DIR_ENV)
    return Path(env) if env else Path.home() / C.BACKUP_DIR_NAME


def host():
    return socket.gethostname().split(".")[0][:C.HOST_MAX_LEN]


def local_now(now=None):
    return (now or timezone.now()).astimezone(display_tz())


def _new_path(d, prefix, stamp, why, suffix):
    """A name nothing has: -2, -3 ... if two land in the same second."""
    base = "%s-%s-%s-%s" % (prefix, host(), stamp, why)
    p = d / (base + suffix)
    n = 2
    while p.exists():
        p = d / ("%s-%d%s" % (base, n, suffix))
        n += 1
    return p


def _db_path():
    name = settings.DATABASES["default"]["NAME"]
    return Path(name) if name and str(name) != ":memory:" else None


def _check_space(d):
    db = _db_path()
    size = db.stat().st_size if db and db.exists() else 0
    need = size * C.FREE_SPACE_FACTOR + C.FREE_SPACE_MARGIN_BYTES
    free = shutil.disk_usage(d).free
    if free < need:
        raise BackupError("not enough free space in %s (%d MB free, %d MB wanted)"
                          % (d, free // 2**20, need // 2**20))


def _snapshot(dest_path):
    """The live DB (through Django's own connection) into a new SQLite file."""
    connection.ensure_connection()
    dst = sqlite3.connect(str(dest_path))
    try:
        connection.connection.backup(dst)
    finally:
        dst.close()


def _gzip_new(src, dest):
    with open(src, "rb") as fi, open(dest, "xb") as raw, \
            gzip.GzipFile(fileobj=raw, mode="wb") as fo:
        shutil.copyfileobj(fi, fo, C.COPY_CHUNK_BYTES)


def make_backup(why=C.WHY_MANUAL, now=None):
    """Make one dated whole-DB copy and one head records file.
    Returns {"db": Path, "records": Path, or None if the head tables are
    not there yet (before manage.py migrate)}."""
    if why not in C.WHY_CHOICES:
        raise BackupError("unknown reason %r" % (why,))
    d = backup_dir()
    d.mkdir(parents=True, exist_ok=True)
    _check_space(d)
    stamp = local_now(now).strftime(C.STAMP_FORMAT)
    db_out = _new_path(d, C.DB_PREFIX, stamp, why, C.DB_SUFFIX)
    rec_out = _new_path(d, C.RECORDS_PREFIX, stamp, why, C.RECORDS_SUFFIX)
    fd, tmp = tempfile.mkstemp(prefix=".partial-", suffix=".sqlite3", dir=str(d))
    os.close(fd)
    try:
        _snapshot(tmp)
        _gzip_new(tmp, db_out)
    except Exception:
        if db_out.exists():
            db_out.unlink()
        raise
    finally:
        os.unlink(tmp)
    try:
        text = records.export_json()
    except DatabaseError:       # heads tables not migrated yet: the DB copy still counts
        rec_out = None
    else:
        with open(rec_out, "x", encoding="utf-8") as f:
            f.write(text)
    prune()
    return {"db": db_out, "records": rec_out}


def _ours(prefix, suffix):
    d = backup_dir()
    if not d.is_dir():
        return []
    files = [p for p in d.iterdir()
             if p.is_file() and p.name.startswith(prefix + "-") and p.name.endswith(suffix)]
    return sorted(files, key=lambda p: (p.stat().st_mtime, p.name), reverse=True)


def db_backups():
    return _ours(C.DB_PREFIX, C.DB_SUFFIX)


def records_backups():
    return _ours(C.RECORDS_PREFIX, C.RECORDS_SUFFIX)


def prune(keep=C.BACKUP_KEEP):
    gone = []
    for files in (db_backups(), records_backups()):
        for p in files[keep:]:
            p.unlink()
            gone.append(p)
    return gone


def made_at(p):
    return local_now(datetime.fromtimestamp(p.stat().st_mtime, tz=dt_timezone.utc))


def has_backup_today(now=None):
    today = local_now(now).date()
    return any(made_at(p).date() == today for p in db_backups())


def status(now=None):
    """What the page shows: the newest copy, how old, how many, and where."""
    files = db_backups()
    newest = files[0] if files else None
    at = made_at(newest) if newest else None
    stale = (at is None or local_now(now) - at > timedelta(days=C.BACKUP_STALE_DAYS))
    return {"dir": str(backup_dir()), "count": len(files), "newest": newest,
            "newest_at": at, "stale": stale,
            "newest_records": (records_backups() or [None])[0]}


def find(name):
    """A backup file of ours by its bare name (no paths), or None."""
    for p in db_backups() + records_backups():
        if p.name == name:
            return p
    return None


# --- putting a whole-DB copy back (management command only, never the page) ---

def check_copy(path):
    """Unpack (if .gz) to a temp file and check it is a Sandbells SQLite DB.
    Returns the temp path (caller removes it)."""
    path = Path(path)
    if not path.is_file():
        raise BackupError("%s is not a file" % path)
    fd, tmp = tempfile.mkstemp(prefix=".restore-", suffix=".sqlite3",
                               dir=str(path.parent))
    os.close(fd)
    try:
        opener = gzip.open if path.name.endswith(".gz") else open
        with opener(path, "rb") as fi, open(tmp, "wb") as fo:
            shutil.copyfileobj(fi, fo, C.COPY_CHUNK_BYTES)
        con = sqlite3.connect(tmp)
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            has = con.execute("SELECT count(*) FROM sqlite_master WHERE type='table' "
                              "AND name='django_migrations'").fetchone()[0]
        finally:
            con.close()
    except (OSError, sqlite3.DatabaseError, EOFError) as e:
        os.unlink(tmp)
        raise BackupError("%s is not a readable database copy (%s)" % (path, e))
    if ok != "ok" or not has:
        os.unlink(tmp)
        raise BackupError("%s is not a Sandbells database (integrity %s)" % (path, ok))
    return Path(tmp)


def restore_db(path):
    """Copy a checked backup over the live DB, after first backing up the
    live DB (why=before-restore).  Returns that safety copy's paths."""
    tmp = check_copy(path)
    try:
        safety = make_backup(C.WHY_BEFORE_RESTORE)
        src = sqlite3.connect(str(tmp))
        try:
            connection.ensure_connection()
            src.backup(connection.connection)
        finally:
            src.close()
    finally:
        os.unlink(tmp)
    return safety
