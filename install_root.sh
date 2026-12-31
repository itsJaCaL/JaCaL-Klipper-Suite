#!/bin/sh
# JKS installer for ROOTED Creality printers and pads: K1 and K2 families, Nebula Pad,
# Sonic Pad on Creality's firmware, and Sonic Pads with their own Klipper setup. Plain sh, no bash, no sudo.
# You want ./install.sh: it works on every printer and uses this one where it has to.
#
#   ./install_root.sh --check       look only: says what it finds, changes nothing
#   ./install_root.sh               install the macros and JKS Engine
#   ./install_root.sh --no-engine   macros only
#   ./install_root.sh --uninstall   take JKS out again (keeps jks_user/ and your settings)
#   ... --config=/path/to/folder    the folder printer.cfg is in, if it finds the wrong one
#
# It asks the running Klipper where its files are, so start Klipper first.
# It does not root anything. It never edits printer.cfg, Klipper, Moonraker's own files
# or Creality's macros.
#
# STATUS: tested on fake printer folders only, not on a real printer or pad yet.
# Run --check first and keep a way back to stock firmware.

HERE="$(cd "$(dirname "$0")" && pwd)"
SYS="${JKS_SYSROOT:-}"          # only for the tests: a folder that plays the printer's /
ENGINE=1
MODE=install
CONF=""
for a in "$@"; do
    case "$a" in
        --check) MODE=check ;;
        --facts) MODE=facts ;;      # for tools/jks_root.py: --check as lines a program can read
        --uninstall) MODE=uninstall ;;
        --no-engine) ENGINE=0 ;;
        --config=*) CONF="${a#--config=}" ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) echo "JKS: unknown option $a (try --help)"; exit 2 ;;
    esac
done

say()  { echo "JKS: $*"; }
warn() { echo "JKS: ! $*"; }
die()  { echo "JKS: STOPPED - $*"; exit 1; }

# ---------------------------------------------------------------- what is this printer?
# Every Klipper that is running: "folder of printer.cfg|klippy.log". This finds the right
# folder on any layout, also one somebody built by hand.
running_klippers() {
    for c in "$SYS"/proc/[0-9]*/cmdline; do
        [ -r "$c" ] || continue
        tr '\000' '\n' < "$c" 2>/dev/null | awk '
            /klippy\.py$/ {k = 1; next}
            k && last == "-l" {log_ = $0}
            k && !cfg && /\.cfg$/ && last !~ /^-/ {cfg = $0}
            {last = $0}
            END {if (cfg) {sub(/\/[^\/]*$/, "", cfg); print cfg "|" log_}}'
    done | sort -u
}
KLIPPERS="$(running_klippers)"
# the socket Klipper listens on for Moonraker (klippy.py ... -a SOCKET), when exactly one Klipper runs
klipper_socket() {
    for c in "$SYS"/proc/[0-9]*/cmdline; do
        [ -r "$c" ] || continue
        tr '\000' '\n' < "$c" 2>/dev/null | awk '/klippy\.py$/ {k = 1; next} k && last == "-a" {s = $0} {last = $0} END {if (s) print s}'
    done | sort -u | awk '{n++; s = $0} END {if (n == 1) print s}'
}
HOW=""
KLOG=""
if [ -n "$CONF" ]; then HOW="you said so"
elif [ -n "${PRINTER_DATA:-}" ]; then
    CONF="$PRINTER_DATA/config"; HOW="PRINTER_DATA"
    [ ! -d "$CONF" ] && [ -f "$PRINTER_DATA/printer.cfg" ] && CONF="$PRINTER_DATA"
elif [ "$(printf '%s\n' "$KLIPPERS" | grep -c .)" -gt 1 ]; then HOW=several
elif [ -n "$KLIPPERS" ] && [ -d "$SYS${KLIPPERS%%|*}" ]; then
    CONF="$SYS${KLIPPERS%%|*}"; KLOG="${KLIPPERS#*|}"; HOW="from the running Klipper"
else
    for d in /mnt/UDISK/printer_data/config /mnt/UDISK/printer_config /usr/data/printer_data/config /root/printer_data/config; do
        if [ -d "$SYS$d" ]; then CONF="$SYS$d"; HOW="the usual place, Klipper is not running"; break; fi
    done
    if [ -z "$CONF" ]; then
        for d in "$SYS"/home/*/printer_data/config; do
            [ -d "$d" ] && CONF="$d" && HOW="the usual place, Klipper is not running" && break
        done
    fi
fi
case "$CONF" in ?*/) CONF="${CONF%/}" ;; esac

