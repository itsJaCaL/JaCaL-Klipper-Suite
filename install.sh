#!/bin/sh
# The JKS installer. The same one for every printer, a Raspberry Pi as well as a rooted Creality printer or pad:
#
#   cd ~
#   git clone https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git
#   ~/JaCaL-Klipper-Suite/install.sh
#
# It says what you can install and asks which parts you want. Run it again to update or to add a part.
#
#   ./install.sh --all            every part, without asking which
#   ./install.sh --deck           JKS Macro and JKS Deck     (--engine: and JKS Engine, --macros: only JKS Macro)
#
# What it does:
#   - JKS Macro: links your config folder's jks/ to this copy, so updates land straight in Klipper (an old jks/
#     folder you uploaded by hand is kept as jks.old-DATE), links the test files to gcodes/JKS_tests, copies
#     jks_user/ if you don't have one (it is yours, updates never touch it), and adds [update_manager jks] to
#     moonraker.conf, so Mainsail and Fluidd show JKS in the update list
#   - JKS Deck: puts the page on port 7140, next to the page you have
#   - JKS Engine: starts it as a service (engine/install.sh)
#   - adds the JKS line to printer.cfg and restarts Klipper. If Klipper does not start with it, the old file goes back
# On a Creality it hands over to tools/jks_root.py, which does the same there and makes a backup first.

# Creality's own system has no bash. With bash on the first line it only said "install.sh: not found" there.
if [ -z "${JKS_BASH:-}" ]; then
    HERE="$(cd "$(dirname "$0")" && pwd)"
    if [ "$(id -u)" = 0 ] && { [ ! -d /run/systemd/system ] || [ -d /usr/data/printer_data ] || [ -d /mnt/UDISK ]; }; then
        PARTS=ask
        for a in "$@"; do
            case "$a" in
                --all) PARTS=deck,engine ;;
                --macros) [ "$PARTS" = ask ] && PARTS=macros ;;
                --deck|--engine) [ "$PARTS" = ask ] && PARTS=macros; PARTS="$PARTS,${a#--}" ;;
                *) echo "JKS: unknown option $a (--all, --macros, --deck or --engine)"; exit 2 ;;
            esac
        done
        if command -v python3 >/dev/null 2>&1; then exec python3 "$HERE/tools/jks_root.py" here --parts "$PARTS"; fi
        echo "JKS: there is no Python 3 here, so you get JKS Macro only."
        exec sh "$HERE/install_root.sh" --no-engine
    fi
    if ! command -v bash >/dev/null 2>&1; then echo "JKS: this needs bash, and it is not on this printer."; exit 1; fi
    JKS_BASH=1 exec bash "$0" "$@"
fi
unset JKS_BASH
set -e

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${PRINTER_DATA:-$HOME/printer_data}"
CONF="$DATA/config"
SITES="${NGINX_DIR:-/etc/nginx}"

say()  { printf '\033[1;36mJKS:\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mJKS:\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mJKS:\033[0m %s\n' "$*"; exit 1; }
yes()  { local a; read -r -p "JKS: $1 [Y/n] " a || a=n; case "$a" in ""|[Yy]*) return 0 ;; esac; return 1; }

ASK=0; DECK=0; ENGINE=0
if [ $# = 0 ] && [ -t 0 ]; then ASK=1; fi
for a in "$@"; do
    case "$a" in
        --all) DECK=1; ENGINE=1 ;;
        --macros) ;;
        --deck) DECK=1 ;;
        --engine) ENGINE=1 ;;
        -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
        *) die "unknown option $a (--all, --macros, --deck or --engine)" ;;
    esac
done

[ "$(id -u)" != 0 ] || die "run this as your normal printer user, not root or sudo. It asks for sudo itself when it needs it."
[ -d "$CONF" ] || die "no config folder at $CONF. Set PRINTER_DATA=/path/to/printer_data and run again."
[ -f "$HERE/jks/jks_loader.cfg" ] || die "run this from the JaCaL-Klipper-Suite git clone."

CAN_DECK=1
[ -f "$SITES/sites-available/mainsail" ] || CAN_DECK=0
if [ "$ASK" = 1 ]; then
    on() { if [ -e "$1" ]; then echo "(you have it, this updates it)"; fi; }
    echo
    say "this is what you can install:"
    echo
    echo "  JKS Macro    calibration, print start, filament, menus. This is JKS itself.  $(on "$CONF/jks/jks_loader.cfg")"
    echo "  JKS Deck     a web page with JKS built in, next to the page you have.  $(on "$HOME/jks-deck/index.html")"
    echo "  JKS Engine   explains crashes, checks your slicer files, slices small STLs.  $(on "$HERE/engine/jks_engine.cfg")"
    echo
    yes "Install JKS Macro?" || { say "the other parts need it, so nothing was changed."; exit 0; }
    if [ "$CAN_DECK" = 1 ]; then
        if yes "Install JKS Deck?"; then DECK=1; fi
    else
        say "JKS Deck needs Mainsail on this printer, and I don't see it. So not that one."
    fi
    if yes "Install JKS Engine?"; then ENGINE=1; fi
    echo
