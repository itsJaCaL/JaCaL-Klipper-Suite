"""JKS offline checker.

Loads jks/ the way Klipper does (includes, comment stripping, section
merging), compiles every macro with Klipper's Jinja settings, checks
cross-references, then runs simulated prints on a few fake printers.

    python tools/check_jks.py          # summary
    python tools/check_jks.py -v       # also print every command executed

Needs: pip install jinja2
"""
import ast
import configparser
import copy
import glob
import os
import re
import shlex
import sys

import jinja2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERBOSE = '-v' in sys.argv
ERRORS = []


RAN = []          # scenarios that ran
STEPS = [0]       # commands the simulator ran


def err(msg):
    if msg in ERRORS:
        return
    ERRORS.append(msg)
    print('ERROR:', msg)


# ---------------------------------------------------------------- loading
COMMENT_R = re.compile(r'[#;].*$')
INCLUDE_R = re.compile(r'^\[include\s+(.+)\]\s*$')


def read_cfg(path, out_lines, seen):
    path = os.path.normpath(path)
    if path in seen:
        err('include loop: ' + path)
        return
    seen.add(path)
    with open(path, encoding='utf-8') as f:
        for n, raw in enumerate(f.read().split('\n'), 1):
            stripped = COMMENT_R.sub('', raw)
            if raw.strip() and not raw.lstrip().startswith(('#', ';')) and stripped != raw:
                err('%s:%d has # or ; inside a value - Klipper cuts the line there: %s'
                    % (os.path.relpath(path, ROOT), n, raw.strip()))
            m = INCLUDE_R.match(stripped.strip())
            if m:
                spec = os.path.join(os.path.dirname(path), m.group(1).strip())
                files = sorted(glob.glob(spec))
                if not files and not glob.has_magic(spec):
                    err('include not found: ' + spec)
                for fn in files:
                    read_cfg(fn, out_lines, seen)
                continue
            out_lines.append(stripped)


def load(extra_files=()):
    lines = []
    read_cfg(os.path.join(ROOT, 'jks', 'jks_loader.cfg'), lines, set())
    for fn in extra_files:
        read_cfg(fn, lines, set())
    cp = configparser.RawConfigParser(strict=False, interpolation=None)
    cp.optionxform = str.lower
    cp.read_string('\n'.join(lines))
    names = [m.group(1).lower() for m in (re.match(r'\[((?:gcode_macro|delayed_gcode) [^\]]+)\]', q) for q in lines) if m]
    for n in sorted({n for n in names if names.count(n) > 1 and not n.startswith(('gcode_macro _jks_user', 'gcode_macro _jks_settings'))}):     # jks_user changes those on purpose
        err('[%s] is there twice: Klipper makes one macro out of both' % n)
    return cp


ENV = jinja2.Environment('{%', '%}', '{', '}', undefined=jinja2.StrictUndefined)


class Macro:
    def __init__(self, name, section, cp):
        self.name = name.upper()
        self.src = cp.get(section, 'gcode', fallback='')
        try:
            self.tmpl = ENV.from_string(self.src)
        except jinja2.TemplateSyntaxError as e:
            err('%s: Jinja syntax error line %s: %s' % (self.name, e.lineno, e.message))
            self.tmpl = None
        self.vars = {}
        for opt in cp.options(section):
            if opt.startswith('variable_'):
                try:
                    self.vars[opt[9:]] = ast.literal_eval(cp.get(section, opt))
                except Exception as e:
                    err('%s: %s is not a valid literal (%s)' % (self.name, opt, e))
        self.rename = cp.get(section, 'rename_existing', fallback=None)


def is_traditional(cmd):
    """Klipper's gcode.is_traditional_gcode: a letter then a number."""
    try:
        cmd = cmd.upper().split()[0]
        float(cmd[1:])
        return cmd[0].isupper() and cmd[1].isdigit()
    except (ValueError, IndexError):
        return False


def build(cp):
    macros, delayed = {}, {}
    for sec in cp.sections():
        kind, _, name = sec.partition(' ')
        if kind == 'gcode_macro':
            macros[name.upper()] = Macro(name, sec, cp)
            ren = macros[name.upper()].rename
            if ren and is_traditional(name) != is_traditional(ren):
                err('[%s] Klipper refuses this rename: %s and %s must both be classic G-codes (like M104.557) or both not' % (sec, name, ren))
        elif kind == 'delayed_gcode':
            delayed[name.upper()] = Macro(name, sec, cp)
    return macros, delayed


# ------------------------------------------------------------ cross-ref
KNOWN = set('''ABORT CARTOGRAPHER_TOUCH_PROBE CARTOGRAPHER_SCAN_PROBE SDCARD_LOOP_BEGIN SDCARD_LOOP_END SDCARD_LOOP_DESIST SDCARD_RESET_FILE G0 G1 G4 G28 G90 G91 G92 M83 M84 M104 M106 M107 M109 M140 M190 M220 M221 M300 M400
SDCARD_PRINT_FILE SET_GCODE_VARIABLE SAVE_VARIABLE UPDATE_DELAYED_GCODE SET_IDLE_TIMEOUT SET_LED SET_PIN
SET_HEATER_TEMPERATURE TEMPERATURE_WAIT TURN_OFF_HEATERS SET_FAN_SPEED SET_FILAMENT_SENSOR
SAVE_GCODE_STATE RESTORE_GCODE_STATE BED_MESH_CLEAR BED_MESH_CALIBRATE BED_MESH_PROFILE
QUAD_GANTRY_LEVEL Z_TILT_ADJUST EXCLUDE_OBJECT CLEAR_PAUSE PAUSE RESUME CANCEL_PRINT
SET_PRESSURE_ADVANCE MMU_CHANGE_TOOL _JKS_BASE_PAUSE _JKS_BASE_RESUME _JKS_BASE_CANCEL_PRINT
_JKS_ENGINE_SPOOL_SET _JKS_ENGINE_SPOOLMAN_SYNC _JKS_ENGINE_FLOW_GUARD _JKS_ENGINE_NOZZLE_WEAR
_JKS_ENGINE_SAVE_CALIBRATION _JKS_USER_LED _JKS_USER_BEFORE_START _JKS_USER_AFTER_START
_JKS_USER_LAYER_HOOK _JKS_USER_END _JKS_USER_PAUSE _JKS_USER_RESUME _JKS_USER_CANCEL _JKS_USER_EVENT SET_VELOCITY_LIMIT RESTART STEPPER_BUZZ QUERY_ENDSTOPS QUERY_PROBE BLTOUCH_DEBUG PID_CALIBRATE SAVE_CONFIG
SHAPER_CALIBRATE SCREWS_TILT_CALCULATE BED_SCREWS_ADJUST PROBE_CALIBRATE Z_ENDSTOP_CALIBRATE
Z_OFFSET_APPLY_PROBE Z_OFFSET_APPLY_ENDSTOP AXIS_TWIST_COMPENSATION_CALIBRATE
SET_EXTRUDER_ROTATION_DISTANCE SET_SKEW SKEW_PROFILE SET_RETRACTION SET_GCODE_OFFSET
MMU_STATUS MMU_RECOVER MMU_CHECK_GATE MMU_TEST_LOAD MMU_GATE_MAP PROBE SET_INPUT_SHAPER SET_STEPPER_ENABLE FORCE_MOVE GET_POSITION SET_KINEMATIC_POSITION MMU_LOAD MMU_UNLOAD MMU_START_SETUP MMU_START_CHECK MMU_END MMU_SELECT MMU_SPOOLMAN TOOL_LOAD TOOL_UNLOAD
CARTOGRAPHER_SCAN_CALIBRATE CARTOGRAPHER_TOUCH_CALIBRATE CARTOGRAPHER_TEMPERATURE_CALIBRATE BEACON_CALIBRATE BEACON_AUTO_CALIBRATE LDC_CALIBRATE_DRIVE_CURRENT PROBE_EDDY_CURRENT_CALIBRATE MANUAL_PROBE BDSENSOR_CALIBRATE
TEMPERATURE_PROBE_CALIBRATE TEMPERATURE_PROBE_COMPLETE
TR_LOAD_TOOLHEAD TR_UNLOAD_TOOLHEAD _JKS_BASE_SET_PRINT_STATS_INFO
SET_TMC_CURRENT SET_TMC_FIELD ENDSTOP_PHASE_CALIBRATE SET_FAN_SPEED MMU_CALIBRATE_SELECTOR MMU_CALIBRATE_GEAR MMU_CALIBRATE_ENCODER
MMU_CALIBRATE_GATES MMU_CALIBRATE_GATE MMU_CALIBRATE_BOWDEN MMU MMU_CALIBRATE_TOOLHEAD MMU_TEST_CONFIG MMU_TEST_MOVE MMU_HOME MMU_MOTORS_OFF
M104.557 M109.557 M140.557 M190.557 M106.557'''.split())

# Variables of macros JKS doesn't own (Happy Hare's client macros)
EXTERNAL_VARS = {('_MMU_CLIENT_VARS', 'user_pause_extension'), ('_MMU_CLIENT_VARS', 'user_resume_extension')}


def crossref(macros, delayed):
    for m in list(macros.values()) + list(delayed.values()):
        for line in m.src.split('\n'):
            t = line.strip()
            if not t or t.startswith('{'):
                continue
            word = t.split()[0]
            mo = re.search(r'LABEL="([^"]*)"', t)
            if mo and "'" in re.sub(r'\{.*?\}', '', mo.group(1)):
                err("%s button label has an apostrophe, which the popup drops: %s" % (m.name, mo.group(1)))
            if not re.match(r'^[A-Z_][A-Z0-9_]*$', word):
                continue
            if word not in macros and word not in KNOWN and not re.match(r'^[GMT]\d+$', word):
                err('%s calls unknown command %s' % (m.name, word))
            mo = re.search(r'SET_GCODE_VARIABLE MACRO=(\S+) VARIABLE=(\S+)', t)
            if mo:
                tgt = macros.get(mo.group(1).upper())
                if (mo.group(1), mo.group(2)) in EXTERNAL_VARS or '{' in mo.group(2):
                    pass
                elif tgt is None or mo.group(2) not in tgt.vars:
                    err('%s sets %s.%s which is not declared' % (m.name, mo.group(1), mo.group(2)))
            mo = re.search(r'UPDATE_DELAYED_GCODE ID=(\S+)', t)
            if mo and mo.group(1).upper() not in delayed:
                err('%s updates unknown delayed_gcode %s' % (m.name, mo.group(1)))
            for mo in re.finditer(r'printer\["gcode_macro (\w+)"\]\.(\w+)', line):
                tgt = macros.get(mo.group(1).upper())
                if tgt is None:
                    err('%s reads missing macro %s' % (m.name, mo.group(1)))


# -------------------------------------------------------------- simulator
class Abort(Exception):
    pass


class Sim:
    def __init__(self, macros, delayed, printer, label):
        self.macros, self.delayed, self.p, self.label = macros, delayed, printer, label
        self.running, self.out, self.timers, self.log = set(), [], {}, []
        self.idle, self.sensors, self.refuse_resume, self.delta_at = None, {}, False, {}
        for name, m in macros.items():
            printer['gcode_macro ' + name] = m.vars
            printer['gcode_macro ' + name.lower()] = m.vars
        for name, m in macros.items():
            if m.rename:
                self.renamed = getattr(self, 'renamed', {})
                self.renamed[m.rename.upper()] = name

    def respond(self, msg):
        self.out.append(msg)
        if VERBOSE:
            print('   //', msg.replace('\n', '\n   // '))
        return ''

    def raise_error(self, msg):
        raise Abort(msg)

    def remote(self, method, **kw):
        self.log.append('REMOTE %s %s' % (method, kw))
        return ''

    def render(self, m, params):
        ctx = {'params': params, 'rawparams': ' '.join('%s=%s' % kv for kv in params.items()),
               'printer': self.p, 'action_respond_info': self.respond,
               'action_raise_error': self.raise_error, 'action_call_remote_method': self.remote,
               'action_emergency_stop': self.raise_error}
        return m.tmpl.render(ctx)

    def run(self, line, depth=0):
        line = line.strip()
        if not line:
            return
        STEPS[0] += 1
        cmd, _, args = line.partition(' ')
        cmd = cmd.upper()
        self.log.append(line)
        if VERBOSE:
            print('  ' * depth + '> ' + line)
        try:
            if re.match(r'^[GM]\d+(\.\d+)?$', cmd):   # classic G-code: M900 K0.04
                params = {a[0].upper(): a[1:] for a in args.split() if a}
            else:
                params = {k.upper(): v for k, v in (a.split('=', 1) for a in shlex.split(args) if '=' in a)}
        except ValueError:
            params = {}
        p = self.p
        if self.changer and (cmd == 'MMU' or cmd.startswith('MMU_')):
            self.changer(cmd, params)
        if cmd in self.macros:
            m = self.macros[cmd]
            if cmd in self.running:
                raise Abort('macro %s called recursively' % cmd)
            self.running.add(cmd)
            try:
                try:
                    text = self.render(m, params)
                except Abort:
                    raise
                except Exception as e:
                    raise Abort('%s failed to render: %s: %s' % (cmd, type(e).__name__, e))
                for ln in text.split('\n'):
                    self.run(ln, depth + 1)
            finally:
                # also when the template itself aborts (action_raise_error)
                self.running.discard(cmd)
        elif cmd == 'SET_GCODE_VARIABLE' and params['MACRO'].upper() not in self.macros:
            ext = p.get('gcode_macro ' + params['MACRO'])
            if ext is None or params['VARIABLE'] not in ext:
                raise Abort('SET_GCODE_VARIABLE on missing macro ' + params['MACRO'])
            ext[params['VARIABLE']] = ast.literal_eval(params['VALUE'])
        elif cmd == 'SET_GCODE_VARIABLE':
            tgt = self.macros[params['MACRO'].upper()].vars
            if params['VARIABLE'] not in tgt:
                raise Abort('SET_GCODE_VARIABLE unknown variable ' + params['VARIABLE'])
            try:
                tgt[params['VARIABLE']] = ast.literal_eval(params['VALUE'])
            except Exception as e:
                raise Abort('bad VALUE in %r: %s' % (line, e))
        elif cmd == 'SAVE_VARIABLE':
            p['save_variables']['variables'][params['VARIABLE']] = ast.literal_eval(params['VALUE'])
        elif cmd == 'UPDATE_DELAYED_GCODE':
            d = float(params['DURATION'])
            if d > 0:
                self.timers[params['ID'].upper()] = d
            else:
                self.timers.pop(params['ID'].upper(), None)
        elif cmd == 'PROBE' and self.probing:
            self.probing()
        elif cmd == 'G28':
            p['toolhead']['homed_axes'] = 'xyz'
        elif cmd in ('PAUSE', '_JKS_BASE_PAUSE', 'PAUSE_BASE'):
            self.need('pause_resume', cmd)
            p['pause_resume']['is_paused'] = True
            if p['print_stats']['state'] == 'printing':   # like Klipper: only a running print becomes 'paused'
                p['print_stats']['state'] = 'paused'
            hh = p.get('gcode_macro _MMU_CLIENT_VARS')
            if cmd == 'PAUSE' and hh and hh.get('user_pause_extension'):
                self.run(hh['user_pause_extension'], depth + 1)
        elif cmd in ('RESUME', '_JKS_BASE_RESUME', 'RESUME_BASE') and self.refuse_resume:
            pass                                  # Happy Hare says no and stays paused
        elif cmd in ('RESUME', '_JKS_BASE_RESUME', 'RESUME_BASE'):
            self.need('pause_resume', cmd)
            hh = p.get('gcode_macro _MMU_CLIENT_VARS')
            if cmd == 'RESUME' and hh and hh.get('user_resume_extension'):
                self.run(hh['user_resume_extension'], depth + 1)
            p['pause_resume']['is_paused'] = False
            p['print_stats']['state'] = 'printing'
        elif cmd == 'M220':
            p['gcode_move']['speed_factor'] = float(params.get('S', 100)) / 100.0
        elif cmd == 'SET_GCODE_OFFSET':
            p['gcode_move'].setdefault('homing_origin', {'x': 0.0, 'y': 0.0, 'z': 0.0})['z'] = float(params['Z'])
        elif cmd in ('CANCEL_PRINT', '_JKS_BASE_CANCEL_PRINT', 'CANCEL_PRINT_BASE'):
            p['pause_resume']['is_paused'] = False
            p['print_stats']['state'] = 'cancelled'
        elif cmd == 'SDCARD_LOOP_BEGIN':
            if not self.in_sd:
                raise Abort('SDCARD_LOOP_BEGIN: Only permitted in SD file.')
            self.sd_loops.append(self.sd_next)
        elif cmd == 'SDCARD_LOOP_END':
            if not self.in_sd:
                raise Abort('SDCARD_LOOP_END: Only permitted in SD file.')
            if self.sd_loops:
                self.sd_next = self.sd_loops[-1]      # COUNT=0: round and round until DESIST
        elif cmd == 'SDCARD_LOOP_DESIST':
            if self.in_sd:
                raise Abort('SDCARD_LOOP_DESIST: Only permitted outside of a SD file.')
            self.sd_loops = []
        elif cmd == 'SDCARD_RESET_FILE':
            if self.in_sd:
                raise Abort('SDCARD_RESET_FILE cannot be run from the sdcard')
            p['print_stats']['state'] = 'standby'
        elif cmd == 'CLEAR_PAUSE':
            p['pause_resume']['is_paused'] = False
            if p['print_stats']['state'] == 'paused':
                p['print_stats']['state'] = 'standby'
        elif cmd == 'SET_HEATER_TEMPERATURE':
            name = params['HEATER'] if params['HEATER'] in p else 'heater_generic ' + params['HEATER']
            p[name]['target'] = float(params['TARGET'])
        elif cmd == 'TURN_OFF_HEATERS':
            for k, v in p.items():
                if (k.startswith(('extruder', 'heater_generic ')) or k == 'heater_bed') and 'target' in v:
                    v['target'] = 0.0
        elif cmd == 'SET_IDLE_TIMEOUT':
            self.idle = float(params['TIMEOUT'])
        elif cmd == 'SET_FILAMENT_SENSOR':
            self.sensors[params['SENSOR']] = int(params['ENABLE'])
        elif cmd in ('G1', 'G0'):
            self.check_move(line)

    def need(self, section, cmd):
        if section not in self.p['configfile']['settings']:
            raise Abort('%s used but [%s] is not configured' % (cmd, section))

    def check_move(self, line):
        th = self.p['toolhead']
        for ax in 'XYZ':
            mo = re.search(ax + r'(-?[\d.]+)', line)
            if mo and 'G91' not in self.log[-6:]:
                v = float(mo.group(1))
                lo, hi = th['axis_minimum'][ax.lower()], th['axis_maximum'][ax.lower()]
                if v < lo - 0.001 or v > hi + 0.001:
                    raise Abort('move out of bounds: %s (%s range %s..%s)' % (line, ax, lo, hi))
                if 'cone_start_z' in th and 'G90' in self.log:
                    self.delta_at[ax.lower()] = v
        if 'cone_start_z' in th and self.delta_at:
            # what Klipper's delta.py allows: the circle gets smaller near the top
            at = dict({a: th['position'][a] for a in 'xyz'}, **self.delta_at)
            s = self.p['configfile']['settings']
            arm, rad, over = s['stepper_a']['arm_length'], s['printer']['delta_radius'], at['z'] - th['cone_start_z']
            far, can = (at['x'] ** 2 + at['y'] ** 2) ** 0.5, th['axis_maximum']['x']
            if over > 0:
                can = min(can, rad - (arm ** 2 - (arm - over) ** 2) ** 0.5)
            if far > can + 0.001 and far > 0.001:
                raise Abort('move out of a delta: %s (%.1f mm out, %.1f possible at Z%.1f)' % (line, far, can, at['z']))

    def fire(self, tid):
        tid = tid.upper()
        assert tid in self.timers, '%s: timer %s not scheduled' % (self.label, tid)
        self.timers.pop(tid)
        text = self.render(self.delayed[tid], {})
        for ln in text.split('\n'):
            self.run(ln, 1)

    # a print file, read line by line like Klipper's virtual_sdcard
    in_sd, sd_next, sd_loops = False, 0, []
    probing = None                              # a stand-in for the bed: called at every PROBE
    changer = None                              # a stand-in for Happy Hare: changer(command, params)

    def play(self, lines, limit=50):
        """Run the file from where it is, for up to `limit` lines or until it is paused / at the end."""
        n = 0
        while self.sd_next < len(lines) and n < limit and self.p['print_stats']['state'] == 'printing':
            at, self.sd_next, self.in_sd = self.sd_next, self.sd_next + 1, True
            try:
                self.run(lines[at])
            except Abort as e:
                err('[%s] file line %d %s -> %s' % (self.label, at, lines[at], e))
                return n
            finally:
                self.in_sd = False
            n += 1
        return n

    autotick = True

    def tick(self, limit=20000):
        # run the test-drawing timer like Klipper's reactor would
        n = 0
        while '_JKS_CAL_TICK' in self.timers and n < limit:
            if self.p.get('pause_resume', {}).get('is_paused'):
                break
            self.fire('_JKS_CAL_TICK')
            n += 1

    def step(self, line):
        try:
            self.run(line)
            if self.autotick:
                self.tick()
            return True
        except Abort as e:
            err('[%s] %s -> %s' % (self.label, line, e))
            return False

    def expect_abort(self, line, contains):
        try:
            self.run(line)
            err('[%s] %s should have stopped (%s)' % (self.label, line, contains))
        except Abort as e:
            if contains not in str(e):
                err('[%s] %s stopped for the wrong reason: %s' % (self.label, line, e))

    def saw(self, text):
        return any(text in o for o in self.out) or any(text in l for l in self.log)

    def require(self, text, why):
        if not self.saw(text):
            err('[%s] expected %r (%s)' % (self.label, text, why))


def printer_base(settings, size=(300, 300, 300), delta=False):
    if delta:
        amin, amax = {'x': -100, 'y': -100, 'z': -2}, {'x': 100, 'y': 100, 'z': size[2]}
    else:
        amin, amax = {'x': 0, 'y': 0, 'z': -2}, {'x': size[0], 'y': size[1], 'z': size[2]}
    p = {
        'configfile': {'settings': settings},
        'toolhead': {'axis_minimum': amin, 'axis_maximum': amax, 'homed_axes': '', 'max_velocity': 300.0, 'max_accel': 3000.0,
                     'extruder': 'extruder', 'position': {'x': 0, 'y': 0, 'z': 0, 'e': 0.0}, 'estimated_print_time': 1000.0},
        'gcode_move': {'speed_factor': 1.0, 'gcode_position': {'x': 10, 'y': 10, 'z': 0.6}, 'homing_origin': {'x': 0.0, 'y': 0.0, 'z': 0.0}},
        'extruder': {'temperature': 24.0, 'target': 0.0, 'can_extrude': False},
        'heater_bed': {'temperature': 24.0, 'target': 0.0},
        'heaters': {'available_heaters': ['extruder', 'heater_bed'], 'available_sensors': []},
        'pause_resume': {'is_paused': False},
        'print_stats': {'state': 'printing'},
        'save_variables': {'variables': {}},
        'bed_mesh': {'profiles': {'default': {}}},
        'quad_gantry_level': {'applied': False},
        'z_tilt': {'applied': False},
        'exclude_object': {'objects': [{'name': 'CUBE_1'}, {'name': 'CUBE_2'}],
                           'excluded_objects': [], 'current_object': 'CUBE_1'},
    }
    return p


ORCA = ('_JKS_PRINT_START BED_TEMP=100 EXTRUDER_TEMP=255 CHAMBER_TEMP=45 FILAMENT_TYPE=ABS '
        'NOZZLE_DIAMETER=0.4 LAYER_HEIGHT=0.2 LINE_WIDTH=0.42 INITIAL_TOOL=0 '
        'MESH_MIN=100.5,110.2 MESH_MAX=180,190.7')


def scenario_chris(macros, delayed):
    """CoreXY, Cartographer, QGL, chamber, filter, LEDs, runout, aliases off."""
    s = {
        'printer': {'kinematics': 'corexy'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'min_extrude_temp': 170,
                     'max_extrude_only_distance': 50.0, 'max_extrude_cross_section': 0.64},
        'cartographer': {}, 'quad_gantry_level': {}, 'resonance_tester': {},
        'bed_mesh': {'mesh_min': (20.0, 20.0), 'mesh_max': (280.0, 280.0), 'probe_count': (7, 7)},
        'temperature_sensor chamber': {}, 'fan_generic nevermore': {}, 'neopixel sb_leds': {},
        'filament_motion_sensor sfs': {}, 'pause_resume': {}, 'save_variables': {},
        'gcode_arcs': {}, 'idle_timeout': {'timeout': 1800},
        'gcode_macro pause': {'rename_existing': 'PAUSE_BASE'},
        'gcode_macro resume': {'rename_existing': 'RESUME_BASE'},
        'gcode_macro cancel_print': {'rename_existing': 'CANCEL_PRINT_BASE'},
        'output_pin beeper': {'pwm': True},
    }
    p = printer_base(s)
    p['temperature_sensor chamber'] = {'temperature': 25.0}
    # Klipper keeps the real case in object names, lowercases configfile keys,
    # and leaves option-less sections like [exclude_object] out of settings
    p['filament_motion_sensor SFS'] = {'enabled': True}
    p['save_variables']['variables'] = {'jks_material': 'PLA', 'jks_nozzle': 0.4, 'jks_cal_abs_pa': 0.035}
    sim = Sim(macros, delayed, p, 'Chris CoreXY')
    for name in ('PAUSE_BASE', 'RESUME_BASE', 'CANCEL_PRINT_BASE'):
        KNOWN.add(name)
    sim.step('_JKS_DETECT')
    hw = p['gcode_macro _JKS_HW']
    assert hw['probe'] == 'cartographer' and hw['leveling'] == 'qgl', hw
    assert hw['scrubber'] == 'nevermore' and hw['leds'] == ['sb_leds'] and hw['sensors'] == ['SFS'] and hw['has_exclude'], hw
    assert hw['base_pause'] == 'PAUSE_BASE', hw
    sim.step('_JKS_STATUS')

    # Orca sends ABS but JKS thinks PLA is loaded -> hold with a popup
    sim.base_cmds = True
    sim.renamed = {}
    run = sim.step(ORCA.replace('_JKS_PRINT_START', '_JKS_PRINT_START'))
    # PAUSE_BASE is a real Klipper command in this setup
    if not run:
        return
    st = p['gcode_macro _JKS_STATE']
    if st['stage'] != 'preflight' or not st['holding']:
        err('[Chris] mismatch did not hold the print: %s' % st)
    sim.require('action:prompt_begin Check before printing', 'mismatch popup')
    if sim.saw('Change the file to'):
        err('[mismatch] offers to change the file without JKS Engine')
    sim.step('JKS_PICK')
    sim.step('JKS_PICK N=2')            # "Print with the slicer settings"
    if st['stage'] != 'soak':
        err('[Chris] expected soak stage, got %s' % st['stage'])
    sim.require('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=150', 'probe temp first')
    sim.fire('_JKS_SOAK_TICK')
    sim.fire('_JKS_SOAK_TICK')
    sim.fire('_JKS_SOAK_TICK')
    sim.require('Chamber 25.0C of 45C', 'soak progress')
    p['temperature_sensor chamber']['temperature'] = 44.5
    sim.fire('_JKS_SOAK_TICK')
    if st['stage'] != 'printing' or st['holding']:
        err('[Chris] did not finish print start after soak: %s' % st)
    sim.require('QUAD_GANTRY_LEVEL', 'qgl')
    sim.require('BED_MESH_CALIBRATE MESH_MIN=95.50,105.20 MESH_MAX=185.00,195.70', 'adaptive mesh')
    sim.require('PROFILE=jks_adaptive', 'adaptive mesh keeps its own profile')
    sim.require('SET_PRESSURE_ADVANCE ADVANCE=0.035', 'saved PA')
    sim.require('SET_FAN_SPEED FAN=nevermore SPEED=1', 'filter on for ABS')
    sim.require('SAVE_GCODE_STATE NAME=PAUSE_STATE', 'unhold')
    sim.require('RESUME_BASE', 'unhold resumes')
    sim.require('SET_FILAMENT_SENSOR SENSOR=SFS ENABLE=0', 'sensor off for purge')
    purge = [l for l in sim.log if l.startswith('G1 X') and ' E' in l]
    if not purge:
        err('[Chris] no purge line drawn')
    elif VERBOSE:
        print('purge:', purge)

    # mid print
    p['extruder'].update(target=255.0, temperature=255.0, can_extrude=True)
    p['gcode_move']['gcode_position'] = {'x': 150.0, 'y': 150.0, 'z': 12.4}
    sim.step('_JKS_LAYER_HOOK LAYER=5')
    sim.step('JKS_PAUSE')
    sim.require('action:prompt_begin Print paused', 'pause menu')
    sim.require('Skip a failed part', 'exclude menu offered')
    sim.step('_JKS_EXCLUDE_MENU')
    sim.step('_JKS_EXCLUDE NAME=CUBE_2')
    sim.require('action:prompt_begin Print paused', 'one part left: the normal pause menu')
    p['exclude_object']['excluded_objects'] = ['CUBE_1', 'CUBE_2']
    sim.step('_JKS_PAUSE_MENU')
    sim.require('action:prompt_begin Nothing left to print', 'all parts skipped: says so')
    sim.require('Cancel print|JKS_CANCEL_PRINT', 'all parts skipped: offers to cancel')
    p['exclude_object']['excluded_objects'] = []
    sim.fire('_JKS_PAUSE_COOL')
    if p['extruder']['target'] != 0:
        err('[Chris] nozzle not cooled while paused')
    p['extruder']['can_extrude'] = False
    sim.step('JKS_UNLOAD')
    sim.require('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=255', 'unload reheats to pause temp')
    sim.step('JKS_LOAD')
    sim.step('JKS_RESUME')
    sim.require('G1 X150.0 Y150.0', 'resume returns over the part first')
    if p['pause_resume']['is_paused']:
        err('[Chris] still paused after resume')
    sim.step('_JKS_AUTO_POWER_OFF')
    p['print_stats']['print_duration'] = 591.4
    p['print_stats']['filament_used'] = 1096.8
    sim.step('_JKS_PRINT_END')
    sim.require('UPDATE_DELAYED_GCODE ID=_JKS_SCRUB_OFF DURATION=600', 'post-print scrub')
    sim.require('JKS: print done in 9m 51s, 1.10 m of filament - parked', 'print done line')
    p['print_stats']['state'] = 'complete'
    sim.fire('_JKS_POWER_WATCH')     # still scrubbing -> reschedules
    sim.fire('_JKS_SCRUB_OFF')
    p['extruder']['temperature'] = 40.0
    sim.fire('_JKS_POWER_WATCH')
    sim.require("REMOTE set_device_power {'device': 'printer', 'state': 'off'}", 'power off')


def scenario_happy_hare(macros, delayed):
    """Happy Hare client macros own PAUSE / RESUME / CANCEL_PRINT, aliases off."""
    s = {
        'printer': {'kinematics': 'corexy'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'min_extrude_temp': 170,
                     'max_extrude_only_distance': 50.0, 'max_extrude_cross_section': 0.64},
        'cartographer': {}, 'z_tilt': {}, 'mmu_machine': {}, 'mmu_unit unit0': {},
        'pause_resume': {}, 'save_variables': {}, 'neopixel _unit0_leds': {},
        'gcode_macro _mmu_client_vars': {},
        'gcode_macro pause': {'rename_existing': 'BASE_PAUSE'},
        'gcode_macro resume': {'rename_existing': 'BASE_RESUME'},
        'gcode_macro cancel_print': {'rename_existing': 'BASE_CANCEL_PRINT'},
    }
    p = printer_base(s)
    # Happy Hare v4 has no [mmu] section - only the 'mmu' printer object
    p['mmu'] = {'num_gates': 12, 'enabled': True, 'is_locked': False, 'reason_for_pause': '',
                'ttg_map': list(range(12)), 'gate_material': ['PLA'] * 12,
                'slicer_tool_map': {'tools': {'0': {'material': 'PETG'}, '1': {'material': 'PLA'}},
                                    'referenced_tools': [0, 1]}}
    p['gcode_macro _MMU_CLIENT_VARS'] = {'user_pause_extension': '', 'user_resume_extension': ''}
    p['filament_switch_sensor mmu_entry_0'] = {'enabled': True}
    p['filament_switch_sensor encoder'] = {'enabled': True}
    p['filament_switch_sensor Runout'] = {'enabled': True}
    sim = Sim(macros, delayed, p, 'Happy Hare')
    sim.step('_JKS_DETECT')
    hw = p['gcode_macro _JKS_HW']
    if (hw['base_pause'], hw['base_resume'], hw['base_cancel']) != ('PAUSE', 'RESUME', 'CANCEL_PRINT'):
        err('[HH] JKS should call the Happy Hare wrappers, got %s' % hw)
    if hw['leds'] != []:
        err('[HH] the MMU gate LEDs (_unit0_leds) must not become JKS status LEDs: %s' % hw['leds'])
    if hw['mmu_type'] != 'happy_hare' or hw['tools'] != 12:
        err('[HH] MMU not detected: %s %s' % (hw['mmu_type'], hw['tools']))
    if hw['sensors'] != ['Runout']:
        err('[HH] Happy Hare gate / encoder sensors must be left to Happy Hare: %s' % hw['sensors'])
    sim.step('_JKS_HH_HOOK')
    if p['gcode_macro _MMU_CLIENT_VARS']['user_pause_extension'] != '_JKS_HH_PAUSED':
        err('[HH] JKS did not hook Happy Hare pause: %s' % p['gcode_macro _MMU_CLIENT_VARS'])
    # resend the gate map to Spoolman after start-up, only in push / pull mode
    if '_JKS_HH_SPOOLMAN_BOOT' not in delayed:
        err('[HH] no _JKS_HH_SPOOLMAN_BOOT delayed_gcode')
    state0 = p['print_stats']['state']
    p['print_stats']['state'] = 'standby'
    sim.log.clear()
    sim.step('_JKS_HH_SPOOLMAN_SYNC')
    if any(l.startswith('MMU_SPOOLMAN') for l in sim.log):
        err('[HH] Spoolman resync ran with spoolman_support off')
    p['mmu']['spoolman_support'] = 'push'
    sim.step('_JKS_HH_SPOOLMAN_SYNC')
    sim.require('MMU_SPOOLMAN SYNC=1 QUIET=1', 'gate map resent to Spoolman')
    sim.log.clear()
    p['print_stats']['state'] = 'printing'
    sim.step('_JKS_HH_SPOOLMAN_SYNC')
    if any(l.startswith('MMU_SPOOLMAN') for l in sim.log):
        err('[HH] Spoolman resync ran during a print')
    # hh_spoolman_mode: Happy Hare starts with Spoolman off, JKS switches it on
    p['print_stats']['state'] = 'standby'
    p['mmu']['spoolman_support'] = 'off'
    p['gcode_macro _JKS_SETTINGS']['hh_spoolman_mode'] = 'push'
    sim.log.clear()
    sim.step('_JKS_HH_SPOOLMAN_SYNC')
    sim.require('MMU_TEST_CONFIG spoolman_support=push QUIET=1', 'Spoolman sync switched on after start-up')
    if any(l.startswith('MMU_SPOOLMAN') for l in sim.log):
        err('[HH] resent as well as switching on')
    p['gcode_macro _JKS_SETTINGS']['hh_spoolman_mode'] = ''
    p['print_stats']['state'] = state0
    sim.step('_JKS_STATUS')
    sim.require('Happy Hare runs PAUSE', 'status explains who runs PAUSE')
    sim.require('JKS pause popup on Happy Hare pauses: on', 'status shows the HH pause hook')
    # gate material check at print start
    p['print_stats']['state'] = 'printing'
    p['extruder']['can_extrude'] = True
    sim.step('_JKS_PRINT_START BED_TEMP=80 EXTRUDER_TEMP=240 FILAMENT_TYPE=PETG NOZZLE_DIAMETER=0.4 INITIAL_TOOL=0')
    sim.require('T0 is sliced for PETG but gate 0 holds PLA', 'gate material check')
    if sim.saw('T1 is sliced'):
        err('[HH] T1 matches its gate, should not be flagged')
    if sim.saw('I changed it - update the printer'):
        err('[HH] a gate mismatch must not offer to update the loaded material')
    if sim.saw('prompt_begin Print paused'):
        err('[HH] the start-up hold set off the HH pause popup')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    # Happy Hare could not load the first tool: stop, don't print in the air
    p['mmu']['slicer_tool_map']['tools']['0']['material'] = 'PLA'
    p['mmu'].update({'filament': 'Unloaded', 'gate': 1, 'gate_status': [1, 0] + [1] * 10, 'tool': 1})
    p['print_stats']['state'] = 'printing'
    p['pause_resume']['is_paused'] = False
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 INITIAL_TOOL=1')
    sim.require('MMU_CHANGE_TOOL TOOL=1 STANDALONE=1', 'HH asked to load T1')
    sim.require("Happy Hare didn't load T1", 'failed load stops the print')
    sim.require('Happy Hare thinks gate 1 is empty', 'says which gate')
    if sim.saw('_JKS_PURGE_LINE') or sim.saw('over to the slicer'):
        err('[HH] carried on printing with no filament loaded')
    if sim.saw('prompt_begin Print paused'):
        err('[HH] the load hold set off the HH pause popup')
    p['mmu']['filament'] = 'Loaded'
    sim.step('_JKS_MMU_RETRY')
    sim.require('over to the slicer', 'retry carries on once loaded')
    # Pause pressed when nothing is printing (e.g. queued behind a test print)
    p['print_stats']['state'] = 'standby'
    p['gcode_macro _JKS_STATE']['phase'] = 'idle'
    p['pause_resume']['is_paused'] = False
    sim.out.clear(); sim.log.clear()
    sim.step('PAUSE')
    sim.require('the pause was ignored', 'idle pause ignored')
    if sim.saw('prompt_begin Print paused') or p['pause_resume']['is_paused']:
        err('[HH] a pause with nothing printing left the printer paused')
    sim.step('JKS_PAUSE')
    sim.require('nothing to pause', 'JKS_PAUSE idle')
    # MMU error pause: JKS popup, no park, no prime on resume
    p['print_stats']['state'] = 'printing'
    p['pause_resume']['is_paused'] = False
    p['mmu']['reason_for_pause'] = 'Failure during check gate 1 (T1):\nCouldn\'t pick up "filament" at gate 1\nFilament position is uncertain.'
    sim.out.clear(); sim.log.clear()
    sim.step('PAUSE')
    if not sim.saw('Happy Hare stopped the print: Failure during check gate 1 (T1): Couldn'):
        err('[HH] a several-line Happy Hare reason should be one line in the popup: %s' % sim.out[-3:])
    sim.step('JKS_RESUME')
    p['print_stats']['state'] = 'printing'
    p['pause_resume']['is_paused'] = False
    p['mmu']['reason_for_pause'] = 'Encoder runout'
    sim.out.clear(); sim.log.clear()
    sim.step('PAUSE')
    sim.require('Happy Hare stopped the print: Encoder runout', 'HH pause shows the JKS popup')
    sim.require('Recover MMU state', 'MMU buttons on an MMU pause')
    if sim.saw('_JKS_PARK'):
        err('[HH] JKS parked on an MMU error - Happy Hare already does that')
    sim.out.clear(); sim.log.clear()
    sim.step('JKS_RESUME')
    if sim.saw('_JKS_EXTRUDE'):
        err('[HH] JKS primed after an MMU error - the filament may not be loaded')
    if sim.saw('_JKS_HH_RESUMED') and sim.saw('_JKS_PROMPT_CLOSE') and sim.log.count('_JKS_PROMPT_CLOSE') > 1:
        err('[HH] resume ran twice (JKS and the HH hook)')
    # manual JKS pause on HH: one popup only
    p['mmu']['reason_for_pause'] = ''
    sim.out.clear(); sim.log.clear()
    sim.step('JKS_PAUSE')
    n = sum(1 for o in sim.out if 'prompt_begin Print paused' in o)
    if n != 1:
        err('[HH] JKS_PAUSE showed %d pause popups' % n)
    sim.require('_JKS_PARK', 'manual pause parks')
    # Load / Unload from the pause go through Happy Hare, not the bare extruder
    sim.require('Load a gate', 'MMU load button on the pause popup')
    p['mmu'].update({'gate': 3, 'gate_material': ['PLA'] * 3 + ['PETG'] + ['PLA'] * 8})
    p['pause_resume']['is_paused'] = True
    p['print_stats']['state'] = 'paused'
    sim.out.clear(); sim.log.clear()
    p['mmu']['filament'] = 'Unknown'
    sim.step('JKS_UNLOAD')
    sim.require('The filament did not unload', 'a failed HH unload is said out loud')
    if sim.saw('parked the filament in its gate') or sim.saw('parked it in its gate'):
        err('[HH] said the filament was unloaded when Happy Hare failed')
    sim.out.clear(); sim.log.clear()
    p['mmu']['filament'] = 'Unloaded'
    sim.step('JKS_UNLOAD')
    sim.require('MMU_UNLOAD', 'HH unload')
    if sim.saw('did not unload'):
        err('[HH] said a good unload failed')
    if sim.saw('_JKS_EXTRUDE') or sim.saw('_JKS_SENSORS'):
        err('[HH] JKS_UNLOAD drove the extruder itself on an MMU')
    sim.require('parked the filament in its gate', 'pause popup after an MMU unload')
    sim.out.clear(); sim.log.clear()
    sim.step('JKS_LOAD')
    sim.require('prompt_begin Load which gate?', 'gate picker')
    sim.require('Gate 3 - PETG (last used)', 'picker marks the current gate')
    if sim.saw('MMU_LOAD'):
        err('[HH] JKS_LOAD loaded before a gate was picked')
    sim.out.clear(); sim.log.clear()
    sim.step('JKS_LOAD GATE=5')
    sim.require('Gate 5 did not load', 'a failed HH load is said out loud')
    if sim.saw('Filament loaded and purged'):
        err('[HH] said the filament was loaded when Happy Hare failed')
    if sim.saw('MMU_UNLOAD'):
        err('[HH] unloaded before a load with nothing in')
    # filament part-way in, or another gate's: back to the gate first, or Happy Hare refuses
    for fil, gate, want in (('Unknown', 5, True), ('Loaded', 3, True), ('Loaded', 5, False)):
        p['mmu'].update(filament=fil, gate=gate)
        sim.out.clear(); sim.log.clear()
        sim.step('JKS_LOAD GATE=5')
        order = [l.split()[0] for l in sim.log if l.startswith(('MMU_UNLOAD', 'MMU_LOAD'))]
        if order != (['MMU_UNLOAD', 'MMU_LOAD'] if want else ['MMU_LOAD']):
            err('[HH] load with %s from gate %d ran %s' % (fil, gate, order))
    p['mmu']['gate'] = 3
    sim.out.clear(); sim.log.clear()
    p['mmu']['filament'] = 'Loaded'
    sim.step('JKS_LOAD GATE=5')
    sim.require('MMU_SELECT GATE=5', 'HH selects the gate')
    if sim.saw('did not load'):
        err('[HH] said a good load failed')
    sim.require('MMU_LOAD', 'HH load')
    if sim.saw('_JKS_EXTRUDE') or sim.saw('Filament loaded - which material'):
        err('[HH] JKS_LOAD drove the extruder or asked the material on an MMU')
    sim.require('Filament loaded and purged', 'back to the pause popup')
    p['pause_resume']['is_paused'] = False
    p['print_stats']['state'] = 'standby'
    # a good gate load sets the loaded material from the gate (gate 3 has PETG), like a Spoolman spool does
    sv = p['save_variables']['variables']
    if sv.get('jks_material') != 'PETG':
        err('[HH] a good load of a PETG gate left jks_material at %r' % sv.get('jks_material'))
    sim.require('loaded material set to PETG', 'says the gate set the material')
    # the Calibrate menu shows the selected gate, and offers to switch when it differs
    sv['jks_material'] = 'PLA'
    sim.out.clear(); sim.log.clear()
    sim.step('JKS_CALIBRATE')
    sim.require('Gate 3 is selected and has PETG, but the material steps would use PLA', 'Calibrate menu warns about the gate material')
    sim.require('Use PETG (gate 3)|_JKS_SET_MATERIAL MATERIAL=PETG', 'Calibrate menu offers the gate material')
    sv['jks_material'] = 'PETG'
    sim.out.clear(); sim.log.clear()
    sim.step('JKS_CALIBRATE')
    sim.require('Gate 3 is selected (PETG)', 'Calibrate menu names the selected gate')
    if sim.saw('Use PETG (gate 3)'):
        err('[HH] Calibrate menu offered to switch to the material already set')
    # spool_sets_material off: a load leaves the material alone
    p['gcode_macro _JKS_SETTINGS']['spool_sets_material'] = False
    sv['jks_material'] = 'PLA'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_MMU_LOADED GATE=3')
    if sv.get('jks_material') != 'PLA' or sim.saw('loaded material set to'):
        err('[HH] spool_sets_material off, but a gate load changed the material to %r' % sv.get('jks_material'))
    p['gcode_macro _JKS_SETTINGS']['spool_sets_material'] = True
    sv['jks_material'] = 'PLA'
    # a JKS test loaded the gate itself, so it unloads at the end (HH's unload_tool, default on)
    p['mmu']['filament'] = 'Loaded'
    p['gcode_macro _JKS_CAL'].update(test='first_layer', material='PLA', vals=[], fast=0, kind='', bval=1.0)
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_END')
    sim.require('MMU_UNLOAD', 'HH unloads after a JKS test')
    p['gcode_macro _MMU_SOFTWARE_VARS'] = {'unload_tool': False}
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_END')
    if sim.saw('MMU_UNLOAD'):
        err('[HH] unloaded after a test with unload_tool False')
    # a test run from its file: Happy Hare's own print start and end, like a sliced print
    p['gcode_macro _JKS_CAL']['file'] = True
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_END')
    sim.require('MMU_END', 'HH print end after a test file')
    if sim.saw('MMU_UNLOAD'):
        err('[HH] a test file should leave the unload to MMU_END')
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_FIRST_LAYER GO=1 FILE=1')
    sim.require('MMU_START_SETUP INITIAL_TOOL=', 'HH print setup from a test file')
    sim.require('MMU_START_CHECK', 'HH gate check from a test file')
    sim.require('_JKS_PRINT_START BED_TEMP=', 'a passed gate check starts the test')
    if '_JKS_CAL_GATE_STOP' in sim.timers:
        err('[HH] a passed gate check must not stop the test')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    # the test's tool gets its own temperature and material, not T0
    st = p['gcode_macro _JKS_STATE']
    p['mmu'].update({'tool': 2, 'print_state': 'printing'})
    p['print_stats']['state'] = 'printing'
    st['phase'] = 'idle'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_TEMP GO=1 FILE=1 MATERIAL=ABS START=260 STEP=5')
    sim.require('REFERENCED_TOOLS=2 TOOL_COLORS=FFFFFF,FFFFFF,FFFFFF TOOL_TEMPS=260,260,260 '
                'TOOL_MATERIALS=ABS,ABS,ABS FILAMENT_NAMES=ABS,ABS,ABS', 'HH lists reach the tool under test')
    # the gate check failed: Happy Hare is paused, but the rest of the macro still runs
    for state in ('pause_locked', 'paused'):
        p['mmu'].update({'print_state': state, 'reason_for_pause': 'Could not pick up "ABS"\nat gate 2.'})
        p['print_stats']['state'] = 'paused'
        st['phase'] = 'idle'
        sim.timers.pop('_JKS_CAL_GATE_STOP', None)
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_CAL_TEMP GO=1 FILE=1 MATERIAL=ABS START=260 STEP=5')
        sim.require("gate check failed, so the test was stopped", 'says the gate check stopped it (%s)' % state)
        for bad in ('_JKS_PRINT_START BED_TEMP=', 'SET_HEATER_TEMPERATURE', 'MMU_CHANGE_TOOL', '_JKS_PURGE_LINE'):
            if sim.saw(bad):
                err('[HH] %s ran after a failed gate check (%s)' % (bad, state))
        sim.step('_JKS_CAL_RUN LINES=400')
        if sim.saw('_JKS_CAL_STEP'):
            err('[HH] the file drew something after a failed gate check')
        if '_JKS_CAL_GATE_STOP' not in sim.timers:
            err('[HH] nothing cancels the test after a failed gate check')
        sim.fire('_JKS_CAL_GATE_STOP')
        sim.require('JKS_CANCEL_PRINT', 'the test is cancelled')
        sim.require("gate check: Could not pick up 'ABS' at gate 2.", 'the popup says why')
    # no tool selected (after an unload): never guess T0
    go = '_JKS_CAL_TEMP GO=1 FILE=1 MATERIAL=ABS START=260 STEP=5'
    mats = p['mmu']['gate_material']
    copy = p['gcode_macro _JKS_CAL']        # the tests above swapped in a copy; these need the live variables
    p['gcode_macro _JKS_CAL'] = macros['_JKS_CAL'].vars
    def fresh(gates, state='printing', status=None):
        p['mmu'].update({'tool': -1, 'print_state': 'printing', 'reason_for_pause': '', 'gate_material': gates,
                         'gate_status': status or [1] * 12})
        p['print_stats']['state'] = state
        st['phase'] = 'idle'
        sim.timers.pop('_JKS_CAL_ASK_STOP', None)
        sim.out.clear(); sim.log.clear()
    one = ['PLA'] * 12
    one[1] = 'ABS+'
    fresh(one)
    sim.step(go)
    sim.require('MMU_START_SETUP INITIAL_TOOL=1 ', 'the only ABS gate is used')
    sim.require('the test uses T1, the only gate with ABS', 'and JKS says so')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    two = list(one)
    two[3] = 'ABS'
    for gates, status, why in ((two, None, 'two ABS gates'), (['PLA'] * 12, None, 'no ABS gate'),
                               (one, [1, 0] + [1] * 10, 'the ABS gate is empty')):
        fresh(gates, status=status)
        sim.step(go)
        for bad in ('MMU_START_SETUP', '_JKS_PRINT_START BED_TEMP=', 'SET_HEATER_TEMPERATURE', 'MMU_CHANGE_TOOL'):
            if sim.saw(bad):
                err('[HH] %s ran before the tool was picked (%s)' % (bad, why))
        if '_JKS_CAL_ASK_STOP' not in sim.timers:
            err('[HH] the file is not stopped to ask for a tool (%s)' % why)
            continue
        sim.fire('_JKS_CAL_ASK_STOP')
        sim.require('JKS_CANCEL_PRINT', 'the file is cancelled before asking (%s)' % why)
        sim.require('Which tool should the test use?', 'asks (%s)' % why)
        if sim.saw('(gate 1)') == (status is not None):
            err('[HH] gate 1 shown wrongly (%s)' % why)
    fresh(two, state='standby')
    sim.step('_JKS_CAL_BUILD TEST=temp MATERIAL=ABS START=260 STEP=5')
    sim.require('Which tool should the test use?', 'asks straight away with no file running')
    sim.require('T3 - ABS (gate 3)|_JKS_CAL_ASK_PICK TOOL=3', 'a button per tool')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_ASK_PICK TOOL=3')
    sim.require('_JKS_CAL_SETUP TEST=temp', 'the same test starts again')
    sim.require('TOOL=3', 'with the picked tool')
    if p['gcode_macro _JKS_CAL']['ask']:
        err('[HH] the question was not cleared')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_ASK_PICK TOOL=3')
    sim.require('that question is old', 'a stale button starts nothing')
    fresh(two)
    sim.step(go + ' TOOL=3')
    sim.require('MMU_START_SETUP INITIAL_TOOL=3 ', 'TOOL= wins')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    # "use this roll for all tests": ticked in the popup, then used without asking, for 24 hours
    cal = p['gcode_macro _JKS_CAL']
    p['mmu']['gate_spool_id'] = [-1] * 12
    ask = '_JKS_CAL_BUILD TEST=temp MATERIAL=ABS START=260 STEP=5'
    fresh(two, state='standby')
    sim.step(ask)
    sim.require('[  ] Use this roll for all tests (24 hours)|_JKS_CAL_ASK_TICK', 'the tick starts off')
    sim.step('_JKS_CAL_ASK_PICK TOOL=3')
    if cal['roll'] or '_JKS_CAL_ROLL_END' in sim.timers:
        err('[HH] a roll was remembered without the tick')
    fresh(two, state='standby')
    sim.step(ask)
    sim.step('_JKS_CAL_ASK_TICK')
    sim.require('[x] Use this roll for all tests (24 hours)', 'the tick shows')
    sim.step('_JKS_CAL_ASK_TICK')
    if cal['ask_tick']:
        err('[HH] the tick does not come off again')
    sim.step('_JKS_CAL_ASK_TICK')
    sim.step('_JKS_CAL_ASK_PICK TOOL=3')
    if (cal['roll'] or {}).get('tool') != 3 or cal['ask_tick']:
        err('[HH] the ticked roll was not remembered: %s' % (cal['roll'],))
    sim.require('UPDATE_DELAYED_GCODE ID=_JKS_CAL_ROLL_END DURATION=86400', 'unticks after 24 hours')
    fresh(two)
    sim.step(go)
    sim.require('MMU_START_SETUP INITIAL_TOOL=3 ', 'the ticked roll is used without asking')
    sim.require('the roll you ticked for tests', 'and JKS says so')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    fresh(two)
    p['mmu']['tool'] = 1
    sim.step(go)
    sim.require('MMU_START_SETUP INITIAL_TOOL=3 ', 'the ticked roll beats the selected tool')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    fresh(two)
    sim.step(go + ' TOOL=1')
    sim.require('MMU_START_SETUP INITIAL_TOOL=1 ', 'TOOL= beats the ticked roll')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    fresh(two)
    sim.step(go.replace('ABS', 'PLA').replace('260', '200'))
    if sim.saw('INITIAL_TOOL=3 '):
        err('[HH] an ABS roll was used for a PLA test')
    sim.require('so it is not used this time', 'a test for another material leaves the roll alone')
    if not cal['roll']:
        err('[HH] a test for another material unticked the roll')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    fresh(two, state='standby')
    sim.step('JKS_CALIBRATE')
    sim.require('[x] Every test uses T3 - ABS (gate 3)|_JKS_CAL_ROLL CLEAR=1 MENU=1', 'the menu shows the tick')
    sim.step('_JKS_CAL_ROLL CLEAR=1 MENU=1')
    if cal['roll'] or '_JKS_CAL_ROLL_END' in sim.timers:
        err('[HH] unticking in the menu left the roll or its timer')
    p['mmu']['tool'] = 3
    sim.out.clear(); sim.log.clear()
    sim.step('JKS_CALIBRATE')
    sim.require('[  ] Use T3 for every test (24 hours)|_JKS_CAL_ROLL TOOL=3 MENU=1', 'the menu can tick the selected tool')
    for change, why in (({'gate_status': [1, 1, 1, 0] + [1] * 8}, 'is empty now'),
                        ({'gate_material': ['PETG'] * 12}, 'has changed'),
                        ({'gate_spool_id': [-1, -1, -1, 77] + [-1] * 8}, 'has changed'),
                        ({'ttg_map': [0, 1, 2, 5, 4, 3] + list(range(6, 12))}, 'has changed')):
        fresh(two)
        was = {k: p['mmu'].get(k) for k in change}
        sim.step('_JKS_CAL_ROLL TOOL=3')
        sim.out.clear(); sim.log.clear()
        p['mmu'].update(change)
        sim.step(go)
        if sim.saw('the roll you ticked for tests'):
            err('[HH] the ticked roll was used although its gate changed: %s' % list(change))
        sim.require(why, 'unticked when the gate changes (%s)' % list(change)[0])
        if cal['roll']:
            err('[HH] still ticked although its gate changed: %s' % list(change))
        p['mmu'].update(was)
        sim.step('_JKS_PS_RESOLVE ACTION=abort')
    fresh(two, status=[1, 1, 1, 0] + [1] * 8)
    sim.step('_JKS_CAL_ROLL TOOL=3')
    if cal['roll']:
        err('[HH] an empty gate was ticked')
    fresh(two)
    sim.step('_JKS_CAL_ROLL TOOL=3')
    sim.fire('_JKS_CAL_ROLL_END')
    sim.require('24 hours are up', 'says why it unticked')
    if cal['roll']:
        err('[HH] the roll is still ticked after 24 hours')
    st['phase'] = 'idle'
    p['mmu'].update({'tool': 2, 'gate_material': mats})
    p['gcode_macro _JKS_CAL'] = copy
    p['mmu'].update({'print_state': 'ready', 'reason_for_pause': ''})
    p['print_stats']['state'] = 'standby'


class Changer:
    """Happy Hare, as far as the gate and color tests look at it."""
    def __init__(self, p, prefix='mmu_unit0_statistics_gate_'):
        self.p, self.m, self.prefix = p, p['mmu'], prefix
        self.slip, self.fail_in, self.stuck, self.lost_select, self.no_change = {}, {}, set(), set(), set()
        self.ram = {}

    def add(self, k, n):
        d = self.ram.setdefault(self.m['gate'], dict.fromkeys(('loads', 'load_failures', 'unloads', 'unload_failures'), 0))
        d[k] = round(d.get(k, 0) + n, 3)

    def save(self):
        # the real one writes after the command; the test waits for that on its own timer
        for g, d in self.ram.items():
            v = self.p['save_variables']['variables']
            old = v.get(self.prefix + str(g), {})
            v[self.prefix + str(g)] = {k: old.get(k, 0) + d.get(k, 0) for k in set(old) | set(d)}
        self.ram = {}

    def at(self, pos):
        self.m.update(filament_pos=pos, filament='Unloaded' if pos == 0 else 'Loaded' if pos == 10 else 'Unknown')

    def __call__(self, cmd, a):
        g = self.m['gate']
        si, so = self.slip.get(g, (0, 0))
        if cmd == 'MMU_SELECT':
            if int(a['GATE']) not in self.lost_select:
                self.m['gate'] = int(a['GATE'])
        elif cmd == 'MMU_TEST_LOAD':
            assert self.m['filament'] == 'Unloaded', 'test load with filament in the tube'
            self.add('loads', 1), self.add('load_distance', 1000.0), self.add('load_delta', 10.0 * si)
            bad = self.fail_in.get(g, 0) > 0
            if bad:
                self.fail_in[g] -= 1
                self.add('load_failures', 1)
            self.at(3 if bad else 6)
        elif cmd == 'MMU_UNLOAD' and self.m['filament'] != 'Unloaded':
            self.add('unloads', 1), self.add('unload_distance', 1000.0), self.add('unload_delta', 10.0 * so)
            self.at(-1 if g in self.stuck else 0)
            self.save()
        elif cmd == 'MMU_CHANGE_TOOL':
            t = int(a['TOOL'])
            if t in self.no_change:
                return self.at(-1)
            self.m.update(tool=t, gate=self.m['ttg_map'][t])
            self.at(10)


def scenario_mmu_tests(macros, delayed):
    """The gate test and the color change test on Happy Hare."""
    s = {'printer': {'kinematics': 'corexy'}, 'mmu_machine': {}, 'mmu_unit unit0': {}, 'pause_resume': {}, 'save_variables': {},
         'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'min_extrude_temp': 170}, 'heater_bed': {},
         'bed_mesh': {'mesh_min': (10.0, 10.0), 'mesh_max': (290.0, 290.0), 'probe_count': (5, 5)}}
    p = printer_base(s, (300, 300, 300))
    p['print_stats']['state'] = 'standby'
    zero = {'loads': 0, 'load_failures': 0, 'load_distance': 0.0, 'load_delta': 0.0, 'unloads': 0, 'unload_failures': 0,
            'unload_distance': 0.0, 'unload_delta': 0.0}
    p['mmu'] = {'num_gates': 6, 'enabled': True, 'filament': 'Unloaded', 'filament_pos': 0, 'gate': 0, 'tool': 0, 'encoder': {'encoder_pos': 0.0},
                'ttg_map': [1, 0, 2, 3, 4, 5], 'gate_status': [-1, 1, 2, 0, 1, 1], 'gate_material': ['', 'ABS', 'PLA', '', 'ABS+', 'PETG'],
                'gate_filament_name': ['', 'Black "best" ABS', "Red PLA", '', 'White | ABS', ''], 'gate_speed_override': [100] * 6,
                'extruder_filament_remaining': 70.5, 'print_state': 'ready', 'reason_for_pause': ''}
    v = p['save_variables']['variables']
    v.update({'jks_material': 'ABS', 'mmu_state_gate_map_units': [['unit0', 6]]})
    for g in range(6):
        v['mmu_statistics_gate_%d' % g] = dict(zero, loads=999)              # left over from version 3
        v['mmu_unit0_statistics_gate_%d' % g] = dict(zero)
    v['mmu_unit0_statistics_gate_5'] = {'loads': 36, 'load_failures': 10, 'load_distance': 35082.66, 'load_delta': 4101.549,
                                        'unloads': 37, 'unload_failures': 1, 'unload_distance': 35894.9, 'unload_delta': 6439.694}
    v['mmu_unit0_statistics_gate_4'] = {'loads': 62, 'load_failures': 1, 'load_distance': 63358.3, 'load_delta': -885.999,
                                        'unloads': 62, 'unload_failures': 0, 'unload_distance': 65934.9, 'unload_delta': -1145.993}
    sim = Sim(macros, delayed, p, 'MMU tests')
    sim.step('_JKS_DETECT')
    fake = sim.changer = Changer(p)
    t = p['gcode_macro JKS_GATE_TEST']

    def go(cmd):
        sim.out.clear(); sim.log.clear()
        sim.step(cmd)
        for _ in range(80):
            if '_JKS_GATE_TICK' not in sim.timers:
                break
            sim.fire('_JKS_GATE_TICK')
        if t['running']:
            err('[MMU tests] %s never ended' % cmd)

    go('JKS_GATE_TEST')
    sim.require('Gate 5: 10 of 36 loads failed, 1 of 37 unloads. Slips 12% in, 18% out. LOOK AT THIS ONE.', 'the counts so far')
    sim.require('Gate 4: 1 of 62 loads failed, 0 of 62 unloads. Slips -1% in, -2% out.', 'a good gate')
    sim.require('Test all 4 gates with filament|JKS_GATE_TEST ALL=1', 'all gates')
    if sim.saw('999 loads') or sim.saw('GATE=3') or any('JKS_GATE_TEST GATE=0' in o for o in sim.out):
        err('[MMU tests] the popup shows old counts or an empty gate')
    if sim.saw('Gate 4: 1 of 62 loads failed, 0 of 62 unloads. Slips -1% in, -2% out. LOOK'):
        err('[MMU tests] called a good gate bad')

    fake.slip = {2: (6.0, 2.0), 4: (12.0, 18.0), 5: (-0.5, 1.0)}
    go('JKS_GATE_TEST ALL=1')
    for want in ('Gate 1: good. 3 of 3 went in, 3 came back. Slip 0% in, 0% out.', 'Gate 2: slips. 3 of 3', 'Gate 4: SLIPS A LOT. 3 of 3 went in, 3 came back. Slip 12% in, 18% out.',
                 'Gate 5: good. 3 of 3', 'Run gate 4 at 70% speed|_JKS_GATE_SLOW GATE=4'):
        sim.require(want, 'the gate report')
    if sum(l == 'MMU_TEST_LOAD FULL=1' for l in sim.log) != 12 or sim.saw('probably not the gates') or sim.saw('GATE=1|') or 'gates' not in v['jks_cal_done']:
        err('[MMU tests] gate test: %d loads, done %s' % (sum(l == 'MMU_TEST_LOAD FULL=1' for l in sim.log), v['jks_cal_done']))
    if any(l.startswith(('SET_HEATER_TEMPERATURE', 'G1 E')) for l in sim.log):
        err('[MMU tests] the gate test heated or pushed filament')
    if v['jks_mmu_gates'][4] != [3, 3, 3, 12.0, 18.0]:
        err('[MMU tests] saved %s' % v['jks_mmu_gates'])

    go('_JKS_GATE_SLOW GATE=4')
    sim.require('MMU_GATE_MAP GATE=4 SPEED=70 QUIET=1', 'slower')
    p['mmu']['gate_speed_override'][4] = 70
    go('JKS_GATE_TEST GATE=4 ROUNDS=1')
    if sim.saw('at 70% speed'):
        err('[MMU tests] offers 70% to a gate that has it already')
    fake.slip = {g: (7.0, 7.0) for g in range(6)}
    go('JKS_GATE_TEST ALL=1 ROUNDS=1')
    sim.require('probably not the gates', 'every gate the same')
    fake.slip = {2: (-9.0, -9.0)}
    go('JKS_GATE_TEST GATE=2')
    sim.require('Gate 2: measures too much', 'encoder off')
    fake.slip = {}

    fake.fail_in = {2: 9}
    go('JKS_GATE_TEST ALL=1')
    sim.require('gate 2 failed twice', 'leave a bad gate alone')
    sim.require('Gate 2: FAILS. 0 of 2 went in, 2 came back.', 'a gate that fails')
    sim.require('Gate 5: good. 3 of 3', 'the others go on')
    go('JKS_GATE_TEST GATE=2')
    sim.require('Gate 2: FAILS. 0 of 2', 'only one gate, and it fails')
    fake.fail_in, fake.stuck = {}, {4}
    go('JKS_GATE_TEST ALL=1')
    sim.require('Gate 4: stuck', 'stops when filament stays in the tube')
    if sim.saw('Gate test: the result') or sum(l == 'MMU_TEST_LOAD FULL=1' for l in sim.log) != 3:
        err('[MMU tests] went on with filament stuck in the tube')
    go('JKS_GATE_TEST ALL=1')
    sim.require('There is still filament in the tube', 'no start with filament in the tube')
    fake.stuck = set()
    fake.at(0)
    fake.lost_select = {2}
    p['mmu']['gate'] = 1
    go('JKS_GATE_TEST GATE=2')
    sim.require('could not go to gate 2', 'the selector failed')
    if sim.saw('MMU_TEST_LOAD'):
        err('[MMU tests] loaded the wrong gate')
    fake.lost_select = set()

    sim.step('JKS_GATE_TEST ALL=1')
    sim.fire('_JKS_GATE_TICK')
    sim.out.clear()
    sim.step('JKS_GATE_TEST ALL=1')
    sim.require('already running', 'only one at a time')
    sim.step('JKS_GATE_TEST STOP=1')
    if t['running'] or '_JKS_GATE_TICK' in sim.timers:
        err('[MMU tests] Stop did not stop it')
    sim.step('JKS_GATE_TEST ALL=1')
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.fire('_JKS_GATE_TICK')
    if t['running'] or sim.saw('MMU_SELECT'):
        err('[MMU tests] the gate test went on into a print')
    go('JKS_GATE_TEST ALL=1')
    sim.require('not during a print', 'no start in a print')
    p['print_stats']['state'] = 'standby'
    for bad in ('JKS_GATE_TEST GATE=9', 'JKS_GATE_TEST GATE=x', 'JKS_GATE_TEST GATE=-1'):
        go(bad)
        sim.require('no such gate', bad)
    del p['mmu']['encoder']
    go('JKS_GATE_TEST GATE=1')
    sim.require('no encoder', 'a changer without an encoder')
    p['mmu']['encoder'] = {'encoder_pos': 0.0}
    # version 3: one set of counts, no units
    keep = {k: v.pop(k) for k in list(v) if k.startswith(('mmu_unit0', 'mmu_state'))}
    fake.prefix, fake.slip = 'mmu_statistics_gate_', {1: (11.0, 0.0)}
    go('JKS_GATE_TEST GATE=1')
    sim.require('Gate 1: SLIPS A LOT. 3 of 3 went in, 3 came back. Slip 11% in, 0% out.', 'Happy Hare 3 counts')
    fake.prefix, fake.slip = 'mmu_unit0_statistics_gate_', {}
    v.update(keep)

    # color change
    go('_JKS_CAL_COLORS')
    sim.require('T0 (gate 1) - Black best ABS|_JKS_CAL_COLORS TOOL=0', 'the dark one')
    sim.require('T4 (gate 4) - White  ABS|_JKS_CAL_COLORS TOOL=4', 'the names are cleaned')
    if sim.saw('_JKS_CAL_COLORS TOOL=2'):
        err('[MMU tests] offers a material that has no partner')
    go('_JKS_CAL_COLORS TOOL=0')
    sim.require('_JKS_CAL_COLORS TOOL=0 LIGHT=4', 'the light one')
    fake.at(10)
    go('_JKS_CAL_COLORS TOOL=0 LIGHT=4')
    c = p['gcode_macro _JKS_CAL']
    change = [i for i, l in enumerate(sim.log) if l.startswith('MMU_CHANGE_TOOL') and 'SKIP_PURGE=1' in l]
    if [sim.log[i] for i in change] != ['MMU_CHANGE_TOOL TOOL=%d STANDALONE=1 SKIP_PURGE=1 QUIET=1' % x for x in (4, 0)]:
        err('[MMU tests] color change swaps: %s' % [sim.log[i] for i in change])
    else:
        area = 3.14159 * 0.875 ** 2
        end = next(i for i, l in enumerate(sim.log) if l == '_JKS_CAL_END')
        for a, b in ((change[0], change[1]), (change[1], end)):
            out, patches, at = 0.0, [], 0.0
            for l in sim.log[a:b]:
                m = re.search(r'\bE(-?[\d.]+)', l) if l.startswith('G1 ') else None
                if m and re.search('[XY]', l):
                    out += float(m.group(1)) * area
                elif l == 'G1 E-%s F2100' % c['rt']:
                    patches.append(out)
            if len(patches) != 11 or any(abs(q - 75 * (i + 1)) > 0.5 for i, q in enumerate(patches)):
                err('[MMU tests] a row put down %s mm3' % [round(q, 1) for q in patches])
    g, x0, x1, y0, y1, z = drawn(sim)
    print('  colors: %.1f g, X %.1f-%.1f, Y %.1f-%.1f, top %.2f mm' % (g, x0, x1, y0, y1, z))
    for want in ('Front row: dark to light', '0 (patch 1)', '750 (patch 11)', 'Still changing at the end|_JKS_CAL_COL_PICK V=825'):
        sim.require(want, 'the color pick')
    sim.out.clear()
    sim.step('_JKS_CAL_COL_PICK V=450')
    sim.require('Back row: light to dark', 'the second pick')
    sim.step('_JKS_CAL_COL_PICK V=825')
    sim.require('From T0 to T4: 450. From T4 to T0: 825.', 'the flush volumes')
    sim.require('take 170 off', "what Happy Hare adds itself")
    sim.require('the real number is higher', 'not clean at the end')
    if v['jks_mmu_flush'] != {'material': 'ABS', 'dark': 0, 'light': 4, 'to_light': 450, 'to_dark': 825} or v['jks_cal_pending'] or 'colors' not in v['jks_cal_done']:
        err('[MMU tests] saved %s, waiting %s' % (v.get('jks_mmu_flush'), v['jks_cal_pending']))

    fake.no_change = {4}
    fake.at(10)
    p['mmu']['tool'] = 0
    p['print_stats']['state'] = 'standby'
    sim.autotick = False
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_COLORS TOOL=0 LIGHT=4')
    for _ in range(60):
        if '_JKS_CAL_COL_STOP' in sim.timers or '_JKS_CAL_TICK' not in sim.timers:
            break
        sim.fire('_JKS_CAL_TICK')
    if '_JKS_CAL_COL_STOP' not in sim.timers:
        err('[MMU tests] a failed color change was not noticed')
    else:
        sim.log.clear()
        sim.fire('_JKS_CAL_COL_STOP')
        sim.require('Color change failed', 'say so')
        sim.require('JKS_CANCEL_PRINT', 'stop the test')
        if any(l.startswith('G1 Y') for l in sim.log) or c['running']:
            err('[MMU tests] kept drawing after a failed color change')
    sim.autotick = True
    # swap test and tip test: T0 (gate 1) and T4 are ABS
    fake.no_change = set()
    fake.at(0)
    p['print_stats']['state'], c['running'] = 'standby', False
    t = p['gcode_macro JKS_SWAP_TEST']
    was = fake.__call__

    def timed(cmd, a):
        p['toolhead']['estimated_print_time'] += {'MMU_UNLOAD': 20, 'MMU_CHANGE_TOOL': 40}.get(cmd, 0)
        was(cmd, a)
    sim.changer = timed

    def swaps(cmd, most=60):
        sim.out.clear(); sim.log.clear()
        sim.step(cmd)
        for _ in range(most):
            if '_JKS_MMU_SWAP_TICK' not in sim.timers:
                break
            sim.fire('_JKS_MMU_SWAP_TICK')
    sim.autotick = False
    swaps('JKS_SWAP_TEST')
    sim.require('ABS: 20 swaps between T0, T4|JKS_SWAP_TEST TOOLS=0,4', 'the pair')
    sim.require('Tip test: T5 (PETG), out and in 5 times|JKS_SWAP_TEST TOOLS=5', 'the tip test')
    swaps('JKS_SWAP_TEST TOOLS=T0,4 SWAPS=6')
    did = [l.split()[1] for l in sim.log if l.startswith('MMU_CHANGE_TOOL')]
    if did != ['TOOL=0', 'TOOL=4'] * 3 + ['TOOL=0'] or t['running'] or p['mmu']['filament'] != 'Unloaded':
        err('[MMU tests] swap test did %s' % did)
    sim.require('Swap test: 6 of 6 good', 'swap test result')
    sim.require('About 40 seconds each, the slowest 40', 'swap time')
    sim.require('spends about 67 minutes', 'what a print needs')
    heat = [l for l in sim.log if l.startswith('SET_HEATER_TEMPERATURE')]
    if not heat or 'TARGET=250' not in heat[0] or not heat[-1].endswith('TARGET=0') or v['jks_mmu_swaps'] != {'tools': [0, 4], 'good': 6, 'failed': 0, 'secs': 40.0}:
        err('[MMU tests] swap test heat %s, saved %s' % (heat, v.get('jks_mmu_swaps')))
    swaps('JKS_SWAP_TEST TOOLS=0')
    sim.require('Tip test: 5 of 5 good', 'tip test')
    if sum(l == 'MMU_UNLOAD' for l in sim.log) != 6:
        err('[MMU tests] tip test unloads: %d' % sum(l == 'MMU_UNLOAD' for l in sim.log))
    for cmd, want in (('TOOLS=0,2', 'same material'), ('TOOLS=3', 'T3 has no filament'), ('TOOLS=x', 'no filament with a known'), ('TOOLS=', 'no filament with a known')):
        swaps('JKS_SWAP_TEST ' + cmd)
        sim.require(want, cmd)
        if sim.saw('MMU_CHANGE') or t['running']:
            err('[MMU tests] swap test started with %s' % cmd)
    fake.no_change = {4}
    swaps('JKS_SWAP_TEST TOOLS=0,4')
    sim.require('Failed at change 1', 'a failed swap')
    sim.require('then T4 did not load after T0', 'which one')
    if t['running'] or not [l for l in sim.log if l.startswith('SET_HEATER_TEMPERATURE')][-1].endswith('TARGET=0') or v['jks_mmu_swaps']['failed'] != 1:
        err('[MMU tests] a failed swap: %s' % sim.log[-5:])
    fake.no_change, fake.stuck = set(), {1}
    fake.at(0)
    swaps('JKS_SWAP_TEST TOOLS=0')
    sim.require('then T0 did not come out', 'tip stuck')
    fake.stuck = set()
    fake.at(0)
    swaps('JKS_SWAP_TEST TOOLS=0,4', 3)
    sim.step('JKS_GATE_TEST ALL=1')
    sim.require('or the swap test', 'one test at a time')
    sim.step('JKS_SWAP_TEST STOP=1')
    sim.require('Swap test: 2 of 2 good', 'Stop shows what it has')
    if t['running'] or '_JKS_MMU_SWAP_TICK' in sim.timers or p['mmu']['filament'] != 'Unloaded':
        err('[MMU tests] Stop did not stop the swap test')
    swaps('JKS_SWAP_TEST TOOLS=0,4', 2)
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.fire('_JKS_MMU_SWAP_TICK')
    if t['running'] or any(l.startswith(('MMU_', 'SET_HEATER')) for l in sim.log):
        err('[MMU tests] the swap test touched a print')
    p['print_stats']['state'] = 'standby'
    sim.changer, sim.autotick = fake, True
    fake.at(0)
    p['mmu'].update(gate_material=['', 'ABS', 'PLA', '', '', 'PETG'])
    go('_JKS_CAL_COLORS')
    sim.require('two gates with the same material', 'no pair')
    go('_JKS_CAL_MORE')
    sim.require('Color change (how much to purge) (done)|_JKS_CAL_COLORS', 'in the menu')
    go('_JKS_CAL_MORE_MACHINE')
    sim.require('Gate test (which gates slip) (done)|JKS_GATE_TEST', 'in the menu')


def scenario_mmu_cal(macros, delayed):
    """The Happy Hare calibration buttons on version 3 and version 4: only commands which that version takes."""
    class HH:
        """What the real commands refuse, read from the code of 3.x and 4.2."""
        def __init__(self, p, v, units):
            self.p, self.m, self.v, self.units, self.said = p, p['mmu'], v, units, []
            self.broken = ()                    # commands that only give an error: nothing saved
            self.angle = {}                     # where the servo of a unit stands
            self.head = {}                      # the toolhead numbers Happy Hare uses now

        def save(self, what, gates, value, encoder=False):
            """Like the real one: version 4 has a list for each unit, version 3 one list for all."""
            sv = self.p['save_variables']['variables']
            if encoder:
                sv['mmu_encoder_resolution' if self.v == 3 else 'mmu_%s_encoder_resolution' % self.enc()] = value
                return
            first = 0 if self.v == 3 else gates[0] // 4 * 4
            key = ('mmu_%s' if self.v == 3 else 'mmu_unit%d_%%s' % (gates[0] // 4)) % what
            sv[key] = list(sv.get(key) or [-1] * (self.m['num_gates'] if self.v == 3 else 4))
            for g in gates:
                sv[key][g - first] = value

        def enc(self):
            e = self.p['configfile']['settings'].get('mmu_unit unit%d' % (max(self.m['gate'], 0) // 4), {}).get('encoder', 'unit%d' % (max(self.m['gate'], 0) // 4))
            e = e if isinstance(e, (list, tuple)) else [x.strip() for x in e.split(',')]
            return e[max(self.m['gate'], 0) % 4] if len(e) > 1 else e[0]

        def saves(self, cmd, a):
            """What the real commands write when they worked."""
            if cmd in self.broken:
                return
            g, u = self.m['gate'], int(a.get('UNIT', 0))
            rds = self.p['save_variables']['variables'].get('mmu_gear_rotation_distances' if self.v == 3 else 'mmu_unit%d_gear_rotation_distances' % (max(g, 0) // 4)) or []
            sel, sv = self.p['mmu_machine'].get('unit_%d' % u, {}).get('selector_type', 'LinearSelector'), self.p['save_variables']['variables']
            if sel == 'RotarySelector' and cmd.startswith('MMU_CALIBRATE_') and 'SELECTOR' in cmd:
                # the first gate gives all by the design, the last one makes them exact
                self.save('selector_offsets', list(range(4 * u, 4 * u + 4)), 4.0 if 'QUICK' in a else (4.5 if a['GATE'] == str(4 * u) else 4.7))
            elif sel == 'ServoSelector' and cmd.startswith('MMU_CALIBRATE_') and 'SELECTOR' in cmd:
                if 'ANGLE' in a:
                    self.angle[u] = int(a['ANGLE'])
                elif 'GATE' in a:
                    self.save('selector_angles', [int(a['GATE'])], self.angle[u])
            elif cmd == 'MMU_CALIBRATE_SELECTOR_INDEXES':
                sv['mmu_unit%d_selector_gate_sequence' % u], sv['mmu_unit%d_selector_endstop_widths' % u] = [0, 2, 1, 3], [4.8, 5.1, 5.0, 4.9]
            elif cmd == 'MMU_CALIBRATE_TOOLHEAD' and 'CUT' in a:
                self.p['gcode_macro _MMU_CUT_TIP_VARS'].update(blade_pos=41.23, retract_length=36.23)
            elif cmd == 'MMU_TEST_CONFIG':
                self.head.update({k.lower(): float(x) for k, x in a.items() if k.startswith('TOOLHEAD_')})
            elif cmd == 'MMU_CALIBRATE_SELECTOR' and ('AUTO' in a or 'EXTRAPOLATE' in a):
                self.save('selector_offsets', list(range(4 * u, 4 * u + 4)), 12.5)
            elif cmd == 'MMU_CALIBRATE_GEAR':
                self.save('gear_rotation_distances', [g], round(22.7 * float(a['MEASURED']) / 100, 4))
            elif cmd == 'MMU_CALIBRATE_ENCODER' and rds and rds[0] > 0:
                self.save('', [g], 1.0123, encoder=True)
            elif cmd == 'MMU_CALIBRATE_BOWDEN' and rds and rds[0] > 0:
                self.save('calibration_bowden_lengths' if self.v == 3 else 'bowden_lengths', [g] if self.p['mmu_machine']['unit_0'].get('variable_bowden_lengths') else list(range(g // 4 * 4, g // 4 * 4 + 4)), 812.0)
            elif cmd in ('MMU_CALIBRATE_GATES', 'MMU_CALIBRATE_GATE'):
                self.save('gear_rotation_distances', list(range(4 * u + 1, 4 * u + 4)), 22.9)

        def __call__(self, cmd, a):
            def no(why):
                err('[MMU cal v%d] %s %s: %s' % (self.v, cmd, a, why))
            per_unit = ('MMU_CALIBRATE_SELECTOR', 'MMU_CALIBRATE_TOOLHEAD', 'MMU_MOTORS_OFF', 'MMU_HOME', 'MMU_CALIBRATE_GATE', 'MMU_CALIBRATE_GATES')
            self.saves(cmd, a)
            if self.v == 4 and self.units > 1 and cmd in per_unit and 'UNIT' not in a:
                no('which unit?')
            unit = self.p['mmu_machine'].get('unit_%d' % int(a.get('UNIT', 0)), {})
            sel = unit.get('selector_type', 'LinearSelector')
            if cmd.startswith('MMU_CALIBRATE_') and 'SELECTOR' in cmd:
                want = 'MMU_CALIBRATE_SELECTOR' if self.v == 3 else {'RotarySelector': 'MMU_CALIBRATE_ROTARY_SELECTOR', 'ServoSelector': 'MMU_CALIBRATE_SERVO_SELECTOR',
                                                                     'IndexedSelector': 'MMU_CALIBRATE_SELECTOR_INDEXES'}.get(sel, 'MMU_CALIBRATE_SELECTOR')
                if cmd != want or sel in ('VirtualSelector', 'MacroSelector') or (sel == 'IndexedSelector' and self.v == 3):
                    no('this version has no such command for a ' + sel)
                if sel in ('RotarySelector', 'ServoSelector') and {'AUTO', 'EXTRAPOLATE'} & set(a):
                    no('belongs to a linear selector')
                if sel == 'RotarySelector' and not {'GATE', 'QUICK'} & set(a):
                    no('which gate?')
                if sel == 'ServoSelector':
                    if 'ANGLE' in a:
                        if 'GATE' in a:
                            no('version 3 only turns the servo, it does not save')
                        if not 0 <= int(a['ANGLE']) <= (180 if self.v == 3 else 90):
                            no('out of range')
                    elif 'SINGLE' not in a or int(a.get('UNIT', 0)) not in self.angle:
                        no('the servo was never turned, or it overwrites the other gates')
            if cmd == 'MMU_TEST_CONFIG':
                ok = {'TOOLHEAD_EXTRUDER_TO_NOZZLE': 5, 'TOOLHEAD_SENSOR_TO_NOZZLE': 1, 'TOOLHEAD_ENTRY_TO_EXTRUDER': 0, 'TOOLHEAD_RESIDUAL_FILAMENT': 0}
                for k, x in a.items():
                    if k.startswith('TOOLHEAD_'):
                        if float(x) < ok.get(k, 999):
                            no('must be above')
                        if {'TOOLHEAD_SENSOR_TO_NOZZLE': 'toolhead', 'TOOLHEAD_ENTRY_TO_EXTRUDER': 'extruder'}.get(k) and self.m['sensors'].get({'TOOLHEAD_SENSOR_TO_NOZZLE': 'toolhead', 'TOOLHEAD_ENTRY_TO_EXTRUDER': 'extruder'}[k]) is None:
                            no('not available for runtime change')
                if ('UNIT' in a) != (self.v == 4 and self.units > 1):
                    no('UNIT only where there are more, and only in version 4')
            if cmd == 'MMU_CALIBRATE_SELECTOR' and sel.startswith('Linear'):
                if self.v == 4 and not ('AUTO' in a or 'GATE' in a or 'BYPASS' in a):
                    no('One of AUTO | GATE | BYPASS should be specified')
            elif cmd == 'MMU_CALIBRATE_GEAR':
                if 'MEASURED' not in a or float(a.get('LENGTH', 100)) <= 50 or float(a['MEASURED']) <= 0:
                    no('Must specify MEASURED=')
                if self.m['gate'] < 0:
                    no('no gate')
            elif cmd == 'MMU_CALIBRATE_TOOLHEAD':
                if not {'CLEAN', 'DIRTY', 'CUT'} & set(a):
                    no('only prints a reminder')
                if self.m['sensors'].get('toolhead') is None:
                    no('Sorry this feature requires a toolhead sensor')
            elif cmd == 'MMU_HOME':
                self.m['is_homed'] = True
            elif cmd == 'MMU_SELECT':
                if not self.m['is_homed'] and self.v == 3:
                    no('not homed')
                self.m['gate'] = int(a['GATE'])
            elif cmd == 'MMU_TEST_MOVE' and self.m['gate'] < 0:
                no('no gate')
            elif cmd in ('MMU_CALIBRATE_ENCODER', 'MMU_CALIBRATE_BOWDEN'):
                if self.m['gate'] < 0:
                    no('no gate')
                if self.m.get('encoder') is None and cmd == 'MMU_CALIBRATE_ENCODER':
                    no('no encoder')
                own = self.p['configfile']['settings'].get('mmu' if self.v == 3 else 'mmu_unit_parameters unit%d' % (max(self.m['gate'], 0) // 4), {})
                sensor = own.get('extruder_homing_endstop') == 'mmu_gear_touch' or self.m['sensors'].get(own.get('extruder_homing_endstop')) is not None
                if cmd == 'MMU_CALIBRATE_BOWDEN':
                    if not sensor and self.m.get('encoder') is None and 'MANUAL' not in a:
                        no('No encoder available. Use manual calibration')
                    if not sensor and self.m.get('encoder') is not None and 'BOWDEN_LENGTH' not in a:
                        no('Must specify BOWDEN_LENGTH')
            elif cmd in ('MMU_CALIBRATE_GATES', 'MMU_CALIBRATE_GATE'):
                if self.m.get('encoder') is None:
                    no('no encoder')
                if (cmd == 'MMU_CALIBRATE_GATE') != (self.v == 4) or 'ALL' not in a:
                    no('the name of the other version')
            elif cmd == 'MMU_RECOVER' and a.get('LOADED') == '0':
                self.m['filament_pos'] = 0
            elif cmd == 'MMU' and a.get('ENABLE') == '1':
                self.m['enabled'] = True

    def make(v, kind='LinearServoSelector', units=1, tip='_MMU_CUT_TIP', **cut):
        s = {'printer': {'kinematics': 'corexy'}, 'mmu_machine': {}, 'pause_resume': {}, 'save_variables': {}, 'heater_bed': {},
             'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'min_extrude_temp': 170}}
        s['mmu' if v == 3 else 'mmu_parameters'] = {'form_tip_macro': tip}
        p = printer_base(s, (300, 300, 300))
        p['print_stats']['state'] = 'standby'
        p['mmu'] = {'num_gates': 4 * units, 'enabled': True, 'filament': 'Unloaded', 'filament_pos': 0, 'gate': -1, 'tool': -1, 'is_homed': False,
                    'ttg_map': list(range(4 * units)), 'gate_status': [1] * 4 * units, 'gate_material': ['PLA'] * 4 * units, 'sensors': {'toolhead': False}}
        p['mmu_machine'] = {'num_units': units}
        for i in range(units):
            p['mmu_machine']['unit_%d' % i] = {'name': 'unit%d' % i, 'num_gates': 4, 'first_gate': 4 * i, 'selector_type': kind}
        p['gcode_macro _MMU_CUT_TIP_VARS'] = dict({'blade_pos': 37.5, 'retract_length': 32.5}, **cut)
        p['gcode_macro _MMU_FORM_TIP_VARS'] = {'cooling_moves': 4}
        sim = Sim(macros, delayed, p, 'MMU cal v%d' % v)
        sim.step('_JKS_DETECT')
        sim.changer = HH(p, v, units)
        return sim, p

    def press(sim, label):
        """Press a button of the popup that is open, like a finger does."""
        hit = [c for l, c in sim.p['gcode_macro _JKS_UI']['buttons'] if l == label]
        if len(hit) != 1:
            return err('[%s] no button "%s", only %s' % (sim.label, label, [b[0] for b in sim.p['gcode_macro _JKS_UI']['buttons']]))
        sim.out.clear(); sim.log.clear()
        sim.step(hit[0])

    def nothing(sim, why):
        sent = [l for l in sim.log if l.startswith('MMU_')]
        if sent:
            err('[%s] %s, but sent %s' % (sim.label, why, sent))

    def names_of(sim):
        return [b[0] for b in sim.p['gcode_macro _JKS_UI']['buttons']]

    def own(p, v, u=0):
        s = p['configfile']['settings']
        return s['mmu'] if v == 3 else s.setdefault('mmu_unit_parameters unit%d' % u, {})

    def title(sim, want):
        shown = [l for l in sim.out if 'prompt_begin' in l]
        if not shown or want not in shown[-1]:
            err('[%s] wanted the page "%s", got %s' % (sim.label, want, shown[-1:] or names_of(sim)))

    def finger(sim, most=60):
        """Somebody who only ever presses the coloured button. Returns the commands that went out."""
        sim.step('_JKS_CAL_MMU')
        sent, seen = [], []
        for _ in range(most):
            b = sim.p['gcode_macro _JKS_UI']['buttons']
            go = [l for l, c in b if not l.endswith('(done)') and l.startswith(('Start:', 'Carry on:', 'Next', 'Go to gate', 'Measure', 'Run it', 'Save ', 'Tick the', 'Keep these', '1. Clean', '2. Used', '3. Cutter', 'Turn the servo', 'It stands at gate', 'Gate '))]
            if not go:
                go = [l for l in ('Feed 100mm',) if l in names_of(sim)]
            go = [l for l in go if 'Gate test' not in l and 'Swap test' not in l]
            if not go:
                return sent
            press(sim, go[0])
            seen.append(go[0])
            sent += [l for l in sim.log if l.startswith('MMU_')]
        err('[%s] the guide goes round in circles: %s' % (sim.label, seen[-8:]))
        return sent

    def guide(v):
        """The whole guide on all kinds of changers: in order, each number once, and it knows when it is done."""
        enc = {'encoder_pos': 0}
        for name, kind, encoder, stop, unit, sensors, want in (
                ('ercf', 'LinearServoSelector', enc, 'collision', {}, {'toolhead': False}, ['SELECTOR', 'GEAR', 'ENCODER', 'BOWDEN BOWDEN_LENGTH=700', 'GATE']),
                ('sensor', 'LinearServoSelector', enc, 'extruder', {}, {'extruder': False}, ['SELECTOR', 'GEAR', 'ENCODER', 'BOWDEN', 'GATE']),
                ('touch', 'VirtualSelector', None, 'mmu_gear_touch', {'variable_rotation_distances': False}, {}, ['GEAR', 'BOWDEN']),
                ('by hand', 'VirtualSelector', None, 'none', {}, {}, ['GEAR', 'BOWDEN MANUAL=1', 'GEAR', 'GEAR', 'GEAR']),
                ('each tube', 'VirtualSelector', None, 'none', {'variable_bowden_lengths': True, 'variable_rotation_distances': False}, {}, ['GEAR'] + ['BOWDEN MANUAL=1'] * 4),
                ('no tube', 'LinearSelector', enc, 'none', {'require_bowden_move': False}, {}, ['SELECTOR', 'GEAR', 'ENCODER', 'GATE']),
                ('chameleon', 'RotarySelector', enc, 'collision', {}, {}, ['ROTARY_SELECTOR', 'GEAR', 'ENCODER', 'BOWDEN BOWDEN_LENGTH=700', 'GATE']),
                ('pico', 'ServoSelector', enc, 'collision', {}, {}, ['SERVO_SELECTOR'] * 9 + ['GEAR', 'ENCODER', 'BOWDEN BOWDEN_LENGTH=700', 'GATE']),
                ('vivid', 'IndexedSelector', enc, 'collision', {}, {}, ['GEAR', 'ENCODER', 'BOWDEN BOWDEN_LENGTH=700', 'GATE'])):
            if kind == 'ServoSelector':
                # each gate: turn to the guess, then turn again and save
                want = ['SERVO_SELECTOR'] * 12 + want[9:]
            want = [w.replace('ROTARY_', '').replace('SERVO_', '') if v == 3 else w for w in want]
            sim, p = make(v, kind)
            sim.label = 'MMU guide v%d %s' % (v, name)
            p['mmu']['encoder'], p['mmu']['sensors'] = encoder, sensors
            p['mmu_machine']['unit_0'].update(unit)
            own(p, v)['extruder_homing_endstop'] = stop
            p['configfile']['settings']['mmu_unit unit0'] = {'encoder': 'ercf_enc'}
            if v == 4:                          # an upgrade leaves the numbers of version 3 behind
                p['save_variables']['variables'].update({'mmu_selector_offsets': [1.0] * 4, 'mmu_gear_rotation_distances': [22.0] * 4, 'mmu_encoder_resolution': 1.0, 'mmu_calibration_bowden_lengths': [700.0] * 4})
            did = [l[14:].split(' #')[0] for l in finger(sim) if l.startswith('MMU_CALIBRATE_')]
            short = [c if c.startswith('BOWDEN') else c.split(' ')[0].replace('GATES', 'GATE') for c in did]
            if [c for c in short if c != 'TOOLHEAD'] != want:
                err('[%s] did %s, wanted %s' % (sim.label, did, want))
            if short.count('TOOLHEAD') != (2 if sensors.get('toolhead') is not None else 0):
                err('[%s] the toolhead twice, clean and used: %s' % (sim.label, did))
            if 'mmu' not in p['save_variables']['variables'].get('jks_cal_done', []):
                err('[%s] not ticked off: %s' % (sim.label, names_of(sim)))
            sim.step('_JKS_CAL_MMU')
            if 'Gate test' not in names_of(sim)[0] or any('_JKS_CAL_MMU_DO' in c for _, c in p['gcode_macro _JKS_UI']['buttons'][:1]):
                err('[%s] after the numbers come the tests: %s' % (sim.label, names_of(sim)))
        # stop half way, carry on after a restart: nothing but the saved numbers is needed
        sim, p = make(v)
        sv = p['save_variables']['variables']
        sv['mmu_selector_offsets' if v == 3 else 'mmu_unit0_selector_offsets'] = [1.5, 22.0, 43.0, 64.0]
        sv['mmu_gear_rotation_distances' if v == 3 else 'mmu_unit0_gear_rotation_distances'] = [-1] * 4
        sim.step('_JKS_CAL_MMU')
        if names_of(sim)[0] != 'Carry on: 2. Gear (feed 100mm and measure)':
            err('[MMU guide v%d] half way: %s' % (v, names_of(sim)))
        # one gate missing is not done
        sv['mmu_selector_offsets' if v == 3 else 'mmu_unit0_selector_offsets'] = [1.5, 22.0, -1, 64.0]
        sim.step('_JKS_CAL_MMU')
        if '1. Selector (gate positions)' not in names_of(sim):
            err('[MMU guide v%d] a gate is missing: %s' % (v, names_of(sim)))
        # Happy Hare set to do it itself: shown, never pushed
        sim, p = make(v, 'VirtualSelector')
        p['mmu']['encoder'] = enc
        own(p, v).update(autotune_rotation_distance=1, skip_cal_encoder=1, autotune_bowden_length=1)
        p['mmu']['sensors'] = {}
        sim.step('_JKS_CAL_MMU')
        if len([l for l in names_of(sim) if l.endswith('(Happy Hare does it)')]) != 4 or 'Gate test' not in names_of(sim)[0]:
            err('[MMU guide v%d] does it itself: %s' % (v, names_of(sim)))
        # the command gave an error: nothing saved, and JKS says so
        sim, p = make(v)
        sim.changer.broken = ('MMU_CALIBRATE_SELECTOR', 'MMU_CALIBRATE_GEAR')
        sim.out.clear()
        sim.step('_JKS_CAL_MMU_RUN STEP=selector GO=auto')
        title(sim, 'Selector: not saved')
        press(sim, 'Again')
        title(sim, 'Happy Hare: Selector')
        # saved before, and the new try failed or gave the same
        sim.changer.broken = ()
        sim.step('_JKS_CAL_MMU_RUN STEP=selector GO=auto')
        title(sim, 'Selector: done')
        sim.step('_JKS_CAL_MMU_RUN STEP=selector GO=auto')
        title(sim, 'Selector: same as before')
        # no number JKS can read must stop it
        for bad in (None, '', 'x', 0, [], [None], ['a', 'b'], {}, (1, 2, 3, 4)):
            for k in ('selector_offsets', 'gear_rotation_distances', 'bowden_lengths', 'calibration_bowden_lengths'):
                p['save_variables']['variables']['mmu_%s' % k] = p['save_variables']['variables']['mmu_unit0_%s' % k] = bad
            sim.step('_JKS_CAL_MMU')
        # switched off, or still filament in it
        sim, p = make(v)
        p['mmu']['enabled'] = False
        sim.step('_JKS_CAL_MMU_DO STEP=gear')
        press(sim, 'Switch it on')
        p['mmu']['filament_pos'] = 5
        sim.step('_JKS_CAL_MMU_DO STEP=gear')
        press(sim, 'It is out, I took it out by hand')
        press(sim, 'Go to gate 0')
        # the tube: every press changes the number, and it stays a sane one
        p['mmu']['encoder'] = enc
        sim.step('_JKS_CAL_MMU_DO STEP=bowden')
        for b in ('+100', '+10', '-10', '+10') + ('-100',) * 12:
            press(sim, b)
        if 'Measure it, tube a bit over 50 mm' not in names_of(sim):
            err('[MMU guide v%d] tube: %s' % (v, names_of(sim)))
        # two units: each has its own numbers, and its own encoder
        sim, p = make(v, units=2)
        p['mmu']['encoder'] = enc
        p['configfile']['settings']['mmu_unit unit1'] = {'encoder': ('e4', 'e5', 'e6', 'e7')}
        sim.step('_JKS_CAL_MMU')
        press(sim, '1: unit1')
        press(sim, 'Start: 1. Selector (gate positions)')
        press(sim, 'Measure every gate')
        press(sim, 'Next: Gear (feed 100mm and measure)')
        press(sim, 'Go to gate 4')
        press(sim, 'Feed 100mm')
        press(sim, 'Save 100.0 mm')
        sv = p['save_variables']['variables']
        rds = sv['mmu_gear_rotation_distances'][4:] if v == 3 else sv['mmu_unit1_gear_rotation_distances']
        if rds != [22.7, -1, -1, -1]:
            err('[MMU guide v%d] second unit: %s' % (v, sv))
        press(sim, 'Next: Encoder')
        press(sim, 'Measure it')
        if v == 4:                              # one for each gate
            title(sim, 'Encoder: ')
        press(sim, 'All steps')
        sim.step('_JKS_CAL_MMU U=0')
        if not names_of(sim)[0].startswith('Start: 1.'):
            err('[MMU guide v%d] the first unit has nothing yet: %s' % (v, names_of(sim)))

    def selectors(v):
        """The selectors that turn: by a motor, a servo, or with a sensor at every gate."""
        pre = 'mmu_' if v == 3 else 'mmu_unit0_'
        sim, p = make(v, 'RotarySelector')
        sv = p['save_variables']['variables']
        sim.step('_JKS_CAL_MMU')
        press(sim, 'Start: 1. Selector (gate positions)')
        nothing(sim, 'only explains')
        press(sim, 'Motors off')
        press(sim, 'It stands at gate 0')
        title(sim, 'Selector: done')
        sim.require('do the last gate too', 'the better way')
        press(sim, 'Again')
        press(sim, 'It stands at gate 3')
        title(sim, 'Selector: done')
        press(sim, 'Again')
        press(sim, 'Use the sizes of the design')
        if sv[pre + 'selector_offsets'] != [4.0] * 4:
            err('[MMU cal v%d] rotary: %s' % (v, sv))
        # servo: every press turns it, saving turns it there once more and keeps the other gates
        sim, p = make(v, 'ServoSelector')
        sv = p['save_variables']['variables']
        sim.step('_JKS_CAL_MMU')
        press(sim, 'Start: 1. Selector (gate positions)')
        nothing(sim, 'only explains')
        mid = 90 if v == 3 else 45
        press(sim, 'Turn the servo to %d degrees' % mid)
        for b in ('-10', '-10', '-10', '+3', '+1', '-1'):
            press(sim, b)
        press(sim, 'Save %d degrees for gate 0' % (mid - 27))
        title(sim, 'Selector: one more in')
        press(sim, 'Gate 1')
        press(sim, 'Turn the servo to %d degrees' % (mid - 2))
        press(sim, 'Save %d degrees for gate 1' % (mid - 2))
        if sv[pre + 'selector_angles'] != [mid - 27, mid - 2, -1, -1]:
            err('[MMU cal v%d] servo: %s' % (v, sv))
        # half way, and past the end of the servo
        sim.step('_JKS_CAL_MMU_DO STEP=selector G=3')
        press(sim, 'Turn the servo to %d degrees' % mid)
        for _ in range(12):
            press(sim, '+10')
        top = 180 if v == 3 else 90
        press(sim, 'Save %d degrees for gate 3' % top)
        press(sim, 'Gate 2')
        press(sim, 'Gate 1')                    # do one again
        press(sim, 'Turn the servo to %d degrees' % (mid - 2))
        press(sim, '+1')
        press(sim, 'Save %d degrees for gate 1' % (mid - 1))
        title(sim, 'Selector: one more in')
        for bad in ('', 'abc', '-5', '9999'):
            sim.out.clear(); sim.log.clear()
            sim.step('_JKS_CAL_MMU_RUN STEP=selector GO=here G=1 A=' + bad)
            nothing(sim, 'typed ' + bad)
        # angles in the config file count too
        sim, p = make(v, 'ServoSelector')
        own(p, v)['selector_gate_angles' if v == 3 else 'servo_gate_angles'] = (10, 30, 50, 70)
        sim.step('_JKS_CAL_MMU')
        if '1. Selector (gate positions) (done)' not in names_of(sim):
            err('[MMU cal v%d] angles in the config file: %s' % (v, names_of(sim)))
        if v == 4:
            sim, p = make(v, 'IndexedSelector')
            sv = p['save_variables']['variables']
            # what Happy Hare puts there itself at the start
            sv['mmu_unit0_selector_gate_sequence'], sv['mmu_unit0_selector_endstop_widths'] = [0, 2, 1, 3], [5.0] * 4
            sim.step('_JKS_CAL_MMU')
            press(sim, '1. Selector (order of the gates) (Happy Hare does it)')
            press(sim, 'Measure it')
            title(sim, 'Selector: done')
            sim.changer.broken = ('MMU_CALIBRATE_SELECTOR_INDEXES',)
            sv['mmu_unit0_selector_endstop_widths'] = [5.0] * 4
            sim.step('_JKS_CAL_MMU_RUN STEP=selector GO=index')
            title(sim, 'Selector: not saved')
        # the second unit, each kind
        for kind, label in (('RotarySelector', 'It stands at gate 4'), ('ServoSelector', 'Turn the servo to %d degrees' % mid)) + ((('IndexedSelector', 'Measure it'),) if v == 4 else ()):
            sim, p = make(v, kind, units=2)
            sim.step('_JKS_CAL_MMU_DO STEP=selector')
            press(sim, '1: unit1')
            press(sim, label)
            if kind == 'ServoSelector':
                press(sim, 'Save %d degrees for gate 4' % mid)
                press(sim, 'Gate 5')
                title(sim, 'gate 5')
            sim.step('_JKS_CAL_MMU U=0')
            if kind != 'IndexedSelector' and not names_of(sim)[0].startswith('Start: 1.'):
                err('[MMU cal v%d] %s: the first unit has nothing yet: %s' % (v, kind, names_of(sim)))

    def toolhead(v):
        """The toolhead numbers: only in the console of Happy Hare, kept by JKS, given back at every start."""
        def fresh(**kw):
            sim, p = make(v, 'VirtualSelector', **kw)
            s = p['configfile']['settings']
            conf = s['mmu'] if v == 3 else s.setdefault('mmu_toolhead default', {})
            conf.update(toolhead_extruder_to_nozzle=72.0, toolhead_sensor_to_nozzle=62.0, toolhead_entry_to_extruder=8.0, toolhead_residual_filament=0.0)
            s['gcode_macro _mmu_cut_tip_vars'] = {'variable_blade_pos': '37.5', 'variable_retract_length': '32.5'}
            p['mmu'].update(gate=0, sensors={'toolhead': False, 'extruder': False})
            return sim, p, conf, sim.changer.head, p['save_variables']['variables']
        sim, p, conf, head, sv = fresh()
        sim.step('_JKS_CAL_MMU_DO STEP=toolhead')
        press(sim, '1. Clean nozzle, right after a cold pull')
        sim.require('MMU_CALIBRATE_TOOLHEAD CLEAN=1', 'measures')
        sim.require('the toolhead numbers of Happy Hare stand above. PART=clean U=0', 'JKS Deck waits for this line')
        # by hand, as in Mainsail
        press(sim, 'Extruder gears to nozzle: 72.0 mm')
        for b in ('+1', '-0.1', '-0.1', '+10', '-10'):
            press(sim, b)
        press(sim, 'OK')
        nothing(sim, 'only counts')
        press(sim, 'Toolhead sensor to nozzle: 62.0 mm')
        press(sim, '-1')
        press(sim, 'OK')
        press(sim, 'Keep these numbers')
        if [head.get(k) for k in ('toolhead_extruder_to_nozzle', 'toolhead_sensor_to_nozzle', 'toolhead_entry_to_extruder')] != [72.8, 61.0, 8.0]:
            err('[MMU toolhead v%d] by hand: %s' % (v, head))
        press(sim, 'Next')
        press(sim, '2. Used nozzle, with the leftover in it')
        # JKS Deck sends what it read, two devices at the same time, and a bit under nothing
        for _ in range(2):
            sim.step('_JKS_CAL_MMU_HEARD PART=dirty U=0 RES=-0.3 ENTRY=8.4')
            title(sim, 'Toolhead: saved')
        press(sim, 'Next')
        title(sim, 'Happy Hare calibration')
        sim.step('_JKS_CAL_MMU_DO STEP=toolhead')
        press(sim, '3. Cutter, hold the blade in by hand')
        title(sim, 'Toolhead: saved')
        press(sim, 'Next')
        # after a restart
        def restart():
            head.clear()
            p['gcode_macro _MMU_CUT_TIP_VARS'].update(blade_pos=37.5, retract_length=32.5)
            sim.out.clear(); sim.log.clear()
            sim.step('_JKS_MMU_HEAD_APPLY')
        restart()
        want = {'toolhead_extruder_to_nozzle': 72.8, 'toolhead_sensor_to_nozzle': 61.0, 'toolhead_entry_to_extruder': 8.4, 'toolhead_residual_filament': 0.0}
        if head != want or float(p['gcode_macro _MMU_CUT_TIP_VARS']['blade_pos']) != 41.2:
            err('[MMU toolhead v%d] after a restart: %s %s' % (v, head, p['gcode_macro _MMU_CUT_TIP_VARS']))
        # a sensor that is switched off: nothing that Happy Hare refuses
        p['mmu']['sensors'] = {'toolhead': None}
        restart()
        p['mmu']['sensors'] = {'toolhead': False, 'extruder': False}
        # somebody wrote a number in the config file: that one wins, the others stay
        conf['toolhead_sensor_to_nozzle'] = 60.5
        restart()
        if 'toolhead_sensor_to_nozzle' in head or head.get('toolhead_extruder_to_nozzle') != 72.8 or not sim.saw('the config file has other numbers'):
            err('[MMU toolhead v%d] config file changed: %s' % (v, head))
        restart()
        if sim.saw('the config file has other numbers'):
            err('[MMU toolhead v%d] says it every time' % v)
        # back to the config file
        sim.step('_JKS_CAL_MMU_HEAD U=0')
        press(sim, 'Back to the config file')
        if head.get('toolhead_extruder_to_nozzle') != 72.0 or float(p['gcode_macro _MMU_CUT_TIP_VARS']['blade_pos']) != 37.5 or sv['jks_mmu_head']:
            err('[MMU toolhead v%d] back to the file: %s %s' % (v, head, sv['jks_mmu_head']))
        restart()
        if head:
            err('[MMU toolhead v%d] forgotten, but sent %s' % (v, head))
        # nothing measured, or nonsense: nothing saved
        for args in ('PART=clean', 'PART=cut', 'PART=clean E2N=abc S2N=60', 'PART=clean E2N=2 S2N=60', 'PART=dirty RES=-20', 'PART=dirty RES=900', ''):
            sim.out.clear(); sim.log.clear()
            sim.step('_JKS_CAL_MMU_HEARD U=0 ' + args)
            title(sim, 'Toolhead: not saved')
            nothing(sim, args)
        sim.step('_JKS_CAL_MMU_HEARD PART=clean U=0 WHY="Not homed. Use MMU_HOME"')
        sim.require('It said: Not homed. Use MMU_HOME', 'the reason, without the console')
        # not in a print
        p['print_stats']['state'] = 'printing'
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_CAL_MMU_HEARD U=0 PART=clean E2N=70 S2N=60')
        nothing(sim, 'in a print')
        if sv['jks_mmu_head']:
            err('[MMU toolhead v%d] saved in a print' % v)
        # nobody measured: the start sends nothing. An old "I have copied them" still counts
        sim, p, conf, head, sv = fresh()
        sim.step('_JKS_MMU_HEAD_APPLY')
        nothing(sim, 'nothing kept')
        sv['jks_mmu_kept'] = ['toolhead0']
        sim.step('_JKS_CAL_MMU')
        if not any('Toolhead distances (done)' in n for n in names_of(sim)):
            err('[MMU toolhead v%d] copied by hand before: %s' % (v, names_of(sim)))
        # two units
        sim, p, conf, head, sv = fresh(units=2)
        if v == 4:
            p['configfile']['settings'].update({'mmu_unit unit1': {'toolhead': 'Second'}, 'mmu_toolhead second': {'toolhead_extruder_to_nozzle': 50.0}})
        p['mmu']['gate'] = 4
        sim.step('_JKS_CAL_MMU_DO STEP=toolhead U=1')
        press(sim, '1. Clean nozzle, right after a cold pull')
        sim.step('_JKS_CAL_MMU_HEARD PART=clean U=1 E2N=55.5 S2N=44.4')
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_MMU_HEAD_APPLY')
        sim.require('toolhead_extruder_to_nozzle=55.5', 'second unit')
        if v == 4:
            sim.require('UNIT=1', 'second unit')
        if set(sv['jks_mmu_head']) != {'v3' if v == 3 else 'Second'}:
            err('[MMU toolhead v%d] two units: %s' % (v, sv['jks_mmu_head']))

    for v in (3, 4):
        # selector
        sim, p = make(v)
        sim.step('_JKS_CAL_MMU')
        press(sim, '1. Selector (gate positions)')
        nothing(sim, 'only explains')
        press(sim, 'Motors off')
        sim.require('MMU_MOTORS_OFF', 'the selector can be moved by hand')
        press(sim, 'Measure every gate')
        sim.require('MMU_CALIBRATE_SELECTOR AUTO=1', 'automatic')
        sim.step('_JKS_CAL_MMU_DO STEP=selector')
        press(sim, 'It stands at gate 0')
        sim.require('MMU_CALIBRATE_SELECTOR GATE=0', 'first gate by hand')
        press(sim, 'It stands at gate 3')
        sim.require('MMU_CALIBRATE_SELECTOR GATE=3 EXTRAPOLATE=1', 'last gate, and all in between')
        # gear
        sim.step('_JKS_CAL_MMU')
        press(sim, '2. Gear (feed 100mm and measure)')
        press(sim, 'Go to gate 0')
        sim.require('MMU_HOME', 'homes when needed')
        sim.require('MMU_SELECT GATE=0', 'gate 0')
        press(sim, 'Feed 20mm')
        sim.require('MMU_TEST_MOVE MOVE=20 GRIP=1', 'feeds a bit')
        press(sim, 'Feed 100mm')
        sim.require('MMU_TEST_MOVE MOVE=100 GRIP=1', 'feeds 100')
        for b in ('+1', '+1', '+0.1', '+0.1', '-0.1', '+10', '-10'):
            press(sim, b)
            nothing(sim, 'only counts')
        press(sim, 'Save 102.1 mm')
        sim.require('MMU_CALIBRATE_GEAR LENGTH=100 MEASURED=102.1', 'the measured length')
        press(sim, 'Check it')
        sim.require('Feed 100mm', 'once more')
        for typed in ('0', '-5', '9999', 'abc'):
            sim.out.clear(); sim.log.clear()
            sim.step('_JKS_CAL_MMU_GEAR MM=%s SAVE=1' % typed)
            nothing(sim, 'typed ' + typed)
        # toolhead
        sim.step('_JKS_CAL_MMU')
        press(sim, '5. Toolhead distances')
        for b, c in (('1. Clean nozzle, right after a cold pull', 'CLEAN'), ('2. Used nozzle, with the leftover in it', 'DIRTY'), ('3. Cutter, hold the blade in by hand', 'CUT')):
            sim.step('_JKS_CAL_MMU_DO STEP=toolhead')
            press(sim, b)
            sim.require('MMU_CALIBRATE_TOOLHEAD %s=1' % c, 'toolhead')
        # the rest
        p['mmu']['encoder'] = {'encoder_pos': 0}
        for st, b, c in (('encoder', 'Measure it', 'MMU_CALIBRATE_ENCODER'), ('gates', 'Run it', 'MMU_CALIBRATE_GATES ALL=1' if v == 3 else 'MMU_CALIBRATE_GATE ALL=1')):
            sim.step('_JKS_CAL_MMU_DO STEP=' + st)
            press(sim, b)
            sim.require(c, st)
        # nothing moves in a print, with filament in, or with Happy Hare off
        parts = ['selector GO=off', 'selector GO=auto', 'selector GO=first', 'selector GO=last', 'gear GO=gate', 'gear GO=bit', 'gear GO=feed', 'toolhead GO=clean', 'gates', 'bowden GO=sensor', 'bowden GO=bump', 'bowden GO=hand']
        for what, obj, key, val in (('in a print', 'print_stats', 'state', 'printing'), ('paused', 'print_stats', 'state', 'paused'),
                                    ('loaded', 'mmu', 'filament_pos', 10), ('switched off', 'mmu', 'enabled', False)):
            was, p[obj][key] = p[obj][key], val
            sim.out.clear(); sim.log.clear()
            for part in parts:
                sim.step('_JKS_CAL_MMU_RUN STEP=' + part)
            if obj == 'print_stats':
                sim.step('_JKS_CAL_MMU_GEAR MM=101 SAVE=1')
            nothing(sim, what)
            p[obj][key] = was
        # no toolhead sensor, no cutter, or a blade before the extruder
        for name, sensors, kw, cut in (('no sensor', {}, {}, None), ('sensor off', {'toolhead': None}, {}, None), ('no cutter', {'toolhead': False}, {'tip': '_MMU_FORM_TIP'}, False),
                                       ('blade before', {'toolhead': False}, {'cutter_before_extruder': True}, False), ('no macro', {'toolhead': False}, {'tip': 'NOT_THERE'}, False)):
            sim, p = make(v, **kw)
            p['mmu']['sensors'], p['mmu']['gate'] = sensors, 0
            sim.step('_JKS_CAL_MMU_DO STEP=toolhead')
            labels = [b[0] for b in p['gcode_macro _JKS_UI']['buttons']]
            if len(labels) != (1 if cut is None else 3):
                err('[MMU cal v%d] %s: %s' % (v, name, labels))
        # a changer without a selector has no button that can only fail
        for kind in ('VirtualSelector', 'MacroSelector') + (('IndexedSelector',) if v == 3 else ()):
            sim, p = make(v, kind)
            sim.step('_JKS_CAL_MMU_DO STEP=selector')
            sim.require('no selector to calibrate', kind)
            if len(p['gcode_macro _JKS_UI']['buttons']) != 1:
                err('[MMU cal v%d] %s has buttons that fail' % (v, kind))
            sim.out.clear(); sim.log.clear()
            for go in ('off', 'auto', 'first', 'last', 'quick', 'angle A=20', 'here A=20', 'index'):
                sim.step('_JKS_CAL_MMU_RUN STEP=selector GO=' + go)
            if [l for l in sim.log if l.startswith('MMU_CAL')]:
                err('[MMU cal v%d] %s calibrates nothing: %s' % (v, kind, sim.log))
        selectors(v)
        toolhead(v)
        # two units: asks which one, and says so in every command
        sim, p = make(v, units=2)
        sim.step('_JKS_CAL_MMU_DO STEP=selector')
        press(sim, '1: unit1')
        press(sim, 'Motors off')
        press(sim, 'It stands at gate 4')
        press(sim, 'It stands at gate 7')
        sim.require('MMU_CALIBRATE_SELECTOR GATE=7 EXTRAPOLATE=1 UNIT=1', 'the second unit')
        sim.step('_JKS_CAL_MMU_DO STEP=gear U=1')
        press(sim, 'Go to gate 4')
        press(sim, 'Feed 100mm')
        press(sim, '-1')
        press(sim, 'Save 99.0 mm')
        sim.require('MEASURED=99.0', 'the second unit')
        sim.step('_JKS_CAL_MMU_DO STEP=toolhead U=1')
        press(sim, '1. Clean nozzle, right after a cold pull')
        guide(v)
    # an old Happy Hare that says nothing about its units
    sim, p = make(3)
    p['mmu_machine'] = {}
    sim.step('_JKS_CAL_MMU_DO STEP=selector')
    press(sim, 'It stands at gate 3')
    # and no Happy Hare at all
    del p['mmu']
    for st in ('selector', 'gear', 'toolhead', 'encoder', 'nonsense', ''):
        sim.step('_JKS_CAL_MMU_DO STEP=' + st)
        sim.step('_JKS_CAL_MMU_RUN STEP=%s GO=auto' % st)
    sim.step('_JKS_CAL_MMU_GEAR SAVE=1')


def scenario_first_check(macros, delayed):
    """JKS_FIRST_CHECK on printers with one thing wrong each."""
    def run(name, kin='cartesian', flip=(), swap=False, wrong=None, setup=None, probe='probe', extra=None, start=None):
        """A printer that answers like a person would. Returns (sim, p, popups seen when it stopped, order of the parts)."""
        s = {'printer': {'kinematics': kin, 'max_velocity': 300, 'max_accel': 3000}, 'extruder': {'nozzle_diameter': 0.4, 'max_temp': 250},
             'heater_bed': {'max_temp': 110}, 'fan': {}, 'force_move': {'enable_force_move': True}, 'save_variables': {},
             'stepper_x': {'endstop_pin': '^PC0', 'position_endstop': 0.0, 'position_max': 235.0},
             'stepper_y': {'endstop_pin': '^PC1', 'position_endstop': 235.0, 'position_max': 235.0},
             'stepper_z': {'endstop_pin': 'probe:z_virtual_endstop', 'position_min': -2.0, 'position_max': 250.0}, 'stepper_z1': {}}
        if probe:
            s[probe] = {}
        if kin == 'delta':
            for a, b in zip('xyz', 'abc'):
                s['stepper_' + b] = dict(s.pop('stepper_' + a), endstop_pin='^P' + b)
            s.pop('stepper_z1')
        s.update(extra or {})
        for k in [k for k, v in s.items() if v is None]:
            del s[k]
        p = printer_base(s, (235, 235, 250))
        p['print_stats']['state'] = 'standby'
        p['heaters'] = {'available_heaters': ['extruder', 'heater_bed'], 'available_sensors': []}
        p['extruder']['temperature'], p['heater_bed']['temperature'] = 21.0, 20.0
        names = [k[8:] for k in s if k.startswith('stepper_') and s[k].get('endstop_pin')]
        p['query_endstops'] = {'last_query': {n: 0 for n in names}}
        p['probe'], p['fan'] = {'last_query': False, 'last_z_result': 0.0}, {'speed': 0.0}
        p['toolhead']['homed_axes'] = ''
        if start:
            p['save_variables']['variables']['jks_first_good'] = start
        if setup:
            setup(p)
        rest, calm = dict(p['query_endstops']['last_query']), p['probe']['last_query']
        sim = Sim(macros, delayed, p, 'First check ' + name)
        sim.autotick = False
        sim.step('_JKS_DETECT')
        fc = p['gcode_macro JKS_FIRST_CHECK']
        heat = {'extruder': 'extruder', 'heater_bed': 'heater_bed'}
        if wrong == 'heaters':
            heat = {'extruder': 'heater_bed', 'heater_bed': 'extruder'}
        press = {n: n for n in names}
        if wrong == 'switches':
            press.update(x='y', y='x')
        sim.step('JKS_FIRST_CHECK')
        sim.step('_JKS_FC_START')
        order = [] if start else ['temps']
        for _ in range(900):
            if '_JKS_FC_NEXT' in sim.timers:
                sim.fire('_JKS_FC_NEXT')
                continue
            if not fc['running'] or any('prompt_begin Not right yet' in o or 'prompt_begin Still warm' in o for o in sim.out[-12:]):
                order += [k for k in fc['steps'][:1] if fc['running'] and order[-1:] != [k]]
                break
            part = fc['steps'][0]
            what, _, who = part.partition(':')
            if not order or order[-1] != part:
                order.append(part)
            if '_JKS_FC_TICK' in sim.timers:
                if what == 'heat' and wrong != 'cold':
                    p[heat[who]]['temperature'] += 1.0
                if what == 'end' and fc['ticks'] >= 2 and wrong != 'asleep':
                    p['query_endstops']['last_query'][press[who]] = 1
                if what == 'probe' and fc['ticks'] >= 2:
                    p['probe']['last_query'] = True
                sim.fire('_JKS_FC_TICK')
                if part not in fc['steps']:
                    p['query_endstops']['last_query'], p['probe']['last_query'] = dict(rest), calm
                    p['extruder']['temperature'], p['heater_bed']['temperature'] = 21.0, 20.0
                continue
            sim.log.clear()
            if what == 'dir':
                sim.step('_JKS_FC_MOVE AXIS=' + who)
                go = [l for l in sim.log if l.startswith('G1 ')]
                if go != ['G1 %s%d F%d' % (who, 5 if who == 'Z' else 10, 300 if who == 'Z' else 1200)]:
                    err('[First check %s] moved %s' % (name, go))
                f = {'x': 1, 'y': 1, 'z': 1}
                f.update((k, -1) for k in flip)
                if who == 'Z':
                    way = 'apart' if f['z'] > 0 else 'closer'
                elif kin == 'corexy':
                    a, b = (1, 1) if who == 'X' else (1, -1)           # what each driver is told
                    a, b = a * f['x'], b * f['y']
                    if swap:
                        a, b = b, a
                    dx, dy = a + b, a - b
                    way = 'right' if dx > 0 else 'left' if dx < 0 else 'back' if dy > 0 else 'front'
                else:
                    real = ('Y' if who == 'X' else 'X') if swap else who
                    way = ('right' if f[who.lower()] > 0 else 'left') if real == 'X' else ('back' if f[who.lower()] > 0 else 'front')
                sim.step('_JKS_FC_WAY AXIS=%s WAY=%s' % (who, way))
            elif what == 'home':
                sim.step('_JKS_FC_HOME AXIS=' + who)
                sim.step('_JKS_FC_GOOD')
            else:
                sim.step('_JKS_FC_GOOD')
        return sim, p, order

    parts = ['temps', 'heat:extruder', 'heat:heater_bed', 'fan', 'end:x', 'end:y', 'probe', 'buzz:extruder', 'buzz:stepper_x', 'buzz:stepper_y',
             'buzz:stepper_z', 'buzz:stepper_z1', 'dir:X', 'dir:Y', 'dir:Z', 'home:X', 'home:Y', 'home:Z']
    for kin in ('cartesian', 'corexy'):
        sim, p, order = run(kin, kin)
        sim.require('First check: all good', 'everything is right')
        if sorted(order) != sorted(parts) or order[-6:] != parts[-6:] or 'hw' not in p['save_variables']['variables'].get('jks_cal_done', []):
            err('[First check %s] parts: %s' % (kin, order))
        sim.require('It goes to the left of the bed', 'X end')
        sim.require('It goes to the back of the bed', 'Y end')
    sim, p, order = run('delta', 'delta')
    if any(o.startswith(('dir', 'home')) for o in order) or 'end:a' not in order or not sim.saw('of this kind of printer are for you'):
        err('[First check delta] %s' % order)
    for name, kw, want, at in (
            ('temp', {'setup': lambda p: p['extruder'].update(temperature=-14.0)}, 'A sensor that reads far off', 'temps'),
            ('warm', {'setup': lambda p: p['heater_bed'].update(temperature=60.0)}, 'Still warm', 'temps'),
            ('heaters', {'wrong': 'heaters'}, 'heater_bed went up 8C, extruder 0C', 'heat:extruder'),
            ('cold', {'wrong': 'cold'}, 'its sensor did not go up', 'heat:extruder'),
            ('switches', {'wrong': 'switches'}, 'You pressed X, but this one changed: Y', 'end:x'),
            ('nobody presses', {'wrong': 'asleep'}, 'I waited 40 seconds', 'end:x'),
            ('switch the other way round', {'setup': lambda p: p['query_endstops']['last_query'].update(x=1)}, 'pressed while nobody touches it', 'end:x'),
            ('probe the other way round', {'setup': lambda p: p['probe'].update(last_query=True)}, 'feels something while nothing is there', 'probe'),
            ('no force_move', {'extra': {'force_move': None}}, 'enable_force_move: True', 'dir:X')):
        sim, p, order = run(name, **kw)
        sim.require(want, name)
        if order[-1:] != [at] or any(o.startswith('home') for o in order) or any(l.startswith('G28') for l in sim.log):
            err('[First check %s] stopped at %s' % (name, order[-1:]))
        if 'TURN_OFF_HEATERS' not in sim.log and name != 'warm':
            err('[First check %s] heaters stay on' % name)
    # every wrong motor wiring: following the advice has to end with everything right
    for kin in ('cartesian', 'corexy'):
        for bits in range(8):
            flip, swap = {k for i, k in enumerate('xy') if bits >> i & 1} | ({'z'} if bits == 1 else set()), bool(bits & 4)
            for turn in range(8):
                sim, p, order = run('%s %d' % (kin, bits), kin, flip=flip, swap=swap, start=parts[:12])
                if sim.saw('First check: all good'):
                    break
                if any(o.startswith('home') for o in order):
                    err('[First check] homes with a wrong direction')
                m = [k for k in 'xyz' if sim.saw('Turn stepper_%s around' % k)]
                if sim.saw('Turn both stepper_x and stepper_y'):
                    m = ['x', 'y']
                flip ^= set(m)
                if sim.saw('motors of X and Y are swapped'):
                    swap = not swap
            else:
                err('[First check] %s, wiring %d: the advice never ends' % (kin, bits))
    sim, p, order = run('bltouch', probe='bltouch')
    sim.require('Did the pin of the probe come down?', 'bltouch')
    # Stop, and going on later
    sim, p, order = run('resume', start=parts[:4])
    if order[0] != 'end:x':
        err('[First check] did not go on where it was: %s' % order[:2])
    sim.step('JKS_FIRST_CHECK NEW=1')
    sim.step('_JKS_FC_START')
    if p['gcode_macro JKS_FIRST_CHECK']['running'] is not True or p['gcode_macro JKS_FIRST_CHECK']['steps'][0] != 'heat:extruder':
        err('[First check] NEW=1 did not start again: %s' % p['gcode_macro JKS_FIRST_CHECK']['steps'][:2])
    sim.fire('_JKS_FC_NEXT')
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.fire('_JKS_FC_TICK')
    if p['gcode_macro JKS_FIRST_CHECK']['running'] or 'TURN_OFF_HEATERS' in sim.log or 'M84' in sim.log:
        err('[First check] touched a print: %s' % sim.log)
    sim.out.clear()
    sim.step('JKS_FIRST_CHECK')
    sim.require('not during a print', 'no start in a print')


def scenario_cooldown(macros, delayed):
    """Slow bed cooldown after ABS, straight off after PLA, cancelled by a new print."""
    s = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4, 'min_extrude_temp': 170,
         'max_extrude_only_distance': 50.0}, 'heater_bed': {}, 'pause_resume': {}, 'save_variables': {}}
    p = printer_base(s)
    sim = Sim(macros, delayed, p, 'Cooldown')
    sim.step('_JKS_DETECT')
    st = p['gcode_macro _JKS_STATE']
    # ABS: bed 100 -> 90, then 80 ... off below 50
    st['job'] = dict(st.get('job') or {}, material='ABS')
    p['heater_bed']['target'] = 100.0
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_END')
    p['print_stats']['state'] = 'complete'
    sim.require('HEATER=heater_bed TARGET=90', 'first step down')
    sim.require('cooling the bed slowly so ABS', 'tells the user')
    if p['gcode_macro _JKS_COOLDOWN']['target'] != 90:
        err('[cooldown] target not stored: %s' % p['gcode_macro _JKS_COOLDOWN'])
    sim.step('JKS')
    sim.require('Stop slow cooldown (bed at 90C)', 'menu stop button')
    for t in (80, 70, 60, 50):
        sim.fire('_JKS_COOLDOWN_TICK')
        sim.require('HEATER=heater_bed TARGET=%d' % t, 'step to %d' % t)
    sim.fire('_JKS_COOLDOWN_TICK')
    sim.require('slow cooldown done', 'finishes below 50')
    if p['gcode_macro _JKS_COOLDOWN']['target'] != 0 or '_JKS_COOLDOWN_TICK' in sim.timers:
        err('[cooldown] did not finish cleanly')
    # PLA: no slow cooldown
    st['job'] = dict(st['job'], material='PLA')
    p['heater_bed']['target'] = 60.0
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_END')
    if sim.saw('_JKS_COOLDOWN FROM') or '_JKS_COOLDOWN_TICK' in sim.timers:
        err('[cooldown] PLA should not cool slowly')
    # setting off: ABS goes straight off
    p['gcode_macro _JKS_SETTINGS']['slow_cooldown'] = 'off'
    st['job'] = dict(st['job'], material='ASA')
    p['heater_bed']['target'] = 100.0
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_END')
    if sim.saw('_JKS_COOLDOWN FROM'):
        err('[cooldown] slow_cooldown off was ignored')
    # a new print cancels a running cooldown
    p['gcode_macro _JKS_SETTINGS']['slow_cooldown'] = 'auto'
    p['heater_bed']['target'] = 100.0
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_END')
    sim.require('_JKS_COOLDOWN FROM=100', 'ASA cools slowly on auto')
    p['print_stats']['state'] = 'printing'
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4')
    if '_JKS_COOLDOWN_TICK' in sim.timers or p['gcode_macro _JKS_COOLDOWN']['target'] != 0:
        err('[cooldown] a new print did not cancel the cooldown')
    # stop from the menu
    st['job'] = dict(st['job'], material='ASA')
    p['heater_bed']['target'] = 100.0
    sim.step('_JKS_PRINT_END')
    p['print_stats']['state'] = 'complete'
    sim.step('_JKS_COOLDOWN STOP=1')
    sim.require('slow cooldown stopped', 'stop button')


def scenario_yumi_ideas(macros, delayed):
    """Nozzle change, probe accuracy, M420 (needs the slicer aliases)."""
    s = {'printer': {'kinematics': 'cartesian', 'max_velocity': 300, 'max_accel': 3000},
         'extruder': {'nozzle_diameter': 0.4, 'min_extrude_temp': 170, 'max_extrude_only_distance': 50.0, 'max_temp': 300},
         'heater_bed': {}, 'bltouch': {'x_offset': -30.0, 'y_offset': 0.0}, 'pause_resume': {}, 'save_variables': {},
         'bed_mesh': {'mesh_min': (30.0, 30.0), 'mesh_max': (190.0, 190.0)}}
    p = printer_base(s, (220, 220, 250))
    p['print_stats']['state'] = 'standby'
    p['probe'] = {'last_z_result': 0.0, 'last_query': False}
    sim = Sim(macros, delayed, p, 'Yumi ideas')
    sim.step('_JKS_DETECT')
    # nozzle change
    sim.step('JKS')
    sim.step('_JKS_MENU_GROUP GROUP=filament')
    sim.require('Change nozzle (hot swap)', 'menu button')
    sim.step('_JKS_NOZZLE_SWAP')
    sim.require('Unload, then heat to 240C', 'PLA swaps at 240')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_NOZZLE_SWAP STEP=go UNLOAD=1 TEMP=240')
    sim.require('JKS_UNLOAD TEMP=210', 'unloads at the material temperature')
    sim.require('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=240', 'heats for the swap')
    sim.require('prompt_begin Change nozzle - heating', 'heating popup')
    if sim.saw('TEMPERATURE_WAIT SENSOR=extruder MINIMUM=237'):
        err('[nozzle] heat-up must not block the Cancel button')
    p['extruder']['temperature'] = 239.0
    sim.fire('_JKS_NOZZLE_SWAP_HEAT')
    sim.require('prompt_begin Change nozzle - swap it now', 'swap popup once hot')
    sim.step('_JKS_NOZZLE_SWAP STEP=done')
    sim.require('prompt_begin Nozzle size (step 1 of 3)', 'asks for the new nozzle')
    if p['extruder']['target'] != 0:
        err('[nozzle] heater left on after Done')
    sim.step('_JKS_SET_NOZZLE DIAMETER=0.6 ASK_TYPE=1')
    sim.step('_JKS_SET_NOZZLE TYPE=hardened_steel ASK_STYLE=1')
    sim.step('_JKS_SET_NOZZLE STYLE=standard')
    sim.require('prompt_begin Change nozzle - nearly done', 'Z offset reminder after the style')
    if p['gcode_macro _JKS_NOZZLE_SWAP']['active']:
        err('[nozzle] swap still marked active')
    sim.step('_JKS_NOZZLE_SWAP STEP=go TEMP=240')
    sim.step('_JKS_NOZZLE_SWAP STEP=cancel')
    if p['extruder']['target'] != 0 or '_JKS_NOZZLE_SWAP_HEAT' in sim.timers:
        err('[nozzle] cancel left the heater or the watch on')
    # probe accuracy
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PROBE_ACC')
    sim.require('G1 X140.00 Y110.00', 'probe (not nozzle) over the middle')
    if sim.log.count('PROBE') != 10:
        err('[probe acc] expected 10 probes, got %d' % sim.log.count('PROBE'))
    sim.require('prompt_begin Probe accuracy - result', 'result popup')
    sim.require('range 0.0000 mm', 'range shown')
    sim.require('Excellent', 'verdict')
    # M420
    p['bed_mesh'] = {'profiles': {'default': {}}}
    sim.step('M420 S1')
    sim.require('BED_MESH_PROFILE LOAD=default', 'M420 S1 loads the mesh')
    sim.step('M420 S0')
    sim.require('BED_MESH_CLEAR', 'M420 S0 clears')


def scenario_motors(macros, delayed):
    """Per-motor speed test: cartesian, CoreXY with AWD, delta with and without force_move."""
    def run(settings, size, label, delta=False):
        p = printer_base(settings, size, delta=delta)
        p['print_stats']['state'] = 'standby'
        p['save_variables'] = {'variables': {}}
        sim = Sim(macros, delayed, p, label)
        sim.step('_JKS_DETECT')
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_CAL_MOTOR_MENU')
        return p, sim
    base = {'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}}
    # cartesian bed-slinger
    s = dict(base, printer={'kinematics': 'cartesian', 'max_velocity': 300, 'max_accel': 3000}, stepper_x={}, stepper_y={}, stepper_z={})
    p, sim = run(s, (220, 220, 250), 'Motors cartesian')
    sim.require('X motor|_JKS_CAL_SPEED_MARK VELOCITY=300 ACCEL=3000 PATH=x', 'X motor offered')
    sim.require('PATH=y', 'Y motor offered')
    if sim.saw('alone'):
        err('[motors] AWD offered on a single-motor printer')
    sim.step('_JKS_CAL_SPEED_MARK VELOCITY=300 ACCEL=3000 PATH=y LABEL=Y_motor')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_SPEED_RUN')
    n = sum(1 for l in sim.log if l.startswith('G1 X110.0 Y210.0'))
    if n != 10:
        err('[motors] Y shuttle should run 10 times, ran %d: %s' % (n, sim.log[:12]))
    sim.require('prompt_begin Is it back on the mark?', 'asks after one motor')
    sim.step('_JKS_CAL_SPEED_RESULT OK=0')
    sim.require('The y motor lost its place', 'names the motor')
    sim.require('PATH=y', 'retry keeps the motor')
    if p['save_variables']['variables'].get('jks_speed_ok'):
        err('[motors] one motor passing must not save the whole-printer result')
    # CoreXY AWD with separate enable pins (Chris)
    s = dict(base, printer={'kinematics': 'corexy', 'max_velocity': 600, 'max_accel': 25000},
             stepper_x={'enable_pin': '!PC1'}, stepper_x1={'enable_pin': '!PC2'},
             stepper_y={'enable_pin': '!PC3'}, stepper_y1={'enable_pin': '!PC4'}, stepper_z={})
    p, sim = run(s, (393, 388, 380), 'Motors AWD')
    sim.require('Motor A (stepper_x)', 'motor A')
    sim.require('stepper_x1 alone', 'AWD partner test')
    sim.require('PATH=b ONLY=stepper_y1', 'AWD B side')
    sim.step('_JKS_CAL_SPEED_MARK VELOCITY=600 ACCEL=25000 PATH=a ONLY=stepper_x1 LABEL=stepper_x1')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_SPEED_RUN')
    sim.require('SET_STEPPER_ENABLE STEPPER=stepper_x ENABLE=0', 'partner off')
    sim.require('SET_STEPPER_ENABLE STEPPER=stepper_x ENABLE=1', 'partner back on')
    if sim.saw('STEPPER=stepper_x1 ENABLE=0') or sim.saw('STEPPER=stepper_y ENABLE=0'):
        err('[motors] switched off the wrong motor')
    if not any(l.startswith('G1 X') and 'F36000' in l for l in sim.log):
        err('[motors] diagonal shuttle missing')
    sim.require('prompt_begin Is it back on the mark?', 'asks after the AWD test')
    # same pins: no AWD option
    s['stepper_x1'] = {'enable_pin': 'PC1'}
    p, sim = run(s, (393, 388, 380), 'Motors shared enable')
    if sim.saw('stepper_x1 alone'):
        err('[motors] shared enable pin - switching one off switches both')
    # delta: needs force_move
    s = dict(base, printer={'kinematics': 'delta', 'max_velocity': 300, 'max_accel': 3000}, stepper_a={}, stepper_b={}, stepper_c={})
    p, sim = run(s, (200, 200, 300), 'Motors delta', delta=True)
    sim.require('enable_force_move: True', 'delta explains force_move')
    s['force_move'] = {'enable_force_move': True}
    p, sim = run(s, (200, 200, 300), 'Motors delta fm', delta=True)
    sim.require('Tower B (stepper_b)', 'delta towers offered')
    sim.step('_JKS_CAL_SPEED_MARK VELOCITY=300 ACCEL=3000 PATH=tower ONLY=stepper_c LABEL=Tower_C')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_SPEED_RUN')
    if sim.log.count('FORCE_MOVE STEPPER=stepper_c DISTANCE=-20 VELOCITY=300.0 ACCEL=3000.0') != 10:
        err('[motors] tower shuttle wrong: %s' % [l for l in sim.log if 'FORCE' in l][:3])
    sim.require('prompt_begin Is it back on the mark?', 'asks after a tower')


def scenario_help(macros, delayed):
    """JKS_HELP reads the macro descriptions from configfile, like Klipper does."""
    cp = load()
    st = {'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4}}
    for sec in cp.sections():
        if sec.lower().startswith('gcode_macro '):
            st[sec.lower()] = {'description': cp.get(sec, 'description', fallback='')}
    p = printer_base(st)
    sim = Sim(macros, delayed, p, 'Help')
    sim.step('JKS_HELP')
    sim.require('JKS_LOAD / JKS_UNLOAD', 'short list')
    sim.step('JKS_HELP ALL=1')
    sim.require('_JKS_TUNE_MENU', 'ALL lists hidden commands')
    if sim.saw('_JKS_TUNE - '):
        err('[help] Internal commands should not be listed')
    sim.out.clear()
    sim.step('JKS_HELP FIND=tune')
    sim.require('_JKS_TUNE_MENU', 'search by word')
    sim.out.clear()
    sim.step('JKS_HELP FIND=JKS_OUSE')
    sim.require('did you mean', 'typo search')
    sim.require('JKS_PAUSE', 'ouse finds pause')
    if not any(o.split(chr(10))[1:2] and o.split(chr(10))[1].startswith('JKS_PAUSE ') for o in sim.out):
        err('[help] the closest match JKS_PAUSE should be listed first: %s' % sim.out)
    sim.out.clear()
    sim.step('JKS_HELP FIND=zzqq')
    sim.require('nothing matches ZZQQ', 'no match')


def scenario_bug_report(macros, delayed):
    """JKS_BUG_REPORT saves the diagnostics and prints a filled-in GitHub link with no private details."""
    p = printer_base({'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4},
                      'save_variables': {}})
    sim = Sim(macros, delayed, p, 'Bug report')
    sim.step('_JKS_DETECT')
    sim.step('JKS_BUG_REPORT WHAT="purge line too short"')
    sim.require('==== JKS diagnostics', 'diagnostics run first')
    sim.require('/issues/new?template=bug_report.yml', 'issue form link')
    sim.require('jks_version=0.7.19-macro', 'version in the link')
    sim.require('title=%5Bbug%5D%20purge%20line%20too%20short', 'title is encoded')
    sim.require('engine_version=not%20running', 'Engine not running is said')
    sim.require('Copy the', 'no Engine: copy the block')
    sim.out.clear()
    sim.step('_JKS_ENGINE_HELLO VERSION=0.3.0 FEATURES=diagnostics')
    sim.step('JKS_BUG_REPORT')
    sim.require('engine_version=0.3.0', 'Engine version in the link')
    sim.require('Attach the diagnostics file', 'Engine: attach the file')
    if not sim.saw("REMOTE jks_engine {'action': 'diagnostics'"):
        err('[bug report] Engine was not asked to save the file: %s' % sim.log)


def scenario_limits(macros, delayed):
    """What a robot pressing random buttons (check_buttons.py) found: too hot, a menu that changes a running test, missing sections."""
    base = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4, 'max_temp': 260, 'filament_diameter': 1.75},
            'heater_bed': {'max_temp': 100}, 'save_variables': {}, 'pause_resume': {}}

    def new(label, **more):
        p = printer_base(dict(base, **more), (300, 300, 300))
        p['print_stats']['state'] = 'standby'
        p['toolhead']['homed_axes'] = 'xyz'
        sim = Sim(macros, delayed, p, 'Limits: ' + label)
        p['gcode_macro _JKS_STATE'].update({'phase': 'idle', 'stage': ''})       # the one before may still be starting
        sim.step('_JKS_DETECT')
        sim.log.clear()
        sim.out.clear()
        return p, sim

    def refused(sim, line, why):
        try:
            sim.run(line)
        except Abort as e:
            if why not in str(e):
                err('[%s] %s: expected %r, got %s' % (sim.label, line, why, e))
            if any(q.startswith(('SET_HEATER', 'M109', 'M190', 'G28')) for q in sim.log):
                err('[%s] %s: it moved or heated first' % (sim.label, line))
        else:
            err('[%s] %s was not refused' % (sim.label, line))

    p, sim = new('unload')
    sim.step('JKS_UNLOAD MATERIAL=PC')
    sim.require('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=255', 'PC on a 260C hotend unloads at 255')
    sim.require('this hotend stops at 260C', 'and it says so')
    for line, why in (('_JKS_PRINT_START EXTRUDER_TEMP=280 BED_TEMP=60 FILAMENT_TYPE=PLA', 'nozzle at 280C'),
                      ('_JKS_PRINT_START EXTRUDER_TEMP=220 BED_TEMP=110 FILAMENT_TYPE=PLA', 'bed at 110C')):
        p, sim = new('print start')
        refused(sim, line, why)
    p, sim = new('print start at the limit')
    sim.step('_JKS_PRINT_START EXTRUDER_TEMP=260 BED_TEMP=100 FILAMENT_TYPE=PLA')
    p, sim = new('print start, nothing sent')
    sim.step('_JKS_PRINT_START FILAMENT_TYPE=PC')
    job = p['gcode_macro _JKS_STATE']['job']
    if job['ext'] != 255 or job['bed'] != 95:
        err('[Limits] JKS own temperatures: expected 255 and 95, got %s and %s' % (job['ext'], job['bed']))
    p, sim = new('soak menu')
    sim.step('_JKS_CAL_SOAK MATERIAL=ABS')
    sim.require('TEMP=95', 'the soak test stays under max_temp of the bed')
    p, sim = new('max flow')
    sim.step('_JKS_CAL_MAX_FLOW MATERIAL=PC')
    if p['gcode_macro _JKS_CAL']['temp'] != 255:
        err('[Limits] max flow test at %s, expected 255' % p['gcode_macro _JKS_CAL']['temp'])
    # what the real Klipper found (check_klipper.py): a file that ends by itself while Cancel or Pause is pressed
    for at, ended in ((500, False), (1000, True), (1001, True)):
        p, sim = new('the very end', virtual_sdcard={})
        p['virtual_sdcard'] = {'file_path': '/x/a.gcode', 'file_position': at, 'file_size': 1000, 'progress': at / 1000.0}
        p['print_stats']['state'] = 'printing'
        sim.step('JKS_PAUSE')
        if ('PAUSE' in sim.log or '_JKS_BASE_PAUSE' in sim.log) == ended:
            err('[Limits] pause with the file at %d of 1000: %s' % (at, sim.log[:4]))
        p, sim = new('the very end', virtual_sdcard={})
        p['virtual_sdcard'] = {'file_path': '/x/a.gcode', 'file_position': at, 'file_size': 1000, 'progress': at / 1000.0}
        p['print_stats']['state'] = 'printing'
        sim.step('JKS_CANCEL_PRINT')
        if ('CANCEL_PRINT' in sim.log or '_JKS_BASE_CANCEL_PRINT' in sim.log) == ended:
            err('[Limits] cancel with the file at %d of 1000: %s' % (at, sim.log[-4:]))
        sim.require('TURN_OFF_HEATERS', 'cancel at the end still switches off')
    # and a paper test that is still open
    for what, on in (('manual_probe', True), ('bed_screws', True), ('manual_probe', False)):
        for cmd in ('_JKS_PRINT_START EXTRUDER_TEMP=210 BED_TEMP=60 FILAMENT_TYPE=PLA', '_JKS_CAL_DO ACTION=z_paper'):
            p, sim = new('paper test open', probe={'x_offset': 10.0, 'y_offset': -20.0})
            p['probe'], p[what] = {}, {'is_active': on}
            sim.step(cmd)
            if ('ABORT' in sim.log) != on or on and any(q.startswith(('G28', 'M109', 'M190', 'PROBE_CAL')) for q in sim.log[:sim.log.index('ABORT')]):
                err('[Limits] %s with %s %s: %s' % (cmd, what, on, sim.log[:6]))
            if 'z_paper' in cmd:
                sim.require('G1 X140.00 Y170.00', 'the paper test starts with the probe over the middle')
    # hotter during a print stops at max_temp, and so does what a pause remembers
    p, sim = new('hotter')
    p['extruder']['target'], p['heater_bed']['target'] = 258.0, 98.0
    sim.step('_JKS_TEMP_OFFSET EXTRUDER=5 BED=5')
    sim.require('HEATER=extruder TARGET=260.0', 'nozzle +5 stops at 260')
    sim.require('HEATER=heater_bed TARGET=100.0', 'bed +5 stops at 100')
    sc = p['gcode_macro _JKS_SCALE']
    if (sc['ext_offset'], sc['bed_offset']) != (2, 2):
        err('[Limits] offsets after +5: %s and %s, expected 2 and 2' % (sc['ext_offset'], sc['bed_offset']))
    p['extruder']['target'], p['heater_bed']['target'] = 260.0, 100.0
    sim.step('_JKS_TEMP_OFFSET EXTRUDER=-5 BED=0')
    sim.require('HEATER=extruder TARGET=253.0', 'and cooler still works from there')
    sim.step('_JKS_SCALE_RESET')
    for line, want in (('_JKS_TEMP_AT_LAYER LAYER=5 TEMP=280', 'extruder stops at 260C'), ('_JKS_TEMP_AT_LAYER LAYER=5 TEMP=110 HEATER=heater_bed', 'heater_bed stops at 100C')):
        sim.step(line)
        sim.require(want, 'a planned temperature over max_temp')
    if any(q.startswith('_JKS_AT_LAYER') for q in sim.log):
        err('[Limits] a temperature over max_temp was planned')
    p, sim = new('PID')
    p['save_variables']['variables']['jks_material'] = 'PC'
    sim.step('_JKS_CAL_PID_MENU')
    sim.require('HEATER=extruder TARGET=245', 'nozzle tuning stays 15C under max_temp')
    sim.require('HEATER=heater_bed TARGET=85', 'bed tuning too')
    p, sim = new('chamber', **{'heater_generic chamber': {'max_temp': 70}})
    p['heater_generic chamber'] = {'temperature': 25.0, 'target': 0.0}
    sim.step('_JKS_CHAMBER TEMP=90')
    sim.require('TARGET=70', 'chamber stops at its max_temp')
    # opening that menu while another test prints
    p, sim = new('menu during a test')
    cal = p['gcode_macro _JKS_CAL']
    cal['running'], cal['test'], cal['vals'] = True, 'retract', [0.2, 0.4]
    sim.step('_JKS_CAL_MAX_FLOW MATERIAL=PLA')
    sim.require('not while a print or test is running', 'max flow menu during a test')
    sim.step('_JKS_CAL_MF_STEP N=1')
    if cal['test'] != 'retract' or cal['vals'] != [0.2, 0.4] or any(q.startswith('G1 E') for q in sim.log):
        err('[Limits] the max flow menu changed the test that is running')
    sim.log.clear()
    sim.step('_JKS_PARK_NOW')
    if any(q.startswith(('G0', 'G1', 'G28', 'JKS_PARK')) for q in sim.log):
        err('[Limits] Park now moved during a test')
    cal['running'] = False
    p['print_stats']['state'] = 'printing'
    sim.step('_JKS_PARK_NOW')
    if any(q.startswith(('G0', 'G1', 'G28', 'JKS_PARK')) for q in sim.log):
        err('[Limits] Park now moved during a print')
    p['print_stats']['state'] = 'standby'
    sim.step('_JKS_PARK_NOW')
    if not any(q.startswith('JKS_PARK') for q in sim.log):
        err('[Limits] Park now does nothing on an idle printer')
    sim.step('_JKS_PARK_MENU')
    sim.require('Park now|_JKS_PARK_NOW', 'the button uses the careful one')
    # a printer without [bed_mesh]
    p, sim = new('no mesh')
    p.pop('bed_mesh', None)
    sim.step('_JKS_CAL_SAVE_CONFIG NAME=pid')
    sim.require('SAVE_CONFIG', 'saving without bed_mesh')
    sim.step('_JKS_PS_MESH')
    # no heated bed: the two tests that need one say so
    s = {k: v for k, v in base.items() if k != 'heater_bed'}
    p = printer_base(dict(s, cartographer={}, **{'cartographer touch_model default': {}}), (300, 300, 300))
    p.pop('heater_bed', None)
    p['heaters']['available_heaters'] = ['extruder']
    p['cartographer'], p['probe'] = {}, {'last_z_result': 0.0, 'last_query': False}
    p['print_stats']['state'] = 'standby'
    sim = Sim(macros, delayed, p, 'Limits: no heated bed')
    sim.step('_JKS_DETECT')
    sim.step('_JKS_CAL_SOAK_GO MATERIAL=PLA TEMP=60')
    sim.require('no heated bed', 'heat soak')
    sim.step('_JKS_CAL_DRIFT_GO')
    sim.require('needs a heated bed', 'drift test')
    # Happy Hare before it reports its state, and an MMU without [pause_resume]
    s = {k: v for k, v in base.items() if k != 'pause_resume'}
    p = printer_base(dict(s, mmu_machine={}, **{'mmu_unit unit0': {}}), (300, 300, 300))
    p.pop('pause_resume', None)
    p['print_stats']['state'] = 'standby'
    p['mmu'] = {'num_gates': 2, 'enabled': True, 'tool': 0, 'gate': 0, 'filament': 'Unloaded', 'gate_material': ['PLA', 'ABS'], 'ttg_map': [0, 1],
                'gate_status': [1, 1], 'is_locked': False, 'reason_for_pause': '', 'slicer_tool_map': {'tools': {}, 'referenced_tools': []}}
    sim = Sim(macros, delayed, p, 'Limits: MMU')
    sim.step('_JKS_DETECT')
    sim.step('_JKS_MMU_PICK')
    sim.require('Gate 1 - ABS', 'gates without pause_resume')
    sim.step('_JKS_EXPORT_DIAGNOSTICS')
    sim.require('state ?', 'diagnostics while Happy Hare is still starting')
    p, sim = new('extruder test')
    p['save_variables']['variables']['jks_material'] = 'PC'
    sim.step('_JKS_CAL_EXTRUDER')
    sim.require('CMD="_JKS_CAL_EXT HEAT=255"', 'the extruder test heats to 5C under max_temp')
    # paused by someone else, loaded with JKS: the temperature of the print stays the one to go back to
    p, sim = new('load in a pause of its own')
    p['print_stats']['state'], p['pause_resume']['is_paused'], p['extruder']['target'] = 'paused', True, 235.0
    p['gcode_macro _JKS_STATE'].update({'phase': 'printing', 'pause_temp': 0.0, 'pause_reason': '', 'layer': 3})
    sim.step('JKS_LOAD MATERIAL=PLA')
    sim.require('TARGET=235.0', 'loads at the temperature of the print')
    if '_JKS_PAUSE_COOL' in sim.timers:
        err('[Limits] JKS cools the nozzle in a pause it did not start')
    p['extruder']['target'] = 0.0
    sim.step('JKS_RESUME')
    if p['extruder']['target'] != 235.0:
        err('[Limits] resume after a load: %s, not 235' % p['extruder']['target'])
    sim.step('_JKS_LAYER_HOOK LAYER=4')
    if p['gcode_macro _JKS_STATE']['pause_temp']:
        err('[Limits] the next pause would go back to an old temperature')
    # the end of a print gives back the speed limit and the speed, however it ends
    for how in ('_JKS_PRINT_END', 'JKS_CANCEL_PRINT', '_JKS_CANCELLED_OUTSIDE'):
        p, sim = new(how)
        p['gcode_macro _JKS_STATE']['phase'] = 'printing'
        p['gcode_macro _JKS_FLOW_LIMIT']['on'] = True
        p['gcode_move']['speed_factor'] = 0.7
        sim.step(how)
        sim.require('SET_VELOCITY_LIMIT VELOCITY=', 'the speed limit is given back')
        sim.require('M220 S100', 'the speed too')


def scenario_drift(macros, delayed):
    """Probe drift: scan against touch while the probe warms, and what it says about the result."""
    base = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'heater_bed': {'max_temp': 120},
            'mcu cartographer': {}, 'cartographer': {'x_offset': 0.0, 'y_offset': 37.0}, 'cartographer touch_model default': {'threshold': 1368},
            'bed_mesh': {'mesh_min': (20.0, 40.0), 'mesh_max': (345.0, 340.0), 'probe_count': (25, 25), 'zero_reference_position': (193.0, 225.0)}}

    def run(drift, rise=25.0, noise=0.0, stop_at=0, settings=base, fail=0):
        p = printer_base(dict(settings), (366, 357, 380))
        p['print_stats']['state'] = 'standby'
        p['probe'] = {'last_z_result': 0.0, 'last_query': False}
        carto = p['cartographer'] = {'scan': {'last_z_result': None}, 'touch': {'last_z_result': None}, 'mcu': {'last_sample': {'temperature': 25.0}}}
        sim = Sim(macros, delayed, p, 'Drift')
        sim.step('_JKS_DETECT')
        sim.step('_JKS_CAL_DRIFT')
        sim.step('_JKS_CAL_DRIFT_GO')
        sim.out.clear(); sim.log.clear()
        for i in range(60):
            if '_JKS_CAL_DRIFT_TICK' not in sim.timers:
                break
            warm = min(1.0, max(0, i - 2) / 15.0)
            frame = 0.15 * warm                     # the frame grows: both readings move, and that must not count
            carto['mcu']['last_sample']['temperature'] = 25.0 + rise * warm
            carto['touch']['last_z_result'] = 0.05 + frame
            carto['scan']['last_z_result'] = 0.02 + frame + drift * warm + noise * (i % 2)
            if stop_at and i == stop_at:
                p['print_stats']['state'] = 'printing'
            if fail and i == fail:
                sim.timers['_JKS_CAL_DRIFT_LOST'] = 120         # what a failed touch leaves behind
                sim.fire('_JKS_CAL_DRIFT_LOST')
                break
            sim.fire('_JKS_CAL_DRIFT_TICK')
        if p['gcode_macro _JKS_CAL_DRIFT']['running'] or '_JKS_CAL_DRIFT_TICK' in sim.timers or '_JKS_CAL_DRIFT_LOST' in sim.timers:
            err('[drift] still running at the end')
        return sim, p
    sim, p = run(0.09)
    sim.require('Probe drift: 0.09 mm', 'drift found')
    sim.require('from 25C to 50C', 'says the range')
    sim.require('_JKS_CAL_SCANNER_GO DO=warm', 'a button that fixes it')
    sim.step('_JKS_CAL_SCANNER_GO DO=warm')
    sim.require('CARTOGRAPHER_TEMPERATURE_CALIBRATE', 'and does it')
    sim.require('X193.00 Y225.00', 'touches with the nozzle in the middle')
    sim.require('X193.00 Y188.00', 'scans the same spot with the coil')
    log = [q for q in sim.log if 'heater_bed' in str(q).lower()]
    if not log or 'TARGET=90' not in str(log[0]) or 'TARGET=0' not in str(log[-1]):
        err('[drift] bed heating is not on then off: %s' % log)
    if 'drift' not in p['save_variables']['variables'].get('jks_cal_done', []):
        err('[drift] not marked as done')
    for args, want in (({'drift': 0.01}, 'Probe drift: good'), ({'drift': -0.05}, 'Probe drift: 0.05 mm'), ({'drift': 0.09, 'rise': 6}, 'not warm enough'),
                       ({'drift': 0.0, 'noise': 0.04}, 'too uneven'), ({'drift': 0.09, 'stop_at': 5}, 'because a print started'),
                       ({'drift': 0.09, 'fail': 4}, 'A touch or scan did not work')):
        sim, p = run(**args)
        sim.require(want, 'drift %s' % args)
        if 'stop_at' in args and any('heater_bed' in str(q).lower() and 'TARGET=0' in str(q) for q in sim.log):
            err('[drift] switched the bed off under a print')
    for extra, want in (({'probe_eddy_current btt_eddy': {}}, 'it needs a [temperature_probe] section'), ({}, 'needs a Cartographer')):
        s = {k: v for k, v in base.items() if 'cartographer' not in k}
        s.update(extra)
        p = printer_base(s, (300, 300, 300))
        sim = Sim(macros, delayed, p, 'Drift other')
        sim.step('_JKS_DETECT')
        sim.step('_JKS_CAL_DRIFT')
        sim.require(want, 'other probes')
        sim.step('_JKS_CAL_DRIFT_GO')
        if '_JKS_CAL_DRIFT_TICK' in sim.timers:
            err('[drift] started without a Cartographer')


def scenario_scanner(macros, delayed):
    """JKS calibrates a scanning probe itself: the right command for each make, and only a real result counts."""
    mesh = {'mesh_min': (20.0, 40.0), 'mesh_max': (280.0, 260.0), 'probe_count': (9, 9)}
    makes = {
        'carto': ({'cartographer': {'y_offset': 37.0}}, 'cartographer', 'CARTOGRAPHER_SCAN_CALIBRATE METHOD=manual', {'cartographer scan_model default': {'domain': '1'}},
                  'CARTOGRAPHER_TOUCH_CALIBRATE', {'cartographer touch_model default': {'threshold': '1500'}}),
        'old': ({'scanner': {'sensor': 'cartographer', 'mode': 'touch'}}, 'cartographer', 'CARTOGRAPHER_CALIBRATE METHOD=manual', {'scanner model default': {'model_temp': '1'}},
                'CARTOGRAPHER_THRESHOLD_SCAN', {'scanner': {'scanner_touch_threshold': '1500'}}),
        'beacon': ({'beacon': {'y_offset': 20.0}}, 'beacon', 'BEACON_CALIBRATE', {'beacon model default': {'model_temp': '1'}},
                   'BEACON_AUTO_CALIBRATE', {'beacon model default': {'model_temp': '1'}}),
        'eddy': ({'probe_eddy_current btt_eddy': {'x_offset': -30.0, 'y_offset': 10.0, 'reg_drive_current': 15, 'calibrate': '1:2'}}, 'eddy',
                 'PROBE_EDDY_CURRENT_CALIBRATE CHIP=BTT_Eddy', {'probe_eddy_current BTT_Eddy': {'calibrate': '1:2'}},
                 'LDC_CALIBRATE_DRIVE_CURRENT CHIP=BTT_Eddy', {'probe_eddy_current BTT_Eddy': {'reg_drive_current': '15'}}),
    }

    def fresh(extra, label):
        s = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'heater_bed': {'max_temp': 120}, 'bed_mesh': dict(mesh)}
        s.update(copy.deepcopy(extra))
        p = printer_base(s)
        p['print_stats']['state'] = 'standby'
        p['probe'] = {'last_z_result': 0.0, 'last_query': False}
        p['manual_probe'] = {'is_active': False}
        p['configfile'].update({'save_config_pending': False, 'save_config_pending_items': {}})
        for k in extra:
            p['probe_eddy_current BTT_Eddy' if 'eddy' in k else k] = {}
        sim = Sim(macros, delayed, p, 'Scanner ' + label)
        sim.step('_JKS_DETECT')
        return p, sim

    for kind, (extra, probe, paper, saved, second, saved2) in makes.items():
        p, sim = fresh(extra, kind)
        if p['gcode_macro _JKS_HW']['probe'] != probe:
            err('[scanner] %s is seen as %s' % (kind, p['gcode_macro _JKS_HW']['probe']))
        # the eddy warm-up typed on its own homes, heats and moves nothing on another probe
        if kind != 'eddy':
            for before in ('', '_JKS_CAL_SCANNER'):
                if before:
                    sim.step(before)
                sim.out.clear(); sim.log.clear()
                sim.step('_JKS_CAL_WARM')
                if any(sim.saw(q) for q in ('G28', 'G1 ', 'SET_HEATER', 'TEMPERATURE_')):
                    err('[scanner] %s: _JKS_CAL_WARM moves or heats' % kind)
                sim.require('only for an eddy probe', '%s: says why' % kind)
        # after a new bed the step is on the list, and opens the wizard itself
        sim.step('_JKS_SWAP WHAT=bed')
        sim.step('_JKS_SWAP_GO WHAT=bed')
        if 'eddy' not in p['save_variables']['variables']['jks_swap']['todo']:
            err('[scanner] %s: the probe is not on the list after a new bed' % kind)
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_SWAP_STEP KEY=eddy')
        sim.require('prompt_begin Calibrate the probe itself', 'opens from the swap list')
        sim.step('_JKS_CAL_SCANNER_GO DO=paper')
        sim.require(paper, 'paper command')
        sim.require('X150.00 Y150.00', 'nozzle over the middle')
        homed_all = any(q == 'G28' for q in sim.log)
        if kind in ('carto', 'beacon', 'old') and homed_all:
            err('[scanner] %s homes Z with the numbers of the old bed' % kind)
        # paper still open, then no result, then a result
        for open_, items, want in ((True, {}, 'paper test is still open'), (False, {}, 'No result yet'), (False, {'heater_bed': {'pid_kp': '1'}}, 'No result yet'),
                                   (False, saved, 'Paper test done' if kind == 'carto' else 'Probe calibrated')):
            p['manual_probe']['is_active'] = open_
            p['configfile']['save_config_pending_items'] = items
            sim.out.clear()
            sim.step('_JKS_CAL_SCANNER_CHECK DO=paper')
            sim.require(want, '%s: open %s, to save %s' % (kind, open_, list(items)))
        do = 'drive' if kind == 'eddy' else 'touch'
        p['configfile']['save_config_pending_items'] = {}
        p['extruder'].update(temperature=210.0, target=210.0)
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_CAL_SCANNER_GO DO=' + do)
        sim.require(second, 'second command')
        sim.require('No result yet', 'a failed run is not a result')
        if do == 'touch':
            hot, at = [i for i, q in enumerate(sim.log) if q.startswith('TEMPERATURE_WAIT')], [i for i, q in enumerate(sim.log) if q.startswith(second)]
            if not hot or hot[0] > at[0]:
                err('[scanner] %s touches the bed with a hot nozzle' % kind)
        else:
            sim.require('X180.00 Y140.00', 'the sensor over the middle, not the nozzle')
        p['configfile']['save_config_pending_items'] = saved2
        sim.step('_JKS_CAL_SCANNER_CHECK DO=' + do)
        sim.require('Sensor set' if kind == 'eddy' else 'Probe calibrated', 'second result')
        p['print_stats']['state'] = 'printing'
        sim.log.clear(); sim.out.clear()
        sim.step('_JKS_CAL_SCANNER_GO DO=paper')
        if sim.saw('CALIBRATE') or sim.saw('G28'):
            err('[scanner] %s started during a print' % kind)
    # a new eddy probe can't home Z yet
    p, sim = fresh({'probe_eddy_current btt_eddy': {}}, 'new eddy')
    sim.step('_JKS_CAL_SCANNER')
    sim.step('_JKS_CAL_SCANNER_GO DO=paper')
    sim.require('One line for printer.cfg first', 'says what is missing')
    if sim.saw('PROBE_EDDY_CURRENT_CALIBRATE'):
        err('[scanner] started without a way to move Z')
    p['configfile']['settings']['force_move'] = {'enable_force_move': True}
    p['toolhead']['homed_axes'] = 'xy'
    sim.step('_JKS_CAL_SCANNER_GO DO=paper')
    sim.require('SET_KINEMATIC_POSITION Z=290.00', 'Z can move')
    # warm eddy
    p, sim = fresh({'probe_eddy_current btt_eddy': {'calibrate': '1'}, 'temperature_probe btt_eddy': {}}, 'warm eddy')
    p['probe_eddy_current BTT_Eddy'] = {}
    sim.step('_JKS_CAL_DRIFT')
    sim.require('CMD="_JKS_CAL_WARM"', 'start button')
    sim.step('_JKS_CAL_WARM')
    sim.require('TEMPERATURE_PROBE_CALIBRATE PROBE=BTT_Eddy TARGET=70 STEP=4', 'warm eddy starts')
    p['manual_probe']['is_active'] = True
    sim.log.clear()
    sim.step('_JKS_CAL_WARM_DO BED=110')
    if sim.saw('HEATER=heater_bed'):
        err('[scanner] heats the bed before the first paper test')
    p['manual_probe']['is_active'] = False
    sim.step('_JKS_CAL_WARM_DO BED=110')
    sim.require('SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=110', 'bed on')
    sim.log.clear()
    sim.step('_JKS_CAL_WARM_DO STOP=1')
    if not sim.saw('ABORT') or sim.saw('TEMPERATURE_PROBE_COMPLETE') or not sim.saw('TURN_OFF_HEATERS'):
        err('[scanner] stop does not throw the result away: %s' % sim.log)
    p['configfile']['save_config_pending_items'] = {'probe_eddy_current BTT_Eddy': {'drift_calibration': '1'}}
    sim.step('_JKS_CAL_WARM_DO FINISH=1')
    sim.require('Warm probe calibrated', 'warm result')
    # an ordinary probe has nothing to learn
    p, sim = fresh({'bltouch': {}}, 'bltouch')
    sim.step('_JKS_CAL_SCANNER')
    sim.require('nothing to do here', 'other probes')
    sim.step('_JKS_CAL_MORE_MACHINE')
    if sim.saw('LABEL="Calibrate the probe itself'):
        err('[scanner] offered to a BLTouch')


def scenario_bdsensor(macros, delayed):
    """A BDsensor ([BDsensor]) is a probe: found, meshed with, and calibrated its own way."""
    def fresh(label, **bd):
        s = {'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'heater_bed': {'max_temp': 110},
             'stepper_z': {'endstop_pin': 'probe:z_virtual_endstop', 'position_max': 250.0},
             'bdsensor': dict({'x_offset': -34.0, 'y_offset': 5.0, 'z_offset': 0.0}, **bd), 'force_move': {'enable_force_move': True},
             'bed_mesh': {'mesh_min': (10.0, 20.0), 'mesh_max': (180.0, 200.0), 'probe_count': (5, 5), 'horizontal_move_z': 1.0}}
        p = printer_base(s, (220, 220, 250))
        p['print_stats']['state'] = 'standby'
        p['probe'] = {'last_z_result': 0.0, 'last_query': False}
        p['manual_probe'] = {'is_active': False}
        p['configfile'].update({'save_config_pending': False, 'save_config_pending_items': {}})
        sim = Sim(macros, delayed, p, 'BDsensor ' + label)
        sim.step('_JKS_DETECT')
        return p, s, sim

    def clear(sim):
        sim.out.clear(); sim.log.clear()

    p, s, sim = fresh('paper')
    if p['gcode_macro _JKS_HW']['probe'] != 'bdsensor' or p['gcode_macro _JKS_HW']['contact']:
        err('[bdsensor] seen as %s' % p['gcode_macro _JKS_HW']['probe'])
    # its offset counts: from X -34 it can't get to 200
    sim.step('_JKS_MESH_CHECK')
    sim.require('bed mesh check: all good', 'mesh fits')
    s['bed_mesh']['mesh_max'] = (200.0, 200.0)
    clear(sim)
    sim.step('_JKS_MESH_CHECK')
    sim.require('the highest it can probe is 186.0', 'the offset of the BDsensor')
    s['bed_mesh']['mesh_max'] = (180.0, 200.0)
    for z in (None, 5.0):
        if z is None:
            del s['bed_mesh']['horizontal_move_z']
        else:
            s['bed_mesh']['horizontal_move_z'] = z
        clear(sim)
        sim.step('_JKS_MESH_CHECK BOOT=1')
        sim.require('horizontal_move_z 5.0 is too high for a BDsensor', 'too far to see the bed')
    s['bed_mesh']['horizontal_move_z'] = 1.0
    # a print is meshed, not started with an old saved one
    p['gcode_macro _JKS_STATE']['job'] = {'mmin': [60.0, 60.0], 'mmax': [120.0, 120.0], 'tool': 0, 'ext': 200.0, 'purge': 0, 'material': 'PLA', 'cal': False}
    clear(sim)
    sim.step('_JKS_PS_MESH')
    sim.require('BED_MESH_CALIBRATE MESH_MIN=', 'meshes at print start')
    p['gcode_macro _JKS_STATE'].update(phase='idle', stage='', job={})
    # the menus
    p, s, sim = fresh('menus')
    for cmd, want in (('_JKS_CAL_Z_MENU', 'CMD="_JKS_CAL_SCANNER"'), ('_JKS_CAL_MORE_MACHINE', 'LABEL="Calibrate the probe itself'), ('_JKS_CAL_HW', 'LABEL="Check probe"'),
                      ('_JKS_CAL_SCANNER', 'CMD="_JKS_CAL_SCANNER_GO DO=paper"')):
        clear(sim)
        sim.step(cmd)
        sim.require(want, cmd)
        if cmd == '_JKS_CAL_Z_MENU' and sim.saw('ACTION=z_paper'):
            err('[bdsensor] offers the paper test of an ordinary probe')
    sim.step('_JKS_SWAP WHAT=bed')
    sim.step('_JKS_SWAP_GO WHAT=bed')
    if 'eddy' not in p['save_variables']['variables']['jks_swap']['todo']:
        err('[bdsensor] not on the list after a new bed')
    # paper test: Z is not homed with old numbers, and nothing is calibrated before Accept
    p['toolhead']['homed_axes'] = 'xy'
    clear(sim)
    sim.step('_JKS_CAL_SCANNER_GO DO=paper')
    if 'G28' in sim.log or 'MANUAL_PROBE' not in sim.log or 'BDSENSOR_CALIBRATE' in sim.log:
        err('[bdsensor] paper test: %s' % [q for q in sim.log if not q.startswith('_')])
    sim.require('SET_KINEMATIC_POSITION Z=240.00', 'Z can move')
    sim.require('CMD="_JKS_CAL_SCANNER_BD"', 'the button after Accept')
    p['manual_probe']['is_active'] = True
    clear(sim)
    sim.step('_JKS_CAL_SCANNER_BD')
    sim.require('still open', 'not accepted yet')
    if 'BDSENSOR_CALIBRATE' in sim.log:
        err('[bdsensor] calibrates while the paper test is open')
    p['manual_probe']['is_active'] = False
    # an old popup in a print must never call that height 0
    for state, phase in (('printing', 'printing'), ('paused', 'printing'), ('standby', 'starting')):
        p['print_stats']['state'], p['gcode_macro _JKS_STATE']['phase'] = state, phase
        clear(sim)
        sim.step('_JKS_CAL_SCANNER_BD')
        if 'BDSENSOR_CALIBRATE' in sim.log:
            err('[bdsensor] calibrates in a print (%s, %s)' % (state, phase))
    p['print_stats']['state'], p['gcode_macro _JKS_STATE']['phase'] = 'standby', 'idle'
    clear(sim)
    sim.step('_JKS_CAL_SCANNER_BD')
    if 'BDSENSOR_CALIBRATE' not in sim.log or 'G28' in sim.log or 'SAVE_CONFIG' in sim.log:
        err('[bdsensor] calibrate: %s' % sim.log)
    sim.require('prompt_begin BDsensor calibrated', 'done')
    if 'eddy' not in p['save_variables']['variables'].get('jks_cal_done', []):
        err('[bdsensor] the step is not ticked')
    # without [force_move] the sensor can't be calibrated at all, also with Z homed
    del s['force_move']
    p['toolhead']['homed_axes'] = 'xyz'
    clear(sim)
    sim.step('_JKS_CAL_SCANNER_GO DO=paper')
    sim.require('One line for printer.cfg first', 'says what is missing')
    if 'MANUAL_PROBE' in sim.log:
        err('[bdsensor] starts without [force_move]')
    # a sensor that feels the nozzle touch does it alone, with a cool nozzle and a fresh Z
    p, s, sim = fresh('touch', collision_homing=1, collision_calibrate=1)
    sim.step('_JKS_CAL_SCANNER')
    sim.require('CMD="_JKS_CAL_SCANNER_GO DO=touch"', 'automatic')
    p['extruder'].update(temperature=210.0, target=210.0)
    clear(sim)
    sim.step('_JKS_CAL_SCANNER_GO DO=touch')
    at = {k: min([i for i, q in enumerate(sim.log) if q.startswith(k)], default=-1) for k in ('TEMPERATURE_WAIT', 'G28 Z', 'BDSENSOR_CALIBRATE')}
    if not 0 <= at['TEMPERATURE_WAIT'] < at['G28 Z'] < at['BDSENSOR_CALIBRATE']:
        err('[bdsensor] touch goes in the wrong order: %s' % at)
    # a babystep that Klipper would refuse at the next start is not saved
    for z, ok in ((0.5, True), (-0.55, True), (0.7, False), (-0.8, False)):
        p['gcode_move']['homing_origin'] = {'x': 0.0, 'y': 0.0, 'z': z}
        clear(sim)
        sim.step('_JKS_CAL_DO ACTION=babystep')
        if ('Z_OFFSET_APPLY_PROBE' in sim.log) != ok or sim.saw('Too much for a babystep') == ok:
            err('[bdsensor] babystep %s: %s' % (z, sim.log))
    # a new printer: the probe is checked, and the first home of Z warns
    p, s, sim = fresh('first')
    p['gcode_macro JKS_FIRST_CHECK'].update(running=True, steps=['home:Z'])
    sim.step('_JKS_FC_DO')
    sim.require('has to be calibrated before this', 'before the first home')


def klipper_mesh_error(bm, lo, hi, n):
    """What stops BED_MESH_CALIBRATE in Klipper's bed_mesh.py (generate_points, _process_faulty_regions), or ''."""
    dist = [int((hi[i] - lo[i]) / (n[i] - 1) * 100) / 100 for i in (0, 1)]
    if min(dist) < 1:
        return 'too close together'
    top = (lo[0] + dist[0] * (n[0] - 1), hi[1])
    bad = [(bm['faulty_region_%d_min' % i], bm['faulty_region_%d_max' % i]) for i in range(1, 100) if 'faulty_region_%d_min' % i in bm]
    bad = [((min(a[0], b[0]), min(a[1], b[1])), (max(a[0], b[0]), max(a[1], b[1]))) for a, b in bad]

    def within(c, a, b, tol=0.0):
        return a[0] - tol <= c[0] <= b[0] + tol and a[1] - tol <= c[1] <= b[1] + tol
    z = bm.get('zero_reference_position')
    if z and not within(z, lo, hi) and any(within(z, a, b) for a, b in bad):
        return 'zero reference in a faulty region'
    for j in range(n[1]):
        for i in range(n[0]):
            x, y = lo[0] + i * dist[0], lo[1] + j * dist[1]
            for a, b in bad:
                if within((x, y), a, b, 1e-5):
                    if not any(within(c, lo, top, 1e-6) for c in ((a[0], y), (x, a[1]), (x, b[1]), (b[0], y))):
                        return 'no edge of the faulty region'
                    break
    return ''


def scenario_faulty_region(macros, delayed):
    """The small mesh of a print goes around a faulty_region, so Klipper never stops the print there."""
    import random
    s = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'bltouch': {}, 'bed_mesh': {}}
    p = printer_base(s)
    sim = Sim(macros, delayed, p, 'Faulty region')
    sim.step('_JKS_DETECT')
    margin = p['gcode_macro _JKS_SETTINGS']['mesh_margin']

    def mesh(lo, hi, **more):
        s['bed_mesh'] = dict({'mesh_min': (20.0, 20.0), 'mesh_max': (280.0, 280.0), 'probe_count': (7, 7)}, **more)
        p['gcode_macro _JKS_STATE']['job'] = {'mmin': list(lo), 'mmax': list(hi)}
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_ADAPTIVE_MESH')
        got = [q for q in sim.log if q.startswith('BED_MESH_CALIBRATE')]
        v = [float(q) for q in re.findall(r'-?[\d.]+', got[0].split('ALGORITHM')[0])]
        return (v[0], v[1]), (v[2], v[3]), (int(v[4]), int(v[5]))

    def plain(lo, hi, **more):
        """The mesh JKS made before: only under the print."""
        a = [max(20.0, q - margin) for q in lo]
        b = [min(280.0, q + margin) for q in hi]
        return a, b

    # a small print right on a magnet
    reg = {'faulty_region_1_min': (130.0, 130.0), 'faulty_region_1_max': (170.0, 170.0)}
    a, b = plain((145, 145), (155, 155))
    if klipper_mesh_error(dict(reg), a, b, (3, 3)) != 'no edge of the faulty region':
        err('[faulty region] the test itself does not see the old problem')
    lo, hi, n = mesh((145, 145), (155, 155), **reg)
    if (lo, hi) != ((125.0, 125.0), (175.0, 175.0)):
        err('[faulty region] the mesh is %s to %s' % (lo, hi))
    sim.require('a faulty_region is in the way', 'says why the mesh is bigger')
    # nothing changes when the print is next to it, or without any
    for more in ({}, reg):
        lo, hi, n = mesh((40, 40), (80, 80), **more)
        if [list(lo), list(hi)] != list(plain((40, 40), (80, 80))) or sim.saw('is in the way'):
            err('[faulty region] a print next to it: %s to %s' % (lo, hi))
    # the zero reference is in a region, the print somewhere else
    zero = dict(reg, zero_reference_position=(150.0, 150.0))
    if not klipper_mesh_error(zero, *plain((40, 40), (80, 80)), (3, 3)):
        err('[faulty region] the test itself does not see the zero reference')
    lo, hi, n = mesh((40, 40), (80, 80), **zero)
    if not (lo[0] <= 150 <= hi[0] and lo[1] <= 150 <= hi[1]):
        err('[faulty region] the zero reference is not in the mesh: %s to %s' % (lo, hi))
    # many beds and prints, against the rules of Klipper
    rnd, saved = random.Random(7), 0
    for case in range(400):
        more, boxes = {}, []
        for _ in range(rnd.randint(1, 6)):
            x, y, w, h = rnd.uniform(-10, 270), rnd.uniform(-10, 270), rnd.uniform(5, 120), rnd.uniform(5, 120)
            if all(x > d or x + w < c or y > f or y + h < e for c, e, d, f in boxes):   # Klipper refuses overlaps
                boxes.append((x, y, x + w, y + h))
                more['faulty_region_%d_min' % len(boxes)], more['faulty_region_%d_max' % len(boxes)] = (x, y + h), (x + w, y)
        if rnd.random() < 0.5:
            more['zero_reference_position'] = (rnd.uniform(20, 280), rnd.uniform(20, 280))
        x, y = rnd.uniform(20, 270), rnd.uniform(20, 270)
        lo0, hi0 = (x, y), (min(280, x + rnd.choice([3, 10, 40, 150])), min(280, y + rnd.choice([3, 10, 40, 150])))
        a, b = plain(lo0, hi0)
        saved += b[0] - a[0] > 10 and b[1] - a[1] > 10 and klipper_mesh_error(more, a, b, (3, 3)) != ''
        lo, hi, n = mesh(lo0, hi0, **more)
        why = klipper_mesh_error(s['bed_mesh'], lo, hi, n)
        if why:
            err('[faulty region] %s: mesh %s to %s %s, print %s to %s, %s' % (why, lo, hi, n, lo0, hi0, more))
        if min(lo) < 20 or max(hi) > 280 or lo[0] > max(20, lo0[0] - margin) + 0.01 or hi[1] < min(280, hi0[1] + margin) - 0.01:
            err('[faulty region] the mesh misses the print or the bed: %s to %s' % (lo, hi))
    if saved < 20:
        err('[faulty region] only %d of the prints had the problem, so this tests nothing' % saved)


def scenario_test_list(macros, delayed):
    """Test all / test selected: right order, goes on by itself only where that is safe, survives restarts."""
    s = {'printer': {'kinematics': 'corexy', 'max_velocity': 300.0, 'max_accel': 3000.0}, 'extruder': {'nozzle_diameter': 0.4, 'max_temp': 300, 'x_offset': 0},
         'save_variables': {}, 'heater_bed': {'max_temp': 110}, 'bltouch': {'x_offset': -40.0, 'y_offset': -10.0}, 'fan': {},
         'bed_mesh': {'mesh_min': (20.0, 40.0), 'mesh_max': (280.0, 260.0), 'probe_count': (9, 9)}}
    p = printer_base(s)
    p['print_stats']['state'] = 'standby'
    p['probe'] = {'last_z_result': 0.0, 'last_query': False}
    sv = p['save_variables']['variables']
    sv.update({'jks_material': 'PETG', 'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass', 'jks_cal_done': ['hardware']})
    sim = Sim(macros, delayed, p, 'Test list')
    sim.step('_JKS_DETECT')
    t = p['gcode_macro _JKS_CAL_TESTS']
    saves = lambda: sum(l == 'SAVE_CONFIG' for l in sim.log)

    def boot():
        # what a restart leaves: the saved variables, no popup, no timers
        p['gcode_macro _JKS_UI'].update(buttons=[], title='')
        t.update(here=[], pick=[])
        sim.timers.clear(); sim.out.clear(); sim.log.clear()
        p['toolhead']['homed_axes'] = ''
        sim.step('_JKS_CAL_LIST_BACK')

    # every key has a command that exists, and something ticks it
    text = ''.join(open(os.path.join(dp, f), encoding='utf-8').read() for dp, _, fs in os.walk(os.path.join(ROOT, 'jks')) for f in fs if f.endswith('.cfg'))
    picks = {'bridge': 'bridge_flow', 'overhang': 'overhang_fan', 'min_layer': 'min_layer_time', 'ironing': 'ironing_flow'}
    if sorted(t['order']) != sorted(t['tests']):
        err('[Test list] order and tests differ: %s' % (set(t['order']) ^ set(t['tests'])))
    for k, (label, cmd, main_) in t['tests'].items():
        if cmd.split()[0] not in macros:
            err('[Test list] %s opens %s, which does not exist' % (k, cmd))
        if not re.search(r'(NAME|KEY)=(%s|%s)\b' % (k, picks.get(k, k)), text) and k not in ('temp', 'overhang', 'pa_smooth'):
            err('[Test list] nothing ticks %s' % k)

    # these are picked from a table of bands
    for k in ('temp', 'overhang', 'pa_smooth', 'min_layer', 'retract_speed'):
        sim.step('_JKS_CAL_PICK KEY=%s VALUE=1 MATERIAL=PETG' % picks.get(k, k))
        if k not in sv['jks_cal_done']:
            err('[Test list] picking a result does not tick %s: %s' % (k, sv['jks_cal_done']))
        sv['jks_cal_done'] = ['hardware']

    # the tick list
    sim.step('_JKS_CAL_SELECT')
    if 'hardware' in t['pick'] or 'pid' not in t['pick'] or 'twist' in t['here'] or 'eddy' in t['here']:
        err('[Test list] ticked at the start: %s of %s' % (t['pick'], t['here']))
    sim.step('_JKS_CAL_SELECT_SET SET=none')
    if t['pick'] or sim.out[-1:] and 'Start 0' in ''.join(sim.out[-6:]):
        err('[Test list] untick all')
    for k in ('pa', 'level', 'pid', 'twist'):              # twist isn't on this printer
        sim.step('_JKS_CAL_SELECT_SET TOGGLE=' + k)
    if t['pick'] != ['pa', 'level', 'pid']:
        err('[Test list] ticks: %s' % t['pick'])
    sim.step('_JKS_CAL_SELECT_SHOW MORE=1')
    sim.require('First layer|_JKS_CAL_SELECT_SET TOGGLE=first_layer MORE=1', 'extra tests')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_LIST PICKED=1')
    if sv['jks_cal_list']['todo'] != ['pid', 'level', 'pa']:
        err('[Test list] order: %s' % sv['jks_cal_list'])
    sim.require('Test 1 of 3: Heater tuning', 'asks before the first one')
    if sim.saw('PID_CALIBRATE') or sim.saw('G28'):
        err('[Test list] moved or heated before Start')
    # not without a clear bed
    sim.step('_JKS_CAL_LIST_NEXT')
    if any(l.startswith('PID_CALIBRATE') for l in sim.log):
        err('[Test list] started without being told the bed is clear')
    sim.log.clear()
    sim.step('_JKS_CAL_LIST_NEXT OK=1')
    pids = [l for l in sim.log if l.startswith('PID_CALIBRATE')]
    if len(pids) != 2 or saves() != 1 or sim.log.index('SAVE_CONFIG') < sim.log.index(pids[1]):
        err('[Test list] both heaters, then one save: %s, %d saves' % (pids, saves()))
    if sv['jks_cal_list'].get('resume') != 1 or sv['jks_cal_list']['todo'] != ['level', 'pa'] or 'pid' not in sv['jks_cal_done']:
        err('[Test list] after PID: %s' % sv['jks_cal_list'])
    # the restart: leveling runs by itself, saves, restarts again, then it waits
    boot()
    if not any(l.startswith('BED_MESH_CALIBRATE') for l in sim.log) or saves() != 1:
        err('[Test list] leveling did not follow by itself')
    boot()
    sim.require('Test 3 of 3: Pressure advance', 'waits for a clear bed before a print')
    if any(l.startswith('_JKS_CAL_SETUP') for l in sim.log):
        err('[Test list] printed without asking')
    # a restart that is not ours does nothing
    boot()
    if sim.out or saves():
        err('[Test list] went on after a restart by someone else: %s' % sim.out)
    sim.step('JKS_CALIBRATE')
    sim.require('Carry on with your test list (1 left)|_JKS_CAL_LIST_MENU', 'in the menu')
    sim.step('_JKS_CAL_LIST_NEXT OK=1')
    sim.require('prompt_begin 12. Pressure advance', 'opens the test')
    if '_JKS_CAL_LIST_MENU' in [b[1] for b in p['gcode_macro _JKS_UI']['buttons']]:
        err('[Test list] offers the next test while one is open')
    # the pick ticks it, the list is done
    sim.step('_JKS_CAL_PICK KEY=pa VALUE=0.05 MATERIAL=PETG')
    if '_JKS_CAL_LIST_TICK' not in sim.timers:
        err('[Test list] does not go on after a pick')
    sim.step('_JKS_PROMPT_CLOSE')
    sim.out.clear()
    sim.fire('_JKS_CAL_LIST_TICK')
    sim.require('All 3 tests done', 'says it is finished')
    if sv['jks_cal_list']:
        err('[Test list] not cleared: %s' % sv['jks_cal_list'])
    # an open question isn't wiped: it gets a Next test button
    sim.step('_JKS_CAL_LIST KEYS=flow,retract,nonsense')
    sim.step('_JKS_CAL_LIST_NEXT OK=1')
    sim.out.clear()
    sim.step('_JKS_CAL_PICK KEY=flow VALUE=1.0 MATERIAL=PETG FINE=flow STEP=0.05')
    sim.require('Next test (1 left)|_JKS_CAL_LIST_MENU', 'next test beside the fine pass')
    n = sum('prompt_begin' in o for o in sim.out)
    sim.fire('_JKS_CAL_LIST_TICK')
    if sum('prompt_begin' in o for o in sim.out) != n:
        err('[Test list] wiped the fine pass question')
    # another test you run in between doesn't count
    sim.step('_JKS_CAL_LIST_NEXT OK=1')
    sim.step('_JKS_CAL_MARK NAME=pa')
    if sv['jks_cal_list']['todo'] != ['retract']:
        err('[Test list] the wrong test counted: %s' % sv['jks_cal_list'])
    # a save that failed must not start anything at some later start-up
    sim.step('_JKS_CAL_LIST KEYS=pid,level')
    sim.step('_JKS_CAL_LIST_NEXT OK=1')
    sim.fire('_JKS_CAL_LIST_TICK')
    if sv.get('jks_cal_list', {}).get('todo') == ['level'] and sv['jks_cal_list'].get('resume') == 1 and sv['jks_cal_list']['now'] == '':
        err('[Test list] would go on after any restart')
    # printing: nothing starts, the list stays
    sim.step('_JKS_CAL_LIST KEYS=pid')
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.step('_JKS_CAL_LIST_NEXT OK=1')
    sim.step('_JKS_CAL_LIST ALL=1')
    if any(l.startswith('PID_CALIBRATE') for l in sim.log) or sv['jks_cal_list']['todo'] != ['pid']:
        err('[Test list] did something during a print')
    p['print_stats']['state'] = 'standby'
    sim.step('_JKS_CAL_LIST ALL=1')
    want = [k for k in t['order'] if k in t['here'] and t['tests'][k][2]]
    if sv['jks_cal_list']['todo'] != want or len(want) < 10:
        err('[Test list] all: %s' % sv['jks_cal_list'])
    sim.step('_JKS_CAL_LIST_SKIP')
    if sv['jks_cal_list']['todo'] != want[1:]:
        err('[Test list] skip')
    sim.step('_JKS_CAL_LIST_STOP')
    if sv['jks_cal_list'] or '_JKS_CAL_LIST_TICK' in sim.timers:
        err('[Test list] stop')
    # every test opens without an error
    for k in t['here']:
        sim.step('_JKS_CAL_LIST KEYS=' + k)
        sim.step('_JKS_CAL_LIST_NEXT OK=1')
        p['gcode_macro _JKS_CAL']['running'] = False
        sv.pop('jks_cal_pending', None)
    p['configfile']['settings'].pop('save_variables')
    p['gcode_macro _JKS_HW']['has_save_vars'] = False
    sim.step('_JKS_CAL_LIST KEYS=pid')
    sim.require('[save_variables]', 'says what is missing')


def scenario_probe_xy(macros, delayed):
    """Probe X and Y offset with a mark on the bed."""
    s = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'bltouch': {'x_offset': -40.0, 'y_offset': -10.0},
         'bed_mesh': {'mesh_min': (20.0, 40.0), 'mesh_max': (280.0, 260.0), 'probe_count': (9, 9)}}
    p = printer_base(s)
    p['print_stats']['state'] = 'standby'
    p['probe'] = {'last_z_result': 0.0, 'last_query': False}
    sim = Sim(macros, delayed, p, 'Probe XY')
    sim.step('_JKS_DETECT')
    pos = p['toolhead']['position']

    def go(line):
        sim.log.clear(); sim.out.clear()
        sim.step(line)
        for l in sim.log:
            if l.startswith('G1 '):
                for a in l.split()[1:]:
                    if a[0] in 'XYZ':
                        pos[a[0].lower()] = round(float(a[1:]) + (pos[a[0].lower()] if 'G91' in sim.log else 0), 3)
    go('_JKS_CAL_PROBE_XY')
    if sim.saw('G28'):
        err('[Probe XY] moves before Start')
    go('_JKS_CAL_PXY_GO')
    sim.require('Mark the spot', 'first popup')
    pos.update(x=190.0, y=160.0, z=5.0)                    # the probe is over 150,150
    for _ in range(9):
        go('_JKS_CAL_PXY_MOVE Z=-1')
    if pos['z'] != 1.0:
        err('[Probe XY] lowered to %s' % pos['z'])
    go('_JKS_CAL_PXY_MARKED')
    sim.require('Nozzle over the mark', 'second popup')
    for m in ['X=-10'] * 4 + ['X=-1'] * 2 + ['Y=-10', 'Y=-0.2', 'Y=-0.2']:
        go('_JKS_CAL_PXY_MOVE ' + m)
    go('_JKS_CAL_PXY_DONE')
    # the probe was at mark = 190 + offset, so the offset is where the nozzle ended up minus 190
    sim.require('x_offset: -42.0', 'x')
    sim.require('y_offset: -10.4', 'y')
    sim.require('[bltouch]', 'the section to change')
    if 'probe_xy' not in p['save_variables']['variables']['jks_cal_done']:
        err('[Probe XY] not ticked')
    pos.update(x=150.2, y=150.0)
    go('_JKS_CAL_PXY_DONE')
    sim.require('nothing to change', 'matches printer.cfg')
    pos.update(x=299.0)
    go('_JKS_CAL_PXY_MOVE X=10')
    if pos['x'] != 300.0:
        err('[Probe XY] past the end of X: %s' % pos['x'])
    p['toolhead']['homed_axes'] = ''
    go('_JKS_CAL_PXY_MOVE X=-10')
    if any(l.startswith('G1') for l in sim.log):
        err('[Probe XY] moved with the motors off')
    p['print_stats']['state'] = 'printing'
    for c_ in ('_JKS_CAL_PXY_GO', '_JKS_CAL_PXY_MOVE X=10'):
        go(c_)
        if any(l.startswith(('G1', 'G28')) for l in sim.log):
            err('[Probe XY] %s during a print' % c_)


def scenario_stl(macros, delayed):
    """The little slicer: the button to Engine, the popup, and a whole sliced file through the print macros."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'engine'))
    import io
    import jks_slicer
    s = {'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75}, 'pause_resume': {},
         'save_variables': {}, 'bltouch': {}, 'bed_mesh': {'mesh_min': (30.0, 30.0), 'mesh_max': (190.0, 190.0), 'probe_count': (5, 5)}}
    p = printer_base(s, (220, 220, 270))
    p['print_stats']['state'] = 'standby'
    sim = Sim(macros, delayed, p, 'STL')
    sim.step('_JKS_DETECT')
    sim.step('_JKS_SLICE_GO')
    if sim.saw('REMOTE'):
        err('[stl] asked an Engine that is not there')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.6.5 FEATURES=slicer,slice_stl')
    sim.step('JKS_SLICE')
    if sim.saw('REMOTE'):
        err('[stl] JKS_SLICE sliced something without asking')
    for name in ('cube_20mm', 'scraper', '3DBenchy_nosupport'):
        sim.require('FILE=JKS_tests/%s.stl' % name, 'button for a ready-made STL')
        if not os.path.exists(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'test_files', name + '.stl')):
            err('[stl] test_files/%s.stl is missing' % name)
    sim.out.clear(); sim.log.clear()
    sim.step('JKS')
    sim.step('_JKS_MENU_GROUP GROUP=files')
    sim.require('Slice a small STL', 'button in the JKS menu')
    sim.step('_JKS_SLICE_GO FILE=JKS_tests/cube_20mm.stl')
    if not sim.saw("'file': 'JKS_tests/cube_20mm.stl'"):
        err('[stl] the button did not reach Engine')
    sim.step('_JKS_SLICE_SIDE FILE=my_part_jks.gcode SIDE=2')
    if not sim.saw("'side': '2'") and not sim.saw("'side': 2"):
        err('[stl] the side did not reach Engine: %s' % sim.log[-3:])
    side = p['gcode_macro _JKS_SLICE_SIDES']
    sim.step('_JKS_SLICE_SIDES FILE=my_part_jks.gcode NAME="my part\'s.stl" SIDES=0:162:12:173:0.8,1:162:173:12:0.0 BEST=1 PICTURES="slicer/a_"')
    if (side['file'], side['name'], side['best'], side['pictures']) != ('my_part_jks.gcode', 'my parts.stl', 1, 'slicer/a_') or side['sides'] != '0:162:12:173:0.8,1:162:173:12:0.0':
        err('[stl] the sides for the Deck: %r' % side)
    sim.step('_JKS_SLICE_SIDE FILE=my_part_jks.gcode SIDE=-1')
    if side['file'] or not sim.saw('prompt_end'):
        err('[stl] the question is still open after an answer')
    bar = p['gcode_macro _JKS_SLICE_PROGRESS']
    shown = p.setdefault('display_status', {})
    for line, want, text in (('FILE="a \'b.stl" PERCENT=26 LEFT=130 PICTURE="slicer/a.png" SAY=1', ('a b.stl', 26, 130, 'slicer/a.png'), 'M117 Slicing 26%, about 3 min left'),
                             ('FILE="a.stl" PERCENT=80 LEFT=20', ('a.stl', 80, 20, ''), 'M117 Slicing 80%, under a minute left'),
                             ('FILE="a.stl" PERCENT=99 LEFT=4', ('a.stl', 99, 4, ''), 'M117 Slicing 99%'), ('FILE="a.stl" PERCENT=abc', ('a.stl', 0, 0, ''), 'M117 Slicing 0%')):
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_SLICE_PROGRESS ' + line)
        if (bar['file'], bar['percent'], bar['left'], bar['picture']) != want or text not in sim.log:
            err('[stl] progress %s: %r %r' % (line, bar, sim.log[-3:]))
        if sim.saw('[==--------] 26% of a b.stl sliced, about 3 min left') != ('SAY=1' in line):
            err('[stl] progress in the console: %s %r' % (line, sim.out[-3:]))
    for message, clears in (('Slicing 80%', True), ('my own message', False), (None, False)):
        bar['file'], shown['message'] = 'a.stl', message
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_SLICE_PROGRESS')
        if bar['file'] or ('M117' in sim.log) != clears:
            err('[stl] the end of progress with %r on the screen: %r' % (message, sim.log[-3:]))
    for cmd in ('_JKS_ENGINE_BYE', '_JKS_ENGINE_HELLO VERSION=1 FEATURES=slice_stl'):
        bar['file'] = 'a.stl'
        sim.step(cmd)
        if bar['file']:
            err('[stl] a bar that stays after %s' % cmd)
    sim.step('JKS_SLICE_STOP')
    if not sim.saw("'stop': '1'"):
        err('[stl] stopping did not reach Engine: %s' % sim.log[-3:])
    sim.step('_JKS_SLICE_SET FILE=my_part_jks.gcode SIDE=1 SET=infill:20')
    if not sim.saw("'set': 'infill:20'"):
        err('[stl] the setting did not reach Engine: %s' % sim.log[-3:])
    var = p['save_variables']['variables']
    for line, want in (('WALLS=4 INFILL=20% LAYER=0.16 BRIM=0 SUPPORTS=0', {'walls': 4, 'infill': 20, 'layer': 0.16, 'brim': 0, 'supports': 0}),
                       ('', None), ('INFILL=0', {'walls': 4, 'infill': 0, 'layer': 0.16, 'brim': 0, 'supports': 0}),
                       ('WALLS=0', None), ('WALLS=2.5', None), ('INFILL=101 WALLS=5', None), ('LAYER=0.35', None), ('LAYER=nan', None), ('BRIM=x', None),
                       ('LAYER=auto BRIM=auto SUPPORTS=1', {'walls': 4, 'infill': 0}), ('WALLS=auto INFILL=auto', {})):
        was = var.get('jks_slice')
        sim.step('JKS_SLICE_NUMBERS ' + line)
        if var.get('jks_slice') != (was if want is None else want):
            err('[stl] JKS_SLICE_NUMBERS %s saved %r' % (line, var.get('jks_slice')))
    sim.step('_JKS_SLICE_SET FILE=my_part_jks.gcode')
    if not sim.saw("'set': 'show'"):
        err('[stl] Settings did not reach Engine: %s' % sim.log[-3:])
    sim.step('_JKS_SLICE_SIDE FILE=my_part_jks.gcode SIDE=0 MATERIAL=PETG-CF')
    if not sim.saw("'material': 'PETG-CF'"):
        err('[stl] the material did not reach Engine: %s' % sim.log[-3:])
    sim.step('JKS_SLICE FILE="my part.stl"')
    if not sim.saw("'file': 'my part.stl'"):
        err('[stl] the file name did not reach Engine: %s' % sim.log[-3:])
    for line, want in (('JKS_SLICE FILE="my part.3mf" COPIES=4 SCALE=150%', ("'file': 'my part.3mf'", "'copies': '4'", "'scale': '150'")), ('JKS_SLICE COPIES=2', ("'copies': '2'",)),
                       ('_JKS_SLICE_SIDE FILE=my_part_jks.gcode SIDE=1 COPIES=3 SCALE=50', ("'side': '1'", "'copies': '3'", "'scale': '50'")),
                       ('JKS_SLICE FILE=a.stl COPIES=x SCALE=-5', ("'file': 'a.stl'",)), ('JKS_SLICE FILE=a.stl COPIES= SCALE=', ("'file': 'a.stl'",))):
        sim.out.clear(); sim.log.clear()
        sim.step(line)
        if not all(sim.saw(q) for q in want) or any(sim.saw(q) for q in ("'copies'", "'scale'") if not any(q in w for w in want)):
            err('[stl] %s reached Engine as %s' % (line, sim.log[-4:]))
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_SLICE_PRINT FILE=part_jks.gcode')
    sim.require('something is printing already', 'no second print on top')
    if sim.saw('SDCARD_PRINT_FILE'):
        err('[stl] started a print during a print')
    p['print_stats']['state'] = 'standby'
    sim.step('_JKS_SLICE_PRINT FILE=part_jks.gcode')
    sim.require('SDCARD_PRINT_FILE FILENAME=part_jks.gcode', 'the button prints the file')
    sim.out.clear(); sim.log.clear()
    for hw in ('ABS', ''):          # the wrong filament is loaded: JKS Engine can change the file
        sim.step('_JKS_ENGINE_HELLO VERSION=0.6.13 FEATURES=slicer,slice_stl%s' % (',change_file,add_brim' if hw else ''))
        sim.p['save_variables']['variables']['jks_material'] = 'ABS'
        sim.p['print_stats'].update(state='printing', filename='my part.gcode')
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4')
        if sim.saw('Change the file to ABS|_JKS_PS_CHANGE MATERIAL=ABS') != bool(hw):
            err('[stl] the button to change the file: %s' % sim.out)
        if hw:
            sim.out.clear(); sim.log.clear()
            sim.step('_JKS_PS_CHANGE MATERIAL=ABS')
            text = str(sim.log) + str(sim.out)
            for want in ('JKS_CANCEL_PRINT', "'file': 'my part.gcode'", "'material': 'ABS'", 'change_file'):
                if want not in text:
                    err('[stl] change the file: no %s in %s' % (want, text[-900:]))
        else:
            sim.step('JKS_CANCEL_PRINT')
        sim.p['print_stats'].update(state='standby', filename='')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.6.5 FEATURES=slicer,slice_stl')
    sim.step('_JKS_SLICE_LOOK FILE=part_jks.gcode')
    sim.require('part_jks.gcode is in your G-code files', 'says where the file is')
    if sim.saw('SDCARD_PRINT_FILE') or not sim.saw('prompt_end'):
        err('[stl] looking first has to close the popup and print nothing')
    sim.step('JKS_SLICE')
    sim.require('Print part_jks.gcode|_JKS_SLICE_PRINT FILE=part_jks.gcode', 'JKS_SLICE offers the file you looked at')
    a, b = (0.0, 0.0), (12.0, 12.0)
    c = [(a[0], a[1]), (b[0], a[1]), (b[0], b[1]), (a[0], b[1])]
    tris = []
    for i in range(4):
        (x, y), (X, Y) = c[i], c[(i + 1) % 4]
        tris += [((x, y, 0), (X, Y, 0), (X, Y, 1.2)), ((x, y, 0), (X, Y, 1.2), (x, y, 1.2))]
    tris += [((*c[0], 1.2), (*c[1], 1.2), (*c[2], 1.2)), ((*c[0], 1.2), (*c[2], 1.2), (*c[3], 1.2)),
             ((*c[0], 0), (*c[2], 0), (*c[1], 0)), ((*c[0], 0), (*c[3], 0), (*c[2], 0))]
    job = jks_slicer.Job(tris, {'material': 'PETG', 'nozzle_temp': 240, 'bed_temp': 80})
    job.plan()
    f = io.StringIO()
    job.gcode(f)
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    for line in f.getvalue().splitlines():
        if line and not line.startswith(';'):
            sim.step(line)
    known = {m.lower() for m in macros} | {'g0', 'g1', 'g21', 'g90', 'm83', 'm106', 'm107', 'set_print_stats_info', 'set_velocity_limit'}
    for cmd in sorted({q.split()[0].lower() for q in f.getvalue().splitlines() if q and q[0] != ';'} - known):
        err('[stl] the sliced file uses %s, which nothing knows' % cmd)
    if sim.saw('Slicer did not send') or sim.saw('Slicer sent only'):
        err('[stl] JKS says the start line is not complete')
    if p['gcode_macro _JKS_STATE']['layer'] != 6:
        err('[stl] JKS counted %s layers, not 6' % p['gcode_macro _JKS_STATE']['layer'])


def scenario_engine(macros, delayed):
    """JKS Engine handshake: hello, beats, stop, and features handing over."""
    p = printer_base({'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4},
                      'save_variables': {}})
    sim = Sim(macros, delayed, p, 'Engine')
    hw = p['gcode_macro _JKS_HW']
    sim.step('_JKS_DETECT')
    if hw['has_engine']:
        err('[engine] has_engine should start False')
    sim.step('_JKS_ENGINE_PING')
    sim.require("isn't running", 'ping without Engine')
    sim.step('_JKS_SPOOLMAN_SYNC')
    if sim.saw('REMOTE'):
        err('[engine] Spoolman went to Engine while it is not running')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.1.0 FEATURES=typo,crash')
    if not hw['has_engine'] or hw['engine_version'] != '0.1.0' or hw['engine_features'] != ['typo', 'crash']:
        err('[engine] hello did not set the state: %s %s %s' % (hw['has_engine'], hw['engine_version'], hw['engine_features']))
    sim.step('_JKS_DETECT')
    if not hw['has_engine']:
        err('[engine] detect forgot Engine')
    sim.step('_JKS_STATUS')
    sim.require('+ Engine 0.1.0', 'status shows Engine')
    sim.log.clear()
    sim.step('_JKS_ENGINE_PING')
    if not sim.saw("REMOTE jks_engine {'action': 'ping'"):
        err('[engine] ping did not call the remote method: %s' % sim.log)
    sim.log.clear()
    sim.step('_JKS_SPOOLMAN_SYNC')
    if sim.saw('REMOTE'):
        err('[engine] Spoolman went to Engine without the spoolman feature')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.2.0 FEATURES=typo,crash,spoolman')
    sim.step('_JKS_SPOOLMAN_SYNC')
    if not sim.saw("'action': 'spoolman_sync'"):
        err('[engine] Spoolman did not go to Engine: %s' % sim.log)
    # no heartbeat: a button waits for Engine's ACK, silence drops it
    if hw['engine_waiting'] is not True:
        err('[engine] a call should wait for the ACK')
    sim.step('_JKS_ENGINE_BEAT')                    # old Engine: harmless
    sim.step('_JKS_ENGINE_ACK')
    if '_JKS_ENGINE_WATCH' in sim.timers or not hw['has_engine']:
        err('[engine] the ACK should stop the watch')
    sim.step('_JKS_SPOOLMAN_SYNC')
    p['idle_timeout'] = {'state': 'Printing'}       # busy: the answer waits in the queue
    sim.fire('_JKS_ENGINE_WATCH')
    if not hw['has_engine']:
        err('[engine] watch dropped Engine while the printer was busy')
    p['idle_timeout'] = {'state': 'Ready'}
    sim.fire('_JKS_ENGINE_WATCH')
    if hw['has_engine'] or hw['engine_features']:
        err('[engine] watch kept Engine after it went quiet')
    sim.require('did not answer', 'stop message')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.2.0 FEATURES=typo,crash,spoolman')
    sim.step('_JKS_ENGINE_BYE')
    if hw['has_engine']:
        err('[engine] BYE did not drop Engine')
    sim.require('JKS Engine stopped', 'bye message')
    sim.step('_JKS_ENGINE_SAY MSG=hello')
    sim.require('JKS Engine: hello', 'say')
    # Spoolman
    sim.step('_JKS_ENGINE_HELLO VERSION=0.2.0 FEATURES=typo,crash,spoolman')
    p['save_variables']['variables']['jks_material'] = 'PETG'
    sim.out.clear()
    sim.step('_JKS_ENGINE_SPOOL ID=68 NAME="#68 Siddament Red PLA+" MATERIAL="PLA+" FAMILY=PLA LEFT=46 ANNOUNCE=1')
    if hw['spool'].get('id') != 68 or p['save_variables']['variables']['jks_material'] != 'PLA':
        err('[engine] spool not stored or material not set: %s %s' % (hw['spool'], p['save_variables']['variables'].get('jks_material')))
    sim.require('Loaded material set to PLA', 'spool sets material')
    sim.step('_JKS_ENGINE_SPOOL ID=12 NAME="#12 Tool Green PCTG" MATERIAL=PCTG FAMILY=PCTG LEFT=1000')
    if p['save_variables']['variables']['jks_material'] != 'PCTG':
        err('[engine] exact material match not used')
    sim.step('_JKS_ENGINE_MENU')
    sim.require('Spool on the printer: #12 Tool Green PCTG - 1000 g left', 'menu shows the spool')
    sim.log.clear()
    sim.step('_JKS_SPOOL_SET ID=5')
    if not sim.saw("'action': 'spool_set', 'args': {'id': '5'}"):
        err('[engine] spool set did not reach Engine: %s' % sim.log)
    sim.step('_JKS_ENGINE_SPOOL ID=0')
    if hw['spool']:
        err('[engine] ID=0 did not clear the spool')
    # a calibration result: Macro saves it itself, Engine gets a copy after that
    sim.step('_JKS_ENGINE_HELLO VERSION=0.5.0 FEATURES=calibration')
    sim.log.clear()
    sim.step('_JKS_SAVE_CALIBRATION KEY=pa VALUE=0.031 MATERIAL="PLA Silk"')
    if p['save_variables']['variables'].get('jks_cal_pla_silk_pa') != 0.031:
        err('[engine] Macro must save a calibration itself when Engine is there')
    if not sim.saw("'action': 'save_calibration', 'args': {'key': 'pa', 'value': '0.031', 'material': 'PLA SILK'}"):
        err('[engine] Engine did not get a copy of the calibration: %s' % sim.log)
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.6 FEATURES=diagnostics')
    sim.log.clear()
    sim.step('_JKS_EXPORT_DIAGNOSTICS')
    if not sim.saw("'action': 'diagnostics'"):
        err('[engine] the diagnostics button did not reach Engine: %s' % sim.log)
    sim.step('_JKS_ENGINE_HELLO VERSION=0.2.0 FEATURES=typo,crash')
    sim.log.clear()
    sim.step('_JKS_SAVE_CALIBRATION KEY=pa VALUE=0.04 MATERIAL=PLA')
    if sim.saw('REMOTE') or p['save_variables']['variables'].get('jks_cal_pla_pa') != 0.04:
        err('[engine] an Engine without the calibration feature should not be asked: %s' % sim.log)
    p['print_stats']['state'] = 'printing'
    sim.out.clear()
    sim.step('_JKS_ENGINE_WARN TITLE="Not enough filament" MSG="about 13 g short"')
    sim.require('Pause the print', 'warning offers a pause while printing')
    sim.require('JKS Engine - Not enough filament: about 13 g short', 'warning in the console')
    p['print_stats']['state'] = 'standby'


def scenario_speed(macros, delayed):
    """JKS_SPEED: slow first layer, back up at a later layer, plans, menu."""
    p = printer_base({'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4},
                      'pause_resume': {}, 'save_variables': {}})
    p['print_stats']['state'] = 'printing'
    sim = Sim(macros, delayed, p, 'Speed')
    gm = p['gcode_move']
    st = p['gcode_macro _JKS_STATE']
    st['layer'] = 0
    sim.step('JKS_SPEED SPEED=70 UNTIL=2')
    if abs(gm['speed_factor'] - 0.7) > 0.001:
        err('[speed] 70%% now not set: %s' % gm['speed_factor'])
    sim.require('70% now, 100% from layer 2', 'message')
    sim.step('_JKS_LAYER_HOOK LAYER=1')
    if abs(gm['speed_factor'] - 0.7) > 0.001:
        err('[speed] changed too early at layer 1')
    sim.step('_JKS_LAYER_HOOK LAYER=2')
    if abs(gm['speed_factor'] - 1.0) > 0.001:
        err('[speed] not back to 100%% at layer 2: %s' % gm['speed_factor'])
    sim.step('JKS_SPEED DOWN=15')
    if abs(gm['speed_factor'] - 0.85) > 0.001:
        err('[speed] DOWN=15 gave %s' % gm['speed_factor'])
    sim.step('JKS_SPEED UP=500')
    if abs(gm['speed_factor'] - 3.0) > 0.001:
        err('[speed] UP is not capped at 300%%: %s' % gm['speed_factor'])
    sim.out.clear()
    sim.step('JKS_SPEED SPEED=100 PLAN="+2:80, 6:120 1:50 9:abc"')
    sim.require('80% at layer 4', 'relative plan')
    sim.require('120% at layer 6', 'plan')
    sim.require('skipped layer 1, already printed', 'past layer')
    sim.require("skipped '9:abc'", 'bad entry')
    sim.step('_JKS_LAYER_HOOK LAYER=4')
    if abs(gm['speed_factor'] - 0.8) > 0.001:
        err('[speed] plan layer 4 gave %s' % gm['speed_factor'])
    sim.step('_JKS_LAYER_HOOK LAYER=6')
    if abs(gm['speed_factor'] - 1.2) > 0.001:
        err('[speed] plan layer 6 gave %s' % gm['speed_factor'])
    sim.out.clear()
    sim.step('JKS_SPEED SPEED=60 UNTIL=3')
    sim.require('already printed', 'UNTIL in the past')
    sim.step('JKS_SPEED SPEED=90 UNTIL=+1 BACK=110')
    sim.step('_JKS_SPEED_MENU')
    sim.require('110% at layer 7', 'menu shows the plan')
    sim.step('_JKS_SPEED_DO SPEED=50')
    sim.step('JKS_SPEED')
    sim.step('JKS')
    sim.require('Speed (now 50%)', 'print menu shows the speed')
    # typed after the file started but before _JKS_PRINT_START (Happy Hare's gate check): kept
    p['virtual_sdcard'] = {'file_position': 300}
    p['print_stats']['filename'] = 'dot.gcode'
    macros['_JKS_LAYERS'].vars['start_mark'] = {'file': 'dot.gcode', 'pos': 900}
    sim.step('_JKS_LAYER_CLEAR QUIET=1')
    st['layer'] = 0
    sim.step('JKS_SPEED SPEED=70 UNTIL=2')
    p['virtual_sdcard']['file_position'] = 900
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=200')
    if abs(gm['speed_factor'] - 0.7) > 0.001 or 2 not in p['gcode_macro _JKS_LAYERS']['actions']:
        err('[speed] print start threw away a speed set while the file was starting: %s %s' % (gm['speed_factor'], p['gcode_macro _JKS_LAYERS']['actions']))
    # left over from a print cancelled outside JKS: cleared at the next start
    sim.step('JKS_SPEED SPEED=60 UNTIL=+3')
    p['virtual_sdcard']['file_position'] = 900
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=200')
    if abs(gm['speed_factor'] - 1.0) > 0.001 or p['gcode_macro _JKS_LAYERS']['actions']:
        err('[speed] a leftover speed plan survived print start: %s %s' % (gm['speed_factor'], p['gcode_macro _JKS_LAYERS']['actions']))


def scenario_km_extras(macros, delayed):
    """Things klipper-macros had: events, settings check, mesh check, plate Z autosave, LAZY_HOME, M300."""
    s = {'printer': {'kinematics': 'cartesian'},
         'extruder': {'nozzle_diameter': 0.4, 'min_extrude_temp': 170, 'max_extrude_only_distance': 50.0},
         'heater_bed': {}, 'bltouch': {'x_offset': -30.0, 'y_offset': 0.0}, 'pause_resume': {}, 'save_variables': {},
         'output_pin beeper': {'pwm': False},
         'gcode_macro pause': {'rename_existing': '_JKS_BASE_PAUSE'},
         'gcode_macro resume': {'rename_existing': '_JKS_BASE_RESUME'},
         'gcode_macro cancel_print': {'rename_existing': '_JKS_BASE_CANCEL_PRINT'},
         'bed_mesh': {'mesh_min': [30.0, 30.0], 'mesh_max': [190.0, 190.0], 'probe_count': [5, 5],
                      'zero_reference_position': [110.0, 110.0], 'fade_start': 1.0, 'fade_end': 10.0}}
    p = printer_base(s, (220, 220, 250))
    p['print_stats']['state'] = 'standby'
    sim = Sim(macros, delayed, p, 'KM extras')
    sim.step('_JKS_DETECT')
    cfg = p['gcode_macro _JKS_SETTINGS']
    # settings check
    sim.step('_JKS_SETTINGS_CHECK')
    sim.require('settings check: all good', 'defaults pass')
    cfg['travel_speed'], cfg['slow_cooldown'], cfg['beeper'] = 'fast', 'sometimes', 1
    sim.out.clear()
    sim.step('_JKS_SETTINGS_CHECK BOOT=1')
    sim.require("travel_speed is 'fast' - it needs a number", 'string number')
    sim.require("slow_cooldown is 'sometimes'", 'bad choice')
    sim.require('beeper is 1 - use True or False', 'bad bool')
    cfg['travel_speed'], cfg['slow_cooldown'], cfg['beeper'] = 150, 'auto', True
    sim.out.clear()
    sim.step('_JKS_SETTINGS_CHECK BOOT=1')
    if sim.out:
        err('[km] quiet boot check still printed: %s' % sim.out)
    # mesh check
    sim.step('_JKS_MESH_CHECK')
    sim.require('bed mesh check: all good', 'mesh fits')
    bm = p['configfile']['settings']['bed_mesh']
    bm['mesh_max'] = [200.0, 190.0]
    bm['zero_reference_position'] = [205.0, 110.0]
    sim.out.clear()
    sim.step('_JKS_MESH_CHECK BOOT=1')
    sim.require("mesh_max X 200.0 is out of the probe's reach - the highest it can probe is 190.0", 'reach')
    sim.require('zero_reference_position 205.0, 110.0 is outside the mesh', 'zero ref')
    # events
    cfg['event_gcode'] = {'pause': ['M117 a', 'M117 b'], 'end': 'M117 done'}
    sim.step('_JKS_ON_EVENT EVENT=pause CMD="M117 c"')
    sim.step('_JKS_ON_EVENT EVENT=bogus CMD="M117 x"')
    sim.require("'bogus' isn't an event", 'unknown event')
    sim.log.clear()
    sim.step('_JKS_EVENT EVENT=pause REASON=layer')
    for c in ('M117 a', 'M117 b', 'M117 c'):
        if c not in sim.log:
            err('[km] pause event did not run %s: %s' % (c, sim.log))
    sim.log.clear()
    sim.step('_JKS_EVENT EVENT=end')
    if 'M117 done' not in sim.log:
        err('[km] end event did not run: %s' % sim.log)
    sim.step('_JKS_ON_EVENT EVENT=pause CMD=')
    sim.log.clear()
    sim.step('_JKS_EVENT EVENT=pause')
    if 'M117 c' in sim.log:
        err('[km] cleared event still ran')
    sim.out.clear()
    sim.step('_JKS_ON_EVENT')
    sim.require('end: M117 done (settings)', 'list')
    # pause really fires the event
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.step('JKS_PAUSE')
    if 'M117 a' not in sim.log:
        err('[km] JKS_PAUSE did not fire the pause event')
    sim.step('_JKS_PROMPT_CLOSE')
    # plate Z autosave
    sv = p['save_variables']['variables']
    sv['jks_plate'] = 'smooth_pei'
    sv['jks_plate_offsets'] = {'smooth_pei': -0.05}
    st = p['gcode_macro _JKS_STATE']
    st['plate_z'] = -0.05
    p['gcode_move']['homing_origin']['z'] = -0.07
    sim.step('_JKS_PLATE_AUTOSAVE')
    if abs(sv['jks_plate_offsets']['smooth_pei'] + 0.07) > 1e-6 or st['plate_z'] is not None:
        err('[km] babystep not saved: %s %s' % (sv['jks_plate_offsets'], st['plate_z']))
    sim.require('you babystepped -0.020', 'autosave message')
    st['plate_z'] = -0.07
    p['gcode_move']['homing_origin']['z'] = 0.9
    sim.step('_JKS_PLATE_AUTOSAVE')
    if abs(sv['jks_plate_offsets']['smooth_pei'] + 0.07) > 1e-6:
        err('[km] a big jump was saved')
    st['plate_z'] = -0.07
    p['gcode_move']['homing_origin']['z'] = -0.09
    cfg['plate_autosave'] = False
    sim.step('_JKS_PLATE_AUTOSAVE')
    if abs(sv['jks_plate_offsets']['smooth_pei'] + 0.07) > 1e-6:
        err('[km] saved with plate_autosave off')
    cfg['plate_autosave'] = True
    # LAZY_HOME
    p['toolhead']['homed_axes'] = 'z'
    sim.log.clear()
    sim.step('LAZY_HOME AXES=XY')
    if 'G28 X Y' not in sim.log:
        err('[km] LAZY_HOME AXES=XY: %s' % sim.log)
    p['toolhead']['homed_axes'] = ''
    sim.log.clear()
    sim.step('LAZY_HOME')
    if 'G28' not in sim.log:
        err('[km] LAZY_HOME should home: %s' % sim.log)
    sim.log.clear()
    sim.step('LAZY_HOME')
    if any(l.startswith('G28') for l in sim.log):
        err('[km] LAZY_HOME homed again')
    # M300
    sim.log.clear()
    sim.step('M300 P50 S1000')
    if 'SET_PIN PIN=beeper VALUE=1' not in sim.log:
        err('[km] M300 did not beep: %s' % sim.log)
    cfg['beeper'] = False
    sim.log.clear()
    sim.step('M300')
    if any('SET_PIN' in l for l in sim.log):
        err('[km] M300 beeped with beeper off')


def scenario_other_mmus(macros, delayed):
    """AFC (Box Turtle) and standalone Trad Rack load / unload."""
    s = {'printer': {'kinematics': 'corexy'},
         'extruder': {'nozzle_diameter': 0.4, 'min_extrude_temp': 170, 'max_extrude_only_distance': 50.0},
         'pause_resume': {}, 'save_variables': {},
         'afc': {}, 'afc_stepper lane1': {}, 'afc_stepper lane2': {}, 'afc_lane lane3': {}}
    p = printer_base(s)
    p['print_stats']['state'] = 'standby'
    p['AFC'] = {'current_load': 'lane2'}
    sim = Sim(macros, delayed, p, 'AFC')
    sim.step('_JKS_DETECT')
    if p['gcode_macro _JKS_HW']['mmu_type'] != 'afc':
        err('[AFC] not detected')
    sim.step('JKS_UNLOAD')
    sim.require('TOOL_UNLOAD', 'AFC unload')
    sim.step('JKS_LOAD')
    sim.require('lane2 (last used)', 'AFC lane picker')
    sim.require('JKS_LOAD GATE=lane3', 'AFC lane sections found')
    sim.step('JKS_LOAD GATE=lane3')
    sim.require('TOOL_LOAD LANE=lane3', 'AFC load')
    if sim.saw('_JKS_EXTRUDE'):
        err('[AFC] drove the extruder itself')

    s = {'printer': {'kinematics': 'cartesian'},
         'extruder': {'nozzle_diameter': 0.4, 'min_extrude_temp': 170, 'max_extrude_only_distance': 50.0},
         'pause_resume': {}, 'trad_rack': {'lane_count': 6}}
    p = printer_base(s)
    p['print_stats']['state'] = 'standby'
    p['trad_rack'] = {'curr_lane': 4, 'active_lane': None}
    sim = Sim(macros, delayed, p, 'Trad Rack')
    sim.step('_JKS_DETECT')
    sim.step('JKS_UNLOAD')
    sim.require('TR_UNLOAD_TOOLHEAD MIN_TEMP=', 'TR unload')
    sim.step('JKS_LOAD')
    sim.require('Lane 4 (last used)', 'TR lane picker')
    sim.require('Lane 5', 'TR lane count from config')
    sim.step('JKS_LOAD GATE=1')
    sim.require('TR_LOAD_TOOLHEAD LANE=1', 'TR load')
    if sim.saw('_JKS_EXTRUDE'):
        err('[TR] drove the extruder itself')


SEVEN = {'0': 'abcdef', '1': 'bc', '2': 'abdeg', '3': 'abcdg', '4': 'bcfg', '5': 'acdfg', '6': 'acdefg', '7': 'abc', '8': 'abcdefg', '9': 'abcdfg'}


def check_temp_tower(sim, p):
    """Read the numbers back out of the moves, and check size, flow, bridges and fins."""
    c = p['gcode_macro _JKS_CAL']
    x0, y0, w, h, vals = c['x0'], c['y0'], c['w'], c['h'], c['vals']
    x = y = z = 0.0
    moves, on = [], False
    for l in sim.log:
        on = on or l.startswith('_JKS_CAL_DRAW')
        if not on or not l.startswith('G1 '):
            continue
        a = dict((t[0], float(t[1:])) for t in l[3:].split())
        n = (a.get('X', x), a.get('Y', y), a.get('Z', z))
        d = ((n[0] - x) ** 2 + (n[1] - y) ** 2) ** 0.5
        if a.get('E', 0) > 0 and d > 0:
            moves.append((x, y, n[0], n[1], n[2], a['E'] / d))
        elif d > 0 and a.get('E', 0) < 0:
            err('[Temp tower] a move pulls filament back')
        x, y, z = n
    flow = w * h / (3.14159 * 0.875 ** 2)
    if not moves or any(not 0.93 < m[5] / flow < 1.07 for m in moves):
        err('[Temp tower] a line is too thick or too thin')
    grams = sum(((m[2] - m[0]) ** 2 + (m[3] - m[1]) ** 2) ** 0.5 * m[5] for m in moves) * 3.14159 * 0.875 ** 2 / 1000 * 1.24
    if not 10 <= grams <= 18:
        err('[Temp tower] uses %.1f g' % grams)
    if abs(max(m[4] for m in moves) - 70) > 0.01 or len(vals) != 7:
        err('[Temp tower] should be 7 bands of 10mm')

    def ink(px, up, line):   # is there plastic at this spot of the number, in this line (0 = on the wall, 1 = outer)?
        zl = (int(up / h) + 1) * h
        return any(abs(m[4] - zl) < 0.01 and abs(m[1] - (y0 - (line + 0.5) * w)) < 0.01 and m[1] == m[3]
                   and min(m[0], m[2]) - w / 2 <= px <= max(m[0], m[2]) + w / 2 for m in moves)
    for i, v in enumerate(vals):
        base = 10.0 * i + 1
        for line in (0, 1):
            read = ''
            for k in range(3):
                left = x0 + 12 - 10 + k * 7.2
                at = {'a': (2.8, 7.7), 'g': (2.8, 4.5), 'd': (2.8, 0.9), 'f': (0.6, 5.7), 'b': (5.0, 5.7), 'e': (0.6, 2.3), 'c': (5.0, 2.3)}
                got = ''.join(sorted(s for s, (dx, up) in at.items() if ink(left + dx, base + up, line)))
                read += next((n for n, s in SEVEN.items() if s == got), '?')
            if read != str(int(v)):
                err('[Temp tower] band %d line %d reads %s, should be %s' % (i + 1, line, read, v))
        rows = [m for m in moves if abs(m[4] - (10 * i + 9.8)) < 0.01 and abs(m[2] - m[0]) > 25]
        if len(rows) < 24 or any(min(m[0], m[2]) > x0 + 24 - 3 * w or max(m[0], m[2]) < x0 + 49 + 3 * w for m in rows):
            err('[Temp tower] band %d bridge does not rest on both towers' % (i + 1))
    # the outer number line and the fins never start on air more than one line wide
    xr, last = x0 + 63, 0.0
    for gl in range(350):
        reach = max([max(m[0], m[2]) + w / 2 - xr for m in moves if abs(m[4] - (gl + 1) * h) < 0.01] or [0])
        if gl > 0 and reach - last > w + 0.03:
            err('[Temp tower] the fin jumps %.2f mm at layer %d' % (reach - last, gl))
        last = reach
    at = [sim.log.index('M109 S%d' % v) if 'M109 S%d' % v in sim.log else -1 for v in vals[1:]]
    if -1 in at or at != sorted(at):
        err('[Temp tower] temperatures not set in order: %s' % at)


def test_lines(sim):
    """Every printing move of a test: x, y, x2, y2, z, filament per mm, PA, M221 share, speed. And its flat number calls."""
    x = y = z = pa = 0.0
    share, f, on, out, calls = 1.0, 0.0, False, [], []
    for l in sim.log:
        on = on or l.startswith('_JKS_CAL_DRAW')
        if on and l.startswith('_JKS_CAL_END'):
            break
        if not on:
            continue
        if l.startswith('_JKS_CAL_TEXT '):
            calls.append(dict(t.split('=', 1) for t in l.split()[1:]))
        elif l.startswith('SET_PRESSURE_ADVANCE ADVANCE='):
            pa = float(l.split('ADVANCE=')[1].split()[0])
        elif l.startswith('M221 S'):
            share = float(l[6:]) / 100
        elif l.startswith('G1 '):
            a = dict((t[0], float(t[1:])) for t in l[3:].split())
            f = a.get('F', f)
            n = (a.get('X', x), a.get('Y', y), a.get('Z', z))
            d = ((n[0] - x) ** 2 + (n[1] - y) ** 2) ** 0.5
            if a.get('E', 0) > 0 and d > 0:
                out.append((x, y, n[0], n[1], n[2], a['E'] / d, pa, share, f / 60))
            x, y, z = n
    return out, calls


def off_line(px, py, m):
    """How far a point is from the middle of a printed line."""
    dx, dy = m[2] - m[0], m[3] - m[1]
    t = max(0.0, min(1.0, ((px - m[0]) * dx + (py - m[1]) * dy) / (dx * dx + dy * dy)))
    return ((px - m[0] - t * dx) ** 2 + (py - m[1] - t * dy) ** 2) ** 0.5


def check_flat_numbers(sim, p):
    """Read every flat number back from the lines on its layer, and keep it clear of everything else there."""
    c = p['gcode_macro _JKS_CAL']
    w, h = c['w'], c['h']
    lines, calls = test_lines(sim)
    for q in calls:
        size, z = float(q.get('SIZE', 5)), float(q.get('Z', h))
        sx, sg = size * 0.55, max(size * 0.3, 2 * w)
        text, rot, al = q['TEXT'], q.get('ROT') == '1', q.get('ALIGN', 'C')
        if not text or any(ch not in '0123456789.-XY' for ch in text):
            err('[%s] can not print the number "%s"' % (c['test'], text))
            continue
        widths = [0 if ch in '1.' else (0.8 * sx if ch == '-' else sx) for ch in text]
        long = sum(widths) + sg * (len(text) - 1)
        u = {'C': -long / 2, 'R': -long, 'L': 0}[al]
        X, Y = float(q['X']), float(q['Y'])

        def at(du, v):
            return (X - v, Y + u + du) if rot else (X + u + du, Y + v)
        box = [at(0, 0), at(long, size)]
        bx, by = sorted(b[0] for b in box), sorted(b[1] for b in box)
        near = [m for m in lines if abs(m[4] - z) < 0.001 and min(m[0], m[2]) < bx[1] + 2 * w and max(m[0], m[2]) > bx[0] - 2 * w
                and min(m[1], m[3]) < by[1] + 2 * w and max(m[1], m[3]) > by[0] - 2 * w]

        def ink(du, v):
            return any(off_line(*at(du, v), m) < 0.02 for m in near)
        read = ''
        for ch, wide in zip(text, widths):
            if ch in 'XY':
                read += ch if ink(0.75 * sx, 0.75 * size) and ink(0.25 * sx, 0.75 * size) else '?'
            elif ch == '1':
                read += '1' if ink(0, 0.25 * size) and ink(0, 0.75 * size) else '?'
            elif ch == '.':
                read += '.' if ink(0, 0.1 * size) and not ink(0, 0.3 * size) else '?'
            elif ch == '-':
                read += '-' if ink(wide / 2, size / 2) and not ink(wide / 2, size) else '?'
            else:
                spots = {'a': (0.5, 1), 'b': (1, 0.75), 'c': (1, 0.25), 'd': (0.5, 0), 'e': (0, 0.25), 'f': (0, 0.75), 'g': (0.5, 0.5)}
                got = ''.join(sorted(k for k, (a, b) in spots.items() if ink(a * sx, b * size)))
                read += next((n for n, v in SEVEN.items() if v == got), '?')
            u += wide + sg
        if read != text:
            err('[%s] a number reads %s, should be %s' % (c['test'], read, text))
        # nothing else on this layer may touch it (its own lines lie inside its box)
        for m in near:
            inside = all(bx[0] - 0.01 <= a <= bx[1] + 0.01 and by[0] - 0.01 <= b <= by[1] + 0.01 for a, b in ((m[0], m[1]), (m[2], m[3])))
            if not inside:
                steps = max(int((abs(m[2] - m[0]) + abs(m[3] - m[1])) / 0.2), 1)
                for k in range(steps + 1):
                    a, b = m[0] + (m[2] - m[0]) * k / steps, m[1] + (m[3] - m[1]) * k / steps
                    if bx[0] - 0.95 * w < a < bx[1] + 0.95 * w and by[0] - 0.95 * w < b < by[1] + 0.95 * w:
                        err('[%s] the number %s touches the test at X%.1f Y%.1f' % (c['test'], text, a, b))
                        break
                else:
                    continue
                break
    return lines, calls


def check_raised_numbers(sim, p, texts, mid, band, up0=1.0, tall=8.0, wall=None):
    """Read the raised number of every band back from the lines in front of the wall."""
    c = p['gcode_macro _JKS_CAL']
    w, h = c['w'], c['h']
    y0 = c['y0'] if wall is None else wall
    lines = [m for m in test_lines(sim)[0] if m[1] == m[3] and m[1] < y0]
    if len(c['vals']) != len(texts):
        err('[%s] has %d bands, should be %d' % (c['test'], len(c['vals']), len(texts)))
    stroke, cw, sg = max(1.2, 1.5 * w), tall * 0.7, tall * 0.2
    lo, hi = (3 * stroke / 2 + (tall - 3 * stroke) / 2) / 2, tall - (3 * stroke / 2 + (tall - 3 * stroke) / 2) / 2
    lo, hi = stroke + (tall - 3 * stroke) / 4, tall - stroke - (tall - 3 * stroke) / 4
    places = {'a': (cw / 2, tall - 0.3), 'g': (cw / 2, tall / 2 + 0.2), 'd': (cw / 2, stroke - 0.3), 'f': (0.6, hi), 'b': (cw - 0.6, hi), 'e': (0.6, lo), 'c': (cw - 0.6, lo)}
    for i, want in enumerate(texts):
        wide = sum(stroke if ch == '.' else cw for ch in want) + sg * (len(want) - 1)
        for line in (0, 1):
            at, read = mid - wide / 2, ''

            def ink(dx, up):
                zl = (int((band * i + up0 + up) / h) + 1) * h
                return any(abs(m[4] - zl) < 0.01 and abs(m[1] - (y0 - (line + 0.5) * w)) < 0.01
                           and min(m[0], m[2]) - w / 2 <= at + dx <= max(m[0], m[2]) + w / 2 for m in lines)
            for ch in want:
                if ch == '.':
                    read += '.' if ink(stroke / 2, stroke - 0.3) and not ink(stroke / 2, lo) else '?'
                    at += stroke + sg
                else:
                    got = ''.join(sorted(k for k, (dx, up) in places.items() if ink(dx, up)))
                    read += next((n for n, v in SEVEN.items() if v == got), '?')
                    at += cw + sg
            if read != want:
                err('[%s] band %d line %d reads %s, should be %s' % (c['test'], i + 1, line, read, want))


def check_retract_tower(sim, p, texts):
    """The retraction towers: every number readable, one pull back per trip over an open window."""
    c = p['gcode_macro _JKS_CAL']
    x0, y0, w, h, vals = c['x0'], c['y0'], c['w'], c['h'], c['vals']
    speed = c['test'] == 'retract_speed'
    name = '[%s tower]' % c['test']
    left, right = x0 + 24, x0 + 49          # the window
    x = y = z = 0.0
    owed, on, trips, moves = None, False, {}, []
    for l in sim.log:
        on = on or l.startswith('_JKS_CAL_DRAW')
        if on and l.startswith('_JKS_CAL_END'):
            break
        if not on or not l.startswith('G1 '):
            continue
        a = dict((t[0], float(t[1:])) for t in l[3:].split())
        n = (a.get('X', x), a.get('Y', y), a.get('Z', z))
        d = ((n[0] - x) ** 2 + (n[1] - y) ** 2) ** 0.5
        band = min(max(int((n[2] - h / 2) / 10), 0), len(vals) - 1)
        length, fr = (c['rt'], vals[band] * 60) if speed else (vals[band], 2100)
        if 'E' in a and d == 0:
            if owed is None:        # the purge line left it pulled back
                owed = -a['E']
            back = -owed            # push back exactly what was pulled, also from the band below
            owed += a['E']
            if a['E'] > 0 and abs(a['E'] - back) > 1e-6:
                err('%s pushes %s after pulling %.2f at %.2f mm' % (name, a['E'], back, n[2]))
            if a['E'] < 0 and abs(-a['E'] - length) > 1e-6 or abs(a['F'] - fr) > 1:
                err('%s band %d moves the filament %s at F%s, should be %s at F%s' % (name, band + 1, a['E'], a['F'], length, fr))
        elif 'E' in a:
            moves.append((x, y, n[0], n[1], n[2], a['E'] / d))
        elif min(x, n[0]) < left - 3 * w and max(x, n[0]) > right - w / 2 and abs(n[0] - x) > 25:
            if n[2] > h * 1.5 and abs(owed + length) > 1e-6:
                err('%s a trip over the window at %.2f mm is not pulled back (%.2f)' % (name, n[2], owed))
            trips[band] = trips.get(band, 0) + 1
        x, y, z = n
    flow = w * h / (3.14159 * 0.875 ** 2)
    if not moves or any(not 0.93 < m[5] / flow < 1.07 for m in moves):
        err('%s a line is too thick or too thin' % name)
    if len(vals) != len(texts) or abs(max(m[4] for m in moves) - 10 * len(texts)) > 0.01:
        err('%s should be %d bands of 10mm' % (name, len(texts)))
    if any(trips.get(b, 0) < 40 for b in range(len(vals))):
        err('%s too few trips over the window to show strings: %s' % (name, trips))
    stroke, places = max(1.2, 1.5 * w), {'a': (2.8, 7.7), 'g': (2.8, 4.5), 'd': (2.8, 0.9), 'f': (0.6, 5.7), 'b': (5.0, 5.7), 'e': (0.6, 2.3), 'c': (5.0, 2.3)}
    for i, want in enumerate(texts):
        wide = sum(stroke if ch == '.' else 5.6 for ch in want) + 1.6 * (len(want) - 1)
        for line in (0, 1):
            at, read = x0 + 12 - wide / 2, ''

            def ink(dx, up):
                zl = (int((10 * i + 1 + up) / h) + 1) * h
                return any(abs(m[4] - zl) < 0.01 and abs(m[1] - (y0 - (line + 0.5) * w)) < 0.01 and m[1] == m[3]
                           and min(m[0], m[2]) - w / 2 <= at + dx <= max(m[0], m[2]) + w / 2 for m in moves)
            for ch in want:
                if ch == '.':
                    read += '.' if ink(stroke / 2, 0.9) and not ink(stroke / 2, 2.3) else '?'
                    at += stroke + 1.6
                else:
                    got = ''.join(sorted(s for s, (dx, up) in places.items() if ink(dx, up)))
                    read += next((n for n, s in SEVEN.items() if s == got), '?')
                    at += 5.6 + 1.6
            if read != want:
                err('%s band %d line %d reads %s, should be %s' % (name, i + 1, line, read, want))
        # nothing but the bridge may cross the window
        for m in moves:
            if 10 * i < m[4] - h / 2 < 10 * (i + 1) and min(m[0], m[2]) < left + 1 and max(m[0], m[2]) > right - 1 and m[4] < 10 * (i + 1) - 1.5 * h:
                err('%s something is printed across the window at %.2f mm' % (name, m[4]))
                break


def scenario_cal(macros, delayed):
    """Calibration wizards on a BLTouch CoreXY, then a Cartographer one."""
    s = {
        'printer': {'kinematics': 'corexy'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'rotation_distance': 7.5,
                     'pressure_advance': 0.0, 'max_extrude_only_distance': 50.0},
        'stepper_x': {}, 'stepper_y': {}, 'stepper_z': {}, 'tmc2209 stepper_x': {},
        'heater_bed': {}, 'bltouch': {}, 'screws_tilt_adjust': {}, 'axis_twist_compensation': {},
        'pause_resume': {}, 'save_variables': {}, 'skew_correction': {}, 'fan': {},
        'bed_mesh': {'mesh_min': (10.0, 10.0), 'mesh_max': (290.0, 290.0), 'probe_count': (5, 5)},
    }
    p = printer_base(s, (300, 300, 300))
    p['print_stats']['state'] = 'standby'
    p['gcode_move']['homing_origin'] = {'x': 0.0, 'y': 0.0, 'z': -0.03}
    sv = p['save_variables']['variables']
    sv.update({'jks_material': 'PLA', 'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass'})
    p['bed_mesh']['profiles']['jks_adaptive'] = {}
    sim = Sim(macros, delayed, p, 'Calibrate')
    sim.step('_JKS_DETECT')
    sim.step('JKS')
    sim.require('Calibrate|JKS_CALIBRATE', 'calibrate in the main menu')
    sim.step('JKS_CALIBRATE')
    sim.require('Next step: 1. Hardware check', 'first-time next step')
    sim.require('Start: 1. Hardware check|_JKS_CAL_HW|primary', 'one press starts it')
    if sum('prompt_button ' in o or 'prompt_footer_button ' in o for o in sim.out[max(i for i, o in enumerate(sim.out) if 'prompt_begin' in o):]) > 10:
        err('[Calibrate] the Calibrate popup is long again')
    sim.step('_JKS_CAL_MENU GROUP=printer')
    sim.require('1. Hardware check - next|_JKS_CAL_HW|primary', 'next step highlighted')
    sim.out.clear()
    sim.step('_JKS_CAL_PA')
    sim.require('Heads up: not done yet - hardware check, PID', 'material test warns about machine steps')
    sim.out.clear()
    sim.step('_JKS_CAL_MENU GROUP=printer')
    sim.step('_JKS_CAL_MENU GROUP=filament')
    for want in ('1. Hardware check', '4. Level the bed', '6. Axis twist', '9. Skew', '10. Temperature tower (PLA)', '11. Max flow (PLA)', '12. Pressure advance (PLA)', '14. Retraction (PLA)'):
        sim.require(want, 'calibrate menu item')
    order = [next((k for k, o in enumerate(sim.out) if w in o), -1) for w in ('Dry the filament first', '10. Temperature tower', '11. Max flow', '12. Pressure advance', '13. Flow', '14. Retraction', '15. Bridging')]
    if -1 in order or order != sorted(order):
        err('calibrate menu: material steps out of order (dry, temp, max flow, PA, flow, retraction, bridging): %s' % order)
    sim.require('7. Input shaper|_JKS_CAL_RINGING', 'printed ringing test without an accelerometer')
    sim.require('8. Max speed and acceleration', 'speed test step')
    # hardware
    sim.step('_JKS_CAL_BUZZ_MENU')
    sim.require('_JKS_CAL_DO ACTION=buzz STEPPER=stepper_x', 'buzz stepper_x')
    sim.require('_JKS_CAL_DO ACTION=buzz STEPPER=extruder', 'buzz extruder')
    if sim.saw('STEPPER=tmc2209'):
        err('[Calibrate] driver sections offered as motors')
    sim.step('_JKS_CAL_DO ACTION=buzz STEPPER=stepper_x')
    sim.require('STEPPER_BUZZ STEPPER=stepper_x', 'buzz runs')
    sim.step('_JKS_CAL_DO ACTION=endstops')
    sim.step('_JKS_CAL_DO ACTION=hw_ok')
    # PID
    sim.step('_JKS_CAL_PID_MENU')
    sim.require('Nozzle at 210C', 'PID at the material temp')
    sim.step('_JKS_CAL_PID HEATER=extruder TARGET=210')
    sim.require('PID_CALIBRATE HEATER=extruder TARGET=210', 'PID runs')
    if True:
        i = max(k for k, l in enumerate(sim.log) if l.startswith('PID_CALIBRATE'))
        if 'M106 S255' not in sim.log[i - 3:i] or 'M106 S0' not in sim.log[i + 1:i + 3]:
            err('nozzle PID should run with the part fan at the PLA print speed, then turn it off: %s' % sim.log[i - 3:i + 3])
        sim.require('with the part fan at 100%', 'PID says the fan is on')
        sim.step('_JKS_CAL_PID HEATER=heater_bed TARGET=60')
        i = max(k for k, l in enumerate(sim.log) if l.startswith('PID_CALIBRATE'))
        if 'M106 S0' not in sim.log[i - 3:i] or any(l.startswith('M106 S2') for l in sim.log[i - 3:i]):
            err('bed PID should run with the part fan off: %s' % sim.log[i - 3:i + 1])
        sim.step('_JKS_CAL_PID HEATER=extruder TARGET=240 FAN=40')
        i = max(k for k, l in enumerate(sim.log) if l.startswith('PID_CALIBRATE'))
        if 'M106 S102' not in sim.log[i - 3:i]:
            err('PID FAN=40 should set 40 percent: %s' % sim.log[i - 3:i + 1])
    sim.step('_JKS_CAL_SAVE_CONFIG NAME=pid')
    sim.require('BED_MESH_PROFILE REMOVE=jks_adaptive', 'test mesh not saved into printer.cfg')
    sim.require('SAVE_CONFIG', 'save config')
    # extruder 100mm test
    sim.step('_JKS_CAL_EXTRUDER')
    p['extruder']['can_extrude'] = True
    sim.step('_JKS_CAL_EXT RUN=1')
    sim.step('_JKS_CAL_EXTRUDER LEFT=22')
    sim.require('SET_EXTRUDER_ROTATION_DISTANCE EXTRUDER=extruder DISTANCE=7.3500', 'new rotation distance')
    sim.step('_JKS_CAL_EXTRUDER LEFT=95')
    sim.require('too far off 100', 'silly measurement refused')
    # level + Z
    sim.step('_JKS_CAL_LEVEL_MENU')
    sim.require('Show which way to turn each screw', 'screws tilt offered')
    sim.step('_JKS_CAL_DO ACTION=screws')
    sim.require('SCREWS_TILT_CALCULATE', 'screws tilt runs')
    sim.step('_JKS_CAL_DO ACTION=mesh')
    sim.require('BED_MESH_CALIBRATE PROFILE=default', 'full mesh')
    sim.step('_JKS_CAL_Z_MENU')
    sim.require('Start the paper test', 'paper test for a BLTouch')
    sim.require('Save my babystep (-0.030 mm)', 'babystep offered')
    sim.step('_JKS_CAL_DO ACTION=z_paper')
    sim.require('PROBE_CALIBRATE', 'paper test runs')
    sim.step('_JKS_CAL_DO ACTION=babystep')
    sim.require('Z_OFFSET_APPLY_PROBE', 'babystep saved')
    sim.step('_JKS_CAL_SAVE_CONFIG NAME=z_offset')
    sim.step('_JKS_CAL_DO ACTION=twist')
    sim.require('AXIS_TWIST_COMPENSATION_CALIBRATE', 'twist runs')
    sim.step('_JKS_CAL_SAVE_CONFIG NAME=twist')
    # skew
    sim.step('_JKS_CAL_SKEW AC=140.4 BD=141.6 AD=99.8')
    sim.require('SET_SKEW XY=140.4,141.6,99.8', 'skew set')
    sim.step('_JKS_CAL_SAVE_CONFIG NAME=skew')
    # pressure advance test through print start
    sim.step('_JKS_CAL_PA')
    sim.step('_JKS_CAL_PA GO=1 START=0 STEP=0.01')
    sim.require('SKEW_PROFILE LOAD=jks', 'skew loaded at print start')
    sim.require('drawing the pa test', 'print start hands over to the test')
    sim.require('SET_PRESSURE_ADVANCE ADVANCE=0.1', 'last PA line')
    sim.require('action:prompt_begin Pick the sharpest arrow (PLA)', 'PA pick popup')
    if p['gcode_macro _JKS_STATE']['phase'] != 'idle':
        err('[Calibrate] PA test did not finish: %s' % p['gcode_macro _JKS_STATE'])
    # the pick popup gets covered (main menu, a pause): it must still be reachable
    if not sv.get('jks_cal_pending'):
        err('[Calibrate] waiting result not remembered: %s' % sv.get('jks_cal_pending'))
    sim.step('JKS')
    sim.require('Pick your last test result', 'main menu offers the waiting result')
    sim.step('_JKS_PROMPT_CLOSE')
    sim.out.clear()
    sim.step('JKS_PICK')
    sim.require('action:prompt_begin Pick the sharpest arrow (PLA)', 'JKS_PICK reopens the waiting result')
    sim.step('_JKS_CAL_PICK KEY=pa VALUE=0.04 MATERIAL=PLA')
    if sv.get('jks_cal_pending'):
        err('[Calibrate] waiting result not cleared after picking')
    if sv.get('jks_cal_pla_pa') != 0.04:
        err('[Calibrate] PA not saved: %s' % sv)
    # flow test
    sim.step('_JKS_CAL_FLOW GO=1 CENTER=1.0 STEP=0.05')
    sim.require('M221 S90.0', 'first flow square')
    sim.require('M221 S110.0', 'last flow square')
    sim.require('110% (square 5)', 'flow pick popup')
    sim.step('_JKS_CAL_PICK KEY=flow VALUE=0.95 MATERIAL=PLA')
    if sv.get('jks_cal_pla_flow') != 0.95:
        err('[Calibrate] flow not saved: %s' % sv)
    # max flow
    sim.step('_JKS_CAL_MAX_FLOW')
    sim.step('_JKS_CAL_MF_START')
    sim.require('Max flow: 4 mm3/s', 'first step')
    sim.step('_JKS_CAL_MF_STEP N=1')
    sim.require('It struggled - save 4', 'struggle saves the step before')
    sim.step('_JKS_CAL_MF_SAVE VALUE=4')
    if sv.get('jks_cal_pla_max_flow') != 4.0:
        err('[Calibrate] max flow not saved: %s' % sv)
    # bridging: flow first, then speed with the picked flow
    sim.step('_JKS_CAL_BRIDGE')
    sim.require('15. Bridging (PLA)', 'bridging menu')
    sim.log.clear()
    sim.out.clear()
    sim.step('_JKS_CAL_BRIDGE GO=1 KIND=flow START=0.7 STEP=0.1')
    sim.require('drawing the bridge test', 'print start hands over to the bridge test')
    sim.require('110% flow (bridge 5)', 'bridge flow pick popup')
    sim.require('M106 S255', 'full fan on the bridges')
    e_total, xs, ys, zmax, zc = 0.0, [], [], 0.0, 0.0
    for l in sim.log:
        mo = re.match(r'G1 (.*)', l)
        if not mo:
            continue
        a = dict((t[0], float(t[1:])) for t in mo.group(1).split() if t[0] in 'XYZE')
        zc = a.get('Z', zc)
        if a.get('E', 0) > 0 and ('X' in a or 'Y' in a):
            e_total += a['E']
            xs.append(a.get('X', xs[-1] if xs else 0))
            ys.append(a.get('Y', ys[-1] if ys else 0))
            zmax = max(zmax, zc)
    grams = e_total * 3.14159 * 0.875 ** 2 / 1000 * 1.24
    if not 0.5 < grams < 3.0:
        err('[Calibrate] bridge test should use about 1.5 g, drew %.2f g' % grams)
    if xs and (min(xs) < 100 or max(xs) > 200 or min(ys) < 115 or max(ys) > 180):
        err('[Calibrate] bridge test drawn outside its box: X %.1f-%.1f Y %.1f-%.1f' % (min(xs), max(xs), min(ys), max(ys)))
    if not 5.0 < zmax < 6.0:
        err('[Calibrate] bridge test should top out just over 5mm: %.2f' % zmax)
    check_flat_numbers(sim, p)
    if os.environ.get('JKS_DUMP_BRIDGE'):
        open(os.environ['JKS_DUMP_BRIDGE'], 'w').write('\n'.join(sim.log))
    print('  bridge test: %.2f g, X %.1f-%.1f, Y %.1f-%.1f, top %.2f mm' % (grams, min(xs), max(xs), min(ys), max(ys), zmax))
    if sv.get('jks_cal_pending', {}).get('kind') != 'flow':
        err('[Calibrate] bridge pending result lost its kind: %s' % sv.get('jks_cal_pending'))
    sim.step('_JKS_CAL_PICK KEY=bridge_flow VALUE=0.9 MATERIAL=PLA')
    if sv.get('jks_cal_pla_bridge_flow') != 0.9 or 'bridge' not in sv.get('jks_cal_done', []):
        err('[Calibrate] bridge flow not saved or not ticked: %s' % sv)
    sim.require('Bridge flow ratio', 'tells you where it goes in the slicer')
    sim.out.clear()
    sim.step('_JKS_CAL_BRIDGE GO=1 KIND=speed START=10 STEP=10')
    sim.require('50 mm/s (bridge 5)', 'bridge speed pick popup')
    sim.require('90% bridge flow', 'speed test uses the picked flow')
    sim.step('_JKS_CAL_PICK KEY=bridge_speed VALUE=30 MATERIAL=PLA')
    if sv.get('jks_cal_pla_bridge_speed') != 30.0:
        err('[Calibrate] bridge speed not saved: %s' % sv)
    sim.step('_JKS_CAL_BRIDGE')
    sim.require('Saved for PLA: flow 90%, speed 30 mm/s', 'bridging menu shows the saved values')
    # speed test: mark, run, result
    p['print_stats']['state'] = 'standby'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_SPEED')
    sim.require('Test 300 mm/s, 3000 mm/s2', 'speed test offers the config limits')
    sim.step('_JKS_CAL_SPEED_MARK VELOCITY=375 ACCEL=3750')
    sim.require('prompt_begin Mark the spot', 'mark popup')
    sim.step('_JKS_CAL_SPEED_RUN')
    sim.require('SET_VELOCITY_LIMIT VELOCITY=375.0 ACCEL=3750.0', 'test limits set')
    sim.require('prompt_begin Is it back on the mark?', 'asks if it moved')
    if not sim.log or not any(l.startswith('SET_VELOCITY_LIMIT VELOCITY=300') for l in sim.log):
        err('[Calibrate] speed test did not put the limits back')
    sim.step('_JKS_CAL_SPEED_RESULT OK=0')
    sim.require('Try 25% slower', 'failed run offers slower')
    sim.step('_JKS_CAL_SPEED_RESULT OK=1')
    if sv.get('jks_speed_ok') != {'v': 375.0, 'a': 3750.0}:
        err('[Calibrate] speed pass not saved: %s' % sv.get('jks_speed_ok'))
    # ringing test print, then the frequency maths
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_RINGING')
    sim.require('Print the ringing test', 'ringing popup')
    sim.step('_JKS_CAL_RINGING GO=1')
    sim.require('SET_PRESSURE_ADVANCE ADVANCE=0', 'PA off for the ringing test')
    sim.require('SET_VELOCITY_LIMIT ACCEL=1200', 'first band accel (40% of 3000)')
    sim.require('SET_VELOCITY_LIMIT ACCEL=3000', 'top band at max accel')
    sim.require('prompt_begin Measure the ripples', 'ringing result popup')
    cr = p['gcode_macro _JKS_CAL']
    check_raised_numbers(sim, p, ['1200', '1500', '1800', '2100', '2400', '2700', '3000'], cr['x0'] + 20, 10)
    if not any(l.startswith('SET_VELOCITY_LIMIT VELOCITY=') for l in sim.log):
        err('[Calibrate] ringing test did not put the limits back')
    pend = sv.get('jks_cal_pending', {})
    if pend.get('test') != 'ringing' or not pend.get('v'):
        err('[Calibrate] ringing pending result missing speed: %s' % pend)
    v = pend.get('v', 0)
    sim.out.clear()
    sim.step('_JKS_CAL_SHAPER AXIS=X DISTANCE=%s COUNT=6' % (v * 6 / 45.0))
    sim.require('X rings at 45.0 Hz', 'frequency from the measurement')
    sim.require('shaper_freq_x: 45.0', 'printer.cfg line')
    sim.step('_JKS_CAL_SHAPER AXIS=Y DISTANCE=1 COUNT=6')
    sim.require('outside what printers ring at', 'silly numbers rejected')
    sim.step('_JKS_CAL_SHAPER AXIS=Y DISTANCE=%s COUNT=5' % (v * 5 / 38.0))
    if sv.get('jks_shaper_y') != 38.0 or sv.get('jks_cal_pending'):
        err('[Calibrate] Y shaper not saved or pending not cleared: %s %s' % (sv.get('jks_shaper_y'), sv.get('jks_cal_pending')))
    # shaper already set + a high max_accel: notice shown, top band capped (Larry: 5400 shifted Y with the shaper off)
    acc0 = p['toolhead']['max_accel']
    p['toolhead']['max_accel'] = 7400.0
    p['configfile']['settings']['input_shaper'] = {'shaper_freq_x': 52.4, 'shaper_freq_y': 38.6}
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_RINGING')
    sim.require('already set (X 52.4 Hz, Y 38.6 Hz)', 'shaper already set notice')
    sim.step('_JKS_CAL_RINGING GO=1')
    sim.require('SET_VELOCITY_LIMIT ACCEL=4500', 'ringing top band capped at cal_ringing_max_accel')
    if any(l.startswith('SET_VELOCITY_LIMIT ACCEL=') and float(l.split('ACCEL=')[1].split()[0]) > 4500 for l in sim.log):
        err('[Calibrate] ringing test went past cal_ringing_max_accel')
    p['toolhead']['max_accel'] = acc0
    del p['configfile']['settings']['input_shaper']
    sv.pop('jks_cal_pending', None)
    done = set(sv.get('jks_cal_done', []))
    for k in ('hardware', 'pid', 'extruder', 'level', 'z_offset', 'twist', 'shaper', 'speed', 'skew', 'pa', 'flow', 'max_flow'):
        if k not in done:
            err('[Calibrate] %s not ticked as done: %s' % (k, sorted(done)))
    sim.out.clear()
    sim.step('_JKS_CAL_MENU GROUP=filament')
    sim.require('12. Pressure advance (PLA) (done)', 'menu shows done steps')
    sim.step('JKS_CALIBRATE')
    sim.require('Next step: Dry the filament first (PLA)', 'drying is the first material step')
    sim.step('_JKS_DRY_MARK MATERIAL=PLA')
    sim.require('Next step: 10. Temperature tower (PLA)', 'next step after the done ones')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_TEMP')
    if sim.saw('Heads up: not done yet'):
        err('[Calibrate] warned although every machine step is done')
    # a test can be paused and stopped part way (one step per timer tick)
    sim.autotick = False
    sim.out.clear(); sim.log.clear()
    p['pause_resume']['is_paused'] = False
    sim.step('_JKS_CAL_PA GO=1 START=0 STEP=0.01')
    for _ in range(4):
        sim.fire('_JKS_CAL_TICK')
    sim.step('JKS')
    sim.require('Stop the test', 'stop button while a test runs')
    sim.step('JKS_PAUSE')
    sim.require('prompt_begin Print paused', 'test pauses')
    before = len([l for l in sim.log if l.startswith('SET_PRESSURE_ADVANCE ADVANCE=')])
    sim.fire('_JKS_CAL_TICK')
    if len([l for l in sim.log if l.startswith('SET_PRESSURE_ADVANCE ADVANCE=')]) != before:
        err('[Calibrate] the test kept drawing while paused')
    p['extruder']['target'] = 210.0
    sim.step('JKS_RESUME')
    sim.fire('_JKS_CAL_TICK')
    sim.require('SET_PRESSURE_ADVANCE ADVANCE=0.04', 'test carries on after resume')
    sim.step('JKS_CANCEL_PRINT')
    sim.require('JKS: test stopped.', 'test stops')
    if '_JKS_CAL_TICK' in sim.timers or p['gcode_macro _JKS_CAL']['running']:
        err('[Calibrate] test timer still running after stop')
    if sim.saw('Pick the sharpest arrow'):
        err('[Calibrate] a stopped test asked for a result')
    sim.autotick = True
    # temperature tower and retraction
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_TEMP')
    sim.require('225 to 195C', 'temp tower range from the material')
    sim.step('_JKS_CAL_TEMP GO=1')
    sim.require('EXTRUDER_TEMP=225', 'tower starts at the hottest band')
    sim.require('M109 S195', 'last band temperature')
    sim.require('225C (band 1 - bottom)', 'temp pick popup, bottom')
    sim.require('195C (band 7 - top)', 'temp pick popup, top')
    check_temp_tower(sim, p)
    sim.step('_JKS_CAL_PICK KEY=temp VALUE=205 MATERIAL=PLA')
    if sv.get('jks_cal_pla_temp') != 205:
        err('[Calibrate] temp not saved: %s' % sv)
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_RETRACT GO=1 START=0.2 STEP=0.2')
    sim.require('EXTRUDER_TEMP=205', 'retraction test uses the picked temperature')
    sim.require('G1 E-1.4 F2100', 'last retraction band')
    sim.require('0.2mm (band 1 - bottom)', 'retract pick popup, bottom')
    sim.require('1.4mm (band 7 - top)', 'retract pick popup, top')
    check_retract_tower(sim, p, ['0.2', '0.4', '0.6', '0.8', '1.0', '1.2', '1.4'])
    for start, step, texts in ((0.65, 0.05, ['0.65', '0.7', '0.75', '0.8', '0.85', '0.9', '0.95']),
                               (1, 1, ['1.0', '2.0', '3.0', '4.0', '5.0', '6.0', '7.0'])):
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_CAL_RETRACT GO=1 START=%s STEP=%s' % (start, step))
        check_retract_tower(sim, p, texts)
    sim.step('_JKS_CAL_PICK KEY=retract VALUE=0.6 MATERIAL=PLA')
    if sv.get('jks_cal_pla_retract') != 0.6:
        err('[Calibrate] retract not saved: %s' % sv)
    sim.require("Put it in Orca", 'no firmware retraction - tell them to set it in Orca')

    # Cartographer + accelerometer: no paper test, shaper offered
    s2 = {
        'printer': {'kinematics': 'corexy'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
        'cartographer': {}, 'resonance_tester': {}, 'adxl345': {}, 'z_tilt': {},
        'pause_resume': {}, 'save_variables': {},
        'bed_mesh': {'mesh_min': (50.0, 50.0), 'mesh_max': (320.0, 290.0), 'probe_count': (25, 25)},
    }
    p2 = printer_base(s2, (393, 388, 380))
    p2['print_stats']['state'] = 'standby'
    p2['gcode_move']['homing_origin'] = {'x': 0.0, 'y': 0.0, 'z': 0.0}
    sim2 = Sim(macros, delayed, p2, 'Calibrate Carto')
    p2['gcode_macro _JKS_SETTINGS']['nozzle_contact_probe'] = True
    p2['gcode_macro _JKS_SETTINGS']['touch_home_cmd'] = 'CARTOGRAPHER_TOUCH_HOME'
    KNOWN.add('CARTOGRAPHER_TOUCH_HOME')
    sim2.step('_JKS_DETECT')
    sim2.step('_JKS_CAL_MENU GROUP=printer')
    sim2.require('7. Input shaper', 'shaper offered with an accelerometer')
    sim2.require('Tick steps done before JKS', 'tick machine steps offered')
    sim2.step('_JKS_CAL_MARK_MACHINE')
    sim2.require('[  ] 2. Heater tuning (PID)', 'unticked to start')
    for k in ('hardware', 'pid', 'extruder', 'level', 'z_offset', 'shaper', 'speed', 'pid'):
        sim2.step('_JKS_CAL_MARK_MACHINE TOGGLE=' + k)
    sim2.require('[x] 7. Input shaper', 'ticked shows [x]')
    sim2.step('_JKS_CAL_MARK_MACHINE SAVE=1')
    d2 = p2['save_variables']['variables'].get('jks_cal_done', [])
    if d2 != ['hardware', 'extruder', 'level', 'z_offset', 'shaper', 'speed']:
        err('[Calibrate Carto] only the ticked steps should be saved: %s' % d2)
    sim2.out.clear(); sim2.log.clear()
    sim2.step('JKS_CALIBRATE')
    sim2.require('Next step: 2. Heater tuning (PID)', 'half-done setup: next is the unticked step')
    sim2.step('_JKS_CAL_MARK_MACHINE')
    sim2.step('_JKS_CAL_MARK_MACHINE TOGGLE=pid')
    sim2.step('_JKS_CAL_MARK_MACHINE SAVE=1')
    d2 = p2['save_variables']['variables'].get('jks_cal_done', [])
    if sorted(d2) != sorted(['hardware', 'pid', 'extruder', 'level', 'z_offset', 'shaper', 'speed']):
        err('[Calibrate Carto] machine steps not ticked right: %s' % d2)
    sim2.out.clear(); sim2.log.clear()
    sim2.step('JKS_CALIBRATE')
    sim2.require('Next step: Dry the filament first (PLA)', 'drying first after the machine steps')
    sim2.step('_JKS_DRY_MARK MATERIAL=PLA')
    sim2.require('Next step: 10. Temperature tower (PLA)', 'material steps next after ticking')
    sim2.step('_JKS_CAL_MENU GROUP=printer')
    if sim2.saw('Tick steps done before JKS'):
        err('[Calibrate Carto] tick button still shown')
    sim2.step('_JKS_CAL_Z_MENU')
    if sim2.saw('Start the paper test') or sim2.saw('Save my babystep'):
        err('[Calibrate Carto] paper test or empty babystep offered for Cartographer')
    sim2.step('_JKS_CAL_DO ACTION=shaper')
    sim2.require('SHAPER_CALIBRATE', 'shaper runs')
    sim2.step('_JKS_CAL_DO ACTION=mesh')
    sim2.require('CARTOGRAPHER_TOUCH_HOME', 'touch home before the full mesh')
    sim2.step('_JKS_CAL_PA GO=1 START=0 STEP=0.01')
    sim2.require('SET_PRESSURE_ADVANCE ADVANCE=0.1', 'PA test on Chris-sized bed')


def drawn(sim):
    """Filament (g), X/Y range and top Z of what a test printed, from the sim log."""
    e_total, xs, ys, zmax, zc, xc, yc = 0.0, [], [], 0.0, 0.0, 0.0, 0.0
    for l in sim.log:
        mo = re.match(r'G1 (.*)', l)
        if not mo:
            continue
        a = dict((t[0], float(t[1:])) for t in mo.group(1).split() if t[0] in 'XYZE')
        zc = a.get('Z', zc)
        if a.get('E', 0) > 0 and ('X' in a or 'Y' in a):
            e_total += a['E']
            xs += [xc, a.get('X', xc)]
            ys += [yc, a.get('Y', yc)]
            zmax = max(zmax, zc)
        xc, yc = a.get('X', xc), a.get('Y', yc)
    g = e_total * 3.14159 * 0.875 ** 2 / 1000 * 1.24
    return g, (min(xs) if xs else 0), (max(xs) if xs else 0), (min(ys) if ys else 0), (max(ys) if ys else 0), zmax


def scenario_cal_more(macros, delayed):
    """16. More material tests and 17. More printer checks."""
    s = {
        'printer': {'kinematics': 'corexy', 'max_accel': 5000, 'square_corner_velocity': 5.0},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'pressure_advance': 0.0},
        'extruder1': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
        'stepper_x': {'endstop_pin': 'tmc2209_stepper_x:virtual_endstop'}, 'stepper_x1': {},
        'stepper_y': {'endstop_pin': 'tmc2209_stepper_y:virtual_endstop'}, 'stepper_z': {'endstop_pin': 'probe:z_virtual_endstop'},
        'tmc2209 stepper_x': {'driver_sgthrs': 80, 'diag_pin': '^PG6'}, 'tmc2209 stepper_x1': {'driver_sgthrs': 80, 'diag_pin': '^PG9'},
        'tmc2209 stepper_y': {'driver_sgthrs': 100, 'diag_pin': '^PG10'},
        'heater_bed': {}, 'bltouch': {}, 'screws_tilt_adjust': {}, 'firmware_retraction': {},
        'pause_resume': {}, 'save_variables': {}, 'fan': {}, 'fan_generic aux': {}, 'heater_fan hotend': {},
        'bed_mesh': {'mesh_min': (10.0, 10.0), 'mesh_max': (290.0, 290.0), 'probe_count': (5, 5)},
    }
    p = printer_base(s, (300, 300, 300))
    p['print_stats']['state'] = 'standby'
    p['extruder1'] = {'temperature': 24.0, 'target': 0.0}
    p['fan'] = {'speed': 0.0, 'rpm': None}
    p['fan_generic aux'] = {'speed': 0.0, 'rpm': 0}
    p['heater_fan hotend'] = {'speed': 0.0, 'rpm': 6100}
    p['probe'] = {'last_z_result': 1.0, 'last_query': False}
    p['toolhead']['estimated_print_time'] = 1000.0
    sv = p['save_variables']['variables']
    sv.update({'jks_material': 'PLA', 'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass',
               'jks_cal_pla_pa': 0.04, 'jks_cal_pla_retract': 0.6})
    sim = Sim(macros, delayed, p, 'Cal more')
    sim.step('_JKS_DETECT')
    sim.step('JKS_CALIBRATE')
    sim.require('More PLA tests|_JKS_CAL_MORE', 'more material tests in the menu')
    sim.require('More printer checks|_JKS_CAL_MORE_MACHINE', 'more printer checks in the menu')
    sim.step('_JKS_CAL_MENU GROUP=filament')
    sim.step('_JKS_CAL_MENU GROUP=printer')
    sim.require('16. More material tests (PLA)|_JKS_CAL_MORE', 'more material tests in the menu')
    sim.require('17. More printer checks|_JKS_CAL_MORE_MACHINE', 'more printer checks in the menu')
    sim.step('_JKS_CAL_MORE')
    for want in ('First layer', 'Retraction speed', 'Overhangs and fan', 'Minimum layer time', 'Pressure advance tower',
                 'smooth time', 'Size and elephant foot', 'Hole sizes', 'Ironing flow', 'Filament diameter'):
        sim.require(want, 'material test listed')
    sim.step('_JKS_CAL_MORE_MACHINE')
    for want in ('Corner speed', 'Sensorless homing', 'Endstop phase', 'Heat soak time', 'Bed flatness report',
                 'Fans and heaters check', 'Second nozzle offset'):
        sim.require(want, 'printer check listed')

    def printed(cmd, test, g_lo, g_hi, z_lo, z_hi, picks):
        p['print_stats']['state'] = 'standby'
        sim.out.clear(); sim.log.clear()
        sim.step(cmd)
        sim.require('drawing the %s test' % test, '%s goes through print start' % test)
        g, x0, x1, y0, y1, z = drawn(sim)
        print('  %s: %.2f g, X %.1f-%.1f, Y %.1f-%.1f, top %.2f mm, %d steps' % (test, g, x0, x1, y0, y1, z, p['gcode_macro _JKS_CAL']['steps']))
        if not g_lo <= g <= g_hi:
            err('[Cal more] %s used %.2f g, expected %s-%s' % (test, g, g_lo, g_hi))
        if not z_lo <= z <= z_hi:
            err('[Cal more] %s top %.2f mm, expected %s-%s' % (test, z, z_lo, z_hi))
        if p['gcode_macro _JKS_STATE']['phase'] != 'idle':
            err('[Cal more] %s did not finish' % test)
        check_flat_numbers(sim, p)
        for want in picks:
            sim.require(want, '%s pick popup' % test)
        return g

    printed('_JKS_CAL_RETRACT_SPEED GO=1', 'retract_speed', 8, 15, 59, 61, ['20 mm/s (band 1 - bottom)', '70 mm/s (band 6 - top)'])
    check_retract_tower(sim, p, ['20', '30', '40', '50', '60', '70'])
    sim.require('G1 E-0.6 F4200', 'retract speed band 6 at 70 mm/s with the saved length')
    sim.step('_JKS_CAL_PICK KEY=retract_speed VALUE=40 MATERIAL=PLA')
    printed('_JKS_CAL_PA_TOWER GO=1 START=0 STEP=0.01', 'pa_tower', 12, 19, 109, 111, ['PA 0.1 (band 11 - top)'])
    cb = p['gcode_macro _JKS_CAL']
    check_raised_numbers(sim, p, ['0', '.01', '.02', '.03', '.04', '.05', '.06', '.07', '.08', '.09', '.1'], cb['x0'] + 15, 10)
    sim.require('SET_VELOCITY_LIMIT ACCEL=500 ACCEL_TO_DECEL=500 SQUARE_CORNER_VELOCITY=1', 'PA tower slow accel')
    if not any(l.startswith('SET_VELOCITY_LIMIT VELOCITY=') for l in sim.log):
        err('[Cal more] PA tower did not put the limits back')
    sim.step('_JKS_CAL_PICK KEY=pa VALUE=0.035 MATERIAL=PLA')
    if sv.get('jks_cal_pla_pa') != 0.035:
        err('[Cal more] PA tower pick not saved as pa: %s' % sv.get('jks_cal_pla_pa'))
    printed('_JKS_CAL_PA_SMOOTH GO=1', 'pa_smooth', 10, 18, 59, 61, ['0.06 s (band 6 - top)'])
    check_raised_numbers(sim, p, ['.01', '.02', '.03', '.04', '.05', '.06'], p['gcode_macro _JKS_CAL']['x0'] + 25, 10)
    sim.require('SET_PRESSURE_ADVANCE ADVANCE=0.035 SMOOTH_TIME=0.06', 'smooth time bands use the saved PA')
    # The groove that marks a band stays in the middle third of each side, so it can not spoil a corner
    zc, rows = 0.0, {}
    for l in sim.log:
        if l.startswith('G1 '):
            b = dict((t[0], float(t[1:])) for t in l[3:].split() if t[0] in 'XYZE')
            zc = b.get('Z', zc)
            if zc > 1 and b.get('E', 0) > 0 and 'X' in b and 'Y' in b:  # above the purge line
                rows.setdefault(round(zc, 2), []).append((b['X'], b['Y'], b['E']))
    if sorted(rows) != [10.2, 20.2, 30.2, 40.2, 50.2]:
        err('[Cal more] band grooves at %s' % sorted(rows))
    cm = p['gcode_macro _JKS_CAL']
    for z, pts in rows.items():
        out = pts[-20:]
        lo, hi = cm['x0'] + cm['w'] / 2, cm['x0'] + cm['size'] - cm['w'] / 2
        near = [q for q in out if min(abs(q[0] - lo), abs(q[0] - hi)) < 8 and min(abs(q[1] - cm['y0'] - cm['w'] / 2), abs(q[1] - cm['y0'] - cm['size'] + cm['w'] / 2)) < 8]
        if len(out) != 20 or len(near) != 4:
            err('[Cal more] groove at %s is not clear of the corners: %s' % (z, near))
        if abs(min(q[0] for q in out) - lo) > 0.01 or abs(max(q[0] for q in out) - hi) > 0.01:
            err('[Cal more] groove layer at %s does not reach the corners' % z)
        want = 4 * (cm['size'] - cm['w']) * cm['w'] * cm['h'] / (3.14159 * 0.875 ** 2)
        if not want < sum(q[2] for q in out) < want * 1.02:
            err('[Cal more] groove layer at %s pushes the wrong amount' % z)
    if any(l.startswith('SET_VELOCITY_LIMIT ACCEL=') and l != 'SET_VELOCITY_LIMIT ACCEL=5000.0' for l in sim.log):
        err('[Cal more] smooth time changed the acceleration on a 5000 printer')
    acc0 = p['toolhead']['max_accel']
    for cmd, test, g_lo, g_hi, z_lo, z_hi in (('_JKS_CAL_PA_SMOOTH GO=1', 'pa_smooth', 10, 18, 59, 61), ('_JKS_CAL_PA GO=1', 'pa', 0.6, 3, 0.75, 0.85)):
        p['toolhead']['max_accel'] = 25000.0
        printed(cmd, test, g_lo, g_hi, z_lo, z_hi, [])
        i1 = [i for i, l in enumerate(sim.log) if l.startswith('SET_VELOCITY_LIMIT ACCEL=5000')]
        i2 = [i for i, l in enumerate(sim.log) if l.startswith('SET_VELOCITY_LIMIT VELOCITY=')]
        if not i1 or not i2 or i2[-1] < i1[0]:
            err('[Cal more] %s: cal_accel not set, or the limits not put back' % test)
    p['toolhead']['max_accel'] = acc0
    printed('_JKS_CAL_PA_SMOOTH GO=1', 'pa_smooth', 10, 18, 59, 61, ['0.06 s (band 6 - top)'])
    sim.step('_JKS_CAL_PICK KEY=pa_smooth VALUE=0.03 MATERIAL=PLA')
    printed('_JKS_CAL_SCV GO=1', 'scv', 12, 20, 69.9, 70.3, ['1 mm/s (10mm up)', '5 mm/s (30mm up)', '20 mm/s (70mm up)'])
    sim.require('SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=20.00', 'top corner speed')
    cm = p['gcode_macro _JKS_CAL']
    pos, turns, scvs, retr = [0.0, 0.0, 0.0], [], [], 0
    for l in sim.log:
        if l.startswith('SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY='):
            scvs.append(float(l.split('=')[1])); turns.append([])
        elif l.startswith('G1 ') and turns:
            b = dict((t[0], float(t[1:])) for t in l[3:].split() if t[0] in 'XYZEF')
            new = [b.get('X', pos[0]), b.get('Y', pos[1]), b.get('Z', pos[2])]
            turns[-1].append((pos, new, b.get('E', 0), b.get('F', 0)))
            pos = new
    turns = turns[:cm['steps']]
    if len(turns) != 350 or any(y < x for x, y in zip(scvs, scvs[1:])) or max(y - x for x, y in zip(scvs, scvs[1:])) > 0.2:
        err('[Cal more] corner speed should rise a little every turn: %d turns' % len(turns))
    area = cm['w'] * cm['h'] / (3.14159 * 0.875 ** 2)
    for i, t in enumerate(turns[2:-1], 2):
        ln = [sum((q - r) ** 2 for q, r in zip(m[1], m[0])) ** 0.5 for m in t]
        if any(m[2] <= 0 for m in t) or t[0][0] != turns[i - 1][-1][1]:
            err('[Cal more] corner tower has a seam or a travel in turn %d' % i); break
        if abs(t[-1][1][2] - cm['h'] * (i + 1)) > 0.001:
            err('[Cal more] corner tower turn %d ends at Z %s' % (i, t[-1][1][2])); break
        if abs(sum(m[2] for m in t) - sum(ln) * area) > 0.02:
            err('[Cal more] corner tower turn %d pushes the wrong amount' % i); break
        if sum(ln) / (t[0][3] / 60) < 3.99:
            err('[Cal more] corner tower turn %d is under 4 s' % i); break
    # the speeds pressed into the left wall, read from outside (left to right is back to front)
    wx = cm['x0'] + cm['w'] / 2
    for i, want in enumerate(['1', '3', '5', '8', '12', '16', '20']):
        def dent(u, up):
            t = turns[int((10 * i + 1 + up) / cm['h'])]
            yy = cm['y0'] + cm['size'] / 2 + (8 * len(want) - 2) / 2 - u
            return any(m[0][0] > wx + 0.39 and m[1][0] > wx + 0.39 and m[1][0] < wx + 1 and m[1][1] - 0.41 <= yy <= m[0][1] + 0.41 for m in t)
        read = ''
        for k in range(len(want)):
            spots = {'a': (3, 7.7), 'b': (5, 5.4), 'c': (5, 2.6), 'd': (3, 0.9), 'e': (1, 2.6), 'f': (1, 5.4), 'g': (3, 4.1)}
            got = ''.join(sorted(q for q, (u, up) in spots.items() if dent(8 * k + u, up)))
            read += next((n for n, v in SEVEN.items() if v == got), '?')
        if read != want:
            err('[Cal more] corner tower band %d reads %s, should be %s' % (i + 1, read, want))
    sim.step('_JKS_CAL_PICK KEY=scv VALUE=8 MATERIAL=PLA')
    if sv.get('jks_scv') != 8.0:
        err('[Cal more] corner speed not saved: %s' % sv.get('jks_scv'))
    g = printed('_JKS_CAL_OVERHANG GO=1', 'overhang', 5, 9, 59, 61, ['0% fan (band 6 - top)'])
    check_raised_numbers(sim, p, ['100', '80', '60', '40', '20', '0'], p['gcode_macro _JKS_CAL']['x0'] + 12, 10)
    fans = [l for l in sim.log[sim.log.index('M106 S255'):] if l.startswith('M106 S')][:6]
    if fans != ['M106 S255', 'M106 S204', 'M106 S153', 'M106 S102', 'M106 S51', 'M106 S0']:
        err('[Cal more] overhang fan steps %s' % fans)
    sim.require('M106 S0', 'last overhang band fan off')
    sim.require('M106 S255', 'first overhang band fan full')
    sim.step('_JKS_CAL_PICK KEY=overhang_fan VALUE=60 MATERIAL=PLA')
    printed('_JKS_CAL_MIN_LAYER GO=1', 'min_layer', 2, 6, 59, 61, ['3 s (band 5 - top)'])
    check_raised_numbers(sim, p, ['15', '10', '7', '5', '3'], p['gcode_macro _JKS_CAL']['x0'] + 7, 12, 0.6, 6.0)
    sim.step('_JKS_CAL_PICK KEY=min_layer_time VALUE=6 MATERIAL=PLA')

    # minimum layer time: what each layer really takes, with corners, Z and retraction
    def layer_times():
        c, acc = p['gcode_macro _JKS_CAL'], p['toolhead']['max_accel']
        cv = p['toolhead'].get('square_corner_velocity', 5.0)
        zs = p['gcode_macro _JKS_SETTINGS']['z_speed']
        ln = 8 * (c['size'] - 2 * c['w'])
        return [ln / v + 8 * (v - cv) ** 2 / (v * acc) + c['h'] / zs + zs / acc + 0.6 * 2 / 35 + 0.03 for v in c['spds']]

    def has(text):
        return any(text in l for l in sim.out + sim.log)
    if has('Never slow down'):
        err('[Cal more] normal layer time test should not offer 0')
    printed('_JKS_CAL_MIN_LAYER GO=1 KIND=fast', 'min_layer', 0.3, 6, 11, 61, ['5 s (band 1 - bottom)', '2 s (band 3'])
    c = p['gcode_macro _JKS_CAL']
    print('  fast cooling: %s at %s mm/s, top speed %s' % (c['vals'], c['spds'], c['fast']))
    for v, t in zip(c['vals'], layer_times()):
        if abs(v - t) > 0.05:
            err('[Cal more] %s s band would take %.2f s' % (v, t))
    if max(c['spds']) > c['fast']:
        err('[Cal more] layer time band faster than the material allows')
    acc0 = p['toolhead']['max_accel']
    p['toolhead']['max_accel'] = 1500.0
    printed('_JKS_CAL_MIN_LAYER GO=1 KIND=fast', 'min_layer', 0.3, 6, 11, 61, ['5 s (band 1 - bottom)'])
    sim.require('JKS: left out', 'says which bands a slow printer cannot reach')
    if 1 in p['gcode_macro _JKS_CAL']['vals']:
        err('[Cal more] slow printer should not get the 1 s band')
    p['toolhead']['max_accel'] = 25000.0
    vmax0 = p['toolhead'].get('max_velocity')
    p['toolhead']['max_velocity'] = 40.0
    printed('_JKS_CAL_MIN_LAYER GO=1 KIND=fast', 'min_layer', 0.3, 6, 11, 61, ['5 s (band 1 - bottom)'])
    if max(p['gcode_macro _JKS_CAL']['spds']) > 40 or p['gcode_macro _JKS_CAL']['fast'] > 40:
        err('[Cal more] layer time test faster than max_velocity')
    p['toolhead']['max_velocity'] = vmax0 or 500.0
    printed('_JKS_CAL_MIN_LAYER GO=1 KIND=fast', 'min_layer', 2, 6, 59, 61, ['1 s (band 5 - top)'])
    c = p['gcode_macro _JKS_CAL']
    for v, t in zip(c['vals'], layer_times()):
        if abs(v - t) > 0.05:
            err('[Cal more] fast printer: %s s band would take %.2f s' % (v, t))
    sim.require('Never slow down (0)', 'clean at the quickest band: offer 0')
    p['toolhead']['max_accel'] = acc0
    sim.step('_JKS_CAL_PICK KEY=min_layer_time VALUE=0 MATERIAL=PLA')
    if sv.get('jks_cal_pla_min_layer_time') != 0.0:
        err('[Cal more] never slow down not saved as 0: %s' % sv.get('jks_cal_pla_min_layer_time'))
    sim.require('untick Slow printing down', 'says how to turn it off in Orca')
    printed('_JKS_CAL_MIN_LAYER GO=1 START=2 STEP=-0.5', 'min_layer', 0.05, 6, 11, 61, ['2 s (band 1 - bottom)'])
    if any(v <= 0 for v in p['gcode_macro _JKS_CAL']['vals']):
        err('[Cal more] zero or negative layer time printed')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_MIN_LAYER GO=1 START=0 STEP=0')
    sim.require('can not print a layer that fast', '0 seconds refused, not a crash')
    printed('_JKS_CAL_PA_SMOOTH GO=1 START=0.02 STEP=0.005', 'pa_smooth', 10, 18, 59, 61, ['0.025 s (band 2)'])
    printed('_JKS_CAL_SCV GO=1 START=4 STEP=1.5', 'scv', 12, 20, 69.9, 70.3, ['5.5 mm/s (20mm up)'])
    printed('_JKS_CAL_OVERHANG GO=1 START=50 STEP=-10', 'overhang', 5, 9, 59, 61, ['0% fan (band 6 - top)', '50% fan (band 1 - bottom)'])
    printed('_JKS_CAL_IRONING GO=1 START=8 STEP=2', 'ironing', 2, 5, 0.75, 0.85, ['16% (square 5)'])
    sim.step('_JKS_CAL_FORGET')
    printed('_JKS_CAL_SIZE GO=1', 'size', 3, 15, 9.5, 10.5, ['_JKS_CAL_SIZE X=39.86'])
    sim.step('_JKS_CAL_SIZE X=39.8 Y=39.9 BOTTOM=40.2')
    if abs(sv.get('jks_cal_pla_shrink', 0) - 99.62) > 0.01 or abs(sv.get('jks_cal_pla_elephant_foot', 0) - 0.2) > 0.001:
        err('[Cal more] size results wrong: %s %s' % (sv.get('jks_cal_pla_shrink'), sv.get('jks_cal_pla_elephant_foot')))
    sim.require('Shrinkage (XY) to 99.62%', 'tells you the Orca setting')
    sim.step('_JKS_CAL_SIZE X=20 Y=20')
    sim.require('too far off', 'silly size refused')
    printed('_JKS_CAL_HOLES GO=1', 'holes', 1, 8, 5.9, 6.1, ['_JKS_CAL_HOLES A=5.82'])
    sim.step('_JKS_CAL_HOLES A=5.8 B=9.8 C=15.8')
    if abs(sv.get('jks_cal_pla_hole_comp', 0) - 0.1) > 0.001:
        err('[Cal more] hole compensation wrong: %s' % sv.get('jks_cal_pla_hole_comp'))
    printed('_JKS_CAL_IRONING GO=1', 'ironing', 2, 5, 0.75, 0.85, ['25% (square 5)'])
    sim.step('_JKS_CAL_PICK KEY=ironing_flow VALUE=15 MATERIAL=PLA')
    p['gcode_move']['homing_origin'] = {'x': 0.0, 'y': 0.0, 'z': -0.04}
    p['print_stats']['print_duration'] = 0.0
    printed('_JKS_CAL_FIRST_LAYER GO=1', 'first_layer', 0.5, 3, 0.15, 0.65, ['Save my babystep (-0.040 mm)', 'Looks right - mark done'])
    sim.require('JKS: test done in 0m 1s', 'a test (no file) times itself')
    g, x0, x1, y0, y1, z = drawn(sim)
    if x0 > 20 or x1 < 280 or y0 > 20 or y1 < 280:
        err('[Cal more] first layer patches should reach the corners: X %.1f-%.1f Y %.1f-%.1f' % (x0, x1, y0, y1))
    # the same test from its file: one part per line, Klipper times it, no background tick
    def file_run(name):
        p['print_stats']['state'], p['print_stats']['print_duration'] = 'printing', 0.0
        sim.out.clear(); sim.log.clear()
        for raw in open(os.path.join(ROOT, 'test_files', name + '.gcode'), encoding='utf-8'):
            line = raw.split(';', 1)[0].strip()
            if line.startswith('_JKS_CAL_FILE_END'):
                p['print_stats']['print_duration'], p['print_stats']['filament_used'] = 600.0, 1200.0
            if line:
                sim.step(line)
        p['print_stats']['state'] = 'standby'
        return drawn(sim)
    g_macro = drawn(sim)[0]
    g_file = file_run('JKS_first_layer')[0]
    if abs(g_file - g_macro) > 0.01:
        err('[Cal more] first layer from its file drew %.2f g, from the menu %.2f g' % (g_file, g_macro))
    sim.require('drawing the test from its file', 'file test says so')
    if any('_JKS_CAL_TICK DURATION=0.1' in l for l in sim.log):
        err('[Cal more] a test file started the background tick too')
    sim.require('JKS: print done in 10m 0s, 1.20 m of filament', 'file test ends with the file time and filament')
    sim.require('Looks right - mark done', 'file test still asks for the result')
    if p['gcode_macro _JKS_CAL']['file']:
        err('[Cal more] file mode left on after the test')
    g_file = file_run('JKS_pressure_advance_tower_direct')[0]
    if not 12 <= g_file <= 19:
        err('[Cal more] PA tower from its file drew %.2f g' % g_file)
    sim.step('_JKS_CAL_PICK KEY=first_layer VALUE=1 MATERIAL=PLA')
    printed('_JKS_CAL_TOOLS GO=1', 'tools', 0.05, 1, 0.15, 0.65, ['Which pair lines up? (X)', 'Line 11'])
    sim.require('SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=', 'T1 heats while T0 prints')
    for want in ('T1', 'T0'):
        if want not in sim.log:
            err('[Cal more] nozzle switch %s missing' % want)
    sim.out.clear()
    sim.step('_JKS_CAL_TOOLS_PICK AXIS=X N=7')
    sim.require('Which pair lines up? (Y)', 'Y after X')
    sim.step('_JKS_CAL_TOOLS_PICK AXIS=Y N=4')
    if sv.get('jks_tool1_offset') != {'x': 0.2, 'y': -0.1}:
        err('[Cal more] tool offset wrong: %s' % sv.get('jks_tool1_offset'))
    sim.require('X +0.20 mm and Y -0.10 mm', 'offset in words')
    # diameter
    sim.step('_JKS_CAL_DIAMETER D1=1.73 D2=1.74 D3=1.72')
    if sv.get('jks_cal_pla_diameter') != 1.73:
        err('[Cal more] diameter not saved: %s' % sv.get('jks_cal_pla_diameter'))
    sim.step('_JKS_CAL_DIAMETER D1=2.85')
    sim.require('too far from', 'wrong filament size refused')
    # saved results used at print start
    ps = '_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 LAYER_HEIGHT=0.2 LINE_WIDTH=0.48 INITIAL_TOOL=0 MESH_MIN=100,100 MESH_MAX=150,150'
    p['print_stats']['state'] = 'standby'
    sim.log.clear()
    sim.step(ps)
    sim.require('SET_PRESSURE_ADVANCE ADVANCE=0.035 SMOOTH_TIME=0.03', 'PA and smooth time at print start')
    sim.require('SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=8.0', 'corner speed at print start')
    sim.require('SET_RETRACTION RETRACT_LENGTH=0.6 RETRACT_SPEED=40.0', 'retraction speed at print start')
    sim.step('JKS_CANCEL_PRINT')
    sv['jks_cal_pla_soak'] = 7
    p['print_stats']['state'] = 'standby'
    sim.step(ps)
    if p['gcode_macro _JKS_STATE']['job'].get('soak') != 7.0:
        err('[Cal more] saved soak not used at print start: %s' % p['gcode_macro _JKS_STATE']['job'].get('soak'))
    sim.step('JKS_CANCEL_PRINT')
    p['print_stats']['state'] = 'standby'
    sv.pop('jks_cal_pla_soak')
    done = set(sv.get('jks_cal_done', []))
    for k in ('retract_speed', 'pa', 'pa_smooth', 'overhang', 'min_layer', 'size', 'holes', 'ironing', 'first_layer', 'tools', 'diameter'):
        if k not in done:
            err('[Cal more] %s not ticked: %s' % (k, sorted(done)))
    # sensorless homing
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_SG')
    sim.require('Tune X', 'sensorless X offered')
    sim.step('_JKS_CAL_SG AXIS=x')
    sim.require('tmc2209 stepper_x = 80, tmc2209 stepper_x1 = 80', 'both AWD drivers shown')
    sim.step('_JKS_CAL_SG_HOME AXIS=x')
    sim.require('G28 X', 'homes X')
    sim.step('_JKS_CAL_SG_SET AXIS=x MOVE=more')
    sim.require('SET_TMC_FIELD STEPPER=stepper_x FIELD=sgthrs VALUE=90', 'more sensitive')
    sim.require('SET_TMC_FIELD STEPPER=stepper_x1 FIELD=sgthrs VALUE=90', 'partner too')
    sim.step('_JKS_CAL_SG_SET AXIS=x MOVE=less')
    sim.step('_JKS_CAL_SG_SET AXIS=x MOVE=less')
    sim.step('_JKS_CAL_SG_SET AXIS=x MOVE=keep')
    sim.require('driver_SGTHRS: 70', 'printer.cfg line')
    # Chris: TMC5160 with diag1_pin on the main drivers only, partners without
    for k, v in (('stepper_x', '^!PF3'), ('stepper_y', '^!PF4')):
        s.pop('tmc2209 ' + k, None)
        s['tmc5160 ' + k] = {'driver_sgt': 1, 'diag1_pin': v, 'diag0_pin': None}
    s.pop('tmc2209 stepper_x1', None)
    s['tmc5160 stepper_x1'] = {'driver_sgt': 0, 'diag1_pin': None}
    p['gcode_macro _JKS_CAL_SG']['vals'] = {}
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_SG AXIS=x')
    sim.require('Now: tmc5160 stepper_x = 1.', 'only the driver with a diag pin')
    sim.step('_JKS_CAL_SG_SET AXIS=x MOVE=more')
    sim.require('SET_TMC_FIELD STEPPER=stepper_x FIELD=sgt VALUE=0', '5160: lower sgt is more sensitive')
    if sim.saw('STEPPER=stepper_x1'):
        err('[Cal more] changed a driver with no diag pin')
    sim.step('_JKS_CAL_SG_SET AXIS=x MOVE=less')
    sim.require('SET_TMC_FIELD STEPPER=stepper_x FIELD=sgt VALUE=1', '5160: less sensitive')
    # endstop phase not configured
    sim.out.clear()
    sim.step('_JKS_CAL_PHASE')
    sim.require('needs an [endstop_phase] section', 'explains what to add')
    # bed flatness
    p['bed_mesh'].update({'probed_matrix': [[0.10, 0.02, -0.05], [0.05, 0.0, -0.02], [0.12, 0.03, -0.20]],
                          'mesh_min': (10.0, 10.0), 'mesh_max': (290.0, 290.0)})
    sim.out.clear()
    sim.step('_JKS_CAL_FLATNESS')
    sim.require('Range 0.320 mm', 'mesh range')
    sim.require('Lowest -0.200 at X290 Y290', 'low spot located')
    sim.require('back left corner is the highest and the back right the lowest', 'which corner')
    # fans: rpm follows the speed asked for
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_FAN_GO')
    seq = p['gcode_macro _JKS_CAL_FANS']['seq']
    for k in range(len(seq) + 1):
        if k > 0 and seq[k - 1][0] != 'fan':
            p[seq[k - 1][0]]['rpm'] = seq[k - 1][1] * 8000
        sim.fire('_JKS_FAN_TICK')
    sim.require('aux: 2400, 4800, 8000 rpm', 'fan rpm readings')
    sim.require('Part cooling fan: no speed sensor', 'no tach')
    sim.require('hotend (runs by itself): 6100 rpm now', 'heater fan reading')
    sim.require('SET_FAN_SPEED FAN=aux SPEED=0', 'fan off afterwards')
    if sim.saw('Problem:'):
        err('[Cal more] fan test flagged a good fan')
    # heaters
    sim.step('_JKS_CAL_HEAT HEATER=extruder')
    sim.require('TEMPERATURE_WAIT SENSOR=extruder MINIMUM=199', 'waits for the heater')
    sv.pop('jks_heat_times', None)   # the sim can't wait, so that run timed 0 s
    sim.step('_JKS_CAL_HEAT_DONE HEATER=extruder T0=940 FROM=25 TO=200')
    sim.require('extruder: 60 s', 'heat time')
    sim.out.clear()
    sim.step('_JKS_CAL_HEAT_DONE HEATER=extruder T0=900 FROM=25 TO=200')
    sim.require('slower than before', 'slower heater flagged')
    # heat soak: Z settles after the bed is hot
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_SOAK')
    sim.require('Start at 60C', 'soak at the material bed temp')
    sim.step('_JKS_CAL_SOAK_GO MATERIAL=PLA TEMP=60')
    zs = [1.0, 1.02, 1.04, 1.05, 1.058, 1.062, 1.064, 1.065, 1.065, 1.066, 1.066, 1.066]
    temps = [25, 45, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60]
    for z, t in zip(zs, temps):
        if '_JKS_CAL_SOAK_TICK' not in sim.timers:
            break
        p['probe']['last_z_result'] = z
        p['heater_bed']['temperature'] = t
        sim.fire('_JKS_CAL_SOAK_TICK')
        p['toolhead']['estimated_print_time'] += 60
    sim.require('Soak done: 3 min', 'soak time found')
    if sv.get('jks_cal_pla_soak') != 3.0:
        err('[Cal more] soak not saved: %s' % sv.get('jks_cal_pla_soak'))
    # Happy Hare steps run HH's own commands
    sim.log.clear()
    sim.step('_JKS_CAL_MMU')
    sim.step('_JKS_CAL_MMU_DO STEP=gear')       # the steps themselves: scenario_mmu_cal


def scenario_cal_tune(macros, delayed):
    """Fine tuning tests: Z strip, adaptive PA, small area flow, scarf, overhang speeds, size and fit, motor currents."""
    s = {
        'printer': {'kinematics': 'corexy', 'max_accel': 8000, 'max_velocity': 400, 'square_corner_velocity': 5.0},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'pressure_advance': 0.0},
        'stepper_x': {}, 'stepper_y': {}, 'stepper_z': {'endstop_pin': 'probe:z_virtual_endstop'},
        'tmc2209 stepper_x': {'run_current': 0.8}, 'tmc2209 stepper_y': {'run_current': 0.8},
        'tmc2208 stepper_z': {'run_current': 0.6},
        'heater_bed': {}, 'bltouch': {}, 'firmware_retraction': {}, 'pause_resume': {}, 'save_variables': {}, 'fan': {},
        'bed_mesh': {'mesh_min': (10.0, 10.0), 'mesh_max': (290.0, 290.0), 'probe_count': (5, 5)},
    }
    p = printer_base(s, (300, 300, 300))
    p['print_stats']['state'] = 'standby'
    p['fan'] = {'speed': 0.0, 'rpm': None}
    p['probe'] = {'last_z_result': 1.0, 'last_query': False}
    p['toolhead'].update({'max_accel': 8000.0, 'max_velocity': 400.0})
    sv = p['save_variables']['variables']
    sv.update({'jks_material': 'PLA', 'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass',
               'jks_cal_pla_pa': 0.04, 'jks_cal_pla_retract': 0.6})
    sim = Sim(macros, delayed, p, 'Cal tune')
    sim.step('_JKS_DETECT')
    sim.step('_JKS_CAL_MORE')
    for want in ('Adaptive pressure advance', 'Small area flow', 'Scarf seam', 'Overhang speeds',
                 'Size, holes and X-Y compensation', 'Fit tolerance'):
        sim.require(want, 'new material test listed')
    sim.step('_JKS_CAL_MORE_MACHINE')
    sim.require('Z offset strip', 'Z strip listed first in printer checks')
    sim.require('Motor currents', 'motor currents listed')
    cm = p['gcode_macro _JKS_CAL']

    def printed(cmd, test, g_lo, g_hi, z_lo, z_hi, picks):
        p['print_stats']['state'] = 'standby'
        sim.out.clear(); sim.log.clear()
        sim.step(cmd)
        sim.require('drawing the %s test' % test, '%s goes through print start' % test)
        g, x0, x1, y0, y1, z = drawn(sim)
        print('  %s: %.2f g, X %.1f-%.1f, Y %.1f-%.1f, top %.2f mm, %d steps' % (test, g, x0, x1, y0, y1, z, cm['steps']))
        if not g_lo <= g <= g_hi:
            err('[Cal tune] %s used %.2f g, expected %s-%s' % (test, g, g_lo, g_hi))
        if not z_lo <= z <= z_hi:
            err('[Cal tune] %s top %.2f mm, expected %s-%s' % (test, z, z_lo, z_hi))
        if p['gcode_macro _JKS_STATE']['phase'] != 'idle':
            err('[Cal tune] %s did not finish' % test)
        check_flat_numbers(sim, p)
        for want in picks:
            sim.require(want, '%s pick popup' % test)
        return g

    def flows(zmin):
        """mm of filament per mm moved, for each printing move above zmin"""
        x = y = z = 0.0
        out = []
        for l in sim.log:
            mo = re.match(r'G1 (.*)', l)
            if not mo:
                continue
            a = dict((t[0], float(t[1:])) for t in mo.group(1).split() if t[0] in 'XYZE')
            nx, ny, nz = a.get('X', x), a.get('Y', y), a.get('Z', z)
            d = ((nx - x) ** 2 + (ny - y) ** 2 + (nz - z) ** 2) ** 0.5
            if a.get('E', 0) > 0 and d > 0 and nz >= zmin:
                out.append((nz, nx, ny, a['E'] / d))
            x, y, z = nx, ny, nz
        return out

    epm = 0.48 * 0.2 / (3.14159 * 0.875 ** 2)

    # --- Z offset strip: 11 tabs, the strip gets lower from left to right
    p['gcode_move']['homing_origin']['z'] = 0.0
    printed('_JKS_CAL_Z_STRIP GO=1', 'z_strip', 0.6, 2, 0.15, 0.65, ['+0.1 mm (tab 1)', '-0.12 mm (tab 11)'])
    strip = [f for f in flows(0) if cm['y0'] + 10 <= f[2] <= cm['y0'] + 35 and cm['x0'] <= f[1] <= cm['x0'] + 140]
    lo_x = min(strip, key=lambda f: f[1]); hi_x = max(strip, key=lambda f: f[1])
    if not (abs(lo_x[0] - 0.3) < 0.01 and abs(hi_x[0] - 0.08) < 0.01):
        err('[Cal tune] Z strip heights: left %.3f right %.3f (want 0.30 down to 0.08)' % (lo_x[0], hi_x[0]))
    if min(f[0] for f in strip) < 0.079:
        err('[Cal tune] Z strip went lower than 0.4 x layer height')
    sim.out.clear()
    sim.step('_JKS_CAL_Z_PICK OFF=0.034 FINE=0')
    if abs(p['gcode_move']['homing_origin']['z'] - 0.034) > 1e-6:
        err('[Cal tune] Z pick did not move the offset: %s' % p['gcode_move']['homing_origin']['z'])
    sim.require('Save it into the Z offset', 'offer to save the babystep')
    sim.require('_JKS_CAL_Z_STRIP GO=1 START=0.04 END=-0.04', 'fine pass offered')
    printed('_JKS_CAL_Z_STRIP GO=1 START=0.04 END=-0.04', 'z_strip', 0.6, 2, 0.15, 0.65, ['-0.008 mm (tab 7)'])
    sim.out.clear()
    sim.step('_JKS_CAL_Z_PICK OFF=-0.008 FINE=1')
    if abs(p['gcode_move']['homing_origin']['z'] - 0.026) > 1e-6:
        err('[Cal tune] fine Z pick wrong: %s' % p['gcode_move']['homing_origin']['z'])
    if sim.saw('Print the fine pass'):
        err('[Cal tune] fine pass offered again after the fine pass')
    # with a build plate picked, the pick goes into that plate's offset
    sv['jks_plate'] = 'smooth_pei'
    sv['jks_plate_offsets'] = {'smooth_pei': 0.026}
    sim.step('_JKS_CAL_Z_PICK OFF=0.01 FINE=1')
    if sv['jks_plate_offsets'].get('smooth_pei') != 0.036:
        err('[Cal tune] Z pick not saved to the plate: %s' % sv['jks_plate_offsets'])
    sv.pop('jks_plate'); sv.pop('jks_plate_offsets')
    if 'z_strip' not in sv.get('jks_cal_done', []):
        err('[Cal tune] Z strip not ticked')

    # --- adaptive PA: 2 speeds x 3 accelerations, picks become the Orca table
    printed('_JKS_CAL_APA GO=1 START=0 STEP=0.01', 'apa', 1, 6, 0.55, 0.65,
            ['Block 1 of 6: 40 mm/s, 1000 mm/s2', 'PA 0.1 (point 11)'])
    # the marks for points 1, 6 and 11 must stay off the tips, where the pick is made
    gg = cm['geo']
    tipx = [cm['x0'] + 5 + k * gg['p'] for k in range(11)]
    for nz, nx, ny, _ in flows(0):
        if abs(ny - cm['y0'] - gg['ch'] / 2) < 0.01 and cm['x0'] < nx < tipx[-1] and min(abs(nx - t - j * 1.4142 * 0.48) for t in tipx for j in range(3)) > 0.01:
            err('[Cal tune] APA draws something at the tips: X%.2f' % nx)
            break
    for a in (1000, 4500, 8000):
        sim.require('SET_VELOCITY_LIMIT ACCEL=%d MINIMUM_CRUISE_RATIO=0' % a, 'block acceleration %d' % a)
    if not sim.log or not any(l.startswith('SET_VELOCITY_LIMIT VELOCITY=') for l in sim.log):
        err('[Cal tune] APA did not put the limits back')
    if sum(1 for l in sim.log if l.startswith('SET_PRESSURE_ADVANCE ADVANCE=')) < 66:
        err('[Cal tune] APA does not set PA for every point')
    sim.require('SET_PRESSURE_ADVANCE ADVANCE=0.04', 'APA puts the saved PA back')
    for v in (0.04, 0.04, 0.03, 0.05, 0.04):
        sim.out.clear()
        sim.step('_JKS_CAL_TUNE_PICK V=%s' % v)
    sim.require('Block 6 of 6: 125 mm/s, 8000 mm/s2', 'one block at a time')
    sim.out.clear()
    sim.step('_JKS_CAL_TUNE_PICK V=0.04')
    want = [[0.04, 3.84, 1000], [0.05, 12.0, 1000], [0.04, 3.84, 4500], [0.04, 12.0, 4500], [0.03, 3.84, 8000], [0.04, 12.0, 8000]]
    if sv.get('jks_cal_pla_apa') != want:
        err('[Cal tune] APA table saved as %s' % sv.get('jks_cal_pla_apa'))
    sim.require('0.05, 12, 1000', 'Orca line PA, flow, accel')
    sim.require('_JKS_CAL_APA GO=1 START=0.03 STEP=0.002 MATERIAL=PLA', 'APA fine pass covers the picks')
    if sv.get('jks_cal_pending'):
        err('[Cal tune] APA left a pending result')
    printed('_JKS_CAL_APA GO=1 START=0 STEP=0.1', 'apa', 1, 6, 0.55, 0.65, ['PA 1 (point 11)'])

    # --- small area flow: a row of islands for each line length
    printed('_JKS_CAL_SAFC GO=1', 'safc', 3, 6, 1.35, 1.45, ['Row 1 of 4: 2mm islands', '73% flow (island 4)'])
    lines, calls = test_lines(sim)
    for r, L in enumerate((2, 3, 4, 6)):
        for q in [q for q in calls if float(q['SIZE']) < 5][r * 5:r * 5 + 5]:
            got = [m[5] / epm for m in lines if m[4] > 1.3 and abs((m[0] + m[2]) / 2 - float(q['X'])) < 0.01 and 0 < m[1] - float(q['Y']) < 20 and m[1] == m[3]]
            if not got or any(abs(g * 100 - float(q['TEXT'])) > 0.6 for g in got):
                err('[Cal tune] the %smm island marked %s%% is printed at %s' % (L, q['TEXT'], got[:1]))
    isl = [f[3] / epm for f in flows(0.7)]
    if not (0.59 < min(isl) and max(isl) < 1.01):
        err('[Cal tune] island flow %.2f-%.2f' % (min(isl), max(isl)))
    for v in (1, 0.5, 0.5):
        sim.step('_JKS_CAL_TUNE_PICK V=%s' % v)
    sim.out.clear()
    sim.step('_JKS_CAL_TUNE_PICK V=0.25')
    if sv.get('jks_cal_pla_safc') != 0.75:
        err('[Cal tune] small area flow saved as %s' % sv.get('jks_cal_pla_safc'))
    sim.require('10, 1.0000', 'model ends at 1.0 for 10mm')
    sim.require('0.2, 0.2263', 'model value for 0.2mm')
    sim.require('_JKS_CAL_SAFC GO=1 CENTER=0.75 STEP=0.1 MATERIAL=PLA', 'SAFC fine pass')
    printed('_JKS_CAL_SAFC GO=1 CENTER=0.75 STEP=0.1', 'safc', 3, 6, 1.35, 1.45, ['% flow (island 1)'])
    if cm['vals'] != [0.55, 0.65, 0.75, 0.85, 0.95]:
        err('[Cal tune] SAFC fine values %s' % cm['vals'])

    # --- scarf seam: tubes with 0, 10, 20, 30 mm scarfs, bands of scarf flow
    printed('_JKS_CAL_SCARF GO=1', 'scarf', 11, 19, 34.9, 35.1, ['30 mm scarf (tube 4)'])
    check_raised_numbers(sim, p, ['120', '110', '100', '90', '80'], cm['x0'] + 141, 7, 0.5, 6.0, cm['y0'] + 11)
    fl = [f[3] / epm for f in flows(0.9)]
    if max(fl) > 1.21 or min(fl) <= 0:
        err('[Cal tune] scarf flow %.3f-%.3f' % (min(fl), max(fl)))
    sim.out.clear()
    sim.step('_JKS_CAL_TUNE_PICK V=20')
    sim.require('80% flow (band 5)', 'band pick after tube pick')
    sim.step('_JKS_CAL_TUNE_PICK V=0.9')
    if sv.get('jks_cal_pla_scarf_len') != 20.0 or sv.get('jks_cal_pla_scarf_flow') != 0.9:
        err('[Cal tune] scarf saved as %s / %s' % (sv.get('jks_cal_pla_scarf_len'), sv.get('jks_cal_pla_scarf_flow')))
    sim.require('_JKS_CAL_SCARF GO=1 CENTER=20.0 STEP=5 FLOW=0.9 FSTEP=0.05', 'scarf fine pass')
    # a normal seam wins: no band to pick
    printed('_JKS_CAL_SCARF GO=1', 'scarf', 11, 19, 34.9, 35.1, [])
    sim.out.clear()
    sim.step('_JKS_CAL_TUNE_PICK V=0')
    if sv.get('jks_cal_pla_scarf_len') != 0.0 or sim.saw('Pick the band'):
        err('[Cal tune] normal seam pick: %s' % sv.get('jks_cal_pla_scarf_len'))

    # --- overhang speeds: one pick per zone
    printed('_JKS_CAL_OVERHANG_SPEED GO=1', 'overhang_speed', 6, 13, 16.9, 17.1, ['Zone 1 of 4: about 26 degrees', '125 mm/s (box 5)'])
    lines, calls = test_lines(sim)
    for k, q in enumerate(calls):
        zone, box = k // 5, k % 5
        bx, zz = cm['x0'] + box * 28 + 10, 1 + 4 * zone + 2
        front = [m for m in lines if abs(m[4] - zz) < 0.11 and m[1] == m[3] and abs((m[0] + m[2]) / 2 - bx) < 0.01 and m[1] < cm['geo']['yb'] - 10]
        if not front or any(abs(m[8] - float(q['TEXT'])) > 0.1 for m in front) or abs(float(q['X']) - bx) > 0.01:
            err('[Cal tune] overhang box %d zone %d is marked %s, printed at %s' % (box + 1, zone + 1, q['TEXT'], front[:1]))
    for v in (62, 42, 23):
        sim.step('_JKS_CAL_TUNE_PICK V=%s' % v)
    sim.out.clear()
    sim.step('_JKS_CAL_TUNE_PICK V=12')
    if sv.get('jks_cal_pla_overhang_speeds') != [62, 42, 23, 12]:
        err('[Cal tune] overhang speeds saved as %s' % sv.get('jks_cal_pla_overhang_speeds'))
    sim.require('Overhang speed to 62, 42, 23 and 12 mm/s', 'Orca fields')

    # --- size and X-Y compensation: 3 tubes, walls exactly where they should be
    printed('_JKS_CAL_DIMS GO=1', 'dims', 4, 10, 9.9, 10.1, ['Measure the tubes', '_JKS_CAL_DIMS O='])
    lay = [f for f in flows(2.9) if abs(f[0] - 3.0) < 0.01]
    for cx, ro, ri in zip(cm['geo']['cx'], (10, 15, 20), (8, 13, 18)):
        rs = [((f[1] - cx) ** 2 + (f[2] - cm['y0'] - 20) ** 2) ** 0.5 for f in lay
              if min(cm['geo']['cx'], key=lambda c: abs(f[1] - c)) == cx]
        if abs(max(rs) + 0.24 - ro * 1.00027) > 0.02 or abs(min(rs) - 0.24 - ri) > 0.02:
            err('[Cal tune] tube at X%s walls %.3f-%.3f for %s/%s' % (cx, min(rs), max(rs), ri, ro))
    sim.out.clear()
    sim.step('_JKS_CAL_DIMS O=19.86,29.83,39.80 I=15.832,25.802,35.772 H=10.05')
    got = [sv.get('jks_cal_pla_' + k) for k in ('shrink', 'contour_comp', 'hole_comp', 'shrink_z')]
    if got != [99.7, 0.04, 0.06, 100.5]:  # 0.3% shrink, outside walls 0.04 in, hole walls 0.06 in
        err('[Cal tune] size results %s' % got)
    sim.require('Shrinkage (XY) to 99.70%', 'Orca shrinkage')
    sim.step('_JKS_CAL_DIMS O=19.9,30 I=15.8,25.8,35.9')
    sim.require('give 3 numbers for O and 3 for I', 'two numbers refused')
    sim.step('_JKS_CAL_DIMS O=22,30,40 I=16,26,36')
    sim.require('is too far off', 'wrong order refused')
    if sv.get('jks_cal_pla_shrink') != 99.7:
        err('[Cal tune] bad readings changed the saved size')

    # --- fit: rings with pins printed in place
    printed('_JKS_CAL_FIT GO=1', 'fit', 3, 8, 11.9, 12.1, ['0.5 mm (ring 5)|_JKS_CAL_PICK KEY=fit VALUE=0.5 MATERIAL=PLA FINE=fit STEP=0.1'])
    rings = [f for f in flows(0) if abs(f[0] - 0.2) < 0.01]
    px, py = cm['x0'] + 11, cm['y0'] + 11
    rs = sorted(set(round(((f[1] - px) ** 2 + (f[2] - py) ** 2) ** 0.5, 2) for f in rings if abs(f[1] - px) < 9 and abs(f[2] - py) < 9))
    gap = min(r for r in rs if r > 5) / 1.00107 - 0.24 - 5
    if abs(gap - 0.1) > 0.02:
        err('[Cal tune] fit ring 1 gap %.3f (radii %s)' % (gap, rs))
    sim.out.clear()
    sim.step('_JKS_CAL_PICK KEY=fit VALUE=0.2 MATERIAL=PLA FINE=fit STEP=0.1')
    if sv.get('jks_cal_pla_fit') != 0.2:
        err('[Cal tune] fit saved as %s' % sv.get('jks_cal_pla_fit'))
    sim.require('_JKS_CAL_FIT GO=1 START=0.1 STEP=0.05 MATERIAL=PLA', 'fit fine pass')

    # --- fine pass offers on the older tests
    printed('_JKS_CAL_PA GO=1 START=0 STEP=0.01', 'pa', 0.6, 3, 0.75, 0.85, ['FINE=pa STEP=0.01', 'PA 0.05 (arrow 6)'])
    lines, calls = test_lines(sim)
    if [q['TEXT'] for q in calls] != ['0', '0.01', '0.02', '0.03', '0.04', '0.05', '0.06', '0.07', '0.08', '0.09', '0.1']:
        err('[Cal tune] PA numbers %s' % [q['TEXT'] for q in calls])
    for q in calls:         # the arms above a number end there, and were printed with that PA
        arms = [m for m in lines if m[2] > m[0] and m[1] != m[3] and abs(m[2] - float(q['X']) + cm['geo']['ts'] / 2) < 1 and m[3] < m[1]]
        if len(arms) != 12 or any(abs(m[6] - float(q['TEXT'])) > 1e-6 for m in arms):
            err('[Cal tune] the arrow marked %s has PA %s' % (q['TEXT'], sorted(set(m[6] for m in arms))))
    sim.out.clear()
    sim.step('_JKS_CAL_PICK KEY=pa VALUE=0.04 MATERIAL=PLA FINE=pa STEP=0.01')
    sim.require('_JKS_CAL_PA GO=1 START=0.03 STEP=0.002', 'PA fine pass')
    printed('_JKS_CAL_PA GO=1 START=0.03 STEP=0.002', 'pa', 0.6, 3, 0.75, 0.85, ['PA 0.03 (arrow 1)'])
    if sim.saw('FINE=pa'):
        err('[Cal tune] fine PA pass offered another fine pass')
    sim.out.clear()
    sim.step('_JKS_CAL_PICK KEY=flow VALUE=0.95 MATERIAL=PLA FINE=flow STEP=0.05')
    sim.require('_JKS_CAL_FLOW GO=1 CENTER=0.95 STEP=0.02', 'flow fine pass')
    sim.out.clear()
    sim.step('_JKS_CAL_PICK KEY=retract VALUE=0.8 MATERIAL=PLA FINE=retract STEP=0.2')
    sim.require('_JKS_CAL_RETRACT GO=1 START=0.65 STEP=0.05', 'retraction fine pass')

    # --- motor currents
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_CURRENT')
    sim.require('stepper_x (tmc2209): run_current 0.80 A', 'currents listed')
    sim.require('stepper_z (tmc2208): run_current 0.60 A', 'Z listed')
    sim.step('_JKS_CAL_CURRENT RATED=2.0')
    sim.require('= 1.6 A run_current', 'rated x 0.8')
    sim.require('stepper_x (tmc2209): 0.80 A - lower than suggested', 'compared')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_CURRENT RATED=2.0 APPLY=1')
    sim.require('SET_TMC_CURRENT STEPPER=stepper_x CURRENT=1.6', 'tried on X')
    sim.require('SET_TMC_CURRENT STEPPER=stepper_y CURRENT=1.6', 'tried on Y')
    if sim.saw('STEPPER=stepper_z'):
        err('[Cal tune] changed Z without being asked')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_CURRENT RATED=4 APPLY=1')
    sim.require('SET_TMC_CURRENT STEPPER=stepper_x CURRENT=1.7', 'tmc2209 kept under its safe top')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_CURRENT RATED=2.5 STEPPER=stepper_z APPLY=1')
    sim.require('SET_TMC_CURRENT STEPPER=stepper_z CURRENT=1.2', 'tmc2208 kept under 1.2 A')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_CURRENT RATED=20 APPLY=1')
    sim.require('does not look right', 'silly rating refused')
    p['print_stats']['state'] = 'printing'
    sim.step('_JKS_CAL_CURRENT RATED=2.0 APPLY=1')
    sim.require('not during a print', 'no current change mid print')
    if sim.saw('SET_TMC_CURRENT'):
        err('[Cal tune] changed a motor current when it should not')
    p['print_stats']['state'] = 'standby'
    done = set(sv.get('jks_cal_done', []))
    for k in ('z_strip', 'apa', 'safc', 'scarf', 'overhang_speed', 'dims', 'fit', 'current'):
        if k not in done:
            err('[Cal tune] %s not ticked: %s' % (k, sorted(done)))

    # --- from the test files: same drawing as the menu
    for name, cmd in (('JKS_adaptive_pa_direct', '_JKS_CAL_APA GO=1 START=0 STEP=0.01'), ('JKS_fit_tolerance', '_JKS_CAL_FIT GO=1'),
                      ('JKS_z_offset_strip', '_JKS_CAL_Z_STRIP GO=1')):
        p['gcode_move']['homing_origin']['z'] = 0.0
        p['print_stats']['state'] = 'standby'
        sim.out.clear(); sim.log.clear()
        sim.step(cmd)
        g_menu = drawn(sim)[0]
        p['print_stats']['state'], p['print_stats']['print_duration'] = 'printing', 0.0
        sim.out.clear(); sim.log.clear()
        for raw in open(os.path.join(ROOT, 'test_files', name + '.gcode'), encoding='utf-8'):
            line = raw.split(';', 1)[0].strip()
            if line.startswith('_JKS_CAL_FILE_END'):
                p['print_stats']['print_duration'], p['print_stats']['filament_used'] = 600.0, 1200.0
            if line:
                sim.step(line)
        p['print_stats']['state'] = 'standby'
        g_file = drawn(sim)[0]
        if abs(g_file - g_menu) > 0.01:
            err('[Cal tune] %s from its file drew %.2f g, from the menu %.2f g' % (name, g_file, g_menu))

    # --- a delta with a round mesh: every test fits inside the bed (they used to stop on mesh_min)
    sd = {'printer': {'kinematics': 'delta', 'max_accel': 5000, 'max_velocity': 300},
          'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75}, 'stepper_a': {}, 'stepper_b': {}, 'stepper_c': {},
          'tmc2209 stepper_a': {'run_current': 0.8}, 'heater_bed': {}, 'probe': {}, 'bed_mesh': {'mesh_radius': 90.0},
          'pause_resume': {}, 'save_variables': {}, 'fan': {}}
    pd = printer_base(sd, (200, 200, 300), delta=True)
    pd['print_stats']['state'] = 'standby'
    pd['fan'] = {'speed': 0.0, 'rpm': None}
    pd['probe'] = {'last_z_result': 1.0, 'last_query': False}
    pd['save_variables']['variables'].update({'jks_material': 'PLA', 'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass'})
    ds = Sim(macros, delayed, pd, 'Cal tune delta')
    ds.step('_JKS_DETECT')
    for cmd, test in (('_JKS_CAL_Z_STRIP GO=1', 'z_strip'), ('_JKS_CAL_APA GO=1', 'apa'), ('_JKS_CAL_SAFC GO=1', 'safc'),
                      ('_JKS_CAL_SCARF GO=1', 'scarf'), ('_JKS_CAL_OVERHANG_SPEED GO=1', 'overhang_speed'),
                      ('_JKS_CAL_DIMS GO=1', 'dims'), ('_JKS_CAL_FIT GO=1', 'fit'), ('_JKS_CAL_PA GO=1', 'pa')):
        pd['print_stats']['state'] = 'standby'
        ds.out.clear(); ds.log.clear()
        ds.step(cmd)
        ds.require('drawing the %s test' % test, 'delta %s' % test)
        first = next((i for i, l in enumerate(ds.log) if l.startswith('_JKS_CAL_STEP')), len(ds.log))
        far, xc, yc = 0.0, 0.0, 0.0
        for l in ds.log[first:]:
            mo = re.match(r'G1 (.*)', l)
            if mo:
                a = dict((t[0], float(t[1:])) for t in mo.group(1).split() if t[0] in 'XYE')
                xc, yc = a.get('X', xc), a.get('Y', yc)
                if a.get('E', 0) > 0:
                    far = max(far, (xc ** 2 + yc ** 2) ** 0.5)
        if not 5 < far <= 85:
            err('[Cal tune] delta %s prints out to %.1f mm from the centre' % (test, far))


def scenario_dry(macros, delayed):
    """Drying a spool on the bed: popup, lift, timer, tick dry, stops for a print, caps and fallbacks."""
    s = {
        'printer': {'kinematics': 'cartesian'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
        'heater_bed': {'max_temp': 110}, 'bltouch': {}, 'pause_resume': {}, 'save_variables': {},
        'idle_timeout': {'timeout': 600},
        'bed_mesh': {'mesh_min': (10.0, 10.0), 'mesh_max': (210.0, 210.0), 'probe_count': (5, 5)},
    }
    p = printer_base(s, (220, 220, 250))
    p['print_stats']['state'] = 'standby'
    sv = p['save_variables']['variables']
    sv.update({'jks_material': 'PETG', 'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass'})
    sim = Sim(macros, delayed, p, 'Dry')
    me = p['gcode_macro JKS_DRY']
    sim.step('_JKS_DETECT')
    sim.step('JKS_DRY')
    sim.require('PETG: 65C for 6 hours', 'drying numbers from the material')
    sim.require('Dry on the bed (6h at 65C)|JKS_DRY GO=1 MATERIAL=PETG TEMP=65 HOURS=6.0', 'start button')
    sim.require('Some plastic spools go soft', 'spool warning above 60C')
    sim.require('Back|JKS_CALIBRATE', 'back to Calibrate by default')
    sim.out.clear()
    sim.step('_JKS_CAL_PA')
    sim.require('Is the PETG dry?', 'material test asks about drying')
    sim.out.clear(); sim.log.clear()
    sim.step('JKS_DRY GO=1')
    sim.require('G28', 'homes before lifting')
    sim.require('G1 Z100.000', 'lifts the nozzle to dry_lift')
    sim.require('SET_IDLE_TIMEOUT TIMEOUT=22500', 'idle timeout covers the drying time')
    if p['heater_bed']['target'] != 65 or p['extruder']['target'] != 0 or not me['running']:
        err('[Dry] not heating: bed %s, hotend %s, running %s' % (p['heater_bed']['target'], p['extruder']['target'], me['running']))
    if sim.log.index('G28') > [i for i, l in enumerate(sim.log) if 'VARIABLE=running VALUE=True' in l][0]:
        err('[Dry] marked running before homing, a failed home would leave it stuck')
    sim.out.clear()
    sim.step('JKS')
    sim.require('Drying PETG (6h 00min left)|JKS_DRY', 'menu shows the drying')
    if sim.saw('Dry filament|'):
        err('[Dry] start button shown while drying')
    sim.out.clear()
    sim.step('JKS_DRY')
    sim.require('Stop drying (bed off)', 'status popup while drying')
    sim.out.clear()
    for _ in range(20):
        sim.fire('_JKS_DRY_TICK')
    sim.require('the bed is only at 24C of 65C', 'warns when the bed is not getting hot')
    n = 20
    while '_JKS_DRY_TICK' in sim.timers and n < 1000:
        sim.fire('_JKS_DRY_TICK')
        n += 1
    if n != 360:
        err('[Dry] 6 hours should be 360 ticks, ran %d' % n)
    sim.require('PETG is dry', 'done message')
    sim.require('SET_IDLE_TIMEOUT TIMEOUT=600', 'idle timeout put back')
    if p['heater_bed']['target'] != 0 or me['running'] or sv.get('jks_dry_done') != ['PETG']:
        err('[Dry] not finished right: bed %s running %s dried %s' % (p['heater_bed']['target'], me['running'], sv.get('jks_dry_done')))
    sim.out.clear()
    sim.step('_JKS_CAL_PA')
    if sim.saw('Is the PETG dry?'):
        err('[Dry] still asks about drying after it was dried')
    sim.out.clear()
    sim.step('_JKS_MENU_GROUP GROUP=filament')
    sim.require('Dry filament|JKS_DRY BACK=JKS', 'dry button in the menu')
    sim.step('JKS_DRY BACK=JKS')
    sim.require('PETG is already ticked dry', 'says it is ticked')
    sim.require('Back|JKS', 'back to the menu it came from')
    # a print takes the bed over
    sim.step('JKS_DRY GO=1 HOURS=1')
    p['print_stats']['state'] = 'printing'
    p['heater_bed']['target'] = 80.0
    sim.out.clear()
    sim.fire('_JKS_DRY_TICK')
    sim.require('a print or test started', 'stops for a print')
    if me['running'] or p['heater_bed']['target'] != 80.0 or '_JKS_DRY_TICK' in sim.timers:
        err('[Dry] print start: running %s bed %s' % (me['running'], p['heater_bed']['target']))
    sim.out.clear()
    sim.step('JKS_DRY GO=1')
    sim.require('not while a print or test is running', 'no drying during a print')
    p['print_stats']['state'] = 'standby'
    # bed turned off by hand
    sim.step('JKS_DRY GO=1 HOURS=1')
    p['heater_bed']['target'] = 0.0
    sim.out.clear()
    sim.fire('_JKS_DRY_TICK')
    sim.require('the bed was turned off', 'notices the bed was turned off')
    # stop by hand
    sim.step('JKS_DRY GO=1 HOURS=2')
    sim.fire('_JKS_DRY_TICK')
    sim.out.clear()
    sim.step('JKS_DRY STOP=1')
    sim.require('stopped after 0h 01min - bed off', 'stop by hand')
    if p['heater_bed']['target'] != 0 or '_JKS_DRY_TICK' in sim.timers:
        err('[Dry] stop left the bed on')
    sim.out.clear()
    sim.step('JKS_DRY STOP=1')
    sim.require('nothing is drying', 'stop with nothing running')
    sim.out.clear()
    sim.step('JKS_DRY GO=1 HOURS=100')
    sim.require('0.5 to 48 hours', 'silly hours refused')
    # bed max_temp caps the temperature
    s['heater_bed']['max_temp'] = 60
    sim.out.clear()
    sim.step('JKS_DRY MATERIAL=ABS')
    sim.require('Your bed max_temp is 60C, so JKS uses 55C', 'capped by max_temp')
    sim.require('JKS_DRY GO=1 MATERIAL=ABS TEMP=55', 'start button uses the capped temperature')
    s['heater_bed']['max_temp'] = 110
    # a user material without dry fields falls back to the built-in one
    p['gcode_macro _JKS_USER_MATERIALS']['db'] = {'PCTG': {'nozzle': 255, 'bed': 80, 'chamber': 0, 'fan_min': 30, 'fan_max': 50, 'flow': 14, 'scrub': False, 'abrasive': False}}
    sim.out.clear()
    sim.step('JKS_DRY MATERIAL=PCTG')
    sim.require('PCTG: 65C for 6 hours', 'user material falls back to built-in drying numbers')
    sim.out.clear()
    sim.step('JKS_DRY MATERIAL=PLA-SILK')
    sim.require('PLA-SILK: 50C for 6 hours', 'PLA-SILK uses PLA')
    p['gcode_macro _JKS_USER_MATERIALS']['db'] = {}
    # dryer route ticks it and goes back to Calibrate
    sim.out.clear()
    sim.step('_JKS_DRY_MARK MATERIAL=PLA BACK=JKS_CALIBRATE')
    if sv.get('jks_dry_done') != ['PETG', 'PLA']:
        err('[Dry] dryer tick not saved: %s' % sv.get('jks_dry_done'))
    sim.require('Calibrate', 'back to Calibrate after ticking')
    # dry_lift 0: no homing
    p['gcode_macro _JKS_SETTINGS']['dry_lift'] = 0
    p['toolhead']['homed_axes'] = ''
    sim.log.clear()
    sim.step('JKS_DRY GO=1 HOURS=1')
    if sim.saw('G28'):
        err('[Dry] homed with dry_lift 0')
    sim.step('JKS_DRY STOP=1')
    p['gcode_macro _JKS_SETTINGS']['dry_lift'] = 100
    # no heated bed
    p2 = printer_base({'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}}, (200, 200, 200))
    p2['print_stats']['state'] = 'standby'
    del p2['heater_bed']
    p2['heaters']['available_heaters'] = ['extruder']
    sim2 = Sim(macros, delayed, p2, 'Dry no bed')
    sim2.step('_JKS_DETECT')
    sim2.step('JKS_DRY')
    if sim2.saw('Dry on the bed'):
        err('[Dry no bed] offered the bed on a printer without one')
    sim2.require('I dried it in a dryer - tick it', 'dryer route without a bed')
    sim2.step('JKS_DRY GO=1')
    sim2.require('no heated bed to dry on', 'no heated bed message')


def scenario_purge(macros, delayed):
    """Purge modes at print start: line, flush pad, flush into a bucket, both."""
    s = {
        'printer': {'kinematics': 'cartesian'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
        'heater_bed': {}, 'bltouch': {}, 'pause_resume': {}, 'save_variables': {},
        'bed_mesh': {'mesh_min': (10.0, 10.0), 'mesh_max': (290.0, 290.0), 'probe_count': (5, 5)},
    }
    p = printer_base(s, (300, 300, 300))
    p['save_variables']['variables'].update({'jks_material': 'PLA', 'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass'})
    sim = Sim(macros, delayed, p, 'Purge')
    sim.step('_JKS_DETECT')
    cfg = p['gcode_macro _JKS_SETTINGS']
    ps = ('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 LAYER_HEIGHT=0.2 '
          'LINE_WIDTH=0.45 INITIAL_TOOL=0 MESH_MIN=40,150 MESH_MAX=90,200')

    def run(extra=''):
        p['print_stats']['state'] = 'standby'
        sim.out.clear(); sim.log.clear()
        sim.step(ps + extra)
        txt = list(sim.out)
        sim.step('JKS_CANCEL_PRINT')
        return txt

    run()
    if sim.saw('JKS: flushing'):
        err('[Purge] flushed in line mode')
    cfg['purge_mode'] = 'flush'
    run()
    sim.require('JKS: flushing 100mm of filament into a pad', 'flush pad')
    g, x0, x1, y0, y1, z = drawn(sim)
    # the print is on the left, so the pad goes front right, clear of it
    if x0 < 200 or y1 > 60:
        err('[Purge] flush pad not in the front corner away from the print: X %.1f-%.1f Y %.1f-%.1f' % (x0, x1, y0, y1))
    if not 0.25 < g < 0.4:
        err('[Purge] flush pad should be about 100mm of filament (0.30 g), drew %.2f g' % g)
    print('  flush pad: %.2f g, X %.1f-%.1f, Y %.1f-%.1f' % (g, x0, x1, y0, y1))
    run(' PURGE=both')
    sim.require('JKS: flushing', 'both: flush')
    if not sim.saw('G1 E2.0 F300') or len([l for l in sim.log if l.startswith('G1 E2.0 F300')]) < 2:
        err('[Purge] both should flush and then draw the line')
    cfg['flush_x'], cfg['flush_y'], cfg['flush_amount'] = 5.0, 290.0, 150.0
    run()
    sim.require('flushing 150mm of filament into the bucket', 'bucket flush')
    sim.require('G1 X5.0 Y290.0', 'moves to the bucket')
    e = sum(float(l.split('E')[1].split()[0]) for l in sim.log if re.match(r'G1 E\d', l) and 'F300' not in l)
    if abs(e - 150) > 0.5:
        err('[Purge] bucket flush pushed %.1fmm, not 150' % e)
    cfg['purge_mode'] = 'line'
    run(' PURGE=none')
    if sim.saw('JKS: flushing') or sim.saw('G1 E2.0 F300'):
        err('[Purge] PURGE=none still purged')
    sim.step('_JKS_SETTINGS_CHECK')
    cfg['purge_mode'] = 'blob'
    sim.out.clear()
    sim.step('_JKS_SETTINGS_CHECK')
    sim.require('purge_mode is', 'bad purge mode reported')
    cfg['purge_mode'] = 'line'

    # more purge on the first print after a filament change, then back to normal
    sv = p['save_variables']['variables']

    def purged(extra=''):
        run(extra)
        return sum(float(l.split(' E')[1].split()[0]) for l in sim.log if re.match(r'G1 [XY].* E\d', l))

    def want(mm, what, extra=''):
        got = purged(extra)
        if abs(got - mm) > 0.5:
            err('[Purge] %s: purged %.1fmm, not %.0f' % (what, got, mm))
    want(30, 'normal print')
    sim.step('_JKS_LOAD_RUN TEMP=210 MATERIAL=PLA')
    want(60, 'first print after a load')
    sim.require('first print since the filament changed', 'says why it purges more')
    want(30, 'second print after a load')
    sim.step('_JKS_UNLOAD_RUN TEMP=210')
    want(60, 'after an unload')
    sim.step('_JKS_UNLOAD_RUN TEMP=210')
    want(0, 'PURGE=none', ' PURGE=none')
    want(60, 'still owed after a print with no purge')
    sim.step('_JKS_UNLOAD_RUN TEMP=210')
    p['print_stats']['state'] = 'paused'
    sim.step('_JKS_LOAD_RUN TEMP=210 MATERIAL=PLA')
    want(30, 'a swap during a print already purged')
    sim.step('_JKS_FILAMENT_CHANGED ASKED=1')
    sim.require('the next print purges 60mm', 'menu button confirms')
    sim.step('_JKS_MENU_GROUP GROUP=filament')
    sim.require('Next print purges 60mm', 'menu shows it')
    want(60, 'menu button')
    hw = p['gcode_macro _JKS_HW']
    hw['spool'] = {'id': 8, 'name': 'White', 'material': 'PLA', 'left': 500}
    want(30, 'first spool seen')
    hw['spool'] = {'id': 9, 'name': 'Black', 'material': 'PLA', 'left': 500}
    want(60, 'spool changed')
    want(30, 'same spool again')
    sim.step('_JKS_SETTING_NEXT KEY=purge_change_amount')
    if cfg['purge_change_amount'] != 80.0:
        err('[Purge] menu did not step purge_change_amount: %s' % cfg['purge_change_amount'])
    sv['jks_purge_more'] = True
    want(80, 'amount from the menu')
    cfg['purge_change_amount'] = 100.0
    sv['jks_purge_more'] = True
    want(100, '100mm fits with a 0.4 nozzle')
    if sim.saw('bed too small'):
        err('[Purge] 100mm should fit on a 300mm bed')
    cfg['purge_change_amount'] = 0.0
    sv['jks_purge_more'] = True
    want(30, 'turned off')
    hw['spool'] = {}
    # Happy Hare: a different gate at the start counts as a change
    hw['delivery'], hw['mmu_type'] = 'mmu', 'happy_hare'
    cfg['purge_change_amount'] = 60.0
    p['mmu'] = {'num_gates': 4, 'gate': 2, 'ttg_map': [0, 1, 2, 3], 'filament': 'Loaded', 'enabled': True,
                'gate_status': [1] * 4, 'gate_material': ['PLA'] * 4}
    want(60, 'another gate')
    p['mmu']['gate'] = 0
    want(30, 'same gate')


def scenario_wear(macros, delayed):
    """Nozzle wear: counted during a print, saved when it ends, one count per nozzle."""
    p = printer_base({'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4},
                      'save_variables': {}, 'pause_resume': {}})
    sim = Sim(macros, delayed, p, 'Wear')
    sv = p['save_variables']['variables']
    sv.update({'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass', 'jks_nozzle_style': 'cht'})
    sim.step('_JKS_DETECT')
    ps = p['print_stats']
    w = p['gcode_macro _JKS_WEAR']

    def run(used, secs, end):
        ps.update({'state': 'printing', 'filament_used': 0.0, 'print_duration': 0.0})
        sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4')
        if not w['on']:
            err('[wear] a print did not start the count')
        ps.update({'filament_used': used / 2, 'print_duration': secs / 2})
        sim.fire('_JKS_WEAR_TICK')
        if '_JKS_WEAR_TICK' not in sim.timers:
            err('[wear] the count stopped during the print')
        ps.update({'state': end, 'filament_used': used, 'print_duration': secs})
    run(3000.0, 600.0, 'complete')
    if 'jks_wear' in sv:
        err('[wear] saved during the print')
    sim.fire('_JKS_WEAR_TICK')
    if sv.get('jks_wear', {}).get('0.4 brass cht') != {'mm': 3000, 'abr': 0, 'secs': 600, 'warned': False}:
        err('[wear] first print: %s' % sv.get('jks_wear'))
    run(2000.0, 300.0, 'cancelled')
    sim.fire('_JKS_WEAR_TICK')
    if sv['jks_wear']['0.4 brass cht']['mm'] != 5000 or w['on']:
        err('[wear] a cancelled print should count: %s' % sv['jks_wear'])
    run(4000.0, 300.0, 'complete')                  # next print starts before the tick saw the end
    sim.fire('_JKS_WEAR_TICK')
    run(1000.0, 100.0, 'complete')
    sim.fire('_JKS_WEAR_TICK')
    if sv['jks_wear']['0.4 brass cht']['mm'] != 10000:
        err('[wear] back to back prints: %s' % sv['jks_wear'])
    # CF counts 20 times on brass, and the warning comes once
    sv['jks_wear']['0.4 brass cht'].update({'abr': 0})
    for i in range(2):
        sim.out.clear()
        w.update({'on': True, 'key': '0.4 brass cht', 'abrasive': True, 'mm': 300000.0, 'secs': 10.0})
        sim.step('_JKS_WEAR_SAVE')
        said = any('Check your nozzle' in o for o in sim.out)
        if said != (i == 0):
            err('[wear] warning on save %d: %s' % (i, said))
    sv['jks_nozzle_type'] = 'hardened_steel'
    sim.out.clear()
    sim.step('_JKS_NOZZLE_WEAR')
    sim.require('0.4 hardened steel cht - 0 m', 'another nozzle starts at 0')
    sim.require('0.4 brass cht: 610 m', 'the old nozzle is listed')
    sv['jks_nozzle_type'] = 'brass'
    sim.step('_JKS_NOZZLE_WEAR RESET=1')
    if sv['jks_wear']['0.4 brass cht']['mm'] != 0:
        err('[wear] reset: %s' % sv['jks_wear'])


def scenario_swaps(macros, delayed):
    """I changed something: what gets unticked, put aside, stopped and undone."""
    def fresh(probe='bltouch'):
        s = {'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
             'save_variables': {}, 'pause_resume': {},
             'bed_mesh': {'mesh_min': (30.0, 30.0), 'mesh_max': (190.0, 190.0), 'probe_count': (5, 5)}}
        if probe:
            s[probe] = {}
        p = printer_base(s)
        p['print_stats']['state'] = 'standby'
        p['bed_mesh'] = {'profiles': {'default': {}}, 'profile_name': '', 'probed_matrix': []}
        sim = Sim(macros, delayed, p, 'Swaps')
        sv = p['save_variables']['variables']
        sv.clear()
        sv.update({'jks_cal_done': ['pid', 'z_offset', 'level', 'pa', 'first_layer', 'shaper'], 'jks_plate': 'smooth_pei',
                   'jks_plate_offsets': {'smooth_pei': -0.05, 'textured_pei': 0.02}, 'jks_cal_pla_soak': 12.0, 'jks_cal_pla_pa': 0.04})
        sim.step('_JKS_DETECT')
        return p, sim, sv
    p, sim, sv = fresh()
    d = p['gcode_macro _JKS_SWAPS']
    if set(d['step_order']) != set(d['steps']) or set(d['order']) != set(d['swaps']):
        err('[swaps] the order lists and the tables differ')
    for k, w in d['swaps'].items():             # every swap: its page, then every step in it opens
        for x in w[1] + w[2]:
            if x not in d['steps']:
                err('[swaps] %s has an unknown step %s' % (k, x))
        p, sim, sv = fresh()
        sim.step('_JKS_SWAP WHAT=%s' % k)
        sim.require(w[0], 'swap page ' + k)
        sim.step('_JKS_SWAP_GO WHAT=%s ALL=1' % k)
        for x in list(sv['jks_swap']['todo']):
            sim.step('_JKS_SWAP_STEP KEY=%s' % x)
    # a new bed
    p, sim, sv = fresh()
    sim.step('_JKS_SWAP WHAT=bed')
    sim.step('_JKS_SWAP_GO WHAT=bed')
    if sv['jks_swap']['todo'] != ['pid', 'level', 'z_offset', 'mesh', 'soak', 'first_layer']:
        err('[swaps] bed list: %s' % sv['jks_swap']['todo'])
    if sv['jks_cal_done'] != ['pa', 'shaper'] or sv['jks_plate_offsets'] or sv['jks_cal_pla_soak'] or sv['jks_cal_pla_pa'] != 0.04:
        err('[swaps] bed: wrong things put aside: %s' % sv)
    sim.step('JKS')
    sim.require('Carry on after your swap (6 left)', 'JKS menu')
    start = '_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 MESH_MIN=50,50 MESH_MAX=90,90'
    st = p['gcode_macro _JKS_STATE']
    p['print_stats']['state'] = 'printing'
    sim.out.clear()
    sim.step(start)
    sim.require('drive the nozzle into the bed', 'print start stops for the Z offset')
    if st['stage'] != 'preflight':
        err('[swaps] print start went on without the Z offset: %s' % st['stage'])
    if any('I changed it - update the printer' in o for o in sim.out):
        err('[swaps] the Z offset stop is not a material mismatch')
    sim.step('_JKS_PS_RESOLVE ACTION=force')
    if st['stage'] == 'preflight':
        err('[swaps] print anyway did not go on')
    p['print_stats']['state'] = 'standby'
    sim.step('_JKS_CAL_MARK NAME=z_offset')
    p['gcode_macro _JKS_SETTINGS']['mesh_mode'] = 'load'
    p['print_stats']['state'] = 'printing'
    sim.out.clear()
    sim.log.clear()
    sim.step(start)
    sim.require('still to test after your swap', 'reminder only once Z is done')
    if sim.saw('BED_MESH_PROFILE LOAD') or not sim.saw('BED_MESH_CALIBRATE'):
        err('[swaps] the old saved mesh was used')
    p['print_stats']['state'] = 'standby'
    # undo keeps what was tested since
    sv['jks_plate_offsets'] = {'smooth_pei': 0.01}
    sim.step('_JKS_SWAP_UNDO')
    if (sorted(sv['jks_cal_done']) != ['first_layer', 'level', 'pa', 'pid', 'shaper', 'z_offset'] or sv['jks_cal_pla_soak'] != 12.0
            or sv['jks_plate_offsets'] != {'smooth_pei': 0.01, 'textured_pei': 0.02} or sv['jks_swap']):
        err('[swaps] undo: %s' % sv)
    # two swaps, undo goes back to before both
    sim.step('_JKS_SWAP_GO WHAT=hotend')
    sim.step('_JKS_SWAP_GO WHAT=bed')
    if sv['jks_swap']['names'] != ['hotend', 'bed'] or 'max_flow' not in sv['jks_swap']['todo'] or 'soak' not in sv['jks_swap']['todo']:
        err('[swaps] second swap did not add to the first: %s' % sv['jks_swap'])
    sim.step('_JKS_SWAP_UNDO')
    if sv['jks_cal_pla_soak'] != 12.0 or 'smooth_pei' not in sv['jks_plate_offsets'] or 'pid' not in sv['jks_cal_done']:
        err('[swaps] undo of two swaps: %s' % sv)
    # only the surface: the other plate keeps its offset, and saving the plate ticks the step
    sim.step('_JKS_SWAP_GO WHAT=surface')
    if sv['jks_plate_offsets'] != {'textured_pei': 0.02} or sv['jks_swap']['todo'] != ['plate_z', 'first_layer']:
        err('[swaps] surface: %s' % sv)
    sim.step('_JKS_PLATE_SAVE')
    if 'plate_z' not in sv['jks_cal_done']:
        err('[swaps] saving the plate should tick plate_z')
    sim.out.clear()
    sim.step('_JKS_SWAP_LIST SKIP=first_layer')
    sim.require('All done', 'last step skipped')
    # no probe: no probe steps
    p, sim, sv = fresh(None)
    sim.step('_JKS_SWAP WHAT=bed')
    sim.step('_JKS_SWAP_GO WHAT=bed')
    if {'eddy', 'soak'} & set(sv['jks_swap']['todo']):
        err('[swaps] no probe: %s' % sv['jks_swap']['todo'])


    # JKS Deck has its own page for this: the same work, no popup
    p, sim, sv = fresh()
    popup = lambda what: sim.saw('prompt_begin') and err('[swaps] %s opened a popup with QUIET=1' % what)
    sim.out.clear()
    sim.step('_JKS_SWAP QUIET=1')
    sim.step('_JKS_SWAP_GO WHAT=bed QUIET=1')
    popup('the list')
    if sv['jks_swap']['todo'] != ['pid', 'level', 'z_offset', 'mesh', 'soak', 'first_layer']:
        err('[swaps] quiet bed list: %s' % sv['jks_swap']['todo'])
    sim.step('_JKS_SWAP_STEP KEY=pid DONE=1 QUIET=1')
    sim.step('_JKS_SWAP_LIST SKIP=level QUIET=1')
    popup('done or skip')
    if 'pid' not in sv['jks_cal_done'] or 'level' in sv['jks_swap']['todo']:
        err('[swaps] quiet done or skip did nothing: %s' % sv)
    sim.step('_JKS_SWAP_UNDO QUIET=1')
    popup('undo')
    if sv['jks_swap'] or sv['jks_cal_pla_soak'] != 12.0:
        err('[swaps] quiet undo: %s' % sv)
    p['gcode_macro _JKS_HW'].update({'has_engine': True, 'engine_features': ['slicer']})
    bad = '_JKS_ENGINE_SLICER FILE="a.gcode" SLICER="Orca" WHEN=ask START=0 POPUP=1 BAD="No start line." TIPS=""'
    sim.out.clear()
    sim.step('_JKS_SLICER_CHECK QUIET=1')
    sim.step(bad)
    popup('the slicer check')
    sim.require('No start line.', 'quiet slicer check answers in the console')
    sim.step(bad)
    if not sim.saw('prompt_begin'):
        err('[swaps] the next slicer check should have its popup again')


def scenario_flow_guard(macros, delayed):
    """Flow guard: off by default, right speed, and the limit is given back however the print ends."""
    p = printer_base({'printer': {'kinematics': 'cartesian', 'max_velocity': 300.0}, 'extruder': {'nozzle_diameter': 0.4},
                      'save_variables': {}, 'pause_resume': {}})
    sim = Sim(macros, delayed, p, 'Flow guard')
    sv, cfg, ps = p['save_variables']['variables'], p['gcode_macro _JKS_SETTINGS'], p['print_stats']
    lim = p['gcode_macro _JKS_FLOW_LIMIT']
    sv.clear()
    sim.step('_JKS_DETECT')
    start = '_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 LAYER_HEIGHT=0.2 LINE_WIDTH=0.45'

    def run(line=start):
        ps['state'] = 'printing'
        sim.log.clear()
        sim.out.clear()
        sim.step(line)
    sv['jks_cal_pla_max_flow'] = 12.0
    run()
    if sim.saw('SET_VELOCITY_LIMIT VELOCITY') or lim['on']:
        err('[flow guard] limits speed while it is off')
    cfg['flow_guard'] = True
    run()                                       # 12 / (0.2 * (0.45 - 0.04292)) = 147.4
    if not sim.saw('SET_VELOCITY_LIMIT VELOCITY=147') or not lim['on']:
        err('[flow guard] wrong limit: %s' % [x for x in sim.log if 'VELOCITY' in x])
    sim.log.clear()
    sim.step('_JKS_PRINT_END')
    if not sim.saw('SET_VELOCITY_LIMIT VELOCITY=300.0') or lim['on']:
        err('[flow guard] print end did not give the limit back')
    sv['jks_nozzle_max_flow'] = 8.0             # the lower of the two
    run()
    if not sim.saw('SET_VELOCITY_LIMIT VELOCITY=98'):
        err('[flow guard] the lower nozzle limit was not used')
    ps['state'] = 'cancelled'                   # cancelled without JKS
    sim.log.clear()
    sim.fire('_JKS_WEAR_TICK')
    if lim['on'] or not sim.saw('SET_VELOCITY_LIMIT VELOCITY=300.0'):
        err('[flow guard] a cancel outside JKS left the limit on')
    run()
    sim.step('JKS_CANCEL_PRINT')
    if lim['on']:
        err('[flow guard] cancel left the limit on')
    run(start.replace(' LAYER_HEIGHT=0.2', ''))
    sim.require('no usable LAYER_HEIGHT', 'no layer height: no limit')
    sv.pop('jks_cal_pla_max_flow')
    sv['jks_nozzle_max_flow'] = 0
    run()
    sim.require('no max flow saved for PLA', 'nothing saved: says so')
    if lim['on']:
        err('[flow guard] limited without a number')
    ps['state'] = 'standby'
    sim.step('_JKS_FLOW_GUARD')
    sim.require('Flow guard: on', 'popup')


def scenario_speed_auto(macros, delayed):
    """Automatic speed test, the Macro half: refusals, room at the ends, height, limits back, stop, watchdog."""
    def fresh(kin='cartesian', feats=('speed_test',), **extra):
        s = {'printer': {'kinematics': kin, 'max_velocity': 300.0, 'max_accel': 3000.0}, 'extruder': {'nozzle_diameter': 0.4},
             'save_variables': {}, 'pause_resume': {}}
        s.update(extra)
        p = printer_base(s)
        p['print_stats']['state'] = 'standby'
        p['save_variables']['variables'].clear()
        sim = Sim(macros, delayed, p, 'Speed auto')
        sim.step('_JKS_DETECT')
        sim.step('_JKS_ENGINE_HELLO VERSION=0.4.8 FEATURES=' + ','.join(feats))
        return p, sim, p['gcode_macro _JKS_SPEED_AUTO']
    for kw, why in (({'feats': ()}, 'needs JKS Engine'), ({'kin': 'delta'}, 'ordinary Cartesian'), ({'dual_carriage': {}}, 'ordinary Cartesian')):
        p, sim, me = fresh(**kw)
        sim.step('_JKS_SPEED_AUTO')
        sim.require(why, 'refused: %s' % why)
    p, sim, me = fresh()
    sim.step('_JKS_CAL_SPEED')
    sim.require('Find the limit by itself', 'offered in the speed menu')
    p['print_stats']['state'] = 'printing'
    sim.step('_JKS_SPEED_AUTO_START')
    if me['running']:
        err('[Speed auto] started during a print')
    p['print_stats']['state'] = 'standby'
    sim.step('_JKS_SPEED_AUTO_START TOP=9')
    sim.require("REMOTE jks_engine {'action': 'speed_test'", 'handed to Engine')
    if not me['running'] or me['top'] != 3.0:
        err('[Speed auto] start: %s' % me)
    sim.log.clear()
    sim.step('_JKS_SPEED_AUTO_RUN PATH=home')
    sim.require('GET_POSITION', 'shows the counts')
    for kin, paths in (('cartesian', 'xy'), ('corexy', 'ab')):
        for path in list(paths) + ['all', 'short']:
            p, sim, me = fresh(kin)
            sim.step('_JKS_SPEED_AUTO_START')
            p['toolhead']['homed_axes'] = 'xyz'
            p['toolhead']['position']['z'] = 0.2
            sim.log.clear()
            sim.step('_JKS_SPEED_AUTO_RUN PATH=%s V=400 A=4000' % path)
            log = list(sim.log)
            first = [i for i, x in enumerate(log) if x.startswith('G1 X')][0]
            if not any(x.startswith('G1 Z20') for x in log[:first]):
                err('[Speed auto] raced without lifting the nozzle')
            up = log.index('SET_VELOCITY_LIMIT VELOCITY=400.0 ACCEL=4000.0 ACCEL_TO_DECEL=4000.0 MINIMUM_CRUISE_RATIO=0')
            down = [i for i, x in enumerate(log) if x.startswith('SET_VELOCITY_LIMIT VELOCITY=300')][0]
            home = [i for i, x in enumerate(log) if x.startswith('G28')][0]
            if not up < down < home < log.index('GET_POSITION') or 'M400' not in log[up:down]:
                err('[Speed auto] %s: limits not back before homing' % path)
            for x in log:
                mo = re.match(r'G1 X([-\d.]+) Y([-\d.]+)', x)
                if mo and not all(45 <= float(g) <= 255 for g in mo.groups()):
                    err('[Speed auto] %s goes too close to the end: %s' % (path, x))
    # 0.6.1: X+Y together (diagonal, limits x1.41 so each motor gets V and A) and print-like quick turns
    for path in ('xy', 'zig'):
        p, sim, me = fresh('cartesian')
        sim.step('_JKS_SPEED_AUTO_START MODE=curve')
        p['toolhead']['homed_axes'] = 'xyz'
        p['toolhead']['position']['z'] = 0.2
        sim.log.clear()
        sim.step('_JKS_SPEED_AUTO_RUN PATH=%s V=400 A=4000' % path)
        log = list(sim.log)
        want = 'SET_VELOCITY_LIMIT VELOCITY=565.7 ACCEL=5657.0' if path == 'xy' else 'SET_VELOCITY_LIMIT VELOCITY=400.0 ACCEL=4000.0'
        if not any(x.startswith(want) for x in log):
            err('[Speed auto] %s: wrong limits: %s' % (path, [x for x in log if x.startswith('SET_VELOCITY_LIMIT')][:2]))
        moves = [x for x in log if re.match(r'G1 X', x)]
        if len(moves) < (16 if path == 'xy' else 100):
            err('[Speed auto] %s: only %d moves' % (path, len(moves)))
        for x in moves:
            mo = re.match(r'G1 X([-\d.]+) Y([-\d.]+)', x)
            if mo and not all(45 <= float(g) <= 255 for g in mo.groups()):
                err('[Speed auto] %s goes too close to the end: %s' % (path, x))
        if 'GET_POSITION' not in log:
            err('[Speed auto] %s: no step count after' % path)
        if path == 'xy':
            # every fast move must move X and Y by the same amount (a pure X leg would run X 1.41x too hard)
            pts = [tuple(float(g) for g in re.match(r'G1 X([-\d.]+) Y([-\d.]+)', x).groups()) for x in moves]
            up = log.index(want.split(' ACCEL')[0] + [x for x in log if x.startswith(want)][0][len(want.split(' ACCEL')[0]):])
            fast = [tuple(float(g) for g in re.match(r'G1 X([-\d.]+) Y([-\d.]+)', x).groups()) for x in log[up:] if re.match(r'G1 X', x)]
            for (x0, y0), (x1, y1) in zip(fast, fast[1:]):
                if abs(abs(x1 - x0) - abs(y1 - y0)) > 0.05:
                    err('[Speed auto] xy has a move that is not a 45-degree diagonal: %s,%s to %s,%s' % (x0, y0, x1, y1))
                    break
    xy_len = me['lengths'].get('xy')
    if not xy_len:
        err('[Speed auto] no diagonal length for Engine: %s' % me['lengths'])
    # not homed any more: no fast move
    p['toolhead']['homed_axes'] = ''
    sim.log.clear()
    sim.step('_JKS_SPEED_AUTO_RUN PATH=a V=400 A=4000')
    if sim.saw('G1 X') or me['running']:
        err('[Speed auto] moved, or kept going, without being homed')
    # stop, then a late try from Engine
    sim.step('_JKS_SPEED_AUTO_START')
    sim.step('_JKS_SPEED_AUTO_STOP')
    p['toolhead']['homed_axes'] = 'xyz'
    sim.log.clear()
    sim.step('_JKS_SPEED_AUTO_RUN PATH=a V=400 A=4000')
    if any(x.startswith('G1') for x in sim.log) or me['running']:
        err('[Speed auto] moved after Stop')
    # Engine went away
    sim.step('_JKS_SPEED_AUTO_START')
    p['idle_timeout'] = {'state': 'Ready'}
    sim.fire('_JKS_SPEED_AUTO_WATCH')
    if me['running']:
        err('[Speed auto] the watchdog did not end the test')
    sv = p['save_variables']['variables']
    sim.step('_JKS_SPEED_AUTO_DONE V=0 A=0 TITLE="Lost steps" MSG="x"')
    if 'jks_speed_ok' in sv:
        err('[Speed auto] saved a failed test')
    sim.step('_JKS_SPEED_AUTO_DONE V=340 A=4200 TITLE="Speed test done" MSG="fine"')
    if sv.get('jks_speed_ok') != {'v': 340, 'a': 4200} or 'speed' not in sv.get('jks_cal_done', []):
        err('[Speed auto] result not saved: %s' % sv)
    sim.require('Use these (340 mm/s, 4200 mm/s2)', 'offers to use them')
    if sim.saw('Go higher to find'):
        err('[Speed auto] offered Go higher when a limit was found')
    sim.step('_JKS_SPEED_AUTO_DONE V=445 A=5700 NOLIMIT=1 TITLE="No limit found" MSG="all clean"')
    sim.require('Go higher to find the real limit', 'no limit: go higher')
    # use them: asks first, then at once and after every restart
    sim.log.clear()
    sim.step('_JKS_SPEED_USE V=445 A=5700')
    if 'jks_speed_use' in sv:
        err('[Speed auto] used without asking')
    sim.require('printer.cfg itself is not changed', 'says the file is left alone')
    sim.step('_JKS_SPEED_USE V=445 A=5700 CONFIRM=1')
    if sv.get('jks_speed_use') != {'v': 445, 'a': 5700} or not sim.saw('SET_VELOCITY_LIMIT VELOCITY=445 ACCEL=5700'):
        err('[Speed auto] use: %s' % sv.get('jks_speed_use'))
    if '_JKS_SPEED_USE_BOOT' not in delayed['_JKS_BOOT'].src:
        err('[Speed auto] _JKS_BOOT does not set your limits')
    sim.log.clear()
    sim.step('_JKS_SPEED_USE_BOOT')
    sim.require('SET_VELOCITY_LIMIT VELOCITY=445 ACCEL=5700', 'set again after a restart')
    sim.log.clear()
    sim.step('_JKS_CAL_LIMITS_RESET')
    sim.require('SET_VELOCITY_LIMIT VELOCITY=445 ACCEL=5700', 'tests put back your limits, not printer.cfg')
    sim.step('_JKS_CAL_SPEED')
    sim.require('Back to the printer.cfg limits', 'undo offered')
    sim.log.clear()
    sim.step('_JKS_SPEED_USE CLEAR=1')
    sim.require('SET_VELOCITY_LIMIT VELOCITY=300.0 ACCEL=3000.0', 'undo puts printer.cfg back')
    sim.log.clear()
    sim.step('_JKS_SPEED_USE_BOOT')
    if sim.saw('VELOCITY=445'):
        err('[Speed auto] still used after undo')
    # printer.cfg: two yes presses before Engine is asked
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.8 FEATURES=speed_test,cfg_write')
    sim.step('_JKS_SPEED_AUTO_DONE V=445 A=5700 NOLIMIT=1 TITLE="No limit found" MSG="all clean"')
    sim.require('Put them in printer.cfg|_JKS_SPEED_CFG V=445 A=5700', 'offers printer.cfg')
    sim.log.clear()
    sim.step('_JKS_SPEED_CFG V=445 A=5700')
    sim.require('max_velocity 300 becomes 445', 'first popup shows the change')
    sim.step('_JKS_SPEED_CFG V=445 A=5700 STEP=2')
    if sim.saw('REMOTE'):
        err('[Speed auto] printer.cfg asked for before the second yes')
    sim.step('_JKS_SPEED_CFG V=445 A=5700 STEP=3')
    sim.require("REMOTE jks_engine {'action': 'speed_cfg', 'args': {'v': '445', 'a': '5700'}}", 'Engine asked after two yes presses')
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.step('_JKS_SPEED_CFG V=445 A=5700 STEP=3')
    if sim.saw('REMOTE'):
        err('[Speed auto] printer.cfg changed during a print')
    p['print_stats']['state'] = 'standby'
    # the macros panel button
    sim.step('JKS_SPEED_TEST')
    sim.require('Automatic speed test', 'blank boxes: the menu')
    sim.step('JKS_SPEED_TEST V_TOP=900 A_TOP=12000 V_FROM=445')
    if (me['v_top'], me['a_top'], me['v_from'], me['a_from']) != (900.0, 12000.0, 445.0, 0.0):
        err('[Speed auto] JKS_SPEED_TEST boxes: %s' % me)
    sim.step('_JKS_SPEED_AUTO_STOP')
    # chart and infill: start popups, the mode for Engine, infill moves stay on the bed
    sim.step('_JKS_SPEED_AUTO_CHART')
    sim.require('MODE=chart TOP=2', 'chart start')
    sim.step('_JKS_SPEED_AUTO_START MODE=chart TOP=2')
    if me['mode'] != 'chart':
        err('[Speed auto] chart mode: %s' % me)
    sim.step('_JKS_SPEED_AUTO_STOP')
    # speed curve (0.6.0): menu button only with an Engine that has it, shaper limit handed over, result text
    p2, sim2, me2 = fresh(feats=('speed_test', 'cfg_write'))
    sim2.step('_JKS_SPEED_AUTO')
    if sim2.saw('_JKS_SPEED_CURVE'):
        err('[Speed curve] menu button without the Engine feature')
    p2, sim2, me2 = fresh(feats=('speed_test', 'cfg_write', 'speed_curve'))
    sim2.step('_JKS_SPEED_AUTO')
    sim2.require('_JKS_SPEED_CURVE', 'curve button with a new Engine')
    p2['save_variables']['variables']['jks_shaper_auto'] = {'x': 'mzv', 'y': 'mzv', 'accel': 3500}
    sim2.step('_JKS_SPEED_CURVE')
    sim2.require('MODE=curve TOP=2', 'curve start')
    sim2.step('_JKS_SPEED_AUTO_START MODE=curve TOP=2')
    if me2['mode'] != 'curve' or me2['shaper_accel'] != 3500:
        err('[Speed curve] start: %s' % me2)
    sim2.log.clear()
    sim2.step('_JKS_SPEED_AUTO_DONE V=399 A=2900 CURVE=1 TITLE="Speed curve done" MSG="curve"')
    sim2.require('JKS Orca Sync', 'curve result points to Orca Sync')
    sim2.require('_JKS_SPEED_CFG V=399 A=2900', 'curve result offers the printer.cfg ceiling')
    sim.step('_JKS_SPEED_AUTO_INFILL')
    sim.require('MODE=infill TOP=1 V_FROM=445 A_FROM=5700', 'infill uses the last result')
    sim.step('_JKS_SPEED_AUTO_START MODE=infill TOP=1 V_FROM=445 A_FROM=5700')
    p['toolhead']['homed_axes'] = 'xyz'
    p['toolhead']['position']['z'] = 30
    sim.log.clear()
    sim.step('_JKS_SPEED_AUTO_RUN PATH=infill V=445 A=5700')
    moves = [x for x in sim.log if re.match(r'G1 X', x)]
    if len(moves) < 150:
        err('[Speed auto] infill: only %d moves' % len(moves))
    for x in moves:
        mo = re.match(r'G1 X([-\d.]+) Y([-\d.]+)', x)
        if not all(45 <= float(g) <= 255 for g in mo.groups()):
            err('[Speed auto] infill goes too close to the end: %s' % x)
    sim.step('_JKS_SPEED_AUTO_STOP')
    sim.step('_JKS_SPEED_AUTO_START MODE=nonsense')
    if me['mode'] != 'limits':
        err('[Speed auto] unknown mode kept: %s' % me['mode'])
    sim.step('_JKS_SPEED_AUTO_STOP')
    # go higher from the last result, and your own numbers
    p['print_stats']['state'] = 'standby'
    sim.step('_JKS_SPEED_AUTO_HIGHER')
    sim.require('Up to 900 mm/s, 9000 mm/s2', 'three times printer.cfg offered')
    sim.step('_JKS_SPEED_AUTO_START TOP=2 FROM=last')
    if (me['top'], me['v_from'], me['a_from']) != (2.0, 445.0, 5700.0):
        err('[Speed auto] go higher: %s' % me)
    sim.step('_JKS_SPEED_AUTO_STOP')
    sim.step('_JKS_SPEED_AUTO_START V_TOP=900 A_TOP=12000')
    if (me['v_top'], me['a_top'], me['v_from']) != (900.0, 12000.0, 0.0):
        err('[Speed auto] own numbers: %s' % me)


# Bed temperature and heater power every 10 s, from the moment M190 would let
# go (real soak tests, 11 Dec 2026). Z had settled 107 s in on Chris, 45 s on Larry.
SOAK_CHRIS = [(60.81, 0.134), (60.64, 0.203), (60.58, 0.14), (60.44, 0.16), (60.32, 0.246), (60.23, 0.246), (60.14, 0.193), (60.1, 0.282), (60.06, 0.216), (60.02, 0.242), (59.99, 0.192), (59.99, 0.221), (59.98, 0.188), (59.98, 0.166), (59.98, 0.204), (59.98, 0.251), (59.99, 0.231), (60.0, 0.256), (60.01, 0.187), (60.02, 0.196), (60.05, 0.18), (60.05, 0.155), (60.06, 0.183), (60.06, 0.151), (60.06, 0.213), (60.06, 0.109), (60.05, 0.194), (60.05, 0.176), (60.03, 0.134)]
SOAK_LARRY = [(60.86, 0.0), (60.74, 0.129), (60.63, 0.039), (60.54, 0.111), (60.46, 0.146), (60.42, 0.127), (60.34, 0.101), (60.29, 0.145), (60.23, 0.183), (60.17, 0.253), (60.14, 0.214), (60.12, 0.095), (60.1, 0.014), (60.06, 0.17), (60.07, 0.096), (60.05, 0.048), (60.02, 0.041), (60.03, 0.109), (60.02, 0.164), (60.01, 0.14), (60.0, 0.085), (60.0, 0.107), (60.0, 0.038)]


def scenario_soak_places(macros, delayed):
    """The soak test on a made-up bed whose edges warm up later than its middle."""
    import math
    import random

    def begin(mesh, status=True, probe=(0, 0), secs=6.0, edge_tau=6.0, noise=0.0, swing=0.0, creep=0.0, temp=1.0):
        s = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4}, 'heater_bed': {'control': 'pid', 'max_temp': 120},
             'save_variables': {}, 'pause_resume': {}, 'bltouch': {'x_offset': probe[0], 'y_offset': probe[1]}}
        if mesh:
            s['bed_mesh'] = mesh
        p = printer_base(s)
        p.setdefault('probe', {})['last_z_result'] = 0.0
        if status:
            p['display_status'] = {'message': None, 'progress': 0}
        sim = Sim(macros, delayed, p, 'Soak places')
        p['print_stats']['state'] = 'standby'
        p['save_variables']['variables'].clear()
        sim.step('_JKS_DETECT')
        rnd, th, seen = random.Random(4), p['toolhead'], []
        th['estimated_print_time'] = 500.0

        def bed():
            """Hot after 3 minutes. Then every place grows 0.1 mm, slowly slower: the middle in tau 2 min, the edges later."""
            x, y = [float(re.search(a + r'(-?[\d.]+)', next(l for l in reversed(sim.log) if l.startswith('G1 X'))).group(1)) for a in 'XY']
            seen.append((x, y))
            m = (th['estimated_print_time'] - 500.0) / 60
            tau = 2.0 if len(seen) % len(sim_pts()) == 1 or len(sim_pts()) == 1 else edge_tau
            p['probe']['last_z_result'] = 1 + 0.1 * (1 - math.exp(-m / tau)) + rnd.gauss(0, noise) + (creep * m if tau == edge_tau else 0) + swing * (len(seen) // 5 % 2)
            th['estimated_print_time'] += secs

        def sim_pts():
            return p['gcode_macro _JKS_CAL_SOAK']['pts']
        sim.probing = bed

        def go(most=80):
            sim.step('_JKS_CAL_SOAK_GO MATERIAL=PLA TEMP=60')
            n = 0
            while '_JKS_CAL_SOAK_TICK' in sim.timers and n < most:
                start = th['estimated_print_time']
                p['heater_bed']['temperature'] = min(60.0 * temp, 25 + (start - 500) / 60 * 12)
                sim.fire('_JKS_CAL_SOAK_TICK')
                n += 1
                # Klipper counts the wait from the start of the round
                if '_JKS_CAL_SOAK_TICK' in sim.timers:
                    left = start + sim.timers['_JKS_CAL_SOAK_TICK'] - th['estimated_print_time']
                    if left < 0:
                        err('[soak places] no time between the rounds for the Stop button')
                    th['estimated_print_time'] += max(left, 0)
            return n
        return p, sim, seen, go

    box = {'mesh_min': [20.0, 30.0], 'mesh_max': [280.0, 270.0]}
    # five places, inside the mesh area once the probe offset is taken off
    p, sim, seen, go = begin(box, probe=(10, -5))
    go()
    if seen[:5] != [(140.0, 155.0), (10.0, 35.0), (270.0, 35.0), (270.0, 275.0), (10.0, 275.0)]:
        err('[soak places] went to %s' % seen[:5])
    sv = p['save_variables']['variables']
    five = sv.get('jks_cal_pla_soak')
    sim.require('The middle was steady', 'says middle and edges apart')
    mo = re.search(r'steady (\d+) min after the bed reached 60C, the edges after (\d+) min', '\n'.join(sim.out))
    if not mo or not int(mo.group(1)) < int(mo.group(2)) == five:
        err('[soak places] the slowest place must decide: %s, saved %s' % (mo and mo.groups(), five))
    if sum('action:prompt_begin Heat soak' in o for o in sim.out) != 1:
        err('[soak places] the popup came back while the test ran')
    sim.require('M117 Soak: test,', 'status line in the test')
    sim.require('edges still moving', 'says what it waits for')
    # what the old test did, only the middle, stops too early on such a bed
    p, sim, seen, go = begin(None)
    go()
    one = p['save_variables']['variables'].get('jks_cal_pla_soak')
    if len(set(seen)) != 1 or one is None or not one < five:
        err('[soak places] without a mesh only the middle: %s, %s against %s' % (set(seen), one, five))
    sim.require('no [bed_mesh] with an area', 'says why it is only the middle')
    # an ordinary probe is not that exact, and a slow one needs more than a minute a round
    for kw in ({'noise': 0.0015}, {'secs': 15.0}, {'noise': 0.0015, 'secs': 15.0}):
        p, sim, seen, go = begin(box, **kw)
        n = go()
        got = p['save_variables']['variables'].get('jks_cal_pla_soak')
        if got is None or abs(got - five) > 8:
            err('[soak places] %s: %s min, expected about %s (%d rounds)' % (kw, got, five, n))
    # never steady, and a bed that never gets hot: nothing saved, and it ends
    for kw, says in (({'swing': 0.05}, 'Still drifting after 45 min'), ({'creep': 0.004}, 'not every edge did'), ({'temp': 0.8}, 'never got to 60C')):
        p, sim, seen, go = begin(box, **kw)
        n = go()
        sim.require(says, str(kw))
        if n > 50 or 'jks_cal_pla_soak' in p['save_variables']['variables'] or p['gcode_macro _JKS_CAL_SOAK']['running']:
            err('[soak places] %s: %d rounds, %s' % (kw, n, p['save_variables']['variables']))
    # a round bed, a spot that must not be probed, a probe that can't get to the corner
    p, sim, seen, go = begin({'mesh_radius': 100.0, 'mesh_origin': [150.0, 150.0]})
    go(1)
    if seen != [(150.0, 150.0), (150.0, 50.0), (250.0, 150.0), (150.0, 250.0), (50.0, 150.0)]:
        err('[soak places] round bed: %s' % seen)
    p, sim, seen, go = begin(dict(box, faulty_region_1_min=[270.0, 260.0], faulty_region_1_max=[300.0, 300.0]))
    go(1)
    if len(seen) != 4 or (280.0, 270.0) in seen:
        err('[soak places] probed a faulty region: %s' % seen)
    p, sim, seen, go = begin(box, probe=(40, 0))
    go(1)
    if min(x for x, y in seen) < p['toolhead']['axis_minimum']['x']:
        err('[soak places] past the end of the axis: %s' % seen)
    # the probe fails: one more try, then it stops by itself instead of standing there for ever
    p, sim, seen, go = begin(box)
    good = sim.probing
    sim.step('_JKS_CAL_SOAK_GO MATERIAL=PLA TEMP=60')

    def broken():
        raise Abort('No trigger on probe after full movement')
    for probing, tries, on in ((broken, 1, True), (good, 0, True), (broken, 1, True), (broken, 2, True), (broken, 2, False)):
        sim.probing = probing
        try:
            sim.fire('_JKS_CAL_SOAK_TICK')
        except Abort:
            pass
        me = p['gcode_macro _JKS_CAL_SOAK']
        if me['running'] != on or me['fails'] != tries or ('_JKS_CAL_SOAK_TICK' in sim.timers) != on:
            err('[soak places] failed probe: %s tries, running %s, wanted %s %s' % (me['fails'], me['running'], tries, on))
    sim.require('Probing went wrong twice', 'says why it stopped')
    # motors off halfway: no blind moves
    p, sim, seen, go = begin(box)
    go(2)
    p['toolhead']['homed_axes'] = ''
    n = len(seen)
    sim.fire('_JKS_CAL_SOAK_TICK')
    if len(seen) != n or p['gcode_macro _JKS_CAL_SOAK']['running']:
        err('[soak places] probed without being homed')


def scenario_soak_count(macros, delayed):
    """At print start: one popup, and the status line counts down."""
    def begin(extra, status=True, smart=False, chamber=None):
        p = printer_base({'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4},
                          'heater_bed': {'control': 'pid'}, 'save_variables': {}, 'pause_resume': {}})
        p['save_variables']['variables'].clear()
        if status:
            p['display_status'] = {'message': 'Mine', 'progress': 0}
        if chamber is not None:
            p['temperature_sensor chamber'] = {'temperature': chamber}
            p['configfile']['settings']['temperature_sensor chamber'] = {}
        sim = Sim(macros, delayed, p, 'Soak count')
        p['print_stats']['state'] = 'standby'
        sim.step('_JKS_DETECT')
        p['gcode_macro _JKS_SETTINGS']['smart_soak'] = smart
        p['print_stats']['state'] = 'printing'
        sim.out.clear(); sim.log.clear()
        sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4' + extra)
        return p, sim, p['gcode_macro _JKS_STATE']

    def lines(sim):
        return [x[5:] for x in sim.log if x.startswith('M117 ')]

    def popups(sim):
        return sum('action:prompt_begin Heat soaking' in o for o in sim.out)
    p, sim, st = begin(' SOAK=2')
    for i in range(12):
        p['display_status']['message'] = lines(sim)[-1]
        sim.fire('_JKS_SOAK_TICK')
    if st['stage'] != 'printing' or popups(sim) != 1:
        err('[soak count] stage %s, %d popups' % (st['stage'], popups(sim)))
    if lines(sim)[:3] != ['Soak: 2:00 left', 'Soak: 1:50 left', 'Soak: 1:40 left'] or lines(sim)[-1] != 'Soak: 0:10 left':
        err('[soak count] status line: %s' % lines(sim))
    if 'M117' not in sim.log:
        err('[soak count] the status line was not cleaned up')
    # somebody else's text on the status line stays
    p, sim, st = begin(' SOAK=2')
    p['display_status']['message'] = 'Mine'
    sim.step('_JKS_SOAK_DONE')
    if 'M117' in sim.log:
        err('[soak count] cleared a text that is not from JKS')
    # abort cleans up too
    p, sim, st = begin(' SOAK=2')
    p['display_status']['message'] = 'Soak: 2:00 left'
    sim.step('JKS_CANCEL_PRINT')
    if 'M117' not in sim.log or '_JKS_SOAK_TICK' in sim.timers:
        err('[soak count] abort left the time on the status line')
    # smart soak has no end time, a chamber says its temperature
    p, sim, st = begin('', smart=True)
    for i in range(5):
        sim.fire('_JKS_SOAK_TICK')
    if lines(sim)[-1] != 'Soak: 0:50, waiting for steady bed power' or popups(sim) != 1:
        err('[soak count] smart: %s' % lines(sim))
    p, sim, st = begin(' SOAK=0 CHAMBER=45', chamber=31.6)
    sim.fire('_JKS_SOAK_TICK')
    if lines(sim)[-1:] != ['Soak: chamber 31 of 45C'] or sim.saw('Chamber 31.6C of'):
        err('[soak count] chamber: %s' % lines(sim))
    # no status line: the popup is still the only place to show the time
    p, sim, st = begin(' SOAK=2', status=False)
    for i in range(6):
        sim.fire('_JKS_SOAK_TICK')
    if lines(sim) or popups(sim) != 3:
        err('[soak count] without a status line: %s, %d popups' % (lines(sim), popups(sim)))
    sim.require('Bed soak 1.0 of 2 min', 'the popup counts')


def scenario_print_start(macros, delayed):
    """The print start popup: presets, single steps, what the slicer line overrules, and what a print then does."""
    line = '_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 MESH_MIN=50,50 MESH_MAX=100,100'

    def make(more=None, drop=(), **kw):
        s = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'min_extrude_temp': 170,
                                                              'max_extrude_only_distance': 50.0, 'max_extrude_cross_section': 0.64},
             'heater_bed': {'control': 'pid'}, 'bltouch': {}, 'quad_gantry_level': {}, 'pause_resume': {}, 'save_variables': {},
             'bed_mesh': {'mesh_min': (20.0, 20.0), 'mesh_max': (280.0, 280.0), 'probe_count': (7, 7)}}
        s.update(more or {})
        for k in drop:
            s.pop(k)
        p = printer_base(s, **kw)
        sim = Sim(macros, delayed, p, 'Print start')
        p['save_variables']['variables'].clear()
        cfg = p['gcode_macro _JKS_SETTINGS']
        cfg.update({'brush_enabled': True, 'brush_x': 60.0, 'brush_y': 245.0, 'start_wipe': True, 'start_level': True, 'start_soak': True,
                    'smart_soak': False, 'bed_soak_min': 0, 'mesh_mode': 'adaptive', 'purge_mode': 'line', 'level_every_print': True,
                    'material_check': True, 'abrasive_check': True, 'mmu_skip_purge': False})
        p['print_stats']['state'] = 'standby'
        sim.step('_JKS_DETECT')
        p['gcode_macro _JKS_STATE']['phase'] = 'idle'
        return p, sim, cfg, p['save_variables']['variables']

    def run(p, sim, extra=''):
        """One print start: which steps ran, and the job."""
        st = p['gcode_macro _JKS_STATE']
        p['print_stats']['state'] = 'printing'
        p['quad_gantry_level']['applied'] = False
        sim.out.clear(); sim.log.clear()
        sim.step(line + extra)
        soak = st['stage'] == 'soak'
        if soak:
            sim.step('_JKS_SOAK_DONE')
        if st['stage'] != 'printing':
            err('[Print start] stuck in %s after %s' % (st['stage'], extra))
        seen = {'soak': soak, 'level': any(q.startswith('QUAD_GANTRY_LEVEL') for q in sim.log),
                'mesh': any(q.startswith('BED_MESH_CALIBRATE') for q in sim.log), 'load': any(q.startswith('BED_MESH_PROFILE LOAD') for q in sim.log),
                'wipe': any(q.startswith('SAVE_GCODE_STATE NAME=_jks_wipe') for q in sim.log), 'purge': any(q.startswith('_JKS_PURGE_LINE') for q in sim.log)}
        home = any(q.startswith('G28') for q in sim.log)
        sim.step('_JKS_PRINT_END')
        p['print_stats']['state'] = 'standby'
        st['phase'] = 'idle'
        if not home:
            err('[Print start] did not home')
        return ' '.join(k for k in seen if seen[k])

    def same(got, want, what):
        if got != want:
            err('[Print start] %s: %r, wanted %r' % (what, got, want))

    # nobody touched it: the start of before
    p, sim, cfg, sv = make()
    same(run(p, sim), 'level mesh wipe purge', 'as installed')
    sv['jks_cal_pla_soak'] = 12.0
    same(run(p, sim), 'soak level mesh wipe purge', 'time of the soak test')
    sim.out.clear()
    sim.step('_JKS_START_MENU')
    sim.require('your own mix', 'no preset yet')
    sim.require('Heat soak: time from the soak test', 'soak shown')
    # presets
    sim.step('_JKS_START_MENU PRESET=everything')
    sim.require('Now: Everything', 'preset named')
    same(run(p, sim), 'soak level mesh wipe purge', 'everything')
    if not cfg['smart_soak']:
        err('[Print start] everything did not pick the smart soak')
    sim.step('_JKS_START_MENU PRESET=quick')
    sim.require('Now: Quick', 'quick named')
    same(run(p, sim), 'level load wipe purge', 'quick')
    sim.step('_JKS_START_MENU PRESET=bare')
    sim.require('Leveling is off', 'level warning')
    sim.require('Bed mesh is off', 'mesh warning')
    same(run(p, sim), '', 'bare')
    if cfg['abrasive_check'] is not True or cfg['material_check'] is not False:
        err('[Print start] bare: the CF / GF check must stay')
    # the slicer line wins, and the popup says so
    same(run(p, sim, ' LEVEL=1 MESH=full PURGE=line SOAK=3'), 'soak level mesh purge', 'slicer line over bare')
    same(sv.get('jks_start_sent'), ['soak', 'level', 'mesh', 'purge'], 'what the slicer sent')
    sim.out.clear()
    sim.step('_JKS_START_MENU')
    sim.require('Bed mesh: off (slicer)', 'slicer mark')
    run(p, sim, ' MESH=[nothing]')
    same(sv.get('jks_start_sent'), [], 'an unfilled value is not sent')
    # a Z offset still to do after a swap stops the print, with every check off
    sv['jks_swap'] = {'todo': ['z_offset']}
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step(line)
    sim.require('Z offset has not been done since your swap', 'swap check stays on')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')
    sv.pop('jks_swap')
    p['print_stats']['state'] = 'standby'
    p['gcode_macro _JKS_STATE'].update({'phase': 'idle', 'holding': False})
    # every step goes through all its choices, comes back, and survives a restart
    for step, n in (('material', 2), ('abrasive', 2), ('soak', 7), ('level', 3), ('mesh', 4), ('wipe', 2), ('purge', 4),
                    ('purge_amount', 5), ('purge_change_amount', 5), ('flush_amount', 5)):
        seen = []
        for i in range(n + 1):
            sim.step('_JKS_START_MENU STEP=' + step)
            seen.append(repr(sorted(cfg.items(), key=str)))
        if len(set(seen)) != n or seen[0] != seen[-1]:
            err('[Print start] %s has %d choices, wanted %d' % (step, len(set(seen)), n))
    keep = dict(sv['jks_settings'])
    for k in keep:
        cfg[k] = None
    sim.step('_JKS_SETTINGS_APPLY')
    if any(cfg[k] != v or type(cfg[k]) is not type(v) for k, v in keep.items()):
        err('[Print start] not the same after a restart')
    sim.out.clear()
    sim.step('_JKS_SETTINGS_CHECK')
    sim.require('all good', 'settings check likes them')
    # a page picks a value itself, without a popup
    sim.out.clear()
    for step, val, key, want in (('soak', '10', 'bed_soak_min', 10), ('soak', 'off', 'start_soak', False), ('mesh', 'full', 'mesh_mode', 'full'),
                                 ('wipe', 'on', 'start_wipe', True), ('wipe', 'off', 'start_wipe', False), ('purge_amount', '40', 'purge_amount', 40.0),
                                 ('material', 'off', 'material_check', False), ('level', 'off', 'start_level', False)):
        sim.step('_JKS_START_MENU STEP=%s VALUE=%s QUIET=1' % (step, val))
        same(cfg[key], want, 'VALUE=%s for %s' % (val, step))
    if sim.saw('prompt_begin'):
        err('[Print start] QUIET=1 opened a popup')
    sim.step('_JKS_START_MENU STEP=mesh VALUE=banana QUIET=1')
    sim.require("mesh can't be 'banana'", 'a wrong value is refused')
    same(cfg['mesh_mode'], 'full', 'after a wrong value')
    # the other settings and picks of the page in JKS Deck: no popup either
    sim.out.clear()
    for key, val, want in (('slow_cooldown', 'off', 'off'), ('end_motors_off', 'off', False), ('end_motors_off', 'on', True),
                           ('pause_cool_after_min', '0', 0), ('ui_mode', 'prompt', 'prompt'), ('power_off_after_print', 'on', True), ('beeper', 'off', False)):
        sim.step('_JKS_SETTING_NEXT KEY=%s VALUE=%s QUIET=1' % (key, val))
        same(cfg[key], want, 'VALUE=%s for %s' % (val, key))
    sim.step('_JKS_SETTING_NEXT KEY=slow_cooldown VALUE=banana QUIET=1')
    sim.require("slow_cooldown can't be 'banana'", 'a wrong setting is refused')
    same(cfg['slow_cooldown'], 'off', 'after a wrong setting')
    sim.step('_JKS_PLATE_SET NAME=glass QUIET=1')
    sim.step('_JKS_PARK_SET FOR=end POS=front QUIET=1')
    sim.step('_JKS_SET_MATERIAL MATERIAL=PETG')
    sim.step('_JKS_SET_NOZZLE DIAMETER=0.6')
    sim.step('_JKS_SET_NOZZLE TYPE=brass')
    sim.step('_JKS_SET_NOZZLE STYLE=cht')
    same([sv.get(k) for k in ('jks_plate', 'jks_end_park', 'jks_material', 'jks_nozzle', 'jks_nozzle_type', 'jks_nozzle_style')],
         ['glass', 'front', 'PETG', 0.6, 'brass', 'cht'], 'picks of the page')
    if sim.saw('prompt_begin'):
        err('[Print start] a pick of the page opened a popup')
    # not while a print is starting
    p['gcode_macro _JKS_STATE']['phase'] = 'starting'
    sim.step('_JKS_START_MENU PRESET=bare')
    sim.require('a print is starting right now', 'refused while starting')
    same(cfg['mesh_mode'], 'full', 'while starting')
    # steps a printer does not have stay away
    p, sim, cfg, sv = make({'heater_bed': {'control': 'watermark'}}, ('bltouch', 'quad_gantry_level'))
    cfg['brush_enabled'] = False
    p['bed_mesh']['profiles'].clear()
    sim.out.clear()
    sim.step('_JKS_START_MENU')
    for word in ('Level the gantry', 'Wipe the nozzle', 'full bed'):
        if sim.saw(word):
            err('[Print start] shows %r without the hardware' % word)
    sim.require('no saved bed mesh yet', 'says there is no mesh')
    for i in range(8):
        sim.step('_JKS_START_MENU STEP=soak')
        if cfg['smart_soak']:
            err('[Print start] smart soak without a PID bed')
    for q in ('everything', 'quick', 'bare'):
        sim.step('_JKS_START_MENU PRESET=' + q)
        run(p, sim)


def scenario_smart_soak(macros, delayed):
    """Smart soak against real bed power, plus when it must not run or must give up."""
    def begin(control='pid', smart=True, extra='', **sv):
        p = printer_base({'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4},
                          'heater_bed': {'control': control}, 'save_variables': {}, 'pause_resume': {}})
        sim = Sim(macros, delayed, p, 'Smart soak')
        p['print_stats']['state'] = 'standby'
        p['save_variables']['variables'].clear()
        p['save_variables']['variables'].update(sv)
        sim.step('_JKS_DETECT')
        p['gcode_macro _JKS_SETTINGS']['smart_soak'] = smart
        p['print_stats']['state'] = 'printing'
        sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4' + extra)
        return p, sim, p['gcode_macro _JKS_STATE']

    def feed(p, sim, st, data):
        for i, (t, pw) in enumerate(data):
            p['heater_bed'].update({'temperature': t, 'power': pw, 'target': 60.0})
            sim.fire('_JKS_SOAK_TICK')
            if st['stage'] != 'soak':
                return (i + 1) * 10
        return None
    for name, data, z in (('Chris', SOAK_CHRIS, 107), ('Larry', SOAK_LARRY, 45)):
        p, sim, st = begin(jks_cal_pla_soak=25.0)      # the measured time is not added on top
        if st['stage'] != 'soak':
            err('[smart soak] did not hold: %s' % st['stage'])
        took = feed(p, sim, st, data)
        if took is None or took < max(z, 180):
            err('[smart soak] %s finished at %s s' % (name, took))
        sim.require('bed power levelled off', name)
    # your own time is still the least
    p, sim, st = begin(extra=' SOAK=5')
    if feed(p, sim, st, [(60.0, 0.15)] * 60) != 300:
        err('[smart soak] SOAK=5 was cut short')
    # power that keeps falling, then giving up
    p, sim, st = begin()
    took = feed(p, sim, st, [(60.0, max(0.0, 1.0 - 0.005 * i)) for i in range(200)])
    if took != 1800:
        err('[smart soak] should give up after 30 min: %s' % took)
    sim.require('never levelled off', 'gave up')
    # off, SOAK=0, or a bed that only switches on and off: the old way
    for kw, want in (({'smart': False}, False), ({'extra': ' SOAK=0'}, False), ({'control': 'watermark'}, False),
                     ({'control': 'watermark', 'jks_cal_pla_soak': 2.0}, True)):
        p, sim, st = begin(**kw)
        if st['job']['smart'] or (st['stage'] == 'soak') != want:
            err('[smart soak] %s: smart %s, stage %s' % (kw, st['job']['smart'], st['stage']))


def scenario_orca_boxes(macros, delayed):
    """The Orca boxes from the wizard, with and without a filament changer, are the ones in docs/ORCA_SETUP.md."""
    with open(os.path.join(ROOT, 'docs', 'ORCA_SETUP.md'), encoding='utf-8') as f:
        doc = f.read()
    v = printer_base({'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4}})
    sim = Sim(macros, delayed, v, 'Orca boxes')
    st = v['gcode_macro _JKS_SETUP']
    for key in ('orca_start', 'orca_mmu_start', 'orca_layer'):
        if '\n'.join(st[key]) + '\n```' not in doc:
            err('[orca boxes] %s in the wizard is not what docs/ORCA_SETUP.md says' % key)
    for key in ('orca_start', 'orca_mmu_start'):
        if st[key][-1] != 'SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]':
            err('[orca boxes] %s does not tell Klipper how many layers there are' % key)


def scenario_soak_wait(macros, delayed):
    """The soak holds the file without a pause; an older start G-code still gets paused."""
    start = '_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 SOAK=%s%s'
    waits = ['_JKS_START_WAIT'] * 2

    def begin(state='printing'):
        p = printer_base({'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4},
                          'heater_bed': {'control': 'pid'}, 'save_variables': {}, 'pause_resume': {}})
        sim = Sim(macros, delayed, p, 'Soak wait')
        p['print_stats']['state'] = 'standby'
        p['save_variables']['variables'].clear()
        sim.step('_JKS_DETECT')
        p['gcode_macro _JKS_SETTINGS']['smart_soak'] = False
        p['print_stats']['state'] = state
        st = p['gcode_macro _JKS_STATE']
        st['file_wait'] = 'looping'            # left over from a print killed outside JKS
        sim.sd_loops = []
        return p, sim, st

    def paused(sim):
        return any(x.split()[0] in ('PAUSE', 'RESUME', '_JKS_BASE_PAUSE', '_JKS_BASE_RESUME', 'PAUSE_BASE', 'RESUME_BASE') for x in sim.log)

    for how in ('time', 'skip', 'abort', 'pause'):
        p, sim, st = begin()
        f = [start % (2, ' WAIT=1')] + waits + ['M117 FIRST', 'M117 SECOND']
        if sim.play(f) != 50 or st['stage'] != 'soak' or 'M117 FIRST' in sim.log or st['file_wait'] != 'looping':
            err('[soak wait] %s: the file did not wait: %s' % (how, st))
        if how == 'pause':
            sim.step('JKS_PAUSE')
            sim.require('still warming up', 'pause while soaking')
        if how == 'skip':
            sim.step('_JKS_SOAK_DONE')
        elif how == 'abort':
            sim.step('JKS_CANCEL_PRINT')
            if p['print_stats']['state'] != 'cancelled' or sim.sd_loops or st['file_wait'] or '_JKS_SOAK_TICK' in sim.timers:
                err('[soak wait] abort left things behind: %s' % st)
        else:
            for i in range(12):
                sim.play(f, 5)
                sim.fire('_JKS_SOAK_TICK')
        sim.play(f)
        want = 0 if how == 'abort' else 1
        if sim.log.count('M117 FIRST') != want or sim.log.count('M117 SECOND') != want or sim.sd_loops:
            err('[soak wait] %s: the file did not carry on once' % how)
        if how != 'abort' and (st['stage'] != 'printing' or st['holding'] or st['file_wait']):
            err('[soak wait] %s: %s' % (how, st))
        if paused(sim):
            err('[soak wait] %s: sent a pause or resume' % how)
    # no soak: straight through the wait lines
    p, sim, st = begin()
    f = [start % (0, ' WAIT=1')] + waits + ['M117 FIRST']
    if sim.play(f) != 4 or sim.saw('SDCARD_LOOP') or paused(sim) or st['stage'] != 'printing':
        err('[soak wait] no soak did not run straight through')
    # a start G-code without the wait lines: paused, like before
    p, sim, st = begin()
    f = [start % (2, ''), 'M117 FIRST']
    if sim.play(f) != 1 or p['print_stats']['state'] != 'paused':
        err('[soak wait] old start G-code was not paused')
    sim.step('_JKS_SOAK_DONE')
    sim.play(f)
    if sim.log.count('M117 FIRST') != 1 or sim.saw('SDCARD_LOOP'):
        err('[soak wait] old start G-code did not resume')
    # a JKS test file waits on its own lines, then still draws every step
    p, sim, st = begin()
    p['gcode_macro _JKS_SETTINGS']['bed_soak_min'] = 2
    f = ['_JKS_CAL_FIRST_LAYER GO=1 FILE=1'] + ['_JKS_CAL_RUN LINES=400'] * 400 + ['_JKS_CAL_FILE_END']
    c = p['gcode_macro _JKS_CAL']
    if sim.play(f) != 50 or st['stage'] != 'soak' or c['step'] != 0:
        err('[soak wait] test file did not wait: %s step %s' % (st['stage'], c['step']))
    sim.step('_JKS_SOAK_DONE')
    sim.play(f, 1000)
    if sim.sd_next != len(f) or c['step'] != c['steps'] or c['running'] or paused(sim):
        err('[soak wait] test file: line %s, step %s of %s' % (sim.sd_next, c['step'], c['steps']))
    # Lines that draw nothing must not pile up: 340 in a row kept Klipper busy for half a second
    # (Timer too close, Larry 16 Dec, Larry and Chris 17 Dec 2026). 25 is about 0.05 s.
    for cmd in ('_JKS_CAL_FIRST_LAYER', '_JKS_CAL_FIT', '_JKS_CAL_DIMS', '_JKS_CAL_Z_STRIP'):
        p, sim, st = begin()
        c = p['gcode_macro _JKS_CAL']
        p['gcode_macro _JKS_SETTINGS']['bed_soak_min'] = 0
        sim.step(cmd + ' GO=1 FILE=1')
        idle = worst = drew = 0
        for i in range(400):
            sim.log.clear()
            sim.step('_JKS_CAL_RUN LINES=400')
            g1 = sim.saw('G1 ')
            idle = 0 if g1 or sim.saw('G4 P1') else idle + 1
            drew = i if g1 else drew
            worst = max(worst, idle)
        print('  %s: %d steps, at most %d quiet lines in a row, last drawing line %d' % (cmd, c['steps'], worst, drew + 1))
        if not c['steps'] or c['step'] != c['steps'] or worst > 25 or drew < 399 - 400 // c['steps']:
            err('[soak wait] %s: step %s of %s, %d quiet lines in a row, last drawing line %d' % (cmd, c['step'], c['steps'], worst, drew + 1))
        sim.step('_JKS_CAL_FILE_END')
    # Mainsail's own Cancel never calls JKS: the watch notices and resets, without moving or heating
    for phase in ('starting', 'printing'):
        p, sim, st = begin()
        p['gcode_macro _JKS_STATE'].update(phase='idle', stage='')
        sim.timers.pop('_JKS_CANCEL_WATCH', None)
        sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4')
        if '_JKS_CANCEL_WATCH' not in sim.timers:
            err('[cancel watch] not armed for a print from a file')
        p['gcode_macro _JKS_STATE'].update(phase=phase, stage='mmu_load', holding=True)
        for state in ('printing', 'paused'):
            p['print_stats']['state'] = state
            sim.fire('_JKS_CANCEL_WATCH')
            if p['gcode_macro _JKS_STATE']['phase'] != phase or '_JKS_CANCEL_WATCH' not in sim.timers:
                err('[cancel watch] reset or stopped watching while %s' % state)
        p['print_stats']['state'] = 'cancelled'
        sim.out.clear(); sim.log.clear()
        sim.fire('_JKS_CANCEL_WATCH')
        js = p['gcode_macro _JKS_STATE']
        if js['phase'] != 'idle' or js['stage'] or js['holding']:
            err('[cancel watch] JKS still thinks it is printing after a Mainsail cancel: %s' % js)
        sim.require('stopped outside JKS', 'says it reset')
        for bad in ('G1 ', '_JKS_PARK', '_JKS_EXTRUDE', 'SET_HEATER_TEMPERATURE'):
            if any(l.strip().startswith(bad) for l in sim.log):
                err('[cancel watch] %s after a cancel' % bad)
        if '_JKS_SOAK_TICK' in sim.timers:
            err('[cancel watch] the soak timer was left on')
    # a test from the menu runs as a real print, through JKS_tests/JKS_menu_test.gcode
    menu = [r.split(';', 1)[0].strip() for r in open(os.path.join(ROOT, 'test_files', 'JKS_menu_test.gcode'), encoding='utf-8')]
    menu = [r for r in menu if r]
    go = '_JKS_CAL_FIT GO=1 START=0.05 STEP=0.05'

    def menu_begin():
        p, sim, st = begin('standby')
        p['gcode_macro _JKS_SETTINGS']['bed_soak_min'] = 0
        p['configfile']['settings']['virtual_sdcard'] = {'path': '~/printer_data/gcodes'}
        sim.out.clear(); sim.log.clear()
        sim.step(go)
        return p, sim, st, p['gcode_macro _JKS_CAL']
    p, sim, st, c = menu_begin()
    sim.require('SDCARD_PRINT_FILE FILENAME=JKS_tests/JKS_menu_test.gcode', 'the menu starts the file')
    if sim.saw('_JKS_PRINT_START ') or c['running']:
        err('[menu test] it started without the file too')
    p['print_stats']['state'] = 'printing'
    if sim.play(menu, 1000) != len(menu) or c['vals'] != [0.05, 0.1, 0.15, 0.2, 0.25] or c['step'] != 60 or c['running'] or c['menu']:
        err('[menu test] the file did not draw the picked test: %s step %s menu %s' % (c['vals'], c['step'], c['menu']))
    sim.require('Pick the smallest gap', 'the file test asks for the result')
    if any('_JKS_CAL_TICK DURATION=0.1' in l for l in sim.log) or '_JKS_CAL_MENU_WATCH' in sim.timers:
        err('[menu test] a background timer was left on')
    sim.log.clear(); sim.out.clear()
    sim.step(go)
    if sim.saw('SDCARD_PRINT_FILE') or not sim.saw('Already printing'):
        err('[menu test] started a test on top of a print')
    # the file is missing: the watch starts it the old way, once
    p, sim, st, c = menu_begin()
    sim.fire('_JKS_CAL_MENU_WATCH')
    sim.require('JKS_menu_test.gcode isn', 'says the file is missing')
    if not sim.saw('_JKS_PRINT_START ') or c['file'] or c['menu']:
        err('[menu test] no fallback without the file')
    sim.log.clear(); sim.out.clear()
    c.update(running=True, file=False)
    sim.step(go)
    if sim.saw('SDCARD_PRINT_FILE'):
        err('[menu test] started a second test on top of a running one')
    c.update(running=False)
    # printed by hand: draws nothing
    p, sim, st = begin()
    p['gcode_macro _JKS_CAL'].update(menu={}, running=False, file=False)
    sim.log.clear(); sim.out.clear()
    sim.play(menu, 1000)
    sim.require('this file is only for the menu', 'the file by hand explains itself')
    if sim.saw('_JKS_PRINT_START ') or sim.saw('G1 '):
        err('[menu test] the file by hand printed something')
    # a test without [virtual_sdcard] has no file: nothing to pause
    p, sim, st = begin('standby')
    p['gcode_macro _JKS_SETTINGS']['bed_soak_min'] = 2
    sim.step('_JKS_CAL_FIRST_LAYER GO=1')
    if st['stage'] != 'soak' or not st['holding'] or st['file_wait']:
        err('[soak wait] menu test did not soak: %s' % st)
    sim.step('_JKS_SOAK_DONE')
    if paused(sim) or sim.saw('SDCARD_LOOP') or c['running']:
        err('[soak wait] menu test was paused or did not finish')
    p['gcode_macro _JKS_SETTINGS']['bed_soak_min'] = 0


def scenario_size(macros, delayed):
    """Find my printer size: needs Engine, motors off, the right motors for Z, the result, two yes presses."""
    s = {'printer': {'kinematics': 'cartesian', 'max_velocity': 300.0, 'max_accel': 3000.0},
         'stepper_x': {'position_min': -5.0, 'position_max': 245.0, 'position_endstop': -5.0},
         'stepper_y': {'position_min': 0.0, 'position_max': 388.0, 'position_endstop': 388.0},
         'stepper_z': {'position_min': -5.0, 'position_max': 270.0}, 'stepper_z1': {},
         'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'pause_resume': {}}
    p = printer_base(s)
    p['print_stats']['state'] = 'standby'
    sim = Sim(macros, delayed, p, 'Size')
    sim.step('_JKS_DETECT')
    sim.step('JKS_FIND_SIZE')
    sim.require('needs JKS Engine', 'no Engine')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.8 FEATURES=measure,cfg_write')
    sim.step('JKS_FIND_SIZE')
    sim.require('X - printer.cfg says -5 to 245', 'axis list')
    sim.step('_JKS_SIZE_AXIS AXIS=z')
    sim.require('Raise the gantry by hand all the way to the top', 'Z homes at min: push to the other end')
    sim.log.clear()
    sim.step('_JKS_SIZE_AXIS AXIS=z STEP=2')
    if not sim.saw('G28 X Y') or not sim.saw('SET_STEPPER_ENABLE STEPPER=stepper_z ENABLE=0') or not sim.saw('SET_STEPPER_ENABLE STEPPER=stepper_z1 ENABLE=0') or sim.saw('M84'):
        err('[Size] Z: %s' % sim.log)
    sim.step('_JKS_SIZE_GO AXIS=z')
    sim.require("REMOTE jks_engine {'action': 'measure_axis', 'args': {'axis': 'z', 'point': 'far'}}", 'Engine measures')
    sim.step('_JKS_SIZE_DONE AXIS=x TRAVEL=267.0 OPT=position_max VAL=260 OLD=245 FAR="262.0"')
    sim.require('More room than printer.cfg allows', 'more room')
    sim.require('_JKS_CFG_CHANGE SECTION=stepper_x OPT=position_max VAL=260', 'offers printer.cfg')
    sim.out.clear()
    sim.log.clear()
    sim.step('_JKS_SIZE_DONE AXIS=x TRAVEL=248.0 OPT=position_max VAL=245 OLD=245 FAR="245.4"')
    if sim.saw('_JKS_CFG_CHANGE'):
        err('[Size] offered a change that is not one')
    sim.log.clear()
    sim.step('_JKS_CFG_CHANGE SECTION=stepper_x OPT=position_max VAL=260')
    sim.require('position_max 245.0 becomes 260', 'first yes')
    sim.step('_JKS_CFG_CHANGE SECTION=stepper_x OPT=position_max VAL=260 STEP=2')
    if sim.saw('REMOTE'):
        err('[Size] printer.cfg asked for before the second yes')
    sim.step('_JKS_CFG_CHANGE SECTION=stepper_x OPT=position_max VAL=260 STEP=3')
    sim.require("REMOTE jks_engine {'action': 'cfg_set', 'args': {'section': 'stepper_x', 'opt': 'position_max', 'val': '260'}}", 'Engine changes it')
    # X and Y: three spots, one axis at a time (Chris: homes X at -16, Happy Hare cutter presses in to X 385)
    s2 = {'printer': {'kinematics': 'corexy', 'max_velocity': 600.0, 'max_accel': 25000.0},
          'stepper_x': {'position_min': -16.0, 'position_max': 393.0, 'position_endstop': -16.0},
          'stepper_y': {'position_min': 0.0, 'position_max': 388.0, 'position_endstop': 388.0},
          'stepper_z': {'position_min': -10.0, 'position_max': 380.0},
          'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'pause_resume': {}}
    p = printer_base(s2)
    p['print_stats']['state'] = 'standby'
    p['gcode_macro _MMU_CUT_TIP_VARS'] = {'pin_loc_compressed_xy': [385, 326], 'cutting_axis': 'x'}
    sim = Sim(macros, delayed, p, 'Size Chris')
    sim.step('_JKS_DETECT')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.5.1 FEATURES=measure,cfg_write')
    sim.log.clear()
    sim.step('JKS_FIND_SIZE AXIS=X')
    sim.require('1. Bed left edge: not measured', 'AXIS=X goes straight to X')
    sim.require('3. Hard end, right', 'X homes at min: hard end on the right')
    sim.log.clear()
    sim.step('_JKS_SIZE_POINT AXIS=x POINT=bed_lo')
    if not sim.saw('G28') or not sim.saw('M84') or not sim.saw('G1 Y'):
        err('[Size Chris] bed edge step: %s' % sim.log)
    sim.require('right over the left edge of the bed', 'edge words')
    # with force_move only X and Y go loose. The state after each command is set by hand here, check_klipper.py does it for real
    p['configfile']['settings']['force_move'] = {'enable_force_move': True}
    p['toolhead']['homed_axes'] = 'xz'
    sim.log.clear()
    sim.step('_JKS_SIZE_POINT AXIS=x POINT=bed_hi')
    if not sim.saw('G1 Z5 F300'):
        err('[Size Chris] the nozzle stays too high to see the edge')
    if not sim.saw('G28 X Y') or not sim.saw('SET_KINEMATIC_POSITION SET_HOMED= CLEAR_HOMED=XY'):
        err('[Size Chris] homes only what is loose, and forgets it: %s' % sim.log)
    p['toolhead']['homed_axes'] = 'z'
    sim.log.clear()
    sim.out.clear()
    sim.step('_JKS_SIZE_LOOSE AXIS=x POINT=bed_hi')
    if not all(sim.saw('SET_STEPPER_ENABLE STEPPER=stepper_%s ENABLE=0' % a) for a in 'xy') or sim.saw('STEPPER=stepper_z') or sim.saw('M84'):
        err('[Size Chris] Z does not stay on: %s' % sim.log)
    sim.require('X and Y are loose, Z stays on', 'says Z holds')
    p['toolhead']['position'] = {'x': 188.0, 'y': 194.0, 'z': 5.0, 'e': 0.0}
    sim.log.clear()
    sim.step('_JKS_SIZE_GO AXIS=x POINT=bed_hi')
    if not sim.saw('G1 Z10 F600'):
        err('[Size Chris] homes right above the bed')
    # a bed on more than one Z motor is never let go for X and Y. For Z it goes down on its stops, a hanging gantry never
    p['configfile']['settings']['z_tilt'] = {}
    p['toolhead']['homed_axes'] = 'xyz'
    sim.log.clear()
    sim.step('_JKS_SIZE_LOOSE AXIS=x POINT=bed_hi')
    p['configfile']['settings']['quad_gantry_level'] = {}
    sim.step('_JKS_SIZE_AXIS AXIS=z')
    sim.step('_JKS_SIZE_AXIS AXIS=z STEP=2')
    if sim.saw('M84') or sim.saw('SET_STEPPER_ENABLE'):
        err('[Size Chris] a bed on more than one Z motor was let go: %s' % sim.log)
    sim.require('Nothing was switched off', 'says what it needs')
    sim.require('measure the height with a ruler', 'Z by hand')
    del p['configfile']['settings']['quad_gantry_level']
    sim.step('_JKS_SIZE_AXIS AXIS=z')
    sim.require('Lower the bed by hand all the way down, gently, until it rests on its stop at every Z motor', 'the bed goes down')
    sim.log.clear()
    sim.step('_JKS_SIZE_AXIS AXIS=z STEP=2')
    if sim.saw('M84') or not sim.saw('SET_STEPPER_ENABLE STEPPER=stepper_z ENABLE=0') or sim.saw('SET_STEPPER_ENABLE STEPPER=stepper_x'):
        err('[Size Chris] Z on its stops: %s' % sim.log)
    sim.step('_JKS_SIZE_DONE AXIS=z TRAVEL=382.0 OPT=position_max VAL=380 OLD=380 FAR="382.0"')
    sim.require('Z_TILT_ADJUST, then G28 Z', 'level it again')
    del p['configfile']['settings']['z_tilt'], p['configfile']['settings']['force_move']
    sim.step('_JKS_SIZE_GO AXIS=x POINT=bed_lo')
    sim.require("REMOTE jks_engine {'action': 'measure_axis', 'args': {'axis': 'x', 'point': 'bed_lo'}}", 'Engine measures the edge')
    sim.step('_JKS_SIZE_MARK AXIS=x POINT=bed_lo POS=-0.3')
    sim.require('0 is where it should be', 'edge at 0')
    sim.step('_JKS_SIZE_MARK AXIS=x POINT=bed_hi POS=350.2')
    sim.require('Bed size in X: 350.5 mm', 'bed size')
    sim.out.clear()
    sim.step('_JKS_SIZE_MARK AXIS=x POINT=far POS=387.1')
    sim.require('position_max should be 385.0', '2 mm clear, cutter still fits')
    sim.require('_JKS_CFG_CHANGE SECTION=stepper_x SET=position_max:385.0', 'offers the change')
    sim.require('less room than printer.cfg says', 'warns')
    sim.out.clear()
    sim.step('_JKS_SIZE_MARK AXIS=x POINT=far POS=386.0')
    sim.require('position_max should be 385.0 (not less: the Happy Hare cutter presses in to 385.0, which leaves 1.0 mm', 'cutter kept')
    sim.out.clear()
    sim.step('_JKS_SIZE_MARK AXIS=x POINT=far POS=383.0')
    sim.require('Careful: the Happy Hare cutter presses in to 385.0, past the hard end', 'cutter past the end')
    # the bed edge is off: everything shifts
    sim.out.clear()
    sim.step('_JKS_SIZE_MARK AXIS=x POINT=bed_lo POS=5.0')
    sim.step('_JKS_SIZE_MARK AXIS=x POINT=far POS=395.0')
    sim.require('reads 5.0, not 0', 'shift explained')
    sim.require('SET=position_endstop:-21.0,position_max:388.0,position_min:-21.0', 'shift offered: %s' % [o for o in sim.out if 'SET=' in o])
    sim.log.clear()
    sim.step('_JKS_CFG_CHANGE SECTION=stepper_x SET=position_endstop:-21.0,position_max:388.0,position_min:-21.0')
    sim.require('these become position_endstop: -21.0, position_max: 388.0', 'first yes lists them')
    sim.step('_JKS_CFG_CHANGE SECTION=stepper_x SET=position_endstop:-21.0,position_max:388.0,position_min:-21.0 STEP=3')
    sim.require("'set': 'position_endstop:-21.0,position_max:388.0,position_min:-21.0'", 'Engine gets them all')
    # Y homes at max: hard end at the front, position_min
    sim.out.clear()
    sim.step('_JKS_SIZE_MARK AXIS=y POINT=far POS=-3.4')
    sim.require('3. Hard end, front: -3.4', 'Y hard end at the front')
    sim.require('position_min should be -1.0', 'Y min with 2 mm clear')
    # Chris for real, 29 Dec 2026. Y homes at the back, and the nozzle stops 0.2 mm before the front edge of the bed: the same spot
    size = p['gcode_macro _JKS_SIZE']
    def put(ax, **m):
        size['marks'] = {ax: m}
        sim.out.clear()
        sim.step('_JKS_SIZE_TABLE AXIS=' + ax)
    put('y', bed_lo=-9.4, home=388.0)
    if any('_JKS_CFG_CHANGE' in o for o in sim.out):
        err('[Size Chris] offers a change after one reading')
    put('y', bed_lo=-9.4, bed_hi=361.6, far=-9.2, home=388.0)
    sim.require('homes at the back, so its hard end is at the front', 'which way it homes')
    sim.require('only 0.2 mm apart', 'the same spot')
    sim.require('SET=position_endstop:397.4,position_max:397.4,position_min:0.0', 'Y min is 0: %s' % [o for o in sim.out if 'SET=' in o])
    sim.require('No, they really are 0.2 mm apart', 'asks')
    sim.out.clear()
    sim.step('_JKS_SIZE_TABLE AXIS=y SAME=0')
    sim.require('position_min:0.2', 'not the same: the real hard end')
    # 2 mm clear never takes any of the bed; a nozzle that stops 6 mm before it is not told to go to 0
    for far, low in ((-1.0, '0.0'), (-5.0, '-3.0'), (6.0, '6.0')):
        put('y', bed_lo=0.0, bed_hi=371.0, far=far, home=388.0)
        sim.require('position_min should be %s ' % low, 'hard end %s' % far)
    put('x', bed_lo=-2.2, bed_hi=374.6, far=391.4, home=-16.0)
    sim.require('homes at the left, so its hard end is at the right', 'X')
    sim.require('SET=position_endstop:-13.8,position_max:391.0,position_min:-13.8', 'X as it was offered')
    for far, top in ((377.0, '376.8'), (378.0, '376.8'), (370.0, '370.0')):
        p['gcode_macro _MMU_CUT_TIP_VARS']['pin_loc_compressed_xy'] = [300, 326]
        put('x', bed_lo=0.0, bed_hi=376.8, far=far, home=-16.0)
        sim.require('position_max should be %s' % top, 'X hard end %s' % far)
    # Chris's cutter arm touches at 368, 9 mm before the bed ends; on the other side it is the start of the bed that counts
    vars_ = p['gcode_macro _MMU_CUT_TIP_VARS']
    for touch, press, words in ((368, 386, 'bed end at X 366,'), (6, -8, 'everything below X 8 '), (378, 387, None), (-2, -9, None)):
        vars_.update(pin_loc_xy=[touch, 326], pin_loc_compressed_xy=[press, 326])
        put('x', bed_lo=0.0, bed_hi=376.8, far=393.6, home=-16.0)
        if words:
            sim.require(words, 'cutter over the bed')
        elif any('cutter arm starts' in o for o in sim.out):
            err('[Size Chris] warns about a cutter beside the bed')
    vars_.update(pin_loc_xy=[368, 326], pin_loc_compressed_xy=[386, 326])
    put('x', bed_lo=-2.2, bed_hi=374.6, far=391.4, home=-16.0)
    sim.require('press at X 370.2, before the bed ends at 376.8', 'the pin moves along')
    # his cutter is only pressed at the very end of X (393 of 393.6): 2 mm clear there is a cutter that does not cut
    sim.require('keeps nothing clear here', 'the cutter gets all the room')
    sim.require('SET=position_endstop:-13.8,position_max:393.6,', 'no buffer at the cutter: %s' % [o for o in sim.out if 'SET=' in o])
    # a cutter on the other side of X leaves this end alone, and gets its own end when X homes at max
    vars_.update(pin_loc_xy=[2, 326], pin_loc_compressed_xy=[-9, 326])
    put('x', bed_lo=0.0, bed_hi=376.8, far=393.6, home=-16.0)
    sim.require('position_max should be 391.0', 'cutter at the other end')
    vars_.update(pin_loc_xy=[326, 5], pin_loc_compressed_xy=[326, -9], cutting_axis='y')
    put('y', bed_lo=0.0, bed_hi=371.0, far=-9.3, home=388.0)
    sim.require('position_min should be -9.3', 'cutter at the hard end of Y')
    vars_.update(pin_loc_xy=[368, 326], pin_loc_compressed_xy=[386, 326], cutting_axis='x')
    # after the change the old readings move along, and they come back after a restart
    p['configfile']['settings']['stepper_x'].update(position_endstop=-13.8, position_min=-13.8, position_max=393.6)
    size['marks'] = {}
    p['save_variables']['variables']['jks_size'] = {'x': {'bed_lo': -2.2, 'bed_hi': 374.6, 'far': 391.4, 'home': -16.0}}
    sim.out.clear()
    sim.step('_JKS_SIZE_TABLE AXIS=x')
    sim.require('1. Bed left edge: 0.0', 'moved along')
    if any('_JKS_CFG_CHANGE' in o for o in sim.out):
        err('[Size Chris] asks for the same change again: %s' % [o for o in sim.out if 'SET=' in o])
    sim.log.clear()
    sim.step('_JKS_SIZE_MARK AXIS=x POINT=far POS=393.5')
    if not sim.saw('SAVE_VARIABLE VARIABLE=jks_size') or not sim.saw("'bed_hi': 376.8"):
        err('[Size Chris] a reading is not kept: %s' % sim.log)
    # the restart: a hanging bed sinks, and an unsaved calibration is lost
    p['configfile']['settings']['z_tilt'] = {}
    p['configfile']['save_config_pending'] = True
    sim.out.clear()
    sim.step('_JKS_CFG_CHANGE SECTION=stepper_y SET=position_min:0.0')
    sim.require('can sink crooked', 'warns about the bed')
    sim.require('the restart loses it', 'warns about unsaved results')
    del p['configfile']['settings']['z_tilt'], p['configfile']['save_config_pending']
    sim.step('_JKS_SIZE_POINT AXIS=z POINT=far')
    sim.require('usage _JKS_SIZE_POINT', 'Z is not a three-spot axis')


def scenario_cal_order(macros, delayed):
    """Calibrate lists every step in number order; steps that don't apply stay in place, marked, with a reason."""
    s = {'printer': {'kinematics': 'cartesian', 'max_velocity': 300.0, 'max_accel': 3000.0},
         'stepper_x': {'position_min': 0.0, 'position_max': 235.0}, 'stepper_y': {'position_min': 0.0, 'position_max': 235.0},
         'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'pause_resume': {}, 'bltouch': {}}
    p = printer_base(s)
    p['print_stats']['state'] = 'standby'
    sim = Sim(macros, delayed, p, 'Cal order')
    sim.step('_JKS_DETECT')
    sim.out.clear()
    sim.step('_JKS_CAL_MENU GROUP=printer')
    sim.out = [o for o in sim.out if 'More printer checks' not in o]      # 17 comes after 16
    sim.step('_JKS_CAL_MENU GROUP=filament')
    labels = [o.split('prompt_button ', 1)[1].split('|')[0] for o in sim.out if 'prompt_button ' in o and o.split('prompt_button ', 1)[1][:1].isdigit()]
    nums = [int(l.split('.')[0]) for l in labels]
    if nums != sorted(nums) or nums[:15] != list(range(1, 16)):
        err('[Cal order] numbers out of order or missing: %s' % nums)
    sim.require('6. Axis twist (not set up)|_JKS_CAL_SKIPPED STEP=twist', 'twist kept in place')
    sim.require('9. Skew (not set up)|_JKS_CAL_SKIPPED STEP=skew', 'skew kept in place')
    sim.step('_JKS_CAL_SKIPPED STEP=skew')
    sim.require('[skew_correction]', 'says what to add')


def scenario_shaper(macros, delayed):
    """Input shaper through Engine: explained result, Save, old path without the feature, watchdog."""
    def run(name):
        s = {'printer': {'kinematics': 'corexy', 'max_velocity': 600.0, 'max_accel': 25000.0},
             'stepper_x': {'position_min': 0.0, 'position_max': 350.0}, 'stepper_y': {'position_min': 0.0, 'position_max': 350.0},
             'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'pause_resume': {}, 'adxl345': {}, 'resonance_tester': {}}
        p = printer_base(s)
        p['print_stats']['state'] = 'standby'
        sim = Sim(macros, delayed, p, 'Shaper ' + name)
        sim.step('_JKS_DETECT')
        return sim, p
    sim, p = run('old engine')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.9 FEATURES=belts')
    sim.step('_JKS_SHAPER')
    sim.require('SHAPER_CALIBRATE', 'old Engine: Klipper runs it on its own')
    if sim.saw('REMOTE'):
        err('[Shaper] asked an Engine without the feature')
    sim, p = run('engine')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.5.0 FEATURES=belts,shaper')
    sim.log.clear()
    sim.step('_JKS_SHAPER')
    sim.require('G28', 'homes first')
    sim.require("REMOTE jks_engine {'action': 'shaper', 'args': {}}", 'Engine asked')
    if sim.saw('SHAPER_CALIBRATE'):
        err('[Shaper] Macro also ran SHAPER_CALIBRATE')
    sim.log.clear()
    sim.step('_JKS_SHAPER')
    if sim.saw('REMOTE'):
        err('[Shaper] second run while one runs')
    sim.step('_JKS_SHAPER_DONE TITLE="Input shaper results" MSG="X rings at about 52 Hz. | Y rings at about 40 Hz." X="mzv:52.6" Y="ei:40.2" ACCEL=8500')
    sim.require('X rings at about 52 Hz.', 'first part shown')
    sim.require('Y rings at about 40 Hz.', 'second part shown')
    sim.require('Save and restart|_JKS_CAL_SAVE_CONFIG NAME=shaper', 'save offered')
    if p['save_variables']['variables'].get('jks_shaper_auto') != {'x': 'mzv:52.6', 'y': 'ei:40.2', 'accel': 8500} or p['gcode_macro _JKS_SHAPER']['running']:
        err('[Shaper] result: %s' % p['save_variables']['variables'].get('jks_shaper_auto'))
    # max_accel 25000 against the shaper's 8500: offered, asked twice, and Keep is remembered
    sim.require('Save first.', 'says to save before lowering max_accel')
    sim.log.clear(); sim.out.clear()
    sim.step('JKS_CALIBRATE')
    sim.require("max_accel 25000 is above what the shaper allows (8500)|_JKS_SHAPER_CAP", 'the menu offers the cap')
    sim.step('_JKS_SHAPER_CAP')
    sim.require('_JKS_CFG_CHANGE SECTION=printer OPT=max_accel VAL=8500', 'goes through the printer.cfg change')
    if sim.saw('REMOTE'):
        err('[Shaper] changed printer.cfg without asking')
    sim.step('_JKS_SHAPER_CAP KEEP=1')
    sim.log.clear(); sim.out.clear()
    sim.step('JKS_CALIBRATE')
    if sim.saw('_JKS_SHAPER_CAP'):
        err('[Shaper] asked again after Keep')
    sim.log.clear()
    sim.out.clear()
    sim.step('_JKS_SHAPER_DONE TITLE="Input shaper ended" MSG="Klipper stopped the test."')
    if sim.saw('_JKS_CAL_SAVE_CONFIG'):
        err('[Shaper] offered Save with no result')
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.step('_JKS_SHAPER')
    if sim.saw('REMOTE') or sim.saw('G28'):
        err('[Shaper] ran during a print')
    p['print_stats']['state'] = 'standby'
    sim.step('_JKS_SHAPER')
    sim.fire('_JKS_SHAPER_WATCH')
    sim.require('No answer from JKS Engine', 'watchdog')
    if p['gcode_macro _JKS_SHAPER']['running']:
        err('[Shaper] watchdog left it running')
    # a bed slinger with one sensor: X, wait for the sensor to be moved, then Y. Never homes with the sensor on the bed
    def slinger(name, features, **tester):
        sim, p = run(name)
        p['configfile']['settings']['printer']['kinematics'] = 'cartesian'
        p['configfile']['settings']['resonance_tester'] = tester or {'accel_chip': 'adxl345'}
        sim.step('_JKS_ENGINE_HELLO VERSION=0.6.15 FEATURES=' + features)
        sim.log.clear(); sim.out.clear()
        return sim, p
    sv = lambda p: p['save_variables']['variables']
    sim, p = slinger('one sensor', 'shaper,shaper_axis')
    sim.step('_JKS_CAL_DO ACTION=shaper')
    sim.require('On the head: measure X|_JKS_SHAPER AXIS=X', 'asks where the sensor is')
    if sim.saw('REMOTE') or sim.saw('G28') or sim.saw('SHAPER_CALIBRATE'):
        err('[Shaper] moved before the question was answered')
    sim.step('_JKS_SHAPER AXIS=X')
    sim.require("REMOTE jks_engine {'action': 'shaper', 'args': {'axis': 'X'}}", 'only X')
    p['toolhead']['homed_axes'] = 'xyz'
    sim.log.clear(); sim.out.clear()
    sim.step('_JKS_SHAPER_DONE TITLE="Input shaper results" MSG="X rings at about 52 Hz." X="mzv:52.6" ACCEL=8500')
    sim.require('X rings at about 52 Hz.', 'the X result is shown')
    sim.require('It is on the bed: measure Y|_JKS_SHAPER AXIS=Y', 'waits for the sensor')
    if sim.saw('REMOTE') or sim.saw('G28') or sim.saw('SHAPER_CALIBRATE') or not sim.saw('G1 Z'):
        err('[Shaper] did not wait between X and Y, or made no room')
    p['toolhead']['homed_axes'] = ''
    sim.log.clear(); sim.out.clear()
    sim.step('_JKS_SHAPER AXIS=Y')
    sim.require('The bed is empty: home|_JKS_SHAPER_BED HOME=1', 'motors off: sensor off the bed first')
    if sim.saw('REMOTE') or sim.saw('G28'):
        err('[Shaper] homed with the sensor on the bed')
    sim.step('_JKS_SHAPER_BED HOME=1')
    sim.require('G28', 'homes when told the bed is empty')
    sim.require('It is on the bed: measure Y|_JKS_SHAPER AXIS=Y', 'and waits again')
    p['toolhead']['homed_axes'] = 'xyz'
    sim.log.clear(); sim.out.clear()
    sim.step('_JKS_SHAPER AXIS=Y')
    sim.require("REMOTE jks_engine {'action': 'shaper', 'args': {'axis': 'Y'}}", 'only Y')
    if sim.saw('G28'):
        err('[Shaper] homed before Y')
    sim.step('_JKS_SHAPER_DONE TITLE="Input shaper results" MSG="Y rings at about 40 Hz." Y="ei:40.2" ACCEL=3000')
    sim.require('Save and restart|_JKS_CAL_SAVE_CONFIG NAME=shaper', 'one save for both')
    if sv(p).get('jks_shaper_auto') != {'x': 'mzv:52.6', 'y': 'ei:40.2', 'accel': 3000, 'ax': 8500, 'ay': 3000}:
        err('[Shaper] X and Y together: %s' % sv(p).get('jks_shaper_auto'))
    sim.step('_JKS_SHAPER_DONE TITLE="Input shaper results" MSG="Y rings at about 50 Hz." Y="mzv:50.0" ACCEL=9000')
    if sv(p)['jks_shaper_auto']['accel'] != 8500:
        err('[Shaper] Y again: the lowest limit does not count: %s' % sv(p)['jks_shaper_auto'])
    for features in ('shaper', 'belts'):
        sim, p = slinger('one sensor, older Engine ' + features, features)
        sim.step('_JKS_SHAPER AXIS=X')
        sim.require('SHAPER_CALIBRATE AXIS=X', 'Klipper measures X')
        sim.require('measure Y|_JKS_SHAPER AXIS=Y' if p['toolhead']['homed_axes'] == 'xyz' else 'Input shaper: home first', 'then it waits')
        if sim.saw('REMOTE'):
            err('[Shaper] an older Engine would measure both')
    sim, p = slinger('bed that only goes up and down', 'shaper,shaper_axis')
    sim.step('_JKS_SHAPER')
    sim.require('_JKS_SHAPER AXIS=XY STILL=1', 'a way to say that the bed stays put')
    sim.step('_JKS_SHAPER AXIS=XY STILL=1')
    sim.step('_JKS_SHAPER_DONE TITLE="Input shaper results" MSG="Both." X="mzv:52.6" Y="ei:40.2" ACCEL=3000')
    sim.require('My bed does move front to back|_JKS_SHAPER ASK=1', 'a way back')
    sim.log.clear(); sim.out.clear()
    sim.step('_JKS_SHAPER')
    sim.require("REMOTE jks_engine {'action': 'shaper', 'args': {}}", 'asked only once')
    sim.step('_JKS_SHAPER_DONE TITLE="Input shaper results" MSG="Both." X="mzv:52.6" Y="ei:40.2" ACCEL=3000')
    sim.log.clear(); sim.out.clear()
    sim.step('_JKS_SHAPER ASK=1')
    sim.require('On the head: measure X', 'asks again when told to')
    sim, p = slinger('two sensors', 'shaper,shaper_axis', accel_chip_x='adxl345 head', accel_chip_y='adxl345 bed')
    sim.step('_JKS_SHAPER')
    sim.require("REMOTE jks_engine {'action': 'shaper', 'args': {}}", 'two sensors: straight through')


def scenario_belts(macros, delayed):
    """Belts and motor sync on every kind of printer: only the checks that fit, a plain note for the rest."""
    def run(name, extra, kin='corexy'):
        s = {'printer': {'kinematics': kin, 'max_velocity': 600.0, 'max_accel': 25000.0},
             'stepper_x': {'position_min': 0.0, 'position_max': 350.0}, 'stepper_y': {'position_min': 0.0, 'position_max': 350.0},
             'extruder': {'nozzle_diameter': 0.4}, 'save_variables': {}, 'pause_resume': {}}
        s.update(extra)
        p = printer_base(s)
        p['print_stats']['state'] = 'standby'
        sim = Sim(macros, delayed, p, 'Belts ' + name)
        sim.step('_JKS_DETECT')
        return sim, p
    # Chris: CoreXY, accelerometer, AWD with motors_sync
    sim, p = run('Chris', {'adxl345': {}, 'resonance_tester': {}, 'stepper_x1': {}, 'stepper_y1': {}, 'motors_sync': {}})
    sim.step('_JKS_BELTS')
    sim.require('need JKS Engine 0.4.9', 'no Engine')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.9 FEATURES=speed_test,cfg_write,belts')
    sim.step('_JKS_CAL_SPEED')
    sim.require('Belts and motor sync (do first)', 'speed menu offers it first')
    sim.step('_JKS_CAL_MORE_MACHINE')
    sim.require('Belts and motor sync', 'more printer checks lists it')
    sim.step('_JKS_BELTS')
    sim.require('Compare the two belts|_JKS_BELTS_START ACTION=belt_compare', 'belt button')
    sim.require('Sync the motor pairs|_JKS_BELTS_START ACTION=motor_sync', 'sync button')
    sim.log.clear()
    sim.step('_JKS_BELTS_START ACTION=belt_compare')
    sim.require('G28', 'homes first')
    sim.require("REMOTE jks_engine {'action': 'belt_compare', 'args': {}}", 'Engine asked')
    sim.require('STILL RUNNING', 'running popup')
    sim.log.clear()
    sim.step('_JKS_BELTS_START ACTION=motor_sync')
    if sim.saw('REMOTE'):
        err('[Belts] a second check started while one runs')
    sim.step('_JKS_BELTS_DONE TITLE="Belts do not match" MSG="Belt A is tighter." A=90.0 B=80.0')
    if p['save_variables']['variables'].get('jks_belts') != {'a': 90.0, 'b': 80.0} or p['gcode_macro _JKS_BELTS']['running']:
        err('[Belts] result: %s' % p['save_variables']['variables'].get('jks_belts'))
    sim.require('On to the speed test', 'leads to the speed test')
    p['toolhead']['homed_axes'] = 'xyz'
    sim.log.clear()
    sim.step('_JKS_BELTS_START ACTION=motor_sync')
    if sim.saw('G28'):
        err('[Belts] homed again when already homed')
    sim.require("REMOTE jks_engine {'action': 'motor_sync', 'args': {}}", 'sync asked')
    sim.step('_JKS_BELTS_DONE TITLE="Motor sync" MSG="X pair was already in step."')
    sim.step('_JKS_BELTS')
    sim.require('Last time: belt A 90.0 Hz, belt B 80.0 Hz', 'last result shown')
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.step('_JKS_BELTS_START ACTION=belt_compare')
    if sim.saw('REMOTE') or sim.saw('G28'):
        err('[Belts] ran during a print')
    # CoreXY, no accelerometer, AWD without motors_sync
    sim, p = run('no accel', {'stepper_x1': {}})
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.9 FEATURES=belts')
    sim.step('_JKS_BELTS')
    sim.require('needs an accelerometer', 'no accelerometer explained')
    sim.require('it needs an accelerometer, which this printer.cfg', 'AWD without accelerometer explained')
    if sim.saw('_JKS_BELTS_START'):
        err('[Belts] offered a check this printer cannot do')
    # AWD with an accelerometer but no motors_sync: offer to install it, two yes presses
    sim, p = run('install', {'adxl345': {}, 'resonance_tester': {}, 'stepper_x1': {}, 'stepper_y1': {}})
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.9 FEATURES=belts,plugins')
    sim.step('_JKS_BELTS')
    sim.require('Install motors_sync|_JKS_PLUGIN_INSTALL NAME=motors_sync', 'install offered')
    sim.log.clear()
    sim.step('_JKS_PLUGIN_INSTALL NAME=motors_sync')
    sim.require('MRX8024/motors-sync', 'says where it comes from')
    sim.require('moonraker.conf', 'says moonraker.conf changes')
    sim.step('_JKS_PLUGIN_INSTALL NAME=motors_sync STEP=2')
    if sim.saw('REMOTE'):
        err('[Belts] installed before the second yes')
    sim.step('_JKS_PLUGIN_INSTALL NAME=motors_sync STEP=3')
    sim.require("REMOTE jks_engine {'action': 'install_plugin', 'args': {'name': 'motors_sync'}}", 'Engine installs after two yes presses')
    sim.step('_JKS_PLUGIN_DONE TITLE="motors_sync installed" MSG="done"')
    sim.require('motors_sync installed', 'result shown')
    p['print_stats']['state'] = 'printing'
    sim.log.clear()
    sim.step('_JKS_PLUGIN_INSTALL NAME=motors_sync STEP=3')
    if sim.saw('REMOTE'):
        err('[Belts] installed during a print')
    sim.step('_JKS_PLUGIN_INSTALL NAME=nonsense')
    sim.require('usage _JKS_PLUGIN_INSTALL', 'unknown plugin refused')
    # Engine without the installer: no button
    sim, p = run('old engine', {'adxl345': {}, 'resonance_tester': {}, 'stepper_x1': {}})
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.9 FEATURES=belts')
    sim.step('_JKS_BELTS')
    if sim.saw('_JKS_PLUGIN_INSTALL'):
        err('[Belts] install offered without Engine support')
    # already installed
    sim, p = run('installed', {'adxl345': {}, 'resonance_tester': {}, 'stepper_x1': {}, 'motors_sync': {}})
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.9 FEATURES=belts,plugins')
    sim.step('_JKS_PLUGIN_INSTALL NAME=motors_sync STEP=3')
    sim.require('already installed', 'already there')
    if sim.saw('REMOTE'):
        err('[Belts] installed twice')
    # bed slinger, one motor each: nothing to run, both explained
    sim, p = run('cartesian', {'adxl345': {}, 'resonance_tester': {}}, kin='cartesian')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.9 FEATURES=belts')
    sim.step('_JKS_BELTS')
    sim.require('Belt compare is for CoreXY printers', 'cartesian explained')
    if sim.saw('_JKS_BELTS_START') or sim.saw('motors_sync'):
        err('[Belts] cartesian: %s' % sim.log)
    sim.step('_JKS_BELTS_START ACTION=nonsense')
    sim.require('usage _JKS_BELTS_START', 'bad action refused')
    # the watchdog clears a lost Engine
    sim, p = run('watchdog', {'adxl345': {}, 'resonance_tester': {}})
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.9 FEATURES=belts')
    sim.step('_JKS_BELTS_START ACTION=belt_compare')
    sim.fire('_JKS_BELTS_WATCH')
    if p['gcode_macro _JKS_BELTS']['running']:
        err('[Belts] watchdog did not clear')
    sim.require('No answer from JKS Engine', 'watchdog says why')


def scenario_larry(macros, delayed):
    """Sonic Pad Ender 3 S1 Pro: cartesian, BLTouch, no pause_resume, no save_variables."""
    s = {
        'printer': {'kinematics': 'cartesian'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
        'bltouch': {}, 'bed_mesh': {'mesh_min': (30.0, 30.0), 'mesh_max': (190.0, 190.0), 'probe_count': (5,)},
    }
    p = printer_base(s, (220, 220, 270))
    sim = Sim(macros, delayed, p, 'Larry Sonic Pad')
    p['gcode_macro _JKS_SETTINGS']['ui_mode'] = 'console'
    sim.step('_JKS_DETECT')
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 '
             'MESH_MIN=5,3 MESH_MAX=60,40')
    sim.require('heads-up', 'missing-section warnings')
    sim.require('BED_MESH_CALIBRATE MESH_MIN=30.00,30.00', 'mesh clipped to probe area')
    st = p['gcode_macro _JKS_STATE']
    if st['stage'] != 'printing':
        err('[Larry] print start did not complete: %s' % st)
    sim.step('JKS')
    sim.require('] Load filament', 'console menu')
    sim.step('_JKS_MENU_GROUP GROUP=filament')
    sim.require('[1] Set loaded material', 'console part menu')
    sim.step('JKS_PICK N=1')
    sim.require("Can't remember materials yet", 'no save_variables explained')
    sim.step('JKS_PAUSE')
    sim.require("can't pause", 'no pause_resume explained')
    sim.step('_JKS_SAVE_CALIBRATION KEY=pa VALUE=0.5')
    sim.step('_JKS_PLATE')
    sim.require("Can't save plates", 'plates need save_variables')
    sim.step('_JKS_PARK_PICK')
    sim.require('park picker needs [save_variables]', 'park picker needs save_variables')
    sim.step('_JKS_EXPORT_DIAGNOSTICS')
    sim.require('==== end of JKS diagnostics', 'diagnostics without save_variables')
    sim.step('_JKS_PRINT_END')


def scenario_delta(macros, delayed):
    """Delta, no probe, Happy Hare."""
    s = {
        'printer': {'kinematics': 'delta'},
        'extruder': {'nozzle_diameter': 0.6, 'filament_diameter': 1.75},
        'bed_mesh': {'mesh_radius': 90.0}, 'pause_resume': {}, 'save_variables': {}, 'mmu': {},
    }
    p = printer_base(s, (200, 200, 300), delta=True)
    sim = Sim(macros, delayed, p, 'Delta')
    sim.step('_JKS_DETECT')
    hw = p['gcode_macro _JKS_HW']
    assert hw['shape'] == 'circle' and hw['delivery'] == 'mmu', hw
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=215 FILAMENT_TYPE=PETG NOZZLE_DIAMETER=0.6 INITIAL_TOOL=2')
    sim.require('BED_MESH_PROFILE LOAD=default', 'no probe loads saved mesh')
    sim.require('MMU_CHANGE_TOOL TOOL=2 STANDALONE=1', 'HH initial tool')
    sim.step('_JKS_PURGE_LINE')
    if not [l for l in sim.log if l.startswith('G1 X') and ' E' in l]:
        err('[delta MMU] no purge line on an MMU printer')
    sim.step('JKS_PARK POS=front')
    sim.step('_JKS_PRINT_END')

    # --- the top of a delta is a cone: parking there used to stop with "Move out of range", also when cancelling a print
    s['printer']['delta_radius'] = 140.0
    for q in 'abc':
        s['stepper_' + q] = {'arm_length': 330.0}
    top, sv = 300 + (330 ** 2 - 140 ** 2) ** 0.5 - 330, p['save_variables']['variables']
    p['toolhead']['cone_start_z'], p['toolhead']['homed_axes'], p['print_stats']['state'] = top, 'xyz', 'standby'
    tried = 0
    for z in (0.2, 100, 200, top - 12, top - 5, top, top + 1, top + 5, top + 15, 290, 300):
        can = 140 - (330 ** 2 - (330 - max(z - top, 0)) ** 2) ** 0.5
        for out in (0, 0.5, 0.99):
            r = min(can, 100) * out
            if r < 0:
                continue
            for pos in ('back', 'front', 'back_left', 'front_right', 'center', 'saved'):
                sv['jks_park_xy'], sim.delta_at = [60.0, -75.0], {}
                p['toolhead']['position'].update(x=-r * 0.6, y=r * 0.8, z=z)
                p['gcode_move']['gcode_position'].update(x=-r * 0.6, y=r * 0.8, z=z)
                sim.log.clear()
                sim.step('_JKS_PARK POS=%s LIFT=10' % pos)
                up, side = [l for l in sim.log if l.startswith('G1')]
                tried += 1
                if float(up.split('Z')[1].split()[0]) < z - 0.001:
                    err('[Delta] parking goes down into the part: %s from Z%s' % (up, z))
                if z <= 200 and (not up.startswith('G1 Z%.3f' % (z + 10)) or pos == 'back' and 'Y70.000' not in side or pos == 'saved' and 'X60.000 Y-75.000' not in side):
                    err('[Delta] parking low down changed: %s, %s' % (up, side))
    if tried != 186:
        err('[Delta] only %d parks tried' % tried)


def scenario_tools(macros, delayed):
    """Menus and wizards on a basic CoreXY with a contact probe."""
    s = {
        'printer': {'kinematics': 'corexy'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
        'probe': {}, 'z_tilt': {}, 'pause_resume': {}, 'save_variables': {},
        'bed_mesh': {'mesh_min': (10.0, 10.0), 'mesh_max': (240.0, 240.0), 'probe_count': (5, 5)},
    }
    p = printer_base(s, (250, 250, 250))
    p['print_stats']['state'] = 'standby'
    sim = Sim(macros, delayed, p, 'Tools')
    p['gcode_macro _JKS_SETTINGS']['nozzle_contact_probe'] = True
    p['gcode_macro _JKS_SETTINGS']['brush_enabled'] = True
    p['gcode_macro _JKS_SETTINGS']['brush_x'] = 60.0
    p['gcode_macro _JKS_SETTINGS']['brush_y'] = 245.0
    sim.step('_JKS_DETECT')
    assert p['gcode_macro _JKS_HW']['contact'] is True
    for line in ['JKS', '_JKS_SET_MATERIAL', 'JKS_PICK N=3', '_JKS_SET_NOZZLE', '_JKS_SET_NOZZLE DIAMETER=0.6',
                 'JKS_COLD_PULL', 'JKS_PICK N=1', 'JKS_COLD_PULL STEP=done', '_JKS_EXERCISE_AXES',
                 '_JKS_EXERCISE_AXES STEP=run PASSES=2', '_JKS_CLEAN_NOZZLE', 'JKS_PARK',
                 '_JKS_ENGINE_MENU', '_JKS_SPOOLMAN_SYNC', '_JKS_FLOW_GUARD', '_JKS_NOZZLE_WEAR',
                 '_JKS_TEASE FEATURE=soak', '_JKS_SAVE_CALIBRATION KEY=flow VALUE=0.97 MATERIAL=PETG-CF',
                 '_JKS_REPORT', '_JKS_SETTINGS', '_JKS_MATERIALS', '_JKS_USER_MATERIALS', '_JKS_STATE',
                 '_JKS_LED STATE=done', '_JKS_BEEP N=2']:
        sim.step(line)
    sv = p['save_variables']['variables']
    if sv.get('jks_nozzle') != 0.6 or 'jks_cal_petg_cf_flow' not in sv:
        err('[Tools] save_variables not written: %s' % sv)
    # contact probe: nozzle must be capped before probing; PETG saved vs PLA sliced -> hold, then abort
    sv['jks_material'] = 'PETG'
    p['print_stats']['state'] = 'printing'
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.6')
    sim.step('_JKS_PS_RESOLVE ACTION=update')
    sim.require('TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=152', 'contact probe temp cap')
    sim.require('Z_TILT_ADJUST', 'z tilt')
    sim.step('_JKS_PS_RESOLVE ACTION=update')
    sim.require('already answered', 'double click ignored')
    if sv.get('jks_material') != 'PLA':
        err('[Tools] update did not save the material')
    # broken thermistor
    p['heater_bed']['temperature'] = -14.0
    sim.expect_abort('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA', 'thermistor')
    p['heater_bed']['temperature'] = 24.0
    sim.step('JKS_CANCEL_PRINT')

    # nozzle type: the size popup leads to the type popup, aliases work, junk is refused
    sim.step('_JKS_SET_NOZZLE DIAMETER=0.6 ASK_TYPE=1')
    sim.require('action:prompt_begin Nozzle material (step 2 of 3)', 'material popup after size')
    sim.step('_JKS_SET_NOZZLE TYPE=brass')
    if sv.get('jks_nozzle_type') != 'brass':
        err('[Tools] nozzle type not saved: %s' % sv)
    sim.step('_JKS_SET_NOZZLE TYPE=plastic')
    sim.require("unknown nozzle material 'plastic'", 'bad material refused')
    if sv.get('jks_nozzle_type') != 'brass':
        err('[Tools] bad nozzle type overwrote the saved one')
    sim.step('JKS')
    sim.require('nozzle 0.6 brass', 'menu shows the nozzle type')

    # full nozzle list: material -> style popup, styles, max flow, custom nozzles
    sim.step('_JKS_SET_NOZZLE TYPE=brass ASK_STYLE=1')
    sim.require('action:prompt_begin Nozzle style (step 3 of 3)', 'style popup after material')
    sim.require('CHT', 'CHT offered')
    sim.step('_JKS_SET_NOZZLE STYLE=CHT')
    if sv.get('jks_nozzle_style') != 'cht':
        err('[Tools] nozzle style not saved: %s' % sv.get('jks_nozzle_style'))
    sim.step('_JKS_SET_NOZZLE STYLE=lava')
    sim.require("unknown nozzle style 'lava'", 'bad style refused')
    sim.step('_JKS_SET_NOZZLE TYPE=copper')
    if sv.get('jks_nozzle_type') != 'plated_copper':
        err('[Tools] copper alias not mapped: %s' % sv.get('jks_nozzle_type'))
    sim.step('JKS')
    sim.require('nozzle 0.6 plated copper CHT', 'menu shows material and style')
    sim.step('_JKS_STATUS')
    sim.require('plated copper, CHT', 'status shows material and style')
    # CHT purges faster than standard, max flow caps it
    def purge_speed():
        lines = [l for l in sim.log if l.startswith('G1 X') and ' E' in l and ' F' in l]
        return float(lines[-1].rsplit('F', 1)[1]) if lines else 0.0
    sim.step('_JKS_SET_NOZZLE STYLE=standard')
    sim.step('_JKS_PURGE_LINE')
    std = purge_speed()
    sim.step('_JKS_SET_NOZZLE STYLE=cht')
    sim.step('_JKS_PURGE_LINE')
    cht = purge_speed()
    if not (cht > std * 1.5):
        err('[Tools] CHT purge not faster than standard: %s vs %s' % (cht, std))
    sim.step('_JKS_SET_NOZZLE MAX_FLOW=5')
    sim.step('_JKS_PURGE_LINE')
    capped = purge_speed()
    if not (capped < std):
        err('[Tools] max flow did not cap the purge: %s vs %s' % (capped, std))
    sim.step('_JKS_SET_NOZZLE MAX_FLOW=0')
    # your own nozzles
    sim.step('_JKS_ADD_NOZZLE NAME="Bimetal Copper" KIND=material SAFE=1')
    sim.step('_JKS_ADD_NOZZLE NAME=cht_volcano KIND=style FLOW=2.6')
    sim.step('_JKS_ADD_NOZZLE NAME=x KIND=style FLOW=9')
    sim.require('between 0.5 and 4.0', 'silly flow refused')
    sim.step('_JKS_SET_NOZZLE TYPE=bimetal_copper')
    sim.step('_JKS_SET_NOZZLE STYLE=cht_volcano')
    if sv.get('jks_nozzle_type') != 'bimetal_copper' or sv.get('jks_nozzle_style') != 'cht_volcano':
        err('[Tools] custom nozzle not usable: %s %s' % (sv.get('jks_nozzle_type'), sv.get('jks_nozzle_style')))
    sim.step('_JKS_SET_NOZZLE DIAMETER=0.6 ASK_TYPE=1')
    sim.require('Bimetal Copper', 'custom material shown in the popup')
    sim.step('_JKS_DETECT')        # a re-scan keeps your own nozzles
    if 'bimetal_copper' not in p['gcode_macro _JKS_NOZZLES']['types']:
        err('[Tools] custom nozzle lost after re-scan')
    sim.step('_JKS_SET_NOZZLE TYPE=brass STYLE=standard')

    # abrasive filament on brass -> hold, "it's hardened" remembers and carries on
    sv['jks_material'] = 'PLA-CF'
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=220 FILAMENT_TYPE=PLA-CF NOZZLE_DIAMETER=0.6')
    st = p['gcode_macro _JKS_STATE']
    if st['stage'] != 'preflight' or not st['holding']:
        err('[Tools] abrasive on brass did not hold: %s' % st)
    sim.require('will wear out a brass nozzle', 'abrasive warning')
    sim.require('My nozzle is hardened', 'hardened button')
    sim.step('_JKS_PS_RESOLVE ACTION=hardened')
    if sv.get('jks_nozzle_type') != 'hardened_steel' or st['stage'] == 'preflight':
        err('[Tools] hardened answer did not save and continue: %s %s' % (sv, st))
    sim.step('JKS_CANCEL_PRINT')

    # hardened now saved: same print goes straight through
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=220 FILAMENT_TYPE=PLA-CF NOZZLE_DIAMETER=0.6')
    if st['stage'] == 'preflight':
        err('[Tools] hardened nozzle still held an abrasive print')
    sim.step('JKS_CANCEL_PRINT')

    # Orca says brass, JKS says hardened -> mismatch; update saves Orca's type
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=220 FILAMENT_TYPE=PLA-CF NOZZLE_DIAMETER=0.6 NOZZLE_TYPE=brass')
    sim.require('the slicer expects a brass nozzle but JKS thinks hardened steel is fitted', 'type mismatch')
    sim.step('_JKS_PS_RESOLVE ACTION=update')
    if sv.get('jks_nozzle_type') != 'brass':
        err('[Tools] update did not save the slicer nozzle type')
    sim.step('JKS_CANCEL_PRINT')

    # type never set -> asks about it
    del sv['jks_nozzle_type']
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=280 FILAMENT_TYPE=PA-CF NOZZLE_DIAMETER=0.6')
    sim.require("doesn't know what your nozzle is made of", 'unknown type asks')
    sim.step('_JKS_PS_RESOLVE ACTION=abort')


def scenario_extras(macros, delayed):
    """Park picker, build plates, diagnostics and the towers on a small 220 bed."""
    s = {
        'printer': {'kinematics': 'cartesian'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'max_temp': 260},
        'bltouch': {}, 'pause_resume': {}, 'save_variables': {}, 'firmware_retraction': {},
        'bed_mesh': {'mesh_min': (30.0, 30.0), 'mesh_max': (190.0, 190.0), 'probe_count': (5, 5)},
    }
    p = printer_base(s, (220, 220, 270))
    p['print_stats']['state'] = 'standby'
    p['gcode_move']['homing_origin'] = {'x': 0.0, 'y': 0.0, 'z': 0.0}
    p['mcu'] = {'mcu_version': 'v0.12.0'}
    p['configfile']['warnings'] = []
    sv = p['save_variables']['variables']
    sv.update({'jks_material': 'PLA', 'jks_nozzle': 0.4})
    sim = Sim(macros, delayed, p, 'Extras')
    sim.step('_JKS_DETECT')
    # park picker
    sim.step('JKS')
    sim.step('_JKS_MENU_GROUP GROUP=bed')
    sim.require('_JKS_PARK_MENU', 'park menu in the main menu')
    sim.step('_JKS_PARK_MENU')
    sim.require('When paused it parks at the back of the bed', 'park menu says where')
    sim.step('_JKS_PARK_PICK')
    sim.step('_JKS_PARK_PICK FOR=end')
    if sim.saw('LABEL="Here'):
        err('[Extras] Here offered before homing')
    p['toolhead']['homed_axes'] = 'xyz'
    p['toolhead']['position'] = {'x': 12.0, 'y': 200.0, 'z': 30.0, 'e': 0.0}
    sim.step('_JKS_PARK_SET FOR=end POS=here')
    if sv.get('jks_end_park') != 'saved' or sv.get('jks_end_park_xy') != [12.0, 200.0]:
        err('[Extras] end park not saved: %s' % sv)
    sim.step('_JKS_PARK_SET FOR=pause POS=front')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PARK POS=end')
    sim.require('G1 X12.000 Y200.000', 'end park goes to the saved spot')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PARK')
    sim.require('G1 X110.000 Y5.000', 'pause park at the front')
    sim.step('_JKS_PARK_SET FOR=both POS=config')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PARK POS=end')
    sim.require('G1 X110.000 Y215.000', 'config park is back again')
    sim.step('_JKS_PARK_SET FOR=pause POS=back_left')
    sim.require('set to the back left corner', 'corner park message')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PARK')
    sim.require('G1 X5.000 Y215.000', 'back left corner')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PARK POS=front_right')
    sim.require('G1 X215.000 Y5.000', 'front right corner')
    sim.step('_JKS_PARK_SET FOR=pause POS=config')
    # live hardware check: ticks off each switch, Z on the probe is skipped
    st = p['configfile']['settings']
    st['stepper_x'] = {'endstop_pin': 'PA5'}
    st['stepper_y'] = {'endstop_pin': '^PA6'}
    st['stepper_z'] = {'endstop_pin': 'probe:z_virtual_endstop'}
    p['query_endstops'] = {'last_query': {'stepper_x': False, 'stepper_y': False, 'stepper_z': False}}
    p['probe'] = {'last_query': False}
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_DO ACTION=endstops')
    sim.require('X: waiting / Y: waiting', 'live popup lists X and Y')
    sim.require('Z uses the probe', 'Z on the probe is explained')
    sim.fire('_JKS_HW_TICK')
    p['query_endstops']['last_query']['stepper_x'] = True
    sim.out.clear(); sim.log.clear()
    sim.fire('_JKS_HW_TICK')
    sim.require('X: pressed - works / Y: waiting', 'X ticked off')
    p['query_endstops']['last_query'] = {'stepper_x': False, 'stepper_y': True, 'stepper_z': False}
    sim.out.clear(); sim.log.clear()
    sim.fire('_JKS_HW_TICK')
    sim.require('Hardware check - result', 'result popup has its own title')
    sim.require('All endstops work: X, Y', 'all switches seen')
    if '_JKS_HW_TICK' in sim.timers:
        err('[Extras] endstop watch kept running')
    # probe: nothing touched it, runs out of time, BLTouch pin up again
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_DO ACTION=probe')
    sim.require('BLTOUCH_DEBUG COMMAND=pin_down', 'BLTouch pin comes down')
    n = 0
    while '_JKS_HW_TICK' in sim.timers and n < 100:
        sim.fire('_JKS_HW_TICK'); n += 1
    if n != 40:
        err('[Extras] probe watch ran %d ticks, wanted 40' % n)
    sim.require('BLTOUCH_DEBUG COMMAND=pin_up', 'BLTouch pin goes back up')
    sim.require('The probe never triggered', 'probe failure explained')
    # Stop button part way
    sim.step('_JKS_HW_WATCH_START MODE=endstops')
    sim.step('_JKS_HW_WATCH_STOP')
    if '_JKS_HW_TICK' in sim.timers and sim.timers.get('_JKS_HW_TICK'):
        err('[Extras] Stop left the watch running')
    # plates
    sim.step('_JKS_PLATE')
    sim.require('none picked yet', 'no plate yet')
    sim.step('_JKS_PLATE_SET NAME=textured_pei')
    p['gcode_move']['homing_origin']['z'] = -0.045
    sim.step('_JKS_PLATE_SAVE')
    if sv.get('jks_plate_offsets') != {'textured_pei': -0.045}:
        err('[Extras] plate offset not saved: %s' % sv)
    p['print_stats']['state'] = 'printing'
    p['extruder']['can_extrude'] = True
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 PLATE="Textured PEI Plate"')
    sim.require('SET_GCODE_OFFSET Z=-0.045', 'plate offset applied at print start')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 PLATE="Cool Plate"')
    sim.require('SET_GCODE_OFFSET Z=0.0', 'new plate starts at 0')
    sim.step('_JKS_PLATE_SET NAME=smooth_pei')
    p['gcode_move']['homing_origin']['z'] = -0.02
    sim.step('_JKS_PLATE_SAVE')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 PLATE="High Temp Plate"')
    sim.require('SET_GCODE_OFFSET Z=-0.02', 'Orca High Temp Plate uses the Smooth PEI offset')
    if sv.get('jks_plate') != 'smooth_pei':
        err('[Extras] High Temp Plate not remembered as smooth_pei: %s' % sv.get('jks_plate'))
    sim.step('_JKS_PRINT_END')
    sim.step('_JKS_PLATE_SET NAME=cool_plate')
    p['gcode_move']['homing_origin']['z'] = 0.0
    if sv.get('jks_plate') != 'cool_plate':
        err('[Extras] slicer plate not remembered: %s' % sv.get('jks_plate'))
    sim.step('_JKS_PRINT_END')
    # plate mesh
    p['print_stats']['state'] = 'standby'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PLATE')
    sim.require('mesh for Smooth Cool Plate', 'plate mesh offered')
    sim.step('_JKS_PLATE_MESH GO=1')
    sim.require('BED_MESH_CALIBRATE PROFILE=jks_plate_cool_plate', 'plate mesh probed')
    sim.require('SAVE_CONFIG', 'plate mesh kept')
    p['bed_mesh']['profiles']['jks_plate_cool_plate'] = {}
    p['gcode_macro _JKS_SETTINGS']['mesh_mode'] = 'load'
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4')
    sim.require('BED_MESH_PROFILE LOAD=jks_plate_cool_plate', 'plate mesh used')
    sim.step('_JKS_PRINT_END')
    p['gcode_macro _JKS_SETTINGS']['mesh_mode'] = 'adaptive'
    # settings popup
    sim.step('_JKS_SETTINGS_MENU')
    sim.require('Popups: auto', 'settings popup shows values')
    sim.require('Print start: soak', 'settings popup leads to the print start popup')
    sim.step('_JKS_SETTING_NEXT KEY=mesh_mode')
    if p['gcode_macro _JKS_SETTINGS']['mesh_mode'] != 'full' or sv.get('jks_settings') != {'mesh_mode': 'full'}:
        err('[Extras] setting not changed / saved: %s %s' % (p['gcode_macro _JKS_SETTINGS']['mesh_mode'], sv.get('jks_settings')))
    sim.step('_JKS_SETTING_NEXT KEY=material_check')
    if p['gcode_macro _JKS_SETTINGS']['material_check'] is not False:
        err('[Extras] bool setting did not toggle')
    sim.step('_JKS_SETTING_NEXT KEY=beeper')
    sim.step('_JKS_SETTING_NEXT KEY=end_motors_off')
    sim.require('Motors off after a print: off *', 'changed settings marked')
    sim.step('_JKS_SETTING_NEXT KEY=end_motors_off')
    sim.step('_JKS_SETTING_NEXT KEY=beeper')
    p['gcode_macro _JKS_SETTINGS']['mesh_mode'] = 'adaptive'
    sim.step('_JKS_SETTINGS_APPLY')
    if p['gcode_macro _JKS_SETTINGS']['mesh_mode'] != 'full':
        err('[Extras] saved setting not applied at start-up')
    sim.step('_JKS_SETTING_NEXT KEY=mesh_mode')
    sim.step('_JKS_SETTING_NEXT KEY=mesh_mode')
    sim.step('_JKS_SETTING_NEXT KEY=mesh_mode')
    sim.step('_JKS_SETTING_NEXT KEY=material_check')
    # per-print switches
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 MESH=0 PURGE=0 MESH_MIN=50,50 MESH_MAX=100,100')
    if sim.saw('BED_MESH_CALIBRATE') or sim.saw('_JKS_PURGE_LINE'):
        err('[Extras] MESH=0 / PURGE=0 ignored')
    sim.step('_JKS_PRINT_END')
    # diagnostics
    sim.out.clear()
    sim.step('_JKS_EXPORT_DIAGNOSTICS')
    sim.require('==== JKS diagnostics', 'diagnostics block')
    sim.require('jks_plate_offsets', 'saved variables in diagnostics')
    # towers fit a 220 bed, firmware retraction applied at print start
    p['print_stats']['state'] = 'standby'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_CAL_TEMP GO=1')
    sim.require('195C (band 7 - top)', 'temp tower on a 220 bed')
    sim.step('_JKS_CAL_PICK KEY=retract VALUE=0.6 MATERIAL=PLA')
    sim.require('firmware retraction at every PLA print start', 'fw retraction explained')
    sim.out.clear(); sim.log.clear()
    p['print_stats']['state'] = 'printing'
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4')
    sim.require('SET_RETRACTION RETRACT_LENGTH=0.6', 'saved retraction applied')
    sim.step('_JKS_PRINT_END')


def scenario_layers(macros, delayed):
    """Layer actions, and Mainsail pause-at-layer through the print aliases."""
    s = {
        'printer': {'kinematics': 'cartesian'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
        'bltouch': {}, 'pause_resume': {}, 'save_variables': {},
        'bed_mesh': {'mesh_min': (30.0, 30.0), 'mesh_max': (190.0, 190.0), 'probe_count': (5, 5)},
        'gcode_macro _jks_aliases': {},
        'gcode_macro pause': {'rename_existing': '_JKS_BASE_PAUSE'},
        'gcode_macro resume': {'rename_existing': '_JKS_BASE_RESUME'},
        'gcode_macro cancel_print': {'rename_existing': '_JKS_BASE_CANCEL_PRINT'},
    }
    p = printer_base(s, (220, 220, 270))
    p['extruder']['can_extrude'] = True
    sim = Sim(macros, delayed, p, 'Layers')
    sim.step('_JKS_DETECT')
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4')
    sim.step('_JKS_TEMP_AT_LAYER LAYER=2 TEMP=215')
    sim.step('_JKS_FAN_AT_LAYER LAYER=2 SPEED=50')
    sim.step('_JKS_PAUSE_AT_LAYER LAYER=4')
    sim.step('_JKS_LAYER_MENU')
    sim.require('layer 4: pause', 'layer menu lists the plan')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_LAYER_HOOK LAYER=1')
    sim.step('_JKS_LAYER_HOOK LAYER=2')
    sim.require('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=215.0', 'temp at layer')
    fan = [l for l in sim.log if l.startswith('M106 S12')]
    if not fan:
        err('[Layers] fan at layer did not run')
    n = len(fan)
    sim.step('_JKS_LAYER_HOOK LAYER=2')
    if len([l for l in sim.log if l.startswith('M106 S12')]) != n:
        err('[Layers] the same layer ran its actions twice')
    # Mainsail pause at layer via the print aliases
    sim.step('SET_PAUSE_AT_LAYER ENABLE=1 LAYER=3')
    sim.step('SET_PRINT_STATS_INFO CURRENT_LAYER=3')
    sim.require('Paused at layer 3 as planned', 'Mainsail pause at layer goes through JKS')
    if p['gcode_macro SET_PRINT_STATS_INFO']['pause_at_layer']['enable']:
        err('[Layers] Mainsail pause-at-layer not reset after it fired')
    p['extruder']['target'] = 210.0
    sim.step('JKS_RESUME')
    sim.step('SET_PAUSE_NEXT_LAYER ENABLE=1')
    sim.out.clear()
    sim.step('SET_PRINT_STATS_INFO CURRENT_LAYER=4')
    n = sum(1 for o in sim.out if 'prompt_begin Print paused' in o)
    if n != 1:
        err('[Layers] layer 4 (next-layer pause + planned pause) should pause once, got %d' % n)
    sim.step('JKS_RESUME')
    # other slicers' G-codes
    sim.out.clear(); sim.log.clear()
    sim.step('M900 K0.045')
    sim.require('SET_PRESSURE_ADVANCE ADVANCE=0.045', 'M900')
    sim.step('M201 X5000 Y4000')
    sim.require('SET_VELOCITY_LIMIT ACCEL=4000.0', 'M201')
    sim.step('M205 X8 Y8')
    sim.require('SQUARE_CORNER_VELOCITY=8.0', 'M205')
    sim.step('M191 S40')
    sim.require('no chamber sensor', 'M191 without a chamber explains')
    # temp offset + fan scale through the scaling aliases
    p['configfile']['settings']['gcode_macro _jks_scaling'] = {}
    p['extruder']['target'] = 210.0
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_TEMP_OFFSET EXTRUDER=5')
    sim.require('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=215.0', 'offset applied now')
    sim.step('M104 S220')
    sim.require('M104.557 S225.0', 'slicer temp gets the offset')
    p['configfile']['settings']['extruder']['max_temp'] = 260
    sim.step('M104 S258')
    sim.require('M104.557 S260.0', 'the offset never goes over max_temp')
    sim.step('M109 S258 T0')
    sim.require('M109.557 T0 S260.0', 'also with a tool')
    del p['configfile']['settings']['extruder']['max_temp']
    sim.step('M106 S200')
    sim.step('_JKS_FAN_SCALE PERCENT=50')
    sim.require('M106.557 S100.0', 'fan rescaled now')
    sim.step('M106 S255')
    sim.require('M106.557 S127.5', 'slicer fan scaled')
    # Tune this print popup
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step('JKS')
    sim.require('Tune this print', 'tune button in the menu during a print')
    sim.step('_JKS_TUNE_MENU')
    sim.require('nozzle +5 C', 'tune shows what changed')
    sim.require('Fan 50% - on', 'tune marks the fan setting')
    sim.step('_JKS_TUNE EXTRUDER=5')
    if p['gcode_macro _JKS_SCALE']['ext_offset'] != 10.0:
        err('[Layers] tune +5 did not add to the offset: %s' % p['gcode_macro _JKS_SCALE']['ext_offset'])
    sim.step('_JKS_TUNE BED=-5')
    if p['gcode_macro _JKS_SCALE']['bed_offset'] != -5.0:
        err('[Layers] tune bed -5 failed')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_TUNE FAN=75')
    sim.require('M106.557 S191', 'tune fan 75% rescales now')
    sim.step('_JKS_TUNE RESET=1')
    sc = p['gcode_macro _JKS_SCALE']
    if sc['ext_offset'] != 0.0 or sc['bed_offset'] != 0.0 or sc['fan_scale'] != 1.0:
        err('[Layers] tune reset left %s' % sc)
    sim.require('Nothing changed', 'menu after reset')
    sim.step('_JKS_PRINT_END')
    if p['gcode_macro _JKS_SCALE']['ext_offset'] != 0.0 or p['gcode_macro _JKS_SCALE']['fan_scale'] != 1.0:
        err('[Layers] offset / fan scale not reset at print end')
    if p['gcode_macro _JKS_LAYERS']['actions']:
        err('[Layers] plan not cleared at print end')
    # an offset set before the print is added once, not twice
    sim.step('_JKS_TEMP_OFFSET BED=5')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4')
    sim.require('M190.557 S65.0', 'bed offset once at print start')
    if sim.saw('S70.0'):
        err('[Layers] bed offset added twice at print start')


def scenario_setup(macros, delayed):
    """First-time setup wizard: single extruder, then an MMU, then no save_variables."""
    s = {
        'printer': {'kinematics': 'cartesian'},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
        'bltouch': {}, 'pause_resume': {}, 'save_variables': {},
        'bed_mesh': {'mesh_min': (30.0, 30.0), 'mesh_max': (190.0, 190.0), 'probe_count': (5, 5)},
    }
    p = printer_base(s, (220, 220, 270))
    p['print_stats']['state'] = 'standby'
    p['gcode_move']['homing_origin'] = {'x': 0.0, 'y': 0.0, 'z': 0.0}
    sv = p['save_variables']['variables']
    sim = Sim(macros, delayed, p, 'Setup')
    sim.step('_JKS_DETECT')
    sim.step('_JKS_BOOT_MSG')
    sim.require('Type JKS_SETUP', 'boot hint before setup')
    sim.step('JKS')
    sim.require('First-time setup', 'setup button in the menu')
    sim.step('JKS_SETUP')
    sim.require('Welcome to JKS', 'welcome popup')
    if sim.saw('Worth adding'):
        err('[Setup] welcome lists missing sections on a full config')
    sim.step('_JKS_SETUP_NEXT FROM=welcome')
    sim.require('Setup - which material', 'material step first')
    sim.require('FROM=material', 'material popup offers skip')
    sim.step('_JKS_SET_MATERIAL MATERIAL=PETG')
    sim.require('Nozzle size (step 1 of 3)', 'nozzle step after material')
    sim.step('_JKS_SET_NOZZLE DIAMETER=0.6 ASK_TYPE=1')
    sim.step('_JKS_SET_NOZZLE TYPE=hardened_steel ASK_STYLE=1')
    sim.require('FROM=nozzle', 'style popup skip moves on')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_SET_NOZZLE STYLE=cht')
    sim.require('Setup - which build plate', 'plate step after nozzle')
    sim.step('_JKS_PLATE_SET NAME=textured_pei')
    sim.require('Change where it parks (step 2 of 2)', 'park step after plate')
    sim.require('FROM=park', 'park popup offers skip')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PARK_SET FOR=both POS=back')
    sim.require('Setup - what runs at the start of a print', 'print start step after park')
    sim.step('_JKS_START_MENU PRESET=quick')
    sim.require('FROM=start', 'print start popup moves on')
    sim.step('_JKS_SETUP_NEXT FROM=start')
    sim.require('Setup - Orca G-code', 'slicer step after print start')
    sim.require('_JKS_PRINT_START BED_TEMP=[bed_temperature_initial_layer_single]', 'start line printed')
    sim.require('_JKS_M600', 'M600 box printed')
    if sim.saw('MMU_START_SETUP'):
        err('[Setup] MMU lines shown on a single extruder')
    sim.step('_JKS_SETUP_NEXT FROM=slicer')
    sim.require('Setup done', 'done popup')
    want = {'jks_material': 'PETG', 'jks_nozzle': 0.6, 'jks_nozzle_type': 'hardened_steel',
            'jks_nozzle_style': 'cht', 'jks_plate': 'textured_pei', 'jks_park_pos': 'back',
            'jks_end_park': 'back', 'jks_setup_done': True}
    for k, v in want.items():
        if sv.get(k) != v:
            err('[Setup] %s = %r, wanted %r' % (k, sv.get(k), v))
    if p['gcode_macro _JKS_SETUP']['active']:
        err('[Setup] wizard still active after done')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_BOOT_MSG')
    if sim.saw('Type JKS_SETUP'):
        err('[Setup] boot hint still shown after setup')
    # outside the wizard the popups behave as before
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PLATE_SET NAME=glass')
    sim.require('Build plate', 'plate set goes back to the plate menu')
    # MMU: material step skipped, Happy Hare G-code
    p['gcode_macro _JKS_HW']['mmu_type'] = 'ERCF'
    sim.step('JKS_SETUP')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_SETUP_NEXT FROM=welcome')
    sim.require('Nozzle size (step 1 of 3)', 'MMU skips the material step')
    sim.step('_JKS_SETUP_NEXT FROM=start')
    sim.require('MMU_START_SETUP', 'Happy Hare start lines')
    sim.require('MMU_END', 'Happy Hare end line')
    sim.step('_JKS_SETUP_STOP')
    if p['gcode_macro _JKS_SETUP']['active']:
        err('[Setup] stop left the wizard active')
    # printing: refused
    p['print_stats']['state'] = 'printing'
    sim.step('JKS_SETUP')
    sim.require('Not during a print', 'no setup mid-print')


def scenario_slicer(macros, delayed):
    """Is the slicer set up: first-run question, print start without settings, Engine's file check."""
    s = {'printer': {'kinematics': 'cartesian'}, 'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
         'bltouch': {}, 'pause_resume': {}, 'save_variables': {},
         'bed_mesh': {'mesh_min': (30.0, 30.0), 'mesh_max': (190.0, 190.0), 'probe_count': (5, 5)}}
    p = printer_base(s, (220, 220, 270))
    p['print_stats']['state'] = 'standby'
    sv = p['save_variables']['variables']
    sim = Sim(macros, delayed, p, 'Slicer')
    sim.step('_JKS_DETECT')
    sim.timers['_JKS_SLICER_BOOT'] = 8.0   # initial_duration, as Klipper schedules it at start
    sim.fire('_JKS_SLICER_BOOT')
    sim.require('Is your slicer set up for JKS?', 'first-run question')
    sim.require('Run the full setup', 'setup offered before setup is done')
    if sim.saw('Check my newest file'):
        err('[slicer] file check offered without Engine')
    sim.step('_JKS_SLICER_SHOW')
    sim.require('_JKS_PRINT_START BED_TEMP=[bed_temperature_initial_layer_single]', 'start line printed')
    sim.require('Paste this into your slicer', 'show popup')
    sim.step('_JKS_SLICER_OK')
    if sv.get('jks_slicer_ok') is not True:
        err('[slicer] yes was not saved')
    sim.out.clear(); sim.log.clear()
    sim.timers['_JKS_SLICER_BOOT'] = 8.0   # initial_duration, as Klipper schedules it at start
    sim.fire('_JKS_SLICER_BOOT')
    if sim.saw('Is your slicer set up'):
        err('[slicer] asked again after yes')
    sim.step('JKS')
    if sim.saw('not set up yet'):
        err('[slicer] menu still says not set up')
    # a print with the full start line says yes by itself
    sv['jks_slicer_ok'] = False
    p['print_stats']['state'] = 'printing'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 MESH_MIN=50,50 MESH_MAX=90,90')
    if sv.get('jks_slicer_ok') is not True:
        err('[slicer] a full start line did not mark the slicer as set up')
    if sim.saw('Slicer did not send') or sim.saw('Slicer sent only'):
        err('[slicer] warned on a full start line')
    # an Orca line pasted into another slicer: values left in [brackets]
    sv['jks_slicer_ok'] = False
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=[bed_temperature_initial_layer_single] EXTRUDER_TEMP=[nozzle_temperature_initial_layer] FILAMENT_TYPE=PETG NOZZLE_DIAMETER=0.4 MESH_MIN=50,50 MESH_MAX=90,90')
    sim.require('Slicer did not send the temperatures', 'unfilled temps popup')
    sim.require('BED_TEMP, EXTRUDER_TEMP unfilled', 'names the unfilled ones')
    job = p['gcode_macro _JKS_STATE']['job']
    if job['ext'] < 200 or job['bed'] < 50:
        err('[slicer] unfilled temps not replaced by the material defaults: %s / %s' % (job['ext'], job['bed']))
    if sv.get('jks_slicer_ok'):
        err('[slicer] a broken start line marked the slicer as set up')
    # only part of the settings: popup once per boot, then the console only
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210')
    sim.require('Slicer sent only part of the settings', 'part popup')
    sim.require('the filament type, the nozzle size, the print area', 'lists what is missing')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210')
    if sim.saw('Slicer sent only part'):
        err('[slicer] part popup shown twice in one boot')
    sim.require("didn't send the filament type", 'console line every time')
    # no temperatures at all: popup every time
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START')
    sim.require('Slicer did not send the temperatures', 'no temps popup even after the part popup')
    # calibration prints are JKS's own
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 CAL=pa')
    if sim.saw('Slicer did not') or sim.saw('Slicer sent'):
        err('[slicer] warned on a calibration print: %s' % [o for o in sim.out if 'licer' in o])
    # Engine
    p['print_stats']['state'] = 'standby'
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_SLICER_CHECK')
    sim.require('Slicer check - JKS Engine', 'tease without Engine')
    sim.step('_JKS_ENGINE_HELLO VERSION=0.4.3 FEATURES=typo,crash,slicer')
    sim.log.clear()
    sim.step('_JKS_SLICER_CHECK')
    if not sim.saw("'action': 'slicer_check'"):
        err('[slicer] check did not go to Engine: %s' % sim.log)
    sim.log.clear()
    sim.step('_JKS_SLICER_CHECK FILE="Lid v2.gcode"')
    if not sim.saw("'file': 'Lid v2.gcode'"):
        err('[slicer] FILE not passed on: %s' % sim.log)
    sim.out.clear()
    sim.step('_JKS_SLICER_ASK FORCE=1')
    sim.require('Check my newest file', 'file check offered with Engine')
    sim.out.clear()
    sim.step('_JKS_ENGINE_SLICER FILE="Lid.gcode" SLICER=OrcaSlicer WHEN=upload START=0 POPUP=1 BAD="The start G-code calls PRINT_START_SET instead of _JKS_PRINT_START.|Second problem." TIPS="Before layer change G-code has no _JKS_LAYER_HOOK."')
    sim.require('Slicer check: Lid.gcode', 'upload popup')
    sim.require('- Second problem.', 'each problem listed')
    sim.require('Tip: Before layer change', 'tips listed')
    if sim.saw('Cancel the print'):
        err('[slicer] cancel offered when not printing')
    p['print_stats']['state'] = 'printing'
    sim.out.clear()
    sim.step('_JKS_ENGINE_SLICER FILE="Lid.gcode" WHEN=print START=0 POPUP=1 BAD="No start."')
    sim.require('This print is not using JKS', 'print popup title')
    sim.require('Cancel the print', 'cancel offered mid-print')
    sim.out.clear(); sim.log.clear()
    sim.step('_JKS_ENGINE_SLICER FILE="Lid.gcode" WHEN=upload START=0 POPUP=0 BAD="No start."')
    if sim.saw('prompt_begin') or sim.saw('Slicer check:'):
        err('[slicer] popup shown with POPUP=0')
    sim.require('JKS Engine: Lid.gcode - No start.', 'console line without popup')
    sv['jks_slicer_ok'] = False
    sim.out.clear()
    sim.step('_JKS_ENGINE_SLICER FILE="Body_Top.gcode" SLICER=OrcaSlicer WHEN=ask START=1 POPUP=0 BAD="" TIPS=""')
    sim.require('Body_Top.gcode (OrcaSlicer) is set up for JKS.', 'ask says it is fine')
    if sv.get('jks_slicer_ok') is not True:
        err('[slicer] a good file from Engine did not mark the slicer as set up')
    # the wizard's slicer step saves it too
    sv['jks_slicer_ok'] = False
    p['print_stats']['state'] = 'standby'
    sim.step('JKS_SETUP')
    sim.step('_JKS_SETUP_NEXT FROM=start')
    sim.require("Done, G-code pasted", 'wizard slicer step button')
    sim.out.clear()
    sim.step('_JKS_SLICER_OK NEXT=1')
    sim.require('Setup done', 'wizard moves on')
    if sv.get('jks_slicer_ok') is not True:
        err('[slicer] wizard step did not save it')


def scenario_safety(macros, delayed):
    """Nothing homes, heats or cuts the power at the wrong moment, and every ending leaves the printer off and reset."""
    s = {
        'printer': {'kinematics': 'corexy', 'max_velocity': 300.0, 'max_accel': 8000.0},
        'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'min_extrude_temp': 170, 'pressure_advance': 0.02,
                     'pressure_advance_smooth_time': 0.03, 'max_extrude_only_distance': 50.0, 'max_extrude_cross_section': 0.64},
        'heater_bed': {'max_temp': 120}, 'bltouch': {}, 'pause_resume': {}, 'save_variables': {}, 'endstop_phase': {},
        'bed_mesh': {'mesh_min': (20.0, 20.0), 'mesh_max': (280.0, 280.0), 'probe_count': (5, 5)},
        'idle_timeout': {'timeout': 700}, 'firmware_retraction': {'retract_length': 0.6, 'retract_speed': 25.0},
        'heater_generic chamber': {}, 'temperature_sensor chamber': {}, 'fan_generic nevermore': {}, 'neopixel case': {},
        'filament_switch_sensor runout': {},
    }
    p = printer_base(s)
    p['probe'] = {'last_z_result': 0.0}
    p['heater_generic Chamber'] = {'temperature': 60.0, 'target': 0.0}
    p['fan_generic Nevermore'], p['neopixel Case'], p['filament_switch_sensor Runout'] = {}, {}, {'enabled': True}
    p['print_stats']['state'] = 'standby'
    sv = p['save_variables']['variables']
    sv.update({'jks_material': 'PLA', 'jks_nozzle': 0.4, 'jks_nozzle_type': 'brass', 'jks_cal_pla_pa': 0.05,
               'jks_cal_pla_retract': 1.2, 'jks_cal_abs_pa': 0.04})
    sim = Sim(macros, delayed, p, 'Safety')
    sim.autotick = False
    st, hw, cfg = p['gcode_macro _JKS_STATE'], p['gcode_macro _JKS_HW'], p['gcode_macro _JKS_SETTINGS']
    dry, cal, ps, ext, bed = p['gcode_macro JKS_DRY'], p['gcode_macro _JKS_CAL'], p['print_stats'], p['extruder'], p['heater_bed']

    def clear():
        sim.out.clear()
        sim.log.clear()

    def at(text, after=-1):
        return next((i for i, l in enumerate(sim.log) if i > after and text in l), -1)

    sim.step('_JKS_DETECT')
    if (hw['chamber_heater'], hw['scrubber'], hw['leds'], hw['sensors']) != ('Chamber', 'Nevermore', ['Case'], ['Runout']) \
            or hw['chamber_sensor'] not in p:
        err('[Safety] names with capitals: %s' % {k: hw[k] for k in ('chamber_heater', 'chamber_sensor', 'scrubber', 'leds', 'sensors')})
    cfg['smart_soak'], cfg['bed_soak_min'] = False, 0

    # ---- tests and motion macros refuse while a print runs, and while a spool is on the bed
    moves = ('G28', 'G1 ', 'PROBE', 'PID_CALIBRATE', 'STEPPER_BUZZ', 'SET_HEATER_TEMPERATURE', 'TEMPERATURE_WAIT', 'SHAPER_CALIBRATE',
             'ENDSTOP_PHASE_CALIBRATE', 'M106', '_JKS_ENGINE_CALL', 'SET_VELOCITY_LIMIT', '_JKS_HW_WATCH_START')
    both = ['_JKS_EXERCISE_AXES STEP=run', '_JKS_CAL_PHASE GO=1', '_JKS_CAL_MF_START', '_JKS_CAL_PID HEATER=heater_bed TARGET=60',
            '_JKS_CAL_DO ACTION=mesh', '_JKS_CAL_DO ACTION=gantry', '_JKS_PROBE_ACC', '_JKS_CAL_SPEED_RUN', '_JKS_CLEAN_NOZZLE', '_JKS_SIZE_GO AXIS=x']
    print_only = ['_JKS_CAL_EXT HEAT=220', '_JKS_CAL_EXT', 'JKS_COLD_PULL STEP=heat', 'JKS_COLD_PULL STEP=done', '_JKS_CAL_MF_STEP N=0',
                  'JKS_LOAD', 'JKS_UNLOAD']
    dry_only = ['_JKS_BELTS_START', '_JKS_SHAPER GO=1', '_JKS_SPEED_AUTO_START', '_JKS_SPEED_AUTO_RUN', '_JKS_SIZE_AXIS AXIS=x', '_JKS_SIZE_POINT AXIS=x',
                '_JKS_CAL_SPEED_MARK', '_JKS_CAL_SG_HOME AXIS=x', '_JKS_CAL_SOAK_GO', '_JKS_PLATE_MESH', '_JKS_HOME', '_JKS_CAL_HEAT', '_JKS_NOZZLE_SWAP']

    def refuses(cmds, why, says):
        for cmd in cmds:
            clear()
            sim.step(cmd)
            bad = [l for l in sim.log if l.startswith(moves) and l != cmd]
            if bad or not sim.saw(says):
                err('[Safety] %s %s: ran %s, said %s' % (cmd, why, bad[:3], sim.out[-1:]))
    ps['state'], st['phase'] = 'printing', 'printing'
    ext.update(target=210.0, temperature=210.0, can_extrude=True)
    cal.update(vals=[5, 10], temp=220, fd=1.75)
    refuses(both + print_only, 'during a print', 'print')
    st['phase'] = 'idle'                      # a print sliced without the JKS start line
    refuses(both + [c for c in print_only if c not in ('JKS_LOAD', 'JKS_UNLOAD')], 'during a print JKS did not start', 'print')
    ps['state'], st['phase'] = 'standby', 'idle'
    dry['running'] = True
    refuses(both + dry_only, 'with a spool on the bed', 'drying on the bed')
    dry['running'] = False
    clear()
    sim.step('_JKS_EXERCISE_AXES STEP=run PASSES=1')
    if at('G28') < 0:
        err('[Safety] the axis exercise does not run on an idle printer')
    for homed, want in (('', True), ('xyz', False)):
        p['toolhead']['homed_axes'] = homed
        clear()
        sim.step('_JKS_HOME')
        if (at('G28') >= 0) != want:
            err('[Safety] _JKS_HOME with %r homed: G28 %s' % (homed, at('G28') >= 0))
    clear()                                   # M701 / M702 in a print file still work
    ps['state'], st['phase'] = 'printing', 'printing'
    sim.step('JKS_UNLOAD FILE=1')
    if not any(l.startswith('G1 E-') for l in sim.log):
        err('[Safety] an unload from the print file was refused')
    # a heat soak test must not probe into a print
    p['gcode_macro _JKS_CAL_SOAK']['running'] = True
    sim.timers['_JKS_CAL_SOAK_TICK'] = 60
    st['phase'] = 'idle'
    clear()
    sim.fire('_JKS_CAL_SOAK_TICK')
    if at('PROBE') >= 0 or p['gcode_macro _JKS_CAL_SOAK']['running']:
        err('[Safety] the heat soak test probed during a print')
    ps['state'], st['phase'] = 'standby', 'idle'

    # ---- drying: takes the bed over from a slow cooldown, and holds the next print before it homes
    start = ('_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 LAYER_HEIGHT=0.2 '
             'MESH_MIN=100,100 MESH_MAX=180,180')
    sim.step('_JKS_COOLDOWN FROM=100 MATERIAL=ABS')
    sim.step('JKS_DRY GO=1 MATERIAL=PETG TEMP=65 HOURS=6')
    if '_JKS_COOLDOWN_TICK' in sim.timers or p['gcode_macro _JKS_COOLDOWN']['target'] or bed['target'] != 65:
        err('[Safety] the slow cooldown still runs while drying, bed %s' % bed['target'])
    sim.timers['_JKS_POWER_WATCH'] = 30
    ext['temperature'] = 30.0
    clear()
    sim.fire('_JKS_POWER_WATCH')
    if sim.saw('set_device_power') or '_JKS_POWER_WATCH' not in sim.timers:
        err('[Safety] the power went off while a spool was drying')
    for name in ('_JKS_CAL', '_JKS_CAL_SOAK', '_JKS_CAL_DRIFT', '_JKS_SPEED_AUTO', '_JKS_BELTS', '_JKS_SHAPER'):
        dry['running'] = False
        p['gcode_macro ' + name]['running'] = True
        clear()
        sim.fire('_JKS_POWER_WATCH')
        if sim.saw('set_device_power') or '_JKS_POWER_WATCH' not in sim.timers:
            err('[Safety] the power went off during %s' % name)
            sim.timers['_JKS_POWER_WATCH'] = 30
        p['gcode_macro ' + name]['running'] = False
    dry['running'] = True
    ps['state'] = 'printing'
    clear()
    sim.step(start)
    if at('G28') >= 0 or st['stage'] != 'preflight' or not st['holding'] or dry['running']:
        err('[Safety] a print started over a drying spool: stage %s, homed %s' % (st['stage'], at('G28') >= 0))
    sim.require('a spool of PETG was drying on the bed', 'says why it holds')
    sim.require('The bed is clear - print|_JKS_PS_RESOLVE ACTION=force', 'button to go on')
    sim.step('_JKS_PS_RESOLVE ACTION=force')
    if at('G28') < 0 or st['phase'] != 'printing':
        err('[Safety] the print did not go on after the bed was cleared: %s' % st['stage'])
    hw_pause, hw['has_pause'] = hw['has_pause'], False       # can't hold: must stop, not home
    dry.update(running=True, material='PETG')
    sim.expect_abort(start, 'drying on the bed')
    hw['has_pause'] = hw_pause
    if dry['running']:
        sim.step('_JKS_DRY_STOP')

    # ---- every ending: heaters off, timeouts, offsets, filter, sensors, flags and tuning back to normal
    def begin(mat='PLA', state='printing'):
        ps['state'], p['pause_resume']['is_paused'] = state, False
        sv['jks_material'] = mat
        sim.idle = 700.0
        ext.update(target=210.0, temperature=210.0, can_extrude=True)
        bed['target'] = 60.0
        sim.step(start.replace('=PLA', '=' + mat))
        if st['phase'] != 'printing':
            err('[Safety] %s print did not start: %s' % (mat, st['stage']))
        p['gcode_move']['gcode_position'] = {'x': 150.0, 'y': 150.0, 'z': 12.0}

    def ended(how, heaters=True):
        hot = {k: v['target'] for k, v in p.items() if isinstance(v, dict) and v.get('target') and k in ('extruder', 'heater_bed', 'heater_generic Chamber')}
        if hot and heaters:
            err('[Safety] after %s these heaters are still on: %s' % (how, hot))
        if sim.idle != 700.0:
            err('[Safety] after %s the idle timeout is %s' % (how, sim.idle))
        sc = p['gcode_macro _JKS_SCALE']
        if sc['ext_offset'] or sc['bed_offset']:
            err('[Safety] after %s the temperature offsets stay' % how)
        left = {k: st[k] for k in ('phase', 'stage', 'holding', 'pa_set', 'retract_set') if st[k] not in ('idle', '', False)}
        if left or cal['running'] or '_JKS_PAUSE_COOL' in sim.timers or '_JKS_SOAK_TICK' in sim.timers:
            err('[Safety] after %s left over: %s, timers %s' % (how, left, sorted(sim.timers)))
        if sim.sensors.get('Runout') == 0:
            err('[Safety] after %s the runout sensor is off' % how)
        if 'SET_PRESSURE_ADVANCE ADVANCE=0.02 SMOOTH_TIME=0.03' not in sim.log:
            err('[Safety] after %s pressure advance is not back to printer.cfg' % how)

    begin()
    sim.step('_JKS_TEMP_OFFSET EXTRUDER=5 BED=5')
    p['heater_generic Chamber']['target'] = 50.0
    clear()
    sim.step('_JKS_PRINT_END')
    ended('a finished print')
    sim.require('SET_RETRACTION RETRACT_LENGTH=0.6 RETRACT_SPEED=25.0', 'retraction back to printer.cfg')
    begin()
    cfg['end_keep_bed_on'] = True
    p['heater_generic Chamber']['target'] = 50.0
    sim.step('_JKS_PRINT_END')
    if ext['target'] or p['heater_generic Chamber']['target'] or bed['target'] != 60:
        err('[Safety] keep bed on: nozzle %s, chamber %s, bed %s' % (ext['target'], p['heater_generic Chamber']['target'], bed['target']))
    cfg['end_keep_bed_on'] = False
    begin('ABS')
    bed['target'] = 100.0
    clear()
    sim.step('_JKS_PRINT_END')
    if ext['target'] or bed['target'] != 100 - cfg['cooldown_step']:
        err('[Safety] slow cooldown end: nozzle %s, bed %s' % (ext['target'], bed['target']))
    ended('a slow cooldown end', heaters=False)
    ps['state'], was = 'printing', bed['target']
    clear()
    sim.fire('_JKS_COOLDOWN_TICK')            # another print began without JKS
    if bed['target'] != was:
        err('[Safety] the cooldown moved the bed during a print')
    st['scrubbing'] = True
    sim.timers['_JKS_SCRUB_OFF'] = 1
    sim.fire('_JKS_SCRUB_OFF')
    if not st['scrubbing']:
        err('[Safety] the filter went off during a print')

    for how, cmd in (('a cancel', 'JKS_CANCEL_PRINT'), ('a cancel outside JKS', None)):
        begin()
        sim.step('_JKS_AUTO_POWER_OFF')
        sim.step('_JKS_TEMP_OFFSET EXTRUDER=5 BED=5')
        sim.step('JKS_PAUSE')
        sim.step('_JKS_SENSORS ENABLE=0')
        st['scrubbing'] = True
        clear()
        if cmd:
            sim.step(cmd)
        else:
            ps['state'] = 'cancelled'
            sim.fire('_JKS_CANCEL_WATCH')
        ended(how, heaters=bool(cmd))
        if st['power_off_once'] or st['scrubbing']:
            err('[Safety] after %s: power off %s, filter %s' % (how, st['power_off_once'], st['scrubbing']))

    # ---- pause and resume
    clear()
    begin()
    if 'SET_PRESSURE_ADVANCE ADVANCE=0.05' not in sim.log or not sim.saw('SET_RETRACTION RETRACT_LENGTH=1.2'):
        err('[Safety] the saved pressure advance or retraction was not used')
    sim.step('JKS_PAUSE')                     # a short pause: the cool-down must not hit the running print
    sim.step('JKS_RESUME')
    if '_JKS_PAUSE_COOL' in sim.timers:
        err('[Safety] the cool-down timer still runs after a resume')
    st['pause_temp'] = 0.0
    sim.step('JKS_CANCEL_PRINT')
    st['pause_temp'] = 199.0
    begin()
    if st['pause_temp']:
        err('[Safety] the pause temperature of the last print was kept')
    sim.step('JKS_PAUSE')
    if sim.idle != cfg['pause_idle_timeout'] or st['pause_temp'] != ext['target']:
        err('[Safety] pause: idle %s, remembered %s' % (sim.idle, st['pause_temp']))
    sim.step('_JKS_TEMP_OFFSET EXTRUDER=-10')
    sim.fire('_JKS_PAUSE_COOL')
    sim.step('JKS_LOAD')
    if ext['target'] != 200 or '_JKS_PAUSE_COOL' not in sim.timers:
        err('[Safety] load while paused: nozzle %s, cool-down %s' % (ext['target'], '_JKS_PAUSE_COOL' in sim.timers))
    sim.refuse_resume = True
    clear()
    sim.step('JKS_RESUME')
    if st['pause_reason'] != 'manual' or sim.idle != cfg['pause_idle_timeout'] or '_JKS_PAUSE_COOL' not in sim.timers or st['jks_resuming']:
        err('[Safety] a refused resume forgot the pause: %s, idle %s, timers %s' % (st['pause_reason'], sim.idle, sorted(sim.timers)))
    sim.require('did not resume', 'says it is still paused')
    sim.refuse_resume = False
    sim.fire('_JKS_PAUSE_COOL')
    clear()
    sim.step('JKS_RESUME')
    heat, wait, go = at('SET_HEATER_TEMPERATURE HEATER=extruder TARGET=200'), at('TEMPERATURE_WAIT SENSOR=extruder MINIMUM=198'), at('RESUME VELOCITY')
    if not 0 <= heat < wait < go:
        err('[Safety] resume must heat, wait, then go on: %s %s %s' % (heat, wait, go))
    if '_JKS_PAUSE_COOL' in sim.timers or sim.idle != 700.0 or st['pause_reason']:
        err('[Safety] after a resume: timers %s, idle %s, reason %r' % (sorted(sim.timers), sim.idle, st['pause_reason']))

    # a layer with a pause and a new speed: the pause has to come last, or Resume undoes the speed
    p['gcode_macro _JKS_LAYERS']['actions'] = {7: ['JKS_PAUSE REASON=layer', 'M220 S80']}
    clear()
    sim.step('_JKS_LAYER_RUN LAYER=7')
    if not 0 <= at('M220 S80') < at('PAUSE', at('M220 S80')) or not p['pause_resume']['is_paused'] or at('JKS_PAUSE') < at('M220 S80'):
        err('[Safety] the layer pause ran before the speed change')
    p['gcode_macro _JKS_LAYERS'].update(actions={}, pause_next=True)
    sim.step('JKS_RESUME')
    sim.step('_JKS_LAYER_RUN LAYER=8')
    if not p['pause_resume']['is_paused'] or p['gcode_macro _JKS_LAYERS']['pause_next']:
        err('[Safety] pause at the next layer did not pause')
    sim.step('JKS_CANCEL_PRINT')

    # ---- Happy Hare's first load failed and the nozzle has cooled: Try again heats it first
    st.update(stage='mmu_load', holding=True, phase='starting')
    ext['target'] = 0.0
    sim.timers['_JKS_PAUSE_COOL'] = 100
    clear()
    sim.step('_JKS_MMU_RETRY')
    heat, wait, go = at('TARGET=210'), at('TEMPERATURE_WAIT SENSOR=extruder MINIMUM=208'), at('MMU_CHANGE_TOOL TOOL=0')
    if not 0 <= heat < wait < go or '_JKS_PAUSE_COOL' in sim.timers:
        err('[Safety] MMU retry must heat, wait, then load: %s %s %s' % (heat, wait, go))
    sim.step('JKS_CANCEL_PRINT')

    # ---- limits
    sv['jks_shaper_auto'] = {'accel': 5000}
    sv['jks_speed_use'] = {'v': 250, 'a': 4500}
    clear()
    sim.step('_JKS_SHAPER_CAP')
    sim.require('max_accel is 4500, already within', 'your own limit counts, not printer.cfg')
    sv['jks_shaper_auto'] = {'accel': 3050}
    clear()
    sim.step('_JKS_SHAPER_CAP')
    sim.require('Set max_accel to 3000|_JKS_SPEED_USE V=250 A=3000', 'lowers the limit that is in use')
    clear()
    sim.step('_JKS_CAL_LIMITS_RESET')
    if not any(l.startswith('SET_VELOCITY_LIMIT VELOCITY=250 ACCEL=4500') for l in sim.log):
        err('[Safety] limits reset ignores your own limits: %s' % sim.log[-3:])
    p['gcode_macro _JKS_SPEED_AUTO']['running'] = True
    clear()
    sim.step('_JKS_SPEED_AUTO_STOP')
    if not any(l.startswith('SET_VELOCITY_LIMIT VELOCITY=250 ACCEL=4500') for l in sim.log):
        err('[Safety] stopping the speed test leaves its limits on')


def scenario_setup_nosv(macros, delayed):
    s = {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75},
         'pause_resume': {}}
    p = printer_base(s)
    p['print_stats']['state'] = 'standby'
    sim = Sim(macros, delayed, p, 'SetupNoSV')
    sim.step('_JKS_DETECT')
    sim.step('JKS_SETUP')
    sim.require('[save_variables]', 'welcome says save_variables is missing')
    sim.step('_JKS_SETUP_NEXT FROM=welcome')
    sim.require('Setup - Orca G-code', 'no save_variables goes straight to the G-code')
    sim.step('_JKS_SETUP_NEXT FROM=slicer')
    sim.require('Setup done', 'still finishes')


def check_chamber_aliases():
    """slicer_aliases_no_chamber.cfg must leave M141 / M191 to the printer's firmware; slicer_aliases.cfg must not."""
    def names(fn):
        lines = []
        read_cfg(os.path.join(ROOT, 'jks', 'aliases', fn), lines, set())
        return set(re.findall(r'^\[gcode_macro (\S+)\]', '\n'.join(lines), re.M))
    full, less = names('slicer_aliases.cfg'), names('slicer_aliases_no_chamber.cfg')
    if full - less != {'M141', 'M191'} or less - full or len(less) < 8:
        err('slicer aliases: full %s, no chamber %s' % (sorted(full), sorted(less)))


def main():
    check_chamber_aliases()
    cp = load()
    macros, delayed = build(cp)
    user = [os.path.join(ROOT, 'jks', 'aliases', 'print_aliases.cfg'),
            os.path.join(ROOT, 'jks', 'aliases', 'toolhead_aliases.cfg'),
            os.path.join(ROOT, 'jks', 'aliases', 'slicer_aliases.cfg'),
            os.path.join(ROOT, 'jks', 'aliases', 'scaling_aliases.cfg')]
    m2, d2 = build(load(user))
    crossref(m2, d2)
    print('Loaded %d macros, %d delayed_gcode.' % (len(macros), len(delayed)))
    import subprocess
    if subprocess.call([sys.executable, os.path.join(ROOT, 'tools', 'make_test_files.py'), '--check']):
        err('test_files/ is out of date')
    for fn in (scenario_safety, scenario_limits, scenario_chris, scenario_happy_hare, scenario_cal, scenario_cal_more, scenario_cal_tune, scenario_dry, scenario_purge, scenario_wear, scenario_swaps, scenario_flow_guard, scenario_print_start, scenario_smart_soak, scenario_soak_places, scenario_soak_count, scenario_orca_boxes, scenario_soak_wait, scenario_speed_auto, scenario_size, scenario_belts, scenario_shaper, scenario_cal_order, scenario_larry, scenario_delta, scenario_tools, scenario_extras, scenario_other_mmus, scenario_cooldown, scenario_motors, scenario_help, scenario_bug_report, scenario_engine, scenario_speed, scenario_setup, scenario_setup_nosv, scenario_slicer, scenario_stl, scenario_drift, scenario_scanner, scenario_bdsensor, scenario_faulty_region, scenario_test_list, scenario_probe_xy, scenario_mmu_tests, scenario_mmu_cal, scenario_first_check):
        m, d = build(load())
        try:
            fn(m, d)
        except AssertionError as e:
            err('%s: %s' % (fn.__name__, e))
        print('ran', fn.__name__)
        RAN.append(fn.__name__)
    m, d = build(load(user))
    try:
        scenario_layers(m, d)
    except AssertionError as e:
        err('scenario_layers: %s' % e)
    print('ran scenario_layers')
    RAN.append('scenario_layers')
    m, d = build(load(user))
    try:
        scenario_yumi_ideas(m, d)
    except AssertionError as e:
        err('scenario_yumi_ideas: %s' % e)
    print('ran scenario_yumi_ideas')
    RAN.append('scenario_yumi_ideas')
    m, d = build(load(user + [os.path.join(ROOT, 'jks', 'aliases', 'beeper_aliases.cfg')]))
    try:
        scenario_km_extras(m, d)
    except AssertionError as e:
        err('scenario_km_extras: %s' % e)
    print('ran scenario_km_extras')
    RAN.append('scenario_km_extras')
    # every scenario has to have run, and as many commands as last time (see check_guard.py)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import check_guard
    ran = set(RAN)
    for name in sorted(n for n in globals() if n.startswith('scenario_') and callable(globals()[n])):
        if name not in ran:
            err('%s is never run - add it to the list in main()' % name)
    for prob in check_guard.structure(os.path.abspath(__file__), lambda n: n.startswith('scenario_')):
        err(prob)
    check_guard.finish('check_jks', STEPS[0], 'simulated commands in %d scenarios' % len(ran), ERRORS)


if __name__ == '__main__':
    main()
