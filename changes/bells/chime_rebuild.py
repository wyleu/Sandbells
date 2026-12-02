"""Rebuild Chimes sheets on this Pi from each tune's stored .ly master.

The admin's "Rebuild all tunes" button (and a per-tune Rebuild) starts
this as a background process so a gunicorn worker is not blocked for the
minutes LilyPond needs.  manage.py chime_rebuild is the same job, also
usable by hand.  The desk-Pi ly2chime + chime_load path is still a
fallback.  Stdlib and Django only.
"""

from __future__ import annotations

import fcntl
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from . import chimes as chime_files


CHIME_BUILD = "chime-build"
TOOLS_SUBDIR = ("tools", "chimes")
LILYPOND_CMD = "lilypond"
LILYPOND_VERSION_RE = re.compile(r"GNU LilyPond\s+(\d+)\.(\d+)(?:\.(\d+))?")
LILYPOND_MIN = (2, 24)                 # the version chime-build is proven with
LILYPOND_VERSION_TIMEOUT_S = 10
TUNE_TIMEOUT_S = 20 * 60               # one tune, four engravings, on a Pi 3
LOCK_WAIT_S = 3.0                      # child waits for start_job to drop the lock
LOCK_POLL_S = 0.15
LOG_TAIL_CHARS = 20000
STATUS_DIRNAME = "rebuild"
STATUS_FILE = "status.json"
LOG_FILE = "rebuild.log"
LOCK_FILE = "rebuild.lock"
STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_FINISHED = "finished"
TUNE_PENDING = "pending"
TUNE_RUNNING = "running"
TUNE_OK = "ok"
TUNE_FAILED = "failed"
TUNE_SKIPPED = "skipped"
INSTALL_STEP = "install-steps/22-lilypond.sh"
MISSING_LILYPOND = (
    "LilyPond 2.24 is not installed on this Pi, so the sheets cannot be "
    "rebuilt here.  On sandbells2 run:  bash ~/Code/Sandbells/%s true"
    % INSTALL_STEP
)
TOO_OLD_LILYPOND = (
    "LilyPond %s is installed, but Chimes needs 2.24 or newer.  "
    "On sandbells2 run:  bash ~/Code/Sandbells/%s true"
    % ("%s", INSTALL_STEP)
)
ALREADY_RUNNING = (
    "A rebuild is already running.  Open the rebuild status page to watch it."
)


class RebuildError(Exception):
    """The rebuild could not start or one tune failed."""


def repo_root() -> Path:
    """The Sandbells checkout (this file lives in changes/bells/)."""
    return Path(__file__).resolve().parents[2]


def chime_build_path() -> Path:
    return repo_root().joinpath(*TOOLS_SUBDIR, CHIME_BUILD)


def manage_py() -> Path:
    return Path(settings.BASE_DIR) / "manage.py"


def rebuild_dir() -> Path:
    path = chime_files.chimes_root() / STATUS_DIRNAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def status_path() -> Path:
    return rebuild_dir() / STATUS_FILE


def log_path() -> Path:
    return rebuild_dir() / LOG_FILE


def lock_path() -> Path:
    return rebuild_dir() / LOCK_FILE


def lilypond_cmd() -> str:
    return os.environ.get("LILYPOND", LILYPOND_CMD)


def parse_lilypond_version(text: str):
    """(major, minor, patch) from `lilypond --version` output, or None."""
    m = LILYPOND_VERSION_RE.search(text or "")
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def lilypond_version():
    """Installed LilyPond version, or None if it cannot be run."""
    try:
        done = subprocess.run(
            [lilypond_cmd(), "--version"],
            capture_output=True, text=True, timeout=LILYPOND_VERSION_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_lilypond_version(done.stdout or done.stderr or "")


def lilypond_ready() -> tuple[bool, str]:
    """True and a short description when LilyPond 2.24 (or newer) is on PATH."""
    cmd = lilypond_cmd()
    if cmd == LILYPOND_CMD and not shutil.which(cmd):
        return False, MISSING_LILYPOND
    ver = lilypond_version()
    if ver is None:
        return False, MISSING_LILYPOND
    if (ver[0], ver[1]) < LILYPOND_MIN:
        return False, TOO_OLD_LILYPOND % ".".join(str(p) for p in ver)
    return True, "LilyPond %s" % ".".join(str(p) for p in ver)


def poppler_ready() -> tuple[bool, str]:
    if chime_files.pdftoppm_path():
        return True, "pdftoppm is installed"
    return False, chime_files.MISSING_POPPLER_MESSAGE


def rebuild_ready() -> tuple[bool, str]:
    ok, msg = lilypond_ready()
    if not ok:
        return False, msg
    pok, pmsg = poppler_ready()
    if not pok:
        return False, pmsg
    if not chime_build_path().is_file():
        return False, "chime-build was not found at %s" % chime_build_path()
    return True, msg


def _empty_status(**extra) -> dict:
    data = {
        "state": STATE_IDLE,
        "started_at": None,
        "finished_at": None,
        "pid": None,
        "command": None,
        "tunes": [],
        "message": "",
    }
    data.update(extra)
    return data


def read_status() -> dict:
    path = status_path()
    if not path.is_file():
        return _empty_status()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return _empty_status(message="the rebuild status file could not be read")
    if not isinstance(data, dict):
        return _empty_status()
    return data


def write_status(data: dict) -> None:
    path = status_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=False))
    tmp.replace(path)


