#!/bin/bash
# Syntax, shellcheck, and sandbox runs of 22-lilypond.sh with stubbed
# apt-get, apt-cache, dpkg, lilypond and sudo.  Nothing on the host
# is installed or changed.
# Run from anywhere:  bash install-steps/tests/test-22-lilypond.sh

set -eu

TEST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STEPS_DIR="$(cd "$TEST_DIR/.." && pwd)"
STEP="$STEPS_DIR/22-lilypond.sh"
COMMON="$STEPS_DIR/sandbells-common.sh"

fail() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "ok: $*"; }

[ -f "$STEP" ] || fail "missing $STEP"
[ -x "$STEP" ] || fail "$STEP is not executable"

bash -n "$STEP" || fail "bash -n $STEP"
pass "bash -n"

if command -v shellcheck >/dev/null 2>&1; then
    # SC2329: functions that are called dynamically look unused to shellcheck.
    shellcheck -s bash -e SC2329 "$STEP" || fail "shellcheck $STEP"
    pass "shellcheck"
else
    echo "shellcheck not installed — skipped"
fi

# The live settings file must not be written.
if grep -E '(cp|install|tee|sed|jq)[[:space:]].*settings\.json' "$STEP" >/dev/null; then
    fail "step must not write settings.json"
fi
pass "does not write settings.json"

WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/chimes-22-XXXXXX")"
cleanup() { rm -rf "$WORKDIR"; }
trap cleanup EXIT

STUBS="$WORKDIR/stubs"
STATE="$WORKDIR/state"
FAKE_REPO="$WORKDIR/repo"
LOG="$STATE/commands.log"

mkdir -p "$STUBS" "$STATE" "$FAKE_REPO/install-steps"
cp "$STEP" "$FAKE_REPO/install-steps/22-lilypond.sh"
[ -f "$COMMON" ] && cp "$COMMON" "$FAKE_REPO/install-steps/sandbells-common.sh"
chmod +x "$FAKE_REPO/install-steps/22-lilypond.sh"
: > "$LOG"

# Default stubs: no lilypond installed, apt candidate 2.24.1-2.
printf '%s\n' "" >"$STATE/installed.txt"
printf '%s\n' "2.24.1-2" >"$STATE/candidate.txt"
printf '%s\n' "" >"$STATE/lilypond-version.txt"

cat > "$STUBS/logcmd" <<'EOF'
#!/bin/bash
echo "$*" >>"${CHIME_TEST_LOG:?}"
EOF
chmod +x "$STUBS/logcmd"

cat > "$STUBS/dpkg" <<'EOF'
#!/bin/bash
echo "dpkg $*" >>"${CHIME_TEST_LOG:?}"
if [ "${1:-}" = "-s" ]; then
    pkg="${2:-}"
    if grep -qx "$pkg" "${CHIME_TEST_STATE:?}/installed.txt" 2>/dev/null; then
        echo "Status: install ok installed"
        exit 0
    fi
    echo "dpkg-query: package '$pkg' is not installed" >&2
    exit 1
fi
exit 0
EOF
chmod +x "$STUBS/dpkg"

cat > "$STUBS/dpkg-query" <<'EOF'
#!/bin/bash
echo "dpkg-query $*" >>"${CHIME_TEST_LOG:?}"
if [ "${1:-}" = "-W" ]; then
    pkg="${4:-${3:-}}"
    # -W -f '${Version}\n' lilypond
    for arg in "$@"; do
        pkg="$arg"
    done
    if grep -qx "lilypond" "${CHIME_TEST_STATE:?}/installed.txt" 2>/dev/null; then
        cat "${CHIME_TEST_STATE:?}/lilypond-version.txt"
        exit 0
    fi
    exit 1
fi
exit 0
EOF
chmod +x "$STUBS/dpkg-query"

cat > "$STUBS/apt-cache" <<'EOF'
#!/bin/bash
echo "apt-cache $*" >>"${CHIME_TEST_LOG:?}"
if [ "${1:-}" = "policy" ]; then
    cand="$(cat "${CHIME_TEST_STATE:?}/candidate.txt" 2>/dev/null || true)"
    if [ -z "$cand" ]; then
        echo "lilypond:"
        echo "  Installed: (none)"
        echo "  Candidate: (none)"
        exit 0
    fi
    echo "lilypond:"
    echo "  Installed: (none)"
    echo "  Candidate: $cand"
    exit 0
