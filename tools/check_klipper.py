#!/usr/bin/env python3
"""Runs JKS inside the real Klipper, on a computer without a printer. Klipper itself reads the config, renders the
macros, plans the moves and complains when something is not right, so this finds what the made-up printer of
check_jks.py can't know.

    python3 tools/check_klipper.py /path/to/klipper [part of a printer's name]

Linux only. Needs a copy of Klipper (never the one that runs a printer), gcc, make, and Klipper's own Python packages
(cffi, greenlet, jinja2). Nothing in the Klipper folder is changed. Made up are only the
temperatures, which are always right at once, a bed that is almost flat, and the clock, which runs faster.
"""
import argparse
import collections
import json
import os
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO + '/engine')
import jks_engine  # noqa: E402

SPEED = 20.0
WRAP = '''import sys, os, resource
resource.setrlimit(resource.RLIMIT_AS, (1500 << 20, 1500 << 20))
sys.path.insert(0, os.path.join(sys.argv.pop(1), 'klippy'))
import klippy, reactor, serialhdl, chelper, toolhead
import math
from extras import heaters, homing
SPEED = %r
def init(self, *a, _was=reactor.SelectReactor.__init__):
    _was(self, *a)
    real = self.monotonic; t0 = real()
    self.monotonic = lambda: t0 + (real() - t0) * SPEED
def activity(self, timeout, _was=reactor.PollReactor._check_fd_activity):
    return _was(self, timeout / SPEED)
reactor.SelectReactor.__init__ = init
reactor.PollReactor._check_fd_activity = activity
def clock_est(self, freq, conv_time, *a, _was=serialhdl.SerialReader.set_clock_est):
    # the part that sends to the board has its own clock, which runs at the normal speed
    _was(self, freq, chelper.get_ffi()[1].get_monotonic(), *a)
serialhdl.SerialReader.set_clock_est = clock_est
def temp(self, *a):
    t = self.target_temp or 25.
    self.smoothed_temp = self.last_temp = t
    self.can_extrude = t >= self.min_extrude_temp
    return t, self.target_temp
status = heaters.Heater.get_status
def get_status(self, *a):
    temp(self); return status(self, *a)
def set_temp(self, d, _was=heaters.Heater.set_temp):
    _was(self, d); temp(self)
def wait(self, *a, _was=toolhead.ToolHeadCommandHelper.cmd_M400):
    # nothing really moves, so without this a print is over before anyone can press a button
    _was(self, *a); r = self.printer.get_reactor(); r.pause(r.monotonic() + 2.)
toolhead.ToolHeadCommandHelper.cmd_M400 = wait
heaters.Heater.get_temp, heaters.Heater.get_status, heaters.Heater.set_temp = temp, get_status, set_temp
probing = homing.PrinterHoming.probing_move
def probing_move(self, mcu_probe, pos, speed, *a, **k):
    # a bed that is flat to 0.05 mm: without this every probe "touches" at the lowest place the printer can go
    return probing(self, mcu_probe, [pos[0], pos[1], 1.5 + 0.05 * math.sin(pos[0] / 40.) * math.cos(pos[1] / 50.)] + list(pos[3:]), speed, *a, **k)
homing.PrinterHoming.probing_move = probing_move
klippy.main()
''' % SPEED


def stepper(name, n, **more):
    c = {'step_pin': 'gpiochip0/gpio%d' % n, 'dir_pin': 'gpiochip0/gpio%d' % (n + 1), 'enable_pin': '!gpiochip0/gpio%d' % (n + 2),
         'microsteps': 16, 'rotation_distance': 40}
    c.update(more)
    return {name: c}


def printer(kin='corexy', size=(300, 300, 300), probe=None, **more):
    """A printer.cfg as {section: {option: value}}."""
    s = collections.OrderedDict()
    s['mcu'] = {'serial': '/dev/null'}
    s['printer'] = {'kinematics': kin, 'max_velocity': 300, 'max_accel': 5000}
    if kin == 'delta':
        s['printer'].update({'max_z_velocity': 100, 'delta_radius': 140})
        for i, q in enumerate('abc'):
            s.update(stepper('stepper_' + q, i * 4, endstop_pin='^gpiochip0/gpio%d' % (i * 4 + 3), homing_speed=50, position_endstop=300,
                             **({'arm_length': 330} if q == 'a' else {})))
    else:
        for i, q in enumerate('xyz'):
            s.update(stepper('stepper_' + q, i * 4, endstop_pin='^gpiochip0/gpio%d' % (i * 4 + 3), position_endstop=0, position_max=size[i],
                             homing_speed=20 if q == 'z' else 50))
        s['stepper_z'].update({'rotation_distance': 8, 'position_min': -3})
        if probe:
            s['stepper_z']['endstop_pin'] = 'probe:z_virtual_endstop'
            del s['stepper_z']['position_endstop']
    s.update(stepper('extruder', 16, nozzle_diameter=0.4, filament_diameter=1.75, heater_pin='gpiochip0/gpio20', sensor_type='EPCOS 100K B57560G104F',
                     sensor_pin='analog0', control='pid', pid_Kp=22, pid_Ki=1, pid_Kd=114, min_temp=0, max_temp=300, rotation_distance=7.7,
                     max_extrude_only_distance=150, max_extrude_cross_section=5))
    s['heater_bed'] = {'heater_pin': 'gpiochip0/gpio21', 'sensor_type': 'EPCOS 100K B57560G104F', 'sensor_pin': 'analog1', 'control': 'watermark',
                       'min_temp': 0, 'max_temp': 120}
    s['fan'] = {'pin': 'gpiochip0/gpio22'}
    s['virtual_sdcard'] = {'path': '%GCODES%'}
    s['pause_resume'], s['respond'], s['display_status'], s['exclude_object'] = {}, {}, {}, {}
    s['save_variables'] = {'filename': '%CONF%/variables.cfg'}
    if probe == 'bltouch':
        s['bltouch'] = {'sensor_pin': '^gpiochip0/gpio23', 'control_pin': 'gpiochip0/gpio24', 'x_offset': -20, 'y_offset': 10, 'z_offset': 1.5}
    elif probe:
        s['probe'] = {'pin': '^gpiochip0/gpio23', 'x_offset': 0, 'y_offset': 25, 'z_offset': 1.5}
    if probe:
        s['safe_z_home'] = {'home_xy_position': '%d, %d' % (size[0] / 2, size[1] / 2), 'z_hop': 5}
        s['bed_mesh'] = {'mesh_min': '30, 40', 'mesh_max': '%d, %d' % (size[0] - 40, size[1] - 40), 'probe_count': '5, 5', 'speed': 150}
    for k, v in more.items():
        k = k.replace('__', ' ')
        if v is None:
            s.pop(k, None)
        else:
            s.setdefault(k, {}).update(v)
    return s


