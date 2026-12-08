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
import hashlib
import json
import os
import random
import re
import socket
import struct
import sys
import time
import urllib.request

VERSION = '0.1.0'
FEATURES = ['typo', 'crash']
HERE = os.path.dirname(os.path.abspath(__file__))


def log(name, msg):
    print('%s [%s] %s' % (time.strftime('%H:%M:%S'), name, msg), flush=True)


# ------------------------------------------------------------- websocket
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

    async def recv(self):
        parts, first_op = [], None
        while True:
            try:
                b1, b2 = await self.reader.readexactly(2)
            except (asyncio.IncompleteReadError, ConnectionError):
                raise WsClosed()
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
                continue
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


def gcode_say_text(msg):
    # Klipper splits commands with shlex and stops at # ; *
    msg = msg.replace('\n', ' | ').replace('"', "'").replace('\\', '/')
    return re.sub(r'[#;*]', '', msg).strip()


# ------------------------------------------------------------- one printer
class PrinterSession:
    def __init__(self, name, host, port=7125, api_key='', beat=300, data_dir=HERE):
        self.name, self.host, self.port, self.api_key = name, host, int(port), api_key
        self.beat = beat
        self.data_dir = data_dir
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
        self.http = 'http://%s:%d' % (host, self.port)

    # ---- JSON-RPC
    async def call(self, method, params=None, timeout=30):
        self.next_id += 1
        rid = self.next_id
        fut = asyncio.get_event_loop().create_future()
        self.pending[rid] = fut
        msg = {'jsonrpc': '2.0', 'method': method, 'id': rid}
        if params is not None:
            msg['params'] = params
        await self.ws.send(json.dumps(msg))
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self.pending.pop(rid, None)

    async def gcode(self, script, timeout=60):
        try:
            await self.call('printer.gcode.script', {'script': script}, timeout)
            return True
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
            try:
                await self.session()
                delay = 2
            except (WsClosed, ConnectionError, OSError, asyncio.TimeoutError) as e:
                log(self.name, 'not connected (%s) - trying again in %ds' % (e or type(e).__name__, delay))
            except Exception as e:
                log(self.name, 'error: %r - trying again in %ds' % (e, delay))
            for t in (self.ready_task, self.beat_task):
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
        reader = asyncio.ensure_future(self.read_loop())
        try:
            ident = {'client_name': 'JKS Engine', 'version': VERSION, 'type': 'agent',
                     'url': 'https://github.com/itsJaCaL/JaCaL-Klipper-Suite'}
            if self.api_key:
                ident['api_key'] = self.api_key
            await self.call('server.connection.identify', ident)
            try:
                await self.call('connection.register_remote_method', {'method_name': 'jks_engine'})
            except Exception as e:
                log(self.name, 'could not register the jks_engine method: %s' % e)
            info = await self.call('server.info')
            await self.on_state(info.get('klippy_state', ''), '')
            await reader
        finally:
            reader.cancel()
            await self.ws.close()

    async def read_loop(self):
        while True:
            raw = await self.ws.recv()
            try:
                msg = json.loads(raw)
            except ValueError:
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
                wh = (params or [{}])[0].get('webhooks') if params else None
                if wh and wh.get('state'):
                    await self.on_state(wh['state'], wh.get('state_message', ''))
            elif method == 'jks_engine':
                await self.on_remote(params or {})
        except Exception as e:
            log(self.name, 'error handling %s: %r' % (method, e))

    async def on_state(self, state, message):
        if state == self.state:
            return
        old, self.state = self.state, state
        log(self.name, 'Klipper %s' % state)
        if state == 'ready':
            if self.ready_task:
                self.ready_task.cancel()
            self.ready_task = asyncio.ensure_future(self.on_ready())
        elif state in ('shutdown', 'error'):
            await self.on_crash(state, message)
        elif state == 'disconnected' and self.beat_task:
            self.beat_task.cancel()

    async def on_ready(self):
        await asyncio.sleep(3)          # let JKS boot (_JKS_BOOT runs at 1 s)
        await self.call('printer.objects.subscribe',
                        {'objects': {'webhooks': ['state', 'state_message'], 'print_stats': ['state']}})
        objs = (await self.call('printer.objects.list')).get('objects', [])
        low = [o.lower() for o in objs]
        self.has_jks = 'gcode_macro _jks_hw' in low
        self.has_hello = 'gcode_macro _jks_engine_hello' in low   # JKS 0.3+
        try:   # [respond] has no status object, so look in the config
            q = await self.call('printer.objects.query', {'objects': {'configfile': ['config']}})
            self.has_respond = 'respond' in [k.lower() for k in q['status']['configfile']['config']]
        except Exception:
            self.has_respond = False
        try:
            self.commands = sorted((await self.call('printer.gcode.help')).keys())
        except Exception as e:
            log(self.name, 'could not read the command list: %s' % e)
        if self.has_hello:
            await self.gcode('_JKS_ENGINE_HELLO VERSION=%s FEATURES=%s BEAT=%d'
                             % (VERSION, ','.join(FEATURES), self.beat))
        log(self.name, 'ready - %s, %d commands' % ('JKS found' if self.has_jks else 'no JKS on this printer',
                                                    len(self.commands)))
        if self.crash_note:
            note, self.crash_note = self.crash_note, None
            await self.say('Last time Klipper stopped: ' + note)
        if self.beat_task:
            self.beat_task.cancel()
        if self.has_hello:
            self.beat_task = asyncio.ensure_future(self.beat_loop())

    async def beat_loop(self):
        while self.state == 'ready':
            await asyncio.sleep(self.beat)
            if self.state == 'ready':
                await self.gcode('_JKS_ENGINE_BEAT')

    # ---- typo catcher
    async def on_gcode_response(self, line):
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
        path = self.save_bundle(state, message, why, tail)
        log(self.name, 'CRASH %s: %s' % (state, message.split('\n')[0]))
        log(self.name, 'WHY   ' + why)
        log(self.name, 'saved ' + path)
        self.crash_note = why

    async def log_tail(self, size=120000):
        loop = asyncio.get_event_loop()
        for path in ('/server/files/logs/klippy.log', '/server/files/klippy.log'):
            try:
                return await loop.run_in_executor(None, self._http_tail, path, size)
            except Exception:
                continue
        return ''

    def _http_tail(self, path, size):
        req = urllib.request.Request(self.http + path, headers={'Range': 'bytes=-%d' % size})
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

    def save_bundle(self, state, message, why, tail):
        d = os.path.join(self.data_dir, 'crashes', re.sub(r'[^\w.-]', '_', self.name))
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + '.txt')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('JKS Engine %s crash note - printer %s (%s)\n' % (VERSION, self.name, self.host))
            f.write('Klipper state: %s\n\nKlipper said:\n%s\n\nWhat it means:\n%s\n\n' % (state, message, why))
            f.write('---- end of klippy.log ----\n')
            f.write('\n'.join(tail.splitlines()[-400:]))
        return path

    # ---- calls from the macros
    async def on_remote(self, params):
        action = str(params.get('action', 'ping')).lower()
        if action == 'ping':
            await self.say('Engine %s is answering, running on %s, with: %s.'
                           % (VERSION, socket.gethostname(), ', '.join(FEATURES)))
        else:
            await self.say("this Engine (%s) can't do '%s' yet." % (VERSION, action))


