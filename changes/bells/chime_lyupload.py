"""Add a tune from a .ly file (the admin form, and the chime_lyupload command).

The flow, with nothing slow in a web request:

  1. create_upload()   keeps the file(s) under <chimes root>/uploads/<token>/.
  2. start_check()     a detached `manage.py chime_lyupload --run-check TOKEN`
                       runs `ly2chime --check-only --allow` (the very check
                       the desk tool does: LilyPond twice, every note listed)
                       and parse_report() turns its text into check.json:
                       errors, bar-check warnings, notes off the 8 bells.
  3. the review page   shows them in plain words; the person goes back or
                       builds anyway, and chooses replace / new version.
  4. start_build()     a detached `manage.py chime_lyupload --run-build TOKEN`
                       in the SAME lock, status.json and rebuild.log as
                       Rebuild: ly2chime --no-build, then chime-build, then
                       chime_load (which keeps the earlier .ly as a version).

No model change and no migration: everything waiting lives in files.
"""

import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

from django.conf import settings
from django.core.management import call_command, CommandError
from django.urls import NoReverseMatch, reverse
from django.utils.text import slugify

from . import chime_rebuild, chimes as chime_files
from .chime_rebuild import (
    STATE_FINISHED, STATE_RUNNING, TUNE_FAILED, TUNE_OK, TUNE_RUNNING,
)
from .models import CHIME_ORDER_DEFAULT, CHIME_SLUG_MAX, CHIME_TITLE_MAX

UPLOADS_DIRNAME = "uploads"
LY2CHIME = "ly2chime"
TOKEN_RE = re.compile(r"^[0-9a-f]{16}$")
MAX_LY_BYTES = 512 * 1024
MAX_EXTRA_FILES = 8
MAX_SHOWN_PROBLEMS = 40
KEEP_DAYS = 7
CHECK_TIMEOUT_S = 10 * 60
CHECK_STATE_CHECKING = "checking"
CHECK_STATE_DONE = "done"
CHECK_STATE_FAILED = "failed"
CHOICE_CREATE = "create"
CHOICE_REPLACE = "replace"
CHOICE_NEW = "new"

# LilyPond Scheme that starts programs on the Pi.  Not a sandbox (LilyPond has
# no usable one for chime-build); it turns away the obvious ones, and only
# staff who can already edit tunes reach the form.
UNSAFE_SCHEME_RE = re.compile(
    r"\(\s*(?:system|popen|open-pipe\*?|open-input-pipe|open-output-pipe|"
    r"primitive-eval|primitive-load)\b|ice-9\s+popen", re.I)
HEADER_RE = re.compile(r"\\header\s*\{", re.I)
HEADER_TITLE_RE = re.compile(r'(?:^|[\s{])title\s*=\s*"((?:[^"\\]|\\.)*)"')
TIME_RE = re.compile(r"\\time\s+(\d+)\s*/\s*(\d+)")
BELL_COLOURS = "bell-colours.ily"

UPLOAD_JSON = "upload.json"
CHECK_JSON = "check.json"
PLAN_JSON = "plan.json"


class UploadError(Exception):
    """Something wrong with the file; the message is plain words."""


# ---------------------------------------------------------------- the store

def uploads_root() -> Path:
    return chime_files.chimes_root() / UPLOADS_DIRNAME


def valid_token(token) -> bool:
    return bool(token) and bool(TOKEN_RE.match(str(token)))


def upload_dir(token: str) -> Path:
    if not valid_token(token):
        raise UploadError("That upload link is not valid.")
    return uploads_root() / token


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def header_title(text: str) -> str:
    """The first title = "..." inside the first \\header { } (else '')."""
    m = HEADER_RE.search(text or "")
    if not m:
        return ""
    t = HEADER_TITLE_RE.search(text, m.end())
    if not t:
        return ""
    return t.group(1).replace('\\"', '"').replace("\\\\", "\\").strip()


