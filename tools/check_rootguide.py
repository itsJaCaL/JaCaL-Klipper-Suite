#!/usr/bin/env python3
"""Tests jks_root.py against fake K1, K2 and Sonic Pad folders. "ssh" is a small script that runs the same commands here.
Linux or WSL only: it needs the sh and tar a printer has.
Set JKS_ASH=1 to run every sh under BusyBox ash (the pads' real shell) instead
of the system sh; needs busybox installed (apt-get install busybox-static)."""
import hashlib
import io
import json
import os
import shutil
import socket
import sys
import tarfile
import tempfile
import threading
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer

if os.name == 'nt':
    print('0 problem(s). Root guide checks need Linux or WSL, so none ran.')
    sys.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import builtins
import jks_root as jr

BAD, N = [], [0]
T = tempfile.mkdtemp()

# Optional BusyBox rung (set JKS_ASH=1): run every `sh` the guide invokes under
# the printer's real shell -- BusyBox ash -- instead of WSL's dash. A tiny `sh`
# shim is placed first on PATH, so `['sh', WRAP]`, every `sh -c` in the fake ssh
# and the `sh ./install_root.sh` the guide sends all resolve to BusyBox ash, the
# same shell Creality ships on the pads. Left unset, the run uses the system sh
# exactly as before, so default behaviour is unchanged.
SHELL_NAME = 'system /bin/sh'
if os.environ.get('JKS_ASH'):
    _bb = shutil.which('busybox')
    if not _bb:
        sys.exit('JKS_ASH is set but busybox is not installed '
                 '(apt-get install busybox-static).')
    _shim = os.path.join(T, 'shbin')
    os.makedirs(_shim)
    _sh = os.path.join(_shim, 'sh')
    with open(_sh, 'w') as f:
        f.write('#!/bin/sh\nexec %s ash "$@"\n' % _bb)
    os.chmod(_sh, 0o755)
    os.environ['PATH'] = _shim + os.pathsep + os.environ.get('PATH', '')
    SHELL_NAME = 'BusyBox ash (%s)' % _bb


def ok(what, cond):
    N[0] += 1
    if not cond:
        BAD.append(what)
        print('ERROR: ' + what)


class Moon(BaseHTTPRequestHandler):
    state = 'standby'
    conf = None             # its config folder, or None: a Moonraker that does not give out files
    klipper = 'ready'
    breaks = ''             # what Klipper says when JKS is in printer.cfg
    objects = []
    saves = 0
    where = {}              # what it says about where Klipper is
    full = 0                # from this save on the disk is full

    def log_message(self, *a):
        pass

    def reply(self, body, code=200):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        data = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if self.path == '/server/restart':
            return self.reply(b'{}')
        if self.path == '/printer/restart':
            on = b'[include jks/' in open(Moon.conf + '/printer.cfg', 'rb').read()
            Moon.klipper = 'error' if on and Moon.breaks else 'ready'
            Moon.objects = ['toolhead'] + ['gcode_macro JKS'] * (on and not Moon.breaks)
            return self.reply(b'{"result": "ok"}')
        Moon.saves += 1
        if Moon.full and Moon.saves >= Moon.full:
            return self.reply(b'{}', 500)
        edge = self.headers['Content-Type'].split('boundary=')[1].encode()
        part = [q for q in data.split(b'--' + edge) if b'filename="printer.cfg"' in q][0]
        open(Moon.conf + '/printer.cfg', 'wb').write(part.split(b'\r\n\r\n', 1)[1][:-2])
        self.reply(b'{}', 201)

    def do_GET(self):
        if self.path.startswith('/server/files/config/'):
            p = os.path.join(Moon.conf or '/nowhere', self.path[21:])
            return self.reply(open(p, 'rb').read()) if os.path.isfile(p) else self.reply(b'{}', 404)
        if self.path == '/printer/info':
            return self.reply(json.dumps({'result': {**Moon.where, 'state': Moon.klipper, 'state_message': Moon.breaks if Moon.klipper == 'error' else ''}}).encode())
        if self.path == '/printer/objects/list':
            return self.reply(json.dumps({'result': {'objects': Moon.objects}}).encode())
        body = {'result': {'status': {'print_stats': {'state': Moon.state}}} if 'query' in self.path else {'klippy_state': 'ready'}}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())


moon = HTTPServer(('127.0.0.1', 0), Moon)
threading.Thread(target=moon.serve_forever, daemon=True).start()
door = socket.socket()
door.bind(('127.0.0.1', 0))
door.listen(1000)          # nobody opens it, so every knock stays in the queue
SSH = door.getsockname()[1]
SHUT = 1           # nothing listens there

WRAP = os.path.join(T, 'ssh.sh')
with open(WRAP, 'w') as f:
    f.write('''for line; do :; done
echo "$line" >> "$LOGF"
case "$MODE" in
    denied) echo "root@x: Permission denied (publickey,password)." >&2; exit 255 ;;
    oldkey) if [ ! -e "$LOGF.old" ]; then touch "$LOGF.old"; echo "Unable to negotiate: no matching host key type found. Their offer: ssh-rsa" >&2; exit 255; fi ;;
    changed) echo "WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!" >&2; exit 255 ;;
    cut) case "$line" in *"tar cf"*) sh -c "$line" | head -c 200; exit 0 ;; esac ;;
    lost) case "$line" in *"tar cf"*) rm -f "$CONFDIR/gcode_macro.cfg" ;; esac ;;
esac
exec sh -c "$line"
''')
os.environ['JKS_SSH'] = json.dumps(['sh', WRAP])
n = [0]