ALIASES = ('print', 'toolhead', 'slicer', 'scaling')
PRINTERS = collections.OrderedDict((
    ('plain cartesian', (printer('cartesian', (220, 220, 250)), ())),
    ('plain with aliases', (printer('cartesian', (220, 220, 250), idle_timeout={'timeout': 600}), ALIASES)),
    ('corexy with everything', (printer('corexy', (350, 350, 340), 'probe', input_shaper={'shaper_freq_x': 50, 'shaper_freq_y': 40}, firmware_retraction={'retract_length': 0.5},
                                        gcode_arcs={}, skew_correction={}, force_move={'enable_force_move': 'True'},
                                        quad_gantry_level=None, screws_tilt_adjust={'screw1': '30,30', 'screw2': '300,30', 'screw3': '300,300', 'screw_thread': 'CW-M4'},
                                        filament_switch_sensor__runout={'switch_pin': '^gpiochip0/gpio25', 'pause_on_runout': 'False', 'runout_gcode': '\n  _JKS_RUNOUT'},
                                        heater_generic__chamber={'heater_pin': 'gpiochip0/gpio26', 'sensor_type': 'EPCOS 100K B57560G104F', 'sensor_pin': 'analog2',
                                                                 'control': 'watermark', 'min_temp': 0, 'max_temp': 70, 'gcode_id': 'C'}), ALIASES)),
    ('bltouch bed slinger', (printer('cartesian', (235, 235, 270), 'bltouch', axis_twist_compensation={'calibrate_start_x': 20, 'calibrate_end_x': 200, 'calibrate_y': 110}), ALIASES)),
    ('delta', (printer('delta'), ALIASES)),
    ('nothing extra', (printer('cartesian', (220, 220, 250), pause_resume=None, exclude_object=None, save_variables=None, respond=None, display_status=None), ())),
))


class Restarted(Exception):
    pass


