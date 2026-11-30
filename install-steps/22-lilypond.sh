#!/bin/bash
# 22-lilypond.sh
# GNU LilyPond 2.24 (and the TeX Gyre fonts) so this Pi can rebuild Chimes
# sheets from each tune's stored .ly, from the Django admin.
#
# The official lilypond.org binaries are x86_64 only, so on a Pi we use apt.
# Raspberry Pi OS Bookworm (and later) has LilyPond 2.24.  Bullseye has only
# 2.22 — this step will not install that, and will say so.  If LilyPond is
# already 2.24 or newer, the step does nothing.
#
# Space: the lilypond and lilypond-data packages are small (a few dozen MB);
# with Guile, Ghostscript and fonts (if they are not already present) the
# total is typically under 100 MB.  Time: apt-get a few minutes on a Pi 3.
# Engraving one typical one-page tune (all four sheet styles) is about
# 1–3 minutes on a Pi 4, longer on a Pi 3; ten tunes could be half an hour,
# so the admin rebuild runs in the background and does not block gunicorn.
#
# Does not edit /etc/sandbells/settings.json.  Idempotent and safe to re-run.
# master_install runs every install-steps/[0-9][0-9]-*.sh, so it needs no
# edit there.  By hand, after a pull, on sandbells2:
#   bash ~/Code/Sandbells/install-steps/22-lilypond.sh true
#
# Optional:
#   SANDBELLS_CHIME_DRY_RUN=1   (or --dry-run: print actions, change nothing)
#
# Args: $1 = QUICK_MODE (true/false), as passed by master_install.sh.
#       Also accepted: --dry-run.

QUICK_MODE=false
DRY_RUN=false

for arg in "$@"; do
    case "$arg" in
        true|TRUE|--quick|-q) QUICK_MODE=true ;;
        false|FALSE) QUICK_MODE=false ;;
        --dry-run) DRY_RUN=true ;;
        --*)
            echo "ERROR: unknown option $arg"
            exit 1
            ;;
    esac
done

case "${SANDBELLS_CHIME_DRY_RUN:-}" in
    1|true|TRUE|yes|YES) DRY_RUN=true ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# shellcheck source=/dev/null
[ -f "$SCRIPT_DIR/sandbells-common.sh" ] && source "$SCRIPT_DIR/sandbells-common.sh"

# ---------------------------------------------------------------------------
# Named constants (no magic numbers or hard-coded user names)
# ---------------------------------------------------------------------------
# lilypond pulls lilypond-data, guile, ghostscript as depends.
# fonts-texgyre is required for TeXGyre Schola on the ringing sheet
# (a Recommends of lilypond-data, so --no-install-recommends would skip it).
# lilypond-doc is large and is not installed.
REQUIRED_PACKAGES=(
    lilypond
    fonts-texgyre
)

# GNU LilyPond 2.24 is the version chime-build is proven with.
LILYPOND_MIN_MAJOR=2
LILYPOND_MIN_MINOR=24

QUICK_PAUSE_S=1

if ! type package_installed &>/dev/null; then
    package_installed() { dpkg -s "$1" &>/dev/null; }
fi

if ! type pause &>/dev/null; then
    pause() {
        if [ "$QUICK_MODE" = true ]; then
            sleep "$QUICK_PAUSE_S"
            return
        fi
        echo ""
        read -r -p "Press Enter to continue (or Q to stop) > " choice
        if [[ "$choice" =~ ^[Qq]$ ]]; then
            echo "Setup stopped safely."
            exit 1
        fi
    }
fi

run() {
    if [ "$DRY_RUN" = true ]; then
        echo "  dry-run: $*"
        return 0
    fi
    "$@"
}

# True if $1 (a Debian or GNU version, e.g. 2.24.1-2) is 2.24 or newer.
lilypond_version_ok() {
    local major minor
    major="$(printf '%s' "$1" | sed -n 's/^\([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\1/p')"
    minor="$(printf '%s' "$1" | sed -n 's/^\([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\2/p')"
    [ -n "$major" ] && [ -n "$minor" ] || return 1
    if [ "$major" -gt "$LILYPOND_MIN_MAJOR" ]; then
        return 0
    fi
    [ "$major" -eq "$LILYPOND_MIN_MAJOR" ] && [ "$minor" -ge "$LILYPOND_MIN_MINOR" ]
}

