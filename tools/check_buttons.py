#!/usr/bin/env python3
"""Presses random JKS popup buttons on hundreds of made-up printers, while prints start and stop, heaters change and
timers fire. It finds what no written test thinks of: a macro that fails on some printer, a menu that homes or probes
during a print or changes a test that is running, and heaters asked for more than they can do.

Then it plays whole print files, two after each other, while someone pauses, resumes, cancels and taps buttons, the
filament runs out and tools change. The file must go on as if nothing had happened (same height, same modes, a hot
nozzle), and afterwards everything must be off and back to normal.

    python tools/check_buttons.py [how many walks, default 700] [number of the first one]

Every problem names its walk, and the same walk always does the same. Needs jinja2, like check_jks.py.
"""
import collections
import contextlib
import copy
import io
import multiprocessing
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_jks as K                                   # noqa: E402

START = ('JKS', 'JKS_CALIBRATE', 'JKS_DRY', 'JKS_FIND_SIZE', 'JKS_SPEED_TEST', 'JKS_LOAD', 'JKS_UNLOAD', 'JKS_SLICE', 'JKS_CHANGE_FILE', 'JKS_ADD_BRIM', 'JKS_SETUP',
         'JKS_HELP', 'JKS_COLD_PULL', '_JKS_CAL_MORE_MACHINE', '_JKS_CAL_MMU', 'JKS_SPEED', 'JKS_PICK', 'JKS_PAUSE', 'JKS_RESUME', '_JKS_STATUS', '_JKS_CAL_SELECT', '_JKS_CAL_LIST ALL=1', '_JKS_CAL_LIST_MENU', '_JKS_CAL_SCANNER', '_JKS_CAL_PROBE_XY', '_JKS_CAL_LIST_BACK')
MOVES = re.compile(r'(G28|PROBE|BED_MESH_CALIBRATE|SHAPER_CALIBRATE|CARTOGRAPHER_\w+|PID_CALIBRATE|QUAD_GANTRY_LEVEL|Z_TILT_ADJUST|STEPPER_BUZZ)\b')
MINE = ('test', 'vals', 'geo', 'temp', 'material', 'x0', 'y0', 'h', 'w', 'steps')      # what a running test draws from
# Answers, not faults: JKS says what is missing or in the way
FINE = ('JKS needs [pause_resume]', 'was drying on the bed. Take it off', 'JKS stopped the print before heating')
LOADED = []