class Klipper:
    """One running Klipper, spoken to the way Moonraker does."""
    back, restarts = False, 0

    def __init__(self, where, dictionary, sections, aliases=(), user='', jks=REPO + '/jks'):
        self.dir = tempfile.mkdtemp(prefix='jksk')
        self.sent = collections.deque(maxlen=8)
        self.gcodes, self.out, self.num, self.buf, self.answers = self.dir + '/gcodes', [], 0, b'', {}
        shutil.copytree(jks, self.dir + '/jks')
        shutil.copytree(REPO + '/jks_user', self.dir + '/jks_user')
        shutil.copytree(REPO + '/test_files', self.gcodes + '/JKS_tests')
        with open(self.dir + '/printer.cfg', 'w') as f:
            f.write('[include jks/jks_loader.cfg]\n' + ''.join('[include jks/aliases/%s_aliases.cfg]\n' % a for a in aliases))
            for k, v in sections.items():
                f.write('[%s]\n%s' % (k, ''.join('%s: %s\n' % (a, str(b).replace('%CONF%', self.dir).replace('%GCODES%', self.gcodes)) for a, b in v.items())))
            f.write(user)
        with open(self.dir + '/wrap.py', 'w') as f:
            f.write(WRAP)
        self.log = open(self.dir + '/out.txt', 'w')
        self.proc = subprocess.Popen([sys.executable, self.dir + '/wrap.py', where, self.dir + '/printer.cfg', '-o', '/dev/null', '-d', dictionary, '-a', self.dir + '/sock',
                                      '-I', self.dir + '/tty', '-l', self.dir + '/klippy.log'], stdout=self.log, stderr=self.log, cwd=self.dir)
        self.connect()

    def connect(self):
        t = time.time()
        while True:
            try:
                self.s = socket.socket(socket.AF_UNIX)
                self.s.connect(self.dir + '/sock')
                break
            except OSError:
                self.s.close()
                if time.time() - t > 15 or self.proc.poll() is not None:
                    raise RuntimeError('Klipper did not start: ' + self.tail())
                time.sleep(0.05)
        self.s.settimeout(0.05)
        self.tty = os.open(self.dir + '/tty', os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)
        while True:
            info = self.ask('info', {})['result']
            if info['state'] != 'startup' or time.time() - t > 30:
                break
            time.sleep(0.05)
        if info['state'] != 'ready':
            raise RuntimeError(info['state_message'])
        self.ask('gcode/subscribe_output', {'response_template': {'key': 'out'}})

    def tail(self, much=1500):
        with open(self.dir + '/out.txt') as f, open(self.dir + '/klippy.log') as g:
            return (f.read() + g.read())[-much:]

    def pump(self):
        try:
            while os.read(self.tty, 65536):         # what Klipper also writes to its old serial line: it must not fill up
                pass
        except OSError:
            pass
        try:
            data = self.s.recv(65536)
        except socket.timeout:
            return
        except ConnectionError:
            data = b''
        if not data and self.proc.poll() is None and not self.back:
            # RESTART and SAVE_CONFIG: Klipper reads its config again, and must come back
            self.s.close()
            os.close(self.tty)
            self.back, t = True, time.time()
            while True:
                self.buf = b''
                try:
                    self.connect()
                    break
                except RuntimeError as e:       # still the old one, which is closing
                    if 'Klipper stopped' not in str(e) or self.proc.poll() is not None or time.time() - t > 15:
                        raise
                    time.sleep(0.1)
            self.back, self.restarts = False, self.restarts + 1
            raise Restarted
        if not data:
            raise RuntimeError('Klipper stopped: ' + self.tail())
        *msgs, self.buf = (self.buf + data).split(b'\x03')
        for m in msgs:
            m = json.loads(m)
            if m.get('key') == 'out':
                self.out.append(m['params']['response'])
            elif 'id' in m:
                self.answers[m['id']] = m

    def ask(self, method, params, secs=60):
        self.num += 1
        n = self.num
        try:
            self.s.sendall(json.dumps({'id': n, 'method': method, 'params': params}).encode() + b'\x03')
        except ConnectionError:
            pass                # it is restarting: the next pump() sees that
        t = time.time()
        while n not in self.answers:
            self.pump()
            if time.time() - t > secs:
                raise RuntimeError('no answer to %s %s' % (method, params))
        return self.answers.pop(n)

    def run(self, line, secs=60):
        """The error of a G-code line, or ''."""
        self.sent.append(line)
        try:
            r = self.ask('gcode/script', {'script': line}, secs)
        except Restarted:
            return ''
        return r.get('error', {}).get('message', '')

    def get(self, *names):
        r = self.ask('objects/query', {'objects': {n: None for n in names}})['result']['status']
        return r[names[0]] if len(names) == 1 else [r[n] for n in names]

    def until(self, what, secs=20):
        t = time.time()
        while time.time() - t < secs:
            try:
                if what():
                    return True
                for _ in range(2):
                    self.pump()
            except Restarted:
                pass
        return False

    def stop(self):
        self.proc.kill()
        self.proc.wait()
        self.s.close()
        os.close(self.tty)
        self.log.close()
        shutil.rmtree(self.dir, True)


def prepare(source, tmp):
    """A copy to work with, and Klipper's list of what a board can do: made by building the firmware for this computer."""
    where = tmp + '/klipper'
    shutil.copytree(source, where, ignore=shutil.ignore_patterns('.git', 'docs', 'test', 'out', '__pycache__', '*.o', 'c_helper.so', '.config*'))
    with open(where + '/.config', 'w') as f:
        f.write('CONFIG_MACH_LINUX=y\n')
    for goal in ('olddefconfig', '-j4'):
        r = subprocess.run(['make', '-C', where, goal], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode:
            sys.exit('could not build the board part of Klipper:\n' + r.stdout.decode()[-1500:])
    subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import chelper; chelper.get_ffi()' % (where + '/klippy')], check=True,
                   stdout=subprocess.DEVNULL)
    return where, where + '/out/klipper.dict'


def buttons(k):
    """The commands behind the buttons of the popup that is on the screen now."""
    at = max([i for i, m in enumerate(k.out) if 'action:prompt_begin' in m] or [-1])
    if at < 0 or any('action:prompt_end' in m for m in k.out[at:]):
        return []
    return [m.split('|')[1] for m in k.out[at:] if re.search(r'action:prompt_(footer_)?button ', m) and '|' in m]


def faults(k):
    return [m for m in k.out if m.startswith('!!')]


def play(k, name, secs=100):
    """Print a file to its end, the way a person would: answer what JKS asks. Returns what went wrong."""
    k.out = []
    e = k.run('SDCARD_PRINT_FILE FILENAME=%s' % name)
    if e:
        return ['does not start: ' + e]
    t, asked, dead = time.time(), 0, 0
    while time.time() - t < secs:
        k.until(lambda: False, 0.15)
        ps, st, sd = k.get('print_stats', 'gcode_macro _JKS_STATE', 'virtual_sdcard')
        if ps['state'] in ('complete', 'error', 'cancelled'):
            break
        if k.get('webhooks')['state'] != 'ready':
            return ['Klipper shut down: ' + k.tail()[-600:]]
        if ps['state'] in ('paused', 'standby') or st['holding']:
            dead += 1
            go = [b for b in buttons(k) if 'CANCEL' not in b and 'CLOSE' not in b and 'abort' not in b.lower()]
            if dead % 4 == 0:
                asked += 1
                k.run(go[0] if go else 'JKS_RESUME')
            if asked > 8:
                return ['stuck: %s, phase %s, stage %s, %s' % (ps['state'], st['phase'], st['stage'], k.out[-3:])]
    bad = faults(k) + (['ended as %s: %s' % (ps['state'], ps['message'])] if ps['state'] != 'complete' else [])
    k.until(lambda: False, 0.5)
    ex = k.get('extruder')
    if ps['state'] == 'complete' and 'JKS_' in name and ex['target']:
        bad.append('nozzle left on at %s' % ex['target'])
    return bad


