#!/usr/bin/env python3
"""Runs the real Moonraker and JKS Deck the way the root guide puts them on a printer, next to a made-up Klipper.

    python3 tools/check_pad.py [/path/to/python3.8]

Linux or WSL only. The first time it downloads Moonraker and its packages (about 1 MB); without internet it says so."""
import hashlib
import http.client
import http.server
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

if os.name == 'nt':
    print('0 problem(s). The pad check needs Linux or WSL, so it did not run.')
    sys.exit(0)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jks_pad_parts as parts

PY = sys.argv[1] if len(sys.argv) > 1 else sys.executable
BAD, N = [], [0]
T = tempfile.mkdtemp()


def ok(what, cond, more=''):
    N[0] += 1
    if not cond:
        BAD.append(what)
        print('ERROR: %s %s' % (what, more))


class Klipper(threading.Thread):
    """Enough of Klipper's socket for Moonraker to call it ready."""
    def __init__(self, path, data):
        super().__init__(daemon=True)
        self.path, self.data = path, data
        self.s = socket.socket(socket.AF_UNIX)
        self.s.bind(path)
        self.s.listen(5)

    def run(self):
        while True:
            c, _ = self.s.accept()
            threading.Thread(target=self.talk, args=(c,), daemon=True).start()

    def talk(self, c):
        buf = b''
        conf = self.data + '/config/printer.cfg'
        st = {'webhooks': {'state': 'ready', 'state_message': 'Printer is ready'}, 'print_stats': {'state': 'standby', 'filename': ''},
              'virtual_sdcard': {'file_path': None, 'progress': 0, 'is_active': False}, 'display_status': {}, 'pause_resume': {'is_paused': False},
              'gcode_move': {}, 'toolhead': {}, 'configfile': {'config': {'virtual_sdcard': {'path': self.data + '/gcodes'}}, 'settings': {}}}
        while True:
            try:
                got = c.recv(65536)
            except OSError:
                return
            if not got:
                return
            buf += got
            while b'\x03' in buf:
                one, buf = buf.split(b'\x03', 1)
                q = json.loads(one.decode())
                m, a = q['method'], q.get('params') or {}
                r = {}
                if m == 'info':
                    r = {'state': 'ready', 'state_message': 'Printer is ready', 'hostname': 'pad', 'klipper_path': T + '/k', 'python_path': '/p',
                         'process_id': 1, 'user_id': 0, 'group_id': 0, 'log_file': self.data + '/logs/klippy.log', 'config_file': conf, 'software_version': 'v0'}
                elif m == 'list_endpoints':
                    r = {'endpoints': ['info', 'emergency_stop', 'objects/list', 'objects/query', 'objects/subscribe', 'gcode/script', 'gcode/restart',
                                       'gcode/firmware_restart', 'gcode/subscribe_output', 'pause_resume/pause', 'pause_resume/resume', 'pause_resume/cancel']}
                elif m == 'objects/list':
                    r = {'objects': list(st)}
                elif m in ('objects/query', 'objects/subscribe'):
                    r = {'eventtime': time.time(), 'status': {k: st.get(k, {}) for k in a.get('objects', {})}}
                elif m == 'gcode/help':
                    r = {}
                if 'id' in q:
                    c.sendall(json.dumps({'id': q['id'], 'result': r}).encode() + b'\x03')


def spare():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def call(port, path, data=None, kind=None, head=None):
    h = dict(head or {})
    if kind:
        h['Content-Type'] = kind
    try:
        with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:%d%s' % (port, path), data=data, headers=h), timeout=15) as f:
            return f.status, f.read(), f.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers
    except (OSError, http.client.HTTPException) as e:
        return 0, str(e).encode(), {}


def post(port, path, what, head=None):
    code, body, _ = call(port, path, json.dumps(what).encode(), 'application/json', head)
    return code, json.loads(body.decode() or '{}').get('result')


def upload(port, name, data, extra=(), edge='xXx', head=None):
    body = b''.join(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (edge, k, v)).encode() for k, v in extra)
    body += ('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\nContent-Type: application/octet-stream\r\n\r\n' % (edge, name)).encode()
    return call(port, '/server/files/upload', body + data + ('\r\n--%s--\r\n' % edge).encode(), 'multipart/form-data; boundary=' + edge, head)