fi
exit 0
EOF
chmod +x "$STUBS/apt-cache"

cat > "$STUBS/apt-get" <<'EOF'
#!/bin/bash
echo "apt-get $*" >>"${CHIME_TEST_LOG:?}"
# Record packages as installed when "install" is used.
if [ "${1:-}" = "install" ]; then
    for arg in "$@"; do
        case "$arg" in
            lilypond|fonts-texgyre)
                echo "$arg" >>"${CHIME_TEST_STATE:?}/installed.txt"
                if [ "$arg" = "lilypond" ]; then
                    echo "2.24.1-2" >"${CHIME_TEST_STATE:?}/lilypond-version.txt"
                fi
                ;;
        esac
    done
fi
exit 0
EOF
chmod +x "$STUBS/apt-get"

cat > "$STUBS/sudo" <<'EOF'
#!/bin/bash
echo "sudo $*" >>"${CHIME_TEST_LOG:?}"
# Run the rest of the command (apt-get etc.) through the stubs on PATH.
exec "$@"
EOF
chmod +x "$STUBS/sudo"

cat > "$STUBS/lilypond" <<'EOF'
#!/bin/bash
echo "lilypond $*" >>"${CHIME_TEST_LOG:?}"
ver="$(cat "${CHIME_TEST_STATE:?}/lilypond-version.txt" 2>/dev/null || true)"
if [ -z "$ver" ]; then
    exit 127
fi
if [ "${1:-}" = "--version" ]; then
    echo "GNU LilyPond $ver (running Guile 2.2)"
    exit 0
fi
exit 0
EOF
chmod +x "$STUBS/lilypond"

# command -v lilypond should only succeed when a version is set *and* we
# have marked lilypond as installed.  Hide the stub otherwise by wrapping
# command?  The step uses `command -v lilypond`.  If the stub is on PATH
# it always "exists".  So lilypond --version must fail when not installed.
# The stub already exits 127 when version file is empty — but command -v
# still succeeds, then lilypond --version fails, then the step falls through
# to dpkg.  That is fine.

export CHIME_TEST_LOG="$LOG"
export CHIME_TEST_STATE="$STATE"
export PATH="$STUBS:$PATH"

run_step() {
    : > "$LOG"
    # Reset installed set to the argument list (empty means none).
    : > "$STATE/installed.txt"
    : > "$STATE/lilypond-version.txt"
    local status=0
    ( cd "$FAKE_REPO" && bash install-steps/22-lilypond.sh "$@" ) >"$STATE/out.txt" 2>"$STATE/err.txt" || status=$?
    return "$status"
}

# --- dry-run with a 2.24 candidate: no apt-get install actually recorded as wanted
printf '%s\n' "2.24.1-2" >"$STATE/candidate.txt"
if ! run_step true --dry-run; then
    fail "dry-run with 2.24 candidate should succeed\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
fi
grep -q "dry-run: sudo apt-get install" "$STATE/out.txt" || fail "dry-run should print the apt-get install\n$(cat "$STATE/out.txt")"
grep -q "lilypond" "$STATE/out.txt" || fail "dry-run should mention lilypond"
grep -q "fonts-texgyre" "$STATE/out.txt" || fail "dry-run should mention fonts-texgyre"
# The stub apt-get must not have been invoked on a dry run.
if grep -q "apt-get install" "$LOG"; then
    fail "dry-run must not run apt-get install\n$(cat "$LOG")"
fi
pass "dry-run with 2.24 candidate"

# --- apt candidate is 2.22: refuse, do not install
printf '%s\n' "2.22.0-1" >"$STATE/candidate.txt"
if run_step true; then
    fail "2.22 candidate should be refused\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
fi
grep -qi "will not install" "$STATE/out.txt" || grep -qi "will not install" "$STATE/err.txt" \
    || fail "2.22 refusal should say it will not install\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
grep -qi "Bookworm" "$STATE/out.txt" || grep -qi "Bookworm" "$STATE/err.txt" \
    || fail "2.22 refusal should mention Bookworm"
if grep -q "apt-get install" "$LOG"; then
    fail "2.22 refusal must not run apt-get install\n$(cat "$LOG")"