def size(k):
    """Find my printer size: X and Y go loose for the push, Z keeps holding, and Klipper forgets where X and Y were."""
    s = k.get('configfile')['settings']
    if s['printer']['kinematics'] not in ('cartesian', 'corexy'):
        return []
    many, bad = any(q in s for q in ('z_tilt', 'quad_gantry_level')), []
    force = s.get('force_move', {}).get('enable_force_move')
    bad += [e for e in [k.run('G28')] if e]
    for ax, pt in (('x', 'bed_lo'), ('x', 'far'), ('y', 'bed_hi')):
        k.out = []
        bad += [e for e in [k.run('_JKS_SIZE_POINT AXIS=%s POINT=%s' % (ax, pt))] if e]
        k.until(lambda: False, 0.3)
        on, homed = k.get('stepper_enable')['steppers'], k.get('toolhead')['homed_axes']
        z = [on[q] for q in on if q.startswith('stepper_z')]
        xy = [on[q] for q in on if q.startswith(('stepper_x', 'stepper_y'))]
        if force:
            if not all(z) or any(xy) or homed != 'z':
                bad.append('size %s %s: on %s, homed "%s"' % (ax, pt, on, homed))
        elif many:
            if not all(z) or not all(xy) or homed != 'xyz' or not any('Nothing was switched off' in m for m in k.out):
                bad.append('size %s %s without force_move: on %s, homed "%s"' % (ax, pt, on, homed))
        elif any(z) or any(xy) or homed:
            bad.append('size %s %s, motors off: on %s, homed "%s"' % (ax, pt, on, homed))
        bad += [e for e in [k.run('G28 ' + ax.upper())] if e]        # what JKS Engine does for Measure
    return bad + faults(k)


def first(k):
    """JKS_FIRST_CHECK from the first part to the last. Nobody presses the switches here, so that part says so and is skipped."""
    k.run('G28'), k.run('M84')
    k.out, seen, t = [], [], time.time()
    bad = [e for e in (k.run('JKS_FIRST_CHECK NEW=1'), k.run('_JKS_FC_START')) if e]
    while time.time() - t < 100:
        k.until(lambda: False, 0.15)
        fc = k.get('gcode_macro JKS_FIRST_CHECK')
        if not fc['running']:
            break
        part = fc['steps'][0] if fc['steps'] else ''
        if part and seen[-1:] != [part]:
            seen.append(part)
        go = buttons(k)
        if any('_JKS_FC_BAD' in m or 'Not right yet' in m for m in k.out[-14:]) and '_JKS_FC_DO' in go and '_JKS_FC_GOOD' not in go:
            if part == 'dir:X' and 'force_move' not in k.get('configfile')['config'] and any('enable_force_move: True' in m for m in k.out):
                return bad + faults(k)      # it can't go on without that, and says so
            if not part.startswith(('end', 'probe')):
                return bad + ['%s: %s' % (part, k.out[-6:])]
            go = ['_JKS_FC_GOOD']
        pick = [b for b in go if b.startswith(('_JKS_FC_MOVE', '_JKS_FC_HOME', '_JKS_FC_GOOD')) or b in (
            '_JKS_FC_WAY AXIS=X WAY=right', '_JKS_FC_WAY AXIS=Y WAY=back', '_JKS_FC_WAY AXIS=Z WAY=apart')]
        if pick:
            k.out = []
            e = k.run(pick[0])
            bad += ['%s, %s: %s' % (part, pick[0], e)] if e else []
        if len(bad) > 3:
            break
    if not any('First check: all good' in m for m in k.out) or seen[-1:] not in (['home:Z'], ['buzz:extruder']):
        bad.append('did not get to the end: %s %s' % (seen, k.out[-3:]))
    return bad + faults(k)


def running(k):
    if k.get('webhooks')['state'] != 'ready':
        log = k.tail(60000).split('\n')
        why = [i for i, m in enumerate(log) if re.match(r'\w*(Error|Exception)\b', m) and 'BlockingIO' not in m or 'shutdown: ' in m]
        raise RuntimeError('Klipper shut down after %s: %s' % (list(k.sent), ' / '.join(log[why[0] - 4:why[0] + 1]) if why else k.tail()))


def prints(k, files):
    """Every file prints to its end."""
    return ['%s: %s' % (f, b) for f in files for b in play(k, f)[:2]]


def presses(k, seed, secs):
    """Random buttons and commands, in any order. Klipper itself may not find anything wrong with what JKS then does."""
    r, bad, names, t, n, last = random.Random(seed), [], [], time.time(), 0, []
    for top, _, fs in os.walk(REPO + '/jks'):
        for f in fs:
            with open(os.path.join(top, f), encoding='utf-8') as fh:
                names += [m for m in re.findall(r'^\[gcode_macro (\S+)\]', fh.read(), re.M) if m[0] != '_' and 'aliases' not in top]
    names = sorted(set(names)) + ['G28', 'M104 S210', 'M140 S60', 'JKS', 'JKS_CALIBRATE', 'JKS_SETUP', 'JKS_SETTINGS'] * 6
    while time.time() - t < secs:
        show = buttons(k)
        cmd = r.choice(show) if show and r.random() < 0.8 else r.choice(names)
        k.out, n, last = k.out[-60:], n + 1, last[-5:] + [cmd]
        e = k.run(cmd)
        k.until(lambda: False, 0.03)
        running(k)
        if e and 'pid_calibrate interrupted' not in e:      # (without a real heater there is nothing to tune)
            bad.append('%s after %s: %s' % (cmd, last[:-1], e))
    return bad, n