def forms():
    """The stand-in that reads uploads, fed in pieces of every size."""
    code = '''
import sys, hashlib
sys.path.insert(0, %r)
from streaming_form_data import StreamingFormDataParser, ParseFailedException
from streaming_form_data.targets import FileTarget, ValueTarget, SHA256Target
data = bytes(range(256)) * 3 + b'\\r\\n--xX' + b'\\r\\n--xXy\\r\\n'[:6] + b'\\r\\n\\r\\n--'
body = b'before\\r\\n--xXx\\r\\nContent-Disposition: form-data; name="root"\\r\\n\\r\\ngcodes\\r\\n--xXx\\r\\ncontent-disposition: form-data; name="none"\\r\\n\\r\\n\\r\\n--xXx\\r\\n' \\
    + 'Content-Disposition: form-data; name="file"; filename="a \\\\"b\\\\" \\u00e9.gcode"\\r\\nContent-Type: text/x\\r\\n\\r\\n'.encode() + data + b'\\r\\n--xXx--\\r\\nafter'
for size in list(range(1, 60)) + [len(body)]:
    p = StreamingFormDataParser({'Content-Type': 'multipart/form-data; boundary="xXx"'})
    root, none, f, h = ValueTarget(), ValueTarget(), FileTarget(sys.argv[1]), SHA256Target()
    for n, t in (('root', root), ('none', none), ('file', f), ('file', h)): p.register(n, t)
    for i in range(0, len(body), size): p.data_received(body[i:i + size])
    assert root.value == b'gcodes' and none.value == b'' and open(sys.argv[1], 'rb').read() == data, size
    assert h.value == hashlib.sha256(data).hexdigest() and f.multipart_filename == 'a "b" \\u00e9.gcode', f.multipart_filename
for kind in ('', 'text/plain', 'multipart/form-data'):
    try: StreamingFormDataParser({'content-type': kind}); raise SystemExit('took ' + kind)
    except ParseFailedException: pass
for bad in (b'--xXxZZ', b'--xXx\\r\\n' + b'a' * 20000, b'--xXx\\r\\nX: y\\r\\n\\r\\nhi'):
    p = StreamingFormDataParser({'content-type': 'multipart/form-data; boundary=xXx'})
    try: p.data_received(bad); raise SystemExit('took %%r' %% bad[:20])
    except ParseFailedException: pass
print('fine')
''' % os.path.join(os.path.dirname(HERE), 'engine', 'root', 'stand_ins')
    r = subprocess.run([PY, '-c', code, T + '/form'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    ok('uploads in pieces of every size', r.stdout.strip() == b'fine', r.stdout.decode()[-300:])


def snap(d):
    return sorted(os.path.relpath(os.path.join(p, x), d) for p, ds, fs in os.walk(d) for x in ds + fs)


def page_only(pack, port):
    """Only the Deck, next to a Moonraker that was there already (a Sonic Pad on Creality's firmware)."""
    root = T + '/pad'
    home, conf, svc = root + '/mnt/UDISK/jks-pad', root + '/mnt/UDISK/printer_config', root + '/etc/init.d/S98jks_pad'
    for d in (home, conf, root + '/etc/init.d'):
        os.makedirs(d)
    with open(conf + '/printer.cfg', 'w') as f:
        f.write('[printer]\n')
    small = parts.pack(T + '/deck.zip', moon=False)
    with tarfile.open(fileobj=io.BytesIO(small), mode='r:gz') as t:
        names = t.getnames()
        t.extractall(home)
    ok('only the Deck: Moonraker is not in the bundle', 'jks_pad.py' in names and 'deck/index.html' in names and not any(x.startswith(('moonraker/', 'site/', 'stand_ins/')) for x in names))
    with open(home + '/jks_pad.py') as f:
        text = f.read()
    with open(home + '/jks_pad.py', 'w') as f:
        f.write(text.replace('/var/run/jks_pad.pid', T + '/pid2'))
    deck, env = spare(), dict(os.environ, JKS_SYSROOT=root)

    def pad(what, p=port, kind='initd'):
        r = subprocess.run([PY, home + '/jks_pad.py', what, '--conf', conf, '--service', kind, '--port', str(p), '--deck-port', str(deck), '--wait', '10'],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return r.returncode, r.stdout.decode('utf-8', 'replace')

    before = snap(root)
    code, out = pad('install-page', spare())
    ok('only the Deck: no Moonraker on that port: nothing changed', code == 1 and 'does not answer' in out and snap(root) == before, out)
    code, out = pad('install-page')
    ok('only the Deck: goes on', code == 0 and 'JKS Deck is on port %d' % deck in out and os.path.exists(svc), out)
    ok('only the Deck: the page knows the port', json.loads(call(deck, '/config.json')[1].decode() or '{}').get('port') == port)
    ok('only the Deck: Moonraker lets the page in', call(port, '/server/info', head={'Origin': 'http://127.0.0.1:%d' % deck})[2].get('Access-Control-Allow-Origin') == 'http://127.0.0.1:%d' % deck)
    ok('only the Deck: not a second time', pad('install-page')[0] == 1 and call(deck, '/')[0] == 200)
    code, out = pad('remove')
    time.sleep(1)
    ok('only the Deck: comes off, Moonraker goes on', code == 0 and 'Moonraker was not touched' in out and not os.path.exists(svc) and call(deck, '/')[0] == 0 and call(port, '/server/info')[0] == 200, out)
    # procd: no rc.common here, so a small one starts what the script asks for
    with open(T + '/procd.sh', 'w') as f:
        f.write('procd_open_instance() { :; }\nprocd_close_instance() { :; }\nprocd_set_param() { if [ "$1" = command ]; then shift; "$@" & echo $! > %s; fi; }\n. "$1"\nstart_service\n' % (T + '/pid3'))
    sys.path.insert(0, home)
    import jks_pad
    words = {'what': 'JKS Deck', 'py': PY, 'here': home, 'run': '%s %s/jks_pad.py page --conf %s --port %d --deck-port %d' % (PY, home, conf, port, deck)}
    with open(T + '/procd_script', 'w') as f:
        f.write(jks_pad.PROCD % words)
    subprocess.call(['sh', T + '/procd.sh', T + '/procd_script'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(20):
        if call(deck, '/')[0] == 200:
            break
        time.sleep(0.25)
    ok('only the Deck: the procd script starts it', call(deck, '/')[0] == 200)
    os.kill(int(open(T + '/pid3').read()), signal.SIGTERM)


def deck_zip(version, page):
    z = io.BytesIO()
    with zipfile.ZipFile(z, 'w') as f:
        for name, text in (('index.html', page), ('config.json', '{"port": null, "defaultTheme": "jks"}'), ('assets/a.js', 'let a'), ('.version', version),
                           ('release_info.json', json.dumps({'project_name': 'JaCaL-Klipper-Suite', 'project_owner': 'itsJaCaL', 'version': version, 'asset_name': 'jks-deck.zip'}))):
            i = zipfile.ZipInfo(name)
            i.external_attr = 0o100644 << 16
            f.writestr(i, text)
    return z.getvalue()


class GitHub(http.server.BaseHTTPRequestHandler):
    """A made-up GitHub with one release. Older Moonrakers go by its name, newer ones by its tag."""
    new = deck_zip('v9.0.1', '<title>New Deck</title>')

    def log_message(self, *a):
        pass

    def do_GET(self):
        there = 'http://127.0.0.1:%d/jks-deck.zip' % self.server.server_port
        body = GitHub.new if self.path == '/jks-deck.zip' else json.dumps({'name': 'v9.0.1', 'tag_name': 'v9.0.1', 'prerelease': False, 'assets': [
            {'name': 'jks-deck.zip', 'browser_download_url': there, 'content_type': 'application/zip', 'size': len(GitHub.new)}]}).encode()
        ok_ = self.path in ('/jks-deck.zip', '/repos/itsJaCaL/JaCaL-Klipper-Suite/releases/latest')
        self.send_response(200 if ok_ else 404)
        self.send_header('Content-Type', 'application/zip' if self.path.endswith('.zip') else 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def update_button(port, deck, home, conf):
    """The Deck's own Update button, pressed in a real Moonraker."""
    r = subprocess.run([PY, HERE + '/jks_update_entry.py', conf, '--deck', home + '/deck'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    ok('the Update line goes in', r.returncode == 0 and b'its own Update button' in r.stdout, r.stdout.decode())
    with open(home + '/deck/config.json', 'w') as f:
        f.write('{"port": null, "mine": 1}')
    post(port, '/server/restart', {})
    time.sleep(3)
    status = {}
    for _ in range(40):
        try:
            status = json.loads(call(port, '/machine/update/status')[1].decode())['result']['version_info'].get('jks-deck') or {}
        except (ValueError, KeyError):
            pass
        if status:
            break
        time.sleep(1)
    info = json.loads(call(port, '/server/info')[1].decode())['result']
    ok('Moonraker takes the Update line', bool(status) and not info['failed_components'] and not info['warnings'], str(info)[:1500])
    code, got = post(port, '/machine/update/refresh', {'name': 'jks-deck'})
    was = ((got or {}).get('version_info') or {}).get('jks-deck') or {}
    ok('it sees the new release', was.get('version') == 'v0.0.1' and was.get('remote_version') == 'v9.0.1' and was.get('is_valid') and not was.get('warnings') and not was.get('anomalies'), str(was))
    code, _ = post(port, '/machine/update/client', {'name': 'jks-deck'})
    now = json.loads(call(port, '/machine/update/status')[1].decode())['result']['version_info']['jks-deck']
    ok('Update: the new Deck is on, while its page stayed up', code == 200 and call(deck, '/')[1] == b'<title>New Deck</title>' and now['version'] == 'v9.0.1' and now['is_valid'], '%s %s' % (code, now))
    ok('Update: config.json is still yours', json.loads(call(deck, '/config.json')[1].decode()).get('mine') == 1)


def main():
    forms()
    with open(T + '/deck.zip', 'wb') as f:
        f.write(deck_zip('v0.0.1', '<title>JKS Deck</title>'))
    try:
        pack = parts.pack(T + '/deck.zip')
    except parts.Stop as e:
        print('The rest did not run: %s' % e)
        return
    sysroot, data = T + '/sys', T + '/sys/usr/data/printer_data'
    for d in ('/config', '/gcodes', '/logs'):
        os.makedirs(data + d)
    os.makedirs(sysroot + '/etc/init.d')
    for d in ('/k/docs', '/k/config'):
        os.makedirs(T + d)
    with open(data + '/config/printer.cfg', 'w') as f:
        f.write('[printer]\n')
    home = T + '/sys/usr/data/jks-pad'
    os.makedirs(home)
    with tarfile.open(fileobj=io.BytesIO(pack), mode='r:gz') as t:
        ok('no odd paths in the bundle', all(parts.safe(m.name) and m.isfile() for m in t))
        t.extractall(home)
    hub = http.server.ThreadingHTTPServer(('127.0.0.1', 0), GitHub)
    threading.Thread(target=hub.serve_forever, daemon=True).start()
    asks = home + '/moonraker/moonraker/components/http_client.py'
    with open(asks) as f:
        text = f.read()
    ok('Moonraker asks GitHub where we think', text.count('"https://api.github.com/"') == 1)
    with open(asks, 'w') as f:
        f.write(text.replace('"https://api.github.com/"', '"http://127.0.0.1:%d/"' % hub.server_port))
    port, deck, uds = spare(), spare(), T + '/uds'
    Klipper(uds, data).start()
    env = dict(os.environ, JKS_SYSROOT=sysroot)
    env.pop('PYTHONPATH', None)
    svc = sysroot + '/etc/init.d/S98jks_pad'

    def pad(what, *more, **k):
        r = subprocess.run([PY, home + '/jks_pad.py', what, '--conf', data + '/config', '--service', 'initd', '--port', str(port),
                            '--deck-port', str(deck), '--uds', k.get('uds', uds)] + list(more), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return r.returncode, r.stdout.decode('utf-8', 'replace')

    # /var/run needs root, so the test keeps the number of the process somewhere else
    with open(home + '/jks_pad.py') as f:
        text = f.read()
    with open(home + '/jks_pad.py', 'w') as f:
        f.write(text.replace('/var/run/jks_pad.pid', T + '/pid'))

    before = snap(sysroot + '/usr/data/printer_data')
    code, out = pad('install', '--wait', '12', uds=T + '/nothing')
    ok('wrong socket: says so and takes it all out', code == 1 and 'no answer from Klipper' in out and snap(data) == before and not os.path.exists(svc), out + str(snap(data)))
    ok('wrong socket: nothing keeps running', call(port, '/server/info')[0] == 0 and call(deck, '/')[0] == 0)
    with socket.socket() as busy:
        busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        busy.bind(('0.0.0.0', deck))
        busy.listen(1)
        code, out = pad('install')
    ok('port taken: nothing changed', code == 1 and 'uses port' in out and snap(data) == before)
    code, out = pad('install')
    ok('installs', code == 0 and 'talks to Klipper' in out and 'JKS Deck is on port' in out, out)
    if code:
        return
    try:
        for _ in range(20):
            info = json.loads(call(port, '/server/info')[1].decode())['result']
            if info['klippy_state'] == 'ready':
                break
            time.sleep(0.5)
        ok('every part of Moonraker loaded', info['klippy_state'] == 'ready' and not info['failed_components'] and not info['warnings'], str(info)[600:1800])
        code, body, head = call(deck, '/config.json')
        ok('the Deck knows the port', code == 200 and json.loads(body.decode()) == {'port': port, 'defaultTheme': 'jks'})
        ok('the page and its own addresses', call(deck, '/')[1] == call(deck, '/slice?a=1')[1] == b'<title>JKS Deck</title>')
        code, body, head = call(deck, '/assets/a.js')
        ok('scripts are scripts', head['Content-Type'] == 'text/javascript' and 'immutable' in head['Cache-Control'])
        for p in ('/../jks_pad.py', '/%2e%2e/jks_pad.py', '/..%2fjks_pad.py', '/a%00.js', '/none.js'):
            ok('the Deck gives nothing else: ' + p, call(deck, p)[0] == 404)
        ok('no way out of its folder', all(call(deck, p)[1] == b'<title>JKS Deck</title>' for p in ('//etc/passwd', '/%2fetc/passwd')))
        ok('the Deck may talk to Moonraker', call(port, '/server/info', head={'Origin': 'http://127.0.0.1:%d' % deck})[2].get('Access-Control-Allow-Origin') == 'http://127.0.0.1:%d' % deck)
        ok('a strange site may not', not call(port, '/server/info', head={'Origin': 'http://evil.example'})[2].get('Access-Control-Allow-Origin'))
        big = os.urandom(5 << 20) + b'\r\n--xX'
        sha = hashlib.sha256(big).hexdigest()
        code, body, _ = upload(port, 'big one.gcode', big, (('root', 'gcodes'), ('checksum', sha)))
        there = data + '/gcodes/big one.gcode'
        ok('a 5 MB upload arrives whole', code == 201 and os.path.exists(there) and open(there, 'rb').read() == big, body.decode()[:300])
        code, body, _ = upload(port, 'bad.gcode', big, (('checksum', '0' * 64),))
        ok('a wrong checksum is refused', code >= 400 and not os.path.exists(data + '/gcodes/bad.gcode'), str(code))
        gcode = b'; generated by OrcaSlicer 2.3.0 on 2026-01-01\n; estimated printing time (normal mode) = 5m 3s\nG28\nG1 X1 E1\n; layer_height = 0.2\n; CONFIG_BLOCK_START\n; nozzle_diameter = 0.4\n; CONFIG_BLOCK_END\n'
        upload(port, 'a.gcode', gcode)
        code, body, _ = call(port, '/server/files/metadata?filename=a.gcode')
        ok('print times are read from a file', code == 200 and json.loads(body.decode())['result'].get('estimated_time') == 303, body.decode()[:300])
        code, got = post(port, '/access/user', {'username': 'me', 'password': 'only-for-this-test'})
        ok('making a login works', code == 200 and got and got['token'].count('.') == 2, str(got))
        code, body, _ = call(port, '/access/user', head={'Authorization': 'Bearer ' + got['token']})
        ok('the login is accepted', code == 200 and json.loads(body.decode())['result']['username'] == 'me', body.decode()[:200])
        fake = got['token'][:-6] + ('AAAAAA' if got['token'][-6:] != 'AAAAAA' else 'BBBBBB')
        ok('a changed login is not', call(port, '/access/user', head={'Authorization': 'Bearer ' + fake})[0] == 401)
        # Moonraker dies: it comes back by itself
        me = open(T + '/pid').read().strip()
        kid = int(subprocess.check_output(['pgrep', '-P', me]).split()[0])
        os.kill(kid, signal.SIGKILL)
        time.sleep(1)
        end = time.time() + 40
        while time.time() < end and not json.loads(call(port, '/server/info')[1].decode() if call(port, '/server/info')[0] == 200 else '{}').get('result', {}).get('klippy_connected'):
            time.sleep(1)
        ok('it comes back after a crash', call(port, '/server/info')[0] == 200)
        code, out = pad('install')
        ok('no second one', code == 1 and 'already' in out and call(port, '/server/info')[0] == 200, out)
        page_only(pack, port)
        update_button(port, deck, home, data + '/config/moonraker.conf')
    finally:
        code, out = pad('remove')
    time.sleep(4)
    ok('takes it out, keeps the settings and history', code == 0 and not os.path.exists(svc) and os.path.exists(data + '/config/moonraker.conf')
       and os.path.isdir(data + '/database') and call(port, '/server/info')[0] == 0 and call(deck, '/')[0] == 0, out)
    ok('nothing to take out twice', pad('remove')[0] == 1)


try:
    main()
finally:
    shutil.rmtree(T, True)
print('%d problem(s). %d checks of Moonraker and the Deck for a pad, with Python %s.' % (len(BAD), N[0], subprocess.check_output([PY, '-c', 'import sys; print(sys.version.split()[0])']).decode().strip()))
sys.exit(1 if BAD else 0)