def printer(r):
    size, delta = r.choice([(220, 220, 250), (300, 300, 300), (120, 120, 120), (366, 357, 380)]), r.random() < 0.12

    def some(q):
        return r.random() < q
    s = {'printer': {'max_velocity': 300.0, 'max_accel': 3000.0,
                     'kinematics': 'delta' if delta else r.choice(['corexy', 'cartesian', 'corexz', 'hybrid_corexy'])},
         'extruder': {'nozzle_diameter': r.choice([0.2, 0.4, 0.6, 0.8]), 'filament_diameter': 1.75, 'max_temp': r.choice([260, 300, 350]),
                      'min_extrude_temp': 170},
         'heater_bed': {'max_temp': r.choice([90, 120])}}
    p = K.printer_base(s, size, delta)
    p['idle_timeout'] = {'state': 'Ready', 'printing_time': 0.0}
    p['virtual_sdcard'] = {'file_path': None, 'progress': 0.0, 'is_active': False, 'file_position': 0}
    if some(0.08):
        del s['heater_bed']
        p.pop('heater_bed', None)
        p['heaters']['available_heaters'] = [h for h in p['heaters']['available_heaters'] if h != 'heater_bed']
    if some(0.9):
        s['pause_resume'] = {}
    else:
        p.pop('pause_resume')
    if some(0.85):
        s['save_variables'] = {}
    probe = r.choice([None, 'bltouch', 'probe', 'cartographer', 'beacon', 'scanner', 'probe_eddy_current btt', 'bdsensor'])   # in the settings, like Klipper, names are lower case
    if probe:
        s[probe] = r.choice([{}, {'x_offset': -20.0, 'y_offset': 30.0, 'z_offset': 1.2}])
        p['probe'] = {'last_z_result': 0.0, 'last_query': False}
    if probe == 'cartographer':
        if some(0.7):
            s['cartographer touch_model default'] = {}
        p['cartographer'] = {'scan': {'last_z_result': r.choice([None, 0.1])}, 'touch': {'last_z_result': r.choice([None, 0.1])},
                             'mcu': {'last_sample': r.choice([{}, {'temperature': 30.0}])}}
    if probe and probe.startswith('probe_eddy'):
        p['probe_eddy_current BTT'] = {}
        if some(0.5):
            s['temperature_probe btt'] = {}
        if some(0.5):
            s['force_move'] = {'enable_force_move': True}
    p['manual_probe'] = {'is_active': False}
    p['configfile'].update({'save_config_pending': False, 'save_config_pending_items': {}})
    if some(0.7) and not delta:
        s['bed_mesh'] = {'mesh_min': (20.0, 20.0), 'mesh_max': (size[0] - 20.0, size[1] - 20.0), 'probe_count': (5, 5)}
    else:
        p.pop('bed_mesh')
    for k in ('resonance_tester', 'gcode_arcs', 'firmware_retraction', 'exclude_object', 'respond', 'skew_correction', 'input_shaper',
              'axis_twist_compensation', 'temperature_sensor chamber', 'screws_tilt_adjust', 'bed_screws'):
        if some(0.4):
            s[k] = {}
    if 'temperature_sensor chamber' in s:
        p['temperature_sensor chamber'] = {'temperature': 25.0}
    if some(0.4):
        s[r.choice(['quad_gantry_level', 'z_tilt'])] = {}
    if some(0.2):
        s['heater_generic chamber'] = {'max_temp': 70}
        p['heater_generic chamber'] = {'temperature': 25.0, 'target': 0.0}
    if some(0.4):
        s['stepper_x'] = {'endstop_pin': 'tmc2209_stepper_x:virtual_endstop', 'position_endstop': 0}
        s['tmc2209 stepper_x'] = {'run_current': 0.8}
        p['tmc2209 stepper_x'] = {'run_current': 0.8}
    if some(0.15):
        s['extruder1'] = {'nozzle_diameter': 0.4}
        p['extruder1'] = {'temperature': 24.0, 'target': 0.0, 'can_extrude': False}
    if some(0.25):
        n = r.choice([1, 4, 12])
        s['mmu_machine'], s['mmu_unit unit0'] = {}, {}
        p['mmu'] = {'num_gates': n, 'enabled': some(0.9), 'is_locked': False, 'reason_for_pause': '', 'ttg_map': list(range(n)),
                    'gate_material': [r.choice(['PLA', '', 'ABS', 'petg']) for _ in range(n)], 'gate_status': [r.choice([-1, 0, 1, 2]) for _ in range(n)],
                    'tool': r.choice([-1, -2, 0, n - 1]), 'gate': r.choice([-1, 0]), 'filament': r.choice(['Loaded', 'Unloaded']),
                    'slicer_tool_map': {'tools': {}, 'referenced_tools': []}, 'is_homed': some(0.5),
                    'filament_pos': r.choice([0, 0, 0, 10]), 'encoder': {} if some(0.5) else None, 'sensors': r.choice([{}, {'toolhead': False}, {'extruder': False}])}
        s['mmu' if some(0.5) else 'mmu_unit_parameters unit0'] = {'extruder_homing_endstop': r.choice(['extruder', 'collision', 'none'])}
        p['gcode_macro _MMU_CLIENT_VARS'] = {'user_pause_extension': '', 'user_resume_extension': ''}
    if some(0.7) and 'save_variables' in s:
        v = p['save_variables']['variables']
        v['jks_material'] = r.choice(['PLA', 'ABS', 'PETG', 'TPU', 'PC', 'WEIRD', 'PETG-CF', 'pla', ''])
        v['jks_nozzle'] = r.choice([0.4, 0.6, '0.4'])
        for m in ('pla', 'abs', 'petg'):
            for k, q in (('pa', 0.04), ('flow', 0.97), ('temp', 215), ('retract', 0.6), ('max_flow', 14.0), ('soak', 5), ('shrink', 99.6), ('fan_cap', 40)):
                if some(0.3):
                    v['jks_cal_%s_%s' % (m, k)] = q
    p['toolhead']['homed_axes'] = r.choice(['', 'xyz', 'xy'])
    p['print_stats'].update({'state': r.choice(['standby', 'complete', 'cancelled', 'error']), 'filename': '',
                             'info': {'current_layer': None, 'total_layer': None}})
    return p


