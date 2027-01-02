"""The code a Pico reports it is running, for the CONCENTRATOR card.

USB serial heartbeats carry body build and built (sandswing serial_status.py);
the Pico's Wi-Fi /status carries a Build item without the build time.
"""
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SANDSWING_ROOT = Path(__file__).resolve().parents[2] / "sandswing"
SHORT_HASH = 7
GIT_TIMEOUT_S = 1
CACHE_S = 10
CACHE_MAX = 32
TEXT_MAX = 24
PICO_FAMILIES = ("sandswing", "sandtest")
DIRTY = "+"
UNKNOWN = "unknown"
CONCENTRATOR = "concentrator"
CODE_KEY = "code"
WIFI_BUILD_KEY = "build"
HASH = re.compile(r"[0-9a-f]{7,40}")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
SHOW_FORMAT = "%Y-%m-%d %H:%M"
LONDON = "Europe/London"
_cache = {}


def _git(root, *args):
    return subprocess.run(["git", "--no-pager", "-C", str(root)] + list(args),
                          capture_output=True, text=True, timeout=GIT_TIMEOUT_S)


def compare(build, root=None):
    """-> (suffix, level) against this server's sandswing checkout, or ("", None)."""
    root = Path(root) if root is not None else SANDSWING_ROOT
    try:
        if not (root / ".git").exists():
            return "", None
        dirty = build.endswith(DIRTY)
        commit = build[:-len(DIRTY)] if dirty else build
        if not HASH.fullmatch(commit):
            return "", None
        key = (str(root), build)
        now = time.monotonic()
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
        p = _git(root, "rev-parse", "--short=%d" % SHORT_HASH, "HEAD")
        if p.returncode != 0:
            return "", None
        head = p.stdout.strip()
        if not HASH.fullmatch(head):
            return "", None
        if head.startswith(commit) or commit.startswith(head):
            result = ("(latest, uncommitted changes)", "warn") if dirty else ("(latest)", None)
        else:
            a = _git(root, "merge-base", "--is-ancestor", commit, head)
            if a.returncode == 0:
                result = ("(older than repo %s)" % head, "warn")
            else:
                result = ("(differs from repo %s)" % head, "warn")
        if len(_cache) >= CACHE_MAX:
            _cache.clear()
        _cache[key] = (now, result)
        return result
    except (OSError, subprocess.SubprocessError, ValueError):
        return "", None


def code_item(build, built=None, compare_repo=True):
    item = {"key": CODE_KEY, "label": "Code"}
    if not isinstance(build, str) or not build or build == UNKNOWN:
        item.update(value="unknown (not reported)",
                    hint="The running Pico code reports its version in each USB serial heartbeat.")
        return item
    build = build[:TEXT_MAX]
    value = build
    if isinstance(built, str) and built and built != UNKNOWN:
        try:
            when = datetime.strptime(built, TIME_FORMAT).replace(tzinfo=timezone.utc)
            shown = when.astimezone(ZoneInfo(LONDON)).strftime(SHOW_FORMAT)
        except ValueError:
            shown = built[:TEXT_MAX]
        value += " (built %s)" % shown
    item["hint"] = "The build the running Pico reports. Build times are UK time."
    if compare_repo:
        suffix, level = compare(build)
        if suffix:
            value += " " + suffix
        if level:
            item["level"] = level
    item["value"] = value
    return item


def wifi_document(data, owner):
    """Rename the Wi-Fi /status Build item to Code.  Deltas are changed only
    where they carry the concentrator section."""
    if not isinstance(data, dict) or not isinstance(owner, dict) or owner.get("family") not in PICO_FAMILIES:
        return data
    if data.get("held"):
        return data
    sections = data.get("sections")
    if not isinstance(sections, list):
        return data
    changed = []
    for sec in sections:
        if isinstance(sec, dict) and sec.get("id") == CONCENTRATOR and isinstance(sec.get("items"), list):
            items = []
            for it in sec["items"]:
                if isinstance(it, dict) and it.get("key") in (WIFI_BUILD_KEY, CODE_KEY):
                    it = code_item(it.get("value"))
                items.append(it)
            codes = [it for it in items if isinstance(it, dict) and it.get("key") == CODE_KEY]
            sec = dict(sec, items=codes + [it for it in items if not (isinstance(it, dict) and it.get("key") == CODE_KEY)])
        changed.append(sec)
    out = dict(data)
    out["sections"] = changed
    return out