def interrupted(k):
    """Pause, resume, pause again and cancel a print, then print it once more to the end. And press Cancel and Pause at
    the moment a file ends by itself: Klipper is closing it then, and its own
    CANCEL_PRINT shuts the whole printer down (seen in June 2026). The one from JKS must not."""
    bad = []
    with open(k.gcodes + '/slow.gcode', 'w') as f:
        f.write('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA\nG1 X20 Y20 Z0.3 F6000\n' + 'G1 X25 E0.2 F1200\nG1 X20 E0.2\nM400\n' * 60 + '_JKS_PRINT_END\n')
    with open(k.gcodes + '/short.gcode', 'w') as f:
        f.write('M117 almost done\nM400\n')
    for last in ('JKS_CANCEL_PRINT', None):
        k.out = []
        e = k.run('SDCARD_PRINT_FILE FILENAME=slow.gcode')
        for _ in range(12):
            if k.until(lambda: k.get('gcode_macro _JKS_STATE')['phase'] == 'printing', 1):
                break
            go = [b for b in buttons(k) if 'CANCEL' not in b and 'CLOSE' not in b and 'abort' not in b.lower()]
            e = e or k.run(go[0] if go else 'M105')
        for cmd in ('JKS_PAUSE', 'JKS_RESUME', 'JKS_PAUSE', last or 'JKS_RESUME'):
            at = k.get('print_stats')['state']
            e = e or k.run(cmd)
            k.until(lambda: False, 0.1)
            running(k)
            now = k.get('print_stats')['state']
            if (at, now) not in (('printing', 'paused'), ('paused', 'cancelled' if last and cmd == last else 'printing')):
                bad.append('%s: from %s to %s' % (cmd, at, now))
        if e:
            bad.append(e)
        k.until(lambda: k.get('print_stats')['state'] in ('complete', 'cancelled', 'standby', 'error'), 60)
        ps, h, b = k.get('print_stats', 'extruder', 'heater_bed')
        if ps['state'] != ('cancelled' if last else 'complete') or h['target'] or b['target']:
            bad.append('after %s: %s, nozzle %s, bed %s' % (last or 'the end', ps['state'], h['target'], b['target']))
    for cmd in ('CANCEL_PRINT', 'PAUSE', 'RESUME'):
        k.run('SDCARD_PRINT_FILE FILENAME=short.gcode')
        k.until(lambda: False, 0.02)
        e = k.run('JKS_' + cmd)
        k.until(lambda: False, 0.3)
        running(k)
        if e or k.get('print_stats')['state'] != 'complete' or k.get('pause_resume')['is_paused']:
            bad.append('%s at the very end: %s %s' % (cmd, e, k.get('print_stats')['state']))
    k.run('_JKS_CAL_DO ACTION=z_paper')         # left open, and then a print is started
    bad += prints(k, ['JKS_tests/JKS_flow.gcode'])
    return bad + faults(k)


def saving(k):
    """What JKS saves must still be there, and Klipper must accept its own config, after a restart."""
    was = k.restarts
    if 'save_variables' not in k.get('configfile')['config']:
        return []
    k.run('G28')
    k.run('_JKS_PARK_SET FOR=both POS=front')
    e = k.run('RESTART')
    k.until(lambda: k.restarts > was, 20)
    running(k)
    got = k.get('save_variables')['variables']
    return ([e] if e else []) + ([] if k.restarts > was and got.get('jks_park_pos') == 'front' else ['%s restarts, saved %s' % (k.restarts - was, got)])


def listed(k):
    """A test list after the restart that saves the heater tuning: the leveling follows by itself, saves and restarts
    again, and then the list waits for you. A restart by someone else starts nothing."""
    config = k.get('configfile')['config']
    if 'save_variables' not in config or 'bed_mesh' not in config or k.get('gcode_macro _JKS_HW')['probe'] == 'none':
        return []
    was, bad = k.restarts, []
    run = "{'todo': ['level', 'pa'], 'total': 3, 'now': '', 'last': 'pid', 'resume': 1}"
    k.run('SAVE_VARIABLE VARIABLE=jks_slicer_ok VALUE=True')     # else that question is open, and gets a Next test button
    k.run('SAVE_VARIABLE VARIABLE=jks_cal_list VALUE="%s"' % run)
    k.run('RESTART')
    if not k.until(lambda: k.restarts > was + 1, 60):
        return ['test list: %d restarts instead of 2, list %s' % (k.restarts - was, k.get('save_variables')['variables'].get('jks_cal_list'))]
    if not k.until(lambda: any('Test 3 of 3: Pressure advance' in str(o) for o in k.out), 30):
        bad.append('test list: did not come back after the second restart: %s' % k.out[-3:])
    v = k.get('save_variables')['variables']
    if v['jks_cal_list'].get('todo') != ['pa'] or v['jks_cal_list'].get('resume') or 'level' not in v['jks_cal_done']:
        bad.append('test list: after leveling %s' % v['jks_cal_list'])
    if not k.get('bed_mesh')['profiles']:
        bad.append('test list: no mesh was saved')
    was = k.restarts
    k.run('RESTART')
    k.until(lambda: k.restarts > was, 20)
    k.out = []
    k.until(lambda: False, 17)
    if any('Test 3 of 3' in str(o) for o in k.out) or k.restarts > was + 1:
        bad.append('test list: went on after a restart by someone else')
    e = k.run('_JKS_CAL_LIST_NEXT OK=1')
    k.until(lambda: False, 0.3)
    if e or not any('12. Pressure advance' in str(o) for o in k.out):
        bad.append('test list: the next test does not open: %s' % e)
    return bad