def walk(seed):
    if not LOADED:
        m, d = K.build(K.load())
        LOADED.append((m, d, {k: copy.deepcopy(q.vars) for k, q in m.items()}))
    macros, delayed, fresh = LOADED[0]
    for k, m in macros.items():
        m.vars.clear()
        m.vars.update(copy.deepcopy(fresh[k]))
    r = random.Random(seed)
    p, found, pressed = printer(r), [], 0
    sim = K.Sim(macros, delayed, p, 'walk %d' % seed)
    cal, limits = p['gcode_macro _JKS_CAL'], p['configfile']['settings']

    def do(what, timer=False):
        # a print that is starting is meant to home and probe
        state = '' if p['gcode_macro _JKS_STATE']['phase'] == 'starting' else p['print_stats']['state']
        at, test = len(sim.log), copy.deepcopy([cal[k] for k in MINE]) if cal['running'] else None
        sim.running.clear()
        try:
            sim.fire(what) if timer else sim.run(what)
        except Exception as e:                          # noqa: BLE001
            if not any(q in str(e) for q in FINE):
                found.append((what, '%s: %s' % (type(e).__name__, str(e)[:220])))
        if test is not None and cal['running'] and test != [cal[k] for k in MINE] and not timer:
            found.append((what, 'changed the test that is running'))
        for line in sim.log[at:]:
            m = MOVES.match(line)
            if m and state == 'printing':
                found.append((what, '%s during a print' % m.group(1)))
            m = re.match(r'(?:SET_HEATER_TEMPERATURE|PID_CALIBRATE) HEATER="?([^" ]+)"? TARGET=([\d.]+)', line)
            if m:
                most = (limits.get(m.group(1)) or limits.get('heater_generic ' + m.group(1)) or {}).get('max_temp', 999)
                if float(m.group(2)) > most:
                    found.append((what, '%s to %s, and it stops at %s' % (m.group(1), m.group(2), most)))
    with contextlib.redirect_stdout(io.StringIO()):
        do('_JKS_DETECT')
        if r.random() < 0.5:
            do('_JKS_ENGINE_HELLO VERSION=0.6.13 FEATURES=slicer,slice_stl,change_file,add_brim,speed_curve,spool,flow_guard')
        for _ in range(45):
            at = max([i for i, q in enumerate(sim.log) if q.startswith('_JKS_PROMPT_OPEN')] or [0])
            buttons = re.findall(r'^_JKS_PROMPT_BUTTON .*CMD="([^"]*)"', '\n'.join(sim.log[at:]), re.M)
            x = r.random()
            if x < 0.12 or not buttons and x < 0.6:
                do(r.choice(START))
            elif x < 0.22 and sim.timers:
                do(r.choice(sorted(sim.timers)), True)
            elif x < 0.27:
                p['print_stats']['state'] = r.choice(['standby', 'printing', 'complete', 'paused'])
                if p['print_stats']['state'] in ('printing', 'paused'):
                    p['toolhead']['homed_axes'] = 'xyz'
            elif x < 0.31:
                for h in [q for q in ('extruder', 'heater_bed') if q in p]:
                    p[h]['temperature'] = max(20.0, p[h]['target'])
                p['extruder']['can_extrude'] = p['extruder']['temperature'] > 170
            elif buttons:
                pressed += 1
                do(r.choice(buttons))
            if len(sim.log) > 60000:
                break
    return seed, pressed, found


