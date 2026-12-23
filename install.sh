#!/bin/bash
# JKS Macro installer with updates - run on the printer host as your normal user:
#
#   cd ~ && git clone https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git
#   ~/JaCaL-Klipper-Suite/install.sh
#
# What it does:
#   - fills your config folder's jks/ with links to this git clone, so updates land
#     straight in Klipper (an old jks/ folder you uploaded by hand is kept as jks.old-DATE)
#   - links gcodes/JKS_tests to the clone's test_files (every Calibrate test as a G-code file)
#   - copies jks_user/ into your config folder if you don't have one yet (it is yours:
#     updates never touch it)
#   - adds [update_manager jks] to moonraker.conf: Mainsail / Fluidd then show JKS in
#     the update list, and restart Klipper after an update
# It never edits printer.cfg. Add [include jks/jks_loader.cfg] yourself (it says so).
set -e

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${PRINTER_DATA:-$HOME/printer_data}"
CONF="$DATA/config"

say()  { printf '\033[1;36mJKS:\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mJKS:\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mJKS:\033[0m %s\n' "$*"; exit 1; }

if [ "$(id -u)" = "0" ]; then
    [ -d /usr/data/printer_data ] || [ -d /mnt/UDISK/printer_data ] || [ -d /mnt/UDISK/printer_config ] && die "this is a rooted Creality printer or pad: use ./install_root.sh instead (try --check first)."
    die "run this as your normal printer user, not root or sudo."
fi
[ -d "$CONF" ] || die "no config folder at $CONF. Set PRINTER_DATA=/path/to/printer_data and run again."
[ -f "$HERE/jks/jks_loader.cfg" ] || die "run this from the JaCaL-Klipper-Suite git clone."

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
    mv "$CONF/.jks_user.new" "$CONF/jks_user"
    say "copied jks_user/ into your config folder. Set up [save_variables] in jks_user/jks_user_config.cfg."
fi

# ---- update manager
# Moonraker restarts Klipper after an update; JKS Engine restarts itself when its code changes
python3 "$HERE/tools/jks_update_entry.py" "$CONF/moonraker.conf" "$HERE" klipper

if ! grep -Eqs "^\[include +(\./)?jks/(jks_loader|\*)\.cfg *\]" "$CONF/printer.cfg"; then
    warn "printer.cfg has no [include jks/jks_loader.cfg] yet - add it near the top, then restart Klipper."
fi
say "done. Restart Moonraker (for the update entry), then Klipper. Updates: Mainsail -> Machine -> Update Manager -> jks."
