#!/usr/bin/env python3
"""Makes a first printer.cfg. Run it on the printer's own computer or pad, where Klipper is:

    python3 tools/jks_make_cfg.py                     asks you everything
    python3 tools/jks_make_cfg.py --klipper FOLDER    if it can't find Klipper
    python3 tools/jks_make_cfg.py --out FILE          where to write (default: the config folder)

It starts from the sample Klipper itself ships for your printer or your board, so every pin comes from there and never from
a guess. What you don't know stays as the sample has it. It never writes over a file: when there is a printer.cfg already,
the new one gets another name.
After that, start Klipper and type JKS_FIRST_CHECK in the console: that checks each part before anything homes.

STATUS: every sample goes through it in the tests. No printer has been started with the result yet.
"""
import argparse
import glob
import os
import re
import sys

PLACES = ('~/klipper', '/usr/share/klipper', '/usr/data/klipper', '/mnt/UDISK/klipper', '/home/*/klipper', '/opt/klipper')
CONFIGS = ('~/printer_data/config', '/usr/data/printer_data/config', '/mnt/UDISK/printer_data/config', '/mnt/UDISK/printer_config', '/home/*/printer_data/config')
SENSORS = ['EPCOS 100K B57560G104F', 'ATC Semitec 104GT-2', 'ATC Semitec 104NT-4-R025H42G', 'Generic 3950', 'Honeywell 100K 135-104LAG-J01',
           'NTC 100K MGB18-104F39050L32', 'SliceEngineering 450', 'PT1000']
DRIVERS = ('tmc2130', 'tmc2208', 'tmc2209', 'tmc2225', 'tmc2226', 'tmc2240', 'tmc2660', 'tmc5160')
HEAD = re.compile(r'^\[([^\]]+)\]')


def say(msg=''):
    print(('JKS: ' + msg) if msg else '')


def ask(q):
    return input('JKS: ' + q + ' ').strip()


class Stop(Exception):
    pass


# ---------------------------------------------------------------- reading and changing a config, line by line
def sections(lines):
    """{name: (first line, one past the last line)}"""
    out, name, start = {}, None, 0
    for i, line in enumerate(lines + ['[end]']):
        m = HEAD.match(line)
        if m:
            if name is not None:
                out.setdefault(name, (start, i))
            name, start = m.group(1).strip(), i
    return out


def get(lines, sec, key):
    a, b = sections(lines).get(sec, (0, 0))
    for line in lines[a + 1:b]:
        m = re.match(r'^%s\s*[:=]\s*(.*)$' % re.escape(key), line)
        if m:
            return re.split(r'\s[#;]', m.group(1))[0].strip()
    return None


def put(lines, sec, key, value):
    a, b = sections(lines)[sec]
    for i in range(a + 1, b):
        if re.match(r'^%s\s*[:=]' % re.escape(key), lines[i]):
            lines[i] = '%s: %s' % (key, value)
            return
    lines.insert(a + 1, '%s: %s' % (key, value))


def sleeping(lines):
    """Sections that are there but switched off: {name: (first, one past the last)}. Only whole ones, without '...'."""
    out, i = {}, 0
    while i < len(lines):
        m = re.match(r'^#\[([^\]]+)\]', lines[i])
        if m:
            j = i + 1
            while j < len(lines) and re.match(r'^#\w+\s*[:=]', lines[j]):
                j += 1
            if j > i + 1 and not (j < len(lines) and re.match(r'^#\s*\.\.\.', lines[j])):
                out.setdefault(m.group(1).strip(), (i, j))
            i = j
        else:
            i += 1
    return out


def wake(lines, name):
    a, b = sleeping(lines)[name]
    for i in range(a, b):
        lines[i] = lines[i][1:]


# ---------------------------------------------------------------- questions
def pick(title, items, none=''):
    say(title)
    for i, k in enumerate(items, 1):
        say('  %d. %s' % (i, k))
    while True:
        a = ask('Number%s:' % (none and ', or Enter: ' + none))
        if not a and none:
            return None
        if a.isdigit() and 1 <= int(a) <= len(items):
            return items[int(a) - 1]
        say('a number from 1 to %d, please.' % len(items))


def number(q, now, low, high):
    while True:
        a = ask('%s [%s]' % (q, now)).lower().replace(',', '.').replace('mm', '').strip()
        if not a:
            return None
        try:
            v = float(a)
        except ValueError:
            v = -1
        if low <= v <= high:
            return ('%g' % v)
        say('a number from %g to %g, or Enter to keep %s.' % (low, high, now))


def plain(path):
    return re.sub(r'^(printer|generic|kit)-|\.cfg$', '', os.path.basename(path))