class Printing(K.Sim):
    """A printer that also keeps time and remembers where the head is and how it was told to move."""
    asked, limit_v = 0.0, None

    def begin(self):
        self.at, self.how, self.kept = [10.0, 10.0, 5.0], {'abs': True, 'abs_e': False}, {}
        self.p['gcode_move']['gcode_position'] = {'x': 10.0, 'y': 10.0, 'z': 5.0}

    def run(self, line, depth=0):
        line = line.strip()
        cmd = line.split(' ')[0].upper() if line else ''
        gm, p = self.p['gcode_move'], self.p
        base = cmd in ('PAUSE', '_JKS_BASE_PAUSE', 'PAUSE_BASE') and cmd not in self.macros
        if base and not p['pause_resume']['is_paused']:
            self.kept['PAUSE_STATE'] = (list(self.at), dict(self.how))
        was = p.get('pause_resume', {}).get('is_paused')
        super().run(line, depth)
        if not line or cmd in self.macros:
            return
        name = (re.search(r'NAME=(\S+)', line) or [0, 'default'])[1]
        if cmd in ('G90', 'G91'):
            self.how['abs'] = cmd == 'G90'
        elif cmd in ('M82', 'M83'):
            self.how['abs_e'] = cmd == 'M82'
        elif cmd == 'SAVE_GCODE_STATE':
            self.kept[name] = (list(self.at), dict(self.how))
        elif cmd == 'RESTORE_GCODE_STATE':
            if name not in self.kept:
                raise K.Abort('Unknown g-code state: %s' % name)
            at, how = self.kept[name]
            self.how = dict(how)
            if 'MOVE=1' in line:
                self.at = list(at)
        elif cmd in ('RESUME', '_JKS_BASE_RESUME', 'RESUME_BASE') and was and not p['pause_resume']['is_paused']:
            at, how = self.kept['PAUSE_STATE']
            self.at, self.how = list(at), dict(how)
        elif cmd == 'G28':
            self.at = [10.0, 10.0, 5.0]
        elif cmd in ('G0', 'G1'):
            for i, ax in enumerate('XYZ'):
                m = re.search(ax + r'(-?[\d.]+)', line)
                if m:
                    self.at[i] = float(m.group(1)) + (0 if self.how['abs'] else self.at[i])
            if re.search(r'E-?[\d.]', line) and not p[p['toolhead']['extruder']]['can_extrude']:
                raise K.Abort('Extrude below minimum temp')
        elif cmd in ('TEMPERATURE_WAIT', 'M109', 'M190'):
            self.warm()
        elif cmd == 'SET_VELOCITY_LIMIT':
            m = re.search(r'VELOCITY=([\d.]+)', line)
            if m:
                self.limit_v = float(m.group(1))
        gm['gcode_position'].update(zip('xyz', self.at))
        self.heat()

    def warm(self):
        for k, v in self.p.items():
            if isinstance(v, dict) and 'target' in v and 'temperature' in v:
                v['temperature'] = max(24.0, float(v['target']))
        self.heat()

    def heat(self):
        for k in ('extruder', 'extruder1'):
            if k in self.p:
                self.p[k]['can_extrude'] = self.p[k]['temperature'] >= 170

    def wait(self, secs):
        """Time goes by: timers fire in their order."""
        for _ in range(400):
            tid = min(self.timers, key=lambda t: self.timers[t], default=None)
            if tid is None or self.timers[tid] > secs:
                break
            gone = self.timers[tid]
            secs -= gone
            for t in self.timers:
                self.timers[t] -= gone
            self.running.clear()
            self.fire(tid)
        for t in self.timers:
            self.timers[t] -= secs


