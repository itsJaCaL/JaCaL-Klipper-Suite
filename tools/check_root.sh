#!/bin/sh
# Tests install_root.sh against fake K1, K2, Nebula Pad and Sonic Pad folders. Nothing outside a temp folder is touched.
#   sh tools/check_root.sh            (Linux or WSL)
SH="${TEST_SH:-sh}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
BAD=0; N=0
ok() { N=$((N+1)); if eval "$2"; then :; else BAD=$((BAD+1)); echo "ERROR: $1"; fi; }
# a copy of the repo, so engine/jks_engine.cfg is made there
mkdir "$T/JKS"; (cd "$REPO" && tar cf - install_root.sh jks jks_user test_files engine/*.py engine/root tools/jks_update_entry.py tools/jks_fill_user.py) | (cd "$T/JKS" && tar xf -)
I="$T/JKS/install_root.sh"
fake() {  # name datafolder
    R="$T/$1"; D="$R$2"
    mkdir -p "$D/config" "$D/gcodes" "$R/etc/init.d"
    printf '[printer]\nkinematics: corexy\n' > "$D/config/printer.cfg"
    printf '[gcode_macro START_PRINT]\ngcode:\n  G28\n' > "$D/config/gcode_macro.cfg"
    printf '[server]\nport: 7125\n' > "$D/config/moonraker.conf"
}
snap() { (cd "$1" && find . | sort && find . -type f -exec md5sum {} \; | sort); }
run() { JKS_SYSROOT="$R" $SH "$I" "$@" > "$T/out" 2>&1; RC=$?; }

fake k1 /usr/data/printer_data
snap "$R" > "$T/a"; run --check; snap "$R" > "$T/b"
ok "check changes nothing" 'cmp -s "$T/a" "$T/b"'
ok "check exits 0" '[ $RC = 0 ]'
ok "K1 found" 'grep -q "looks like:       K1 or Nebula Pad" "$T/out"'
ok "START_PRINT clash named" 'grep -q "already has: START_PRINT" "$T/out"'
ok "no chamber warning on a K1" '! grep -q M141 "$T/out"'
run
ok "K1 install exits 0" '[ $RC = 0 ]'
ok "loader reachable" '[ -f "$D/config/jks/jks_loader.cfg" ]'
ok "jks is a real folder" '[ -d "$D/config/jks" ] && [ ! -L "$D/config/jks" ]'
ok "jks_user copied, not linked" '[ -f "$D/config/jks_user/jks_user_config.cfg" ] && [ ! -L "$D/config/jks_user" ]'
ok "test files linked" '[ -f "$D/gcodes/JKS_tests/JKS_menu_test.gcode" ]'
ok "init.d service written" '[ -x "$R/etc/init.d/S99jks_engine" ]'
ok "no placeholders left" '! grep -q "@[A-Z]*@" "$R/etc/init.d/S99jks_engine"'
ok "printer.cfg untouched" '[ "$(cat "$D/config/printer.cfg")" = "$(printf "[printer]\nkinematics: corexy")" ]'
ok "says to add the include" 'grep -q "include jks/jks_loader.cfg" "$T/out"'
echo mine > "$D/config/jks_user/mine.cfg"
ln -s /nowhere "$D/config/jks/gone"
run
ok "second run exits 0" '[ $RC = 0 ]'
ok "your jks_user survives" '[ "$(cat "$D/config/jks_user/mine.cfg")" = mine ]'
ok "dead links cleaned up" '[ ! -L "$D/config/jks/gone" ]'

# the service itself, with a stand-in for Engine that dies once
cat > "$T/JKS/engine/jks_engine.py" <<'P'
import os, time
print('up', os.getpid(), flush=True)
time.sleep(60)
P
export JKS_PIDFILE="$T/pid"
S="$R/etc/init.d/S99jks_engine"; L="$D/logs/jks_engine.log"
$SH "$S" start >/dev/null; sleep 1
ok "service runs" '$SH "$S" status >/dev/null'
ok "engine is up" 'grep -q "^up" "$L"'
P1="$(sed -n "s/^up //p" "$L" | tail -n 1)"
$SH "$S" start > "$T/out"
ok "second start does nothing" 'grep -q already "$T/out" && [ "$(grep -c "^up" "$L")" = 1 ]'
kill "$P1"; sleep 11
ok "comes back after a crash" '[ "$(grep -c "^up" "$L")" = 2 ]'
P2="$(sed -n "s/^up //p" "$L" | tail -n 1)"
$SH "$S" stop >/dev/null; sleep 1
ok "stop also stops engine" '! kill -0 "$P2" 2>/dev/null'
ok "status says stopped" '! $SH "$S" status >/dev/null'

# includes, the way Klipper follows them
C="$D/config"; BASE='[printer]\nkinematics: corexy\n'
printf "$BASE" > "$C/printer.cfg.keep"
for inc in '[include ./jks/jks_loader.cfg]' '[include jks/*.cfg]' '[include  jks/jks_loader.cfg]' '[include jks/jks_loader.cfg ]  # JKS' '[include my\040macros/*.cfg]' '[include more.cfg]' "[include ${C#"$R"}/jks/jks_loader.cfg]"; do
    printf "$BASE" > "$C/printer.cfg"; printf "$inc\r\n" >> "$C/printer.cfg"
    mkdir -p "$C/my macros"; echo '[include ../jks/jks_loader.cfg]' > "$C/my macros/a.cfg"; echo '[include jks/jks_loader.cfg]' > "$C/more.cfg"
    run --uninstall
    ok "uninstall refuses: $inc" '[ $RC = 1 ] && [ -e "$C/jks/jks_loader.cfg" ] && grep -q "take this line out first" "$T/out"'
    run --check
    ok "check sees: $inc" 'grep -q "already includes JKS" "$T/out"'
done
printf "$BASE#[include jks/jks_loader.cfg]\n[include printer.cfg]\n" > "$C/printer.cfg"
cp "$C/more.cfg" "$C/printer-20251201_120000.cfg"
run --check
ok "a commented-out include and an old copy don't count" 'grep -q "does not include JKS yet" "$T/out"'
run
ok "install still names the last step" 'grep -q "last step, by hand" "$T/out"'
rm -r "$C/my macros"; rm "$C/more.cfg" "$C/printer.cfg.keep"
printf "$BASE" > "$C/printer.cfg"
echo '[include jks/jks_loader.cfg]' >> "$D/config/printer.cfg"
run --uninstall
ok "uninstall refuses while included" '[ $RC = 1 ] && [ -e "$D/config/jks/jks_loader.cfg" ]'
printf '[printer]\nkinematics: corexy\n' > "$D/config/printer.cfg"
run --uninstall
ok "uninstall exits 0" '[ $RC = 0 ]'
ok "links and service gone" '[ ! -e "$D/config/jks" ] && [ ! -e "$R/etc/init.d/S99jks_engine" ]'
ok "jks_user kept" '[ -f "$D/config/jks_user/mine.cfg" ]'
ok "the JKS folder itself is whole" '[ -f "$T/JKS/jks/jks_loader.cfg" ]'

fake k2 /mnt/UDISK/printer_data
touch "$R/etc/rc.common"
mkdir "$D/config/jks"; echo old > "$D/config/jks/old.cfg"
run
ok "K2 install exits 0" '[ $RC = 0 ]'
ok "K2 found" 'grep -q "looks like:       K2" "$T/out"'
ok "K2 chamber warning" 'grep -q slicer_aliases_no_chamber "$T/out"'
ok "procd service" 'grep -q procd_open_instance "$R/etc/init.d/jks_engine" && ! grep -q "@[A-Z]*@" "$R/etc/init.d/jks_engine"'
ok "old hand-copied jks kept" 'grep -q old "$D"/config/jks.old-*/old.cfg'
fake noeng /usr/data/printer_data
run --no-engine
ok "macros only" '[ -e "$D/config/jks/jks_loader.cfg" ] && [ ! -e "$R/etc/init.d/S99jks_engine" ]'

# --- pads
klippy() {  # pid config [log]: a running Klipper
    mkdir -p "$R/proc/$1"
    printf '%s\0' /usr/bin/python3 /usr/share/klipper/klippy/klippy.py "$2" -l "${3:-/tmp/klippy.log}" -a /tmp/uds > "$R/proc/$1/cmdline"
}
newcfg() { rm -f "$T/JKS/engine/jks_engine.cfg"; }

# Sonic Pad on Creality's firmware: no printer_data, config straight on the drive
R="$T/sonic"; D="$R/mnt/UDISK/printer_config"
mkdir -p "$D" "$R/mnt/UDISK/my_gcode" "$R/mnt/UDISK/printer_logs" "$R/etc/init.d"; touch "$R/etc/rc.common"
printf '[printer]\r\nkinematics: cartesian\r\n[virtual_sdcard]\r\npath: /mnt/UDISK/my_gcode  # files\r\n' > "$D/printer.cfg"
printf '[server]\nhost: 0.0.0.0\nport: 7126\n[other]\nport: 1\n' > "$D/moonraker.conf"
snap "$R" > "$T/a"; run --check; snap "$R" > "$T/b"
ok "Sonic Pad: check changes nothing" '[ $RC = 0 ] && cmp -s "$T/a" "$T/b"'
ok "Sonic Pad found with Klipper stopped" 'grep -q "looks like:       Sonic Pad" "$T/out" && grep -q "Klipper is not running" "$T/out"'
ok "Sonic Pad: popups note, no chamber warning" 'grep -q JKS_PICK "$T/out" && ! grep -q M141 "$T/out"'
klippy 77 /mnt/UDISK/printer_config/printer.cfg /mnt/UDISK/printer_logs/klippy.log
newcfg; run
ok "Sonic Pad installs" '[ $RC = 0 ] && [ -f "$D/jks/jks_loader.cfg" ] && [ -f "$D/jks_user/jks_user_config.cfg" ]'
ok "Sonic Pad: found from the running Klipper" 'grep -q "from the running Klipper" "$T/out"'
ok "Sonic Pad: G-code folder from [virtual_sdcard]" '[ -f "$R/mnt/UDISK/my_gcode/JKS_tests/JKS_menu_test.gcode" ]'
ok "Sonic Pad: Moonraker port used" 'grep -qx "port: 7126" "$T/JKS/engine/jks_engine.cfg"'
ok "Sonic Pad: procd service, logs next to klippy.log" 'grep -q -- "--data $R/mnt/UDISK/printer_logs\$" "$R/etc/init.d/jks_engine" && ! grep -q "@[A-Z]*@" "$R/etc/init.d/jks_engine"'
ok "save path filled in and on" 'tr -d "\r" < "$D/jks_user/jks_user_config.cfg" | grep -qx "filename: /mnt/UDISK/printer_config/jks_user/jks_variables.cfg"'
run --uninstall
ok "Sonic Pad: uninstall" '[ $RC = 0 ] && [ ! -e "$D/jks" ] && [ ! -e "$R/etc/init.d/jks_engine" ] && [ ! -e "$R/mnt/UDISK/my_gcode/JKS_tests" ] && [ -d "$D/jks_user" ]'
# a second printer on the same pad
mkdir -p "$R/mnt/UDISK/printer_config2"; cp "$D/printer.cfg" "$R/mnt/UDISK/printer_config2/"
klippy 78 /mnt/UDISK/printer_config2/printer.cfg
run --check
ok "two printers: check lists both" '[ $RC = 0 ] && grep -q "printer_config$" "$T/out" && grep -q "printer_config2$" "$T/out"'
run
ok "two printers: install asks which" '[ $RC = 1 ] && [ ! -e "$D/jks" ] && [ ! -e "$R/mnt/UDISK/printer_config2/jks" ]'
run --config="$R/mnt/UDISK/printer_config2/" --no-engine
ok "--config picks one" '[ $RC = 0 ] && [ -e "$R/mnt/UDISK/printer_config2/jks/jks_loader.cfg" ] && [ ! -e "$D/jks" ]'

# hacked Sonic Pad: newer folder layout on Creality's system, old config folder still there
fake hacked /mnt/UDISK/printer_data
touch "$R/etc/rc.common"; mkdir -p "$R/mnt/UDISK/printer_config"; echo old > "$R/mnt/UDISK/printer_config/printer.cfg"
klippy 90 /mnt/UDISK/printer_data/config/printer.cfg /mnt/UDISK/printer_data/logs/klippy.log
run
ok "hacked pad: the config Klipper uses, not the old one" '[ $RC = 0 ] && [ -e "$D/config/jks/jks_loader.cfg" ] && [ ! -e "$R/mnt/UDISK/printer_config/jks" ]'
ok "hacked pad is not taken for a K2" 'grep -q "looks like:       Sonic Pad" "$T/out" && ! grep -q M141 "$T/out"'
fake moved /mnt/UDISK/printer_data
touch "$R/etc/rc.common"; echo spad-1234 > "$R/etc/hostname"; run --check
ok "hacked pad known by its name" 'grep -q "looks like:       Sonic Pad" "$T/out"'
# a folder nobody would guess
fake odd /opt/stuff
klippy 5 /opt/stuff/config/printer.cfg
printf 'grep\0klippy.py\0' > "$R/proc/5/x"; mkdir "$R/proc/6"; printf 'vi\0/etc/other.cfg\0' > "$R/proc/6/cmdline"
run
ok "any folder works when Klipper runs" '[ $RC = 0 ] && [ -e "$D/config/jks/jks_loader.cfg" ]'

# hacked Sonic Pad with Debian: root's Klipper is ours, a normal user's is for install.sh
fake deb /home/sonic/printer_data
mkdir -p "$R/run/systemd/system" "$R/etc/systemd/system"
JKS_OWNER=1000; export JKS_OWNER
run --check
ok "Debian pad: sent to install.sh" '[ $RC = 0 ] && grep -q "install.sh as that user" "$T/out" && ! grep -q "Run without --check" "$T/out"'
run
ok "Debian pad: root install refused" '[ $RC = 1 ] && [ ! -e "$D/config/jks" ]'
JKS_OWNER=0
run
ok "all-root Debian pad: systemd service" '[ $RC = 0 ] && grep -q "^ExecStart=.*jks_engine.py --config .* --data $D/logs$" "$R/etc/systemd/system/jks-engine.service" && ! grep -q "@[A-Z]*@" "$R/etc/systemd/system/jks-engine.service"'
run --uninstall
ok "all-root Debian pad: uninstall" '[ $RC = 0 ] && [ ! -e "$R/etc/systemd/system/jks-engine.service" ] && [ ! -e "$D/config/jks" ]'
unset JKS_OWNER

# Nebula Pad: K1 layout; logs in RAM are not used for Engine's files
fake nebula /usr/data/printer_data
klippy 9 /usr/data/printer_data/config/printer.cfg /tmp/klippy.log
run
ok "Nebula Pad installs, crash notes not in RAM" '[ $RC = 0 ] && grep -q "K1 or Nebula" "$T/out" && ! grep -q "^LOGS=.*/tmp$" "$R/etc/init.d/S99jks_engine"'

# the port line, with what people write behind it
for q in '7125  # was 80|7125' '7130;x|7130' '99999|7125' 'abc|7125' '123456789012345678901|7125' '0|7125'; do
    printf '[server]\nport: %s\n' "${q%|*}" > "$D/config/moonraker.conf"
    run --check
    ok "port ${q%|*}" 'grep -q "Moonraker port:   ${q#*|}\$" "$T/out"'
done

# moonraker.conf: one update entry, and the first backup stays
if command -v python3 >/dev/null 2>&1; then
    M="$T/m/moonraker.conf"; mkdir "$T/m"
    printf '[server]\nport: 7125\n\n[update_manager jks-engine]  # old\ntype: git_repo\npath: /old\n\n# about the next one\n[update_manager other]\ntype: web\n\n[update_manager jks]\ntype: git_repo\npath: /new\nmanaged_services: klipper\n' > "$M"
    cp "$M" "$T/first"
    python3 "$T/JKS/tools/jks_update_entry.py" "$M" "$T/JKS" klipper > "$T/out"
    ok "one jks entry, the new one" '[ "$(grep -c "^.update_manager jks" "$M")" = 1 ] && grep -q "path: /new" "$M" && ! grep -q "/old" "$M" && grep -q "taken out" "$T/out"'
    ok "the rest of moonraker.conf stays" 'grep -q "# about the next one" "$M" && grep -q "update_manager other" "$M" && grep -q "port: 7125" "$M"'
    python3 "$T/JKS/tools/jks_update_entry.py" "$M" "$T/JKS" klipper > "$T/out"
    ok "again: nothing to do" 'grep -q "already has" "$T/out" && [ "$(ls "$T/m" | grep -c backup)" = 1 ]'
    sed -i '/managed_services/d' "$M"
    python3 "$T/JKS/tools/jks_update_entry.py" "$M" "$T/JKS" klipper > "$T/out"
    ok "a second change keeps the first backup" 'cmp -s "$T/first" "$M.jks-backup" && [ "$(ls "$T/m" | grep -c backup)" = 2 ]'
    printf '[update_manager jks-engine]\ntype: git_repo\nmanaged_services: jks-engine\n' > "$M"
    python3 "$T/JKS/tools/jks_update_entry.py" "$M" "$T/JKS" klipper > "$T/out"
    ok "only the old one: renamed" 'grep -qx "\[update_manager jks\]" "$M" && grep -qx "managed_services: klipper" "$M"'
fi

# the disk is full halfway: what was half written may not count as "already there" the next time
fake full /usr/data/printer_data
rm -f "$T/JKS/engine/jks_engine.cfg"
for n in 0 1 2 4 8 16; do
    (trap '' XFSZ; ulimit -f $n; JKS_SYSROOT="$R" $SH "$I" > "$T/out" 2>&1)
done
rm -rf "$D/config/jks_user" "$T/JKS/engine/jks_engine.cfg"
(trap '' XFSZ; ulimit -f 1; JKS_SYSROOT="$R" $SH "$I" > "$T/out" 2>&1); RC=$?
ok "a full disk is noticed" '[ $RC != 0 ]'
run
ok "after a full disk: installs" '[ $RC = 0 ]'
ok "after a full disk: jks_user is whole" '[ "$(cat "$D/config/jks_user/jks_user_materials.cfg")" = "$(cat "$REPO/jks_user/jks_user_materials.cfg")" ] && grep -q "/usr/data/printer_data/config/jks_user/jks_variables.cfg" "$D/config/jks_user/jks_user_config.cfg" && [ ! -e "$D/config/.jks_user.new" ]'
ok "after a full disk: Engine settings are whole" 'grep -q "^host: localhost" "$T/JKS/engine/jks_engine.cfg"'
: > "$T/JKS/engine/jks_engine.cfg"; run
ok "empty Engine settings are made again" 'grep -q "^port: 7125" "$T/JKS/engine/jks_engine.cfg"'

R="$T/empty"; mkdir "$R"; run
ok "no config folder: stops" '[ $RC = 1 ] && grep -q "no Klipper config folder" "$T/out"'
run --bogus
ok "unknown option: stops" '[ $RC = 2 ]'
echo "$BAD problem(s). $N root installer checks ran."
[ "$BAD" = 0 ]