def clean_title(title: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", title or "")).strip()[:CHIME_TITLE_MAX]


def title_from_name(name: str) -> str:
    return clean_title(re.sub(r"[-_]+", " ", Path(name).stem)).title()


def validate_ly_bytes(name: str, data: bytes) -> str:
    """The text of an uploaded .ly/.ily, or UploadError in plain words."""
    if not chime_files.ly_include_name_ok(name):
        raise UploadError(
            "“%s” is not a LilyPond file. Its name must end in .ly (or .ily "
            "for an extra file) and have no folder in it." % name)
    if not data.strip():
        raise UploadError("“%s” is empty." % name)
    if len(data) > MAX_LY_BYTES:
        raise UploadError("“%s” is too big (over %d KB) to be a tune." % (
            name, MAX_LY_BYTES // 1024))
    if b"\x00" in data:
        raise UploadError("“%s” is not a text file." % name)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UploadError(
            "“%s” is not plain text in UTF-8. Save it again from your "
            "LilyPond editor as UTF-8." % name) from None
    if UNSAFE_SCHEME_RE.search(text):
        raise UploadError(
            "“%s” has a LilyPond command that runs programs on the computer. "
            "That is not allowed here." % name)
    return text


def create_upload(main_name: str, main_bytes: bytes, extras=(), title="") -> str:
    """Keep the files and return the token.  extras = [(name, bytes)]."""
    main_name = Path(main_name or "").name
    if Path(main_name).suffix.lower() != ".ly":
        raise UploadError("Please choose a LilyPond file that ends in .ly.")
    text = validate_ly_bytes(main_name, main_bytes)
    extras = list(extras)
    if len(extras) > MAX_EXTRA_FILES:
        raise UploadError("Too many extra files (at most %d)." % MAX_EXTRA_FILES)
    seen = {main_name.lower()}
    for name, data in extras:
        validate_ly_bytes(name, data)
        if name.lower() in seen:
            raise UploadError("The file name “%s” is used twice." % name)
        seen.add(name.lower())
    typed = clean_title(title)
    ht = clean_title(header_title(text))
    chosen = typed or ht or title_from_name(main_name)
    if not slugify(chosen):
        raise UploadError("Please give the tune a title with some letters or numbers in it.")
    purge_old_uploads()
    token = secrets.token_hex(8)
    folder = uploads_root() / token
    folder.mkdir(parents=True, exist_ok=False)
    (folder / main_name).write_bytes(main_bytes)
    for name, data in extras:
        (folder / name).write_bytes(data)
    _write_json(folder / UPLOAD_JSON, {
        "token": token, "main": main_name, "extras": [n for n, _ in extras],
        "title": chosen, "header_title": ht,
        "created": chime_rebuild._now(),
    })
    return token


def read_upload(token: str):
    folder = upload_dir(token)
    data = _read_json(folder / UPLOAD_JSON)
    if data is None or not (folder / data.get("main", "-")).is_file():
        return None
    return data


def purge_old_uploads() -> None:
    root = uploads_root()
    if not root.is_dir():
        return
    cutoff = time.time() - KEEP_DAYS * 86400
    for child in root.iterdir():
        try:
            if TOKEN_RE.match(child.name) and child.is_dir() and child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
        except OSError:
            pass


def discard_upload(token: str) -> None:
    if valid_token(token):
        shutil.rmtree(uploads_root() / token, ignore_errors=True)


# ------------------------------------------------------ reading the report

MSG_RE = re.compile(
    r"^\s+(?P<sev>ERROR|warning), (?P<where>(?:bar (?P<bar>\d+)(?: beat (?P<beat>[\d.]+))?, )?"
    r"line (?P<line>\d+), column (?P<col>\d+)): (?P<rest>.*)$")
SRC_RE = re.compile(r"^\s+(?P<n>\d+) \| (?P<src>.*)$")
OTHER_RE = re.compile(r"^\s+(?P<sev>error|warning|fatal error|programming error) in (?P<where>.+?): (?P<msg>.*)$")
FATAL_RE = re.compile(r"^\s+(?:fatal error|error|programming error):\s*(?P<msg>.*)$")
LILY_RE = re.compile(r"^(?:(?P<plain>.*?) )?\(LilyPond: (?P<msg>.*)\)$")
STEP_RE = re.compile(r"^step (?P<n>1 and 2|1|2)\b")
OFF_RE = re.compile(
    r"^\s+(?P<where>(?:bar (?P<bar>\d+)(?: beat (?P<beat>[\d.]+))?, )?"
    r"line (?P<line>\d+), column (?P<col>\d+)): (?P<name>\S.*)$")
ADVICE_RE = re.compile(r"^\s{4,}(?:advice: )?(?P<text>\S.*)$")
COUNT_RE = re.compile(
    r"^\s+(?P<notes>\d+) notes, (?:no warnings|(?P<warn>\d+) warning\(s\)), "
    r"tune: (?P<tune>.*?)(?:, title: (?P<title>.*))?$")
FOLD_RE = re.compile(r"^\s+folded (?P<n>[+-]?\d+) semitones")
BARCHECK_RE = re.compile(r"barcheck failed at:\s*(\d+)\s*/\s*(\d+)", re.I)
MISSING_FILE_RE = re.compile(r"(?:cannot|can't|could not|unable to) find file:?\s*[`'\"“]+([^`'\"”]+)", re.I)


def beats_words(x: Fraction) -> str:
    whole = int(x)
    frac = x - whole
    names = {Fraction(1, 2): "½", Fraction(1, 4): "¼", Fraction(3, 4): "¾"}
    if frac == 0:
        n = str(whole)
    elif frac in names:
        n = ("%d%s" % (whole, names[frac])) if whole else names[frac]
    else:
        n = ("%.2f" % float(x)).rstrip("0").rstrip(".")
    one = x == 1 or (whole == 0 and frac in names)
    return "%s beat%s" % (n, "" if one else "s")


def time_signature_at(text: str, line: int, col: int):
    """(numerator, denominator) of the last \\time before line/col (4/4 when none)."""
    lines = (text or "").splitlines()
    upto = "\n".join(lines[:max(line - 1, 0)] + [lines[line - 1][:max(col - 1, 0)] if 0 < line <= len(lines) else ""])
    upto = re.sub(r"%[^\n]*", "", upto)
    found = TIME_RE.findall(upto)
    if found:
        return int(found[-1][0]), int(found[-1][1])
    return 4, 4


def bar_text_before(text: str, line: int, col: int) -> str:
    """The notes between the bar line before the failing check and the check
    (the displayed column is just after the check's own |)."""
    lines = (text or "").splitlines()
    if not (0 < line <= len(lines)):
        return ""
    idx = max(col - 2, 0)
    parts, i, here = [], line - 1, lines[line - 1][:idx]
    while True:
        cut = here.rfind("|")
        if cut >= 0:
            parts.append(here[cut + 1:])
            break
        parts.append(here)
        i -= 1
        if i < 0 or len(parts) > 6:
            break
        here = re.sub(r"%.*", "", lines[i])
    text = " ".join(reversed(parts))
    text = text.rsplit("{", 1)[-1]
    text = re.sub(r"\\(?:break|pageBreak)\b", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return ("…" + text[-120:]) if len(text) > 120 else text


def barcheck_words(pos: Fraction, ts) -> str:
    """LilyPond's 'barcheck failed at: p' says the bar so far is p (of a whole
    note) long when the | came.  In beats: the bar before it is (bar - p)
    short, or p too long."""
    num, den = ts
    beats, bar = pos * den, Fraction(num)
    if 0 < beats < bar:
        return (
            "This bar line (|) comes %s after the start of a %d/%d bar, which "
            "should have %s. So the bar just before it is either %s too short "
            "or %s too long. A wrong bar also moves every bar line after it."
            % (beats_words(beats), num, den, beats_words(bar),
               beats_words(bar - beats), beats_words(beats)))
    return (
        "The notes before this bar line (|) do not add up to whole %d/%d "
        "bars (%s each). A wrong bar also moves every bar line after it."
        % (num, den, beats_words(bar)))


def _problem(kind, sev, line, col, words, lily="", text="", bar=None, beat=None):
    return {"kind": kind, "severity": sev, "line": line, "col": col,
            "words": words, "lily": lily, "text": text, "bar_text": "",
            "bar": bar, "beat": beat}


def parse_report(stdout: str, stderr: str, returncode: int, source: str) -> dict:
    """ly2chime --check-only text -> {'ok', 'errors', 'problems', 'summary'...}.

    ok is True when ly2chime could read the tune.  Step 2 (the music alone)
    is preferred to step 1 (the file as it is) because step 1 repeats a
    warning once per \\score copy in a decorated file."""
    sections = {"1": [], "2": []}
    section = "1"
    saw_step2 = False
    off, off_advice, summary = [], "", {}
    last_msg = None
    in_off = False
    fatal = []
    for raw in (stdout or "").splitlines():
        line = raw.rstrip()
        st = STEP_RE.match(line)
        if st:
            n = st.group("n")
            section = "2" if n == "2" else "1"
            if n in ("2", "1 and 2"):
                saw_step2 = True
            in_off = False
            continue
        if line.startswith("NOT ON THE 8 BELLS"):
            in_off, last_msg = True, None
            continue
        if in_off:
            m = OFF_RE.match(line)
            if m and not line.lstrip().startswith(("advice", "...")):
                off.append({"line": int(m.group("line")), "col": int(m.group("col")),
                            "bar": m.group("bar"), "beat": m.group("beat"),
                            "name": m.group("name").strip(), "where": m.group("where")})
                continue
            a = ADVICE_RE.match(line)
            if a and not off_advice and line.startswith("    "):
                off_advice = a.group("text")
                continue
            if line.strip().startswith("..."):
                continue
        c = COUNT_RE.match(line)
        if c:
            summary.update(notes=int(c.group("notes")), tune=c.group("tune"),
                           title=(c.group("title") or "").strip())
            in_off = False
            continue
        f = FOLD_RE.match(line)
        if f:
            summary["fold"] = int(f.group("n"))
            continue
        if "already in the tower range" in line:
            summary["fold"] = 0
            continue
        m = MSG_RE.match(line)
        if m:
            rest = m.group("rest")
            lily = LILY_RE.match(rest)
            plain, lmsg = (lily.group("plain") or "", lily.group("msg")) if lily else (rest, "")
            sev = "error" if m.group("sev") == "ERROR" else "warning"
            kind = "error" if sev == "error" else (
                "spelling" if not lily else "warning")
            if BARCHECK_RE.search(lmsg or rest):
                kind = "barcheck"
            item = _problem(kind, sev, int(m.group("line")), int(m.group("col")),
                            plain or lmsg, lmsg, "", m.group("bar"), m.group("beat"))
            if kind == "barcheck":
                bm = BARCHECK_RE.search(lmsg or rest)
                item["pos"] = [int(bm.group(1)), int(bm.group(2))]
            sections[section].append(item)
            last_msg = item
            continue
        s = SRC_RE.match(line)
        if s and last_msg and int(s.group("n")) == last_msg["line"] and not last_msg["text"]:
            last_msg["text"] = s.group("src")
            continue
        o = OTHER_RE.match(line)
        if o:
            item = _problem("warning", "error" if "error" in o.group("sev") else "warning",
                            None, None, "In %s: %s" % (o.group("where"), o.group("msg")),
                            o.group("msg"))
            sections[section].append(item)
            last_msg = None
            continue
        fm = FATAL_RE.match(line)
        if fm:
            sections[section].append(_problem("error", "error", None, None, fm.group("msg")))
    for ln in (stderr or "").splitlines():
        ln = ln.strip()
        if ln.startswith("ly2chime:"):
            fatal.append(ln[len("ly2chime:"):].strip())

    chosen = sections["2"] if saw_step2 else sections["1"]
    if saw_step2 and not chosen and sections["1"] and any(
            i["severity"] == "error" for i in sections["1"]):
        chosen = sections["1"]
    seen, items = set(), []
    for it in chosen:
        key = (it["severity"], it["line"], it["col"], it["lily"] or it["words"])
        if key not in seen:
            seen.add(key)
            items.append(it)

    errors = [i for i in items if i["severity"] == "error"]
    if any(e["line"] for e in errors):
        # LilyPond's closing "failed files: ..." line says nothing new.
        errors = [e for e in errors if e["line"] or not e["words"].startswith("failed files")]
    problems = [i for i in items if i["severity"] != "error"]
    lines = (source or "").splitlines()
    for it in errors + problems:
        if it["line"] and not it["text"] and 0 < it["line"] <= len(lines):
            it["text"] = lines[it["line"] - 1].strip()
        if it["kind"] == "barcheck" and it["line"]:
            ts = time_signature_at(source, it["line"], it["col"])
            num, den = it["pos"]
            it["words"] = barcheck_words(Fraction(num, den), ts)
            it["bar_text"] = bar_text_before(source, it["line"], it["col"])
        mf = MISSING_FILE_RE.search(it["lily"] or "")
        if mf:
            it["words"] = (
                "The file refers to “%s”, which is not here. Add it as an "
                "extra file on the first page, or take that \\include line "
                "out." % mf.group(1))
    if returncode != 0 and not errors:
        words = fatal[-1] if fatal else "LilyPond could not read this file."
        errors.append(_problem("error", "error", None, None, words))
    problems.sort(key=lambda i: (i["line"] or 0, i["col"] or 0))
    errors.sort(key=lambda i: (i["line"] or 0, i["col"] or 0))
    return {
        "ok": returncode == 0 and not errors,
        "errors": errors, "problems": problems, "off_bells": off,
        "off_advice": off_advice, "summary": summary,
        "barchecks": sum(1 for i in problems if i["kind"] == "barcheck"),
    }


# --------------------------------------------------------------- the check

def ly2chime_path() -> Path:
    return chime_rebuild.repo_root().joinpath(*chime_rebuild.TOOLS_SUBDIR, LY2CHIME)


def read_check(token: str):
    return _read_json(upload_dir(token) / CHECK_JSON)


def start_check(token: str) -> tuple[bool, str]:
    folder = upload_dir(token)
    _write_json(folder / CHECK_JSON, {
        "state": CHECK_STATE_CHECKING, "started_at": chime_rebuild._now(),
        "pid": None})
    cmd = [sys.executable, str(chime_rebuild.manage_py()),
           "chime_lyupload", "--run-check", token]
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(settings.BASE_DIR),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except OSError as e:
        msg = "The check could not be started: %s" % e
        _write_json(folder / CHECK_JSON, {"state": CHECK_STATE_FAILED, "message": msg})
        return False, msg
    _write_json(folder / CHECK_JSON, {
        "state": CHECK_STATE_CHECKING, "started_at": chime_rebuild._now(),
        "pid": proc.pid})
    return True, "Checking"


def check_state(token: str) -> dict:
    """check.json, with a check whose process has died turned into a failure."""
    data = read_check(token) or {"state": CHECK_STATE_FAILED,
                                 "message": "This check has not been started."}
    if data.get("state") == CHECK_STATE_CHECKING:
        pid = data.get("pid")
        started = data.get("started_at") or ""
        if pid and not chime_rebuild.pid_is_running(pid):
            data = {"state": CHECK_STATE_FAILED, "message":
                    "The check stopped before it finished. Please go back and try again."}
        elif started and _age_s(started) > CHECK_TIMEOUT_S + 60:
            data = {"state": CHECK_STATE_FAILED, "message":
                    "The check took too long. Please go back and try again."}
    return data


def _age_s(iso: str) -> float:
    from django.utils.dateparse import parse_datetime
    from django.utils import timezone
    when = parse_datetime(iso)
    return (timezone.now() - when).total_seconds() if when else 0


def run_check(token: str) -> dict:
    """Run the bar check now (in this process) and write check.json."""
    folder = upload_dir(token)
    up = read_upload(token)
    if up is None:
        raise UploadError("That upload is not there any more.")
    started = time.monotonic()
    cmd = [sys.executable, str(ly2chime_path()), str(folder / up["main"]),
           "--check-only", "--allow"]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, cwd=str(folder),
                              timeout=CHECK_TIMEOUT_S, errors="replace")
    except subprocess.TimeoutExpired:
        data = {"state": CHECK_STATE_FAILED,
                "message": "LilyPond did not finish in %d minutes." % (CHECK_TIMEOUT_S // 60)}
        _write_json(folder / CHECK_JSON, data)
        return data
    except OSError as e:
        data = {"state": CHECK_STATE_FAILED, "message": "The check could not run: %s" % e}
        _write_json(folder / CHECK_JSON, data)
        return data
    source = (folder / up["main"]).read_text(encoding="utf-8-sig", errors="replace")
    report = parse_report(done.stdout, done.stderr, done.returncode, source)
    report.update(
        state=CHECK_STATE_DONE, returncode=done.returncode,
        seconds=round(time.monotonic() - started, 1),
        raw=((done.stdout or "") + (done.stderr or ""))[-30000:],
        finished_at=chime_rebuild._now())
    _write_json(folder / CHECK_JSON, report)
    return report


# ------------------------------------------------- matching and the choice

def find_matches(title: str) -> list:
    """Tunes already in the catalogue with this title (any case) or slug."""
    from .models import ChimeTune
    title = clean_title(title)
    slug = slugify(title)[:CHIME_SLUG_MAX]
    found = {}
    for t in ChimeTune.objects.all():
        if t.title.casefold() == title.casefold() or (slug and t.slug == slug):
            found[t.pk] = t
    return sorted(found.values(), key=lambda t: (t.order, t.title, t.song_version))


def make_plan(token: str, title: str, choice: str, enable=None) -> dict:
    """Validate the person's choice and return (and save) plan.json.

    choice: 'create', 'replace:<pk>' or 'new:<pk>'.  Replace keeps that tune's
    title, version, order, slug and shown/hidden; a new version is a new
    version number of that tune's title, same order, hidden unless enable."""
    from .models import ChimeTune
    up = read_upload(token)
    if up is None:
        raise UploadError("That upload is not there any more.")
    title = clean_title(title)
    if not title or not slugify(title):
        raise UploadError("Please give the tune a title.")
    matches = find_matches(title)
    kind, _, pk = (choice or "").partition(":")
    if matches and kind not in (CHOICE_REPLACE, CHOICE_NEW):
        raise UploadError(
            "A tune called “%s” is already there. Choose whether to replace "
            "it or to add this as a new version." % matches[0].title)
    if kind in (CHOICE_REPLACE, CHOICE_NEW):
        target = next((t for t in matches if str(t.pk) == pk), None)
        if target is None:
            raise UploadError("That tune is not there any more. Please choose again.")
    else:
        kind, target = CHOICE_CREATE, None
    if kind == CHOICE_REPLACE:
        plan = {"mode": kind, "title": target.title, "song_version": target.song_version,
                "order": target.order, "enable": target.enable, "slug": target.slug,
                "tune_pk": target.pk}
    elif kind == CHOICE_NEW:
        newest = max(ChimeTune.objects.filter(title=target.title)
                     .values_list("song_version", flat=True) or [1])
        ver = newest + 1
        plan = {"mode": kind, "title": target.title, "song_version": ver,
                "order": target.order, "enable": bool(enable) if enable is not None else False,
                "slug": slugify("%s v%d" % (target.title, ver))[:CHIME_SLUG_MAX],
                "tune_pk": target.pk}
    else:
        plan = {"mode": kind, "title": title, "song_version": 1,
                "order": CHIME_ORDER_DEFAULT,
                "enable": True if enable is None else bool(enable),
                "slug": slugify(title)[:CHIME_SLUG_MAX], "tune_pk": None}
    plan["upload_title"] = title
    _write_json(upload_dir(token) / PLAN_JSON, plan)
    return plan


def read_plan(token: str):
    return _read_json(upload_dir(token) / PLAN_JSON)


# ---------------------------------------------------------------- the build

def start_build(token: str) -> tuple[bool, str]:
    up = read_upload(token)
    plan = read_plan(token)
    if up is None or plan is None:
        return False, "That upload is not ready to build."
    row = {"slug": plan["slug"], "title": plan["title"], "status": TUNE_RUNNING,
           "message": "Starting…", "seconds": None}
    return chime_rebuild.start_job(
        manage_args=["chime_lyupload", "--run-build", token],
        label=["add-from-ly", up["main"]],
        extra={"tunes": [row], "upload_token": token})


def run_build(token: str) -> dict:
    """Build the planned tune in this process under the rebuild lock."""
    lock = chime_rebuild._try_lock(chime_rebuild.LOCK_WAIT_S)
    if lock is None:
        return chime_rebuild._empty_status(
            state=STATE_FINISHED, started_at=chime_rebuild._now(),
            finished_at=chime_rebuild._now(), pid=os.getpid(),
            message=chime_rebuild.ALREADY_RUNNING)
    try:
        return _run_build_body(token)
    finally:
        chime_rebuild._unlock(lock)


def _run_build_body(token: str) -> dict:
    up, plan = read_upload(token), read_plan(token)
    data = chime_rebuild._empty_status(
        state=STATE_RUNNING, started_at=chime_rebuild._now(), pid=os.getpid(),
        command=["add-from-ly", (up or {}).get("main", "")], upload_token=token)
    if up is None or plan is None:
        data.update(state=STATE_FINISHED, finished_at=chime_rebuild._now(),
                    message="That upload is not ready to build.")
        chime_rebuild.write_status(data)
        return data
    row = {"slug": plan["slug"], "title": plan["title"], "status": TUNE_RUNNING,
           "message": "Making the sheet…", "seconds": None}
    data["tunes"] = [row]
    ready, msg = chime_rebuild.rebuild_ready()
    if not ready:
        row.update(status=TUNE_FAILED, message=msg)
        data.update(state=STATE_FINISHED, finished_at=chime_rebuild._now(), message=msg)
        chime_rebuild.write_status(data)
        chime_rebuild._append_log(msg)
        return data
    chime_rebuild.write_status(data)
    chime_rebuild._append_log("Add a tune from %s, started at %s\n" % (
        up["main"], data["started_at"]))
    started = time.monotonic()
    ok, message, tune = _build_and_load(up, plan, token, row, data)
    row.update(status=TUNE_OK if ok else TUNE_FAILED, message=message,
               seconds=round(time.monotonic() - started, 1))
    if ok and tune is not None:
        try:
            row["admin_url"] = reverse("admin:bells_chimetune_change", args=[tune.pk])
        except NoReverseMatch:
            pass
        row["slug"] = tune.slug
        discard_upload(token)
    data.update(state=STATE_FINISHED, finished_at=chime_rebuild._now(),
                message=("Finished: the tune was %s." % (
                    "replaced" if plan["mode"] == CHOICE_REPLACE else "added") if ok else
                         "Finished: the tune was NOT added. Nothing in the catalogue was changed."))
    chime_rebuild.write_status(data)
    chime_rebuild._append_log("\n%s %s in %ss: %s\n" % (
        "OK" if ok else "FAILED", plan["slug"], row["seconds"], message))
    return data


def _run_logged(cmd, cwd, what):
    """(ok, output, plain reason)."""
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd),
                              timeout=chime_rebuild.TUNE_TIMEOUT_S, errors="replace")
    except subprocess.TimeoutExpired:
        return False, "", "%s did not finish in time (more than %d minutes)" % (
            what, chime_rebuild.TUNE_TIMEOUT_S // 60)
    except OSError as e:
        return False, "", "%s could not be started: %s" % (what, e)
    output = (done.stdout or "") + (done.stderr or "")
    if output:
        chime_rebuild._append_log(output)
    if done.returncode != 0:
        return False, output, chime_rebuild._short_fail(output) or (
            "%s failed (exit %d)" % (what, done.returncode))
    return True, output, ""


def _build_and_load(up, plan, token, row, data):
    from .models import ChimeTune
    folder = upload_dir(token)
    build = chime_rebuild.chime_build_path()
    if not build.is_file():
        return False, "chime-build was not found at %s" % build, None
    with tempfile.TemporaryDirectory(prefix="chime-lyupload-") as tmp:
        tmp = Path(tmp)
        src, sheet, out = tmp / "in", tmp / "sheet", tmp / "out"
        for d in (src, sheet, out):
            d.mkdir()
        for name in [up["main"]] + list(up.get("extras", [])):
            shutil.copy2(folder / name, src / name)
        sheet_ly = sheet / ("%s.ly" % plan["slug"])
        # Step 1: ly2chime does what chime-build does for a plain .ly: folds
        # into the tower range, adds bell colours, numbers and the bell-colours
        # include, keeps a decorated file as it is.  --allow: notes off the 8
        # bells were shown on the review page; they are grey crosses, not lost.
        ok, output, why = _run_logged(
            [sys.executable, str(ly2chime_path()), str(src / up["main"]),
             "--no-build", "--allow", "--force", "--title", plan["title"],
             "--slug", plan["slug"], "--ly-out", str(sheet_ly)],
            src, "ly2chime")
        if not ok:
            return False, why, None
        if not sheet_ly.is_file():
            return False, "ly2chime wrote no sheet", None
        for name in up.get("extras", []):
            shutil.copy2(src / name, sheet / name)
        row["message"] = "Engraving (four LilyPond runs)…"
        chime_rebuild.write_status(data)
        ok, output, why = _run_logged(
            [sys.executable, str(build), str(sheet_ly), "-o", str(out),
             "--slug", plan["slug"], "--title", plan["title"],
             "--song-version", str(plan["song_version"]), "--allow",
             "--lilypond", chime_rebuild.lilypond_cmd()],
            sheet, "chime-build")
        if not ok:
            return False, why, None
        zips = list(out.glob("*.chime.zip"))
        bundle = zips[0] if zips else out / plan["slug"]
        if not zips and not (bundle / "tune.json").is_file():
            return False, "chime-build wrote no bundle", None
        row["message"] = "Putting it in the catalogue…"
        chime_rebuild.write_status(data)
        buf = io.StringIO()
        try:
            call_command(
                "chime_load", str(bundle), title=plan["title"],
                song_version=plan["song_version"], order=plan["order"],
                disable=not plan["enable"], stdout=buf)
        except CommandError as e:
            return False, "the new bundle could not be loaded: %s" % e, None
        chime_rebuild._append_log(buf.getvalue())
    tune = ChimeTune.objects.filter(
        title=plan["title"], song_version=plan["song_version"]).first()
    return True, _done_words(plan, tune, up), tune


def _done_words(plan, tune, up) -> str:
    shown = "shown in the menu" if plan["enable"] else "switched off (hidden) until you turn it on"
    if plan["mode"] == CHOICE_REPLACE:
        return "replaced: the tune was rebuilt from %s; its order and on/off setting are kept, and the old .ly is kept as an earlier version" % up["main"]
    if plan["mode"] == CHOICE_NEW:
        return "added as version %d of “%s”, %s" % (plan["song_version"], plan["title"], shown)
    return "added as a new tune, %s" % shown