def file_lines(r, p):
    """A small print file, the way Orca writes it with the JKS lines in it."""
    mm = 'mmu' in p and p['mmu']['num_gates'] > 1
    a, b, z = p['toolhead']['axis_minimum'], p['toolhead']['axis_maximum'], 0.2
    x, y = (a['x'] + b['x']) / 2.0, (a['y'] + b['y']) / 2.0
    top = p['configfile']['settings']['extruder']['max_temp']
    mat, hot, bed, ch = r.choice([('PLA', 215, 60, 0), ('ABS', 255, 90, 45), ('PETG', 240, 80, 0), ('TPU', 230, 50, 0)])
    hot = min(hot, top - 10)
    out = ['_JKS_PRINT_START BED_TEMP=%d EXTRUDER_TEMP=%d CHAMBER_TEMP=%d FILAMENT_TYPE=%s NOZZLE_DIAMETER=%s LAYER_HEIGHT=0.2 LINE_WIDTH=0.42 '
           'INITIAL_TOOL=0 MESH_MIN=%s,%s MESH_MAX=%s,%s%s%s' % (bed, hot, ch, mat, p['configfile']['settings']['extruder']['nozzle_diameter'], x - 20, y - 20,
                                                                 x + 20, y + 20, r.choice([' WAIT=1', ' WAIT=1', '']), r.choice(['', '', ' SOAK=0', ' MESH=0']))]
    if 'WAIT=1' in out[0]:
        out += ['_JKS_START_WAIT', '_JKS_START_WAIT']
    out += ['G90', 'M83', 'READY']
    layers = r.randrange(4, 14)
    for n in range(1, layers + 1):
        out += ['SET_PRINT_STATS_INFO CURRENT_LAYER=%d' % n, '_JKS_LAYER_HOOK LAYER=%d' % n, 'G1 Z%.1f F600' % (z * n)]
        if n == 2:
            out += ['M104 S%d' % (hot - 5), 'M140 S%d' % (bed - 5)]
        if r.random() < 0.3:
            out.append('M106 S%d' % r.randrange(256))
        if mm and r.random() < 0.15:
            out.append('T%d' % r.randrange(p['mmu']['num_gates']))
        out += ['G1 X%.1f Y%.1f E0.5 F3000' % (x + r.uniform(-15, 15), y + r.uniform(-15, 15)) for _ in range(r.randrange(2, 6))]
    return out + ['_JKS_PRINT_END']


