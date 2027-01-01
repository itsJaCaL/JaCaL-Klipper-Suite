#!/usr/bin/env python3
"""JKS Engine - the Python half of the JaCaL Klipper Suite.

A small service that talks to Moonraker over its websocket. It never
touches Klipper's or Moonraker's folders, so if it stops, the printer
carries on with JKS Macro. Run it on the printer's own host, or on any
computer on the same network (one Engine can look after many printers).

  python3 jks_engine.py                      # printers from jks_engine.cfg
  python3 jks_engine.py --printer 192.168.1.20
  python3 jks_engine.py --printer larry=192.168.1.20:7125 --printer chris=192.168.1.21

Python 3.7 or newer, standard library only (nothing to pip install).
"""

import argparse
import asyncio
import base64
import configparser
import datetime
import difflib
import errno
import fnmatch
import hashlib
import http.client
import json
import os
import posixpath
import random
import math
import re
import shutil
import signal
import socket
import struct
import sys
import time
import urllib.parse
import urllib.request
import zlib

import jks_brim
import jks_convert
import jks_page
import jks_slicer

VERSION = '0.6.15'
FEATURES = ['typo', 'crash', 'slicer', 'diagnostics', 'swaps', 'speed_test', 'cfg_write', 'measure', 'belts', 'plugins', 'shaper', 'shaper_axis', 'speed_curve', 'slice_stl', 'change_file', 'add_brim']  # every printer; 'spoolman' is added where Moonraker has Spoolman
HERE = os.path.dirname(os.path.abspath(__file__))
TEST_MACROS = ('gcode_macro _jks_cal', 'gcode_macro _jks_cal_soak', 'gcode_macro _jks_cal_drift', 'gcode_macro _jks_speed_auto')   # their 'running' says a test is on


def klipper_socket(config, proc='/proc'):
    """The socket of the Klipper on this computer that runs this printer.cfg (klippy.py ... -a SOCKET), or ''."""
    want = posixpath.normpath(config)       # a Sonic Pad starts Klipper with /mnt/UDISK//printer_config
    for d in os.listdir(proc) if os.path.isdir(proc) else []:
        try:
            with open('%s/%s/cmdline' % (proc, d), 'rb') as f:
                args = f.read().decode('utf-8', 'replace').split('\0')
        except OSError:                     # not a program, or it just ended
            continue
        if any(a.endswith('/klippy.py') for a in args) and any(posixpath.normpath(a) == want for a in args if a) and '-a' in args[:-1]:
            return args[args.index('-a') + 1]
    return ''


def log(name, msg):
    line = '%s [%s] %s' % (time.strftime('%H:%M:%S'), name, msg)
    try:
        print(line, flush=True)
    except UnicodeEncodeError:          # a name this console can't show must not stop anything
        print(line.encode('ascii', 'backslashreplace').decode('ascii'), flush=True)


# ------------------------------------------------------------- websocket
SILENCE = 60            # seconds without a word from Moonraker before Engine asks if it is still there
SLICE_WAIT = 10         # seconds between looks while a print runs
SLICE_MAX = 2700        # seconds one STL may take, on a slow pad


class WsClosed(Exception):
    pass


class WebSocket:
    """Just enough RFC 6455 for one client talking to Moonraker."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.lock = asyncio.Lock()

    @classmethod
    async def connect(cls, host, port, path='/websocket', timeout=10):
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ('GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
               'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n' % (path, host, port, key))
        writer.write(req.encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), timeout)
        lines = head.decode('latin-1').split('\r\n')
        if ' 101 ' not in lines[0] + ' ':
            writer.close()
            raise ConnectionError('websocket refused: %s' % lines[0])
        want = base64.b64encode(hashlib.sha1(
            (key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        got = [l.split(':', 1)[1].strip() for l in lines if l.lower().startswith('sec-websocket-accept:')]
        if got and got[0] != want:
            writer.close()
            raise ConnectionError('websocket handshake did not match')
        return cls(reader, writer)

    async def _send_frame(self, opcode, data):
        head = bytes([0x80 | opcode])
        n = len(data)
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack('!H', n)
        else:
            head += bytes([0x80 | 127]) + struct.pack('!Q', n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        async with self.lock:
            self.writer.write(head + mask + body)
            await self.writer.drain()

    async def send(self, text):
        await self._send_frame(0x1, text.encode('utf-8'))

    async def ping(self):
        await self._send_frame(0x9, b'jks')

    async def recv(self):
        try:
            return await self._recv()
        except (asyncio.IncompleteReadError, ConnectionError):
            raise WsClosed()

    async def _recv(self):
        parts, first_op = [], None
        while True:
            b1, b2 = await self.reader.readexactly(2)
            fin, op, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack('!H', await self.reader.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack('!Q', await self.reader.readexactly(8))[0]
            mask = await self.reader.readexactly(4) if b2 & 0x80 else None
            data = await self.reader.readexactly(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 0x8:
                raise WsClosed()
            if op == 0x9:
                await self._send_frame(0xA, data)
                continue
            if op == 0xA:
                return ''                       # an answer to ping(): still there
            if op != 0x0:
                first_op, parts = op, []
            parts.append(data)
            if fin:
                msg = b''.join(parts)
                return msg.decode('utf-8', 'replace') if first_op == 0x1 else msg

    async def close(self):
        try:
            await self._send_frame(0x8, b'')
        except Exception:
            pass
        self.writer.close()


# ------------------------------------------------------------- crash rules
# (pattern, explanation). {1}, {2} are the pattern's groups. First match wins,
# so the most specific rules come first.
CRASH_RULES = [
    (r'Shutdown due to webhooks request|Emergency stop',
     'Someone pressed emergency stop (M112). Nothing is broken: run FIRMWARE_RESTART.'),
    (r"TMC '([^']+)' reports error:.*uv_cp=1",
     "The driver for {1} saw its motor power drop (undervoltage). Check that motor's power "
     "supply, plug and wiring - on an MMU it is often the MMU's own power lead. Then FIRMWARE_RESTART."),
    (r"TMC '([^']+)' reports error:.*\bot=1",
     'The driver for {1} overheated and switched off. Lower its run_current or give the drivers a fan.'),
    (r"TMC '([^']+)' reports error:.*s2g|TMC '([^']+)' reports error:.*s2vs",
     'The driver for {1} saw a short. Turn the printer off and check the motor wires and plug '
     'for that motor - a pinched or loose wire is the usual cause.'),
    (r"TMC '([^']+)' reports error:.*reset=1",
     'The driver for {1} reset by itself - usually a power dip or a loose motor power plug. '
     'Check the supply and the board power wiring.'),
    (r"Unable to read tmc uart '([^']+)'|TMC ([^ ]+) failed to init",
     'Klipper could not talk to the driver for {1}. Check the driver is seated, the board has '
     'motor power (not just USB), and the uart_pin / cs_pin for that driver.'),
    (r"Lost communication with MCU '([^']+)'",
     "Klipper lost contact with the '{1}' board. Check its USB or CAN cable and its power. On CAN "
     "check the termination and bus speed. A loose plug or a USB port going to sleep can do this."),
    (r'Communication timeout during homing',
     'A board answered too slowly while homing. This is common with CAN toolheads: check the CAN '
     'cable, termination and bitrate, and keep other USB traffic (cameras) off that hub.'),
    (r'Timer too close',
     'The printer host or a board fell behind. Usually the host is overloaded (camera, timelapse, '
     'big mesh) or a USB cable is poor. Try again with the camera off; use a short shielded cable.'),
    (r'Rescheduled timer in the past|Stepper too far in past|Missed scheduling of next',
     'A board could not keep up. Usually too many microsteps for the speed, or the host is '
     'overloaded. Lower microsteps or max speed, or turn the camera off.'),
    (r"ADC out of range|MCU '([^']+)' shutdown: ADC",
     'A temperature sensor read out of range: unplugged, broken or shorted thermistor wire, or the '
     'heater went past its min_temp / max_temp. Check the thermistor plug on the hotend and bed.'),
    (r'Heater (\w+) not heating at expected rate',
     'Heater {1} did not warm up as fast as expected. Check the heater cartridge and thermistor are '
     'seated, the plug is tight, and a part fan or draught is not cooling it. Then run PID_CALIBRATE.'),
    (r'Heater (\w+) not heating|verify_heater',
     'Heater {1} failed its safety check. Check the heater and thermistor wiring before printing again.'),
    (r'Probe triggered prior to movement',
     'The probe was already triggered before it moved. Check the probe is deployed and wired, and that '
     'the sensor pin has the right ! or ^ in the config.'),
    (r'No trigger on (\w+) after full movement',
     '{1} did not trigger while homing. Check the endstop or sensorless homing settings and that the '
     'axis is not blocked.'),
    (r'Endstop (\w+) still triggered after retract',
     'Endstop {1} stayed triggered after backing off. Check the endstop wiring, or raise homing_retract_dist.'),
    (r'Move exceeds maximum extrusion',
     'The slicer asked for a very large extrusion. Check the filament diameter and extrusion width in the '
     'slicer, or raise max_extrude_cross_section if it is a purge line.'),
    (r'Move out of range',
     'A move went past the printer limits. Check the bed size in the slicer, and home before printing.'),
    (r'Pin \'?([^\' ]+)\'? used multiple times',
     'Pin {1} is used by two config sections. Each pin can only be used once.'),
    (r"Unknown pin chip name '([^']+)'",
     "The config names a board '{1}' that has no [mcu {1}] section."),
    (r"Option '([^']+)' in section '([^']+)' must be specified",
     "The config section [{2}] needs a '{1}:' line."),
    (r"Option '([^']+)' is not valid in section '([^']+)'",
     "'{1}' is not a setting Klipper knows in [{2}]. It may be a typo, or from another Klipper version."),
    (r"Section '([^']+)' is not a valid config section",
     "Klipper does not know a section called [{1}]. It may need a plugin installed, or it is a typo."),
    (r"Unknown config object '([^']+)'",
     "Klipper does not know a section called [{1}]. It may need a plugin installed, or it is a typo."),
    (r'Unable to open (?:serial|port|CAN)|Unable to connect|Serial connection closed',
     "Klipper could not reach a board. Check the [mcu] serial: path (ls /dev/serial/by-id/*) or the "
     "canbus_uuid, and that the board has power."),
    (r'MCU Protocol error|older version of the firmware|firmware version',
     'A board runs a different Klipper version than the host. Rebuild and flash the board firmware '
     'to match the host.'),
    (r'Unable to parse option|unable to parse',
     'A config value could not be read. Look for a typo, a missing number or a stray character.'),
    (r'Shutdown due to|MCU \'([^\']+)\' shutdown: (.+)',
     'Klipper shut down ({2}). The lines below from klippy.log show what happened just before.'),
]


def explain(text):
    for pat, msg in CRASH_RULES:
        mo = re.search(pat, text, re.I | re.S)
        if mo:
            # {1} {2} are the first groups that matched (alternatives leave some empty)
            vals = ['?'] + [g for g in mo.groups() if g] + ['?'] * 3
            return msg.replace('{1}', vals[1]).replace('{2}', vals[2])
    return None


# ------------------------------------------------------------- spools
# Material families JKS knows. Order matters: PETG before PET, PCTG before PC, PLA before PA.
FAMILIES = ['PETG', 'PCTG', 'PLA', 'ABS', 'ASA', 'HIPS', 'PVA', 'TPU', 'PC', 'PA']


def material_family(material):
    """'PLA+' -> 'PLA', 'PLA Pro' -> 'PLA', 'PA12-CF' -> 'PA-CF', 'Nylon' -> 'PA'."""
    u = (material or '').upper().replace('NYLON', 'PA')
    base = next((f for f in FAMILIES if re.search(r'(?<![A-Z])' + f + r'(?![A-Z])', u)), None)
    if not base:
        return ''
    return base + '-CF' if re.search(r'(?<![A-Z])CF(?![A-Z])|CARBON', u) else base


def used_materials(meta):
    """The filament types a print really uses. Orca lists every filament in the project
    ('["PLA", "ABS", "PLA"]'), so only the tools the file uses count."""
    raw = (meta or {}).get('filament_type') or ''
    try:
        types = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith('[') else raw
    except ValueError:
        types = raw
    if isinstance(types, str):
        types = types.strip().strip('[]').replace(';', ',').split(',')
    types = [str(t).strip().strip('"\'') for t in types]
    used = [int(t) for t in (meta.get('referenced_tools') or []) if str(t).isdigit()] if meta else []
    if not used and meta:
        used = [i for i, g in enumerate(meta.get('filament_weights') or []) if float(g or 0) > 0]
    picked = [types[i] for i in used if i < len(types)] or types
    return list(dict.fromkeys(t for t in picked if t))


def grams_per_mm(spool):
    f = spool.get('filament') or {}
    d = float(f.get('diameter') or 1.75)
    rho = float(f.get('density') or 1.24)
    return rho * 3.14159265 * (d / 2.0) ** 2 / 1000.0


def spool_label(spool):
    f = spool.get('filament') or {}
    vendor = (f.get('vendor') or {}).get('name') or ''
    return ('#%s %s %s' % (spool.get('id'), vendor, f.get('name') or f.get('material') or '')).replace('  ', ' ').strip()


def filament_check(meta, used_mm, spool):
    """What is left to print against what is left on the spool.
    Returns (short_mm, need_mm, left_mm) or None when there isn't enough to go on."""
    total = float((meta or {}).get('filament_total') or 0)
    if total <= 0 or not spool or spool.get('remaining_length') is None:
        return None
    need = max(total - float(used_mm or 0), 0.0)
    left = float(spool['remaining_length'])
    return need - left, need, left


def clean(text):
    """Text that is safe inside a G-code MSG="..." / LABEL="..." value."""
    return re.sub(r'[\x00-\x1f\x7f]+', ' ', re.sub(r'[#;*"\\|]', '', str(text or ''))).strip()


# ------------------------------------------------------------- slicer settings
# Slicers save their settings as "; key = value" lines at the end of the file (Orca, Prusa,
# SuperSlicer, Bambu Studio). Each box has an Orca name and a Prusa name.
SLICER_BOXES = [
    ('start', 'Machine start G-code', ('machine_start_gcode', 'start_gcode')),
    ('before', 'Before layer change G-code', ('before_layer_change_gcode', 'before_layer_gcode')),
    ('after', 'After layer change G-code', ('layer_change_gcode', 'layer_gcode')),
    ('end', 'Machine end G-code', ('machine_end_gcode', 'end_gcode')),
    ('change', 'Change filament G-code', ('change_filament_gcode', 'color_change_gcode')),
]
HEAD_BYTES = 512 * 1024     # thumbnails can fill the first 100-300 KB
TAIL_BYTES = 160 * 1024     # Orca's settings block is about 40-80 KB


def slicer_settings(tail):
    """The '; key = value' settings a slicer saves at the end of the file."""
    out = {}
    for mo in re.finditer(r'^; ([A-Za-z0-9_]+) = (.*)$', tail, re.M):
        out[mo.group(1)] = mo.group(2)
    return out


def gcode_lines(text):
    """(command, whole line) for each line of G-code, comments cut off."""
    for raw in text.splitlines():
        line = raw.split(';', 1)[0].strip()
        if line:
            yield line.split()[0].upper(), line


def box_commands(text):
    """Macro names a slicer box calls, without slicer templates ({if ...}, [layer_num]) or G/M/T codes."""
    for cmd, line in gcode_lines(text.replace('\\n', '\n')):
        if cmd[0] in '{[' or re.match(r'^[GMTD]\d', cmd) or not re.match(r'^[A-Z_][A-Z0-9_]*$', cmd):
            continue
        yield cmd


def gcode_params(line):
    return {k.upper(): v.strip('"') for k, v in re.findall(r'(\w+)=("[^"]*"|\S+)', line)}


# Slicer settings that come from a JKS calibration: (saved key, slicer keys, allowed
# difference, takes a % value, what the slicer calls it, unit)
CAL_TIPS = [
    ('bridge_flow', ['bridge_flow', 'bridge_flow_ratio'], 0.02, False, 'Bridge flow ratio', ''),
    ('bridge_speed', ['bridge_speed'], 2, False, 'Bridge speed', ' mm/s'),
    ('shrink', ['filament_shrink'], 0.1, True, 'Shrinkage (XY)', '%'),
    ('elephant_foot', ['elefant_foot_compensation'], 0.03, False, 'Elephant foot compensation', ' mm'),
    ('hole_comp', ['xy_hole_compensation'], 0.03, False, 'X-Y hole compensation', ' mm'),
    ('ironing_flow', ['ironing_flow', 'ironing_flowrate'], 2, True, 'Ironing flow', '%'),
    ('overhang_fan', ['overhang_fan_speed'], 5, False, 'Overhang fan speed', '%'),
    ('min_layer_time', ['slow_down_layer_time', 'slowdown_below_layer_time'], 0.5, False, 'Layer time (slow down)', ' s'),
    ('diameter', ['filament_diameter'], 0.01, False, 'Filament diameter', ' mm'),
]


def for_tool(value, tool):
    """One filament's value from a slicer list (1.2,1.3 or PLA;PETG). A single value is for all."""
    vals = str(value).replace(';', ',').split(',')
    return vals[tool if tool < len(vals) else 0].strip()


def first_tool(head):
    """INITIAL_TOOL from the start line: whose filament settings count."""
    for cmd, line in gcode_lines(head):
        if 'PRINT_START' in cmd or cmd == 'START_PRINT':
            t = gcode_params(line).get('INITIAL_TOOL', '')
            return int(t) if t.isdigit() else 0
    return 0


def calibration_tips(cfg, saved, tool=0, check_temp=True):
    """Compare the file's slicer settings with the JKS calibration results saved for its
    material (save_variables). tool: the first filament the print uses. check_temp: off when
    Dynamic Flow Temp wrote the temperatures, or Macro says it itself at print start."""
    mat = for_tool(cfg.get('filament_type') or '', tool).upper()
    if not mat:
        return []
    pre = 'jks_cal_' + mat.lower().replace('-', '_').replace(' ', '_') + '_'

    def num(v, pct=False):
        v = for_tool(v, tool)
        if pct and v.endswith('%'):
            v = v[:-1]
        try:
            return float(v)
        except ValueError:
            return None        # 150% where a number belongs, nil...
    tips = []
    for key, names, tol, pct, label, unit in CAL_TIPS:
        want = saved.get(pre + key)
        have = None
        for n in names:
            if n in cfg:
                have = num(cfg[n], pct)
                break
        if key == 'min_layer_time' and str(cfg.get('slow_down_for_layer_cooling', '1')).split(',')[0].strip() == '0':
            have = 0.0         # slowing down is switched off
        if have is None or want is None or abs(have - float(want)) <= tol + 1e-9:
            continue
        tips.append('%s is %g%s in this file, but your JKS test for %s picked %g%s.'
                    % (label, have, unit, mat, float(want), unit))
    # The slicer's own pressure advance or retraction overrides what JKS sets at print start.
    pa = saved.get(pre + 'pa')
    if pa is not None and str(cfg.get('enable_pressure_advance', '0')).split(',')[0].strip() == '1':
        have = num(cfg.get('pressure_advance', ''))
        if have is not None and abs(have - float(pa)) > 0.002:
            tips.append('This file sets pressure advance %g itself, which replaces the %g your JKS test '
                        'picked for %s. Turn off Enable pressure advance in the Orca filament profile, '
                        'or set it to %g.' % (have, float(pa), mat, float(pa)))
    # JKS multiplies the file's flow by the saved one at print start (M221), so they add up.
    flow = saved.get(pre + 'flow')
    ratios = [num(cfg[k]) for k in ('filament_flow_ratio', 'print_flow_ratio', 'extrusion_multiplier') if k in cfg]
    if flow is not None and ratios and None not in ratios:
        have = 1.0
        for r in ratios:
            have *= r
        if abs(have - 1) > 0.005:
            tips.append('%s: this file has a flow ratio of %g, and JKS sets %g%% for %s at print '
                        'start, so it prints at %.1f%%. Set the flow ratio to 1 in the slicer to get what your JKS test picked.'
                        % ('Flow is corrected twice' if abs(float(flow) - 1) > 0.005 else 'Flow is not what your test picked',
                           round(have, 4), round(float(flow) * 100, 1), mat, have * float(flow) * 100))
    # The most the hotend can melt: the material's own test, or the limit set for the nozzle.
    limits = [(float(saved[k]), what) for k, what in ((pre + 'max_flow', 'your JKS max flow test for ' + mat),
                                                      ('jks_nozzle_max_flow', 'the max flow set for your nozzle'))
              if float(saved.get(k) or 0) > 0]
    speed = num(cfg.get('filament_max_volumetric_speed', ''))
    if limits and speed is not None:
        most, what = min(limits)
        if speed <= 0 or speed > most + 0.05:
            tips.append('Max volumetric speed is %s in this file, but %s is %g mm3/s. Set it to about %.0f in the '
                        'filament profile, or fast parts can come out thin.'
                        % ('%g mm3/s' % speed if speed > 0 else 'off', what, most, most * 0.85))
    temp = saved.get(pre + 'temp')
    if check_temp and temp is not None:
        have = num(cfg.get('nozzle_temperature', cfg.get('temperature', '')))
        if have is not None and abs(have - float(temp)) >= 5:
            tips.append('Nozzle temperature is %gC in this file, but your JKS temperature tower for %s picked %gC.'
                        % (have, mat, float(temp)))
    rs = saved.get(pre + 'retract_speed')
    if rs is not None and str(cfg.get('use_firmware_retraction', '0')).strip() != '1':
        have = num(cfg.get('filament_retraction_speed', ''))
        have = have if have is not None else num(cfg.get('retraction_speed', ''))
        if have is not None and abs(have - float(rs)) >= 3:
            tips.append('Retraction speed is %g mm/s in this file, but your JKS test for %s picked %g mm/s.'
                        % (have, mat, float(rs)))
    return tips


def read_slicer(head, tail, commands, sections, aliases):
    """Check what a sliced file does against what JKS needs.
    commands: G-code commands the printer knows (upper case). sections: printer.cfg section
    names (lower case). aliases: the JKS print aliases (START_PRINT, PRINT_END...) are on.
    Returns {'slicer', 'start', 'bad': [...], 'tips': [...], 'ok'}."""
    for cmd, line in gcode_lines(head):     # a JKS test file: JKS draws it, no slicer involved
        if cmd.startswith('_JKS_CAL_') and re.search(r'\bFILE=1\b', line, re.I):
            return {'slicer': 'JKS test', 'start': line, 'bad': [], 'tips': [], 'ok': True}
        break
    cfg = slicer_settings(tail)
    boxes = {}
    for key, label, names in SLICER_BOXES:
        for n in names:
            if n in cfg:
                boxes[key] = cfg[n].replace('\\n', '\n')
                break
    mo = re.search(r'generated (?:by|with) ([A-Za-z_ ]+?)[ -]+v?\d', head[:4000], re.I)
    slicer = mo.group(1).strip() if mo else ''
    bad, tips = [], []
    starts = ['_JKS_PRINT_START'] + (['START_PRINT', 'PRINT_START'] if aliases else [])
    ends = ['_JKS_PRINT_END'] + (['END_PRINT', 'PRINT_END'] if aliases else [])
    start_line = None
    for cmd, line in gcode_lines(head):
        if cmd in starts:
            start_line = line
            break
    if start_line is None:
        other = [c for c, _l in gcode_lines(boxes.get('start', ''))
                 if c in ('START_PRINT', 'PRINT_START', 'PRINT_START_SET') or 'PRINT_START' in c]
        if other:
            bad.append('The start G-code calls %s instead of _JKS_PRINT_START, so the JKS start '
                       '(heating, mesh, purge, checks) does not run.%s'
                       % (other[0], ' Turn on the JKS print aliases, or paste the JKS start line.'
                          if other[0] in ('START_PRINT', 'PRINT_START') else
                          ' Replace the start and end G-code with the JKS ones (JKS_SETUP shows them).'))
        else:
            bad.append('The start G-code never calls _JKS_PRINT_START, so the JKS start '
                       '(heating, mesh, purge, checks) does not run.')
    else:
        p = gcode_params(start_line)
        unfilled = sorted(k for k, v in p.items() if re.search(r'[\[\]{}]', v))
        if unfilled:
            bad.append('%s left %s unfilled. That start line is written for Orca - use the names your slicer knows.'
                       % (slicer or 'The slicer', ', '.join(unfilled)))
        if not ({'EXTRUDER_TEMP', 'EXTRUDER'} & set(p)):
            bad.append('The start line has no EXTRUDER_TEMP, so JKS guesses the nozzle temperature from the material.')
        if not ({'BED_TEMP', 'BED'} & set(p)):
            bad.append('The start line has no BED_TEMP, so JKS guesses the bed temperature from the material.')
        if not ({'FILAMENT_TYPE', 'MATERIAL'} & set(p)):
            tips.append('Add FILAMENT_TYPE=[filament_type] to the start line so JKS can check the loaded material.')
        if 'NOZZLE_DIAMETER' not in p:
            tips.append('Add NOZZLE_DIAMETER=[nozzle_diameter] to the start line so JKS can check the nozzle.')
        if 'bed_mesh' in sections and not ('MESH_MIN' in p and 'MESH_MAX' in p):
            tips.append('Add MESH_MIN / MESH_MAX to the start line so JKS meshes only under the print.')
        waits = sum(1 for c, _l in gcode_lines(head) if c == '_JKS_START_WAIT')
        if p.get('WAIT') == '1' and waits < 2:
            bad.append('The start line has WAIT=1 but not the two _JKS_START_WAIT lines under it, so the print would not '
                       'wait for the heat soak. Add both lines, or take WAIT=1 off.')
        elif p.get('WAIT') != '1':
            tips.append('Add WAIT=1 to the start line and two _JKS_START_WAIT lines under it, so a heat soak waits '
                        'without pausing the print (JKS_SETUP shows them).')
        if re.search(r'^SET_PRINT_STATS_INFO .*CURRENT_LAYER=', head, re.M | re.I) and 'TOTAL_LAYER=' not in head.upper():
            tips.append('Add SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count] as the last line of the start G-code. '
                        'Klipper ignores the layer number without it (JKS_SETUP shows it).')
    if 'before' in boxes:
        has_hook = '_JKS_LAYER_HOOK' in boxes['before'].upper() or '_JKS_LAYER_HOOK' in boxes.get('after', '').upper()
    else:
        has_hook = '_JKS_LAYER_HOOK' in head or not re.search(r'^;\s*(LAYER_CHANGE|LAYER:)', head, re.M)
    if not has_hook:
        tips.append('Before layer change G-code has no _JKS_LAYER_HOOK, so layer actions, pause at layer '
                    'and JKS_SPEED UNTIL= do not work.')
    if 'end' in boxes:
        has_end = any(c in ends for c, _l in gcode_lines(boxes['end']))
    else:
        has_end = any(c in ends for c, _l in gcode_lines(tail))
    if start_line is not None and not has_end:
        bad.append('The end G-code never calls _JKS_PRINT_END, so JKS does not park, cool down or tidy up after the print.')
    unknown = {}
    for key, label, names in SLICER_BOXES:
        if start_line is None and key in ('start', 'end'):
            continue        # those boxes get replaced whole, so their old commands don't matter
        for c in box_commands(boxes.get(key, '')):
            if c not in commands and c not in unknown:
                unknown[c] = label
    for c, label in sorted(unknown.items())[:4]:
        tips.append('%s calls %s, which this printer does not have - Klipper says Unknown command each time. Delete that line.'
                    % (label, c))
    if 'exclude_object' in sections and 'EXCLUDE_OBJECT_DEFINE' not in head:
        tips.append('Label objects is off (Others, G-code output), so with several parts on the bed you cannot skip one that fails.')
    if re.search(r'^G[23] ', head, re.M) and 'gcode_arcs' not in sections:
        bad.append('The file has arc moves (G2 / G3) but printer.cfg has no [gcode_arcs], so Klipper stops at the first one. '
                   'Turn off Arc fitting in the slicer, or add [gcode_arcs].')
    if re.search(r'^G1[01]\s*(;|$)', head, re.M) and 'firmware_retraction' not in sections:
        bad.append('The file uses firmware retraction (G10 / G11) but printer.cfg has no [firmware_retraction], so it '
                   'never retracts. Turn off Use firmware retraction in the slicer, or add [firmware_retraction].')
    return {'slicer': slicer, 'start': start_line is not None, 'bad': bad, 'tips': tips,
            'ok': start_line is not None and not bad}