# Installed GNU LilyPond version, or empty if it is not installed.
installed_lilypond_version() {
    local text ver
    if command -v lilypond >/dev/null 2>&1; then
        text="$(lilypond --version 2>&1 || true)"
        ver="$(printf '%s' "$text" | sed -n 's/.*GNU LilyPond \([0-9][0-9]*\.[0-9][0-9]*\(\.[0-9][0-9]*\)\?\).*/\1/p' | head -n 1)"
        if [ -n "$ver" ]; then
            printf '%s\n' "$ver"
            return
        fi
    fi
    if package_installed lilypond; then
        dpkg-query -W -f '${Version}\n' lilypond 2>/dev/null || true
    fi
}

# The apt candidate version for lilypond, or empty.
candidate_lilypond_version() {
    # apt-cache policy prints "  Candidate: 2.24.1-2" (or "(none)").
    apt-cache policy lilypond 2>/dev/null \
        | sed -n 's/^[[:space:]]*Candidate:[[:space:]]*//p' \
        | head -n 1 \
        | grep -v '^(none)$' || true
}

echo "=== 22-lilypond: GNU LilyPond 2.24 for rebuilding Chimes sheets ==="
echo "Does not edit /etc/sandbells/settings.json."
if [ "$DRY_RUN" = true ]; then
    echo "Dry run: no packages will be installed."
fi

INSTALLED="$(installed_lilypond_version || true)"
if [ -n "$INSTALLED" ]; then
    if lilypond_version_ok "$INSTALLED"; then
        echo "LilyPond $INSTALLED is already installed (2.24 or newer).  Nothing to do."
        # fonts-texgyre may still be missing on a machine that already has LilyPond.
        if ! package_installed fonts-texgyre; then
            echo "fonts-texgyre is not installed (the ringing sheet uses TeXGyre Schola)."
            if [ "$DRY_RUN" = true ]; then
                echo "  dry-run: sudo apt-get install --no-install-recommends -y fonts-texgyre"
            else
                run sudo apt-get update -qq
                run sudo apt-get install --no-install-recommends -y fonts-texgyre
            fi
        else
            echo "  already installed: fonts-texgyre"
        fi
        exit 0
    fi
    echo "ERROR: LilyPond $INSTALLED is installed, but Chimes needs 2.24 or newer."
    echo "This step will not replace an older LilyPond.  Use Raspberry Pi OS Bookworm"
    echo "or later, then run this step again."
    exit 1
fi

CANDIDATE="$(candidate_lilypond_version || true)"
if [ -z "$CANDIDATE" ]; then
    echo "ERROR: apt has no lilypond candidate.  This Pi needs Raspberry Pi OS Bookworm"
    echo "or later (Bullseye's lilypond is 2.22, which Chimes does not use)."
    exit 1
fi
if ! lilypond_version_ok "$CANDIDATE"; then
    echo "ERROR: apt would install LilyPond $CANDIDATE, which is older than 2.24."
    echo "This step will not install it.  Use Raspberry Pi OS Bookworm or later"
    echo "(Bookworm has LilyPond 2.24), then run this step again."
    exit 1
fi

echo "apt candidate is LilyPond $CANDIDATE (2.24 or newer)."
echo "About 100 MB of disk if Guile, Ghostscript and fonts are not already present;"
echo "apt-get takes a few minutes on a Pi 3."
pause

TO_INSTALL=()
for pkg in "${REQUIRED_PACKAGES[@]}"; do
    if package_installed "$pkg"; then
        echo "  already installed: $pkg"
    else
        TO_INSTALL+=("$pkg")
    fi
done

if [ "${#TO_INSTALL[@]}" -eq 0 ]; then
    echo "  all required packages are already installed"
    exit 0
fi

if [ "$DRY_RUN" = true ]; then
    echo "  dry-run: sudo apt-get update -qq"
    echo "  dry-run: sudo apt-get install --no-install-recommends -y ${TO_INSTALL[*]}"
    exit 0
fi

run sudo apt-get update -qq
run sudo apt-get install --no-install-recommends -y "${TO_INSTALL[@]}"

AFTER="$(installed_lilypond_version || true)"
if [ -z "$AFTER" ] || ! lilypond_version_ok "$AFTER"; then
    echo "ERROR: LilyPond did not install as 2.24 or newer (got: ${AFTER:-none})."
    exit 1
fi
echo "LilyPond $AFTER is installed.  Rebuild all tunes from the Django admin"
echo "(Chimes tunes list): it runs in the background and keeps the short names."
exit 0
