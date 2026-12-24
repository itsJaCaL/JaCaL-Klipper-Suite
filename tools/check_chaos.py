#!/usr/bin/env python3
"""Runs JKS Engine against a fake Moonraker that misbehaves: it drops the connection, goes silent, restarts Klipper,
cuts downloads short, refuses uploads and fills the disk, while STLs come in and prints start and stop. When it has
calmed down again, every STL still there must be sliced from its newest version with its popup shown, Engine must be
back at work, and nothing may be left lying around.

    python tools/check_chaos.py [how many runs, default 60] [number of the first one]

Every problem names its run. No printer and no network needed, only this computer.
"""
import asyncio
import base64
import collections
import errno
import hashlib
import json
import os
import random
import re
import struct
import sys
import tempfile
import types
import urllib.parse
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'engine'))
import jks_engine as E                                  # noqa: E402

FAST = 12.0             # Engine's waits go this many times faster
REAL = {'slicer': E.jks_slicer.__file__, 'open': open}
SLICER = '''import sys, json, time, zlib
data = open(sys.argv[1], 'rb').read()
time.sleep(0.05 + data[0] / 400.0)
cfg = json.loads(sys.argv[3])
if cfg.get('look') and data[-3:] == b'END':
    ways = [0, 1, 2][:1 + data[1] % 3]
    print(json.dumps({'found': [{'down': [0, 0, -1], 'size': [9, 9, 9], 'hang': 200 * i, 'flat': 9} for i in range(3)], 'ways': ways, 'best': 0}), flush=True)
    for i in ways:
        time.sleep(0.1)
        open(sys.argv[2] + '%d.png' % i, 'w').write('x')
    sys.exit(0)
for i in range(0, 100, 20):
    print('%d%%' % i, flush=True)
    time.sleep(data[2] / 5000.0)
open(cfg['show'], 'w').write('x')
if len(data) < 60 or data[-3:] != b'END':
    print(json.dumps({'refused': 'the file is damaged', 'sides': []})); sys.exit(1)
open(sys.argv[2] + '.part', 'w').write('x')
time.sleep(0.05)
import os
open(sys.argv[2] + '.part', 'w').write('; crc %d' % zlib.crc32(data)); os.replace(sys.argv[2] + '.part', sys.argv[2])
print(json.dumps({'seconds': 60, 'size': [1, 1, 1], 'layer': 0.2, 'walls': 3, 'infill': 15, 'grams': 1, 'brim': 0, 'supports': False, 'warn': [], 'sides': [], 'layers': 5}))
'''


class FastAsyncio(types.ModuleType):
    """asyncio for Engine, with shorter waits."""
    def __getattr__(self, name):
        return getattr(asyncio, name)

    @staticmethod
    async def sleep(t, *a):
        return await asyncio.sleep(t / FAST, *a)

    @staticmethod
    def wait_for(f, timeout):
        return asyncio.wait_for(f, None if timeout is None else max(0.4, timeout / FAST))

    @staticmethod
    def wait(f, timeout=None, **k):
        return asyncio.wait(f, timeout=None if timeout is None else timeout / FAST, **k)