def gcode_say_text(msg):
    # Klipper splits commands with shlex and stops at # ; *
    msg = msg.replace('\n', ' | ').replace('"', "'").replace('\\', '/')
    return re.sub(r'[#;*]', '', msg).strip()


# ------------------------------------------------------------- automatic speed test
def step_counts(line):
    """{'stepper_x': 1234, ...} from the mcu line of GET_POSITION, or {}."""
    mo = re.search(r'(?:^|\n)\W*mcu:([^\n]*)', line)
    return dict((k, int(v)) for k, v in re.findall(r'(stepper_[xy]):(-?\d+)', mo.group(1))) if mo else {}


def speed_steps(low, high, ratio=1.2, nice=1):
    """Tries from low to high, each about 20% more, always ending on high.
    nice: round every try to a multiple of this (10 for speeds, 100 for accelerations), so the
    numbers on screen read 2600 mm/s2, not 2563."""
    out = []
    while low < high * 0.95:
        x = int(-(-low // nice) * nice) if nice > 1 else int(round(low))   # rounded up: never under low
        if not out or x > out[-1]:
            out.append(x)
        low *= ratio
    top = int(high // nice * nice) if nice > 1 else int(high)
    return [x for x in out if x < top] + [top]


def speed_log_summary(recs):
    """Plain words for a speed test that never finished, from its log lines. '' if the last one did."""
    start = max((i for i, r in enumerate(recs) if r.get('kind') == 'start'), default=None)
    if start is None or any(r.get('kind') in ('done', 'reported') for r in recs[start:]):
        return ''
    tries = [r for r in recs[start:] if r.get('kind') == 'try']
    when = time.strftime('%d %b at %H:%M', time.localtime(recs[start].get('t', 0)))
    names = {'x': 'X motor', 'y': 'Y motor', 'a': 'motor A', 'b': 'motor B', 'all': 'final check', 'short': 'short-move check', 'infill': 'infill test', 'home': 'homing check'}
    if not tries:
        return 'The automatic speed test of %s stopped while it was homing, before anything fast.' % when
    last = tries[-1]
    best = {}
    for r in tries:
        if not r.get('lost') and r['path'] in ('x', 'y', 'a', 'b'):
            b = best.get(r['path'], (0, 0))
            best[r['path']] = (max(b[0], r['v']), max(b[1], r['a']))
    got = '; '.join('%s %d mm/s and %d mm/s2' % (names[p], v, a) for p, (v, a) in sorted(best.items()))
    return ('The automatic speed test of %s stopped before it finished (a power cut, restart or emergency stop). '
            'It had got to the %s at %d mm/s and %d mm/s2%s. Fastest with no lost steps so far: %s. '
            'Nothing was saved and the normal limits are back. Run it again from the start when you are ready.'
            % (when, names.get(last['path'], last['path']), last['v'], last['a'],
               ', which lost %.1f mm' % last['mm'] if last.get('lost') else '', got or 'none yet'))


# ------------------------------------------------------------- printer.cfg changes
# Only after two yes presses in Mainsail. The old line stays as a comment just above the new one,
# a full copy is saved next to the file first, and a Klipper that won't start gets the old file back.
SAVE_CONFIG_MARK = '#*# <'


def cfg_includes(text):
    return [m.group(1).strip() for m in re.finditer(r'(?m)^\[include\s+([^\]]+)\]', text)]


def find_section(files, root, section, read):
    """The files (in the order Klipper reads them) that have [section]. read(path) gives the text or None."""
    seen, found, todo = set(), [], [root]
    while todo:
        path = todo.pop(0)
        if path in seen:
            continue
        seen.add(path)
        text = read(path)
        if text is None:
            continue
        body = text.split(SAVE_CONFIG_MARK)[0]
        if re.search(r'(?m)^\[%s\]\s*$' % re.escape(section), body):
            found.append(path)
        here = os.path.dirname(path)
        for pat in cfg_includes(body):
            full = os.path.normpath(os.path.join(here, pat)).replace('\\', '/')
            todo.extend(sorted(f for f in files if fnmatch.fnmatchcase(f, full)) if any(c in full for c in '*?[') else [full])
    return found


def edit_section(text, section, new, note):
    """Set new = {option: value} in [section]. The old line is kept as a comment above. (text, [(option, old, new)])"""
    lines = text.split('\n')
    end_all = next((i for i, x in enumerate(lines) if x.startswith(SAVE_CONFIG_MARK)), len(lines))
    start = next((i for i, x in enumerate(lines[:end_all]) if re.match(r'^\[%s\]\s*$' % re.escape(section), x)), None)
    if start is None:
        raise ValueError('no [%s] section' % section)
    end = next((i for i in range(start + 1, end_all) if lines[i].startswith('[')), end_all)
    changes = []
    for opt, val in new.items():
        rx = re.compile(r'^%s\s*[:=]\s*(.*?)\s*$' % re.escape(opt), re.I)     # Klipper reads Max_Accel too
        at = next((i for i in range(start + 1, end) if rx.match(lines[i])), None)
        if at is None:                  # Klipper's default was in use: add it under the header
            lines[start + 1:start + 1] = ['# %s - added %s' % (note, opt), '%s: %s' % (opt, val)]
            changes.append((opt, None, val))
            end += 2
            continue
        old = re.split(r'\s[#;]', rx.match(lines[at]).group(1))[0].strip()
        if old == str(val):
            continue
        if at >= 2 and lines[at - 2].startswith('# JKS') and lines[at - 1].lstrip('#').lower().startswith(opt.lower()):
            lines[at] = '%s: %s' % (opt, val)          # changed by JKS before: keep the first old line
            lines[at - 2] = '# %s - %s, the line under this is how it was before JKS' % (note, opt)
        else:
            lines[at:at + 1] = ['# %s - %s, the line under this is how it was' % (note, opt), '#' + lines[at], '%s: %s' % (opt, val)]
            end += 2
        changes.append((opt, old, val))
    return '\n'.join(lines), changes


class Pick(str):
    """Why it can't slice yet, with the materials to choose from."""
    materials = ()

    @classmethod
    def of(cls, why, materials):
        p = cls(why)
        p.materials = tuple(materials)
        return p


def between(v, lo, hi, other):
    """v as a number when it makes sense, else other. Saved values and settings can be edited by hand."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return other
    return v if lo <= v <= hi else other


def bed_area(cfg, lo, hi):
    """([x, y, x, y], is it round) of the bed, from printer.cfg and how far the nozzle goes."""
    pr = cfg.get('printer') or {}
    round_bed = pr.get('kinematics') in ('delta', 'rotary_delta', 'polar', 'deltesian')
    # the nozzle can often go past the bed, and below 0. The bed mesh is where there surely is a bed.
    mesh = cfg.get('bed_mesh') or {}
    bed = [q if q < -30 else max(0.0, q) for q in lo[:2]] + [hi[0], hi[1]]      # far below 0: X0 Y0 is the middle
    if round_bed:
        r = float(pr.get('print_radius') or pr.get('delta_radius') or min(hi[0], hi[1]))
        bed = [-r, -r, r, r]
    elif mesh.get('mesh_min') and mesh.get('mesh_max'):
        a, b = mesh['mesh_min'], mesh['mesh_max']
        pad = 15                    # a mesh stays off the edge by about this much
        bed = [max(bed[0], a[0] - pad), max(bed[1], a[1] - pad), min(bed[2], b[0] + pad), min(bed[3], b[1] + pad)]
    return bed, round_bed


def slice_cfg(name, cfg, saved, st, db, pick=''):
    """Settings for the little slicer from what the printer and JKS know: (settings, '') or (None, what is missing).
    cfg: printer.cfg as Klipper read it. st: toolhead and mmu state. db: JKS materials. pick: the material the user chose.
    A name is no proof: PC and PA are normal words too. When it does not match what is loaded, the user picks."""
    words = [w.upper() for w in re.split(r'[^A-Za-z0-9-]+', os.path.splitext(os.path.basename(name))[0].replace('_', ' '))]
    mmu = st.get('mmu') or {}
    tool = None
    material = pick or next((w for w in words if w in db), '')
    if mmu.get('gate_status') is not None:
        tool = next((int(w[1:]) for w in words if re.match(r'T\d+$', w)), mmu.get('tool', -1))
        ttg = mmu.get('ttg_map') or []
        gates = mmu.get('gate_material') or []
        if tool in (None, -1):              # none selected: fine when only one gate holds what it should be
            want, there = material or str(saved.get('jks_material') or '').upper(), mmu['gate_status']
            fits = [t for t, g in enumerate(ttg) if g < min(len(gates), len(there)) and there[g] > 0
                    and str(gates[g] or '').upper().replace(' ', '-') == want]
            tool = fits[0] if want and len(fits) == 1 else -1
        if not 0 <= tool < len(ttg):
            return None, 'Select a tool first, or put it in the file name, like part_T2.stl.'
        in_gate = str(gates[ttg[tool]] if ttg[tool] < len(gates) else '').upper().replace(' ', '-')
        if material and in_gate and material != in_gate:
            return None, Pick.of('The file name says %s, but T%d holds %s.' % (material, tool, in_gate), [in_gate])
        material = material or in_gate
    loaded = str(saved.get('jks_material') or '').upper()
    if material and loaded and material != loaded and not pick and tool is None:
        return None, Pick.of('The file name says %s, but %s is loaded.' % (material, loaded), [loaded, material])
    material = material or loaded
    if not material:
        return None, 'JKS does not know what is loaded. Put it in the file name, like part_PETG.stl.'
    mat = db.get(material) or db.get(material.split('-')[0])
    if not isinstance(mat, dict):
        return None, 'JKS has no settings for %s.' % material
    pre = 'jks_cal_%s_' % material.lower().replace('-', '_')

    def cal(key):
        v = saved.get(pre + key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    e, th, pr = cfg.get('extruder') or {}, st.get('toolhead') or {}, cfg.get('printer') or {}
    lo, hi = th.get('axis_minimum') or [0, 0, 0], th.get('axis_maximum') or [220, 220, 250]
    bed, round_bed = bed_area(cfg, lo, hi)
    flow = between(cal('max_flow'), 0.5, 100, None)
    # what JKS_SPEED_TEST put to use, else printer.cfg. Not the toolhead: the last print may have turned that down.
    use = saved.get('jks_speed_use') if isinstance(saved.get('jks_speed_use'), dict) else {}
    most = between(use.get('a'), 50, 100000, between(pr.get('max_accel'), 50, 100000, between(th.get('max_accel'), 50, 100000, 3000.0)))
    shaper = saved.get('jks_shaper_auto') if isinstance(saved.get('jks_shaper_auto'), dict) else {}
    out = {'material': material, 'name': os.path.basename(name), 'tool': tool,
           'nozzle': between(saved.get('jks_nozzle'), 0.1, 2, between(e.get('nozzle_diameter'), 0.1, 2, 0.4)),
           'nozzle_type': re.sub(r'[^a-z_]', '', str(saved.get('jks_nozzle_type') or '')),
           'nozzle_temp': int(round(between(cal('temp'), 150, 500, between(mat.get('nozzle'), 150, 500, 210)))), 'bed_temp': int(between(mat.get('bed'), 0, 200, 0)),
           'chamber': int(between(mat.get('chamber'), 0, 120, 0)) if cfg.get('heater_generic chamber') else 0,
           'fan_min': between(mat.get('fan_min'), 0, 100, 100), 'fan_max': between(mat.get('fan_max'), 0, 100, 100),
           'max_flow': flow or min(between(mat.get('flow'), 1, 100, 10.0) * 0.7, 10.0),
           'retract': between(cal('retract'), 0, 15, None), 'retract_speed': between(cal('retract_speed'), 1, 200, None),
           'bridge_flow': between(cal('bridge_flow'), 0.3, 2, None),
           'bridge_speed': between(cal('bridge_speed'), 1, 300, None), 'min_layer_time': between(cal('min_layer_time'), 0, 120, None), 'shrink': cal('shrink'),
           'elephant_foot': cal('elephant_foot'), 'filament': between(e.get('filament_diameter'), 1, 3.2, 1.75),
           # corners stay sharp up to what the input shaper test said. Without a test 5000 is plenty.
           'accel': min(most, between(shaper.get('accel'), 500, 100000, 5000.0)), 'max_accel': most,
           'scv': between(saved.get('jks_scv'), 0.1, 50, between(pr.get('square_corner_velocity'), 0.1, 50, None)),
           'cruise': between(pr.get('minimum_cruise_ratio'), 0, 0.99, None), 'max_speed': between(use.get('v'), 10, 3000, between(pr.get('max_velocity'), 10, 3000, None)), 'bed': bed, 'round': round_bed, 'height': hi[2] - max(0.0, lo[2]),
           'supports': not {'NOSUPPORT', 'NOSUPPORTS'} & set(words)}
    colors = mmu.get('gate_color') or []
    if tool is not None and mmu['ttg_map'][tool] < len(colors) and re.match(r'[0-9A-Fa-f]{6}', str(colors[mmu['ttg_map'][tool]])):
        out['color'] = str(colors[mmu['ttg_map'][tool]])[:6].upper()
    if out['nozzle_temp'] > float(e.get('max_temp') or 999) - 5:
        return None, '%s needs %dC and this hotend stops at %s.' % (material, out['nozzle_temp'], e.get('max_temp'))
    return {k: v for k, v in out.items() if v is not None}, ''


# What the printer can't know: what the part is for. Numbers, as JKS_SLICE_NUMBERS saves them and the popup offers them.
SLICE_NUMS = [('walls', 'Walls', '%s', (1, 2, 3, 4, 5, 6, 8, 10)), ('infill', 'Infill', '%s%%', (0, 5, 10, 15, 20, 25, 30, 40, 50, 70, 100)),
              ('layer', 'Layer height', '%s mm', (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.75)),         # layer: parts of the nozzle
              ('brim', 'Brim', '%s mm', ('auto', 0, 3, 5, 8, 10, 15)), ('supports', 'Supports', '%s', ('auto', 'off')),
              ('copies', 'Copies', '%s', (1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20)), ('scale', 'Size', '%s%%', (25, 50, 75, 90, 100, 110, 125, 150, 200, 300, 2540))]
SLICE_ONCE = ('copies', 'scale')        # for one file, never kept for all of them
MODEL = re.compile(r'(^|/)(?![^/]*\.gcode\.3mf$)[^./][^/]*\.(stl|3mf)$', re.I)     # a .gcode.3mf was sliced already


def slice_number(key, value, nozzle=0.4):
    """A setting as the number that is used, None for automatic, or for anything that is no number."""
    if key == 'supports':
        return 'off' if str(value).lower() in ('0', 'off', 'false') else None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if isinstance(value, bool) or not -1e6 < v < 1e6:
        return None
    if key == 'layer':
        return round(min(max(v, 0.08, 0.2 * nozzle), max(0.08, 0.75 * nozzle)), 3)
    lo, hi = {'walls': (1, 10), 'infill': (0, 100), 'brim': (0, 20), 'copies': (1, jks_slicer.MAX_COPIES), 'scale': (1, 10000)}[key]
    return int(round(min(max(v, lo), hi)))


def slice_numbers(saved, chosen, nozzle=0.4):
    """{'walls': 4, ...}: what was picked for this STL, else what is saved for all of them. Automatic ones are left out."""
    saved = saved if isinstance(saved, dict) else {}
    out = {k: slice_number(k, chosen.get(k, None if k in SLICE_ONCE else saved.get(k)), nozzle) for k, _, _, _ in SLICE_NUMS}
    return {k: v for k, v in out.items() if v is not None}


def slice_show(numbers, nozzle=0.4):
    """{'walls': '4', 'infill': '15%', ...} for the popup."""
    normal = {'walls': 3, 'infill': 15, 'copies': 1, 'scale': 100, 'layer': round(nozzle * 0.5, 3)}
    normal.update(numbers)
    return {k: unit % normal[k] if k in normal else 'automatic' for k, _, unit, _ in SLICE_NUMS}


def slice_sets(cfg, numbers):
    """The slicer's settings with those numbers put in."""
    out = dict(cfg)
    out.update({k: numbers[k] for k in ('walls', 'layer', 'brim', 'copies', 'scale') if k in numbers})
    if 'infill' in numbers:
        out['infill'] = numbers['infill'] / 100.0
    if numbers.get('supports') == 'off':
        out['supports'] = False
    return out


def change_name(path, material):
    """part_PLA_2h.gcode -> part_PLA_2h_for_ABS.gcode, safe to put in a command. Another file never gets the same name."""
    name = os.path.splitext(path)[0]
    out = re.sub(r'[^A-Za-z0-9.-]+', '_', os.path.basename(name)).strip('_.-')[:60] or 'part'
    if out != name:
        out += '_%08x' % (zlib.crc32(path.encode('utf-8', 'surrogatepass')) & 0xffffffff)
    return '%s_for_%s.gcode' % (out, material)


def brim_name(path):
    """part.gcode -> part_brim.gcode, in the same way."""
    return change_name(path, 'x')[:-len('_for_x.gcode')] + '_brim.gcode'


def brim_cfg(width, st):
    """What jks_brim needs to know about the printer."""
    cfg, th = st['configfile']['settings'], st.get('toolhead') or {}
    lo, hi = th.get('axis_minimum') or [0, 0, 0], th.get('axis_maximum') or [220, 220, 250]
    bed, round_bed = bed_area(cfg, lo, hi)
    own = st.get('gcode_macro _JKS_SETTINGS') or {}
    edge, margin = between(own.get('edge_margin'), 0, 50, 5.0), between(own.get('purge_margin'), 0, 100, 10.0)
    nozzle = between((cfg.get('extruder') or {}).get('nozzle_diameter'), 0.1, 2, 0.4)
    return {'width': width, 'bed': bed, 'round': round_bed, 'edge': edge, 'margin': margin,
            'strip': lo[1] + edge + 8 * nozzle + 1 - bed[1]}                # the purge line: up to 4 lines of twice the nozzle


BRIMS = (3, 5, 8, 10, 15)       # mm, the buttons


def change_ways(st, saved, db, was=''):
    """[(button, material, tool)]: what a file can be changed to. With a filament changer: the gates that hold something."""
    mmu, old = st.get('mmu') or {}, re.split('[-,+ ]', was.upper())[0]
    if mmu.get('gate_status') is not None:
        out, gates, names = [], mmu.get('gate_material') or [], mmu.get('gate_filament_name') or []
        for t, g in enumerate(mmu.get('ttg_map') or []):
            m = str(gates[g] or '').upper().replace(' ', '-') if g < len(gates) else ''
            if g < len(mmu['gate_status']) and mmu['gate_status'][g] != 0 and re.match(r'[A-Z0-9+-]+$', m) and (m in db or m.split('-')[0] in db) and m.split('-')[0] != old:
                out.append(('T%d: %s%s' % (t, m, ' (%s)' % str(names[g])[:40] if g < len(names) and names[g] else ''), m, t))
        return out
    loaded = str(saved.get('jks_material') or '').upper()
    some = [m for m in [loaded, 'PLA', 'PETG', 'ABS', 'ASA', 'TPU'] if m in db and m.split('-')[0] != old]
    return [('%s%s' % (m, ', that is loaded' if m == loaded else ''), m, None) for m in dict.fromkeys(some)]


def change_cfg(material, tool, st, saved, db, was=''):
    """The numbers of the new material, for jks_convert: (settings, '') or (None, what is missing)."""
    cfg, missing = slice_cfg('part_T%d.stl' % tool if tool is not None else 'part.stl', st['configfile']['settings'], saved, st, db, material)
    if not cfg:
        return None, missing
    s = st['configfile']['settings']

    def cal(m, key):
        v = saved.get('jks_cal_%s_%s' % (m.lower().replace('-', '_'), key))
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None

    def usual(m):
        q = db.get(m) or db.get(m.split('-')[0]) or {}
        return between(q.get('flow'), 1, 100, 10.0)
    was, m = was.upper().replace(' ', '-'), cfg['material']
    if not cal(m, 'max_flow'):
        # not tested: what this hotend did with the other material says more than a table
        cfg['max_flow'] = cal(was, 'max_flow') * usual(m) / usual(was) if was and cal(was, 'max_flow') else usual(m) * 0.8
        cfg['guess'] = 1
    cfg['nozzle_max'] = float((s.get('extruder') or {}).get('max_temp') or 999) - 5
    cfg['bed_max'] = float((s.get('heater_bed') or {}).get('max_temp') or 999) - 5
    if cfg['bed_temp'] > cfg['bed_max']:
        return None, '%s needs the bed at %dC, and this one stops at %d' % (m, cfg['bed_temp'], cfg['bed_max'] + 5)
    for k in ('pa', 'flow'):
        if cal(m, k) is not None:
            cfg[k] = cal(m, k)
    keep = ('material', 'tool', 'nozzle_temp', 'bed_temp', 'chamber', 'fan_min', 'fan_max', 'max_flow', 'retract', 'shrink', 'bridge_speed', 'min_layer_time',
            'bed', 'nozzle_max', 'bed_max', 'pa', 'flow', 'guess')
    return {k: cfg[k] for k in keep if cfg.get(k) is not None}, ''


def slice_name(path, root='gcodes'):
    """part.stl -> part_jks.gcode, safe to put in a command. A name that had to be changed, or that is not in the main
    G-code folder, gets a short code from its full path, so two STLs never share one G-code file."""
    base = re.sub(r'[^A-Za-z0-9.-]+', '_', os.path.splitext(os.path.basename(path))[0]).strip('_.-')[:60] or 'part'
    if root != 'gcodes' or path != base + '.stl':
        base += '_%08x' % (zlib.crc32(('%s/%s' % (root, path)).encode('utf-8', 'surrogatepass')) & 0xffffffff)
    return base + '_jks.gcode'


def position_report(line):
    """The mcu counts (stepper_x/y/z) and the toolhead X Y Z from a GET_POSITION reply, or None."""
    mo = re.search(r'mcu:([^\n]*)', line)
    th = re.search(r'toolhead:\s*X:(-?[\d.]+)\s+Y:(-?[\d.]+)\s+Z:(-?[\d.]+)', line)
    if not mo or not th:
        return None
    return {'mcu': dict((k, int(v)) for k, v in re.findall(r'(stepper_[xyz]):(-?\d+)', mo.group(1))),
            'pos': {'x': float(th.group(1)), 'y': float(th.group(2)), 'z': float(th.group(3))}}


def mm_per_count(cfg, name):
    s = cfg[name]
    gear = 1.0
    for g in s.get('gear_ratio') or []:
        gear *= float(g[0]) / float(g[1])
    return float(s['rotation_distance']) / (float(s.get('full_steps_per_rotation', 200)) * gear * float(s['microsteps']))


def axis_moved(cfg, kin, axis, before, after):
    """mm the axis moved between two mcu count readings."""
    d = dict((k, (after[k] - before[k]) * mm_per_count(cfg, k)) for k in after if k in before)
    if axis == 'z' or kin == 'cartesian':
        return d['stepper_' + axis]
    return (d['stepper_x'] + d['stepper_y']) / 2 if axis == 'x' else (d['stepper_x'] - d['stepper_y']) / 2


def cfg_pairs(args):
    """cfg_set's OPT= VAL= or SET=opt:val,opt:val -> {opt: val}, or {} if anything looks wrong."""
    if args.get('set'):
        pairs = [p.split(':', 1) for p in str(args['set']).lower().split(',') if p]
    else:
        pairs = [[str(args.get('opt', '')).lower(), str(args.get('val', ''))]]
    out = {}
    for p in pairs:
        if len(p) != 2 or not re.match(r'^[a-z0-9_]+$', p[0]) or not re.match(r'^-?\d+(\.\d+)?$', p[1]):
            return {}
        out[p[0]] = p[1]
    return out if len(out) <= 4 else {}


def size_result(cfg, kin, axis, before, after):
    """{'travel', 'opt', 'val', 'old', 'far'} - where the far end really is, and what printer.cfg should say."""
    st = cfg['stepper_' + axis]
    lo, hi = float(st.get('position_min', 0)), float(st['position_max'])
    far = after['pos'][axis] - axis_moved(cfg, kin, axis, before['mcu'], after['mcu'])
    home = float(st['position_endstop']) if 'position_endstop' in st else 0.0      # a probe homes Z at about 0
    at_max = home > (lo + hi) / 2
    if at_max:
        return {'travel': round(home - far, 1), 'opt': 'position_min', 'val': float(math.ceil(far + 2)), 'old': lo, 'far': far}
    return {'travel': round(far - home, 1), 'opt': 'position_max', 'val': float(math.floor(far - 2)), 'old': hi, 'far': far}


# ------------------------------------------------------------- belts and motor sync
RES_FILE = re.compile(r'(?i)(?:Resonances|Calibration) data written to (\S+?\.csv) file')


def read_psd(text):
    """Klipper's resonances csv -> [(Hz, power)]. Uses psd_xyz, or adds the axes up on old files."""
    rows = [r.strip().split(',') for r in text.splitlines() if r.strip() and not r.startswith('#')]
    if not rows:
        return []
    head = [h.strip() for h in rows[0]]
    if 'freq' not in head:
        return []
    fi = head.index('freq')
    cols = [head.index('psd_xyz')] if 'psd_xyz' in head else [head.index(c) for c in ('psd_x', 'psd_y', 'psd_z') if c in head]
    out = []
    for r in rows[1:]:
        try:
            out.append((float(r[fi]), sum(float(r[c]) for c in cols)))
        except (ValueError, IndexError):
            pass
    return out


def belt_result(a, b, lo=15.0):
    """Compare the two belt paths. {'a','b' (peak Hz), 'diff', 'same' (% alike), 'title', 'msg'}"""
    def peaks(d):
        """Local tops at least a quarter of the highest: [(Hz, height 0-1)]."""
        d = [r for r in d if r[0] >= lo]
        if len(d) < 3:
            return []
        top = max(r[1] for r in d) or 1.0
        return [(d[i][0], d[i][1] / top) for i in range(1, len(d) - 1)
                if d[i][1] > d[i - 1][1] and d[i][1] >= d[i + 1][1] and d[i][1] >= 0.25 * top]
    # Compare like with like: a belt often rings at two places of nearly the same height, so the
    # highest top of one can be the other's second. Pair each top with the nearest on the other belt
    # and use the pair that is strongest on both. (Chris 2026-12-14: 53.2/98.9 vs 51.7/98.9.)
    ka, kb = peaks(a), peaks(b)
    pa = pb = 0.0
    best = -1.0
    for fa, ha in ka:
        near = min(kb, key=lambda t: abs(t[0] - fa), default=None)
        if near and abs(near[0] - fa) <= 15 and min(ha, near[1]) > best:
            best, pa, pb = min(ha, near[1]), fa, near[0]
    if best < 0:         # nothing pairs up: each one's highest top
        pa = max(ka, key=lambda t: t[1])[0] if ka else 0.0
        pb = max(kb, key=lambda t: t[1])[0] if kb else 0.0
    bm = dict((round(f, 1), v) for f, v in b)
    pairs = [(v, bm[round(f, 1)]) for f, v in a if f >= lo and round(f, 1) in bm]
    same = 0.0
    if len(pairs) > 5:
        xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sx = sum((x - mx) ** 2 for x in xs) ** 0.5
        sy = sum((y - my) ** 2 for y in ys) ** 0.5
        if sx and sy:
            same = max(0.0, sum((x - mx) * (y - my) for x, y in pairs) / (sx * sy)) * 100
    diff = abs(pa - pb)
    r = {'a': round(pa, 1), 'b': round(pb, 1), 'diff': round(diff, 1), 'same': int(same)}
    if not pa or not pb:
        r.update(title='Belt compare: no result', msg='The accelerometer gave no usable reading. Check it is plugged in and '
                 'ACCELEROMETER_QUERY works, then run it again.')
        return r
    tight, loose = ('A', 'B') if pa > pb else ('B', 'A')
    base = 'Belt A (motor stepper_x) rings at %.1f Hz, belt B (motor stepper_y) at %.1f Hz, %.1f Hz apart. The shapes are %d%% alike.' % (pa, pb, diff, same)
    if diff <= 2:
        r.update(title='Belts match', msg=base + ' That is a match - leave them alone.')
    elif diff <= 5:
        r.update(title='Belts nearly match', msg=base + ' Close. For a perfect match, tighten belt %s a little (or loosen %s), '
                 'about a quarter turn, then run it again.' % (loose, tight))
    else:
        r.update(title='Belts do not match', msg=base + ' Belt %s is tighter. Tighten belt %s (or loosen %s) a little at a time, '
                 'running this between turns, until they are within 2 Hz.' % (tight, loose, tight))
    if same < 70:
        r['msg'] += ' The two shapes differ a lot, which points at more than tension: a belt rubbing a flange, a loose pulley or idler, or a loose part on the head.'
    return r


# ------------------------------------------------------------- input shaper in words
SHAPER_AXIS = re.compile(r'best input shaper parameters for (\w+) axis', re.I)
SHAPER_FIT = re.compile(r"Fitted shaper '(\w+)' frequency = ([\d.]+) Hz \(vibrations = ([\d.]+)%, smoothing ~= ([\d.]+)\)")
SHAPER_ACCEL = re.compile(r"suggested max_accel <= (\d+)")
SHAPER_PICK = re.compile(r'Recommended shaper_type_(\w+) = (\w+), shaper_freq_\w+ = ([\d.]+) Hz')
SHAPER_FILE = re.compile(r'(?i)calibration data written to (\S+?\.csv) file')
SHAPER_WHAT = {'zv': 'the lightest shaper, it hardly rounds corners but only covers one narrow frequency',
               'mzv': 'a good all-rounder: little rounding, covers a fair spread of frequencies',
               'ei': 'a wider shaper: covers frequencies that move about, at the cost of more rounding',
               '2hump_ei': 'a wide shaper for messy or two-peak ringing, with a lot of rounding',
               '3hump_ei': 'the widest shaper, for very messy ringing, with the most rounding'}


def shaper_fits(lines):
    """SHAPER_CALIBRATE console lines -> {axis: {'fits': {name: {...}}, 'pick': name, 'freq': Hz, 'file': csv}}."""
    out, ax, last = {}, None, None
    for ln in lines:
        ln = ln.lstrip('/ ').strip()
        m = SHAPER_AXIS.search(ln)
        if m:
            ax = m.group(1).lower()
            out.setdefault(ax, {'fits': {}, 'pick': '', 'freq': 0.0, 'file': ''})
            continue
        m = SHAPER_PICK.search(ln)
        if m:
            a = out.setdefault(m.group(1).lower(), {'fits': {}, 'pick': '', 'freq': 0.0, 'file': ''})
            a['pick'], a['freq'] = m.group(2), float(m.group(3))
            continue
        m = SHAPER_FILE.search(ln)
        if m and ax:
            out[ax]['file'] = m.group(1)
            continue
        if ax is None:
            continue
        m = SHAPER_FIT.search(ln)
        if m:
            last = m.group(1)
            out[ax]['fits'][last] = {'freq': float(m.group(2)), 'vib': float(m.group(3)), 'smooth': float(m.group(4)), 'accel': 0}
            continue
        m = SHAPER_ACCEL.search(ln)
        if m and last in out[ax]['fits']:
            out[ax]['fits'][last]['accel'] = int(m.group(1))
    return dict((k, v) for k, v in out.items() if v['pick'])


def psd_peaks(d, lo=10.0):
    """Separate tops at least a third of the highest, highest first: [(Hz, height 0-1)]."""
    d = [r for r in d if r[0] >= lo]
    if len(d) < 3:
        return []
    top = max(r[1] for r in d) or 1.0
    tops = sorted(((d[i][0], d[i][1] / top) for i in range(1, len(d) - 1)
                   if d[i][1] > d[i - 1][1] and d[i][1] >= d[i + 1][1] and d[i][1] >= top / 3), key=lambda t: -t[1])
    keep = []
    for f, h in tops:
        if all(abs(f - k[0]) > 12 for k in keep):
            keep.append((f, h))
    return keep


ACCEL_NOISE = re.compile(r'Axes noise for (\S+)-axis accelerometer: ([\d.]+) \(x\), ([\d.]+) \(y\), ([\d.]+) \(z\)')
ACCEL_VALUES = re.compile(r'accelerometer values \(x, y, z\): (-?[\d.]+), (-?[\d.]+), (-?[\d.]+)')
ACCEL_CHIPS = ('adxl345', 'lis2dw', 'lis3dh', 'mpu9250', 'icm20948')      # the ones ACCELEROMETER_QUERY works on


def accel_query(tester):
    """[resonance_tester] settings -> the ACCELEROMETER_QUERY lines for its chips (none for a probe's own chip)."""
    chips = []
    for k in ('accel_chip', 'accel_chip_x', 'accel_chip_y'):
        c = str(tester.get(k) or '').strip()
        if c and c.split()[0].lower() in ACCEL_CHIPS and c not in chips:
            chips.append(c)
    return ['ACCELEROMETER_QUERY' + (' CHIP=' + c.split(None, 1)[1] if ' ' in c else '') for c in chips]


def accel_health(lines):
    """Console lines of MEASURE_AXES_NOISE / ACCELEROMETER_QUERY -> (reason to stop or '', note or '')."""
    noise = 0.0
    for ln in lines:
        m = ACCEL_VALUES.search(ln)
        if m:
            g = sum(float(v) ** 2 for v in m.groups()) ** 0.5
            # standing still it feels gravity and nothing else, whichever way up it is mounted
            if not 7300 <= g <= 12300:
                return ('The accelerometer reads %d mm/s2 standing still. It should read about 9800 (gravity), so the shaper test would only '
                        'measure a sensor fault. Check its wiring and that the chip in printer.cfg is the one you have, then run it again.' % g, '')
        m = ACCEL_NOISE.search(ln)
        if m:
            noise = max([noise] + [float(v) for v in m.groups()[1:]])
    if noise >= 100:
        return '', ('The accelerometer was noisy standing still (%d, under 100 is good), so treat these numbers with care. The usual causes are a '
                    'fan running, a loose sensor or long wires.' % noise)
    return '', ''


def shaper_summary(fits, psd=None, max_accel=0):
    """fits from shaper_fits, psd {axis: [(Hz, power)]}, printer max_accel -> {'title','msg','x','y','accel'}."""
    psd = psd or {}
    if not fits:
        return {'title': 'Input shaper: no result', 'msg': 'Engine did not see the shaper results in the console. They may still be there '
                'just above. Check ACCELEROMETER_QUERY works and run it again.', 'accel': 0}
    parts, accels, r = [], [], {}
    for ax in sorted(fits):
        a = fits[ax]
        pick, f = a['pick'], a['fits'].get(a['pick'], {})
        r[ax] = '%s:%.1f' % (pick, a['freq'])
        s = '%s rings at about %.0f Hz. Klipper picked %s at %.1f Hz, %s.' % (ax.upper(), a['freq'], pick.upper(), a['freq'],
                                                                             SHAPER_WHAT.get(pick, 'its best fit'))
        if f:
            s += (' It removes almost all of the ringing' if f['vib'] < 0.5 else ' It leaves %.1f%% of the ringing' % f['vib'])
            if f['accel']:
                s += ' and keeps corners sharp up to %d mm/s2' % f['accel']
                accels.append(f['accel'])
            s += '.'
        # a lighter shaper that is nearly as good is worth knowing about
        for lite in ('zv', 'mzv'):
            g = a['fits'].get(lite)
            order = list(SHAPER_WHAT)
            lighter = pick in order and order.index(lite) < order.index(pick)
            if g and lighter and f and g['vib'] <= f['vib'] + 3 and g['accel'] > f['accel'] * 1.2:
                s += ' %s at %.1f Hz is nearly as good (%.1f%% left) and allows %d mm/s2, if you want speed over the last bit of smoothness.' % (
                    lite.upper(), g['freq'], g['vib'], g['accel'])
                break
        tops = psd_peaks(psd.get(ax, []))
        if len(tops) >= 2:
            s += ' The reading has two strong peaks (%.0f and %.0f Hz). That usually means something loose: a belt, a pulley, the toolhead ' \
                 'cover or a cable chain. Worth a look, then run this again.' % (tops[0][0], tops[1][0])
        if a['freq'] < 30:
            s += ' Under 30 Hz is low: a heavy toolhead or bed, or a frame that flexes.'
        parts.append(s)
    msg = ' | '.join(parts)
    accel = min(accels) if accels else 0
    if accel and max_accel and max_accel > accel * 1.15:
        msg += ' | Your max_accel is %d, above the %d the shapers allow, so corners will round a little at full acceleration. Fine for ' \
               'everyday prints. For crisp corners, keep acceleration at or under %d in the slicer.' % (max_accel, accel, accel)
    if len(fits) == 2:
        fx, fy = fits.get('x', {}).get('freq', 0), fits.get('y', {}).get('freq', 0)
        if fx and fy and abs(fx - fy) > 25:
            msg += ' | X and Y are far apart. That is normal when one axis carries more weight: the bed on a bed slinger, the whole gantry ' \
                   'for Y on CoreXY. Each axis gets its own shaper, so it is fine.'
    r.update(title='Input shaper results', msg=msg, accel=accel)
    return r


SYNC_START = re.compile(r'(\S+?)-Initial (\w+): ([\d.]+)')
SYNC_DONE = re.compile(r'(\S+?)-Motors adjusted by (-?\d+)/(\d+) step, (\w+) ([\d.]+) --> ([\d.]+)')


def sync_summary(lines):
    """What SYNC_MOTORS (motors_sync plugin) did, in plain words. '' if it said nothing we know."""
    axes, order, tol = {}, [], False
    for ln in lines:
        ln = ln.lstrip('/ ').strip()
        m = SYNC_DONE.search(ln)
        if m:
            ax = m.group(1).upper()
            if ax not in axes:
                order.append(ax)
            axes[ax] = {'steps': '%s/%s' % (m.group(2), m.group(3)), 'moved': int(m.group(2)) != 0,
                        'from': float(m.group(5)), 'to': float(m.group(6))}
            continue
        m = SYNC_START.search(ln)
        if m and m.group(1).upper() not in axes:
            order.append(m.group(1).upper())
            axes[m.group(1).upper()] = {'from': float(m.group(3)), 'to': float(m.group(3)), 'moved': False, 'steps': '0'}
        elif 'in tolerance' in ln.lower():
            tol = True
    if not axes:
        return 'the motor pairs were already in step.' if tol else ''
    out = []
    for ax in order:
        a = axes[ax]
        if a['moved']:
            out.append('%s pair was out by %s of a step (shake %d down to %d), now in step' % (ax, a['steps'], a['from'], a['to']))
        else:
            out.append('%s pair was already in step' % ax)
    return '. '.join(o[0].upper() + o[1:] for o in out) + '.'


# ------------------------------------------------------------- Klipper plugins JKS can install
# Only what a JKS check needs. Each: where it comes from, the file Klipper loads, and Moonraker's update block.
PLUGINS = {
    'motors_sync': {
        'repo': 'https://github.com/MRX8024/motors-sync.git', 'dir': 'motors-sync', 'module': 'motors_sync.py',
        'update': 'motors-sync',
        'why': 'keeps two motors on one axis in step',
    },
}


def plugin_section(name, cfg):
    """The printer.cfg section for a plugin, from what printer.cfg already has. '' if it can't be made."""
    if name == 'motors_sync':
        axes = [a for a in ('x', 'y') if 'stepper_%s1' % a in cfg]
        kin = str(cfg.get('printer', {}).get('kinematics', '')).lower()
        if kin in ('corexy', 'limited_corexy') and axes:
            axes = ['x', 'y']          # on CoreXY each motor drives both axes
        chip = str(cfg.get('resonance_tester', {}).get('accel_chip', '') or '')
        if not chip:
            chips = [k for k in cfg if k.split()[0] in ('adxl345', 'lis2dw', 'lis3dh', 'mpu9250', 'icm20948', 'bmi160')]
            chip = chips[0] if chips else ''
        if not axes or not chip:
            return ''
        return '[motors_sync]\naxes: %s\naccel_chip: %s\n' % (','.join(axes), chip)
    return ''


def add_section(text, section, note):
    """Put a new section at the end of a cfg file, above Klipper's SAVE_CONFIG block. None if it is already there."""
    head = section.splitlines()[0].strip().lower()
    if any(ln.strip().lower() == head for ln in text.split(SAVE_CONFIG_MARK)[0].splitlines()):
        return None
    block = '\n# %s\n%s' % (note, section)
    i = text.find(SAVE_CONFIG_MARK)
    if i < 0:
        return text.rstrip('\n') + '\n' + block
    j = text.rfind('\n', 0, i)          # the SAVE_CONFIG block starts with a #*# ===== line just above
    while j > 0 and text[text.rfind('\n', 0, j) + 1:j].startswith('#*#'):
        j = text.rfind('\n', 0, j)
    j = max(j, 0)
    return text[:j].rstrip('\n') + '\n' + block + '\n' + text[j:].lstrip('\n')


def update_block(name, repo_path):
    """Moonraker's [update_manager] block, so Mainsail can update the plugin. Laid out like the plugin's own installer."""
    p = PLUGINS[name]
    return ('[update_manager %s]\ntype: git_repo\npath: %s\norigin: %s\nprimary_branch: main\nmanaged_services: klipper\n'
            % (p['update'], repo_path, p['repo']))


def curve_points(speeds, got, paths, n):
    """[(v, safe a, limit found)] from the climbs, 80% kept back, rounded, never rising with speed."""
    out, last = [], None
    for v in speeds:
        if v not in got or got[v][0] <= 0:
            break
        a = int(got[v][0] * 0.8 / 100) * 100
        if last is not None:
            a = min(a, last)
        if a <= 0:
            break
        out.append((int(v), a, bool(got[v][1])))
        last = a
    return out


def move_time(length, v, a):
    """Seconds for one straight move from still to still."""
    if length * a >= v * v:
        return length / v + v / a
    return 2 * (length / a) ** 0.5


def travel_point(pts, room, lengths=(10, 30, 80, 150)):
    """The curve point that gets typical travel moves done soonest. (v, a) or None."""
    ls = [x for x in lengths if x <= room] or [room]
    best = min(pts, key=lambda q: (sum(move_time(x, q[0], q[1]) for x in ls), -q[1]), default=None)
    return (best[0], best[1]) if best else None


class SpeedTestOver(Exception):
    """Stopped by the user, or it can't go on. The text is for the user ('' = nothing to say)."""


class SpeedTest:
    """Works out the next try. Macro (_JKS_SPEED_AUTO_RUN) makes the moves, homes and shows the counts."""
    def __init__(self, ps, cfg, var):
        pr = cfg['printer']
        self.ps = ps
        self.v_cfg, self.a_cfg = float(pr['max_velocity']), float(pr['max_accel'])
        self.top, self.lengths = float(var['top']), var['lengths']
        self.v_top = float(var.get('v_top') or 0) or self.v_cfg * self.top
        self.a_top = float(var.get('a_top') or 0) or self.a_cfg * self.top
        self.v_from, self.a_from = float(var.get('v_from') or 0), float(var.get('a_from') or 0)
        self.mode = str(var.get('mode') or 'limits')
        self.corexy = pr['kinematics'] != 'cartesian'
        self.paths = ['x', 'y'] if not self.corexy else ['a', 'b']
        self.names = {'x': 'X motor', 'y': 'Y motor', 'a': 'motor A', 'b': 'motor B', 'xy': 'X and Y together'}
        self.who = []                   # steppers that lost steps on the last try
        self.step = {}                  # stepper -> (counts in a full step, mm of a full step)
        for k in ('stepper_x', 'stepper_y'):
            s = cfg[k]
            gear = 1.0
            for g in s.get('gear_ratio') or []:
                gear *= float(g[0]) / float(g[1])
            full = float(s.get('full_steps_per_rotation', 200)) * gear
            self.step[k] = (float(s['microsteps']), float(s['rotation_distance']) / full)
        # sensorless homing (a driver's virtual_endstop) lands a step or two apart each time; switches don't
        self.sensorless = any('virtual_endstop' in str(cfg[k].get('endstop_pin', '')) for k in ('stepper_x', 'stepper_y'))
        self.last = None
        self.limit = 1.0                # full steps that count as lost
        self.passed = {}                # path -> fastest clean (v, a) so far, for the message when it fails
        self.sync = 'motors_sync' in cfg
        self.synced = ''
        self.slipped = 0.0              # the biggest loss, in mm
        self.shaper_accel = float(var.get('shaper_accel') or 0)
        self.curve_result = None

    async def counts(self, path, v=0, a=0, again=False):
        if path != 'home':          # written before the move, so a power cut mid-move shows it
            self.ps.speed_log({'kind': 'try', 'path': path, 'v': v, 'a': a, 'again': bool(again)})
        got = await self.ps.speed_run('_JKS_SPEED_AUTO_RUN PATH=%s V=%d A=%d AGAIN=%d' % (path, v, a, again))
        if not got:
            raise SpeedTestOver('')
        if set(got) != set(self.step):
            raise SpeedTestOver('Klipper did not give the step counts of both motors, so the test ended.')
        return got

    def moved(self, now):
        """Biggest change since the last homing, in full steps."""
        was, self.last = self.last, now
        return max(abs(now[k] - was[k]) / self.step[k][0] for k in now)

    async def homing(self):
        """How well homing repeats with nothing fast in between."""
        self.ps.speed_log({'kind': 'start', 't': int(time.time()), 'engine': VERSION, 'v_cfg': self.v_cfg,
                           'a_cfg': self.a_cfg, 'top': self.top, 'paths': self.paths})
        self.last = await self.counts('home')
        seen = [self.last]
        for _ in range(3):
            seen.append(await self.counts('home'))
        self.last = seen[-1]
        spread = max((max(s[k] for s in seen) - min(s[k] for s in seen)) / self.step[k][0] for k in self.step)
        # A motor that skips jumps 4 full steps or more, so anything under 3 can't hide one
        if spread > (2.5 if self.sensorless else 1.5):
            raise SpeedTestOver('Homing lands in a different place each time (%.1f full motor steps apart), so lost '
                                'steps could not be told from homing. Check the endstops, or tune sensorless homing, then try again.' % spread)
        # A real skip is 4 full steps or more (one turn of the driver's coil pattern), so 3 still catches every one
        self.limit = 3.0 if self.sensorless else min(3.0, max(1.0, 2 * spread))
        self.ps.speed_log({'kind': 'homing', 'spread': round(spread, 2), 'limit': self.limit})
        return spread

    async def lost(self, path, v, a, again=False):
        now = await self.counts(path, v, a, again)
        was = self.last
        steps = self.moved(now)
        self.who = [k for k in now if abs(now[k] - was[k]) / self.step[k][0] > self.limit]
        mm = max(abs(now[k] - was[k]) / self.step[k][0] * self.step[k][1] for k in now)
        self.ps.speed_log({'kind': 'try', 'path': path, 'v': v, 'a': a, 'again': bool(again),
                           'steps': round(steps, 2), 'mm': round(mm, 2), 'lost': steps > self.limit})
        if steps <= self.limit:
            return False
        self.slipped = max(self.slipped, mm)
        log(self.ps.name, 'speed test: %s %d mm/s %d mm/s2 lost %.1f full steps (%.1f mm)' % (path, v, a, steps, mm))
        return True

    async def climb(self, path, tries):
        """The fastest clean (v, a) before two losses in a row. None if even the first one fails."""
        best = None
        for v, a in tries:
            if await self.lost(path, v, a):
                if await self.lost(path, v, a, again=True):
                    return best, True
                continue                # a one-off: go on, but don't count this one as clean
            best = (v, a)
            self.passed[path] = best
        return best, False

    async def run(self):
        """{'v', 'a', 'msg', 'title'}"""
        if self.sync:            # motors on one axis out of step fight each other: put them in step first
            await self.counts('home')
            self.synced = await self.ps.motor_sync_run()
        await self.homing()
        if self.mode == 'chart':
            return await self.chart()
        if self.mode == 'infill':
            return await self.infill()
        if self.mode == 'curve':
            return await self.curve()
        res, notes, hits = {}, [], []
        for p in self.paths:
            room = 0.8 * float(self.lengths[p])          # mm to speed up and slow down in
            a_tries = speed_steps(self.a_from or self.a_cfg * 0.5, self.a_top)
            v_mid = int(min(max(self.v_cfg, self.v_from) * 0.6, (room * a_tries[0]) ** 0.5))
            best, hit_a = await self.climb(p, [(v_mid, a) for a in a_tries])
            if not best:
                return self.failed(p, v_mid, a_tries[0])
            a_ok = best[1]
            a_use = int(a_ok * 0.85)
            v_want = self.v_top
            v_room = (room * a_use) ** 0.5
            v_top = min(v_want, v_room)          # faster than this can't be reached in the room there is
            v0 = min(self.v_from or self.v_cfg * 0.5, v_top)
            best, hit_v = await self.climb(p, [(v, a_use) for v in speed_steps(v0, v_top)])
            if not best:
                return self.failed(p, int(v0), a_use)
            hits.append(hit_a or hit_v)
            res[p] = (best[0], a_ok)
            notes.append('%s: %d mm/s%s, %d mm/s2%s' % (self.names[p], best[0], '' if hit_v else ' or more',
                                                       a_ok, '' if hit_a else ' or more'))
            if not hit_v and v_top < v_want - 1:
                notes[-1] += ' (the bed is too short to go faster)'
        v = int(min(r[0] for r in res.values()) * 0.85 / 5) * 5
        a = int(min(r[1] for r in res.values()) * 0.85 / 100) * 100
        for _ in range(3):               # both motors together, twice
            if (not await self.lost('all', v, a) and not await self.lost('all', v, a, again=True)
                    and not await self.lost('short', v, a)):
                break
            v, a = int(v * 0.85 / 5) * 5, int(a * 0.85 / 100) * 100
        else:
            return {'v': 0, 'a': 0, 'title': 'No safe speed found',
                    'msg': 'Each motor was fine alone (%s), but they lost steps together even when slowed down.%s'
                           % (', '.join(notes), self.why())}
        if not any(hits):
            return {'v': v, 'a': a, 'nolimit': 1, 'title': 'No limit found',
                    'msg': 'Every try was clean, right up to the top of this test - %s. So the real limit is higher. '
                           '%d mm/s and %d mm/s2 is 85%% of the top and passed the final check, long and short moves. '
                           'Use Go higher to find where the motors really give up.' % (', '.join(notes), v, a)}
        return {'v': v, 'a': a, 'title': 'Speed test done',
                'msg': 'No lost steps at %d mm/s and %d mm/s2, long and short moves, which leaves some room for warm motors. '
                       'Fastest clean run for each - %s.%s' % (v, a, ', '.join(notes), self.why() if self.slipped > 10 else '')}

    async def climb_strict(self, path, tries):
        """Like climb, but any lost step ends it: a loss that doesn't come back on the second try still means
        the motor is at its edge there (the old two-in-a-row rule let Larry through, then it skipped in a print)."""
        best = None
        for v, a in tries:
            if await self.lost(path, v, a):
                await self.lost(path, v, a, again=True)     # moves the count on; the try counts as a loss either way
                return best, True
            best = (v, a)
            self.passed[path] = best
        return best, False

    async def curve(self):
        """The torque curve: at each speed, the highest acceleration with no lost steps, for every motor path.
        Then the travel point (fastest for real move lengths, with room for warm motors) and a check of it."""
        room = 0.8 * min(float(self.lengths[p]) for p in self.paths)
        if not self.corexy and self.lengths.get('xy'):
            room = min(room, 0.8 * float(self.lengths['xy']))
        v_hi = min(self.v_top, (room * self.a_top) ** 0.5)
        v_lo = min(max(60.0, self.v_cfg * 0.3), v_hi)
        speeds = speed_steps(v_lo, v_hi, 1.35, 10)
        got = {}                                    # v -> [best a over paths, hit]
        self.blame = {}                             # v -> motor names that lost steps first
        # bed slinger: both motors at full effort at once (diagonal moves), about half the time of one by one,
        # and closer to printing. The homing check tells which motor slipped; the other one climbs on alone.
        groups = [['xy']] if not self.corexy and self.lengths.get('xy') else [[p] for p in self.paths]
        for grp in groups:
            cap = self.a_top
            for v in speeds:
                a_lo = max(self.a_from or self.a_cfg * 0.3, v * v / room)   # slower than this never reaches v
                if a_lo >= cap:
                    break
                p = grp[0]
                best, hit = await self.climb_strict(p, [(v, a) for a in speed_steps(a_lo, cap, 1.25, 100)])
                if hit and p == 'xy':
                    names = {'stepper_x': 'X', 'stepper_y': 'Y'}
                    lost_on = [names[k] for k in self.who if k in names] or ['X', 'Y']
                    self.blame[v] = lost_on
                    if len(lost_on) == 1:           # only one gave up: is the other one far stronger?
                        other = 'y' if lost_on[0] == 'X' else 'x'
                        start = best[1] if best else a_lo
                        b2, _ = await self.climb_strict(other, [(v, a) for a in speed_steps(start, cap, 1.25, 100)][1:])
                        self.blame[v] = lost_on + ['(%s held to %d)' % (other.upper(), (b2 or (v, start))[1])]
                if not best:                        # lost steps at the gentlest try for this speed: the curve ends here
                    got[v] = [0, True]
                    break
                g = got.setdefault(v, [best[1], hit])
                g[0], g[1] = min(g[0], best[1]), g[1] or hit
                if hit:                             # motors only get weaker as they spin faster
                    cap = best[1] * 1.25
        pts = curve_points(speeds, got, self.paths, len(self.paths))
        if pts and not any(q[2] for q in pts):
            # nothing gave up anywhere: the top of the test is not a limit, so never offer it as one
            words = ', '.join('%d mm/s' % q[0] for q in pts)
            return {'v': 0, 'a': 0, 'nolimit': 1, 'title': 'No limit found',
                    'msg': 'No lost steps at any speed tested (%s), right up to %d mm/s2. That only shows the motors are '
                           'stronger than this test, not what is safe in a print, so nothing is offered for printer.cfg '
                           'or Orca: keep your current %d mm/s and %d mm/s2. If prints still shift, look at the nozzle '
                           'catching curled edges, belt tension and the pulley grub screws.'
                           % (words, int(self.a_top), int(self.v_cfg), int(self.a_cfg))}
        if not pts:
            return self.failed(self.paths[0], int(v_lo), int(max(self.a_from or self.a_cfg * 0.3, v_lo * v_lo / room)))
        travel = travel_point(pts, room)
        for _ in range(4):
            v, a = travel
            # Ellis's torture idea: many rounds in a row, so the motors are warm by the end (a cold pass isn't enough)
            if await self.soaked(v, a):
                break
            # both motors together pull harder on the frame and the power supply: lower the whole curve 15% and pick again
            cap = int(a * 0.85 / 100) * 100
            pts = [(q[0], min(q[1], cap), q[2]) for q in pts if cap > 0]
            travel = travel_point(pts, room) if pts else None
            if not travel:
                break
        else:
            travel = None
        if not travel:
            return {'v': 0, 'a': 0, 'title': 'No safe speed found',
                    'msg': 'Each motor was fine alone, but they lost steps together at every point of the curve.%s' % self.why()}
        v, a = travel
        self.curve_result = {'pts': [[q[0], q[1], int(q[2])] for q in pts], 'travel': [v, a],
                             'shaper': int(self.shaper_accel or 0), 't': int(time.time())}
        words = ', '.join('%d mm/s: %d%s' % (q[0], q[1], '' if q[2] else '+') for q in pts)
        msg = ('Safe acceleration (mm/s2) at each speed, with 20%% kept back for warm motors: %s. '
               '(+ means no limit was found up to the top of the test.) Best for travel moves: %d mm/s at %d mm/s2, '
               'which passed 8 rounds with both motors at full effort, then quick turns and zigzags like a print. That is also the ceiling for printer.cfg.'
               % (words, v, a))
        if self.blame:
            msg += ' Gave up first: ' + ', '.join('%d mm/s %s' % (bv, ' '.join(w)) for bv, w in sorted(self.blame.items())) + '.'
        if self.shaper_accel and self.shaper_accel < a:
            msg += (' Input shaper allows %d mm/s2 for clean walls, so JKS Orca Sync keeps outer walls at that.'
                    % self.shaper_accel)
        elif not self.shaper_accel:
            msg += ' Run the input shaper test too, so JKS Orca Sync knows how hard outer walls can accelerate.'
        return {'v': v, 'a': a, 'title': 'Speed curve done', 'msg': msg, 'curve': 1}

    async def soaked(self, v, a, rounds=8):
        """Both motors together, many times over, then moves like a print: quick turns and zigzags, where the
        bed changes direction at full acceleration again and again (long cold moves never skipped on Larry, prints
        did). True if no steps were lost."""
        long_path = 'xy' if not self.corexy and self.lengths.get('xy') else 'all'
        for i in range(rounds):
            if await self.lost(long_path, v, a, again=i > 0):
                return False
        for i in range(3):
            if await self.lost('zig', v, a, again=i > 0):
                return False
        return not await self.lost('short', v, a)

    async def chart(self):
        """The best clean acceleration at 4 speeds for each motor. Nothing saved."""
        rows = []
        for p in self.paths:
            room = 0.8 * float(self.lengths[p])
            v_hi = min(self.v_top, (room * self.a_top) ** 0.5)
            got = []
            for f in (0.25, 0.5, 0.75, 1.0):
                v = int(v_hi * f / 5) * 5
                a_lo = max(self.a_from or self.a_cfg * 0.5, v * v / room)   # slower than this never reaches v
                if a_lo >= self.a_top:
                    got.append('%d mm/s: too long a run needed' % v)
                    continue
                best, hit = await self.climb(p, [(v, a) for a in speed_steps(a_lo, self.a_top, 1.25)])
                got.append('%d mm/s: %s' % (v, ('%d%s' % (best[1], '' if hit else ' or more')) if best else 'lost steps even at %d' % a_lo))
            rows.append('%s - %s' % (self.names[p], ', '.join(got)))
        return {'v': 0, 'a': 0, 'title': 'Speed and acceleration chart',
                'msg': 'Highest clean acceleration (mm/s2) at each speed. %s. Use the lower motor of each pair, and keep '
                       'about 15%% back for warm motors and a loaded head. Nothing was saved.' % '. '.join(rows)}

    async def infill(self):
        """Do these numbers survive infill shapes? Try 15% slower up to 3 times."""
        v, a = int(self.v_from or self.v_cfg), int(self.a_from or self.a_cfg)
        first = (v, a)
        for _ in range(4):
            if not await self.lost('infill', v, a) and not await self.lost('infill', v, a, again=True):
                if (v, a) == first:
                    return {'v': 0, 'a': 0, 'title': 'Infill test passed',
                            'msg': 'No lost steps at %d mm/s and %d mm/s2 through zigzags, diagonals, wavy lines and tiny moves, twice.' % (v, a)}
                return {'v': v, 'a': a, 'title': 'Infill test: slower is safer',
                        'msg': '%d mm/s and %d mm/s2 lost steps in the infill shapes. %d mm/s and %d mm/s2 got through twice.' % (first + (v, a))}
            v, a = int(v * 0.85 / 5) * 5, int(a * 0.85 / 100) * 100
        return {'v': 0, 'a': 0, 'title': 'Infill test failed',
                'msg': 'Lost steps in the infill shapes even at %d mm/s and %d mm/s2.%s' % (v, a, self.why())}

    def why(self):
        if self.slipped > 10:
            return (' The biggest loss was %d mm, which is more like a slipping pulley or a belt jumping teeth '
                    'than a weak motor: check the grub screws and belt tension.' % self.slipped)
        return ' Check belts, pulley grub screws, motor current and that both axes slide freely.'

    def failed(self, p, v, a):
        ok = self.passed.get(p)
        if ok:      # it did pass something: say so, the slowest-try wording would be wrong
            return {'v': 0, 'a': 0, 'title': 'Lost steps, results mixed',
                    'msg': 'The %s passed at %d mm/s and %d mm/s2 but then lost steps at %d mm/s and %d mm/s2, which is slower. '
                           'That usually means something changed during the test - a belt jumped a tooth, a pulley slipped, '
                           'or the motors got hot - rather than a real limit. Check those, then run it again.%s'
                           % (self.names[p], ok[0], ok[1], v, a, self.why())}
        return {'v': 0, 'a': 0, 'title': 'Lost steps at the slowest try',
                'msg': 'The %s lost steps at only %d mm/s and %d mm/s2.%s' % (self.names[p], v, a, self.why())}


# ------------------------------------------------------------- one printer
# ------------------------------------------------------------- diagnostics file
# host names that are also words in the logs: hiding them would hide the log itself
HOST_WORDS = {'localhost', 'printer', 'klipper', 'moonraker', 'mainsail', 'fluidd', 'engine'}


def redact(text, hosts=()):
    """Take out what nobody needs for support: addresses, host names, home folder names, keys and passwords.
    hosts: this computer's and Klipper's host names, hidden wherever they show (file names in old messages too)."""
    for h in sorted({h for h in hosts if h and len(h) >= 4 and h.lower() not in HOST_WORDS}, key=len, reverse=True):
        text = re.sub(r'(?i)(?<![\w-])%s(?!\w)' % re.escape(h), '(host name)', text)
    text = re.sub(r'(?i)((?:api[_-]?key|token|password|passwd|secret|authorization)["\']?\s*[:=]\s*)("[^"]*"|\'[^\']*\'|[^\s,]+)', r'\1(hidden)', text)
    text = re.sub(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b', '(mac address)', text)
    text = re.sub(r'(?<![\d.])(?!127\.0\.0\.1|0\.0\.0\.0)(?:\d{1,3}\.){3}\d{1,3}(?![\d.])', '(ip address)', text)
    text = re.sub(r'(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@', r'\1(login)@', text)
    text = re.sub(r'\b[\w.+-]+@[\w-]+\.[\w.]+\b', '(email)', text)
    text = re.sub(r'(?i)(?<![\w:])(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}(?![\w:])', '(ip address)', text)
    text = re.sub(r'(?i)(?<![\w:])(?!::1\b)(?=[:0-9a-f]*[0-9a-f])[0-9a-f]{0,4}(?::[0-9a-f]{1,4}){0,6}::(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,6})?(?![\w:])', '(ip address)', text)
    text = re.sub(r'(?i)\b[\w-]+(?:\.[\w-]+)*\.(?:ts\.net|local|lan|home\.arpa)\b', '(host name)', text)
    # board serial numbers: keep the board type (rp2040, stm32h723xx, 1a86 USB serial), hide the long number
    text = re.sub(r'(/dev/serial/by-id/[^\s"\']*?)[0-9A-Fa-f]{12,}', r'\1(serial)', text)
    text = re.sub(r'(?i)(\bserial\s*[:=]\s*)(?!/dev/)[^\s,]+', r'\1(serial)', text)
    return re.sub(r'/home/[^/\s"\']+', '/home/(user)', text)


def last_macro_report(messages):
    """The newest _JKS_EXPORT_DIAGNOSTICS report in the console history, without Klipper's '// '."""
    for m in reversed(messages):
        if '==== JKS diagnostics' in m and '==== end of JKS diagnostics' in m:
            return re.sub(r'^// ?', '', m, flags=re.M)
    return ''


def keep_newest(folder, keep=10):
    files = sorted(f for f in os.listdir(folder) if f.endswith('.txt'))
    for f in files[:-keep]:
        os.remove(os.path.join(folder, f))


# ------------------------------------------------------------- soak history
# One line of JSON per print and per heat soak test, in soak/<printer>.jsonl next to the crash
# notes. Nothing reads it yet: it is the history Engine will learn heat soak times from.
SOAK_EVERY = 30              # seconds between readings until the first layers are down
SOAK_SLOW = 300              # and after that
SOAK_FIRST = 30 * 60         # how long after print start finishes to keep reading every 30 s
SOAK_MAX_BYTES = 2000000     # then the older half of the history goes


def mesh_summary(mesh):
    """Middle, mean, lowest and highest of the bed mesh in use, or None."""
    rows = [r for r in (mesh or {}).get('probed_matrix') or [] if r]
    pts = [float(z) for r in rows for z in r]
    if not pts:
        return None
    mid = rows[len(rows) // 2]
    return {'mid': round(mid[len(mid) // 2], 4), 'mean': round(sum(pts) / len(pts), 4),
            'min': round(min(pts), 4), 'max': round(max(pts), 4)}


def add_history(path, rec, max_bytes=SOAK_MAX_BYTES, sync=False):
    """Add one record to the history file, dropping the older half when it gets big."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path) and os.path.getsize(path) > max_bytes:
        with open(path, encoding='utf-8') as f:
            lines = f.readlines()
        with open(path + '.new', 'w', encoding='utf-8') as f:
            f.writelines(lines[len(lines) // 2:])
        os.replace(path + '.new', path)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, separators=(',', ':')) + '\n')
        if sync:                    # on the disk now, even if the power goes off next
            f.flush()
            os.fsync(f.fileno())


class PrinterSession:
    def __init__(self, name, host, port=7125, api_key='', beat=0, data_dir=HERE, dry_run=False):
        self.dry_run = dry_run         # log G-code instead of sending it, and register nothing
        self.name, self.host, self.port, self.api_key = name, host, int(port), api_key
        self.beat = beat
        self.data_dir = data_dir
        self.klipper_host = ''         # Klipper's own host name (printer.info), so files never carry it
        self.ws = None
        self.next_id = 0
        self.pending = {}
        self.state = ''
        self.has_jks = False
        self.has_hello = False
        self.has_respond = False
        self.commands = []
        self.typo_seen = {}
        self.crash_note = None        # explanation waiting until Klipper is ready
        self.ready_task = None
        self.beat_task = None
        self.ack_due = False
        self.http = 'http://%s:%d' % (host, self.port)
        self.features = list(FEATURES)
        self.slicing, self.slice_todo, self.slice_task = True, [], None
        self.change_todo, self.change_task, self.change_stop = [], None, False       # files to change to another material
        self.slice_opts = {}           # sliced file name -> the numbers picked for it under Settings
        self.slice_base = {}           # sliced file name -> (nozzle, the numbers saved for every STL)
        self.slice_after = False       # it waited for a print
        self.slice_again = set()       # STLs that changed while they were being sliced
        self.slice_crc = 0             # which version was sliced last
        self.slice_sides = {}          # sliced file name -> (checksum of the STL, the ways it can lie)
        self.slice_open = {}           # sliced file name -> the STL that waits for an answer to how it should lie
        self.slice_stop = False        # JKS_SLICE_STOP was typed
        self.slice_now = None          # what is being sliced: {'file', 'pct', 't0', 'shown', 'task', ...}
        self.slice_tries = 0           # times in a row the connection got in the way
        self.sliced = {}               # sliced file name -> the STL it came from, to turn it over later
        self.spoolman = False
        self.has_mmu = False
        self.spool = None              # the active spool, as Spoolman gives it
        self.print_state = ''
        self.filename = ''
        self.used_mm = 0.0
        self.job = None                # {'file', 'meta', 'warned_short', 'warned_mat'}
        self.job_task = None
        self.sections = set()          # printer.cfg section names, lower case
        self.aliases = False           # JKS print aliases (START_PRINT, PRINT_END...) are on
        self.tests = set()             # JKS tests running now (TEST_MACROS)
        self.klipper_busy = False      # Klipper is running G-code, print or not
        self.sensors = []              # temperature_sensor objects, for the soak history
        self.state_macro = ''          # _JKS_STATE as Klipper spells it
        self.cal_macro = ''            # and _JKS_CAL
        self.cal_known = None          # the calibration results the history already has
        self.page_seen = ({}, {})      # what the JKS page showed last, for when Klipper is down
        self.soak = None               # the soak history record of this print
        self.soak_task = None
        self.speed_steps = None        # step counts of the last speed test try
        self.speed_task = None
        self.position = None           # the last GET_POSITION reply
        self.res_file = None           # the last TEST_RESONANCES csv
        self.sync_lines = None         # console lines while SYNC_MOTORS runs
        self.cfg_task = None          # changing printer.cfg (survives the Klipper restart it asks for)
        self.slicer_seen = {}          # path -> {'t': time, 'res': read_slicer(), 'shown': bool}

    # ---- JSON-RPC
    async def call(self, method, params=None, timeout=30):
        self.next_id += 1
        rid = self.next_id
        fut = asyncio.get_event_loop().create_future()
        self.pending[rid] = fut
        msg = {'jsonrpc': '2.0', 'method': method, 'id': rid}
        if params is not None:
            msg['params'] = params
        try:
            await asyncio.wait_for(self.ws.send(json.dumps(msg)), timeout)       # a dead line can hold this up too
            return await asyncio.wait_for(fut, timeout)
        finally:
            self.pending.pop(rid, None)

    async def gcode(self, script, timeout=60):
        if self.ack_due:            # first thing back after a button: tell JKS we got it
            self.ack_due = False
            script = '_JKS_ENGINE_ACK\n' + script
        if self.dry_run:
            log(self.name, 'DRY-RUN would send: ' + script.replace('\n', ' / ')[:400])
            return True
        try:
            await self.call('printer.gcode.script', {'script': script}, timeout)
            return True
        except asyncio.CancelledError:         # an Exception like any other before Python 3.8
            raise
        except Exception as e:
            log(self.name, 'gcode refused (%s): %s' % (script.split()[0], e))
            return False

    async def say(self, msg):
        log(self.name, 'SAY ' + msg)
        text = gcode_say_text(msg)
        if self.has_hello:
            return await self.gcode('_JKS_ENGINE_SAY MSG="%s"' % text)
        if self.has_respond:
            return await self.gcode('RESPOND PREFIX="JKS Engine:" MSG="%s"' % text)
        return False

    # ---- main loop with reconnect
    async def run(self):
        delay = 2
        while True:
            t0 = time.time()
            try:
                await self.session()
            except (WsClosed, ConnectionError, OSError, asyncio.TimeoutError) as e:
                log(self.name, 'not connected (%s) - trying again in %ds' % (e or type(e).__name__, delay))
            except Exception as e:
                log(self.name, 'error: %r - trying again in %ds' % (e, delay))
            if time.time() - t0 > 60:           # it worked for a while, so this is a new problem
                delay = 2
            for t in (self.ready_task, self.beat_task, self.speed_task):
                if t:
                    t.cancel()
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(WsClosed())
            self.pending.clear()
            self.state = ''
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, 30)

    async def session(self):
        self.ws = await WebSocket.connect(self.host, self.port)
        log(self.name, 'connected to Moonraker at %s:%d' % (self.host, self.port))
        reader, direct = asyncio.ensure_future(self.read_loop()), None
        try:
            ident = {'client_name': 'JKS Engine', 'version': VERSION, 'type': 'agent',
                     'url': 'https://github.com/itsJaCaL/JaCaL-Klipper-Suite'}
            if self.api_key:
                ident['api_key'] = self.api_key
            await self.call('server.connection.identify', ident)
            try:
                if not self.dry_run:
                    await self.call('connection.register_remote_method', {'method_name': 'jks_engine'})
            except Exception as e:
                if 'method not found' in str(e).lower() and self.host in ('localhost', '127.0.0.1') and hasattr(asyncio, 'open_unix_connection'):
                    log(self.name, "this Moonraker is too old to pass JKS's buttons on, so they come straight from Klipper")
                    direct = asyncio.ensure_future(self.direct_line())
                else:
                    log(self.name, 'could not register the jks_engine method: %s' % e)
            info = await self.call('server.info')
            await self.on_state(info.get('klippy_state', ''), '')
            await reader
        finally:
            reader.cancel()
            if direct:
                direct.cancel()
            await self.ws.close()

    async def direct_line(self):
        """For a Moonraker without connection.register_remote_method, like on a Sonic Pad with Creality's firmware:
        JKS's buttons over Klipper's own socket. Klipper closes it at every restart, so it is opened again and again."""
        ask = {'id': 1, 'method': 'register_remote_method',
               'params': {'remote_method': 'jks_engine', 'response_template': {'method': 'jks_engine'}}}
        said = ''
        while True:
            why, w = 'Klipper is not found on this computer', None
            try:
                path = klipper_socket(str((await self.call('printer.info')).get('config_file') or '?'))
                if path:
                    why = 'Klipper closed the line'
                    r, w = await asyncio.wait_for(asyncio.open_unix_connection(path, limit=1 << 20), 10)
                    w.write(json.dumps(ask).encode() + b'\x03')
                    while True:
                        msg = json.loads((await r.readuntil(b'\x03'))[:-1].decode('utf-8', 'replace'))
                        if msg.get('method') == 'jks_engine':
                            asyncio.ensure_future(self.on_notify('jks_engine', msg.get('params')))
                        elif msg.get('id') == 1:
                            why = said = str((msg.get('error') or {}).get('message') or '')
                            log(self.name, 'Klipper does not take the buttons: %s' % why if why else "JKS's buttons work, straight from Klipper")
            except asyncio.CancelledError:         # an Exception like any other before Python 3.8
                raise
            except asyncio.IncompleteReadError:     # it restarts
                pass
            except Exception as e:
                why = str(e) or type(e).__name__
            finally:
                if w:
                    w.close()
            if why and why != said and self.state == 'ready':
                said = why
                log(self.name, 'no line to Klipper yet: %s' % why)
            await asyncio.sleep(2)

    async def read_loop(self):
        while True:
            # Moonraker says something every few seconds. When the network goes away without a goodbye it just
            # goes quiet, and Engine would wait forever.
            got = asyncio.ensure_future(self.ws.recv())
            try:
                for asked in (False, True):
                    await asyncio.wait([got], timeout=SILENCE)
                    if got.done():
                        break
                    if asked:
                        raise ConnectionError('Moonraker went quiet')
                    await asyncio.wait_for(self.ws.ping(), 10)
                raw = got.result()
            finally:
                if not got.done():
                    got.cancel()
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if 'id' in msg and msg['id'] in self.pending:
                fut = self.pending[msg['id']]
                if fut.done():
                    continue
                if 'error' in msg:
                    fut.set_exception(RuntimeError(msg['error'].get('message', msg['error'])))
                else:
                    fut.set_result(msg.get('result'))
            elif 'method' in msg:
                asyncio.ensure_future(self.on_notify(msg['method'], msg.get('params')))

    # ---- events
    async def on_notify(self, method, params):
        try:
            if method == 'notify_gcode_response':
                await self.on_gcode_response(params[0] if params else '')
            elif method == 'notify_klippy_ready':
                await self.on_state('ready', '')
            elif method == 'notify_klippy_shutdown':
                await self.on_state('shutdown', '')
            elif method == 'notify_klippy_disconnected':
                await self.on_state('disconnected', '')
            elif method == 'notify_status_update':
                st = (params or [{}])[0] if params else {}
                wh = st.get('webhooks')
                if wh and wh.get('state'):
                    await self.on_state(wh['state'], wh.get('state_message', ''))
                if st.get('print_stats'):
                    await self.on_print_stats(st['print_stats'])
                await self.on_macro_status(st)
            elif method == 'notify_filelist_changed':
                for ch in params or []:
                    item = ch.get('item') or {}
                    if (ch.get('action') in ('create_file', 'modify_file') and item.get('root') in ('gcodes', 'config')
                            and MODEL.search(item.get('path', ''))):
                        if not item['path'].startswith('JKS_tests/'):       # ours: an update must not slice them
                            await self.slice_ask(item['root'], item['path'])
                        continue
                    if ch.get('action') in ('create_file', 'modify_file') and item.get('root') == 'gcodes':
                        await asyncio.sleep(2)      # let Moonraker / Happy Hare finish with the file
                        await self.slicer_check(item.get('path', ''), 'upload')
            elif method == 'notify_active_spool_set':
                if self.spoolman and self.state == 'ready':
                    await self.load_active_spool(announce=True)
            elif method == 'jks_engine':
                await self.on_remote(params or {})
        except Exception as e:
            log(self.name, 'error handling %s: %r' % (method, e))

    async def on_state(self, state, message):
        if state == self.state:
            return
        old, self.state = self.state, state
        log(self.name, 'Klipper %s' % state)
        if state != 'ready':            # whatever was running has stopped
            self.tests.clear()
            self.klipper_busy = False
            self.soak_finish('klipper ' + state)
            if self.speed_task:
                self.speed_task.cancel()
        if state == 'ready':
            if self.ready_task:
                self.ready_task.cancel()
            self.ready_task = asyncio.ensure_future(self.on_ready())
        elif state in ('shutdown', 'error'):
            await self.on_crash(state, message)
        elif state == 'disconnected' and self.beat_task:
            self.beat_task.cancel()

    async def on_ready(self):
        """Set everything up. A busy printer can miss a question, so try until it works."""
        wait = 3                        # let JKS boot (_JKS_BOOT runs at 1 s)
        while self.state == 'ready':
            await asyncio.sleep(wait)
            try:
                await self.set_up()
                return
            except asyncio.CancelledError:         # an Exception like any other before Python 3.8
                raise
            except Exception as e:
                wait = min(wait * 2, 60)
                log(self.name, 'could not set up yet (%s) - trying again in %ds' % (e or type(e).__name__, wait))

    async def set_up(self):
        objs = (await self.call('printer.objects.list')).get('objects', [])
        want = {'webhooks': ['state', 'state_message'], 'print_stats': ['state', 'filename', 'filament_used'],
                'idle_timeout': ['state']}
        for o in objs:
            if o.lower() in TEST_MACROS:
                want[o] = ['running']
            if o.lower() == 'gcode_macro _jks_state':
                want[o] = ['phase', 'stage']
                self.state_macro = o
            elif o.lower() == 'gcode_macro _jks_cal':
                self.cal_macro = o
            elif o == 'save_variables':
                want[o] = ['variables']
        self.sensors = sorted(o for o in objs if o.startswith('temperature_sensor '))
        sub = await self.call('printer.objects.subscribe', {'objects': want})
        self.tests.clear()
        await self.on_macro_status((sub or {}).get('status') or {})
        low = [o.lower() for o in objs]
        self.has_jks = 'gcode_macro _jks_hw' in low
        self.has_hello = 'gcode_macro _jks_engine_hello' in low   # JKS 0.3+
        self.has_mmu = 'mmu' in low      # Happy Hare sets and clears the spool on every gate change
        try:   # [respond] has no status object, so look in the config
            q = await self.call('printer.objects.query', {'objects': {'configfile': ['config']}})
            self.sections = set(k.lower() for k in q['status']['configfile']['config'])
            self.has_respond = 'respond' in self.sections
        except Exception:
            self.has_respond = False
        self.aliases = 'gcode_macro _jks_aliases' in low
        try:
            self.commands = sorted((await self.call('printer.gcode.help')).keys())
        except Exception as e:
            log(self.name, 'could not read the command list: %s' % e)
        try:
            sm = await self.call('server.spoolman.status')
            self.spoolman = bool(sm.get('spoolman_connected'))
        except Exception:
            self.spoolman = False      # no [spoolman] in moonraker.conf
        self.features = list(FEATURES) + (['spoolman'] if self.spoolman else [])
        if self.has_hello:
            if not await self.gcode('_JKS_ENGINE_HELLO VERSION=%s FEATURES=%s' % (VERSION, ','.join(self.features))):
                raise RuntimeError('JKS did not get the hello')
        if self.spoolman:
            await self.load_active_spool(announce=False)
        try:
            ps = (await self.call('printer.objects.query', {'objects': {'print_stats': None}}))['status']['print_stats']
            await self.on_print_stats(ps)
        except Exception as e:
            log(self.name, 'could not read the print state: %s' % e)
        log(self.name, 'ready - %s, %d commands' % ('JKS found' if self.has_jks else 'no JKS on this printer',
                                                    len(self.commands)))
        if self.has_hello:
            await self.speed_unfinished()
        if self.crash_note:
            note, self.crash_note = self.crash_note, None
            await self.say('Last time Klipper stopped: ' + note)
        if self.beat_task:
            self.beat_task.cancel()
        if self.has_hello and self.beat > 0:     # off by default: it fills the console history
            self.beat_task = asyncio.ensure_future(self.beat_loop())

    async def beat_loop(self):
        while self.state == 'ready':
            await asyncio.sleep(self.beat)
            if self.state == 'ready':
                await self.gcode('_JKS_ENGINE_BEAT')

    # ---- what the JKS macros are doing (and whether Klipper is busy)
    async def on_macro_status(self, st):
        if (st.get('save_variables') or {}).get('variables'):
            self.cal_history(st['save_variables']['variables'])
        if 'idle_timeout' in st:
            self.klipper_busy = st['idle_timeout'].get('state') == 'Printing'
        for obj, vals in st.items():
            name = obj.lower()
            if name in TEST_MACROS and vals.get('running') is not None:
                was = name in self.tests
                (self.tests.add if vals['running'] else self.tests.discard)(name)
                if was and not vals['running'] and name == 'gcode_macro _jks_cal_soak':
                    await self.soak_test_done(obj)
            elif name == 'gcode_macro _jks_state' and self.soak:
                rec = self.soak
                if vals.get('stage'):
                    rec['stages'].append([vals['stage'], int(time.time() - rec['t'])])
                if vals.get('phase') == 'printing' and rec['ready'] is None:
                    rec['ready'] = int(time.time() - rec['t'])
                    await self.soak_print_ready(rec)

    def busy(self):
        """Not a moment to restart Engine: a print, a JKS test, or Klipper running something."""
        return self.print_state in ('printing', 'paused') or bool(self.tests) or self.klipper_busy

    # ---- soak history: temperatures and Z of each print, for learning soak times later
    async def query(self, objects):
        q = await self.call('printer.objects.query', {'objects': objects})
        return q.get('status') or {}

    def soak_start(self):
        self.soak_finish('replaced')
        self.soak = {'kind': 'print', 't': int(time.time()), 'file': self.filename, 'engine': VERSION,
                     'stages': [], 'ready': None, 'cols': ['s', 'bed', 'target', 'power', 'z_offset'] + self.sensors,
                     'rows': []}
        self.soak_task = asyncio.ensure_future(self.soak_loop(self.soak))

    async def soak_loop(self, rec):
        while self.soak is rec:
            try:
                if self.state == 'ready':
                    await self.soak_read(rec)
            except Exception as e:          # a lost connection: try again at the next reading
                log(self.name, 'soak history: no reading (%s)' % (e or type(e).__name__))
            age = time.time() - rec['t']
            await asyncio.sleep(SOAK_EVERY if rec['ready'] is None or age - rec['ready'] < SOAK_FIRST else SOAK_SLOW)

    async def soak_read(self, rec):
        want = {'heater_bed': None, 'gcode_move': ['homing_origin']}
        want.update({s: ['temperature'] for s in self.sensors})
        st = await self.query(want)
        bed = st.get('heater_bed') or {}
        row = [int(time.time() - rec['t']), bed.get('temperature'), bed.get('target'), bed.get('power'),
               ((st.get('gcode_move') or {}).get('homing_origin') or [None] * 3)[2]]
        row += [(st.get(s) or {}).get('temperature') for s in self.sensors]
        if self.soak is rec:
            rec['rows'].append([round(v, 3) if isinstance(v, float) else v for v in row])

    async def soak_print_ready(self, rec):
        """Print start is done: note the job, the mesh and the last probe result."""
        try:
            st = await self.query({self.state_macro: ['job', 'plate_z'], 'bed_mesh': ['probed_matrix'],
                                   'probe': ['last_z_result']})
        except Exception as e:
            log(self.name, 'soak history: no print start details (%s)' % (e or type(e).__name__))
            return
        js = st.get(self.state_macro) or {}
        job = js.get('job') or {}
        rec['job'] = {k: job.get(k) for k in ('material', 'bed', 'chamber', 'soak', 'plate', 'cal') if job.get(k) is not None}
        rec['plate_z'] = js.get('plate_z')
        rec['mesh'] = mesh_summary(st.get('bed_mesh'))
        rec['probe_z'] = (st.get('probe') or {}).get('last_z_result')

    def soak_finish(self, result):
        rec, self.soak = self.soak, None
        if self.soak_task:
            self.soak_task.cancel()
            self.soak_task = None
        if rec and rec['rows']:
            rec['result'] = result
            rec['secs'] = int(time.time() - rec['t'])
            self.soak_save(rec)

    async def soak_test_done(self, obj):
        """The heat soak test (JKS_CALIBRATE, More printer checks) has finished: keep all its readings."""
        st = (await self.query({obj: ['zs', 'temps', 'hot', 'target', 'material']})).get(obj) or {}
        if st.get('zs'):
            self.soak_save(dict(st, kind='soak_test', t=int(time.time()), engine=VERSION))

    # ---- calibration history and the JKS page
    def cal_path(self):
        return os.path.join(self.data_dir, 'calibrations', re.sub(r'[^\w.-]', '_', self.name) + '.jsonl')

    def cal_history(self, variables):
        """Write down every calibration result that is new or changed, with the time."""
        path = self.cal_path()
        first = False
        if self.cal_known is None:
            first = not os.path.exists(path)      # results from before Engine kept a history: no date
            self.cal_known = {rec['var']: rec['v'] for rec in jks_page.read_history(path)}
        for var, _, _, v, old in jks_page.changes(self.cal_known, variables):
            rec = {'t': int(time.time()), 'var': var, 'v': v, 'old': old}
            if first:
                rec['first'] = True
            try:
                add_history(path, rec, sync=True)
            except (OSError, ValueError) as e:
                log(self.name, 'could not save the calibration history: %s' % e)
                return

    # ---- the little slicer: an STL in the G-code or config folder becomes a print
    async def slice_ask(self, root, path, side=-1, material=''):
        """Put an STL in the queue. side -1: ask first how it should lie, when there is something to choose."""
        if not self.slicing or not self.has_hello or self.dry_run:
            return
        if side < 0 and self.slice_now and self.slice_now['key'] == (root, path):
            self.slice_again.add((root, path))
            return
        if (root, path, side, material) not in self.slice_todo:
            self.slice_todo.append((root, path, side, material))
        else:
            self.slice_again.add((root, path))      # maybe a newer version of the one that is being sliced
        if self.busy():
            await self.say('%s gets sliced when the print or test is done.' % os.path.basename(path))
        if not self.slice_task or self.slice_task.done():
            self.slice_task = asyncio.ensure_future(self.slice_loop())

    async def slice_loop(self):
        while self.slice_todo:
            if self.state != 'ready' or self.busy():
                self.slice_after = self.slice_after or self.busy()
                await asyncio.sleep(SLICE_WAIT)
                continue
            root, path, side, material = self.slice_todo[0]
            name = os.path.basename(path)
            try:
                try:
                    done = await self.slice_one(root, path, side, material)
                except asyncio.CancelledError:      # Engine stops: _JKS_ENGINE_BYE takes the bar away
                    raise
                except Exception:
                    await self.slice_over()
                    raise
                await self.slice_over()
            except jks_slicer.Refuse as e:
                done = True
                await self.say('%s was not sliced: %s.' % (name, str(e).rstrip('.')))
                if getattr(e, 'sides', None) or e.resize:
                    await self.slice_refused(name, slice_name(path, root), str(e), getattr(e, 'sides', None) or [], side, e.resize)
                elif getattr(e, 'materials', None):
                    await self.slice_material(name, slice_name(path, root), str(e), e.materials, side)
            except asyncio.CancelledError:         # an Exception like any other before Python 3.8
                raise
            except Exception as e:
                log(self.name, 'slicing %s: %r' % (path, e))
                code = getattr(e, 'code', 0)
                full = getattr(e, 'errno', 0) == errno.ENOSPC or 'No space left' in str(e)
                self.slice_tries += 1
                away = (isinstance(e, (WsClosed, OSError, asyncio.TimeoutError, http.client.HTTPException))
                        or self.state != 'ready' or 'Klippy' in str(e))
                if away and not full and code != 404 and self.slice_tries < 6:
                    await asyncio.sleep(SLICE_WAIT)             # Moonraker is restarting, or the network is away
                    continue
                done = True
                await self.say('%s was not sliced: %s.' % (name, 'the disk is full. Delete some files and upload it again' if full else
                                                           'it is not there any more' if code == 404 else 'Engine hit a problem (%s)' % (str(e) or type(e).__name__)))
            if done and not await self.slice_newer(root, path):
                self.slice_tries = 0
                self.slice_todo.remove((root, path, side, material))
            elif done:
                self.slice_renew(root, path, side, material)
        self.slice_after = False

    # ---- a sliced file, changed to another material
    async def change_files(self):
        """{short code: file} for every G-code file, newest first. The code fits in a button, whatever the name."""
        got = await self.call('server.files.list', {'root': 'gcodes'})
        files = [f for f in got if isinstance(f, dict) and re.search(r'\.(gcode|gco|g)$', str(f.get('path')), re.I)]
        files.sort(key=lambda f: -(f.get('modified') or 0))
        return {'%08x' % (zlib.crc32(f['path'].encode('utf-8', 'surrogatepass')) & 0xffffffff): f for f in files}

    async def change_state(self):
        """What JKS knows about the materials: (state, saved values, material profiles)."""
        objs = {o.lower(): o for o in (await self.call('printer.objects.list'))['objects']}
        mats = [objs[o] for o in ('gcode_macro _jks_materials', 'gcode_macro _jks_user_materials') if o in objs]
        want = {'configfile': ['settings'], 'toolhead': ['axis_minimum', 'axis_maximum', 'max_accel']}
        want.update({m: ['db'] for m in mats})
        if 'gcode_macro _jks_settings' in objs:
            want[objs['gcode_macro _jks_settings']] = ['edge_margin', 'purge_margin']
        want.update({o: None for o in ('save_variables', 'mmu', 'print_stats') if o in objs})
        st = await self.query(want)
        db = {}
        for m in mats:
            db.update((st.get(m) or {}).get('db') or {})
        return st, (st.get('save_variables') or {}).get('variables') or {}, db

    async def change_ask(self, args, brim=False):
        """JKS_CHANGE_FILE and JKS_ADD_BRIM: which file, then which material or how wide, then off it goes."""
        macro = 'JKS_ADD_BRIM' if brim else 'JKS_CHANGE_FILE'
        if args.get('stop'):
            self.change_stop = bool(self.change_todo)
            if not self.change_todo:
                await self.say('no file is being changed.')
            return
        files, name = await self.change_files(), str(args.get('file') or '')
        code = name if name in files else next((c for c, f in files.items() if f['path'] == name), '')
        if name and not code:
            await self.say('%s is not in the G-code files.' % clean(name))
            return
        if not code:
            show = [(c, f['path']) for c, f in files.items() if not f['path'].startswith('JKS_tests/')][:10]
            if not show:
                await self.say('there are no G-code files yet.')
                return
            await self.gcode('\n'.join(['_JKS_PROMPT_OPEN TITLE="%s"' % ('A brim for which file?' if brim else 'Change which file?'),
                                        '_JKS_PROMPT_TEXT MSG="For a file that was sliced %s. JKS makes a second file, and the first one stays as it is."'
                                        % ('without a brim, when the corners could lift' if brim else 'for another filament than you want to print')]
                                       + ['_JKS_PROMPT_BUTTON LABEL="%s" CMD="%s FILE=%s"' % (clean(os.path.basename(p))[:70], macro, c) for c, p in show]
                                       + ['_JKS_PROMPT_BUTTON LABEL="Close" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']))
            return
        path = files[code]['path']
        if brim:
            width = between(args.get('width'), 0.1, 1000, None)
            if width is None:
                await self.gcode('\n'.join(['_JKS_PROMPT_OPEN TITLE="How wide a brim?"',
                                            '_JKS_PROMPT_TEXT MSG="%s. 5 mm is normal. For a big part in ABS or ASA take 8 or more. Wider holds better and takes longer to cut off."' % clean(os.path.basename(path))]
                                           + ['_JKS_PROMPT_BUTTON LABEL="%d mm" CMD="JKS_ADD_BRIM FILE=%s WIDTH=%d"%s' % (w, code, w, ' STYLE=primary' * (w == 8)) for w in BRIMS]
                                           + ['_JKS_PROMPT_BUTTON LABEL="Close" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']))
                return
            self.change_add((path, '', None, min(max(width, 2.0), 30.0)))
            return
        if not args.get('material'):
            st, saved, db = await self.change_state()
            try:
                was = ', '.join(used_materials(await self.call('server.files.metadata', {'filename': path})))
            except Exception:                       # no metadata: the file itself says it later
                was = ''
            ways = change_ways(st, saved, db, was)
            lines = ['_JKS_PROMPT_OPEN TITLE="Change it to which filament?"',
                     '_JKS_PROMPT_TEXT MSG="%s%s"' % (clean(os.path.basename(path)), ' was sliced for %s.' % clean(was) if was else '')]
            lines += ['_JKS_PROMPT_BUTTON LABEL="%s" CMD="JKS_CHANGE_FILE FILE=%s MATERIAL=%s%s"%s' % (clean(label), code, m, '' if t is None else ' TOOL=%d' % t, ' STYLE=primary' * (n == 0))
                      for n, (label, m, t) in enumerate(ways)]
            if not ways:
                lines.append('_JKS_PROMPT_TEXT MSG="No gate has filament with a known material. Set that in Happy Hare first."')
            lines += ['_JKS_PROMPT_BUTTON LABEL="Close" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']
            await self.gcode('\n'.join(lines))
            return
        tool = str(args.get('tool', ''))
        job = (path, str(args['material']).upper().replace(' ', '-'), int(tool) if tool.isdigit() else None, 0)
        self.change_add(job)

    def change_add(self, job):
        if job not in self.change_todo:
            self.change_todo.append(job)
        if not self.change_task or self.change_task.done():
            self.change_task = asyncio.ensure_future(self.change_loop())

    async def change_loop(self):
        waited = False
        while self.change_todo:
            if self.change_stop:
                self.change_stop, self.change_todo = False, []
                await self.say('stopped. No file was changed.')
                return
            if self.state != 'ready' or self.busy() or self.slice_todo:
                waited += 1
                if waited == 4:
                    await self.say('%s gets changed when the printer is done with what it does now.' % clean(os.path.basename(self.change_todo[0][0])))
                await asyncio.sleep(SLICE_WAIT)
                continue
            job = self.change_todo[0]
            name = clean(os.path.basename(job[0]))
            try:
                done = await self.change_one(*job)
            except asyncio.CancelledError:
                raise
            except (jks_convert.Refuse, jks_slicer.Refuse) as e:
                done = True
                await self.gcode('\n'.join(['_JKS_PROMPT_OPEN TITLE="%s was not changed"' % name, '_JKS_PROMPT_TEXT MSG="%s."' % clean(str(e)).rstrip('.'),
                                            '_JKS_PROMPT_BUTTON LABEL="Close" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']))
            except Exception as e:
                log(self.name, 'changing %s: %r' % (job[0], e))
                done = True
                full = getattr(e, 'errno', 0) == errno.ENOSPC or 'No space left' in str(e)
                await self.say('%s was not changed: %s.' % (name, 'the disk is full. Delete some files first' if full else 'Engine hit a problem (%s)' % clean(str(e) or type(e).__name__)))
            if done and job in self.change_todo:
                self.change_todo.remove(job)
        self.change_stop = False

    async def change_one(self, path, material, tool, brim):
        """True when it is dealt with, False to do it again later because a print started."""
        loop = asyncio.get_event_loop()
        st, saved, db = await self.change_state()
        meta = {}
        try:
            meta = await self.call('server.files.metadata', {'filename': path})
        except Exception:
            pass
        cfg, missing = (brim_cfg(brim, st), '') if brim else change_cfg(material, tool, st, saved, db, (used_materials(meta) or [''])[0])
        if not cfg:
            raise jks_convert.Refuse(missing)
        target = brim_name(path) if brim else change_name(path, cfg['material'])
        code = jks_brim if brim else jks_convert
        size = next((f.get('size') or 0 for f in (await self.change_files()).values() if f['path'] == path), 0)
        folder = os.path.join(self.data_dir, 'slicer')
        os.makedirs(folder, exist_ok=True)
        base = os.path.join(folder, re.sub(r'[^\w.-]', '_', self.name) + '_change')
        copy, out, proc = base + '_in.gcode', base + '_out.gcode', None
        # on the printer itself the file can be read where it is, without a copy
        source = copy
        for r in await self.call('server.files.roots') or []:
            here = os.path.join(str(r.get('path') or ''), path)
            if r.get('name') == 'gcodes' and os.path.isfile(here) and os.path.getsize(here) == size:
                source = here
        room = ((await self.call('server.files.get_directory', {'path': 'gcodes'})).get('disk_usage') or {}).get('free')
        need = size * 2.3 + 60e6            # the new one, and Moonraker's own copy while it comes in
        if room is not None and room < need or shutil.disk_usage(folder).free < size * (1.3 if source != copy else 2.3) + 30e6:
            raise jks_convert.Refuse('there is not enough room. It needs about %d MB free' % (need / 1e6))
        try:
            await self.say('%s%s...' % ('drawing a brim around %s' % clean(os.path.basename(path)) if brim else 'changing %s to %s' % (clean(os.path.basename(path)), cfg['material']), ', this can take a few minutes' if size > 3e7 else ''))
            if source == copy:
                await loop.run_in_executor(None, self._http_file, '/server/files/gcodes/' + urllib.parse.quote(path), copy)
            proc = await asyncio.create_subprocess_exec(sys.executable, os.path.abspath(code.__file__), source, out, json.dumps(cfg),
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1 << 20)
            got = {'pct': 0, 'rest': b''}

            async def listen():
                async for line in proc.stdout:
                    m = re.match(rb'(\d{1,3})%\s*$', line)
                    if m:
                        got['pct'] = int(m.group(1))
                    else:
                        got['rest'] += line
                return await proc.stderr.read()
            wait, t0, told = asyncio.ensure_future(listen()), time.time(), 0
            while not wait.done():
                await asyncio.wait([wait], timeout=1)
                if wait.done():
                    break
                if self.busy() or self.state != 'ready':
                    return False                    # the printer comes first
                if self.change_stop:
                    self.change_stop = False
                    await self.say('stopped. %s was not changed.' % clean(os.path.basename(path)))
                    return True
                if time.time() - t0 > SLICE_MAX:
                    raise jks_convert.Refuse('it took longer than %d minutes' % (SLICE_MAX // 60))
                if time.time() - t0 > 15 and got['pct'] // 25 > told:
                    told = got['pct'] // 25
                    await self.say('%d%% of %s changed.' % (got['pct'], clean(os.path.basename(path))))
            err = wait.result()
            await proc.wait()
            try:
                info = json.loads(got['rest'].decode('utf-8'))
            except ValueError:
                raise RuntimeError((err.decode('utf-8', 'replace').strip().splitlines() or ['no answer'])[-1])
            if 'refused' in info:
                raise jks_convert.Refuse(info['refused'])
            if self.busy():
                return False
            await loop.run_in_executor(None, self._http_send, target, out)
        finally:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
            for p in (copy, out):
                if os.path.exists(p):
                    os.remove(p)
        await (self.brim_done if brim else self.change_done)(path, target, cfg, info)
        return True

    @staticmethod
    def change_end(target, more=()):
        """The last lines of the popup, with the buttons to look at it or print it."""
        return ['_JKS_PROMPT_BUTTON LABEL="Look at it first" CMD="_JKS_SLICE_LOOK FILE=%s" STYLE=primary' % target] + list(more) + [
                '_JKS_PROMPT_BUTTON LABEL="The bed is clear, print it" CMD="_JKS_SLICE_PRINT FILE=%s" STYLE=warning' % target,
                '_JKS_PROMPT_BUTTON LABEL="Not now" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']

    async def brim_done(self, path, target, cfg, info):
        lines = ['_JKS_PROMPT_OPEN TITLE="It has a brim now"',
                 '_JKS_PROMPT_TEXT MSG="%s: %g mm wide, %d lines. It takes %d min and %.1f g more."' % (
                     clean(os.path.basename(path)), info['width'], info['rings'], max(1, round(info['seconds'] / 60)), info['grams'])]
        lines += ['_JKS_PROMPT_TEXT MSG="Note: %s."' % clean(w) for w in info['warn']]
        lines += ['_JKS_PROMPT_TEXT MSG="The rest of the print is the same. Look at the first layer in the G-code viewer before you print it."'] + self.change_end(target)
        await self.gcode('\n'.join(lines))

    async def change_done(self, path, target, cfg, info):
        def spell(s):
            h, m = divmod(int(s) // 60 + 1, 60)
            return '%d h %d min' % (h, m) if h else '%d min' % m
        lines = ['_JKS_PROMPT_OPEN TITLE="Now it is for %s"' % cfg['material'],
                 '_JKS_PROMPT_TEXT MSG="%s: %s%s, nozzle %sC, bed %sC%s. About %s, it was %s."' % (
                     clean(os.path.basename(path)), cfg['material'], ' on T%d' % cfg['tool'] if cfg.get('tool') is not None else '', cfg['nozzle_temp'], cfg['bed_temp'],
                     ', chamber %sC' % cfg['chamber'] if cfg.get('chamber') else '', spell(info['seconds']), spell(info['was']))]
        if info.get('grown'):
            lines.append('_JKS_PROMPT_TEXT MSG="It is drawn %s%% %s, because of how much your %s shrinks."' % (abs(info['grown']), 'bigger' if info['grown'] > 0 else 'smaller', cfg['material']))
        lines += ['_JKS_PROMPT_TEXT MSG="Note: %s."' % clean(w) for w in info['warn']]
        lines += ['_JKS_PROMPT_TEXT MSG="Slicing it again in your slicer is always better. This is for when you can not. Look at it in the G-code viewer first, and stay with the first layers."']
        lines += self.change_end(target, ['_JKS_PROMPT_BUTTON LABEL="Add an 8 mm brim" CMD="JKS_ADD_BRIM FILE=%s WIDTH=8" STYLE=info' % target] if info.get('no_brim') else [])
        await self.gcode('\n'.join(lines))

    def _http_file(self, path, target):
        """A big file, straight to the disk."""
        req = urllib.request.Request(self.http + path)
        if self.api_key:
            req.add_header('X-Api-Key', self.api_key)
        with urllib.request.urlopen(req, timeout=120) as r, open(target, 'wb') as f:
            shutil.copyfileobj(r, f, 1 << 20)
            size = r.headers.get('Content-Length', '')
        if size.isdigit() and os.path.getsize(target) != int(size):
            raise ConnectionError('the download stopped halfway')

    def _http_send(self, name, source):
        """Upload a big file into the G-code folder without holding it in memory."""
        bnd = '----jks%d' % random.randint(10 ** 8, 10 ** 9)
        head = ('--%s\r\nContent-Disposition: form-data; name="root"\r\n\r\ngcodes\r\n--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n' % (bnd, bnd, name)).encode()
        foot = ('\r\n--%s--\r\n' % bnd).encode()

        def body():
            yield head
            with open(source, 'rb') as f:
                yield from iter(lambda: f.read(1 << 18), b'')
            yield foot
        req = urllib.request.Request(self.http + '/server/files/upload', data=body(), method='POST', headers={
            'Content-Type': 'multipart/form-data; boundary=' + bnd, 'Content-Length': str(len(head) + os.path.getsize(source) + len(foot))})
        if self.api_key:
            req.add_header('X-Api-Key', self.api_key)
        with urllib.request.urlopen(req, timeout=600) as r:
            r.read()

    async def slice_fetch(self, root, path):
        return await asyncio.get_event_loop().run_in_executor(
            None, self._http_bytes, '/server/files/%s/%s' % (root, urllib.parse.quote(path)), jks_slicer.MAX_BYTES + 1)

    def slice_renew(self, root, path, side, material):
        """A new version came in: the side that was picked may not be there any more, so look again."""
        now, new = (root, path, side, material), (root, path, -1, material)
        if new != now and now in self.slice_todo:
            self.slice_todo[self.slice_todo.index(now)] = new

    def slice_changed_mind(self, root, path, side, material):
        """Another side or material was picked for this STL, so what is being sliced now is not wanted."""
        return any(q[:2] == (root, path) and q != (root, path, side, material) for q in self.slice_todo)

    async def slice_newer(self, root, path):
        """Did another version come in while this one was sliced? Moonraker can tell one upload twice, so look."""
        if (root, path) not in self.slice_again:
            return False
        self.slice_again.discard((root, path))
        try:
            return zlib.crc32(await self.slice_fetch(root, path)) != self.slice_crc
        except Exception as e:                      # gone, or no connection: slicing it again finds out
            return getattr(e, 'code', 0) != 404

    def slice_show(self):
        """Pass on how far it is. Moonraker keeps every command in the console history, so only every 5 seconds and 5%."""
        q = self.slice_now
        if not q or '_JKS_SLICE_PROGRESS' not in self.commands or q['task'] and not q['task'].done():
            return
        now, pct = time.time(), q['pct']
        if q['shown'] is not None and (pct < q['shown'] + 5 and not (pct >= 99 > q['shown']) or now - q['at'] < 5):
            return
        took = now - q['t0']
        left = int(took * (100 - pct) / pct) if pct >= 8 and took > 4 else 0
        loud = pct // 25 > (q['shown'] or 0) // 25 and took > 15
        q['shown'], q['at'] = pct, now
        q['task'] = asyncio.ensure_future(self.gcode('_JKS_SLICE_PROGRESS FILE="%s" PERCENT=%d LEFT=%d PICTURE="%s"%s' % (
            clean(q['file']), pct, left, q['picture'] if os.path.exists(q['png']) else '', ' SAY=1' if loud else '')))

    async def slice_over(self):
        """Take the bar away."""
        q, self.slice_now = self.slice_now, None
        if q and q['shown'] is not None:
            await asyncio.wait([q['task']])
            if self.state == 'ready':               # after a restart it is gone anyway
                await self.gcode('_JKS_SLICE_PROGRESS')

    async def slice_listen(self, proc):
        """What the slicer prints: how far it is, and its answer at the end. Returns (answer, errors)."""
        async def answer():
            rest = b''
            async for line in proc.stdout:
                m = re.match(rb'(\d{1,3})%\s*$', line)
                if not m:
                    rest += line
                elif self.slice_now:
                    self.slice_now['pct'] = min(99, int(m.group(1)))
            return rest
        got = await asyncio.gather(answer(), proc.stderr.read())
        await proc.wait()
        return got

    async def slice_one(self, root, path, side=0, material=''):
        """True when it is dealt with, False to try again later because a print started."""
        self.slice_stop = False
        loop = asyncio.get_event_loop()
        name = os.path.basename(path)
        objs = {o.lower(): o for o in (await self.call('printer.objects.list'))['objects']}
        mats = [objs[o] for o in ('gcode_macro _jks_materials', 'gcode_macro _jks_user_materials') if o in objs]
        want = {'configfile': ['settings'], 'toolhead': ['axis_minimum', 'axis_maximum', 'max_accel']}
        want.update({m: ['db'] for m in mats})
        want.update({o: None for o in ('save_variables', 'mmu', 'print_stats') if o in objs})
        st = await self.query(want)
        db = {}
        for m in mats:
            db.update((st.get(m) or {}).get('db') or {})
        saved = (st.get('save_variables') or {}).get('variables') or {}
        cfg, missing = slice_cfg(name, st['configfile']['settings'], saved, st, db, material)
        self.sliced[slice_name(path, root)] = (root, path, material)
        self.slice_open.pop(slice_name(path, root), None)
        self.slice_again.discard((root, path))
        if not cfg:
            e = jks_slicer.Refuse(missing)
            e.materials = getattr(missing, 'materials', ())
            raise e
        cfg['label'] = 'exclude_object' in self.sections        # not in Klipper's settings: that section has no options
        target = slice_name(path, root)
        self.slice_base[target] = cfg['nozzle'], saved.get('jks_slice')
        cfg = slice_sets(cfg, slice_numbers(saved.get('jks_slice'), self.slice_opts.get(target) or {}, cfg['nozzle']))
        cfg['side'] = max(side, 0)
        # after a print, that part can still be on the bed
        after = self.slice_after or (st.get('print_stats') or {}).get('state') in ('complete', 'cancelled', 'error')
        data = await self.slice_fetch(root, path)
        self.slice_crc = zlib.crc32(data)
        folder = os.path.join(self.data_dir, 'slicer')
        os.makedirs(folder, exist_ok=True)
        base = os.path.join(folder, re.sub(r'[^\w.-]', '_', self.name))
        stl, out, png = base + '.stl', base + '.gcode', '%s_%08x.png' % (base, self.slice_crc)
        cfg['show'] = png
        proc = None
        for p in os.listdir(folder):                        # pictures of the last question
            if re.match(re.escape(os.path.basename(base)) + r'_[0-9a-f]{8}(_\d)?\.png(\.part)?$', p):
                os.remove(os.path.join(folder, p))
        try:
            with open(stl, 'wb') as f:
                f.write(data)
            if side < 0:
                asked = await self.slice_look(name, target, cfg, stl, png[:-4] + '_', (root, path, side, material))
                if asked is not None:
                    return asked
            crc, found = self.slice_sides.get(target, (None, None))
            if crc == self.slice_crc:
                cfg['sides'] = found
            elif cfg['side'] and crc is not None:           # it was picked for another version
                self.slice_renew(root, path, side, material)
                return False
            await self.say('slicing %s for %s...' % (name, cfg['material']))
            proc = await asyncio.create_subprocess_exec(sys.executable, os.path.abspath(jks_slicer.__file__), stl, out, json.dumps(cfg),
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1 << 20)
            t0 = time.time()
            self.slice_now = {'key': (root, path), 'file': name, 'pct': 0, 't0': t0, 'at': 0, 'shown': None, 'task': None,
                              'png': png, 'picture': 'slicer/' + os.path.basename(png)}
            wait = asyncio.ensure_future(self.slice_listen(proc))
            while not wait.done():
                await asyncio.wait([wait], timeout=2)
                if not wait.done() and (self.busy() or self.state != 'ready'):
                    return False                    # the printer comes first
                if not wait.done() and self.slice_stop:
                    self.slice_stop = False
                    await self.say('stopped slicing %s.' % name)
                    return True
                if not wait.done() and self.slice_changed_mind(root, path, side, material):
                    return True
                if not wait.done() and time.time() - t0 > SLICE_MAX:
                    raise jks_slicer.Refuse('it took longer than %d minutes. It is too detailed for this printer' % (SLICE_MAX // 60))
                if not wait.done():
                    self.slice_show()
            text, err = wait.result()
            try:
                info = json.loads(text.decode('utf-8'))
            except ValueError:
                raise RuntimeError((err.decode('utf-8', 'replace').strip().splitlines() or ['no answer from the slicer'])[-1])
            if 'refused' in info:
                e = jks_slicer.Refuse(info['refused'])
                e.sides, e.resize = info.get('sides') or [], bool(info.get('resize'))
                raise e
            with open(out, encoding='ascii') as f:
                gcode = f.read()
        finally:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass                            # it just finished
                await proc.wait()
            for p in (stl, out, out + '.part', png, png + '.part'):
                if os.path.exists(p):
                    os.remove(p)
        if self.busy():
            return False
        if await self.slice_newer(root, path):
            self.slice_renew(root, path, side, material)
            return False
        if self.slice_now and self.slice_now['shown'] is not None:
            self.slice_now['pct'] = 99                      # saving it takes a moment too
            self.slice_show()
        await loop.run_in_executor(None, lambda: self._http_upload(target, gcode, 'gcodes'))
        await self.slice_over()
        await self.slice_done(name, target, cfg, info, after)
        return True

    async def slice_look(self, name, target, cfg, stl, base, me):
        """Ask how it should lie. None: nothing to choose, so go on. True: asked. False: try again later."""
        proc = await asyncio.create_subprocess_exec(sys.executable, os.path.abspath(jks_slicer.__file__), stl, base, json.dumps(dict(cfg, look=True)),
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=1 << 20)
        try:
            wait, t0, said = asyncio.ensure_future(proc.stdout.readline()), time.time(), False
            while not wait.done():
                await asyncio.wait([wait], timeout=1)
                if not wait.done() and (self.busy() or self.state != 'ready'):
                    return False
                if not wait.done() and self.slice_stop:
                    self.slice_stop = False
                    await self.say('stopped slicing %s.' % name)
                    return True
                if not wait.done() and not said and time.time() - t0 > 3:
                    said = True
                    await self.say('looking at the ways %s can lie on the bed...' % name)
            try:
                got = json.loads(wait.result().decode('utf-8'))
                found, ways, best = got['found'], got['ways'], got['best']
            except (ValueError, KeyError):                  # refused or broken: slicing it says why
                return None
            self.slice_sides[target] = self.slice_crc, found
            if len(ways) < 2:
                if ways and ways != [0]:                    # only another side fits: slicing it says so, with a button
                    del self.slice_sides[target]
                return None
            lines = ['_JKS_PROMPT_OPEN TITLE="How should %s lie?"' % clean(name),
                     '_JKS_PROMPT_TEXT MSG="Pick one and it gets sliced for %s. Low and flat with nothing hanging over prints best."' % cfg['material']]
            found = jks_slicer.bigger(found, cfg.get('scale', 100) / 100.0)      # as big as it gets printed
            extra = [t for t in ('%d%% of its size' % cfg['scale'] if cfg.get('scale', 100) != 100 else '', '%d copies' % cfg['copies'] if cfg.get('copies', 1) > 1 else '') if t]
            if extra:
                lines.append('_JKS_PROMPT_TEXT MSG="%s."' % ', '.join(extra))
            for i in ways:
                x, y, z = found[i]['size']
                hang = round(found[i]['hang'] / 100, 1)
                lines.append('_JKS_PROMPT_BUTTON LABEL="%s%d x %d down, %d tall, %s" CMD="_JKS_SLICE_SIDE FILE=%s SIDE=%d"%s' % (
                    'As it is: ' if i == 0 else 'Turned: ', round(x), round(y), round(z), 'no overhangs' if hang < 0.05 else '%s cm2 hangs' % hang,
                    target, i, ' STYLE=primary' if i == best else ''))
            lines += ['_JKS_PROMPT_BUTTON LABEL="Settings" CMD="_JKS_SLICE_SET FILE=%s SIDE=-1"' % target,
                      '_JKS_PROMPT_BUTTON LABEL="Not now" CMD="_JKS_SLICE_SIDE FILE=%s SIDE=-2" FOOTER=1' % target, '_JKS_PROMPT_SHOW']
            tell = '_JKS_SLICE_SIDES FILE=%s NAME="%s" SIDES=%s BEST=%d' % (
                target, clean(name), ','.join('%d:%d:%d:%d:%s' % (i, *(round(v) for v in found[i]['size']), round(found[i]['hang'] / 100, 1)) for i in ways), best)
            deck = '_JKS_SLICE_SIDES' in self.commands
            if not await self.gcode('\n'.join([tell] * deck + lines)):
                return False
            self.slice_open[target] = name
            done = asyncio.ensure_future(proc.wait())       # it draws the pictures now, but nobody has to wait for those
            while not done.done():
                await asyncio.wait([done], timeout=0.5)
                if not done.done() and (self.busy() or self.state != 'ready' or self.slice_changed_mind(*me) or me[:2] in self.slice_again):
                    return True
            if deck and not self.slice_changed_mind(*me) and os.path.exists('%s%d.png' % (base, ways[-1])):
                await self.gcode('%s PICTURES="slicer/%s"' % (tell, os.path.basename(base)))
            return True
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()

    def slice_once(self, target, args):
        """COPIES= and SCALE= given with the command, for this file."""
        for k in SLICE_ONCE:
            got = slice_number(k, args.get(k)) if args.get(k) not in (None, '') else None
            if got is not None:
                self.slice_opts.setdefault(target, {})[k] = got

    @staticmethod
    def side_buttons(target, sides):
        """One popup button for each other way to lay the part down."""
        return ['_JKS_PROMPT_BUTTON LABEL="Turn it: %d x %d down, %d tall%s" CMD="_JKS_SLICE_SIDE FILE=%s SIDE=%d"'
                % (q['size'][0], q['size'][1], q['size'][2], ', no overhangs' if q['hang'] < 0.05 else ', %s cm2 hangs' % q['hang'], target, q['side'])
                for q in sides[:3]]

    async def slice_settings(self, target, key, side):
        """The Settings popup: walls shows the numbers to pick from, walls:4 picks one, and Slice it uses them."""
        nozzle, saved = self.slice_base.get(target, (0.4, {}))
        chosen = self.slice_opts.setdefault(target, {})
        key, _, value = key.lower().partition(':')
        pick = next((q for q in SLICE_NUMS if q[0] == key), None)
        if pick and value:
            got = slice_number(key, value, nozzle)
            chosen[key] = 'auto' if got is None else got
            pick = None
        now = slice_numbers(saved, chosen, nozzle)
        show = slice_show(now, nozzle)
        cmd = 'CMD="_JKS_SLICE_SET FILE=%s SIDE=%d SET=%%s"' % (target, side)
        title = clean(os.path.basename(self.sliced[target][1]))
        if pick:
            _, label, unit, values = pick
            values = [slice_number(key, v * nozzle, nozzle) for v in values] if key == 'layer' else list(values)
            if key in now:
                values.append(now[key])
            order = sorted({v for v in values if not isinstance(v, str)})
            values = [v for v in dict.fromkeys(values) if isinstance(v, str)] + order
            lines = ['_JKS_PROMPT_OPEN TITLE="%s: %s"' % (label, title)]
            for v in values:
                text = {'auto': 'automatic'}.get(v, v) if isinstance(v, str) else unit % v
                lines.append('_JKS_PROMPT_BUTTON LABEL="%s" %s%s' % (text, cmd % ('%s:%s' % (key, v)), ' STYLE=primary' if text == show[key] else ''))
            lines += ['_JKS_PROMPT_BUTTON LABEL="Back" %s FOOTER=1' % (cmd % 'show'), '_JKS_PROMPT_SHOW']
        else:
            lines = ['_JKS_PROMPT_OPEN TITLE="Settings: %s"' % title,
                     '_JKS_PROMPT_TEXT MSG="Press one to pick another number. Temperature, flow, retraction and the bed come from your printer and your JKS tests."']
            lines += ['_JKS_PROMPT_BUTTON LABEL="%s: %s" %s' % (label, show[k], cmd % k) for k, label, _, _ in SLICE_NUMS]
            lines.append('_JKS_PROMPT_BUTTON LABEL="Slice it" CMD="_JKS_SLICE_SIDE FILE=%s SIDE=%d" STYLE=primary' % (target, side))
            keep = {k: v for k, v in now.items() if k not in SLICE_ONCE}
            if keep != slice_numbers(saved, {}, nozzle):
                lines.append('_JKS_PROMPT_BUTTON LABEL="Use these for every STL" CMD="JKS_SLICE_NUMBERS %s"'
                             % ' '.join('%s=%s' % (k.upper(), {'off': 0}.get(now.get(k, 'auto'), now.get(k, 'auto'))) for k, _, _, _ in SLICE_NUMS if k not in SLICE_ONCE))
            lines += ['_JKS_PROMPT_BUTTON LABEL="Close" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']
        await self.gcode('\n'.join(lines))

    async def slice_material(self, name, target, why, materials, side):
        await self.gcode('\n'.join(['_JKS_PROMPT_OPEN TITLE="%s: which material?"' % clean(name), '_JKS_PROMPT_TEXT MSG="%s"' % clean(why)]
                                   + ['_JKS_PROMPT_BUTTON LABEL="Slice it for %s" CMD="_JKS_SLICE_SIDE FILE=%s SIDE=%d MATERIAL=%s"' % (m, target, side, m)
                                      for m in materials if re.match(r'[A-Z0-9+-]+$', m)]
                                   + ['_JKS_PROMPT_BUTTON LABEL="Cancel" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']))

    async def slice_refused(self, name, target, why, sides, side=0, resize=False):
        await self.gcode('\n'.join(['_JKS_PROMPT_OPEN TITLE="%s was not sliced"' % clean(name), '_JKS_PROMPT_TEXT MSG="%s."' % clean(why).rstrip('.')]
                                   + ['_JKS_PROMPT_TEXT MSG="It may work lying on another side."'][:len(sides)] + self.side_buttons(target, sides)
                                   + ['_JKS_PROMPT_BUTTON LABEL="Another size" CMD="_JKS_SLICE_SET FILE=%s SIDE=%d SET=scale"' % (target, max(side, 0))] * resize
                                   + ['_JKS_PROMPT_BUTTON LABEL="Close" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']))

    async def slice_done(self, name, target, cfg, info, after=False):
        h, m = divmod(int(info['seconds'] * 1.1) // 60 + 1, 60)     # its times are a little short
        lines = ['_JKS_PROMPT_OPEN TITLE="%s is sliced"' % clean(name),
                 '_JKS_PROMPT_TEXT MSG="%s%s, %sC, bed %sC. %s x %s x %s mm. %d wall%s, %d%% infill, %s mm layers. About %s g and %s."'
                 % (cfg['material'], ' on T%d' % cfg['tool'] if cfg.get('tool') is not None else '', cfg['nozzle_temp'], cfg['bed_temp'],
                    info['size'][0], info['size'][1], info['size'][2], info['walls'], 's'[:info['walls'] != 1], info['infill'], info['layer'], info['grams'], '%d h %d min' % (h, m) if h else '%d min' % m)]
        if info.get('copies', 1) > 1 or info.get('scale', 100) != 100:
            lines.append('_JKS_PROMPT_TEXT MSG="%s"' % ' '.join(['%d copies, and the size is of one.' % info['copies']] * (info.get('copies', 1) > 1)
                                                               + ['Printed at %d%% of its size.' % info['scale']] * (info.get('scale', 100) != 100)))
        if info['brim']:
            lines.append('_JKS_PROMPT_TEXT MSG="It gets a %d mm brim so it stays put."' % info['brim'])
        if info.get('supports'):
            lines.append('_JKS_PROMPT_TEXT MSG="It has supports, to snap off after. To go without, press Settings."')
        lines += ['_JKS_PROMPT_TEXT MSG="Note: %s."' % clean(w) for w in info['warn']]
        if info.get('sides'):
            lines.append('_JKS_PROMPT_TEXT MSG="Lying on another side it needs less support. Turning it slices it again."')
        if after:
            lines.append('_JKS_PROMPT_TEXT MSG="Is the bed clear? Take the last print off before you press Print it."')
        lines += ['_JKS_PROMPT_TEXT MSG="It is saved as %s in your G-code files. To see it before it prints, press Look at it first."' % target,
                  '_JKS_PROMPT_BUTTON LABEL="Print it" CMD="_JKS_SLICE_PRINT FILE=%s" STYLE=%s' % (target, 'warning' if info['warn'] or after else 'primary'),
                  '_JKS_PROMPT_BUTTON LABEL="Look at it first" CMD="_JKS_SLICE_LOOK FILE=%s"' % target,
                  *self.side_buttons(target, info.get('sides') or []),
                  '_JKS_PROMPT_BUTTON LABEL="Settings" CMD="_JKS_SLICE_SET FILE=%s SIDE=%d"' % (target, cfg.get('side') or 0),
                  *['_JKS_PROMPT_BUTTON LABEL="Next: %s" CMD="_JKS_SLICE_SIDE FILE=%s SIDE=-1"' % (clean(n), t) for t, n in list(self.slice_open.items())[:1]],
                  '_JKS_PROMPT_BUTTON LABEL="Not now" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']
        tries = 0
        for _ in range(60):             # Klipper may just be restarting: the popup waits for it
            if self.state == 'ready':
                tries += 1
                if await self.gcode('\n'.join(lines)) or tries == 3 and self.state == 'ready':
                    break
            await asyncio.sleep(SLICE_WAIT)

    async def newest_stl(self):
        got = await self.call('server.files.get_directory', {'path': 'gcodes'})
        files = [f for f in got.get('files') or [] if MODEL.search(f.get('filename', ''))]
        return max(files, key=lambda f: f.get('modified') or 0)['filename'] if files else ''

    async def page_model(self):
        if self.state == 'ready':
            try:
                want = {'save_variables': ['variables']}
                if self.cal_macro:
                    want[self.cal_macro] = ['machine', 'names']
                st = await self.query(want)
                self.page_seen = ((st.get('save_variables') or {}).get('variables') or {}, st.get(self.cal_macro) or {})
            except Exception as e:
                log(self.name, 'could not read the results for the JKS page: %s' % e)
        return jks_page.model(self.name, self.page_seen[0], self.page_seen[1],
                              jks_page.read_history(self.cal_path()), self.state)

    def soak_save(self, rec):
        path = os.path.join(self.data_dir, 'soak', re.sub(r'[^\w.-]', '_', self.name) + '.jsonl')
        try:
            add_history(path, rec)
        except (OSError, ValueError) as e:
            log(self.name, 'could not save the soak history: %s' % e)

    # ---- typo catcher
    # ---- automatic speed test
    async def speed_run(self, script):
        """One try. The step counts after homing, or None if the test was stopped."""
        self.speed_steps = None
        if not await self.gcode(script, timeout=300):
            raise SpeedTestOver('Klipper refused a move, so the test ended. The reason is in the console just above.')
        for _ in range(30):             # the counts come as console text, just before or after the answer
            if self.speed_steps:
                break
            if not await self.speed_on():
                return None
            await asyncio.sleep(0.1)
        return self.speed_steps if await self.speed_on() else None

    # ---- printer.cfg
    def _http_get(self, path):
        req = urllib.request.Request(self.http + path)
        if self.api_key:
            req.add_header('X-Api-Key', self.api_key)
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode('utf-8')

    def _http_bytes(self, path, most):
        req = urllib.request.Request(self.http + path)
        if self.api_key:
            req.add_header('X-Api-Key', self.api_key)
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(most)
            size = r.headers.get('Content-Length', '')
        if size.isdigit() and len(data) < min(int(size), most):
            raise ConnectionError('the download stopped halfway')
        return data

    def _http_upload(self, path, text, root='config'):
        folder, name = os.path.split(path)
        bnd = '----jks%d' % random.randint(10 ** 8, 10 ** 9)
        parts = []
        for k, v in (('root', root), ('path', folder)):
            parts.append('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (bnd, k, v))
        parts.append('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
                     'Content-Type: application/octet-stream\r\n\r\n' % (bnd, name))
        body = ''.join(parts).encode() + text.encode('utf-8') + ('\r\n--%s--\r\n' % bnd).encode()
        req = urllib.request.Request(self.http + '/server/files/upload', data=body, method='POST',
                                     headers={'Content-Type': 'multipart/form-data; boundary=' + bnd})
        if self.api_key:
            req.add_header('X-Api-Key', self.api_key)
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()

    async def cfg_read(self, path):
        try:
            return await asyncio.get_event_loop().run_in_executor(
                None, self._http_get, '/server/files/config/' + urllib.parse.quote(path))
        except Exception:
            return None

    async def cfg_write(self, path, text):
        await asyncio.get_event_loop().run_in_executor(None, self._http_upload, path, text)

    async def set_printer_cfg(self, section, new, why):
        """_set_printer_cfg, but a failed upload or a dropped connection is told to the user, not lost."""
        try:
            return await self._set_printer_cfg(section, new, why)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log(self.name, 'printer.cfg: %r' % e)
            await self.say('printer.cfg was not changed: Engine hit a problem (%s).' % (str(e) or type(e).__name__))
            return False

    async def _put_back(self, path, old, backup, why, restart=False):
        """The change failed half way: put the old file back, and say so either way."""
        log(self.name, 'printer.cfg (%s): %s' % (path, why))
        try:
            await self.cfg_write(path, old)
            ok = await self.cfg_read(path) == old
        except Exception as e:
            log(self.name, 'printer.cfg (%s): %r' % (path, e))
            ok = False
        if restart:                     # Klipper is down: it can't show a message until it is back up
            await self.call('machine.services.restart', {'service': 'klipper'})
            await asyncio.sleep(15)
        if ok:
            await self.say('%s, so the old %s is back.' % (why, path))
        else:
            await self.say('%s, and JKS could not put the old %s back. Copy %s over it before you restart Klipper.' % (why, path, backup))
        return False

    async def _set_printer_cfg(self, section, new, why):
        """Change options in printer.cfg (or the file it includes that has the section), then restart Klipper."""
        if self.busy():
            await self.say("printer.cfg was not changed: the printer is busy. Try again when it is idle.")
            return False
        info = await self.call('printer.info')
        root = os.path.basename(info.get('config_file') or 'printer.cfg')
        files = [f['path'] for f in (await self.call('server.files.list', {'root': 'config'}) or [])]
        cache = {}
        async def load(p):
            if p not in cache:
                cache[p] = await self.cfg_read(p)
            return cache[p]
        # find_section reads as it goes, so fill the cache by walking the includes first
        todo, seen = [root], set()
        while todo:
            p = todo.pop(0)
            if p in seen:
                continue
            seen.add(p)
            t = await load(p)
            if t:
                here = os.path.dirname(p)
                for pat in cfg_includes(t.split(SAVE_CONFIG_MARK)[0]):
                    full = os.path.normpath(os.path.join(here, pat)).replace('\\', '/')
                    todo.extend(sorted(f for f in files if fnmatch.fnmatchcase(f, full)) if any(c in full for c in '*?[') else [full])
        where = find_section(files, root, section, lambda p: cache.get(p))
        if len(where) != 1:
            await self.say('printer.cfg was not changed: [%s] is in %s, so JKS could not tell which one to change. Set %s by hand.'
                                  % (section, ', '.join(where) or 'no file Klipper reads', ', '.join('%s: %s' % kv for kv in new.items())))
            return False
        path, old = where[0], cache[where[0]]
        stamp = time.strftime('%Y%m%d_%H%M%S')
        text, changes = edit_section(old, section, new, 'JKS %s %s' % (why, time.strftime('%d %b %Y')))
        if not changes:
            await self.say('printer.cfg already has those numbers - nothing to change.')
            return True
        backup = '%s.jks-%s.bak' % (path, stamp)        # .bak, so an [include *.cfg] never picks it up
        await self.cfg_write(backup, old)
        if await self.cfg_read(backup) != old:
            await self.say('printer.cfg was not changed: the backup copy could not be saved.')
            return False
        try:
            await self.cfg_write(path, text)
            saved = await self.cfg_read(path) == text
        except Exception as e:
            log(self.name, 'printer.cfg: %r' % e)
            saved = False
        if not saved:
            return await self._put_back(path, old, backup, 'printer.cfg was not changed: the new file did not save properly')
        said = ', '.join('%s %s to %s' % (o, a if a is not None else '(not set)', b) for o, a, b in changes)
        log(self.name, 'printer.cfg (%s): %s, backup %s' % (path, said, backup))
        await self.say('changed %s in %s. The old lines are kept as comments, and a full copy is in %s. Restarting Klipper...'
                       % (said, path, backup))
        try:
            await self.call('machine.services.restart', {'service': 'klipper'})
        except Exception as e:
            log(self.name, 'restart klipper: %r' % e)
            return await self._put_back(path, old, backup, 'Klipper could not be restarted with the change')
        for _ in range(45):             # did Klipper like it?
            await asyncio.sleep(2)
            try:
                st = (await self.call('printer.info')).get('state')
            except Exception:
                continue
            if st == 'ready':
                return True
            if st == 'error':
                return await self._put_back(path, old, backup, 'Klipper would not start with the change', restart=True)
        return None

    async def install_plugin_safe(self, name):
        try:
            await self.install_plugin(name)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log(self.name, 'plugin %s: %r' % (name, e))
            await self.gcode('_JKS_PLUGIN_DONE TITLE="Not installed" MSG="%s"' % gcode_say_text(
                'Engine hit a problem (%s). Any printer.cfg or moonraker.conf change has a .bak copy next to it.' % (str(e) or type(e).__name__)))

    async def install_plugin(self, name):
        """Download a Klipper plugin, link it, add its printer.cfg section and Moonraker update block. Asked twice in Macro first."""
        p = PLUGINS.get(name)
        async def done(title, msg):
            log(self.name, 'plugin %s: %s' % (name, msg))
            await self.gcode('_JKS_PLUGIN_DONE TITLE="%s" MSG="%s"' % (gcode_say_text(title), gcode_say_text(msg)))
        if not p:
            return await done('Not installed', 'JKS does not know a plugin called %s.' % name)
        if self.busy():
            return await done('Not installed', 'The printer is busy. Try again when it is idle.')
        info = await self.call('printer.info')
        klipper = os.path.expanduser(info.get('klipper_path') or '~/klipper')
        extras = os.path.join(klipper, 'klippy', 'extras')
        cfg_file = info.get('config_file') or ''
        if not os.path.isdir(extras) or not os.path.isfile(cfg_file):
            return await done('Not installed', "JKS Engine is not running on the printer itself, so it can't install plugins. "
                              'Install %s by hand from %s.' % (name, p['repo']))
        st = await self.query({'configfile': ['settings']})
        section = plugin_section(name, st['configfile']['settings'])
        if not section:
            return await done('Not installed', '%s needs two motors on one axis and an accelerometer in printer.cfg.' % name)
        repo = os.path.join(os.path.expanduser('~'), p['dir'])
        loop = asyncio.get_event_loop()
        def run(*cmd):
            import subprocess
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            return r.returncode, (r.stdout + r.stderr).strip()
        # 1. download (or keep the copy that is there)
        if not os.path.isdir(os.path.join(repo, '.git')):
            if os.path.exists(repo):
                return await done('Not installed', '%s already exists and is not a download of %s. Move it, then try again.' % (repo, name))
            await self.say('downloading %s...' % name)
            rc, out = await loop.run_in_executor(None, run, 'git', 'clone', p['repo'], repo)
            if rc:
                return await done('Not installed', 'The download failed: %s' % out[-200:])
        # 2. link it where Klipper looks, and keep Klipper's own updates from seeing it as a change
        link = os.path.join(extras, p['module'])
        if os.path.lexists(link) and os.path.realpath(link) != os.path.realpath(os.path.join(repo, p['module'])):
            return await done('Not installed', '%s is already in Klipper and is not the downloaded one. Left alone.' % link)
        if not os.path.lexists(link):
            os.symlink(os.path.join(repo, p['module']), link)
        excl = os.path.join(klipper, '.git', 'info', 'exclude')
        entry = 'klippy/extras/' + p['module']
        try:
            have = open(excl, encoding='utf-8').read() if os.path.exists(excl) else ''
            if entry not in have.splitlines():
                with open(excl, 'a', encoding='utf-8') as f:
                    f.write(('' if not have or have.endswith('\n') else '\n') + entry + '\n')
        except OSError:
            pass
        stamp = time.strftime('%Y%m%d_%H%M%S')
        note = 'JKS %s - added by JKS, which also made a .bak copy of this file' % time.strftime('%d %b %Y')
        # 3. Moonraker's update block, so Mainsail / Fluidd keep it up to date (before Klipper, which may restart Moonraker's view)
        mr = os.path.join(os.path.dirname(cfg_file), 'moonraker.conf')
        mr_said = ''
        if os.path.isfile(mr):
            old_mr = open(mr, encoding='utf-8').read()
            new_mr = add_section(old_mr, update_block(name, repo), note)
            if new_mr is not None:
                bak = '%s.jks-%s.bak' % (mr, stamp)
                with open(bak, 'w', encoding='utf-8') as f:
                    f.write(old_mr)
                with open(mr, 'w', encoding='utf-8') as f:
                    f.write(new_mr)
                mr_said = ' Added its update entry to moonraker.conf (copy in %s).' % os.path.basename(bak)
        # 4. printer.cfg section, with a .bak, restart, put back if Klipper won't start
        old = open(cfg_file, encoding='utf-8').read()
        text = add_section(old, section, note)
        if text is not None:
            bak = '%s.jks-%s.bak' % (cfg_file, stamp)
            with open(bak, 'w', encoding='utf-8') as f:
                f.write(old)
            with open(cfg_file, 'w', encoding='utf-8') as f:
                f.write(text)
            await self.say('installed %s, added [%s] to printer.cfg (copy in %s).%s Restarting Klipper...'
                           % (name, name, os.path.basename(bak), mr_said))
            await self.call('machine.services.restart', {'service': 'klipper'})
            ok = None
            for _ in range(45):
                await asyncio.sleep(2)
                try:
                    stt = (await self.call('printer.info')).get('state')
                except Exception:
                    continue
                if stt in ('ready', 'error'):
                    ok = stt == 'ready'
                    break
            if ok is False:
                with open(cfg_file, 'w', encoding='utf-8') as f:
                    f.write(old)
                await self.call('machine.services.restart', {'service': 'klipper'})
                await asyncio.sleep(15)
                return await done('Not installed', "Klipper would not start with [%s], so JKS put the old printer.cfg back. "
                                  'The download is still in %s.' % (name, repo))
            await asyncio.sleep(5)
        if mr_said:     # last: restarting Moonraker drops Engine's link for a moment
            await done('%s installed' % name, '%s is installed and on in printer.cfg (%s). Mainsail can update it from now on.'
                       % (name, p['why']))
            await asyncio.sleep(1)
            await self.call('machine.services.restart', {'service': 'moonraker'})
            return
        await done('%s installed' % name, '%s is installed and on in printer.cfg (%s).' % (name, p['why']))

    async def speed_cfg(self, v, a):
        if await self.set_printer_cfg('printer', {'max_velocity': int(v), 'max_accel': int(a)}, 'speed test') is True:
            await asyncio.sleep(5)      # let JKS boot first
            # sent straight to Klipper, not through a macro: plain Python text, no Jinja braces
            await self.gcode('SAVE_VARIABLE VARIABLE=jks_speed_use VALUE="{}"\n'
                             '_JKS_NOTIFY TITLE="printer.cfg changed" MSG="max_velocity is now %d and max_accel %d. '
                             'The old lines are still in printer.cfg as comments."' % (v, a))

    def speed_log_path(self):
        return os.path.join(self.data_dir, 'speed_test', re.sub(r'[^\w.-]', '_', self.name) + '.jsonl')

    def speed_log(self, rec):
        rec.setdefault('t', int(time.time()))
        try:
            add_history(self.speed_log_path(), rec, max_bytes=500000, sync=True)
        except (OSError, ValueError) as e:
            log(self.name, 'could not write the speed test log: %s' % e)

    async def speed_unfinished(self):
        """After a restart: say how far a speed test got if it never finished. Once."""
        try:
            with open(self.speed_log_path(), encoding='utf-8') as f:
                recs = [json.loads(x) for x in f.readlines()[-400:] if x.strip()]
        except (OSError, ValueError):
            return
        text = speed_log_summary(recs)
        if text and (not self.speed_task or self.speed_task.done()):
            self.speed_log({'kind': 'reported'})
            await self.gcode('_JKS_ENGINE_WARN TITLE="Speed test did not finish" MSG="%s"' % gcode_say_text(text))

    async def speed_on(self):
        st = await self.query({'gcode_macro _JKS_SPEED_AUTO': ['running']})
        return bool((st.get('gcode_macro _JKS_SPEED_AUTO') or {}).get('running'))

    async def speed_test(self):
        try:
            st = await self.query({'configfile': ['settings'], 'gcode_macro _JKS_SPEED_AUTO': None})
            t = SpeedTest(self, st['configfile']['settings'], st['gcode_macro _JKS_SPEED_AUTO'])
            r = await t.run()
            if t.curve_result:
                # sent straight to Klipper, not through a macro: plain Python text, no Jinja
                await self.gcode('SAVE_VARIABLE VARIABLE=jks_speed_curve VALUE="%s"' % repr(t.curve_result).replace(' ', ''))
            if t.synced:
                r['msg'] = 'Motor sync first: %s %s' % (t.synced, r['msg'])
        except SpeedTestOver as e:
            if not str(e):              # stopped from the popup: Macro has already said so
                self.speed_log({'kind': 'done', 'stopped': True})
                return
            r = {'v': 0, 'a': 0, 'title': 'Speed test ended', 'msg': str(e)}
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log(self.name, 'speed test: %r' % e)
            r = {'v': 0, 'a': 0, 'title': 'Speed test ended', 'msg': 'Engine hit a problem and ended the test (%s).' % (str(e) or type(e).__name__)}
        log(self.name, 'speed test: ' + r['msg'])
        self.speed_log({'kind': 'done', 'v': r['v'], 'a': r['a'], 'msg': r['msg']})
        await self.gcode('_JKS_SPEED_AUTO_DONE V=%d A=%d NOLIMIT=%d CURVE=%d TITLE="%s" MSG="%s"'
                         % (r['v'], r['a'], r.get('nolimit', 0), r.get('curve', 0), r['title'], gcode_say_text(r['msg'])))

    async def get_position(self):
        self.position = None
        if not await self.gcode('GET_POSITION'):
            return None
        for _ in range(30):
            if self.position:
                break
            await asyncio.sleep(0.1)
        return self.position

    async def motor_sync_run(self):
        """SYNC_MOTORS, then what it did in plain words."""
        self.sync_lines = []
        try:
            ok = await self.gcode('SYNC_MOTORS', timeout=600)
            await asyncio.sleep(0.5)        # the last lines can come just after the answer
        finally:
            lines, self.sync_lines = self.sync_lines, None
        if not ok:
            return 'SYNC_MOTORS did not finish - the reason is in the console.'
        text = sync_summary(lines)
        log(self.name, 'motor sync: ' + (text or 'no result lines seen'))
        return text or 'SYNC_MOTORS ran. Its numbers are in the console.'

    async def shaper_run(self, axis=''):
        """axis: x or y to measure only that one, '' for both."""
        try:
            st = await self.query({'configfile': ['settings'], 'toolhead': ['max_accel']})
            cfg_accel = int(float(st['configfile']['settings'].get('printer', {}).get('max_accel', 0) or 0))
            self.sync_lines = []
            try:
                # is the sensor itself fine? A command this Klipper lacks just leaves its line out
                for cmd in accel_query(st['configfile']['settings'].get('resonance_tester', {})) + ['MEASURE_AXES_NOISE']:
                    await self.gcode(cmd, timeout=60)
                await asyncio.sleep(0.5)
                stop, note = accel_health(self.sync_lines)
                if stop:
                    return await self.shaper_done('Input shaper not started', stop)
                ok = await self.gcode('SHAPER_CALIBRATE' + (' AXIS=' + axis.upper() if axis else ''), timeout=1200)
                await asyncio.sleep(0.5)
            finally:
                lines, self.sync_lines = self.sync_lines, None
            if not ok:
                return await self.shaper_done('Input shaper ended', 'Klipper stopped the test - the reason is in the console just above.')
            fits = shaper_fits(lines)
            psd = {}
            for ax, a in fits.items():
                if a['file'] and os.path.exists(a['file']):
                    with open(a['file'], encoding='utf-8') as f:
                        psd[ax] = read_psd(f.read())
            r = shaper_summary(fits, psd, cfg_accel)
            if note and fits:
                r['msg'] = note + ' | ' + r['msg']
        except asyncio.CancelledError:
            raise
        except Exception as e:
            return await self.shaper_done('Input shaper ended', 'Engine hit a problem (%s).' % (str(e) or type(e).__name__))
        extra = ''.join(' %s="%s"' % (k.upper(), r[k]) for k in ('x', 'y') if k in r)
        await self.shaper_done(r['title'], r['msg'], extra + (' ACCEL=%d' % r['accel'] if r['accel'] else ''))

    async def shaper_done(self, title, msg, extra=''):
        log(self.name, 'shaper: ' + msg)
        await self.gcode('_JKS_SHAPER_DONE TITLE="%s" MSG="%s"%s' % (gcode_say_text(title), gcode_say_text(msg), extra))

    async def belts_done(self, title, msg, extra=''):
        log(self.name, 'belts: ' + msg)
        await self.gcode('_JKS_BELTS_DONE TITLE="%s" MSG="%s"%s' % (gcode_say_text(title), gcode_say_text(msg), extra))

    async def motor_sync(self):
        try:
            text = await self.motor_sync_run()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            text = 'Engine hit a problem (%s).' % (str(e) or type(e).__name__)
        await self.belts_done('Motor sync', text[0].upper() + text[1:])

    async def belt_compare(self):
        try:
            got = {}
            for belt, axis in (('a', '1,1'), ('b', '1,-1')):       # 1,1 moves only motor A, 1,-1 only motor B
                self.res_file = None
                if not await self.gcode('TEST_RESONANCES AXIS=%s OUTPUT=resonances NAME=jks_belt_%s' % (axis, belt), timeout=900):
                    return await self.belts_done('Belt compare ended', 'Klipper refused the test - the reason is in the console just above.')
                for _ in range(30):
                    if self.res_file:
                        break
                    await asyncio.sleep(0.1)
                if not self.res_file or not os.path.exists(self.res_file):
                    return await self.belts_done('Belt compare ended', 'Engine could not read the result file Klipper wrote. Belt compare '
                                                 'needs JKS Engine running on the printer itself, not on another computer.')
                with open(self.res_file, encoding='utf-8') as f:
                    got[belt] = read_psd(f.read())
            r = belt_result(got['a'], got['b'])
        except asyncio.CancelledError:
            raise
        except Exception as e:
            return await self.belts_done('Belt compare ended', 'Engine hit a problem (%s).' % (str(e) or type(e).__name__))
        await self.belts_done(r['title'], r['msg'], ' A=%s B=%s' % (r['a'], r['b']) if r['a'] and r['b'] else '')

    async def measure_axis(self, axis, point='far'):
        st = await self.query({'configfile': ['settings']})
        cfg = st['configfile']['settings']
        kin = cfg['printer']['kinematics']
        before = await self.get_position()
        if not before:
            return await self.say('could not read the motor positions, so nothing was measured.')
        if not await self.gcode('G28 %s' % axis.upper(), timeout=600):
            return await self.say('homing %s failed, so nothing was measured. If it ran out of travel before the switch, the axis is '
                                  'more than 1.5 times longer than printer.cfg says: raise position_max a bit by hand and measure again.' % axis.upper())
        after = await self.get_position()
        if not after:
            return await self.say('could not read the motor positions after homing, so nothing was measured.')
        r = size_result(cfg, kin, axis, before, after)
        log(self.name, 'measured %s %s: %r' % (axis, point, r))
        if axis != 'z':
            # X and Y: Macro collects the bed edges and the far end, then works out the changes
            return await self.gcode('_JKS_SIZE_MARK AXIS=%s POINT=%s POS=%.1f' % (axis, point, r['far']))
        if r['travel'] < 20:
            return await self.say('%s only moved %.1f mm while homing - was it pushed to the far end? Try again.' % (axis.upper(), r['travel']))
        fmt = lambda x: ('%d' % x) if x == int(x) else ('%.1f' % x)
        await self.gcode('_JKS_SIZE_DONE AXIS=%s TRAVEL=%.1f OPT=%s VAL=%s OLD=%s FAR="%s"'
                         % (axis, r['travel'], r['opt'], fmt(r['val']), fmt(r['old']), gcode_say_text('%.1f' % r['far'])))

    async def on_gcode_response(self, line):
        if self.sync_lines is not None:
            self.sync_lines.append(line)
        mo = RES_FILE.search(line)
        if mo:
            self.res_file = mo.group(1)
            return
        pos = position_report(line) if 'mcu:' in line else None
        if pos:
            self.position = pos
        counts = step_counts(line)
        if counts:
            self.speed_steps = counts
            return
        mo = re.search(r'Unknown command:\s*"([^"]+)"', line, re.I)
        if not mo:
            return
        cmd = mo.group(1).upper()
        if re.match(r'^[GMTD]\d', cmd):           # slicer codes Klipper doesn't have
            return
        now = time.time()
        if now - self.typo_seen.get(cmd, 0) < 600:
            return
        self.typo_seen[cmd] = now
        await self.say(self.suggest(cmd))

    def suggest(self, cmd):
        pool = [c for c in self.commands if cmd.startswith('_') or not c.startswith('_')]
        starts = [c for c in pool if c.startswith(cmd) and c != cmd][:3]
        def score(c):
            # a typo near the start of a long name still scores well: JKS_CANCLE -> JKS_CANCEL_PRINT
            r = difflib.SequenceMatcher(None, cmd, c).ratio()
            p = difflib.SequenceMatcher(None, cmd, c[:len(cmd)]).ratio()
            return max(r, p - 0.05)
        scored = sorted(((score(c), c) for c in pool), key=lambda t: (-t[0], len(t[1])))
        close = [c for sc, c in scored if sc >= 0.7][:4]
        if cmd.startswith('JKS'):
            close.sort(key=lambda c: not c.startswith('JKS'))
        picks = []
        for c in starts + close:
            if c not in picks:
                picks.append(c)
        picks = picks[:3]
        tail = ' JKS_HELP lists every command.' if self.has_jks else ''
        if picks:
            return '%s is not a command. Did you mean %s?%s' % (cmd, ' or '.join(picks), tail)
        return '%s is not a command.%s' % (cmd, tail)

    # ---- crash explainer
    async def on_crash(self, state, message):
        if self.beat_task:
            self.beat_task.cancel()
        if not message:
            try:
                q = await self.call('printer.objects.query', {'objects': {'webhooks': None}})
                message = q['status']['webhooks'].get('state_message', '')
            except Exception:
                message = ''
        tail = await self.log_tail()
        recent = self.recent_error_lines(tail)
        trans = [l for l in tail.splitlines() if 'Transition to shutdown state:' in l][-1:]
        why = explain(message) or explain('\n'.join(trans)) or explain('\n'.join(recent)) or \
            'Klipper stopped (%s). Look at the lines saved in the crash file.' % (message.split('\n')[0] or state)
        self.crash_note = why           # first: saving can fail on a full disk
        log(self.name, 'CRASH %s: %s' % (state, message.split('\n')[0]))
        log(self.name, 'WHY   ' + why)
        try:
            log(self.name, 'saved ' + self.save_bundle(state, message, why, tail))
        except OSError as e:
            log(self.name, 'could not save the crash file: %s' % e)

    async def log_tail(self, size=120000):
        loop = asyncio.get_event_loop()
        for path in ('/server/files/logs/klippy.log', '/server/files/klippy.log'):
            try:
                return await loop.run_in_executor(None, self._http_tail, path, size)
            except Exception:
                continue
        return ''

    def _http_tail(self, path, size):
        return self._http_range(path, 'bytes=-%d' % size)

    def _http_range(self, path, rng):
        req = urllib.request.Request(self.http + path, headers={'Range': rng})
        if self.api_key:
            req.add_header('X-Api-Key', self.api_key)
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode('utf-8', 'replace')

    @staticmethod
    def recent_error_lines(tail):
        lines = tail.splitlines()
        start = max([i for i, l in enumerate(lines) if 'Start printer at' in l] or [0])
        keep = [l for l in lines[start:] if re.search(
            r'error|shutdown|Lost communication|Timer too close|ADC|not heating|uv_cp|Unable|Option|Section|'
            r'Unknown config|must be specified|Probe triggered|No trigger', l, re.I)]
        return keep[-40:]

    def file_label(self):
        """The printer's name for file and folder names. Older installs named the printer after the
        computer (install.sh wrote [printer $(hostname)]), and these files get attached to public bug
        reports, so a name that is the host name becomes 'printer'. A name you chose (larry, chris) stays."""
        hosts = {h.lower() for h in self.host_names()}
        name = self.name if self.name.lower() not in hosts else 'printer'
        return re.sub(r'[^\w.-]', '_', name) or 'printer'

    def host_names(self):
        """This computer's host name and Klipper's own (printer.info), short and full."""
        names = set()
        for h in (socket.gethostname(), self.klipper_host):
            if h:
                names.update((h, h.split('.')[0]))
        return names

    def save_bundle(self, state, message, why, tail):
        d = os.path.join(self.data_dir, 'crashes', self.file_label())
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + '.txt')
        note = ['JKS Engine %s crash note for %s' % (VERSION, self.file_label()),
                'Klipper state: %s\n\nKlipper said:\n%s\n\nWhat it means:\n%s\n' % (state, message, why),
                '---- end of klippy.log ----'] + tail.splitlines()[-400:]
        with open(path, 'w', encoding='utf-8') as f:
            f.write(redact('\n'.join(note), self.host_names()) + '\n')
        return path

    # ---- print jobs: is there enough filament, is it the right material
    async def on_print_stats(self, ps):
        if 'filament_used' in ps:
            self.used_mm = float(ps['filament_used'] or 0)
        if 'filename' in ps:
            self.filename = ps['filename'] or ''
        if 'state' not in ps:
            return
        old, self.print_state = self.print_state, ps['state']
        if self.print_state == 'printing' and old not in ('printing', 'paused'):
            if not self.job or self.job['file'] != self.filename or old in ('', 'standby', 'complete', 'cancelled', 'error'):
                self.job = {'file': self.filename, 'meta': None, 'warned_short': False, 'warned_mat': False,
                            'started': old not in ('',)}
                if self.job_task:
                    self.job_task.cancel()
                self.job_task = asyncio.ensure_future(self.job_loop())
                asyncio.ensure_future(self.slicer_check(self.filename, 'print'))
                if self.has_jks and self.job['started']:     # not one that was already going
                    self.soak_start()
        elif self.print_state in ('standby', 'complete', 'cancelled', 'error'):
            if self.job_task:
                self.job_task.cancel()
            self.job = None
            self.soak_finish(self.print_state)

    async def job_loop(self):
        first = True
        while self.job and self.print_state in ('printing', 'paused'):
            try:
                if not self.job['meta']:
                    self.job['meta'] = await self.call('server.files.metadata', {'filename': self.job['file']})
                if self.spoolman:
                    if not first:
                        await self.load_active_spool(announce=False)
                    await self.check_job(start=first)
                first = False
            except asyncio.CancelledError:         # an Exception like any other before Python 3.8
                raise
            except (WsClosed, OSError, asyncio.TimeoutError) as e:      # the connection: look again later
                log(self.name, 'could not check the filament: %s' % (e or type(e).__name__))
            except Exception as e:
                log(self.name, 'no filament check for %s: %s' % (self.filename, e))
                return
            await asyncio.sleep(120)

    async def check_job(self, start):
        job, spool = self.job, self.spool
        if not job or not job.get('meta'):
            return
        meta = job['meta']
        # Happy Hare: the active spool can still be the last print's gate here, and JKS's print
        # start already checks every tool the file uses against its own gate.
        gates = self.has_mmu and self.has_jks
        if spool and start and not gates and not job['warned_mat']:
            types = used_materials(meta)
            want = [material_family(t) for t in types]
            have = material_family((spool.get('filament') or {}).get('material'))
            # a type JKS doesn't know could be the right one, so it says nothing
            if want and have and all(want) and have not in want:
                job['warned_mat'] = True
                await self.warn('Wrong filament?', 'The file was sliced for %s, but the spool on the printer is %s (%s). '
                                'Check the right spool is loaded, or set the right one in Spoolman.'
                                % (' and '.join(types), (spool.get('filament') or {}).get('material'), spool_label(spool)))
        res = filament_check(meta, self.used_mm, spool)
        if not res or job['warned_short']:
            return
        short, need, left = res
        gpm = grams_per_mm(spool)
        if short > 0:
            job['warned_short'] = True
            await self.warn('Not enough filament', 'This print needs about %.1f m (%.0f g) more, but spool %s has about %.1f m (%.0f g) left - '
                            'about %.0f g short. Have the next spool ready, or plan a filament change.'
                            % (need / 1000, need * gpm, spool_label(spool), left / 1000, left * gpm, short * gpm))
        elif left - need < max(0.05 * need, 2000):
            job['warned_short'] = True
            await self.say('Filament is tight: this print needs about %.0f g more and spool %s has about %.0f g left.'
                           % (need * gpm, spool_label(spool), left * gpm))

    async def warn(self, title, msg):
        log(self.name, 'WARN %s: %s' % (title, msg))
        if self.has_hello:
            return await self.gcode('_JKS_ENGINE_WARN TITLE="%s" MSG="%s"' % (clean(title), clean(msg)))
        return await self.say(title + ': ' + msg)

    # ---- diagnostics in a file to download
    async def diagnostics(self):
        async def ask(method, params=None):
            try:
                return await self.call(method, params) or {}
            except Exception as e:
                return {'error': str(e) or type(e).__name__}
        server, host, kl = await ask('server.info'), await ask('machine.system_info'), await ask('printer.info')
        store = (await ask('server.gcode_store', {'count': 300})).get('gcode_store') or []
        report = last_macro_report([m.get('message', '') for m in store])
        console = [m.get('message', '') for m in store if '==== JKS diagnostics' not in m.get('message', '')][-80:]
        tail = await self.log_tail(400000)
        self.klipper_host = kl.get('hostname') or self.klipper_host
        si = host.get('system_info') or {}
        cpu, dist = si.get('cpu_info') or {}, si.get('distribution') or {}
        out = ['JKS diagnostics file, %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
               'Addresses, home folder names, keys and passwords are taken out. Have a quick look before you post it anyway.', '',
               '==== Versions and host ====',
               'JKS Engine %s on Python %s, features: %s' % (VERSION, sys.version.split()[0], ', '.join(self.features)),
               'Klipper %s, state %s' % (kl.get('software_version', '?'), self.state),
               'Moonraker %s' % server.get('moonraker_version', '?'),
               'Host: %s, %s, %s MB RAM' % (cpu.get('model') or cpu.get('cpu_desc') or cpu.get('processor', '?'),
                                            dist.get('name', '?'), (cpu.get('total_memory') or 0) // 1024)]
        if server.get('failed_components'):
            out.append('Moonraker parts that failed to load: ' + ', '.join(server['failed_components']))
        out += ['Moonraker warning: ' + re.sub(r'\s+', ' ', str(w)) for w in server.get('warnings') or []]
        out += ['', '==== printer.cfg sections (names only) ====', ', '.join(sorted(self.sections)) or '?', '',
                report or '(no JKS Macro report found in the console)', '',
                '==== Error lines in klippy.log since Klipper started ===='] + (self.recent_error_lines(tail) or ['none'])
        out += ['', '==== Last console lines ===='] + console
        out += ['', '==== End of klippy.log ===='] + tail.splitlines()[-300:]
        d = os.path.join(self.data_dir, 'diagnostics')
        name = '%s-%s.txt' % (self.file_label(), datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
                f.write(redact('\n'.join(out), self.host_names()) + '\n')
            keep_newest(d)
        except OSError as e:
            await self.say('could not save the diagnostics file: %s' % e)
            return None
        if self.host in ('localhost', '127.0.0.1') and os.path.basename(os.path.normpath(self.data_dir)) == 'logs':
            where = 'In Mainsail open Machine, choose Logs, then the diagnostics folder. In Fluidd it is with the other logs.'
        else:
            where = 'It is in the diagnostics folder on the computer Engine runs on.'
        await self.say('saved %s. %s' % (name, where))
        return os.path.join(d, name)

    # ---- slicer settings in a G-code file
    async def slicer_check(self, path, when, force=False):
        """when: 'upload' (a new file), 'print' (it just started) or 'ask' (_JKS_SLICER_CHECK)."""
        if not path or not re.search(r'\.(gcode|gco|g)$', path, re.I) or self.state != 'ready' or not self.has_jks:
            return
        prev = self.slicer_seen.get(path)
        if prev and not force:
            if time.time() - prev['t'] < 15 and when == 'upload':
                return                      # Moonraker told us twice about the same upload
            if when == 'print' and (prev['res']['ok'] or (prev['shown'] and prev['res']['start'])):
                return                      # already fine, or already told (and JKS does run)
        url = '/server/files/gcodes/' + urllib.parse.quote(path)
        loop = asyncio.get_event_loop()
        try:
            head = await loop.run_in_executor(None, self._http_range, url, 'bytes=0-%d' % (HEAD_BYTES - 1))
            tail = await loop.run_in_executor(None, self._http_range, url, 'bytes=-%d' % TAIL_BYTES)
        except Exception as e:
            log(self.name, 'could not read %s: %s' % (path, e))
            if when == 'ask':
                await self.say('could not read %s.' % path)
            return
        res = read_slicer(head, tail, set(c.upper() for c in self.commands), self.sections, self.aliases)
        try:
            q = await self.call('printer.objects.query', {'objects': {'save_variables': ['variables']}})
            saved = q['status']['save_variables']['variables'] or {}
        except Exception:
            saved = {}          # no [save_variables]
        # At print start Macro compares the temperature itself. Dynamic Flow Temp changes it on purpose.
        res['tips'] += calibration_tips(slicer_settings(tail), saved, first_tool(head),
                                        check_temp=when != 'print' and '; FlowTemp:' not in head + tail)
        printing = self.print_state in ('printing', 'paused')
        # a popup only when it helps: not over someone else's print, and not twice for one file
        popup = bool(res['bad']) and (when != 'upload' or not printing)
        self.slicer_seen[path] = {'t': time.time(), 'res': res, 'shown': popup or bool(prev and prev['shown'])}
        log(self.name, 'slicer check %s (%s): %s' % (path, when, 'ok' if res['ok'] else '; '.join(res['bad'])))
        if not self.has_hello:
            for b in res['bad']:
                await self.say(path + ': ' + b)
            return
        name = os.path.basename(path)
        await self.gcode('_JKS_ENGINE_SLICER FILE="%s" SLICER="%s" WHEN=%s START=%d POPUP=%d BAD="%s" TIPS="%s"'
                         % (clean(name), clean(res['slicer']), when, 1 if res['start'] else 0, 1 if popup else 0,
                            '|'.join(clean(b) for b in res['bad']), '|'.join(clean(t) for t in res['tips'])))

    async def newest_gcode(self):
        files = await self.call('server.files.list', {'root': 'gcodes'})
        files = [f for f in files or [] if re.search(r'\.(gcode|gco|g)$', f.get('path', ''), re.I)]
        return max(files, key=lambda f: f.get('modified') or 0)['path'] if files else ''

    # ---- Spoolman (through Moonraker, so Engine needs no address or login for it)
    async def spoolman_get(self, path):
        r = await self.call('server.spoolman.proxy', {'request_method': 'GET', 'path': path, 'use_v2_response': True})
        if r.get('error'):
            raise RuntimeError(r['error'])
        return r.get('response')

    async def load_active_spool(self, announce):
        try:
            sid = (await self.call('server.spoolman.get_spool_id')).get('spool_id')
            self.spool = await self.spoolman_get('/v1/spool/%d' % int(sid)) if sid else None
        except Exception as e:
            log(self.name, 'could not read the active spool: %s' % e)
            return
        if not self.has_hello:
            return
        sp = self.spool
        if not sp:
            await self.gcode('_JKS_ENGINE_SPOOL ID=0')
            if announce and not self.has_mmu:   # an MMU unload clears it, nothing to report
                await self.say('no Spoolman spool is set as active.')
            return
        f = sp.get('filament') or {}
        gpm = grams_per_mm(sp)
        left = sp.get('remaining_weight')
        if left is None and sp.get('remaining_length') is not None:
            left = sp['remaining_length'] * gpm
        await self.gcode('_JKS_ENGINE_SPOOL ID=%s NAME="%s" MATERIAL="%s" FAMILY=%s LEFT=%d ANNOUNCE=%d'
                         % (sp.get('id'), clean(spool_label(sp)), clean(f.get('material') or ''),
                            material_family(f.get('material')) or 'none', int(left or 0), 1 if announce else 0))

    async def spool_set(self, sid):
        sid = str(sid or '').strip()
        if self.dry_run and sid:
            log(self.name, 'DRY-RUN would set the active spool to %s' % sid)
            return
        if sid.lower() in ('0', 'none', 'clear'):
            await self.call('server.spoolman.post_spool_id', {'spool_id': None})
            return
        if sid.isdigit():
            try:
                sp = await self.spoolman_get('/v1/spool/%d' % int(sid))
            except Exception:
                await self.say('Spoolman has no spool #%s.' % sid)
                return
            await self.call('server.spoolman.post_spool_id', {'spool_id': int(sid)})   # notify_active_spool_set follows
            return
        try:
            spools = await self.spoolman_get('/v1/spool?allow_archived=false') or []
        except Exception as e:
            await self.say('could not read Spoolman: %s' % e)
            return
        spools.sort(key=lambda s: s.get('last_used') or s.get('registered') or '', reverse=True)
        cur = (self.spool or {}).get('id')
        lines = ['_JKS_PROMPT_OPEN TITLE="Which spool is on the printer?"',
                 '_JKS_PROMPT_TEXT MSG="Your most recently used spools. For another one type _JKS_SPOOL_SET ID=number (the number in Spoolman)."']
        for sp in spools[:8]:
            left = sp.get('remaining_weight')
            lab = '%s - %s%s' % (clean(spool_label(sp)), ('%d g' % left) if left is not None else '?', ' (on now)' if sp.get('id') == cur else '')
            lines.append('_JKS_PROMPT_BUTTON LABEL="%s" CMD="_JKS_SPOOL_SET ID=%s"%s'
                         % (lab, sp.get('id'), ' STYLE=primary' if sp.get('id') == cur else ''))
        if cur:
            lines.append('_JKS_PROMPT_BUTTON LABEL="No spool (clear)" CMD="_JKS_SPOOL_SET ID=0" STYLE=warning')
        lines += ['_JKS_PROMPT_BUTTON LABEL="Close" CMD="_JKS_PROMPT_CLOSE" FOOTER=1', '_JKS_PROMPT_SHOW']
        await self.gcode('\n'.join(lines))

    # ---- calls from the macros
    async def on_remote(self, params):
        self.ack_due = self.has_hello
        try:
            await self.do_remote(params)
        finally:
            if self.ack_due:        # nothing was sent back: still tell JKS we're here
                await self.gcode('')

    async def bye(self):
        if self.state == 'ready' and self.has_hello and not self.dry_run:
            await self.gcode('_JKS_ENGINE_BYE', timeout=3)

    async def do_remote(self, params):
        action = str(params.get('action', 'ping')).lower()
        args = params.get('args') or {}
        if action == 'slice':
            path, side = str(args.get('file') or ''), args.get('side')
            root, material = 'gcodes', ''
            if args.get('stop'):
                self.slice_stop = bool(self.slice_todo) and not self.busy()
                if not self.slice_stop:
                    await self.say('nothing is being sliced.')
                return
            turn = int(side) if re.match(r'(-[12]|\d)$', str(side)) else 0
            if turn == -2:                      # Not now: then the next one that waits
                self.slice_open.pop(path, None)
                path, turn = next(iter(self.slice_open), ''), -1
                if not path:
                    return
            if side is not None:
                root, path, material = self.sliced.get(path, ('', '', ''))
                material = str(args.get('material') or material).upper()
            elif not path:
                path = await self.newest_stl()
            if not self.slicing:
                await self.say('slicing is off. Take slice_stl: 0 out of jks_engine.cfg and restart Engine.')
            elif side is not None and not path:
                await self.say('Engine restarted since, so slice the STL again with JKS_SLICE.')
            elif not MODEL.search(path):
                await self.say('there is no STL or 3MF file in the G-code folder. Put one there, or in the config folder.')
            elif 'set' in args:
                await self.slice_settings(str(args.get('file')), str(args['set']), turn)
            else:
                if side is None:                # from the start: with the saved numbers
                    self.slice_opts.pop(slice_name(path, root), None)
                self.slice_once(slice_name(path, root), args)
                if side is None:
                    if self.slice_now and self.slice_now['key'] == (root, path):
                        await self.say('%s is being sliced already, %d%% done. JKS_SLICE_STOP stops it.' % (os.path.basename(path), self.slice_now['pct']))
                await self.slice_ask(root, path, -1 if side is None else turn, material)
        elif action == 'change_file':
            await self.change_ask(args)
        elif action == 'add_brim':
            await self.change_ask(args, True)
        elif action == 'ping':
            await self.say('Engine %s is answering, with: %s.' % (VERSION, ', '.join(self.features)))
        elif action in ('spool_set', 'spoolman_sync') and not self.spoolman:
            await self.say("Moonraker on this printer isn't connected to Spoolman. Add a [spoolman] section to moonraker.conf.")
        elif action == 'spool_set':
            await self.spool_set(args.get('id'))
        elif action == 'swap':      # old soak history no longer fits a new bed, probe...
            self.soak_save({'kind': 'swap_undone' if str(args.get('undone', '0')) == '1' else 'swap',
                            't': int(time.time()), 'what': str(args.get('what', '')), 'engine': VERSION})
        elif action == 'speed_test':
            if self.speed_task and not self.speed_task.done():
                await self.say('the last speed test is still finishing. Try again in a moment.')
                await self.gcode('_JKS_SPEED_AUTO_STOP')
            else:
                self.speed_task = asyncio.ensure_future(self.speed_test())
        elif action in ('belt_compare', 'motor_sync'):
            if self.speed_task and not self.speed_task.done():
                await self.belts_done('Belts and motor sync', 'Another test is still finishing. Try again in a moment.')
            else:
                self.speed_task = asyncio.ensure_future(self.belt_compare() if action == 'belt_compare' else self.motor_sync())
        elif action == 'shaper':
            if self.speed_task and not self.speed_task.done():
                await self.shaper_done('Input shaper', 'Another test is still finishing. Try again in a moment.')
            else:
                axis = str(args.get('axis', '')).lower()
                self.speed_task = asyncio.ensure_future(self.shaper_run(axis if axis in ('x', 'y') else ''))
        elif action == 'install_plugin':
            if self.cfg_task and not self.cfg_task.done():
                await self.say('JKS is already changing printer.cfg.')
            else:
                self.cfg_task = asyncio.ensure_future(self.install_plugin_safe(str(args.get('name', '')).lower()))
        elif action == 'measure_axis':
            ax = str(args.get('axis', '')).lower()
            pt = str(args.get('point', 'far')).lower()
            if ax not in ('x', 'y', 'z') or pt not in ('far', 'bed_lo', 'bed_hi') or self.busy():
                await self.say('nothing measured: %s.' % ('the printer is busy' if self.busy() else 'AXIS= x, y or z'))
            else:
                self.speed_task = asyncio.ensure_future(self.measure_axis(ax, pt))
        elif action == 'cfg_set':
            sec = str(args.get('section', '')).lower()
            new = cfg_pairs(args)
            if not re.match(r'^[a-z0-9_ ]+$', sec) or not new:
                await self.say('printer.cfg was not changed: that setting looks wrong.')
            elif self.cfg_task and not self.cfg_task.done():
                await self.say('JKS is already changing printer.cfg.')
            else:
                self.cfg_task = asyncio.ensure_future(self.set_printer_cfg(sec, new, 'size check'))
        elif action == 'speed_cfg':
            try:
                v, a = int(float(args.get('v', 0))), int(float(args.get('a', 0)))
            except ValueError:
                v = a = 0
            if v <= 0 or a <= 0:
                await self.say('printer.cfg was not changed: the speed or acceleration was missing.')
            elif self.cfg_task and not self.cfg_task.done():
                await self.say('JKS is already changing printer.cfg.')
            else:
                self.cfg_task = asyncio.ensure_future(self.speed_cfg(v, a))
        elif action == 'diagnostics':
            await self.diagnostics()
        elif action == 'slicer_check':
            path = str(args.get('file') or '').strip()
            if not path:
                path = self.filename if self.print_state in ('printing', 'paused') else await self.newest_gcode()
            if not path:
                await self.say('there are no G-code files to check yet.')
            else:
                await self.slicer_check(path, 'ask', force=True)
        elif action == 'spoolman_sync':
            await self.load_active_spool(announce=True)
            if self.job:
                self.job['warned_short'] = False
                await self.check_job(start=False)
        else:
            await self.say("this Engine (%s) can't do '%s' yet." % (VERSION, action))


# ------------------------------------------------------------- start up
def parse_printer(text, i):
    name, _, addr = text.rpartition('=')
    host, _, port = addr.partition(':')
    return (name or ('printer%d' % i if i else host)), host, int(port or 7125)


def read_config(path):
    """jks_engine.cfg, also when someone made a mistake in it: Engine should start, and say what is wrong."""
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        return cp if cp.read(path, encoding='utf-8-sig') else None
    except (configparser.Error, UnicodeDecodeError, OSError) as e:
        log('engine', 'jks_engine.cfg can not be read, so everything in it is off: %s' % str(e).replace('\n', ' '))
        return None


def whole(section, key, fallback):
    try:
        return int(section.get(key, fallback))
    except ValueError:
        log('engine', 'jks_engine.cfg: %s has to be a whole number, not %r. Using %s.' % (key, section.get(key), fallback))
        return fallback


def load_config(path):
    cp = read_config(path)
    if not cp:
        return None, []
    eng = cp['engine'] if cp.has_section('engine') else {}
    beat = whole(eng, 'beat_seconds', 0)
    printers = []
    for sec in cp.sections():
        if sec.lower().startswith('printer'):
            s = cp[sec]
            name = sec.split(None, 1)[1] if ' ' in sec else 'printer'
            printers.append((name, s.get('host', 'localhost'), whole(s, 'port', 7125),
                             s.get('api_key', ''), beat))
    return beat, printers


def slicing_on(path):
    """slice_stl in [engine]: 0 switches the little slicer off."""
    cp = read_config(path) or configparser.ConfigParser()
    return cp.get('engine', 'slice_stl', fallback='1').strip().lower() not in ('0', 'off', 'no', 'false')


def page_port(path):
    """page_port in [engine]: where the JKS page is. 0 or missing = no page."""
    cp = read_config(path) or configparser.ConfigParser()
    try:
        port = cp.getint('engine', 'page_port', fallback=0)
        if 0 <= port < 65536:
            return port
    except ValueError:
        pass
    log('page', 'page_port in jks_engine.cfg has to be a port number, like 7130. The JKS page is off.')
    return 0


def code_time():
    """Changes when an update replaces one of Engine's files."""
    return [os.path.getmtime(os.path.abspath(f)) for f in (__file__, jks_page.__file__, jks_slicer.__file__, jks_convert.__file__, jks_brim.__file__)]


def code_whole():
    """No restart into half an update (the power went off, or git is still writing): without systemd nobody starts Engine again."""
    try:
        for f in (__file__, jks_page.__file__, jks_slicer.__file__, jks_convert.__file__, jks_brim.__file__):
            with open(os.path.abspath(f), encoding='utf-8') as fh:
                text = fh.read()
            if not text.strip():
                return False
            compile(text, f, 'exec')
    except (OSError, ValueError, SyntaxError):
        return False
    return True


def code_restart_ok(sessions):
    """An updated Engine may restart now: no printer it looks after is printing or in a test, and nothing is being sliced."""
    return not any(s.busy() or s.slice_todo or s.change_todo for s in sessions)


def main():
    ap = argparse.ArgumentParser(description='JKS Engine %s' % VERSION)
    ap.add_argument('--config', default=os.path.join(HERE, 'jks_engine.cfg'))
    ap.add_argument('--printer', action='append', default=[],
                    help='[name=]host[:port] - can be given more than once')
    ap.add_argument('--beat', type=int, default=None,
                    help='seconds between "still here" lines (default 0 = off; each one lands in the console history)')
    ap.add_argument('--data', default=HERE, help='folder for crash notes')
    ap.add_argument('--dry-run', action='store_true', help='watch and log, but send nothing to the printer')
    ap.add_argument('--version', action='version', version=VERSION)
    a = ap.parse_args()
    beat, printers = load_config(a.config)
    beat = a.beat if a.beat is not None else (beat or 0)
    if a.printer:
        printers = [parse_printer(p, i) + ('', beat) for i, p in enumerate(a.printer)]
    if not printers:
        printers = [('printer', 'localhost', 7125, '', beat)]
    sessions = [PrinterSession(n, h, p, k, beat, a.data, a.dry_run) for n, h, p, k, _ in printers]
    for s in sessions:
        s.slicing = slicing_on(a.config)
    log('engine', 'JKS Engine %s looking after %s' % (VERSION, ', '.join(
        '%s (%s:%d)' % (s.name, s.host, s.port) for s in sessions)))
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    main_task = asyncio.gather(*(s.run() for s in sessions))
    updated = []

    async def watch_code():
        # an update through Mainsail / Fluidd replaces this file. Moonraker won't restart the
        # jks-engine service for the [update_manager jks] entry, so Engine starts itself
        # again, but never in the middle of a print or a test.
        try:
            t0 = code_time()
        except OSError:
            return
        before = t0
        while True:
            await asyncio.sleep(30)
            try:
                now = code_time()
            except OSError:
                continue
            still, before = now == before, now      # the same as 30 seconds ago: the update is done
            if now != t0 and still and code_restart_ok(sessions) and code_whole():
                log('engine', 'my code was updated - restarting to load it')
                updated.append(True)
                await stop()
                return
    asyncio.ensure_future(watch_code(), loop=loop)
    port = page_port(a.config)
    page = loop.run_until_complete(jks_page.serve(sessions, port, log)) if port else None    # noqa: F841 (keeps it open)

    async def stop():
        # say BYE so JKS stops handing buttons to an Engine that isn't there
        try:
            await asyncio.wait_for(asyncio.gather(*(s.bye() for s in sessions), return_exceptions=True), 4)
        except Exception:
            pass
        for s in sessions:              # its slicer would go on without it
            for t in (s.slice_task, s.change_task):
                if t and not t.done():
                    t.cancel()
                    await asyncio.wait([t], timeout=3)
        main_task.cancel()
    try:
        loop.add_signal_handler(signal.SIGTERM, lambda: asyncio.ensure_future(stop()))
    except (NotImplementedError, AttributeError, RuntimeError):
        pass                        # Windows: Ctrl+C only
    try:
        loop.run_until_complete(main_task)
    except KeyboardInterrupt:
        loop.run_until_complete(stop())
    except asyncio.CancelledError:
        pass
    log('engine', 'stopped')
    if updated:                     # start again: in place on Linux (systemd or crontab), a new process on Windows
        args = [sys.executable, os.path.abspath(__file__)] + sys.argv[1:]
        if os.name == 'nt':
            import subprocess
            subprocess.Popen(args)
        else:
            os.execv(sys.executable, args)


if __name__ == '__main__':
    main()
