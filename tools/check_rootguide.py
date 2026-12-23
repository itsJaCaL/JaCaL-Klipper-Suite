#!/usr/bin/env python3
"""Tests jks_root.py against fake K1, K2 and Sonic Pad folders. "ssh" is a small script that runs the same commands here.
Linux or WSL only: it needs the sh and tar a printer has."""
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


def ok(what, cond):
    N[0] += 1
    if not cond:
        BAD.append(what)
        print('ERROR: ' + what)


class Moon(BaseHTTPRequestHandler):
    state = 'standby'

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = {'result': {'status': {'print_stats': {'state': Moon.state}}} if 'query' in self.path else {'klippy_state': 'ready'}}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())


moon = HTTPServer(('127.0.0.1', 0), Moon)
threading.Thread(target=moon.serve_forever, daemon=True).start()
door = socket.socket()
door.bind(('127.0.0.1', 0))
door.listen(50)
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


# looking changes nothing
root, conf = fake('/usr/data/printer_data')
a = snap(root)
code, out, _ = run('--check')
ok('check: works and changes nothing', code == 0 and snap(root) == a and 'K1 or Nebula Pad' in out and 'Moonraker:       answers' in out)
ok('check: one ssh call, nothing sent but the look', open(root + '.log').read().count('\n') == 1)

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

# put it back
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
root, conf = fake('/usr/data/printer_data', port=1)
a = snap(root)
ok('no Moonraker: says what is missing and asks', 'Helper Script' in run(answers=['n'])[1] and snap(root) == a)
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
ok('root off with --check: no questions', run('--check', port=SHUT)[0] == 1)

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
print('%d problem(s). %d root guide checks ran.' % (len(BAD), N[0]))
sys.exit(1 if BAD else 0)
