#!/usr/bin/env python3
"""Runs install.sh on made-up printers the way a person does: in a terminal, answering its questions. Linux or WSL only.
sudo, nginx, systemctl and Moonraker are made-up ones. The Creality side is in check_rootguide.py."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

if not sys.platform.startswith('linux'):
    print('0 problem(s). The installer check needs Linux or WSL, so it did not run.')
    sys.exit(0)
import pty
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.argv = sys.argv[:1]
import check_install as ci

N, BAD = [0], []
SITE = 'server {\n    listen 80 default_server;\n    access_log /var/log/nginx/mainsail-access.log;\n    root /home/pi/mainsail;\n}\n'


def ok(what, cond, out=''):
    N[0] += 1
    if not cond:
        BAD.append(what)
        print('ERROR: %s\n%s' % (what, out[-900:]))


class Moon(BaseHTTPRequestHandler):
    conf, breaks, state, posts, restarted = '', False, 'standby', [], False

    def log_message(self, *a):
        pass

    def send(self, body, code=200):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else json.dumps({'result': body}).encode())

    def on(self):
        return b'[include jks/' in open(Moon.conf + '/printer.cfg', 'rb').read()

    def do_POST(self):
        data = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        Moon.posts.append(self.path)
        if self.path == '/server/files/upload':
            edge = self.headers['Content-Type'].split('boundary=')[1].encode()
            part = [q for q in data.split(b'--' + edge) if b'filename="printer.cfg"' in q][0]
            open(Moon.conf + '/printer.cfg', 'wb').write(part.split(b'\r\n\r\n', 1)[1][:-2])
        self.send({})

    def do_GET(self):
        if self.path.startswith('/server/files/config/'):
            p = Moon.conf + '/' + self.path[21:]
            return self.send(open(p, 'rb').read()) if os.path.isfile(p) else self.send({}, 404)
        if self.path == '/printer/info':
            bad = Moon.breaks and self.on()
            return self.send({'state': 'error' if bad else 'ready', 'state_message': 'made-up fault' if bad else ''})
        if self.path == '/printer/objects/list':
            return self.send({'objects': ['toolhead'] + ['gcode_macro JKS'] * self.on()})
        if 'query' in self.path:
            return self.send({'status': {'print_stats': {'state': Moon.state}}})
        self.send({'version_info': {'klipper': {}}} if 'update' in self.path else {'klippy_state': 'ready'})


moon = HTTPServer(('127.0.0.1', 0), Moon)
threading.Thread(target=moon.serve_forever, daemon=True).start()
base = tempfile.mkdtemp(prefix='jksc')


def host(mainsail=True, line=False):
    h = ci.Host(base)
    for f in ('tools/jks_root.py', 'tools/jks_pad_parts.py', 'tools/jks_fill_user.py', 'deck'):
        (shutil.copytree if os.path.isdir(ci.REPO + '/' + f) else shutil.copy)(ci.REPO + '/' + f, h.repo + '/' + f)
    s = h.read(h.repo + '/tools/jks_root.py')
    h.write(h.repo + '/tools/jks_root.py', s.replace('SETTLE = 6 ', 'SETTLE = 0 ').replace('WAIT = 300 ', 'WAIT = 4 '))
    h.nginx = h.dir + '/nginx'
    for d in ('sites-available', 'sites-enabled'):
        os.makedirs(h.nginx + '/' + d)
    if mainsail:
        h.write(h.nginx + '/sites-available/mainsail', SITE)
    h.write(h.conf + '/moonraker.conf', '[server]\nhost: 0.0.0.0\nport: %d\n' % moon.server_port)
    h.write(h.conf + '/printer.cfg', ('[include jks/jks_loader.cfg]\n' if line else '') + '[printer]\nkinematics: corexy\n')
    for name, what in (('sudo', 'case "$1" in tee) cat > "$FAKE/unit";; sh) shift; exec sh "$@";; *) echo "sudo $*" >> "$FAKE/log";; esac'), ('nginx', 'exit 0'), ('ss', 'exit 0')):
        h.write(h.fake + '/bin/' + name, '#!/bin/sh\n' + what + '\n')
        os.chmod(h.fake + '/bin/' + name, 0o755)
    Moon.conf, Moon.breaks, Moon.state, Moon.posts = h.conf, False, 'standby', []
    return h


def run(h, answers, *args):
    """In a real terminal, because that is when it asks. The answers go in one at a time, each at its own question."""
    env = dict(os.environ, HOME=h.dir, FAKE=h.fake, PATH=h.fake + '/bin:' + os.environ['PATH'], PRINTER_DATA=h.data, USER='pi', NGINX_DIR=h.nginx)
    me, it = pty.openpty()
    p = subprocess.Popen(['sh', h.repo + '/install.sh'] + list(args), env=env, stdin=it, stdout=it, stderr=it, cwd=h.dir, close_fds=True)
    os.close(it)
    out, seen, left = b'', 0, list(answers)
    while True:
        try:
            got = os.read(me, 4096)
        except OSError:
            break
        if not got:
            break
        out += got
        tail = out[seen:].rstrip()
        if tail.endswith((b'[Y/n]', b'[y/N]')):
            if not left:
                p.kill()
                break
            os.write(me, (left.pop(0) + '\n').encode())
            seen = len(out)
    os.close(me)
    return p.wait(), out.decode('utf-8', 'replace').replace('\r', ''), left


try:
    h = host()
    was = h.state()
    code, out, left = run(h, ['n'])
    ok('no to JKS Macro: nothing changed', code == 0 and h.state() == was and 'this is what you can install' in out, out)

    code, out, left = run(h, ['', '', ''])
    cfg, user = h.read(h.conf + '/printer.cfg'), h.read(h.conf + '/jks_user/jks_user_config.cfg') or ''
    ok('everything: it all goes on', code == 0 and not left and os.path.exists(h.conf + '/jks/jks_loader.cfg') and os.path.isfile(h.dir + '/jks-deck/index.html')
       and os.path.lexists(h.nginx + '/sites-enabled/jks-deck') and 'ExecStart=' in (h.read(h.fake + '/unit') or ''), out)
    ok('everything: the line is in printer.cfg and the rest of it is as it was', cfg == '[include jks/jks_loader.cfg]\n[printer]\nkinematics: corexy\n', cfg)
    ok('everything: JKS can remember things without anybody editing', '\n[save_variables]\nfilename: %s/jks_user/jks_variables.cfg\n' % h.conf in user.replace('\r', ''), user[:1500])
    ok('everything: Klipper and Moonraker restart', '/printer/restart' in Moon.posts and '/server/restart' in Moon.posts, str(Moon.posts))
    mc = h.read(h.conf + '/moonraker.conf')
    ok('everything: JKS and the Deck both get their Update button', mc.count('[update_manager jks]') == 1 and mc.count('[update_manager jks-deck]') == 1
       and 'path: %s/jks-deck\n' % h.dir in mc, mc)
    ok('everything: says where the Deck is and what is next', ':7140' in out and 'JKS_SETUP' in out, out)

    h.write(h.dir + '/jks-deck/config.json', '{"mine": 1}')
    h.write(h.dir + '/jks-deck/old_file.js', 'old')
    h.write(h.conf + '/jks_user/mine.cfg', 'mine')
    code, out, left = run(h, ['', '', 'n', 'n'])
    ok('again: moonraker.conf stays the same', h.read(h.conf + '/moonraker.conf') == mc)
    ok('again: says what is there, updates the Deck and keeps what is yours', code == 0 and not left and out.count('you have it') == 3 and not os.path.exists(h.dir + '/jks-deck/old_file.js')
       and h.read(h.dir + '/jks-deck/config.json') == '{"mine": 1}' and h.read(h.conf + '/jks_user/mine.cfg') == 'mine' and h.read(h.conf + '/printer.cfg') == cfg
       and not os.path.exists(h.dir + '/jks-deck.old') and not os.path.exists(h.dir + '/jks-deck.new'), out)

    h = host()
    h.write(h.conf + '/moonraker.conf', '[server]\nport: 1\n')
    code, out, left = run(h, ['y', 'n', 'n'])
    ok('only the macros, and Moonraker is off: says why the line is not in', code == 0 and not left and not os.path.exists(h.dir + '/jks-deck') and h.read(h.fake + '/unit') is None
       and '[include' not in h.read(h.conf + '/printer.cfg') and 'Last step, yours' in out and 'Moonraker does not answer' in out, out)

    h = host()
    Moon.breaks = True
    code, out, left = run(h, ['y', 'n', 'n'])
    ok('Klipper does not like it: the old printer.cfg is back', h.read(h.conf + '/printer.cfg') == '[printer]\nkinematics: corexy\n' and 'made-up fault' in out, out)

    h = host()
    Moon.state = 'printing'
    code, out, left = run(h, ['y', 'n', 'n'])
    ok('printing: nothing restarts', not [q for q in Moon.posts if 'restart' in q] and 'is printing' in out and '[include' not in h.read(h.conf + '/printer.cfg'), out)

    h = host(mainsail=False)
    code, out, left = run(h, ['y', 'n'])
    ok('no Mainsail: the Deck is not offered', code == 0 and not left and 'needs Mainsail' in out and not os.path.exists(h.dir + '/jks-deck'), out)

    h = host()
    h.write(h.repo + '/deck/jks-deck.zip', 'half a zip')
    code, out, left = run(h, ['y', 'y', 'n'])
    ok('a broken Deck: said so, the macros are on', code == 1 and 'did not work: JKS Deck' in out and 'jks-deck' not in h.read(h.conf + '/moonraker.conf') and os.path.exists(h.conf + '/jks/jks_loader.cfg') and not os.path.lexists(h.nginx + '/sites-enabled/jks-deck'), out)

    h = host()
    code, out, left = run(h, [], '--all')
    ok('--all asks nothing', code == 0 and os.path.isfile(h.dir + '/jks-deck/index.html') and 'ExecStart=' in (h.read(h.fake + '/unit') or '') and not Moon.posts, out)
    ok('a word it does not know', run(h, [], '--dekc')[0] == 1)

    # no bash and root: a Creality. It has to end up at the guide, and with no Python at the plain installer
    h = host()
    bare = h.dir + '/bare'
    os.makedirs(bare)
    for c in ('sh', 'dirname'):
        os.symlink(shutil.which(c), bare + '/' + c)
    for c, what in (('id', 'echo 0'), ('python3', 'echo "GUIDE $*"')):
        h.write(bare + '/' + c, '#!/bin/sh\n' + what + '\n')
        os.chmod(bare + '/' + c, 0o755)
    s = h.read(h.repo + '/install.sh')
    h.write(h.repo + '/install.sh', s.replace('/run/systemd/system', h.dir + '/none'))
    for args, want in (([], 'ask'), (['--all'], 'deck,engine'), (['--macros'], 'macros'), (['--deck'], 'macros,deck'), (['--deck', '--engine'], 'macros,deck,engine')):
        r = subprocess.run(['sh', h.repo + '/install.sh'] + args, env={'PATH': bare, 'HOME': h.dir}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        ok('Creality, %s: to the guide' % (args or 'no words'), r.returncode == 0 and r.stdout.decode().strip() == 'GUIDE %s/tools/jks_root.py here --parts %s' % (h.repo, want), r.stdout.decode())
finally:
    shutil.rmtree(base, True)
print('%d problem(s). %d checks of the one installer ran.' % (len(BAD), N[0]))
sys.exit(1 if BAD else 0)