class World:
    """Moonraker and Klipper, as far as Engine can tell."""
    def __init__(self, rnd):
        self.r, self.files, self.state, self.print_state = rnd, {}, 'ready', 'standby'
        self.conns, self.scripts, self.deaf, self.fail_http, self.cut, self.slow, self.fail_call = [], [], False, 0, 0, 0.0, 0
        self.subscribed = self.hello = False
        self.port, self.asked, self.turned = 0, {}, 0

    async def start(self):
        self.srv = await asyncio.start_server(self.serve, '127.0.0.1', 0)
        self.port = self.srv.sockets[0].getsockname()[1]

    async def serve(self, r, w):
        try:
            head = (await r.readuntil(b'\r\n\r\n')).decode('latin-1')
            if 'upgrade: websocket' in head.lower():
                await self.websocket(head, r, w)
            else:
                await self.web(head, r, w)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            w.close()

    async def web(self, head, r, w):
        verb, path = head.split()[:2]
        n = int((re.search(r'(?i)content-length: (\d+)', head) or [0, 0])[1])
        body = await r.readexactly(n)

        def answer(code, data=b'', say=None):
            w.write(('HTTP/1.1 %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % (code, len(data) if say is None else say)).encode() + data)
        if self.fail_http:
            self.fail_http -= 1
            if self.r.random() < 0.5:
                answer('502 Bad Gateway')
        elif verb == 'POST':
            name = re.search(rb'filename="([^"]+)"', body).group(1).decode()
            text = body.split(b'\r\n\r\n')[-1].split(b'\r\n--')[0]
            self.files['gcodes', name] = text
            answer('201 Created', b'{}')
            self.changed('gcodes', name)
        else:
            root, _, name = urllib.parse.unquote(path).partition('/server/files/')[2].partition('/')
            data = self.files.get((root, name))
            if data is None:
                answer('404 Not Found')
            elif self.cut:
                self.cut -= 1
                answer('200 OK', data[:len(data) // 2], len(data))
            else:
                answer('200 OK', data)
        await w.drain()

    def frame(self, w, msg):
        data = json.dumps(msg).encode()
        n = len(data)
        w.write(b'\x81' + (bytes([n]) if n < 126 else b'\x7e' + struct.pack('!H', n) if n < 65536 else b'\x7f' + struct.pack('!Q', n)) + data)

    def tell(self, method, *params, call=None):
        if not self.deaf:
            for w in self.conns:
                self.frame(w, {'jsonrpc': '2.0', 'method': method, 'params': call or list(params)})

    def changed(self, root, path, action='create_file'):
        self.tell('notify_filelist_changed', {'action': action, 'item': {'root': root, 'path': path}})

    async def websocket(self, head, r, w):
        key = re.search(r'(?i)sec-websocket-key: (\S+)', head).group(1)
        acc = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        w.write(('HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: %s\r\n\r\n' % acc).encode())
        self.conns.append(w)
        try:
            while True:
                b1, b2 = await r.readexactly(2)
                n = b2 & 0x7F
                if n > 125:
                    n = struct.unpack('!H' if n == 126 else '!Q', await r.readexactly(2 if n == 126 else 8))[0]
                mask = await r.readexactly(4)
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(await r.readexactly(n)))
                if b1 & 15 == 8:
                    return
                if self.deaf:
                    continue
                if b1 & 15 == 9:
                    w.write(b'\x8a' + bytes([len(data)]) + data)
                elif b1 & 15 == 1:
                    m = json.loads(data)
                    if self.slow:
                        await asyncio.sleep(self.r.random() * self.slow)
                    try:
                        if self.fail_call and m['method'].startswith('printer.'):
                            self.fail_call -= 1
                            raise RuntimeError('Klippy Request Timed Out')
                        res = {'result': self.answer(m['method'], m.get('params') or {}, w)}
                    except RuntimeError as e:
                        res = {'error': {'code': 503, 'message': str(e)}}
                    self.frame(w, dict(res, jsonrpc='2.0', id=m['id']))
        finally:
            if w in self.conns:
                self.conns.remove(w)
                self.subscribed = False

    def status(self):
        return {'print_stats': {'state': self.print_state, 'filename': 'a.gcode' if self.print_state == 'printing' else '', 'filament_used': 0},
                'idle_timeout': {'state': 'Printing' if self.print_state == 'printing' else 'Ready'},
                'configfile': {'settings': {'printer': {'kinematics': 'corexy'}, 'extruder': {'nozzle_diameter': 0.4, 'filament_diameter': 1.75, 'max_temp': 300},
                                            'heater_bed': {'max_temp': 120}}, 'config': {'respond': {}}},
                'toolhead': {'axis_minimum': [0, 0, 0, 0], 'axis_maximum': [200, 200, 200, 0], 'max_accel': 3000},
                'save_variables': {'variables': {'jks_material': 'PLA'}},
                'gcode_macro _JKS_MATERIALS': {'db': {'PLA': {'nozzle': 210, 'bed': 60}}}}

    def answer(self, method, params, w):
        if method == 'server.info':
            return {'klippy_state': self.state}
        if method.startswith('printer.') and self.state != 'ready' and method != 'printer.objects.query':
            raise RuntimeError('Klippy Host not connected')
        if method == 'printer.objects.list':
            return {'objects': ['gcode_macro _JKS_HW', 'gcode_macro _JKS_ENGINE_HELLO', 'webhooks', 'configfile'] + list(self.status())}
        if method == 'printer.objects.subscribe':
            self.subscribed = True
            return {'status': {k: v for k, v in self.status().items() if k in params['objects']}}
        if method == 'printer.objects.query':
            if self.state in ('disconnected', 'startup'):
                raise RuntimeError('Klippy Host not connected')
            return {'status': {k: v for k, v in dict(self.status(), webhooks={'state_message': 'mcu: Timer too close'}).items() if k in params['objects']}}
        if method == 'printer.gcode.help':
            return {'JKS': 'menu', '_JKS_SLICE_PROGRESS': '', '_JKS_SLICE_SIDES': ''}
        if method == 'printer.gcode.script':
            self.scripts.append(params['script'])
            m = re.search(r'TITLE="How should', params['script']) and re.findall(r'_JKS_SLICE_SIDE FILE=(\S+) SIDE=(\d)"', params['script'])
            if m:                                       # somebody picks a side, sometimes later, sometimes twice
                self.asked[m[0][0]] = [self.r.choice(m)[1] for _ in range(self.r.choice((1, 1, 2)))]
            self.hello = self.hello or '_JKS_ENGINE_HELLO' in params['script']
            return 'ok'
        if method == 'server.files.metadata':
            return {}
        if method in ('server.connection.identify', 'connection.register_remote_method'):
            return {}
        raise RuntimeError('Method not found')

    # what goes wrong
    def drop(self):
        for w in self.conns:
            w.close()
        self.conns = []
        self.subscribed = False

    def klipper(self, state):
        if state == self.state:
            return
        self.state = state
        if state != 'ready':
            self.subscribed = self.hello = False
            self.print_state = 'standby'
        self.tell({'ready': 'notify_klippy_ready', 'shutdown': 'notify_klippy_shutdown'}.get(state, 'notify_klippy_disconnected'))

    def printing(self, state):
        if self.state == 'ready':
            self.print_state = state
            if self.subscribed:
                self.tell('notify_status_update', {k: self.status()[k] for k in ('print_stats', 'idle_timeout')}, 1.0)


def stl(rnd):
    return bytes([rnd.randrange(120)]) + bytes(rnd.randrange(256) for _ in range(rnd.randrange(80, 4000))) + b'END'


TURNED = [0]


async def run(seed, plan=None):
    r = random.Random(seed)
    w = World(r)
    await w.start()
    loop, bad = asyncio.get_event_loop(), []
    loop.set_exception_handler(lambda _, c: bad.append('nobody caught: %r' % (c.get('exception') or c.get('message'),)))
    folder = tempfile.mkdtemp()
    full = [False]

    def fake_open(path, mode='r', *a, **k):
        if full[0] and set(mode) & set('wa') and str(path).startswith(folder):
            raise OSError(errno.ENOSPC, 'No space left on device')
        return REAL['open'](path, mode, *a, **k)
    script = os.path.join(folder, 'fake_slicer.py')
    with open(script, 'w') as f:
        f.write(SLICER)
    E.jks_slicer.__file__, E.open, E.asyncio = script, fake_open, FastAsyncio('asyncio')
    logs = []
    E.log = lambda n, m: logs.append(m)
    s = E.PrinterSession('t', '127.0.0.1', w.port, data_dir=folder)
    main = asyncio.ensure_future(s.run())
    away = set()                # STLs that came in while Engine could not hear it

    async def until(what, secs):
        for _ in range(int(secs * 40)):
            if what():
                return True
            await asyncio.sleep(0.025)
        return False

    async def press():
        while True:
            await asyncio.sleep(r.uniform(0.05, 0.6))
            for g, picks in list(w.asked.items()):
                if heard() and w.print_state != 'printing':
                    w.turned += 1
                    w.tell('jks_engine', call={'action': 'slice', 'args': {'file': g, 'side': picks[0]}})
                    if len(picks) > 1:
                        picks.pop(0)
                    elif w.r.random() < 0.7:            # not: pressed again, as nothing seemed to happen
                        w.asked.pop(g, None)
    presses = asyncio.ensure_future(press())

    def heard():
        return s.state == 'ready' and s.has_hello and bool(w.conns) and not w.deaf

    def upload(name, root='gcodes'):
        w.files[root, name] = stl(r)
        (away.discard if heard() else away.add)((root, name))
        for _ in range(r.choice((1, 1, 2))):            # some set-ups tell it twice
            w.changed(root, name)

    async def step(what):
        if what == 'upload':
            upload(r.choice(('a.stl', 'b.stl', 'c.stl')), r.choice(('gcodes', 'config')))
        elif what == 'again':                           # a newer version while the first one is being sliced, or shown
            upload('a.stl')
            await asyncio.sleep(r.uniform(0.05, 0.9))
            upload('a.stl')
        elif what == 'two':
            upload('a.stl')
            upload('b.stl')
        elif what == 'gone' and w.files:
            k = r.choice(sorted(w.files))
            if k[1].endswith('.stl'):
                del w.files[k]
                w.tell('notify_filelist_changed', {'action': 'delete_file', 'item': {'root': k[0], 'path': k[1]}})
        elif what == 'drop':
            w.drop()
        elif what == 'deaf':
            w.deaf = True
        elif what == 'hears' and w.deaf:                # what was said in between is lost, and so is the line
            w.deaf = False
            w.drop()
        elif what in ('disconnected', 'shutdown', 'ready'):
            w.klipper(what)
        elif what in ('printing', 'complete'):
            w.printing(what)
        elif what == 'http':
            w.fail_http = r.choice((1, 2))
        elif what == 'cut':
            w.cut = 1
        elif what == 'slow':
            w.slow = r.choice((0.0, 0.1, 0.3))
        elif what == 'calls':
            w.fail_call = r.choice((1, 2, 4))
        elif what == 'full':
            full[0] = True
        elif what == 'room':
            full[0] = False
    if not await until(heard, 8):
        bad.append('it never got going')
    if plan is None:
        plan = []
        for _ in range(r.randrange(6, 16)):
            plan.append((r.choice(('upload', 'upload', 'again', 'again', 'two', 'gone', 'drop', 'drop', 'deaf', 'hears', 'disconnected', 'shutdown', 'ready', 'ready',
                                   'printing', 'complete', 'http', 'cut', 'slow', 'calls', 'full', 'room')), r.choice((0.0, 0.05, 0.2, 0.5))))
    disk = False
    for what, wait in plan:
        disk = disk or what == 'full'
        await step(what)
        await asyncio.sleep(wait)
    for what in ('hears', 'room'):
        await step(what)
    w.fail_http = w.cut = w.fail_call = 0
    w.slow = 0.0
    w.klipper('ready')
    w.printing('complete')
    if not await until(lambda: heard() and w.hello and w.subscribed, 12):
        bad.append('Engine is not back at work: heard %s, hello %s, subscribed %s' % (heard(), w.hello, w.subscribed))

    def missing():
        out = []
        for (root, name), data in w.files.items():
            if name.endswith('.stl') and (root, name) not in away:
                g = E.slice_name(name, root)
                if w.files.get(('gcodes', g)) != b'; crc %d' % zlib.crc32(data):
                    out.append('%s/%s: %s' % (root, name, 'sliced from an old version' if ('gcodes', g) in w.files else 'never sliced'))
                elif not any('is sliced"' in q and 'FILE=%s' % g in q for q in w.scripts):
                    out.append('%s/%s: sliced, but no popup' % (root, name))
        return out
    if not await until(lambda: not missing() and not s.slice_todo, 12):
        said = ' '.join(w.scripts)
        for q in missing() or ['still slicing: %r' % s.slice_todo]:
            if not (disk and 'disk is full' in said and 'no popup' not in q):     # it said so: that is an answer
                bad.append(q)
    await until(lambda: not s.slice_task or s.slice_task.done(), 3)
    left = os.listdir(os.path.join(folder, 'slicer')) if os.path.isdir(os.path.join(folder, 'slicer')) else []
    left = [q for q in left if not re.match(r't_%08x_\d\.png$' % s.slice_crc, q)]      # the pictures of the last question may stay
    if left:
        bad.append('left on the disk: %s' % left)
    bad += ['log: ' + m for m in logs if 'error handling' in m or m.startswith('error:')]
    presses.cancel()
    main.cancel()
    TURNED[0] += w.turned
    for t in (s.ready_task, s.beat_task, s.job_task, s.slice_task, s.speed_task):
        if t:
            t.cancel()
    w.drop()
    w.srv.close()
    await asyncio.sleep(0.05)
    return bad, plan, logs


def one(seed):
    TURNED[0] = 0
    try:
        bad, plan, _ = asyncio.run(run(seed))
    except Exception as e:                              # noqa: BLE001
        bad, plan = ['the check itself: %r' % e], []
    return seed, bad, plan, TURNED[0]


def main():
    import multiprocessing
    n, first = int(sys.argv[1]) if len(sys.argv) > 1 else 60, int(sys.argv[2]) if len(sys.argv) > 2 else 0
    kinds, steps, presses = collections.OrderedDict(), 0, 0
    with multiprocessing.Pool(6) as pool:
        for seed, bad, plan, turned in pool.imap(one, range(first, first + n)):
            steps += len(plan)
            presses += turned
            for b in bad:
                kinds.setdefault(re.sub(r'[\d.]+|\b[abc]\b|gcodes|config', '#', b)[:110], [b, seed, 0])[2] += 1
    for b, seed, times in kinds.values():
        print('ERROR: %s   (run %d, %d times)' % (b[:260], seed, times))
    if presses < n / 2:
        print('ERROR: only %d times a side was picked' % presses)
        kinds['sides'] = 1
    if steps < n * 5:
        print('ERROR: only %d things went wrong, so this checked very little' % steps)
        kinds['few'] = 1
    print('%d problem(s). %d things done to Engine in %d runs, and %d times a side was picked.' % (len(kinds), steps, n, presses))
    return 1 if kinds else 0


if __name__ == '__main__':
    sys.exit(main())
