#!/usr/bin/env python3
"""Tests jks_mainsail.py against a small stand-in for Moonraker (its file and database API)."""
import copy
import json
import os
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jks_mainsail as jm

BAD, N = [], [0]
FILES, DB, OBJS, FAIL = {}, {}, [], {'after': None}


def ok(what, cond):
    N[0] += 1
    if not cond:
        BAD.append(what)
        print('ERROR: ' + what)


def walk(key, make=False):
    d, parts = DB, key.split('.')
    for k in parts[:-1]:
        if k not in d:
            if not make:
                return None, parts[-1]
            d[k] = {}
        d = d[k]
    return d, parts[-1]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else json.dumps({'result': body}).encode())

    def handle_it(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(n)
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        path, m = urllib.parse.unquote(u.path), self.command
        if m != 'GET' and FAIL['after'] is not None:
            FAIL['after'] -= 1
            if FAIL['after'] < 0:
                return self.send(500, 'broken')
        if path == '/printer/objects/list':
            return self.send(200, {'objects': OBJS})
        if path == '/server/database/item':
            if m == 'POST':
                j = json.loads(body)
                d, k = walk(j['key'], True)
                d[k] = j['value']
                return self.send(200, j)
            d, k = walk(q['key'])
            if d is None or k not in d:
                return self.send(404, 'no key')
            v = d[k]
            if m == 'DELETE':
                del d[k]
            return self.send(200, {'value': v})
        if path == '/server/files/upload':
            b = re.search('boundary=(.+)', self.headers['Content-Type']).group(1).encode()
            f = {}
            for part in body.split(b'--' + b)[1:-1]:
                head, data = part[2:].split(b'\r\n\r\n', 1)
                name = re.search(rb'name="(\w+)"', head).group(1).decode()
                fn = re.search(rb'filename="([^"]+)"', head)
                f[name] = (fn.group(1).decode() if fn else None, data[:-2])
            FILES['%s/%s/%s' % (f['root'][1].decode(), f['path'][1].decode(), f['file'][0])] = f['file'][1]
            return self.send(201, {})
        if path.startswith('/server/files/'):
            k = path[len('/server/files/'):]
            if k not in FILES:
                return self.send(404, 'no file')
            if m == 'DELETE':
                del FILES[k]
                return self.send(200, {})
            return self.send(200, FILES[k])
        self.send(404, 'no route')
    do_GET = do_POST = do_DELETE = handle_it


srv = HTTPServer(('127.0.0.1', 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
JKS = ['gcode_macro ' + m for m in ('JKS', 'JKS_CALIBRATE', 'JKS_LOAD', 'JKS_UNLOAD', 'JKS_PAUSE', 'JKS_RESUME', 'JKS_SPEED',
                                    'JKS_CANCEL_PRINT', 'JKS_HELP', 'JKS_BUG_REPORT', '_JKS_HW')]


def run(*a):
    return jm.main(['--host', '127.0.0.1', '--port', str(srv.server_port)] + list(a))


def start(files, db, objs):
    FILES.clear(); FILES.update(files)
    DB.clear(); DB.update(copy.deepcopy(db))
    OBJS[:] = objs
    FAIL['after'] = None
    return dict(FILES), copy.deepcopy(DB)


def groups():
    return {g['name']: g for g in DB['macros']['macrogroups'].values()}


# someone with nothing saved, in simple mode
f0, d0 = start({}, {}, JKS + ['extruder', 'gcode_macro Clean_Nozzle', 'gcode_macro HIDE_ME'])
DB['macros'] = {'hiddenMacros': ['hide_me']}
d0 = copy.deepcopy(DB)
run('--dry-run')
ok('dry run changes nothing', FILES == f0 and DB == d0)
ok('installs', run() == 0)
ok('all theme files are there', all('config/.theme/' + n in FILES for n in jm.FILES))
ok('expert mode', DB['macros']['mode'] == 'expert')
ok('own macros keep a group, hidden and internal ones stay out',
   [m['name'] for m in groups()['Macros']['macros']] == ['Clean_Nozzle'])
g = groups()['JKS']
ok('a macro this printer lacks gets no button', 'JKS_DRY' not in [m['name'] for m in g['macros']])
ok('positions count up', [m['pos'] for m in g['macros']] == list(range(1, len(g['macros']) + 1)))
ok('cancel only shows in a print', all(m['showInStandby'] is False for m in groups()['JKS print']['macros']))
ok('print group hidden when idle', not groups()['JKS print']['showInStandby'] and groups()['JKS print']['showInPrinting'])
snap = copy.deepcopy((FILES, DB))
run()
ok('a second run changes nothing', (FILES, DB) == snap)
OBJS.append('gcode_macro JKS_DRY')
run()
ok('a later run adds new buttons to the same group', len(DB['macros']['macrogroups']) == 3
   and 'JKS_DRY' in [m['name'] for m in groups()['JKS']['macros']])
ok('undo works', run('--undo') == 0)
ok('undo leaves no files', FILES == {})
DB['macros'].pop('macrogroups', None)
ok('undo leaves the settings as they were', {k: v for k, v in DB.items() if v} == d0)

# someone with their own theme, colours and groups in expert mode
own = {'id1': {'name': 'Mine', 'color': 'success', 'macros': []}}
f0, d0 = start({'config/.theme/custom.css': b'body{}', 'config/.theme/navi.json': b'[]', 'config/printer.cfg': b'x'},
               {'uiSettings': {'primary': '#00ff00', 'theme': 'mainsail'}, 'macros': {'mode': 'expert', 'macrogroups': own}}, JKS)
run()
ok('own css kept aside', FILES['config/.theme/custom.css.before-jks'] == b'body{}')
ok('own group untouched, no catch-all group', DB['macros']['macrogroups']['id1'] == own['id1'] and 'Macros' not in groups())
run()
ok('a second run does not back up our css over theirs', FILES['config/.theme/custom.css.before-jks'] == b'body{}')
run('--undo')
DB['uiSettings'] = {k: v for k, v in DB['uiSettings'].items()}
ok('everything of theirs is back', FILES == f0 and DB == d0)
ok('nothing left to undo', run('--undo') == 0 and FILES == f0)

# the connection drops at every possible point: undo must still put it all back
for n in range(0, 25):
    f0, d0 = start({'config/.theme/custom.css': b'body{}'}, {'uiSettings': {'primary': '#00ff00'},
                   'macros': {'mode': 'expert', 'macrogroups': own}}, JKS)
    FAIL['after'] = n
    r = run()
    FAIL['after'] = None
    run('--undo')
    left = {k: v for k, v in FILES.items() if not k.endswith('.before-jks')}
    ok('undo after a failure at write %d' % n, left == f0 and DB == d0)
    if r == 0:
        break
else:
    ok('the install never finished', False)

# the JKS page in the side menu
class Page(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"jks_page": 1, "printers": ["chris"]}' if self.path == '/printers.json' else b'?')


pg = HTTPServer(('127.0.0.1', 0), Page)
threading.Thread(target=pg.serve_forever, daemon=True).start()
URL = 'http://127.0.0.1:%d/chris' % pg.server_port
NV = 'config/.theme/navi.json'
PG = ('--only', 'page', '--page-url', URL)
f0, d0 = start({}, {}, JKS)
run(*PG, '--dry-run')
ok('page: dry run changes nothing', FILES == {})
ok('page: installs', run(*PG) == 0)
navi = json.loads(FILES[NV])
ok('page: one entry Mainsail can embed', len(navi) == 1 and navi[0]['title'] == 'JKS' and navi[0]['target'] == 'embed'
   and navi[0]['href'] == URL and navi[0]['icon'].startswith('M'))
snap = dict(FILES)
run(*PG)
ok('page: a second run changes nothing', FILES == snap)
run('--only', 'page', '--page-url', URL + '2')
ok('page: a new address replaces ours', [i['href'] for i in json.loads(FILES[NV])] == [URL + '2'])
run('--undo')
ok('page: undo removes the file we made', FILES == {})
theirs = b'[ {"title":"Spoolman\xc3\xa9","href":"http://x"} ]'
f0, d0 = start({NV: theirs}, {}, JKS)
run(*PG)
ok('page: their entries stay', [i['title'] for i in json.loads(FILES[NV])] == ['Spoolman\u00e9', 'JKS'])
run('--undo')
ok('page: their file is back byte for byte', FILES == {NV: theirs})
run(*PG)
FILES[NV] = json.dumps(json.loads(FILES[NV]) + [{'title': 'New', 'href': 'http://y'}]).encode()
run('--undo')
ok('page: undo keeps what they added since', [i['title'] for i in json.loads(FILES[NV])] == ['Spoolman\u00e9', 'New'])
f0, d0 = start({NV: b'{oops'}, {}, JKS)
ok('page: a broken navi.json is left alone', run(*PG) == 1 and FILES == f0)
f0, d0 = start({}, {}, JKS)
ok('page: no Engine there, no entry', run('--only', 'page', '--page-url', 'http://127.0.0.1:%d/' % srv.server_port) == 1 and FILES == {})
for n in range(0, 4):
    f0, d0 = start({NV: theirs}, {}, JKS)
    FAIL['after'] = n
    run(*PG)
    FAIL['after'] = None
    run('--undo')
    ok('page: undo after a failure at write %d' % n, FILES == f0)
run('--page-url', URL)
ok('everything at once: look, buttons and page', NV in FILES and 'config/.theme/custom.css' in FILES and 'JKS' in groups())
run('--undo')
ok('everything at once: undone', FILES == f0)
ok('localhost becomes an address', jm.my_address('printer.lan') == 'printer.lan' and jm.my_address('localhost') != '')
pg.shutdown()
pg.server_close()

# their own colours
start({}, {'uiSettings': {'primary': '#2196f3'}}, JKS)
run('--only', 'buttons')
run('--color', '00AAFF', '--accent', 'fb0', '--background', '#101418')
css = FILES['config/.theme/custom.css'].decode()
ok('colours: in the css', '#00aaff' in css and '#ffbb00' in css and '#101418' in css and '#1b1f23' in css and 'ff2e93' not in css and '3dff7a' not in css)
ok('colours: in the app', DB['uiSettings']['primary'] == '#00aaff')
run()
ok('colours: an update keeps them', FILES['config/.theme/custom.css'].decode() == css and DB['uiSettings']['primary'] == '#00aaff')
DB['uiSettings']['primary'] = '#aa00ff'
run()
ok('colours: one picked in the app since is kept', DB['uiSettings']['primary'] == '#aa00ff' and '#aa00ff' in FILES['config/.theme/custom.css'].decode() and '#ffbb00' in FILES['config/.theme/custom.css'].decode())
run('--color', 'default', '--accent', 'default', '--background', 'default')
with open(os.path.join(jm.THEME, 'custom.css'), 'rb') as f:
    ok('colours: back to the JKS ones', FILES['config/.theme/custom.css'] == f.read())
run('--undo')
ok('colours: undone', not FILES and DB['uiSettings'].get('primary') == '#2196f3')
for bad in (('--color', 'pinkish'), ('--background', 'ffffff'), ('--color', '12345')):
    try:
        run(*bad)
        ok('colours: %s refused' % bad[1], False)
    except SystemExit:
        ok('colours: %s refused' % bad[1], not FILES)

start({}, {}, ['extruder'])
ok('no JKS on the printer: no buttons, says so', run('--only', 'buttons') == 1 and 'macros' not in DB)
ok('theme alone leaves the macros alone', run('--only', 'theme') == 0 and 'macros' not in DB)
srv.shutdown()
srv.server_close()
ok('no Moonraker: a plain message', run() == 1)
print('%d problem(s). %d Mainsail checks ran.' % (len(BAD), N[0]))
sys.exit(1 if BAD else 0)
