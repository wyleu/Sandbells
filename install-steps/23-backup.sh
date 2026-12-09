#!/bin/bash
# 23-backup.sh
# Install the Sandbells backup timer: one dated copy of the database and the
# head records per day the machine is on, kept in ~sandbells/sandbells-backups
# (manage.py sandbells_backup --daily; see docs/head-records.md).
# Args: $1 = QUICK_MODE (true/false)

QUICK_MODE=${1:-false}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

UNIT_SRC="$REPO_DIR/systemd/sandbells-backup.service"
TIMER_SRC="$REPO_DIR/systemd/sandbells-backup.timer"
UNIT_DST="/etc/systemd/system/sandbells-backup.service"
TIMER_DST="/etc/systemd/system/sandbells-backup.timer"

pause() {
    if [ "$QUICK_MODE" = true ]; then
        sleep 1.5
        return
    fi
    echo ""
    read -p "Press Enter to continue (or Q to stop) > " choice
    if [[ "$choice" =~ ^[Qq]$ ]]; then
        echo "Setup stopped safely."
        exit 1
    fi
}

echo "=================================================="
echo "Backup timer (database + head records, once a day)"
echo "=================================================="

for f in "$UNIT_SRC" "$TIMER_SRC"; do
    if [ ! -f "$f" ]; then
        echo "ERROR: missing $f"
        exit 1
    fi
done

sudo install -m 644 "$UNIT_SRC" "$UNIT_DST"
sudo install -m 644 "$TIMER_SRC" "$TIMER_DST"
echo "  installed systemd unit + timer"

sudo systemctl daemon-reload
sudo systemctl enable --now sandbells-backup.timer

echo ""
systemctl is-enabled sandbells-backup.timer || true
systemctl list-timers sandbells-backup.timer --no-pager || true

echo "Backup step completed"
pause