def job(seed):
    if not LOADED:
        m, d = K.build(K.load())
        LOADED.append((m, d, {k: copy.deepcopy(q.vars) for k, q in m.items()}))
    macros, delayed, fresh = LOADED[0]
    for k, m in macros.items():
        m.vars.clear()
        m.vars.update(copy.deepcopy(fresh[k]))
    r = random.Random(seed)
    p, found, lines_run = printer(r), [], 0
    p['toolhead']['homed_axes'] = r.choice(['', 'xyz'])
    p['gcode_move'].update({'extrude_factor': 1.0})
    sim = Printing(macros, delayed, p, 'print %d' % seed)
    sim.begin()
    st, ps, limits = p['gcode_macro _JKS_STATE'], p['print_stats'], p['configfile']['settings']
    pr = p.get('pause_resume', {'is_paused': False})

    def do(what, why=''):
        sim.running.clear()
        try:
            what() if callable(what) else sim.run(what)
        except Exception as e:                          # noqa: BLE001
            if not any(q in str(e) for q in FINE):
                found.append((why or str(what), '%s: %s' % (type(e).__name__, str(e)[:220])))
            return False
        return True

    def tapped():
        x = r.random()
        if x < 0.3:
            what = r.choice(['JKS_PAUSE', 'JKS_PAUSE', 'PAUSE', '_JKS_RUNOUT', '_JKS_RUNOUT']) if 'pause_resume' in limits else 'JKS_PAUSE'
        elif x < 0.36:
            what = r.choice(['JKS_CANCEL_PRINT', 'CANCEL_PRINT']) if 'pause_resume' in limits else 'JKS_CANCEL_PRINT'
        elif x < 0.5:
            what = r.choice(['JKS', '_JKS_TUNE_MENU', '_JKS_LAYER_MENU', '_JKS_PAUSE_MENU', 'JKS_SPEED', '_JKS_STATUS'])
        else:
            at = max([i for i, q in enumerate(sim.log) if q.startswith('_JKS_PROMPT_OPEN')] or [0])
            buttons = re.findall(r'^_JKS_PROMPT_BUTTON .*CMD="([^"]*)"', '\n'.join(sim.log[at:]), re.M)
            what = r.choice(buttons or ['JKS'])
        if what in macros or what.split(' ')[0].upper() in macros or what in ('PAUSE', 'CANCEL_PRINT'):
            do(what)
        return what
    with contextlib.redirect_stdout(io.StringIO()):
        do('_JKS_DETECT')
        if r.random() < 0.4:
            do('_JKS_ENGINE_HELLO VERSION=0.6.13 FEATURES=slicer,slice_stl,change_file,add_brim,speed_curve,flow_guard')
        for turn in range(2):
            lines, taps, z, ready = file_lines(r, p), [], 0.0, False
            sim.sd_next, sim.sd_loops, stuck = 0, [], 0
            ps.update({'state': 'printing', 'filename': 'x.gcode', 'print_duration': 0.0, 'filament_used': 0.0})
            p['virtual_sdcard'].update({'file_path': '/x.gcode', 'is_active': True})
            sim.out = []
            eager = r.choice([0.0, 0.05, 0.15, 0.3])
            for _ in range(1500):
                if ps['state'] == 'printing' and not pr['is_paused']:
                    if sim.sd_next >= len(lines):
                        ps['state'] = 'complete'
                        break
                    line, at = lines[sim.sd_next], sim.sd_next
                    sim.sd_next += 1
                    if line == 'READY':
                        ready = True
                        continue
                    if line.startswith('G1') and ready:
                        z = float(re.search(r'Z([\d.]+)', line).group(1)) if 'Z' in line else z
                        p['extruder']['temperature'] = max(24.0, p['extruder']['target'])
                        sim.heat()
                        for bad, why in ((not sim.how['abs'], 'the file goes on in relative moves'), (sim.how['abs_e'], 'the file goes on with absolute extrusion'),
                                         ('E' in line and abs(sim.at[2] - z) > 0.001, 'the file goes on at the wrong height'),
                                         ('E' in line and p['extruder']['target'] < 170, 'the file goes on with a cold nozzle')):
                            if bad:
                                found.append((' / '.join(taps[-3:]) or line, why))
                    sim.in_sd = True
                    ok = do(line)
                    sim.in_sd = False
                    lines_run += 1
                    if not ok:
                        ps['state'] = 'error'
                        break
                    ps['print_duration'] += 20.0
                    del at
                elif ps['state'] in ('cancelled', 'error', 'standby'):
                    break
                else:
                    stuck += 1
                    if st['holding'] and stuck > 12:    # waiting for an answer in the popup
                        at = max([i for i, q in enumerate(sim.log) if q.startswith('_JKS_PROMPT_OPEN')] or [0])
                        go = [q for q in re.findall(r'^_JKS_PROMPT_BUTTON .*CMD="([^"]*)"', '\n'.join(sim.log[at:]), re.M) if 'CANCEL' not in q]
                        taps.append(r.choice(go) if go and stuck < 40 else 'JKS_CANCEL_PRINT')
                        do(taps[-1])
                    elif stuck > 12:                    # enough: someone wants it to go on
                        taps.append('JKS_RESUME')
                        do('JKS_RESUME')
                        if pr['is_paused'] and not st['holding'] and not sim.refuse_resume and 'mmu' not in p:
                            found.append((' / '.join(taps[-3:]), 'JKS_RESUME does not resume'))
                            break
                if sim.sd_next < len(lines) and ps['state'] in ('printing', 'paused') and r.random() < eager:
                    taps.append(tapped())
                do(lambda: sim.wait(r.choice([0.5, 1, 3, 12, 60, 700 if pr['is_paused'] else 5])), 'a timer after ' + (' / '.join(taps[-2:]) or 'nothing'))
                if r.random() < 0.3:
                    sim.warm()
                if len(sim.log) > 150000:
                    break
            else:
                found.append((' / '.join(taps[-3:]), 'the print never ends: phase %s stage %s file_wait %r paused %s' % (st['phase'], st['stage'], st['file_wait'], pr['is_paused'])))
            how = ps['state']
            p['virtual_sdcard'].update({'file_path': None, 'is_active': False})
            if how == 'error':
                break                                   # Klipper stopped the file: that is already in the list
            do(lambda: sim.wait(20000), 'timers after the print')
            sim.warm()
            keep = p['gcode_macro _JKS_SETTINGS']['end_keep_bed_on']
            sc, last = p['gcode_macro _JKS_SCALE'], ' / '.join(taps[-3:]) or 'nothing'
            top_v = limits['printer']['max_velocity']
            # cancelled past JKS: the heaters are the other side's business, and the idle timeout is there again
            mine = how != 'cancelled' or not sim.saw('stopped outside JKS')
            for bad, why in ((p['extruder']['target'] and mine, 'nozzle left on'), (sim.idle not in (None, 600.0), 'idle timeout left at %s' % sim.idle), (p.get('heater_bed', {}).get('target') and mine and not keep, 'bed left on'),
                             (mine and any(v.get('target') for k, v in p.items() if k.startswith('heater_generic')), 'chamber left on'),
                             (st['phase'] != 'idle' or st['holding'] or st['file_wait'], 'state left at %s/%s/%s' % (st['phase'], st['holding'], st['file_wait'])),
                             (pr['is_paused'], 'still paused'), (sc['ext_offset'] or sc['bed_offset'] or sc['fan_scale'] != 1.0, 'temperature or fan scaling left on'),
                             (st['pa_set'] or st['retract_set'], 'pressure advance or retraction left on'),
                             (p['gcode_macro _JKS_LAYERS']['actions'], 'planned layer actions left for the next print'),
                             (p['gcode_move']['speed_factor'] != 1.0, 'speed left at %s' % p['gcode_move']['speed_factor']),
                             (sim.limit_v not in (None, top_v), 'speed limit left at %s' % sim.limit_v), (st['pause_reason'], 'pause reason left')):
                if bad:
                    found.append((last, '%s after %s' % (why, how)))
            if found:
                break
    return seed, lines_run, found