def find_sample(folder):
    files = sorted(glob.glob(os.path.join(folder, 'printer-*.cfg')) + glob.glob(os.path.join(folder, 'generic-*.cfg')) + glob.glob(os.path.join(folder, 'kit-*.cfg')))
    if not files:
        raise Stop('no samples in %s. Is this the Klipper folder?' % folder)
    say('Type a part of the name of your printer (like: ender3 v2). Self-built or another board in it? Then the name of the BOARD (like: skr mini).')
    while True:
        words = [w for w in re.split(r'[^a-z0-9.]+', ask('Printer or board:').lower()) if w]
        if not words:
            continue
        found = [f for f in files if all(w in re.sub(r'[^a-z0-9.]', '', plain(f).lower()) for w in words)]
        if not found:
            say('nothing with that name. Try less of it, or the name printed on the board.')
        elif len(found) > 25:
            say('%d of them, please type a bit more.' % len(found))
        else:
            names = {'%s%s' % (plain(f), '  (board)' if os.path.basename(f).startswith('generic') else ''): f for f in found}
            got = pick('Which one? The year or board has to be right too: another board has other pins.', list(names), 'search again')
            if got:
                return names[got]


def serials():
    return sorted(glob.glob('/dev/serial/by-id/*'))


def make(text, name, have_jks=False, gcodes='~/printer_data/gcodes'):
    """The new printer.cfg as text, and what is left to look at."""
    lines = text.replace('\r\n', '\n').rstrip('\n').split('\n')
    todo = []
    secs = sections(lines)
    if not {'printer', 'mcu', 'extruder'} <= set(secs):
        raise Stop('that sample is not a whole printer. Pick another one.')
    board = name.startswith('generic')

    # how to talk to the board
    if get(lines, 'mcu', 'serial'):
        found = serials()
        got = None
        if found:
            got = pick("Which one is the printer's board? Not sure: unplug it, look what goes away.", found, 'not here')
        if got:
            put(lines, 'mcu', 'serial', got)
        elif '/by-id/' in get(lines, 'mcu', 'serial') or 'usb' in get(lines, 'mcu', 'serial').lower():
            put(lines, 'mcu', 'serial', '/dev/serial/by-id/CHANGE-ME')
            todo.append('serial in [mcu]: plug the board in (with Klipper on it), run  ls /dev/serial/by-id/*  and put what it shows there')
        else:
            todo.append('serial in [mcu] is what the sample has (%s). Not right? Run  ls /dev/serial/by-id/*' % get(lines, 'mcu', 'serial'))
    else:
        todo.append('[mcu] has no serial line in this sample: read what the sample says about it')

    kin = get(lines, 'printer', 'kinematics')
    if board:
        kinds = ['cartesian', 'corexy']
        if kin in kinds:
            say()
            got = pick('How does it move? Cartesian: one motor for X, one for Y (the bed often moves). CoreXY: two long belts, both motors drive both.', kinds, kin)
            if got:
                put(lines, 'printer', 'kinematics', got)
                kin = got
        # drivers that are in the sample, but switched off
        off = sleeping(lines)
        kinds = sorted({k.split()[0] for k in off if k.split()[0] in DRIVERS and k.split()[-1] in secs})
        if kinds:
            say()
            got = pick('Which stepper drivers are on the board? Read it from the chip or the plug-in part.', kinds, 'none of these, or not sure')
            if got:
                for k in [k for k in off if k.split()[0] == got and k.split()[-1] in secs]:
                    wake(lines, k)
                    r = get(lines, k, 'run_current')
                    todo.append('run_current in [%s] is %s from the sample. Compare it with your motor: not more than 70%% of what it can take' % (k, r))
            else:
                todo.append('no driver section is switched on. For TMC drivers with a wire to the board you need one for each motor, see the sample')

    if kin in ('cartesian', 'corexy'):
        say()
        say('How far can the nozzle go? Measure it, or read the size of the printer. Too big makes it hit the end.')
        for a in 'xyz':
            sec = 'stepper_' + a
            now = get(lines, sec, 'position_max') if sec in sections(lines) else None
            if now:
                v = number('%s size in mm' % a.upper(), now, 50, 1000)
                if v:
                    e = get(lines, sec, 'position_endstop')
                    put(lines, sec, 'position_max', v)
                    if e and re.match(r'^-?[\d.]+$', e) and float(e) > float(v) / 2 and float(e) >= float(now) - 5:
                        put(lines, sec, 'position_endstop', v)          # a switch at the far end moves with the size
                    elif e and re.match(r'^-?[\d.]+$', e) and float(e) > float(v):
                        put(lines, sec, 'position_endstop', v)

    say()
    for sec, what in (('extruder', 'nozzle'), ('heater_bed', 'bed')):
        now = get(lines, sec, 'sensor_type') if sec in sections(lines) else None
        if now:
            got = pick('Which temperature sensor is in the %s? A wrong one reads wrong, so only change it when you know it.' % what, SENSORS, 'keep ' + now)
            if got:
                put(lines, sec, 'sensor_type', got)
            else:
                todo.append('the %s sensor is %s from the sample: check that JKS_FIRST_CHECK reads room temperature' % (what, now))
    now = get(lines, 'extruder', 'max_temp')
    if now and re.match(r'^[\d.]+$', now) and float(now) > 250 and ask('Is there a white PTFE tube going all the way down into the hotend? [y/N]').lower() in ('y', 'yes'):
        put(lines, 'extruder', 'max_temp', '250')
        todo.append('max_temp of the nozzle is 250: a PTFE tube gives off bad fumes above about 245')
    now = get(lines, 'extruder', 'nozzle_diameter')
    v = number('Nozzle size in mm', now or '0.4', 0.1, 2)
    if v:
        put(lines, 'extruder', 'nozzle_diameter', v)

    have = sections(lines)
    if not any(k in have for k in ('probe', 'bltouch')):
        todo.append('no probe is set up. If you have one, add it by hand, see [bltouch] or [probe] in Klipper\'s Config Reference: its pins depend on where you plugged it in')
    more = []
    for sec, body in (('virtual_sdcard', 'path: ' + gcodes), ('pause_resume', ''), ('display_status', ''), ('exclude_object', ''), ('respond', ''),
                      ('force_move', 'enable_force_move: True')):
        if sec not in have:
            more += ['', '[%s]' % sec] + ([body] if body else [])
    head = ['# Made by JKS from the Klipper sample %s.' % name,
            '# NOT CHECKED YET: start Klipper, type JKS_FIRST_CHECK in the console, and stay next to the printer.', '#', '# Still to look at:']
    head += ['#  - ' + t for t in todo] + ['']
    if have_jks and not any(k.startswith('include jks/') for k in have):
        head += ['[include jks/jks_loader.cfg]', '']
    return '\n'.join(head + lines + ['', '# ---- added by JKS: what a web page and the first check need ----'] + more) + '\n', todo