def fake(data, port=None, folder='config'):
    n[0] += 1
    root = os.path.join(T, 'p%d' % n[0])
    conf = root + data + ('/' + folder if folder else '')
    os.makedirs(conf)
    os.makedirs(root + '/etc/init.d')
    if folder == 'config':
        os.makedirs(root + data + '/gcodes')
        os.makedirs(root + data + '/database')
        open(root + data + '/database/data.mdb', 'w').write('db')
    for name, text in (('printer.cfg', '[printer]\nkinematics: corexy\n'), ('gcode_macro.cfg', '[gcode_macro START_PRINT]\ngcode:\n  G28\n'),
                       ('moonraker.conf', '[server]\nport: %d\n' % (port or moon.server_port))):
        with open(conf + '/' + name, 'w') as f:
            f.write(text)
    os.environ.update(JKS_SYSROOT=root, LOGF=root + '.log', MODE='', CONFDIR=conf)
    Moon.state = 'standby'
    Moon.conf, Moon.klipper, Moon.breaks, Moon.objects, Moon.saves, Moon.full = None, 'ready', '', ['toolhead'], 0, 0
    return root, conf


def snap(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = os.readlink(p) if os.path.islink(p) else hashlib.md5(open(p, 'rb').read()).hexdigest()
    return out


def run(*args, answers=(), port=SSH):
    left, asked = list(answers), []

    def reply(q=''):
        asked.append(q)
        if not left:
            raise EOFError
        return left.pop(0)
    real, builtins.input = builtins.input, reply
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            code = jr.main(['127.0.0.1', '--ssh-port', str(port), '--folder', BK] + list(args))
    finally:
        builtins.input = real
    return code, buf.getvalue() + '\n'.join(asked), left


BK = os.path.join(T, 'backups')


def backups():
    return sorted(os.listdir(BK)) if os.path.isdir(BK) else []


def clear():
    shutil.rmtree(BK, True)


# most checks here are about JKS itself, so the guide has no Deck to offer until the part about the Deck
own_deck, jr.parts.deck_file = jr.parts.deck_file, lambda: ''
real_real_place, jr.in_place = jr.in_place, lambda remote: False         # not from the folder this test is in

# looking changes nothing
root, conf = fake('/usr/data/printer_data')
a = snap(root)
code, out, _ = run('--check')
ok('check: works and changes nothing', code == 0 and snap(root) == a and 'K1 or Nebula Pad' in out and 'Moonraker:       answers' in out)
ok('check: one ssh call, nothing sent but the look', open(root + '.log').read().count('\n') == 1)
ok('check: names the rooting case and the recovery route', 'case 1' in out and 'X2000E' in out and 'recovery:' in out)

# the whole way on a K1
code, out, left = run(answers=['y', 'y'])
home = root + '/usr/data/JaCaL-Klipper-Suite'
ok('K1: installs', code == 0 and left == [] and os.path.exists(conf + '/jks/jks_loader.cfg'))
ok('K1: printer.cfg untouched, told to add the line', open(conf + '/printer.cfg').read() == '[printer]\nkinematics: corexy\n' and 'yours: add' in out)
ok('K1: one checked backup', len(backups()) == 1 and backups()[0].endswith('.tar.gz'))
bk = os.path.join(BK, backups()[0])
names = tarfile.open(bk).getnames()
ok('K1: config and database are in it, from before JKS', 'config/printer.cfg' in names and 'database/data.mdb' in names and not any('jks' in x for x in names))
ok('K1: no Windows line ends sent', not any(b'\r\n' in open(os.path.join(d, f), 'rb').read() for d, _, fs in os.walk(home) for f in fs if f.endswith(('.sh', '.py', '.cfg'))))
ok("K1: this PC's Engine settings and data stay here", not os.path.exists(home + '/engine/data'))
with open(home + '/engine/jks_engine.cfg', 'a') as f:
    f.write('# mine\n')
code, out, _ = run(answers=['y', 'y'])
ok('K1: again: keeps Engine settings', code == 0 and '# mine' in open(home + '/engine/jks_engine.cfg').read())

# the helper that lets a slow pad start quickly. Python is a small stand-in here
def fast(python):
    root, conf = fake('/usr/data/printer_data')
    clear()
    k = root + '/usr/share/klipper'
    os.makedirs(k + '/klippy/extras')
    with open(root + '/python', 'w') as f:
        f.write('#!/bin/sh\n' + python)
    os.chmod(root + '/python', 0o755)
    jr.KLIPPER, Moon.where = k, {'klipper_path': k, 'python_path': root + '/python'}
    code, out, _ = run(answers=['y', 'y'])
    jr.KLIPPER, Moon.where = '/usr/share/klipper', {}
    return root, conf, code, out, k + '/klippy/extras'


root, conf, code, out, ex = fast('cat "$4" > "$5"; echo "478 macros are ready"\n')
home = root + '/usr/data/JaCaL-Klipper-Suite'
ok('fast start: the helper and what switches it on are there', code == 0 and '478 macros are ready' in out and sorted(os.listdir(ex)) == ['jks_fast.cfg', 'jks_fast.py']
   and open(ex + '/jks_fast.cfg').read() == '[jks_fast]\ncache: %s/.cache/macros.bin\n' % home)
ok('fast start: it reads the JKS in the config folder', open(home + '/.cache/macros.bin').read() == '[include %s/jks/jks_loader.cfg]\n' % conf)
for what, python in (('breaks', 'exit 1\n'), ('makes nothing', 'true\n')):
    root, conf, code, out, ex = fast(python)
    ok('fast start: %s: nothing of it stays, JKS goes on' % what, code == 0 and os.listdir(ex) == [] and 'the slow way' in out and os.path.exists(conf + '/jks/jks_loader.cfg'))
ok('fast start: only on a pad that has Klipper where JKS looks', jr.KLIPPER + '/klippy/extras/jks_fast*.cfg' in open(jr.REPO + '/jks/jks_loader.cfg').read())
sys.path.insert(0, jr.REPO + '/tools/klipper')
import jks_fast as jf
sys.modules.setdefault('jinja2', jf.types.ModuleType('jinja2'))


class Env:
    def __init__(self):
        self.n = 0

    def compile(self, source, name=None):
        self.n += 1
        return compile(source, 'x', 'exec')


def start(path, *macros):
    c, e = jf.Cache(path), Env()
    c.hook(e)
    got = [e.compile(m) for m in macros]
    c.save()
    return e.n, got


cf = os.path.join(T, 'macros.bin')
first, second = start(cf, 'a = 1', 'b = 2'), start(cf, 'a = 1', 'b = 2')
ok('fast start: the second time nothing is translated, and it is the same', first[0] == 2 and second[0] == 0 and first[1] == second[1])
ok('fast start: only a changed macro is translated', start(cf, 'a = 1', 'b = 3')[0] == 1 and len(jf.Cache(cf).known) == 2)
with open(cf, 'r+b') as f:
    f.truncate(20)
ok('fast start: half a file is no problem', start(cf, 'a = 1', 'b = 3')[0] == 2 and start(cf, 'a = 1', 'b = 3')[0] == 0)
was_version, jf.version = jf.version, lambda: 'other'
ok('fast start: another Python or Jinja: all over again', start(cf, 'a = 1')[0] == 1)
jf.version = was_version
ok('fast start: a folder that is not there does not stop Klipper', start('/nowhere/x.bin', 'a = 1')[0] == 1)
fds = jf.Fds({3: 'x'}).copy()
del fds[3]
ok('fast start: a program that hung up does nothing', fds[3].write_callback(0) is None and fds[3].read_callback(0) is None and 3 not in fds)

# standing still: one copy of the config for all macros, and nothing of the start is looked through again
import copy
import gc


class Conf:
    def __init__(self):
        self.raw = {'printer': {'kinematics': 'corexy'}}

    def get_status(self, eventtime):
        return {'config': self.raw, 'settings': {}, 'warnings': [], 'save_config_pending': False}


class Prt:
    def __init__(self):
        self.conf, self.on = Conf(), {}
        self.macro = types.SimpleNamespace(env=Env())

    def get_printer(self):
        return self

    def get(self, name):
        return cf

    def load_object(self, config, name):
        return self.macro

    def lookup_object(self, name, default=None):
        return self.conf if name == 'configfile' else default

    def get_reactor(self):
        return types.SimpleNamespace(_fds={})

    def register_event_handler(self, name, f):
        self.on[name] = f


import types
prt = Prt()
raw = prt.conf.raw
jf.load_config(prt)
prt.on['klippy:ready']()
frozen = gc.get_freeze_count()
one, two = copy.deepcopy(prt.conf.get_status(1)), copy.deepcopy(prt.conf.get_status(2))
ok('standing still: all macros share one copy of the config', one['config'] is two['config'] and one['config'] == raw)
ok('standing still: and it is not the one of Klipper', one['config'] is not raw and one['config']['printer'] is not raw['printer'])
ok('standing still: the small parts are still copied', one['warnings'] is not two['warnings'])
ok('standing still: web pages can still read it', jr.json.loads(jr.json.dumps(one))['config'] == raw)
raw['extruder'] = {'max_temp': 300}
ok('standing still: what comes later is in it', 'extruder' in prt.conf.get_status(3)['config'])
prt.on['klippy:disconnect']()
ok('standing still: what was there is skipped, until a restart', frozen > 1000 and gc.get_freeze_count() == 0)

# put it back
home = root + '/usr/data/JaCaL-Klipper-Suite'
root, conf = fake('/usr/data/printer_data')
clear()
run(answers=['y', 'y'])
bk = os.path.join(BK, backups()[0])
with open(conf + '/printer.cfg', 'w') as f:
    f.write('broken')
before = len(backups())
ok('restore: no means no', run('--restore', bk, answers=['n'])[0] == 1 and open(conf + '/printer.cfg').read() == 'broken')
import time
time.sleep(1.1)
code, out, _ = run('--restore', bk, answers=['y'])
ok('restore: config is back', code == 0 and open(conf + '/printer.cfg').read().startswith('[printer]'))
ok('restore: what was there is saved first', len(backups()) == before + 1)
ok("restore: Moonraker's database is left alone", 'database' in out or 'own data' in out)
evil = os.path.join(T, 'evil.tar.gz')
with tarfile.open(evil, 'w:gz') as t:
    for name in ('config/printer.cfg', 'config/../../etc/passwd'):
        t.addfile(tarfile.TarInfo(name), io.BytesIO(b''))
a = snap(root)
ok('restore: refuses a file that reaches outside', run('--restore', evil, answers=['y'])[0] == 1 and snap(root) == a)
ok('restore: refuses something else', run('--restore', WRAP, answers=['y'])[0] == 1 and snap(root) == a)

# the Engine choice: a flag (default installs it, --no-engine leaves it out)
root, conf = fake('/usr/data/printer_data')
clear()
code, out, _ = run(answers=['y', 'y'])
ok('default: the installer runs without --no-engine', code == 0 and '--no-engine' not in open(root + '.log').read())
root, conf = fake('/usr/data/printer_data')
clear()
code, out, _ = run('--no-engine', answers=['y', 'y'])
ok('--no-engine: macros only, the flag reaches install_root.sh', code == 0 and '--no-engine' in open(root + '.log').read() and os.path.exists(conf + '/jks/jks_loader.cfg'))

# saying no, printing, not knowing
for what, answers, state in (('no to the start', ['n'], 'standby'), ('printing', ['y', 'y'], 'printing'), ('paused', ['y', 'y'], 'paused')):
    root, conf = fake('/mnt/UDISK/printer_data')
    clear()
    Moon.state = state
    a = snap(root)
    code, out, _ = run(answers=answers)
    ok('%s: nothing changed' % what, code == 1 and snap(root) == a and backups() == [])
root, conf = fake('/mnt/UDISK/printer_data')
code, out, _ = run(answers=['y', 'n'])
ok('no to the install: config not touched', code == 1 and not os.path.exists(conf + '/jks') and os.path.exists(root + '/mnt/UDISK/JaCaL-Klipper-Suite/jks'))
# no Moonraker yet: the guide puts its own on. What it sends is a small stand-in here; check_pad.py runs the real one.
def bare(argv=b'python\0/k/klippy.py\0/usr/data/printer_data/config/printer.cfg\0-a\0/tmp/klippy_uds\0', conffile=False, folder='config'):
    root, conf = fake('/usr/data/printer_data', port=1, folder=folder)
    clear()
    if not conffile:
        os.remove(conf + '/moonraker.conf')
    os.makedirs(root + '/proc/10')
    open(root + '/proc/10/cmdline', 'wb').write(argv)
    os.makedirs(root + '/usr/data/printer_data', exist_ok=True)
    return root, conf


def pack(deck=''):
    jr.MOON_PORT = moon.server_port if PAD['ok'] else 1
    PAD['deck'] = deck
    text = """import os, sys
a = sys.argv
conf = a[a.index('--conf') + 1]
print('JKS: ' + ' '.join(a[1:]))
if %r:
    sys.exit(1)
open(conf + '/moonraker.conf', 'w').write('[server]\\nport: %d\\n')
""" % (PAD['fails'], moon.server_port)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as t:
        i = tarfile.TarInfo('jks_pad.py')
        i.size = len(text)
        t.addfile(i, io.BytesIO(text.encode()))
    return buf.getvalue()


PAD = {'ok': True, 'fails': False, 'deck': None}
real_pack, jr.parts.pack, real_deck, jr.parts.deck_file = jr.parts.pack, pack, jr.parts.deck_file, lambda: '/x/jks-deck.zip'
root, conf = bare()
Moon.conf = conf
code, out, left = run(answers=['y', 'y', 'y', 'y', 'y'])
ok('no Moonraker: puts it on, then JKS, then the line', code == 0 and not left and '--uds /tmp/klippy_uds --service initd' in out and ':7140' in out
   and os.path.exists(conf + '/jks/jks_loader.cfg') and open(conf + '/printer.cfg').read().startswith('[include jks/') and PAD['deck'] == '/x/jks-deck.zip')
ok('no Moonraker: the backup is from before it', len(backups()) == 1 and 'config/moonraker.conf' not in tarfile.open(os.path.join(BK, backups()[0])).getnames())
ok('no Moonraker: Engine gets its port', 'port: %d' % moon.server_port in open(root + '/usr/data/JaCaL-Klipper-Suite/engine/jks_engine.cfg').read())
jr.parts.deck_file = lambda: ''
root, conf = bare()
code, out, _ = run(answers=['y', 'y', 'y', 'n'])
ok('no Deck file: says so, Moonraker goes on without it', 'without a page' in out and ':7140' not in out and PAD['deck'] == '' and os.path.exists(conf + '/moonraker.conf'))
PAD['fails'] = True
root, conf = bare()
a = snap(root)
code, out, _ = run(answers=['y', 'y', 'y'])
ok('Moonraker does not work there: nothing stays behind', code == 1 and 'as it was' in out and snap(root) == a and not os.path.exists(root + '/usr/data/jks-pad'))
PAD.update(fails=False, ok=False)
root, conf = bare()
code, out, _ = run(answers=['y', 'y', 'y'])
ok('Moonraker runs but this PC can not reach it', code == 1 and "can't reach" in out)
PAD['ok'] = True
root, conf = bare()
os.makedirs(root + '/usr/data/jks-pad')
code, out, _ = run(answers=['y', 'y', 'y'])
ok('a folder that is there already is left alone', code == 1 and 'there already' in out and os.path.isdir(root + '/usr/data/jks-pad'))


def no_net(deck=''):
    raise jr.parts.Stop('could not get it.')


jr.parts.pack = no_net
root, conf = bare()
a = snap(root)
code, out, _ = run(answers=['y', 'y', 'y'])
ok('no internet: nothing changed', code == 1 and 'could not get it. Nothing was changed.' in out and snap(root) == a)
for what, kw, word in (('it is there but off', {'conffile': True}, 'not running'), ('Klipper without a socket', {'argv': b'python\0/k/klippy.py\0/usr/data/printer_data/config/printer.cfg\0'}, '(-a)')):
    root, conf = bare(**kw)
    a = snap(root)
    code, out, _ = run(answers=['n'])
    ok('no Moonraker, %s: says why and asks' % what, code == 1 and word in out and snap(root) == a)
jr.parts.pack, jr.parts.deck_file, jr.MOON_PORT = real_pack, own_deck, 7125
# run on the pad itself, whose Klipper was started with // in the path like on a real Sonic Pad
root, conf = fake('/mnt/UDISK', folder='printer_config')
clear()
os.environ.update(JKS_SSH=json.dumps(['false']), SSH_CONNECTION='10.0.0.9 5000 127.0.0.1 22')
code, out, _ = run('--check', '--config=' + root + '/mnt/UDISK//printer_config', port=SHUT)      # run() gives an address, and that needs ssh
ok('an address still needs ssh', code == 1)
real_main, jr.main = jr.main, lambda argv: real_main(['here'] + argv[1:])
code, out, _ = run('--check', '--config=' + root + '/mnt/UDISK//printer_config', port=SHUT)
ok('here: looks at the pad without ssh', code == 0 and 'this pad itself, 127.0.0.1' in out and 'config folder:   %s\n' % conf in out)
code, out, left = run('--config=' + root + '/mnt/UDISK//printer_config', answers=['y', 'y', 'n', 'n'], port=SHUT)
ok('here: backup and install', code == 0 and not left and len(backups()) == 1 and os.path.exists(conf + '/jks/jks_loader.cfg') and 'jks_root.py here --restore' in out)
# from a git clone on the pad, the way install.sh starts it: that clone is used, not a copy of it
import subprocess
real_place, real_repo = jr.in_place, jr.REPO
jr.in_place, jr.REPO = real_real_place, os.path.join(T, 'clone')
os.makedirs(jr.REPO)
for f in jr.SEND:
    (shutil.copytree if os.path.isdir(os.path.join(real_repo, f)) else shutil.copy)(os.path.join(real_repo, f), os.path.join(jr.REPO, f))
if os.path.exists(jr.REPO + '/engine/jks_engine.cfg'):
    os.remove(jr.REPO + '/engine/jks_engine.cfg')
subprocess.check_call(['git', 'init', '-q', jr.REPO])
real_mem = jr.in_memory
jr.SETTLE, was_wait, jr.WAIT = 0, jr.WAIT, 5
root, conf = fake('/usr/data/printer_data')
Moon.conf = conf
a = snap(root)
code, out, _ = run('--parts', 'ask', answers=['n'], port=SHUT)
ok('one installer on a pad: no to JKS Macro changes nothing', code == 1 and 'this is what you can install' in out and snap(root) == a)
jr.in_memory = lambda p: True
code, out, _ = run('--parts', 'macros', port=SHUT)
ok('one installer on a pad: not from a folder in memory', code == 1 and 'power is off' in out and not os.path.exists(conf + '/jks'))
jr.in_memory = lambda p: False
code, out, left = run('--parts', 'ask', answers=['', 'n', 'n'], port=SHUT)
ok('one installer on a pad: only the macros', code == 0 and not left and os.path.realpath(conf + '/jks/jks_loader.cfg') == os.path.realpath(jr.REPO + '/jks/jks_loader.cfg')
   and not os.path.exists(root + '/etc/init.d/S99jks_engine') and 'path: ' + jr.REPO in open(conf + '/moonraker.conf').read() and not os.path.exists(root + '/usr/data/JaCaL-Klipper-Suite'))
ok('one installer on a pad: JKS can remember things without anybody editing', '\n[save_variables]\nfilename: ' in open(conf + '/jks_user/jks_user_config.cfg').read().replace('\r', ''))
code, out, left = run('--parts', 'ask', answers=['y', 'n', 'y'], port=SHUT)
ok('one installer on a pad: again, now with Engine', code == 0 and not left and 'you have it' in out and os.path.exists(root + '/etc/init.d/S99jks_engine'))
root, conf = fake('/usr/data/printer_data')
Moon.conf = conf
code, out, left = run('--parts', 'macros', port=SHUT)
cfg = open(conf + '/printer.cfg').read()
ok('one installer on a pad: the line goes in by itself', code == 0 and cfg == '[include jks/jks_loader.cfg]\n[printer]\nkinematics: corexy\n' and 'JKS in it' in out and 'ast step' not in out and 'by hand' not in out)
root, conf = fake('/usr/data/printer_data')
Moon.conf, Moon.breaks = conf, 'made-up fault'
code, out, left = run('--parts', 'macros', port=SHUT)
ok('one installer on a pad: and out again when Klipper does not start', code == 1 and open(conf + '/printer.cfg').read() == '[printer]\nkinematics: corexy\n' and 'made-up fault' in out)
Moon.breaks, jr.WAIT, jr.SETTLE = '', was_wait, 6
jr.HERE[0] = False
jr.in_memory, jr.in_place, jr.REPO = real_mem, real_place, real_repo
jr.main = real_main
os.environ['JKS_SSH'] = json.dumps(['sh', WRAP])
del os.environ['SSH_CONNECTION']
clear()
ok('the Deck that comes with JKS is found and fits', os.path.isfile(jr.parts.deck_file()) and {'index.html', 'config.json'} <= set(jr.parts.files_in(open(os.path.join(jr.parts.REPO, 'deck', 'jks-deck.zip'), 'rb').read(), '.zip')))
# a pad with its own Moonraker, like a stock Sonic Pad: only the page goes next to it. check_pad.py runs the real page.
page_fails = [False]


def page_pack(deck='', moon=True):
    PAD['deck'], PAD['moon'] = deck, moon
    text = "import sys\nprint('JKS: ' + ' '.join(sys.argv[1:]))\nsys.exit(%d)\n" % page_fails[0]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as t:
        i = tarfile.TarInfo('jks_pad.py')
        i.size = len(text)
        t.addfile(i, io.BytesIO(text.encode()))
        if PAD.get('page'):
            i = tarfile.TarInfo('deck/index.html')
            i.size = len(PAD['page'])
            t.addfile(i, io.BytesIO(PAD['page']))
    return buf.getvalue()


jr.parts.pack, jr.parts.deck_file, real_open = page_pack, lambda: '/x/jks-deck.zip', jr.port_open
jr.port_open = lambda host, port, wait=3: port != 7140 and real_open(host, port, wait)
root, conf = fake('/mnt/UDISK', folder='printer_config')
open(root + '/etc/rc.common', 'w').close()
clear()
old = open(conf + '/moonraker.conf').read()
code, out, left = run(answers=['y', 'y', 'y'])
ok('stock Sonic Pad: the Deck goes next to its Moonraker', code == 0 and not left and 'install-page --conf %s --port %d --service procd' % (conf, moon.server_port) in out
   and 'that is JKS Deck' in out and PAD['moon'] is False and os.path.exists(root + '/mnt/UDISK/jks-pad/jks_pad.py'))
ok('stock Sonic Pad: its moonraker.conf is as it was', open(conf + '/moonraker.conf').read() == old)
ok('stock Sonic Pad: says what to add when Moonraker keeps the page out', 'cors_domains' in out and 'http://127.0.0.1:7140' in out)
code, out, _ = run(answers=['y', 'y', 'y'])
ok('stock Sonic Pad: again: the folder is left alone', code == 0 and 'there already' in out)
root, conf = fake('/mnt/UDISK', folder='printer_config')
PAD['page'] = b'first'
code, out, left = run('--parts', 'deck')
ok('one installer: the Deck without asking twice', code == 0 and not left and open(root + '/mnt/UDISK/jks-pad/deck/index.html', 'rb').read() == b'first')
PAD['page'] = b'second'
code, out, left = run('--parts', 'deck')
ok('one installer: again: the Deck is updated', code == 0 and not left and 'JKS Deck is updated' in out and open(root + '/mnt/UDISK/jks-pad/deck/index.html', 'rb').read() == b'second'
   and not os.path.exists(root + '/mnt/UDISK/jks-pad/new') and not os.path.exists(root + '/mnt/UDISK/jks-pad/deck.old'))
PAD['page'] = b''
code, out, left = run('--parts', 'deck')
ok('one installer: a Deck that came over broken: the old one stays', code == 0 and 'as it was' in out and open(root + '/mnt/UDISK/jks-pad/deck/index.html', 'rb').read() == b'second')
mc = open(conf + '/moonraker.conf').read()
ok("one installer: Creality's own moonraker.conf gets no Update line for the Deck", 'update_manager' not in mc)
mc += '\n[update_manager jks]\ntype: git_repo\n'
open(conf + '/moonraker.conf', 'w').write(mc)
PAD['page'] = b'third'
for _ in range(2):
    code, out, left = run('--parts', 'deck')
new = open(conf + '/moonraker.conf').read()
ok('one installer: where JKS is in the update list the Deck gets its own Update button, once', code == 0 and new.startswith(mc) and new.count('[update_manager jks-deck]') == 1
   and 'path: %s/mnt/UDISK/jks-pad/deck\n' % root in new and 'no Update button' not in out)
PAD['page'] = b''
root, conf = fake('/mnt/UDISK', folder='printer_config')
code, out, _ = run(answers=['y', 'y', 'n'])
ok('stock Sonic Pad: no to the Deck: JKS is on, no Deck', code == 0 and os.path.exists(conf + '/jks') and not os.path.exists(root + '/mnt/UDISK/jks-pad'))
page_fails[0] = True
root, conf = fake('/mnt/UDISK', folder='printer_config')
code, out, _ = run(answers=['y', 'y', 'y'])
ok('stock Sonic Pad: the Deck fails: JKS stays, its folder goes', code == 0 and 'JKS Deck is not on it' in out and os.path.exists(conf + '/jks') and not os.path.exists(root + '/mnt/UDISK/jks-pad'))
page_fails[0] = False
real_moon, jr.moonraker = jr.moonraker, lambda h, p, path: dict(real_moon(h, p, path) or {}, config_file='/mnt/UDISK/other/printer.cfg') if path == '/printer/info' else real_moon(h, p, path)
root, conf = fake('/mnt/UDISK', folder='printer_config')
code, out, _ = run(answers=['y', 'y'])
ok("another printer's Moonraker: no Deck on it", code == 0 and 'belongs to /mnt/UDISK/other/printer.cfg' in out and not os.path.exists(root + '/mnt/UDISK/jks-pad'))
jr.moonraker = real_moon
jr.port_open = lambda host, port, wait=3: port == 7140 or real_open(host, port, wait)
root, conf = fake('/mnt/UDISK', folder='printer_config')
code, out, _ = run(answers=['y', 'y'])
ok('port 7140 in use: nothing added', code == 0 and 'already answers on port 7140' in out and not os.path.exists(root + '/mnt/UDISK/jks-pad'))
jr.port_open, jr.parts.pack, jr.parts.deck_file = real_open, real_pack, lambda: ''
ok('no word about other people\'s scripts', 'Helper' not in open(jr.__file__, encoding='utf-8').read())
root, conf = fake('/usr/data/printer_data', port=1)
a = snap(root)
ok("no Moonraker: asks if it's idle", run(answers=['y', 'n'])[0] == 1 and snap(root) == a)
ok('no Moonraker: goes on if told', run(answers=['y', 'y', 'y', 'y'])[0] == 0 and os.path.exists(conf + '/jks'))

# a config folder that is a link, with a hard link in it
root, conf = fake('/usr/data/printer_data')
clear()
os.rename(conf, root + '/usr/data/real_config')
os.symlink(root + '/usr/data/real_config', conf)
os.link(conf + '/printer.cfg', conf + '/z_same.cfg')
code, out, _ = run('--backup')
ok('linked config folder: backup works', code == 0 and len(backups()) == 1)
bk = os.path.join(BK, (backups() or ['none'])[0])
names = tarfile.open(bk).getnames() if backups() else []
ok('linked config folder: the files are in it', {'config/printer.cfg', 'config/z_same.cfg', 'config/moonraker.conf', 'database/data.mdb'} <= set(names))
for q in ('printer.cfg', 'z_same.cfg'):
    os.remove(conf + '/' + q)
time.sleep(1.1)
open(conf + '/printer.cfg', 'w').write('broken')
code, out, _ = run('--restore', bk, answers=['y'])
ok('linked config folder: restored, and still a link', code == 0 and os.path.islink(conf)
   and all(open(conf + '/' + q).read().startswith('[printer]') for q in ('printer.cfg', 'z_same.cfg')))
clear()

# the last step: one line in printer.cfg, and back out when Klipper does not like it
jr.SETTLE, jr.WAIT = 0, 5
CFG = b'# caf\xc3\xa9 \xff\r\n[printer]\r\nkinematics: corexy\r\n\r\n#*# <---- SAVE_CONFIG ---->\r\n#*# x = 1\r\n'


def ready_one(old=CFG):
    root, conf = fake('/usr/data/printer_data')
    clear()
    Moon.conf = conf
    open(conf + '/printer.cfg', 'wb').write(old)
    return conf + '/printer.cfg'


LINE = b'[include jks/jks_loader.cfg]'
p = ready_one()
code, out, left = run(answers=['y', 'y', 'y'])
ok('last step: the line is on top, the rest is untouched', code == 0 and not left and open(p, 'rb').read() == LINE + b'\r\n' + CFG and 'JKS in it' in out and 'Last step, yours' not in out)
code, out, left = run(answers=['y', 'y', 'n'])
ok('last step: again: it is not added twice', code == 0 and open(p, 'rb').read().count(LINE) == 1 and left == ['n'])
p = ready_one(b'\xef\xbb\xbf[printer]\nkinematics: corexy')
run(answers=['y', 'y', 'y'])
ok('last step: a file with a BOM', open(p, 'rb').read() == b'\xef\xbb\xbf' + LINE + b'\n[printer]\nkinematics: corexy')
p = ready_one()
code, out, _ = run(answers=['y', 'y', 'n'])
ok('last step: no means no', code == 0 and open(p, 'rb').read() == CFG and 'Last step, yours' in out)
p = ready_one()
Moon.breaks = "Option 'foo' is not valid\nin section 'bar'"
code, out, _ = run(answers=['y', 'y', 'y'])
ok('last step: Klipper refuses: the old file is back, and why', code == 1 and open(p, 'rb').read() == CFG and Moon.klipper == 'ready' and "Option 'foo' is not valid in section 'bar'" in out and 'old printer.cfg is back and Klipper is ready' in out)
p = ready_one()
Moon.breaks, Moon.full, naps = 'bad', 2, time.sleep
jr.time.sleep = lambda s: naps(min(s, 0.01))
code, out, _ = run(answers=['y', 'y', 'y'])
ok('last step: it can not be put back: says exactly what to do', code == 1 and 'could NOT be put back' in out and LINE.decode() in out)
p = ready_one()
Moon.full = 1
Moon.saves = 0
code, out, _ = run(answers=['y', 'y', 'y'])
ok('last step: a full disk: nothing changed', code == 1 and 'as it was' in out and 'NOT' not in out and open(p, 'rb').read() == CFG)
jr.time.sleep = naps
p = ready_one()
Moon.klipper = 'shutdown'
code, out, _ = run(answers=['y', 'y'])
ok('last step: a Klipper that is down already is left alone', open(p, 'rb').read() == CFG and 'nobody could tell' in out and 'Last step, yours' in out)
root, conf = fake('/usr/data/printer_data')
clear()
Moon.conf = os.path.join(T, 'other')
os.makedirs(Moon.conf, exist_ok=True)
open(Moon.conf + '/printer.cfg', 'w').write('[printer]\n')
code, out, _ = run(answers=['y', 'y'])
ok('last step: a Moonraker with another config folder is left alone', open(Moon.conf + '/printer.cfg').read() == '[printer]\n' and 'Last step, yours' in out)

# backups that go wrong stop everything
for mode in ('cut', 'lost'):
    root, conf = fake('/usr/data/printer_data')
    clear()
    os.environ['MODE'] = mode
    code, out, _ = run(answers=['y', 'y'])
    ok('backup %s: thrown away, nothing installed' % mode, code == 1 and backups() == [] and not os.path.exists(conf + '/jks')
       and not os.path.exists(root + '/usr/data/JaCaL-Klipper-Suite') and 'thrown away' in out)

# ssh trouble
root, conf = fake('/usr/data/printer_data')
os.environ['MODE'] = 'denied'
ok('wrong password: plain message', 'Permission denied' in run('--check')[1])
os.environ['MODE'] = 'changed'
ok('changed key: explained, not skipped', 'ssh-keygen -R' in run('--check')[1])
os.environ['MODE'] = 'oldkey'
code, out, _ = run('--check')
ok('old key type: tries again', code == 0 and 'older kind' in out)
r = jr.Remote('h', 'root', 22)
r.old_keys = True
del os.environ['JKS_SSH']
ok('old key type: only that option is added', r.cmd('x')[-4:] == ['-o', 'HostKeyAlgorithms=+ssh-rsa', 'root@h', 'x'])
ok('ssh never skips the host key check', not any('StrictHost' in x for x in r.cmd('x')))
os.environ['JKS_SSH'] = json.dumps(['sh', WRAP])

# root still off: each kind gets its own menu, stop stops
for i, word in (('1', 'Root account information'), ('2', 'USB stick'), ('4', 'Configure > Other settings')):
    code, out, _ = run(answers=[i, '', 'stop'], port=SHUT)
    ok('root off, kind %s: shows where' % i, code == 1 and word in out and 'warranty' in out and 'still closed' in out)
ok('root off: a wrong number stops', run(answers=['9'], port=SHUT)[0] == 1)
code, out, _ = run('--check', port=SHUT)
ok('root off with --check: no questions', code == 1)
ok('root off with --check: shows the three cases', 'Secure boot locked' in out and 'case 2 or 3' in out and jr.ROOT_HELP['exploit_2025'] in out)

# other layouts
root, conf = fake('/mnt/UDISK', folder='printer_config')
clear()
code, out, _ = run(answers=['y', 'y'])
ok('stock Sonic Pad: installs next to its config', code == 0 and 'Sonic Pad' in out and os.path.exists(root + '/mnt/UDISK/JaCaL-Klipper-Suite/install_root.sh') and os.path.exists(conf + '/jks'))
ok('stock Sonic Pad: backup is its own folder', tarfile.open(os.path.join(BK, backups()[0])).getnames()[0] == 'printer_config')
root, conf = fake('/home/pi/printer_data')
os.makedirs(root + '/run/systemd/system')
os.environ['JKS_OWNER'] = '1000'
a = snap(root)
code, out, _ = run(answers=['y', 'y', 'y'])
ok('normal user Klipper: sent to install.sh', code == 1 and 'install.sh' in out and snap(root) == a)
del os.environ['JKS_OWNER']
root, conf = fake('/usr/data/printer_data')
for i, c in enumerate(('/usr/data/printer_data/config', '/usr/data/two/config')):
    os.makedirs('%s/proc/%d' % (root, i + 10))
    with open('%s/proc/%d/cmdline' % (root, i + 10), 'w') as f:
        f.write('python\0/k/klippy.py\0%s/printer.cfg\0' % c)
a = snap(root)
code, out, _ = run(answers=['y', 'y'])
ok('two printers: lists them, asks which', code == 1 and '/usr/data/two/config' in out and '--config' in out and snap(root) == a)
ok('two printers: --config picks', run('--config', conf, answers=['y', 'y'])[0] == 0 and os.path.exists(conf + '/jks'))
os.makedirs(root + '/usr/data/JaCaL-Klipper-Suite/.git', exist_ok=True)
ok('a git copy is not written over', 'git pull' in run('--config', conf, answers=['y', 'y'])[1])
for bad in ('-oProxyCommand=x', 'a b', 'a;b'):
    buf = io.StringIO()
    with redirect_stdout(buf):
        real, builtins.input = builtins.input, lambda q='': bad
        code = jr.main(['--ssh-port', str(SSH)])
        builtins.input = real
    ok('address %r refused' % bad, code == 1 and 'not an address' in buf.getvalue())

shutil.rmtree(T, True)
moon.shutdown()
print('%d problem(s). %d root guide checks ran (shell: %s).' % (len(BAD), N[0], SHELL_NAME))
sys.exit(1 if BAD else 0)
