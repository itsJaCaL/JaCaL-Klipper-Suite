#!/usr/bin/env python3
"""Puts every sample config of Klipper through jks_make_cfg.py.   python3 tools/check_make_cfg.py /path/to/klipper"""
import builtins
import configparser
import glob
import io
import os
import random
import shutil
import sys
import tempfile
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jks_make_cfg as mk

BAD, N = [], [0]


def ok(what, cond, more=''):
    N[0] += 1
    if not cond:
        BAD.append(what)
        print('ERROR: %s %s' % (what, more))


def read(text):
    """The way Klipper reads it: comments off, the last one of two counts."""
    lines = []
    for line in text.split('\n'):
        at = line.find('#')
        lines.append(line[:at] if at >= 0 else line)
    c = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(';', '#'))
    c.optionxform = str.lower
    c.read_string('\n'.join(lines))
    return {s: dict(c.items(s)) for s in c.sections()}


def run(fn, answers):
    """answers: a list, or a function that gets the question."""
    left = list(answers) if isinstance(answers, (list, tuple)) else None

    def reply(q=''):
        if left is None:
            return answers(q)
        if not left:
            raise EOFError
        return left.pop(0)
    real, builtins.input = builtins.input, reply
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            r = fn()
    finally:
        builtins.input = real
    return r, buf.getvalue()


def main():
    if len(sys.argv) < 2:
        sys.exit('say where Klipper is: python3 tools/check_make_cfg.py /path/to/klipper')
    folder = os.path.join(sys.argv[1], 'config')
    files = [f for k in ('printer', 'generic', 'kit') for f in sorted(glob.glob(os.path.join(folder, k + '-*.cfg')))]
    rnd = random.Random(1)
    skipped = 0
    for f in files:
        name = os.path.basename(f)
        text = open(f, encoding='utf-8').read()
        old = read(text)
        mk.serials = lambda: []
        try:
            (new, todo), _ = run(lambda: mk.make(text, name, have_jks=True), lambda q: '')
        except mk.Stop:
            skipped += 1
            ok(name + ': left out for a reason', not {'printer', 'mcu', 'extruder'} <= set(old))
            continue
        got = read(new)
        # Enter everywhere: nothing of the sample changes but the serial line
        for s, opts in old.items():
            for k, v in opts.items():
                if (s, k) != ('mcu', 'serial'):
                    ok('%s: [%s] %s stays' % (name, s, k), got.get(s, {}).get(k) == v, got.get(s, {}).get(k))
        extra = set(got) - set(old)
        ok(name + ': no section twice', all(new.count('\n[%s]' % s) <= max(1, ('\n' + text).count('\n[%s]' % s)) for s in got))
        ok(name + ': only the known sections are added', extra <= {'include jks/jks_loader.cfg', 'virtual_sdcard', 'pause_resume', 'display_status', 'exclude_object', 'respond', 'force_move'}, extra)
        ok(name + ': says it is not checked', 'NOT CHECKED YET' in new and todo)
        # any answers: still a config Klipper can read, and every pin is one of the sample's
        pins = {w for line in text.split('\n') for w in line.replace('#', ' ').replace(',', ' ').replace('=', ' ').split()}
        for _ in range(3):
            mk.serials = lambda: ['/dev/serial/by-id/usb-a', '/dev/serial/by-id/usb-b']
            (new, todo), _ = run(lambda: mk.make(text, name), lambda q: rnd.choice(['', '1', '2', '3', '220', '0.6', 'y', '300']))
            got = read(new)
            for s in got:
                for k, v in got[s].items():
                    if k.endswith('_pin') or k == 'pin':
                        ok('%s: pin [%s] %s is from the sample' % (name, s, k), v in text)
            for a in 'xyz':
                st = got.get('stepper_' + a, {})
                try:
                    e, top = float(st['position_endstop']), float(st['position_max'])
                except (KeyError, ValueError):
                    continue
                if got['printer']['kinematics'] in ('cartesian', 'corexy') and float(old['stepper_' + a].get('position_endstop', 0)) <= float(old['stepper_' + a]['position_max']):
                    ok('%s: the %s switch is inside the size' % (name, a), e <= top, '%s %s' % (e, top))
    ok('most samples work', len(files) > 150 and skipped < 25, '%d of %d left out' % (skipped, len(files)))

    # the whole way: search, questions, the file
    t = tempfile.mkdtemp()
    try:
        os.makedirs(t + '/printer_data/config/jks')
        os.makedirs(t + '/printer_data/gcodes')
        open(t + '/printer_data/config/jks/jks_loader.cfg', 'w').close()
        mk.CONFIGS = (t + '/printer_data/config',)
        mk.serials = lambda: ['/dev/serial/by-id/usb-Klipper_1']
        say = ['nothing like this', 'skr mini e3 v3.0', '1', '1', '2', '99999', '120', '120,5', '', '3', '', '0.6']
        code, out = run(lambda: mk.main(['--klipper', sys.argv[1]]), say)
        cfg = t + '/printer_data/config/printer.cfg'
        got = read(open(cfg).read()) if os.path.exists(cfg) else {}
        ok('the whole way', code == 0 and got.get('mcu', {}).get('serial') == '/dev/serial/by-id/usb-Klipper_1' and got['printer']['kinematics'] == 'corexy'
           and (got['stepper_x']['position_max'], got['stepper_y']['position_max'], got['stepper_z']['position_max']) == ('120', '120.5', '250')
           and got['heater_bed']['sensor_type'] == 'EPCOS 100K B57560G104F' and got['extruder']['sensor_type'] == 'ATC Semitec 104NT-4-R025H42G'
           and got['extruder']['nozzle_diameter'] == '0.6' and got['virtual_sdcard']['path'].endswith('/gcodes') and 'include jks/jks_loader.cfg' in got, out[-900:])
        before = open(cfg).read() if os.path.exists(cfg) else ''
        code, out = run(lambda: mk.main(['--klipper', sys.argv[1]]), say)
        ok('a printer.cfg that is there stays', code == 0 and open(cfg).read() == before and os.path.exists(cfg[:-4] + '-jks.cfg') and 'untouched' in out, out[-300:])
        n = len(os.listdir(t + '/printer_data/config'))
        ok('stopping halfway writes nothing', run(lambda: mk.main(['--klipper', sys.argv[1]]), say[:6])[0] == 1 and len(os.listdir(t + '/printer_data/config')) == n)
        ok('a wrong folder', run(lambda: mk.main(['--klipper', t]), [])[0] == 1)
        octo = open(os.path.join(folder, 'generic-bigtreetech-octopus-v1.1.cfg'), encoding='utf-8').read()
        mk.serials = lambda: []
        (new, todo), out = run(lambda: mk.make(octo, 'generic-octopus.cfg'), lambda q: '2' if 'none of these' in q else '')
        tm = [s for s in read(new) if s.startswith('tmc')]
        ok('drivers from the sample are switched on', len({s.split()[0] for s in tm}) == 1 and {'stepper_x', 'stepper_y', 'extruder'} <= {s.split()[1] for s in tm} and any('run_current' in x for x in todo), tm)
    finally:
        shutil.rmtree(t, True)


main()
print('%d problem(s). %d checks of the printer.cfg maker.' % (len(BAD), N[0]))
sys.exit(1 if BAD else 0)