def first_dir(places, inside=''):
    for p in places:
        for d in sorted(glob.glob(os.path.expanduser(p))):
            if os.path.isdir(os.path.join(d, inside)):
                return d
    return ''


def go(a):
    klipper = a.klipper or first_dir(PLACES, 'config')
    if not klipper:
        raise Stop('Klipper is not here. Say where it is with --klipper FOLDER')
    folder = os.path.join(os.path.expanduser(klipper), 'config')
    conf = os.path.dirname(os.path.abspath(a.out)) if a.out else first_dir(CONFIGS)
    if not conf:
        raise Stop('no config folder found. Say where the file goes with --out FILE')
    sample = find_sample(folder)
    with open(sample, encoding='utf-8', errors='replace') as f:
        text = f.read()
    note = [x.lstrip('# ') for x in re.split(r'\n\s*(?!#)', text)[0].split('\n') if x.startswith('#')] if text.startswith('#') else []
    if note:
        say('Klipper says about it: %s' % ' '.join(note)[:700])
        say()
    gcodes = os.path.join(os.path.dirname(conf), 'gcodes')
    new, todo = make(text, os.path.basename(sample), have_jks=os.path.exists(os.path.join(conf, 'jks', 'jks_loader.cfg')),
                     gcodes=gcodes if os.path.isdir(gcodes) else '~/printer_data/gcodes')
    path = os.path.abspath(a.out) if a.out else os.path.join(conf, 'printer.cfg')
    n = 0
    while True:
        there = path if not n else re.sub(r'(\.cfg)?$', '-jks%s.cfg' % (n if n > 1 else ''), path, count=1)
        try:
            with open(there, 'x', encoding='utf-8', newline='\n') as f:
                f.write(new)
            break
        except FileExistsError:
            n += 1
    say()
    say('made %s' % there)
    if n:
        say('You had a file with that name already, and it is untouched. To use the new one, rename them yourself.')
    say('Still to look at (also at the top of the file):')
    for t in todo:
        say('  - ' + t)
    say('Then start Klipper and type JKS_FIRST_CHECK in the console. Hand on the power switch until that is done.')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--klipper', default='')
    ap.add_argument('--out', default='')
    try:
        return go(ap.parse_args(argv))
    except Stop as e:
        say('STOPPED - %s' % e)
    except OSError as e:
        say('STOPPED - %s' % e)
    except (KeyboardInterrupt, EOFError):
        print()
        say('STOPPED - you ended it. Nothing was written.')
    return 1


if __name__ == '__main__':
    sys.exit(main())
