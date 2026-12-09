#!/bin/bash
# JKS Engine installer - run on the printer host as your normal user (not root):
#
#   cd ~/JaCaL-Klipper-Suite/engine && ./install.sh
#
#   ./install.sh --uninstall     remove the service (keeps your settings and crash notes)
#
# What it does:
#   - checks Python 3.7 or newer (Engine needs nothing else)
#   - makes jks_engine.cfg if you don't have one (this printer, localhost:7125)
#   - starts Engine as a service that comes back after a reboot
#     (systemd if the host has it, otherwise a crontab @reboot line)
#   - lets Moonraker restart it (moonraker.asvc), and adds an update
#     manager block to moonraker.conf when this folder is a git clone
# It never touches printer.cfg, Klipper or Moonraker's own files.
set -e

SERVICE=jks-engine
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
DATA="${PRINTER_DATA:-$HOME/printer_data}"
CFG="$HERE/jks_engine.cfg"
NOTES="$DATA/logs"          # crash notes go in logs/crashes/ so Mainsail can show them
PY="$(command -v python3 || true)"

say()  { printf '\033[1;36mJKS Engine:\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mJKS Engine:\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mJKS Engine:\033[0m %s\n' "$*"; exit 1; }

if [ "$(id -u)" = "0" ]; then
    die "run this as your normal printer user, not root or sudo. It asks for sudo itself when it needs it."
fi

has_systemd() { [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; }

uninstall() {
    if has_systemd && [ -f /etc/systemd/system/$SERVICE.service ]; then
        sudo systemctl disable --now $SERVICE || true
        sudo rm -f /etc/systemd/system/$SERVICE.service
        sudo systemctl daemon-reload
        say "service removed."
    fi
    if crontab -l 2>/dev/null | grep -q "jks_engine.py"; then
        crontab -l 2>/dev/null | grep -v "jks_engine.py" | crontab -
        pkill -f "$HERE/jks_engine.py" || true
        say "crontab line removed."
    fi
    if [ -f "$DATA/moonraker.asvc" ] && grep -qx "$SERVICE" "$DATA/moonraker.asvc"; then
        sed -i "/^$SERVICE\$/d" "$DATA/moonraker.asvc"
    fi
    say "done. Your settings ($CFG) and crash notes are still there. The [update_manager $SERVICE] block in moonraker.conf (if any) can be deleted by hand."
    exit 0
}
[ "${1:-}" = "--uninstall" ] && uninstall

# ---- Python
[ -n "$PY" ] || die "python3 not found. Install it (sudo apt install python3) and run this again."
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' \
    || die "Engine needs Python 3.7 or newer; this host has $("$PY" --version 2>&1)."
say "using $("$PY" --version 2>&1) at $PY"

# ---- settings
if [ ! -f "$CFG" ]; then
    cat > "$CFG" <<EOF
# JKS Engine settings - see jks_engine.cfg.example for everything you can set.
[engine]
# 0 = no heartbeat (each beat is a line in the console history)
beat_seconds: 0

[printer $(hostname)]
host: localhost
port: 7125
EOF
    say "made $CFG (this printer, localhost:7125)."
else
    say "keeping your $CFG."
fi
mkdir -p "$NOTES"

# ---- quick check that Moonraker answers
if command -v curl >/dev/null 2>&1; then
    if curl -s -m 5 http://localhost:7125/server/info | grep -q klippy_state; then
        say "Moonraker answers on localhost:7125."
    else
        warn "Moonraker did not answer on localhost:7125. If it uses another port, change it in $CFG."
    fi
fi

CMD="$PY $HERE/jks_engine.py --config $CFG --data $NOTES"

# ---- service
if has_systemd; then
    say "setting up the $SERVICE service (asks for your sudo password)..."
    sudo tee /etc/systemd/system/$SERVICE.service >/dev/null <<EOF
[Unit]
Description=JKS Engine - JaCaL Klipper Suite helper
After=network-online.target moonraker.service
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$HERE
ExecStart=$CMD
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
    sudo systemctl daemon-reload
    sudo systemctl enable --now $SERVICE
    sudo systemctl restart $SERVICE
    say "service running. Its output: journalctl -u $SERVICE -f"
else
    warn "no systemd here - starting Engine from crontab @reboot instead."
    ( crontab -l 2>/dev/null | grep -v "jks_engine.py"; echo "@reboot sleep 30; $CMD >> $NOTES/jks_engine.log 2>&1" ) | crontab -
    pkill -f "$HERE/jks_engine.py" || true
    nohup $CMD >> "$NOTES/jks_engine.log" 2>&1 &
    say "running now, and after every reboot. Its output: $NOTES/jks_engine.log"
fi

# ---- let Moonraker restart it (Mainsail / Fluidd service buttons)
if [ -f "$DATA/moonraker.asvc" ] && has_systemd; then
    grep -qx "$SERVICE" "$DATA/moonraker.asvc" || echo "$SERVICE" >> "$DATA/moonraker.asvc"
    say "Moonraker may restart $SERVICE (moonraker.asvc). Takes effect after Moonraker restarts."
fi

# ---- update manager
MC="$DATA/config/moonraker.conf"
if [ -d "$REPO/.git" ] && [ -f "$MC" ]; then
    if grep -q "^\[update_manager $SERVICE\]" "$MC"; then
        say "moonraker.conf already has [update_manager $SERVICE]."
    else
        cp "$MC" "$MC.jks-backup"
        ORIGIN="$(git -C "$REPO" remote get-url origin 2>/dev/null || echo https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git)"
        BRANCH="$(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"
        cat >> "$MC" <<EOF

[update_manager $SERVICE]
type: git_repo
path: $REPO
origin: $ORIGIN
primary_branch: $BRANCH
managed_services: $SERVICE
EOF
        say "added [update_manager $SERVICE] to moonraker.conf (backup: moonraker.conf.jks-backup). Restart Moonraker to see it."
    fi
else
    warn "this folder isn't a git clone, so no update manager entry. Clone the repo with git to get updates in Mainsail."
fi

say "installed. On the printer, _JKS_STATUS should show '+ Engine' within a few seconds."