def parks(k):
    """Parking from everywhere, also from the very top (a delta can hardly move sideways there)."""
    bad, top = [], k.get('toolhead')['axis_maximum'][2]
    k.run('G28')
    for z in (top, top - 5, top - 15, top - 28, top - 32, top * 0.6, 5):
        for out in (0, 25, 60, 99):
            for pos in ('back', 'front_left', 'center'):
                if not k.run('G90\nG1 X100 Y100 F9000\nG1 Z%s F3000\nG1 X%s' % (z, 100 + out)) or not k.run('G90\nG1 X0 Y0 F9000\nG1 Z%s F3000\nG1 X%s' % (z, out)):
                    e = k.run('_JKS_PARK POS=%s LIFT=10' % pos)
                    if e:
                        bad.append('park %s from X%s Z%s: %s' % (pos, out, z, e))
        e = k.run('_JKS_PARK POS=back') or k.run('_JKS_CAL_DO ACTION=z_paper') or k.run('ACCEPT')
        if e:
            bad.append('the paper test from the back: ' + e)
    return bad


def sliced(k, tmp, name, material):
    """The slicer's own files, with the settings the Engine takes from this Klipper."""
    st = dict(zip(('configfile', 'toolhead', 'mats'), k.get('configfile', 'toolhead', 'gcode_macro _JKS_MATERIALS')))
    cfg, why = jks_engine.slice_cfg('%s_%s.stl' % (name, material), st['configfile']['settings'], {}, st, st['mats']['db'])
    if not cfg:
        return ['%s: %s' % (name, why)]
    cfg['label'] = 'exclude_object' in st['configfile']['config']
    f = '%s/%s_%d.gcode' % (tmp, name, os.getpid() + id(k))
    r = subprocess.run([sys.executable, REPO + '/engine/jks_slicer.py', '%s/test_files/%s.stl' % (REPO, name), f, json.dumps(cfg)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode:
        return ['slicing %s: %s' % (name, r.stdout.decode()[-300:])]
    shutil.move(f, k.gcodes + '/%s.gcode' % name)
    bad = ['%s: %s' % (name, b) for b in play(k, name + '.gcode', 200)[:2]]
    if name == 'cube_20mm':             # and the same file, changed to another filament
        cfg, why = jks_engine.change_cfg('PETG', None, st, {}, st['mats']['db'], material)
        try:
            jks_engine.jks_convert.convert(k.gcodes + '/%s.gcode' % name, k.gcodes + '/changed.gcode', cfg)
        except jks_engine.jks_convert.Refuse as e:
            return bad + ['%s was not changed: %s' % (name, e)]
        bad += ['%s for PETG: %s' % (name, b) for b in play(k, 'changed.gcode', 200)[:2]]
        try:                            # and with a brim
            jks_engine.jks_brim.brim(k.gcodes + '/changed.gcode', k.gcodes + '/brim.gcode', jks_engine.brim_cfg(6, st))
        except jks_engine.jks_brim.Refuse as e:
            if 'has a brim already' not in str(e):
                bad.append('%s got no brim: %s' % (name, e))
        else:
            bad += ['%s with a brim: %s' % (name, b) for b in play(k, 'brim.gcode', 200)[:2]]
    return bad


def skipped(k, tmp):
    """Two blocks in one STL, and the second one is skipped halfway: Klipper has to leave only that one out."""
    has = 'exclude_object' in k.get('configfile')['config']
    if 'save_variables' in k.get('configfile')['config']:
        for line, want in (('WALLS=4 INFILL=20% LAYER=0.16 BRIM=0 SUPPORTS=0', {'walls': 4, 'infill': 20, 'layer': 0.16, 'brim': 0, 'supports': 0}),
                           ('WALLS=99', None), ('LAYER=auto BRIM=auto SUPPORTS=1 WALLS=auto INFILL=auto', {})):
            e = k.run('JKS_SLICE_NUMBERS ' + line)
            k.until(lambda: False, 0.2)
            got = k.get('save_variables')['variables'].get('jks_slice')
            if e or want is not None and got != want or want is None and got['walls'] != 4:
                return ['JKS_SLICE_NUMBERS %s: %s, saved %r' % (line, e, got)]
    if has:                             # the pause popup, when parts are skipped one by one
        k.run('EXCLUDE_OBJECT_DEFINE RESET=1')
        for n in 'AB':
            k.run('EXCLUDE_OBJECT_DEFINE NAME=part_%s' % n)
        for n, want in (('A', 'Print paused'), ('B', 'Nothing left to print')):
            k.until(lambda: False, 0.1)
            k.out.clear()
            e = k.run('_JKS_EXCLUDE NAME=part_%s' % n)
            k.until(lambda: any('prompt_begin' in q for q in k.out), 3)
            if e or not any('prompt_begin ' + want in q for q in k.out):
                return ['skipping part %s: %s, no popup %r in %r' % (n, e, want, k.out[-6:])]
        k.run('_JKS_PROMPT_CLOSE')
        k.run('EXCLUDE_OBJECT_DEFINE RESET=1')
    tris = []
    for d in (0, 30):
        c = [(d + x, y, z) for z in (0, 3) for x, y in ((0, 0), (12, 0), (12, 12), (0, 12))]
        for a, b, e, f in ((3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
            tris += [(c[a], c[b], c[e]), (c[a], c[e], c[f])]
    stl = '%s/two_%d.stl' % (tmp, os.getpid() + id(k))
    with open(stl, 'wb') as f:
        f.write(b' ' * 80 + struct.pack('<I', len(tris)) + b''.join(struct.pack('<12fH', 0, 0, 0, *[q for p in t for q in p], 0) for t in tris))
    st = dict(zip(('configfile', 'toolhead', 'mats'), k.get('configfile', 'toolhead', 'gcode_macro _JKS_MATERIALS')))
    cfg, why = jks_engine.slice_cfg('two_PLA.stl', st['configfile']['settings'], {}, st, st['mats']['db'])
    if not cfg:
        return ['two blocks: %s' % why]
    cfg['label'] = has
    r = subprocess.run([sys.executable, REPO + '/engine/jks_slicer.py', stl, stl + '.gcode', json.dumps(cfg)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    with open(stl + '.gcode') as f:
        text = f.read()
    if r.returncode or ('EXCLUDE_OBJECT' in text) != has:
        return ['two blocks: labels %s, printer can skip %s, %s' % ('EXCLUDE_OBJECT' in text, has, r.stdout.decode()[-200:])]
    if not has:
        return []
    boxes = {m[0]: [float(q) for q in re.findall(r'-?[\d.]+', m[1])] for m in re.findall(r'EXCLUDE_OBJECT_DEFINE NAME=(\S+) \S+ POLYGON=(\S+)', text)}
    text = re.sub(r'(EXCLUDE_OBJECT_START NAME=\S+)', r'\1\nGET_POSITION', re.sub(r'(EXCLUDE_OBJECT_END NAME=\S+)', r'GET_POSITION\n\1', text))
    text = text.replace('_JKS_LAYER_HOOK LAYER=8\n', '_JKS_LAYER_HOOK LAYER=8\nEXCLUDE_OBJECT NAME=two_PLA_2\n')
    with open(k.gcodes + '/two.gcode', 'w') as f:
        f.write(text)
    bad = play(k, 'two.gcode', 100)[:2]
    at = [[float(q) for q in m] for m in re.findall(r'toolhead: X:(-?[\d.]+) Y:(-?[\d.]+) Z:(-?[\d.]+) E:(-?[\d.]+)', '\n'.join(k.out))]
    seen = collections.Counter()
    names = re.findall(r'EXCLUDE_OBJECT_START NAME=(\S+)', text)
    if len(at) != 2 * len(names):
        return bad + ['two blocks: %d positions for %d stretches' % (len(at), len(names))]
    for i, (n, a, b) in enumerate(zip(names, at[::2], at[1::2])):
        if i // 2 == 7:                 # Klipper still does the first 5 moves after it is asked
            continue
        gone = n.endswith('_2') and i // 2 > 7
        q = boxes[n]
        in_it = q[0] - 1 < b[0] < q[4] + 1 and q[1] - 1 < b[1] < q[5] + 1
        seen[n, gone] += 1
        if gone and (in_it or abs(b[3] - a[3]) > 0.01) or not gone and (not in_it or b[3] - a[3] < 1):
            bad.append('two blocks: %s %s, but the nozzle ended at %s and pushed %.2f mm' % (n, 'was skipped' if gone else 'prints', b[:3], b[3] - a[3]))
    if len(seen) != 3:
        bad.append('two blocks: not all of it was seen: %s' % dict(seen))
    return bad[:3]


def updated(k, seed):
    """An older JKS with things saved in it gets this version. Nothing saved may get lost, and everything still works."""
    if 'save_variables' not in k.get('configfile')['config']:
        return []
    r, bad = random.Random(seed), []
    for cmd in ('G28', '_JKS_SET_MATERIAL MATERIAL=PETG', '_JKS_SET_NOZZLE DIAMETER=0.4 TYPE=hardened_steel STYLE=cht MAX_FLOW=21', '_JKS_PARK_SET FOR=both POS=front',
                'SAVE_VARIABLE VARIABLE=jks_cal_petg_pa VALUE=0.05', 'SAVE_VARIABLE VARIABLE=jks_cal_petg_flow VALUE=0.94', 'SAVE_VARIABLE VARIABLE=jks_cal_petg_retract VALUE=0.8'):
        k.run(cmd)
        k.until(lambda: False, 0.05)
    for _ in range(60):                 # and whatever else a person presses
        k.run(r.choice(buttons(k) or ['JKS', 'JKS_CALIBRATE', 'JKS_SETTINGS', 'JKS_SETUP']))
        k.until(lambda: False, 0.02)
        running(k)
    k.run('JKS_CANCEL_PRINT')
    was, had = k.restarts, dict(k.get('save_variables')['variables'])
    shutil.rmtree(k.dir + '/jks')
    shutil.copytree(REPO + '/jks', k.dir + '/jks')
    k.out = []
    k.run('RESTART')
    if not k.until(lambda: k.restarts > was, 20):
        return ['no restart after the update']
    k.until(lambda: False, 1)
    running(k)
    got = k.get('save_variables')['variables']
    lost = {q: v for q, v in had.items() if got.get(q) != v and q not in ('jks_slicer_asked',)}
    if lost or len(had) < 6:
        bad.append('after the update these are gone or changed: %s (had %d)' % (lost, len(had)))
    more, _ = presses(k, seed, 8)
    k.run('JKS_CANCEL_PRINT')
    k.until(lambda: not k.get('virtual_sdcard')['is_active'], 10)
    return bad + more + prints(k, ['JKS_tests/JKS_flow.gcode'])


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('klipper')
    a.add_argument('only', nargs='?', default='', help="part of a printer's name")
    a.add_argument('--what', default='', help='only this part, like "random" or "slicer"')
    a.add_argument('--update-from', default='', metavar='FOLDER', help='the jks folder of an older version: update it to this one, also half')
    a.add_argument('--secs', type=float, default=25, help='how long to press random buttons, on every printer')
    a.add_argument('--seed', type=int, default=0)
    a.add_argument('--jobs', type=int, default=8, help='how many Klippers at the same time')
    a = a.parse_args()
    if not sys.platform.startswith('linux'):
        sys.exit('This one needs Linux.')
    t, tmp = time.time(), tempfile.mkdtemp(prefix='jksk')
    try:
        where, board = prepare(a.klipper, tmp)
        files = ['JKS_tests/' + f for f in sorted(os.listdir(REPO + '/test_files')) if f.endswith('.gcode')]
        jobs, done = [], collections.Counter()
        for i, n in [q for q in enumerate(PRINTERS) if a.only in q[1]]:
            for q in range(3):
                jobs.append((n, 'test prints', lambda k, q=q: done.update(prints=len(files[q::3])) or prints(k, files[q::3])))
            jobs.append((n, 'pause and cancel', lambda k: interrupted(k) if 'pause_resume' in k.get('configfile')['config'] else []))
            jobs.append((n, 'parking and restart', lambda k: parks(k) + saving(k)))
            jobs.append((n, 'slicer', lambda k: done.update(sliced=2) or sliced(k, tmp, 'cube_20mm', 'PLA') + sliced(k, tmp, 'scraper', 'PETG')))
            jobs.append((n, 'slicer, skip a part', lambda k: done.update(sliced=1) or skipped(k, tmp)))
            jobs.append((n, 'slicer, Benchy', lambda k: done.update(sliced=1) or sliced(k, tmp, '3DBenchy_nosupport', 'PLA')))

            jobs.append((n, 'first check', first))
            jobs.append((n, 'test list', listed))
            jobs.append((n, 'find size', size))
            jobs.append((n, 'find size, force_move', size))

            def press(k, seed=a.seed * 100 + i):
                bad, m = presses(k, seed, a.secs)
                done.update(presses=m)
                return bad
            jobs.append((n, 'random buttons', press))

        jobs = [j for j in jobs if a.what in j[1]]

        if a.update_from:
            old, new = a.update_from, REPO + '/jks'
            jobs = [(n, 'update', lambda k, i=i, q=q: updated(k, i * 10 + q)) for i, n in enumerate(PRINTERS) if a.only in n for q in range(2)]
            names = sorted({os.path.relpath(os.path.join(at, f), top) for top in (old, new) for at, _, fs in os.walk(top) for f in fs})
            names = [f for f in names if not all(map(os.path.isfile, (old + '/' + f, new + '/' + f))) or open(old + '/' + f, 'rb').read() != open(new + '/' + f, 'rb').read()]
            for i in range(1, len(names)):          # the power went off after the first i files
                half = '%s/half%d' % (tmp, i)
                shutil.copytree(old, half)
                for f in names[:i]:
                    if os.path.isfile(new + '/' + f):
                        shutil.copy(new + '/' + f, half + '/' + f)
                    else:
                        os.remove(half + '/' + f)
                jobs.append(('corexy with everything', 'half an update, up to ' + names[i - 1], lambda k: [e for e in (k.run('G28'), k.run('JKS'), k.run('JKS_CALIBRATE')) if e], half))

        def one(job):
            n, what, f = job[:3]
            k = None
            try:
                more = {'force_move': {'enable_force_move': 'True'}} if what == 'find size, force_move' or what == 'first check' and n in ('plain cartesian', 'bltouch bed slinger') else {}
                k = Klipper(where, board, dict(PRINTERS[n][0], **more), PRINTERS[n][1], jks=job[3] if len(job) > 3 else a.update_from if a.update_from else REPO + '/jks')
                k.until(lambda: False, 0.7)         # the popup of the first start
                return ['%s, %s: %s' % (n, what, b) for b in f(k)]
            except (RuntimeError, Restarted, OSError) as e:
                if 'half an update' in what and re.search(r"Include file '\S+' does not exist", str(e)):
                    return []           # that is clear, and updating again puts it right
                return ['%s, %s: %s' % (n, what, str(e)[:200] + ' ... ' + str(e)[-1200:] if str(e) else repr(e))]
            finally:
                if k:
                    k.stop()
        with ThreadPoolExecutor(a.jobs) as x:
            bad = [b for r in x.map(one, jobs) for b in r]
    finally:
        shutil.rmtree(tmp, True)
    for b in bad:
        print('PROBLEM', b[:900])
    print('Real Klipper: %d printers, %d test prints, %d sliced files, %d presses, %d problems (%.0f s)' % (
        len({j[0] for j in jobs}), done['prints'], done['sliced'], done['presses'], len(bad), time.time() - t))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