fi
pass "refuses apt 2.22"

# --- no candidate: refuse
printf '%s\n' "" >"$STATE/candidate.txt"
if run_step true; then
    fail "missing candidate should be refused\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
fi
grep -qi "no lilypond candidate\|Bookworm" "$STATE/out.txt" \
    || grep -qi "no lilypond candidate\|Bookworm" "$STATE/err.txt" \
    || fail "missing candidate should mention Bookworm or no candidate\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
pass "refuses when apt has no candidate"

# --- already 2.22 installed: refuse, do not replace
printf '%s\n' "2.24.1-2" >"$STATE/candidate.txt"
run_step_installed() {
    : > "$LOG"
    printf '%s\n' "lilypond" >"$STATE/installed.txt"
    printf '%s\n' "$1" >"$STATE/lilypond-version.txt"
    local status=0
    ( cd "$FAKE_REPO" && bash install-steps/22-lilypond.sh true ) >"$STATE/out.txt" 2>"$STATE/err.txt" || status=$?
    return "$status"
}

if run_step_installed "2.22.1-1"; then
    fail "installed 2.22 should be refused\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
fi
grep -qi "already installed" "$STATE/out.txt" && fail "2.22 should not be treated as already ok"
if grep -q "apt-get install" "$LOG"; then
    fail "installed 2.22 must not run apt-get install\n$(cat "$LOG")"
fi
pass "refuses an already-installed 2.22"

# --- already 2.24 and fonts present: nothing to install
run_step_ok() {
    : > "$LOG"
    printf '%s\n' "lilypond" "fonts-texgyre" >"$STATE/installed.txt"
    printf '%s\n' "2.24.1-2" >"$STATE/lilypond-version.txt"
    local status=0
    ( cd "$FAKE_REPO" && bash install-steps/22-lilypond.sh true ) >"$STATE/out.txt" 2>"$STATE/err.txt" || status=$?
    return "$status"
}
if ! run_step_ok; then
    fail "already 2.24 should succeed\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
fi
grep -q "already installed" "$STATE/out.txt" || fail "should say already installed\n$(cat "$STATE/out.txt")"
if grep -q "apt-get install" "$LOG"; then
    fail "already 2.24 must not run apt-get install\n$(cat "$LOG")"
fi
pass "skips install when 2.24 is already present"

# --- already 2.24, fonts missing: install only fonts-texgyre
run_step_fonts() {
    : > "$LOG"
    printf '%s\n' "lilypond" >"$STATE/installed.txt"
    printf '%s\n' "2.24.4" >"$STATE/lilypond-version.txt"
    local status=0
    ( cd "$FAKE_REPO" && bash install-steps/22-lilypond.sh true ) >"$STATE/out.txt" 2>"$STATE/err.txt" || status=$?
    return "$status"
}
if ! run_step_fonts; then
    fail "fonts-only install should succeed\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
fi
grep -q "fonts-texgyre" "$LOG" || fail "should apt-get install fonts-texgyre\n$(cat "$LOG" "$STATE/out.txt")"
# Must not try to reinstall lilypond.
if grep -qE 'apt-get install .*\blilypond\b' "$LOG"; then
    fail "must not reinstall lilypond when it is already 2.24\n$(cat "$LOG")"
fi
pass "installs fonts-texgyre when LilyPond is already 2.24"

# --- happy path: install lilypond 2.24 and fonts
printf '%s\n' "2.24.1-2" >"$STATE/candidate.txt"
if ! run_step true; then
    fail "install of 2.24 should succeed\n$(cat "$STATE/out.txt" "$STATE/err.txt")"
fi
grep -q "apt-get update" "$LOG" || fail "should apt-get update\n$(cat "$LOG")"
grep -qE 'apt-get install .*\blilypond\b' "$LOG" || fail "should apt-get install lilypond\n$(cat "$LOG")"
grep -qE 'apt-get install .*\bfonts-texgyre\b' "$LOG" || fail "should apt-get install fonts-texgyre\n$(cat "$LOG")"
grep -q "LilyPond 2.24" "$STATE/out.txt" || fail "should report installed 2.24\n$(cat "$STATE/out.txt")"
pass "installs lilypond 2.24 and fonts-texgyre"

echo "ALL OK"