fi

# ---- jks/ -> this clone
# config/jks is a real folder holding one link per item in the clone's jks/.
# (A single link for the whole folder would make the loader's
# [include ../jks_user/...] land in the clone instead of your config folder.)
if [ -L "$CONF/jks" ]; then
    rm "$CONF/jks"
elif [ -d "$CONF/jks" ] && [ -n "$(find "$CONF/jks" -mindepth 1 -maxdepth 1 ! -type l)" ]; then
    OLD="$CONF/jks.old-$(date +%Y%m%d-%H%M%S)"
    mv "$CONF/jks" "$OLD"
    say "kept your old jks folder as $(basename "$OLD")."
fi
mkdir -p "$CONF/jks"
find "$CONF/jks" -mindepth 1 -maxdepth 1 -type l ! -exec test -e {} \; -delete
for item in "$HERE/jks"/*; do
    ln -sfn "$item" "$CONF/jks/$(basename "$item")"
done
say "config/jks now links to $HERE/jks (run this again if an update adds a new folder there)."

# ---- test files: gcodes/JKS_tests -> this clone's test_files (each Calibrate test as a G-code file)
if [ -d "$DATA/gcodes" ]; then
    if [ -e "$DATA/gcodes/JKS_tests" ] && [ ! -L "$DATA/gcodes/JKS_tests" ]; then
        warn "gcodes/JKS_tests is a real folder - left it alone, so the test files are not linked."
    else
        ln -sfn "$HERE/test_files" "$DATA/gcodes/JKS_tests"
        say "the Calibrate tests are also G-code files now, in the JKS_tests folder of your G-code files."
    fi
fi

# ---- jks_user/ (yours, never overwritten)
if [ -e "$CONF/jks_user" ]; then
    say "config/jks_user is already there - left as it is."
else
    # under another name first: half a copy (power off, disk full) would count as yours next time
    rm -rf "$CONF/.jks_user.new"
    cp -r "$HERE/jks_user" "$CONF/.jks_user.new"
    python3 "$HERE/tools/jks_fill_user.py" "$CONF" "$CONF/.jks_user.new/jks_user_config.cfg"
    mv "$CONF/.jks_user.new" "$CONF/jks_user"
    say "copied jks_user/ into your config folder. Your own settings go in there."
fi

# ---- update manager
# Moonraker restarts Klipper after an update; JKS Engine restarts itself when its code changes
python3 "$HERE/tools/jks_update_entry.py" "$CONF/moonraker.conf" "$HERE" klipper

# ---- the other parts. One that fails does not stop the rest.
FAILED=""
if [ "$ENGINE" = 1 ]; then
    bash "$HERE/engine/install.sh" || FAILED="$FAILED JKS Engine."
fi

deck() {
    local D="$HOME/jks-deck"
    rm -rf "$D.new" && mkdir "$D.new" && python3 -m zipfile -e "$HERE/deck/jks-deck.zip" "$D.new" && [ -s "$D.new/index.html" ] || return 1
    if [ -f "$D/config.json" ]; then cp "$D/config.json" "$D.new/config.json" || return 1; fi
    chmod -R a+rX "$D.new" || return 1
    rm -rf "$D.old"
    if [ -d "$D" ]; then mv "$D" "$D.old" || return 1; fi
    mv "$D.new" "$D" || { [ -d "$D.old" ] && mv "$D.old" "$D"; return 1; }
    rm -rf "$D.old"
    if [ ! -e "$SITES/sites-enabled/jks-deck" ]; then
        say "putting JKS Deck on port 7140 (asks for your sudo password)..."
        sudo sh "$HERE/deck/deck_site.sh" "$HOME" || return 1
    fi
    # its own Update button, for the next release. Without it the Deck works the same
    python3 "$HERE/tools/jks_update_entry.py" "$CONF/moonraker.conf" --deck "$D" || true
}
if [ "$DECK" = 1 ]; then
    if [ "$CAN_DECK" = 0 ]; then
        warn "JKS Deck needs Mainsail on this printer, and I don't see it."
        FAILED="$FAILED JKS Deck."
    elif deck; then
        say "JKS Deck is on: http://$(hostname -I 2>/dev/null | awk '{print $1}'):7140"
    else
        FAILED="$FAILED JKS Deck."
    fi
fi

# ---- printer.cfg, Klipper and Moonraker: only with somebody there to see it
if [ "$ASK" = 1 ]; then
    python3 "$HERE/tools/jks_root.py" here --finish --config="$CONF" || true
elif ! grep -Eqs "^\[include +(\./)?jks/(jks_loader|\*)\.cfg *\]" "$CONF/printer.cfg"; then
    warn "printer.cfg has no [include jks/jks_loader.cfg] yet - add it near the top, then restart Moonraker and Klipper."
else
    say "restart Moonraker and then Klipper to use it."
fi
if [ -n "$FAILED" ]; then warn "this did not work:$FAILED The reason is further up. The rest is installed."; exit 1; fi
say "done. Next: press JKS_SETUP in your macros, then set up your slicer: docs/ORCA_SETUP.md on GitHub."