def pid_is_running(pid) -> bool:
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError, TypeError):
        return False
    return True


def job_is_running(data=None) -> bool:
    data = data if data is not None else read_status()
    return data.get("state") == STATE_RUNNING and pid_is_running(data.get("pid"))


def _now():
    return timezone.now().isoformat()


def _append_log(text: str) -> None:
    with log_path().open("a", encoding="utf-8") as fh:
        fh.write(text)
        if text and not text.endswith("\n"):
            fh.write("\n")


def log_tail(max_chars: int = LOG_TAIL_CHARS) -> str:
    path = log_path()
    if not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if len(text) > max_chars:
        return text[-max_chars:]
    return text


def _tune_row(tune, status=TUNE_PENDING, message="", seconds=None) -> dict:
    return {
        "slug": tune.slug,
        "title": str(tune),
        "status": status,
        "message": message,
        "seconds": seconds,
    }


def _update_tune(data: dict, slug: str, **fields) -> None:
    for row in data.get("tunes") or []:
        if row.get("slug") == slug:
            row.update(fields)
            break


def _try_lock(wait_s: float = 0.0):
    """An exclusive file lock, or None if another rebuild holds it."""
    fh = lock_path().open("a+")
    deadline = time.monotonic() + wait_s
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fh.close()
                return None
            time.sleep(LOCK_POLL_S)


def _unlock(fh) -> None:
    if fh is None:
        return
    try:
        fcntl.flock(fh, fcntl.LOCK_UN)
    except OSError:
        pass
    fh.close()


def start_job(slugs=None, *, manage_args=None, label=None,
              extra=None) -> tuple[bool, str]:
    """Start a background rebuild.  slugs=None means every tune that has a .ly.

    manage_args (a list after manage.py) starts another detached job in the
    same lock, status file and log instead (add-a-tune-from-.ly uses it);
    label is what the status file records as the command, extra more
    status fields.  Returns (started, message).  Does not wait for LilyPond.
    """
    ready, msg = rebuild_ready()
    if not ready:
        return False, msg
    if job_is_running():
        return False, ALREADY_RUNNING
    lock = _try_lock(0)
    if lock is None:
        return False, ALREADY_RUNNING
    try:
        if job_is_running():
            return False, ALREADY_RUNNING
        cmd = [sys.executable, str(manage_py())]
        if manage_args:
            cmd.extend(manage_args)
        else:
            cmd.append("chime_rebuild")
            if slugs:
                cmd.extend(list(slugs))
            else:
                cmd.append("--all")
        command = label if label is not None else (
            "all" if not slugs else list(slugs))
        extra = dict(extra or {})
        log = log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("")
        write_status(_empty_status(
            state=STATE_RUNNING, started_at=_now(), pid=os.getpid(),
            command=command, message="Starting…", **extra,
        ))
        try:
            with log.open("ab") as fh:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(settings.BASE_DIR),
                    stdin=subprocess.DEVNULL,
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    close_fds=True,
                )
        except OSError as e:
            write_status(_empty_status(
                state=STATE_FINISHED, started_at=_now(), finished_at=_now(),
                message="The rebuild could not be started: %s" % e,
            ))
            return False, "The rebuild could not be started: %s" % e
        write_status(_empty_status(
            state=STATE_RUNNING, started_at=_now(), pid=proc.pid,
            command=command, message="Starting…", **extra,
        ))
        return True, (
            "The rebuild has started.  Open the rebuild status page to "
            "watch each tune finish."
        )
    finally:
        _unlock(lock)


def _tunes_for(slugs):
    from .models import ChimeTune
    qs = ChimeTune.objects.all().order_by("order", "title", "song_version")
    if slugs:
        wanted = list(slugs)
        found = {t.slug: t for t in qs.filter(slug__in=wanted)}
        missing = [s for s in wanted if s not in found]
        return [found[s] for s in wanted if s in found], missing
    return list(qs), []


def run_job(slugs=None) -> dict:
    """Run the rebuild in this process (the management command, or tests)."""
    lock = _try_lock(LOCK_WAIT_S)
    if lock is None:
        data = _empty_status(
            state=STATE_FINISHED, started_at=_now(), finished_at=_now(),
            pid=os.getpid(), command="all" if not slugs else list(slugs),
            message=ALREADY_RUNNING,
        )
        return data
    try:
        return _run_job_body(slugs)
    finally:
        _unlock(lock)