# G-code folder: next to config, or whatever [virtual_sdcard] says
GCODES=""
LOGS=""
case "$CONF" in
    */config) GCODES="${CONF%/config}/gcodes"; LOGS="${CONF%/config}/logs" ;;
esac
if [ -n "$CONF" ] && [ ! -d "$GCODES" ]; then
    GCODES="$(cat "$CONF"/*.cfg 2>/dev/null | tr -d '\r' | awk '/^\[/ {on = ($0 ~ /^\[virtual_sdcard\]/)} on && /^path[ \t]*[:=]/ {sub(/^path[ \t]*[:=][ \t]*/, ""); sub(/[ \t]*(#.*)?$/, ""); print; exit}')"
    case "$GCODES" in "~"/*) GCODES="$HOME${GCODES#"~"}" ;; esac
    [ -n "$GCODES" ] && GCODES="$SYS$GCODES"
fi
# logs: where klippy.log is, so Mainsail / Fluidd can show Engine's files too
case "$KLOG" in /*/*) [ -d "$SYS${KLOG%/*}" ] && LOGS="$SYS${KLOG%/*}" ;; esac
# not into RAM, where they are gone after a restart, and not where there is no logs folder
case "$LOGS" in ""|"$SYS"/tmp|"$SYS"/tmp/*|"$SYS"/var/log*|"$SYS"/dev/*) LOGS="$HERE/engine/data" ;; esac

NAME="$(cat "$SYS/etc/hostname" "$SYS/proc/sys/kernel/hostname" 2>/dev/null | head -n 1)"
FAMILY=unknown
case "$CONF" in
    "$SYS"/mnt/UDISK/printer_config*) FAMILY="Sonic Pad" ;;
    "$SYS"/mnt/UDISK/*)
        FAMILY=K2
        # a Sonic Pad that was changed over to the newer folder layout
        if [ -d "$SYS/mnt/UDISK/printer_config" ]; then FAMILY="Sonic Pad"; fi
        case "$NAME" in [Ss][Pp][Aa][Dd]*|[Ss]onic*) FAMILY="Sonic Pad" ;; esac ;;
    "$SYS"/usr/data/*) FAMILY="K1 or Nebula Pad" ;;
    *)
        case "$NAME" in [Ss][Pp][Aa][Dd]*|[Ss]onic*) FAMILY="Sonic Pad" ;; esac
        case "$CONF" in "$SYS"/home/sonic/*) FAMILY="Sonic Pad" ;; esac ;;
esac
INITD="$SYS/etc/init.d"
UNIT="$SYS/etc/systemd/system/jks-engine.service"
SERVICE=none
if [ -d "$SYS/run/systemd/system" ]; then SERVICE=systemd
elif [ -f "$SYS/etc/rc.common" ]; then SERVICE=procd
elif [ -d "$INITD" ]; then SERVICE=initd
fi
# whose Klipper is it? root's: this script. Somebody else's: install.sh does it all.
OWNER="$(ls -ldn "$CONF" 2>/dev/null | awk '{print $3}')"
NOTROOT=0
if [ "$SERVICE" = systemd ] && [ -d "$CONF" ] && [ "${JKS_OWNER:-$OWNER}" != 0 ]; then NOTROOT=1; fi
PORT="$(tr -d '\r' < "$CONF/moonraker.conf" 2>/dev/null | awk '/^\[/ {on = ($0 ~ /^\[server\]/)} on && /^port[ \t]*[:=]/ {sub(/[#;].*/, ""); gsub(/[^0-9]/, ""); print; exit}')"
case "$PORT" in ""|0*|??????*) PORT=7125 ;; esac
[ "$PORT" -le 65535 ] || PORT=7125
PY="$(command -v python3 2>/dev/null)"
PYOK=0
if [ -n "$PY" ] && "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' 2>/dev/null; then PYOK=1; fi
GIT=0
if command -v git >/dev/null 2>&1 && [ -d "$HERE/.git" ]; then GIT=1; fi