# ------------------------------------------------------------- start up
def parse_printer(text, i):
    name, _, addr = text.rpartition('=')
    host, _, port = addr.partition(':')
    return (name or ('printer%d' % i if i else host)), host, int(port or 7125)


def load_config(path):
    cp = configparser.ConfigParser()
    if not cp.read(path, encoding='utf-8'):
        return None, []
    eng = cp['engine'] if cp.has_section('engine') else {}
    beat = int(eng.get('beat_seconds', 300))
    printers = []
    for sec in cp.sections():
        if sec.lower().startswith('printer'):
            s = cp[sec]
            name = sec.split(None, 1)[1] if ' ' in sec else 'printer'
            printers.append((name, s.get('host', 'localhost'), int(s.get('port', 7125)),
                             s.get('api_key', ''), beat))
    return beat, printers


def main():
    ap = argparse.ArgumentParser(description='JKS Engine %s' % VERSION)
    ap.add_argument('--config', default=os.path.join(HERE, 'jks_engine.cfg'))
    ap.add_argument('--printer', action='append', default=[],
                    help='[name=]host[:port] - can be given more than once')
    ap.add_argument('--beat', type=int, default=None, help='seconds between "still here" checks')
    ap.add_argument('--data', default=HERE, help='folder for crash notes')
    ap.add_argument('--version', action='version', version=VERSION)
    a = ap.parse_args()
    beat, printers = load_config(a.config)
    beat = a.beat or beat or 300
    if a.printer:
        printers = [parse_printer(p, i) + ('', beat) for i, p in enumerate(a.printer)]
    if not printers:
        printers = [('printer', 'localhost', 7125, '', beat)]
    sessions = [PrinterSession(n, h, p, k, beat, a.data) for n, h, p, k, _ in printers]
    log('engine', 'JKS Engine %s looking after %s' % (VERSION, ', '.join(
        '%s (%s:%d)' % (s.name, s.host, s.port) for s in sessions)))
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(asyncio.gather(*(s.run() for s in sessions)))
    except KeyboardInterrupt:
        log('engine', 'stopped')


if __name__ == '__main__':
    main()