def _run_job_body(slugs=None) -> dict:
    ready, msg = rebuild_ready()
    data = _empty_status(
        state=STATE_RUNNING, started_at=_now(), pid=os.getpid(),
        command="all" if not slugs else list(slugs),
        message=msg if not ready else "",
    )
    if not ready:
        data["state"] = STATE_FINISHED
        data["finished_at"] = _now()
        data["message"] = msg
        write_status(data)
        _append_log(msg)
        return data

    tunes, missing = _tunes_for(slugs)
    data["tunes"] = [_tune_row(t) for t in tunes]
    for slug in missing:
        data["tunes"].append({
            "slug": slug, "title": slug, "status": TUNE_FAILED,
            "message": "no tune with this slug", "seconds": None,
        })
    write_status(data)
    _append_log("Rebuild started at %s (%s)\n" % (
        data["started_at"], "all tunes" if not slugs else ", ".join(slugs)))

    for tune in tunes:
        if not tune.ly:
            _update_tune(data, tune.slug, status=TUNE_SKIPPED,
                         message="no stored .ly (this tune was loaded as a PDF or picture only)")
            write_status(data)
            _append_log("SKIPPED %s: no stored .ly\n" % tune.slug)
            continue
        _update_tune(data, tune.slug, status=TUNE_RUNNING, message="Building…")
        write_status(data)
        _append_log("\n===== %s (%s) =====\n" % (tune, tune.slug))
        started = time.monotonic()
        ok, message = rebuild_one(tune)
        seconds = round(time.monotonic() - started, 1)
        _update_tune(data, tune.slug,
                     status=TUNE_OK if ok else TUNE_FAILED,
                     message=message, seconds=seconds)
        write_status(data)
        _append_log("%s %s in %ss: %s\n" % (
            "OK" if ok else "FAILED", tune.slug, seconds, message))

    data["state"] = STATE_FINISHED
    data["finished_at"] = _now()
    ok_n = sum(1 for r in data["tunes"] if r["status"] == TUNE_OK)
    fail_n = sum(1 for r in data["tunes"] if r["status"] == TUNE_FAILED)
    skip_n = sum(1 for r in data["tunes"] if r["status"] == TUNE_SKIPPED)
    data["message"] = "Finished: %d OK, %d FAILED." % (ok_n, fail_n)
    if skip_n:
        data["message"] = data["message"][:-1] + ", %d skipped." % skip_n
    write_status(data)
    _append_log("\n%s\n" % data["message"])
    return data


def rebuild_one(tune) -> tuple[bool, str]:
    """Build one stored .ly with chime-build and load the bundle back.  Keep the slug."""
    if not tune.ly:
        return False, "this tune has no stored .ly to rebuild from"
    src_dir = tune.ly_dir()
    names = tune.ly_files()
    if src_dir is None or not names:
        return False, "the stored .ly folder is missing"
    build = chime_build_path()
    if not build.is_file():
        return False, "chime-build was not found at %s" % build
    main = Path(tune.ly.name).name
    if main not in names:
        return False, "the master .ly %s is not in the stored folder" % main

    # Always --allow on an admin/CLI rebuild: a tune already on the stand
    # (including God Rest's off-bell placeholders) must not be dropped.
    # The slug, title, version, order and enable flag are kept.
    with tempfile.TemporaryDirectory(prefix="chime-rebuild-") as tmp:
        tmp = Path(tmp)
        work = tmp / "ly"
        out = tmp / "out"
        work.mkdir()
        out.mkdir()
        for name in names:
            shutil.copy2(src_dir / name, work / name)
        cmd = [
            sys.executable, str(build), str(work / main),
            "-o", str(out),
            "--slug", tune.slug,
            "--title", tune.title,
            "--song-version", str(tune.song_version),
            "--allow",
        ]
        try:
            done = subprocess.run(
                cmd, capture_output=True, text=True, timeout=TUNE_TIMEOUT_S,
                cwd=str(work))
        except subprocess.TimeoutExpired:
            return False, "chime-build did not finish in time (more than %d minutes)" % (
                TUNE_TIMEOUT_S // 60)
        except OSError as e:
            return False, "chime-build could not be started: %s" % e
        output = (done.stdout or "") + (done.stderr or "")
        if output:
            _append_log(output)
        if done.returncode != 0:
            return False, _short_fail(output) or (
                "chime-build failed (exit %d)" % done.returncode)
        zips = list(out.glob("*.chime.zip"))
        if zips:
            return _load_built(tune, zips[0], output)
        folder = out / tune.slug
        if not (folder / "tune.json").is_file():
            return False, "chime-build wrote no bundle"
        return _load_built(tune, folder, output)


def _load_built(tune, path, build_output: str) -> tuple[bool, str]:
    buf = io.StringIO()
    try:
        call_command(
            "chime_load", str(path),
            title=tune.title,
            song_version=tune.song_version,
            order=tune.order,
            disable=not tune.enable,
            stdout=buf)
    except CommandError as e:
        return False, "the new bundle could not be loaded: %s" % e
    note = "rebuilt, slug %s kept" % tune.slug
    if "WARNING" in build_output or "not on the 8 bells" in (buf.getvalue() + build_output):
        note += " (some notes are not on the 8 bells; the sheet was still made)"
    return True, note


def _short_fail(output: str) -> str:
    lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    # Prefer the last useful error line over a long LilyPond dump.
    for ln in reversed(lines):
        low = ln.lower()
        if any(w in low for w in ("error", "fail", "fatal", "stop")):
            return ln[:400]
    return lines[-1][:400]