# Every include that ends up in the jks folder, followed from printer.cfg the way Klipper does it. Files that are
# not included (Klipper's dated printer-....cfg copies) don't count, and neither do lines that are commented out.
jks_includes() (    # file depth
    [ "$2" -le 6 ] && [ -f "$1" ] || exit 0
    d="$(dirname "$1")"
    J="$(cd "$CONF/jks" 2>/dev/null && pwd -P)"
    tr -d '\r' < "$1" | sed -n 's/^[[:space:]]*\[include[[:space:]]\{1,\}\([^]#]*\)\].*/\1/p' | while IFS= read -r inc; do
        while :; do case "$inc" in *" ") inc="${inc% }" ;; ./*) inc="${inc#./}" ;; *) break ;; esac; done
        case "$inc" in /*) p="$SYS$inc" ;; *) p="$d/$inc" ;; esac
        case "$p" in "$CONF"/jks/*) echo "[include $inc] in ${1#"$CONF"/}"; continue ;; esac
        IFS=''
        for g in $p; do
            [ -f "$g" ] || continue
            r="$(cd "$(dirname "$g")" 2>/dev/null && pwd -P)"
            case "$r/" in
                "${J:-/none}"/*|"$HERE"/jks/*) echo "[include $inc] in ${1#"$CONF"/}" ;;
                *) jks_includes "$g" $(($2 + 1)) ;;
            esac
        done
    done
)

# macros already in the config that a JKS alias file would clash with
has_macro() {
    [ -d "$CONF" ] || return 1
    for f in "$CONF"/*.cfg "$CONF"/*/*.cfg; do
        case "$f" in "$CONF"/jks/*|"$CONF"/jks_user/*) continue ;; esac
        [ -f "$f" ] && grep -qi "^\[gcode_macro $1\]" "$f" && return 0
    done
    return 1
}
free_mb() { df -k "$1" 2>/dev/null | awk 'NR>1 && $(NF-2) ~ /^[0-9]+$/ {print int($(NF-2)/1024)}' | tail -n 1; }

report() {
    say "looks like:       $FAMILY"
    if [ "$HOW" = several ]; then
        say "config folder:    more than one Klipper is running:"
        printf '%s\n' "$KLIPPERS" | while IFS='|' read -r d _; do say "                    $d"; done
        return 0
    fi
    say "config folder:    ${CONF:-not found}${HOW:+ ($HOW)}"
    [ -d "$CONF" ] && say "G-code folder:    ${GCODES:-not found, so no test files}"
    [ -d "$CONF" ] && say "Moonraker port:   $PORT"
    say "processor:        $(uname -m)"
    if [ "$PYOK" = 1 ]; then say "python:           $("$PY" --version 2>&1) - fine for JKS Engine"
    else say "python:           ${PY:-none} - JKS Engine needs 3.7 or newer, the macros don't need it"; fi
    case "$SERVICE" in
        procd) say "services:         procd (K2 and Sonic Pad style)" ;;
        initd) say "services:         init.d scripts (K1 and Nebula Pad style)" ;;
        systemd) say "services:         systemd" ;;
        *)     say "services:         none found, so Engine can't start by itself" ;;
    esac
    if [ "$GIT" = 1 ]; then say "updates:          git clone, so Moonraker can update JKS"
    else say "updates:          no git here, so updating means copying a new JKS folder over this one"; fi
    [ -d "$CONF" ] || return 0
    say "free space:       $(free_mb "$CONF") MB"
    if [ -f "$CONF/moonraker.conf" ]; then say "moonraker.conf:   found"; else say "moonraker.conf:   not in the config folder"; fi
    if [ -n "$(jks_includes "$CONF/printer.cfg" 0)" ]; then say "printer.cfg:      already includes JKS"
    else say "printer.cfg:      does not include JKS yet"; fi
    C=""
    for m in START_PRINT END_PRINT PRINT_START PRINT_END PAUSE RESUME CANCEL_PRINT LOAD_FILAMENT UNLOAD_FILAMENT; do
        has_macro "$m" && C="$C $m"
    done
    [ -n "$C" ] && warn "your config already has:$C. Leave JKS's print_aliases.cfg and toolhead_aliases.cfg off."
    if [ "$FAMILY" = K2 ] || has_macro M141 || has_macro M191; then
        warn "this printer has its own M141 / M191 (chamber). If you want the slicer aliases, use slicer_aliases_no_chamber.cfg."
    fi
    if [ "$FAMILY" = "Sonic Pad" ]; then
        say "note:             if JKS popups don't show (older Mainsail / Fluidd), pick from the list in the console with JKS_PICK."
    fi
    [ "$NOTROOT" = 1 ] && warn "this Klipper belongs to a normal user, not root. Use ./install.sh as that user instead."
    return 0
}

if [ "$MODE" = facts ]; then
    fact() { echo "JKSFACT $1=$2"; }
    [ "$HOW" = several ] && printf '%s\n' "$KLIPPERS" | while IFS='|' read -r d _; do fact klipper "$SYS$d"; done
    fact sys "$SYS"
    fact family "$FAMILY"
    fact firmware "$(grep -hi 'version' "$SYS/etc/ota_info" 2>/dev/null | tr -d '\r' | head -n 1)"
    if [ -d "$CONF" ]; then
        fact conf "$CONF"
        fact port "$PORT"
        fact notroot "$NOTROOT"
        fact service "$SERVICE"
        fact uds "$(klipper_socket)"
        [ -f "$CONF/moonraker.conf" ] && fact moonconf 1
        fact free "$(free_mb "$CONF")"
        fact files "$(find "$CONF/" \( -type f -o -type l \) 2>/dev/null | grep -c .)"
        case "$CONF" in */config) [ -d "${CONF%/config}/database" ] && fact database 1 ;; esac
        [ -e "$CONF/jks/jks_loader.cfg" ] && fact jks 1
        [ -n "$(jks_includes "$CONF/printer.cfg" 0)" ] && fact included 1
    fi
    fact end 1
    exit 0