def main():
    n, first = int(sys.argv[1]) if len(sys.argv) > 1 else 700, int(sys.argv[2]) if len(sys.argv) > 2 else 0
    kinds, pressed = collections.OrderedDict(), 0
    with multiprocessing.Pool(min(7, os.cpu_count() or 1)) as pool:
        for seed, k, found in pool.imap(walk, range(first, first + n), chunksize=8):
            pressed += k
            for what, why in found:
                kinds.setdefault(re.sub(r'[\d.]+', '#', why)[:150], [why, what, 'walk %d' % seed, 0])[3] += 1
    played = 0
    with multiprocessing.Pool(min(7, os.cpu_count() or 1)) as pool:
        for seed, k, found in pool.imap(job, range(first, first + n), chunksize=8):
            played += k
            for what, why in found:
                kinds.setdefault('P' + re.sub(r'[\d.]+', '#', why)[:150], [why, what, 'print %d' % seed, 0])[3] += 1
    for why, what, seed, times in kinds.values():
        print('ERROR: %s -> %s   (%s, %d times)' % (what, why, seed, times))
    if pressed < n * 8 or played < n * 40:
        print('ERROR: only %d buttons pressed and %d file lines played, so this checked very little' % (pressed, played))
        kinds['few'] = 1
    print('%d problem(s). %d buttons pressed and %d lines of print files played on %d made-up printers.' % (len(kinds), pressed, played, n))
    return 1 if kinds else 0


if __name__ == '__main__':
    sys.exit(main())