fi

if [ "$MODE" = check ]; then
    say "looking only, nothing will be changed."
    report
    if [ "$HOW" = several ]; then say "pick one: $0 --check --config=/one/of/those"
    elif [ "$NOTROOT" = 1 ]; then say "done."
    elif [ -d "$CONF" ]; then say "done. Run without --check to install."
    else say "no Klipper config folder found. Is it rooted, with Klipper and Moonraker on it? If the folder is somewhere else: $0 --check --config=/path/to/the/folder"; fi
    exit 0
fi

[ "$(id -u)" = 0 ] || [ -n "$SYS" ] || die "run this as root (that is what rooted Creality printers use)."
[ "$HOW" = several ] && { report; die "more than one Klipper is running. Pick one: $0 --config=/one/of/those"; }
[ -d "$CONF" ] || die "no Klipper config folder found. Run again with --config=/path/to/the/folder (the one printer.cfg is in)."
[ "$NOTROOT" = 0 ] || die "this Klipper belongs to a normal user, not root. Use ./install.sh as that user."
[ -f "$HERE/jks/jks_loader.cfg" ] || die "run this from the JaCaL-Klipper-Suite folder."
case "$HERE" in *" "*) die "the JKS folder's path has a space in it. Move it somewhere without one." ;; esac

stop_engine() {
    if [ -f "$INITD/S99jks_engine" ]; then "$INITD/S99jks_engine" stop; fi
    if [ -f "$INITD/jks_engine" ] && [ -z "$SYS" ]; then "$INITD/jks_engine" stop; fi
    if [ -f "$UNIT" ] && [ -z "$SYS" ]; then systemctl stop jks-engine; fi
    return 0
}

if [ "$MODE" = uninstall ]; then
    IN="$(jks_includes "$CONF/printer.cfg" 0 | head -n 1)"
    if [ -n "$IN" ]; then
        die "take this line out first, or Klipper won't start without JKS: $IN"
    fi
    stop_engine
    if [ -f "$INITD/jks_engine" ]; then
        [ -z "$SYS" ] && "$INITD/jks_engine" disable
        rm -f "$INITD/jks_engine"
    fi
    rm -f "$INITD/S99jks_engine"
    if [ -f "$UNIT" ]; then
        [ -z "$SYS" ] && systemctl disable jks-engine
        rm -f "$UNIT"
        [ -z "$SYS" ] && systemctl daemon-reload
    fi
    # only the links this script made, never a real file
    for l in "$CONF"/jks/*; do [ -L "$l" ] && rm -f "$l"; done
    rmdir "$CONF/jks" 2>/dev/null
    [ -n "$GCODES" ] && [ -L "$GCODES/JKS_tests" ] && rm -f "$GCODES/JKS_tests"
    say "JKS is out. Kept: config/jks_user, engine/jks_engine.cfg and this folder."
    say "If moonraker.conf has [update_manager jks], delete that block by hand."
    exit 0
fi

# ---------------------------------------------------------------- install
report
F="$(free_mb "$CONF")"
if [ -n "$F" ] && [ "$F" -lt 20 ]; then die "only $F MB free. Clear some space first."; fi

# config/jks: a real folder with one link per item, so ../jks_user stays in the config folder
if [ -L "$CONF/jks" ]; then
    rm -f "$CONF/jks"
elif [ -d "$CONF/jks" ]; then
    REAL=0
    for l in "$CONF"/jks/*; do [ -e "$l" ] && [ ! -L "$l" ] && REAL=1; done
    if [ "$REAL" = 1 ]; then
        OLD="$CONF/jks.old-$(date +%Y%m%d-%H%M%S)"
        mv "$CONF/jks" "$OLD" || die "could not move the old jks folder."
        say "kept your old jks folder as $(basename "$OLD")."
    fi
fi
mkdir -p "$CONF/jks" || die "can't write to $CONF."
for l in "$CONF"/jks/*; do [ -L "$l" ] && [ ! -e "$l" ] && rm -f "$l"; done
for item in "$HERE"/jks/*; do
    ln -sfn "$item" "$CONF/jks/$(basename "$item")" || die "could not link $(basename "$item")."
done
say "config/jks links to $HERE/jks."

if [ -n "$GCODES" ] && [ -d "$GCODES" ]; then
    if [ -e "$GCODES/JKS_tests" ] && [ ! -L "$GCODES/JKS_tests" ]; then
        warn "gcodes/JKS_tests is a real folder - left alone."
    else
        ln -sfn "$HERE/test_files" "$GCODES/JKS_tests"
        say "the Calibrate tests are in gcodes/JKS_tests."
    fi
fi

if [ -e "$CONF/jks_user" ]; then say "config/jks_user is already there - left as it is."
else
    # under another name first: half a copy (power off, disk full) would count as yours next time
    rm -rf "$CONF/.jks_user.new"
    cp -r "$HERE/jks_user" "$CONF/.jks_user.new" || die "could not copy jks_user."
    # its example path for [save_variables] becomes the right one for this printer
    sed -i "s|^#filename: .*jks_variables.cfg|#filename: ${CONF#"$SYS"}/jks_user/jks_variables.cfg|" "$CONF/.jks_user.new/jks_user_config.cfg" || die "could not write jks_user."
    if [ -n "$PY" ]; then "$PY" "$HERE/tools/jks_fill_user.py" "$CONF" "$CONF/.jks_user.new/jks_user_config.cfg" "$SYS" || die "could not write jks_user."; fi
    mv "$CONF/.jks_user.new" "$CONF/jks_user" || die "could not write jks_user."
    say "copied jks_user/ into your config folder."
fi

if [ "$ENGINE" = 1 ] && [ "$PYOK" = 0 ]; then
    warn "no Python 3.7 or newer, so JKS Engine is left out. The macros work without it."
    ENGINE=0
fi
if [ "$ENGINE" = 1 ]; then
    CFG="$HERE/engine/jks_engine.cfg"
    if [ ! -s "$CFG" ]; then
        printf '%s\n' '# JKS Engine settings - see jks_engine.cfg.example for everything you can set.' \
            '[engine]' 'beat_seconds: 0' '# the JKS page, http://<this printer>:7130 (read only, no password). 0 = off' 'page_port: 7130' '' '[printer printer]' 'host: localhost' "port: $PORT" > "$CFG.new" \
            && mv "$CFG.new" "$CFG" || die "could not write $CFG."
        say "made engine/jks_engine.cfg (this printer, localhost:$PORT)."
    fi
    mkdir -p "$LOGS"
    case "$SERVICE" in
        procd) SRC=jks_engine.procd; DST="$INITD/jks_engine" ;;
        initd) SRC=S99jks_engine;    DST="$INITD/S99jks_engine" ;;
        systemd) SRC=jks-engine.service; DST="$UNIT" ;;
        *)     SRC="" ;;
    esac
    if [ -z "$SRC" ]; then
        warn "no service system found. Start Engine by hand: $PY $HERE/engine/jks_engine.py --config $CFG --data $LOGS"
    else
        stop_engine >/dev/null 2>&1
        sed -e "s|@PY@|$PY|g" -e "s|@ENGINE@|$HERE/engine|g" -e "s|@LOGS@|$LOGS|g" "$HERE/engine/root/$SRC" > "$DST" \
            && chmod 755 "$DST" || die "could not write $DST."
        if [ -z "$SYS" ]; then
            case "$SERVICE" in
                systemd) systemctl daemon-reload; systemctl enable --now jks-engine ;;
                procd) "$DST" enable; "$DST" start ;;
                *) "$DST" start ;;
            esac
        fi
        say "JKS Engine starts with the printer ($DST). A firmware update can remove it - run this again if so."
    fi
fi

if [ "$GIT" = 1 ] && [ "$PYOK" = 1 ] && [ -f "$CONF/moonraker.conf" ]; then
    "$PY" "$HERE/tools/jks_update_entry.py" "$CONF/moonraker.conf" "$HERE" klipper
fi

# the guide (tools/jks_root.py) adds the line itself after this, so then nobody has to be told
if [ -n "${JKS_GUIDE:-}" ]; then say "JKS Macro is on the printer."; exit 0; fi
if [ -z "$(jks_includes "$CONF/printer.cfg" 0)" ]; then
    say "last step, by hand: add [include jks/jks_loader.cfg] near the top of printer.cfg, then restart Klipper."
fi
say "done. After the restart the console should say JKS ... ready."
