#!/usr/bin/env python3
"""Tests jks_fluidd.py against a small stand-in for Moonraker (its file, database and webcam API)."""
import copy
import json
import os
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jks_fluidd as jf
import jks_mainsail as jm

BAD, N = [], [0]
FILES, DB, OBJS, CAMS, FAIL = {}, {}, [], [], {'after': None}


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
        if path == '/server/webcams/list':
            return self.send(200, {'webcams': CAMS})
        if path == '/server/webcams/item':
            cam = json.loads(body) if m == 'POST' else q
            CAMS[:] = [c for c in CAMS if c['uid'] != cam.get('uid')]
            if m == 'POST':
                CAMS.append(dict({'uid': 'u%d' % len(CAMS)}, **cam))
                return self.send(200, {'webcam': CAMS[-1]})
            return self.send(200, {})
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
    return jf.main(['--host', '127.0.0.1', '--port', str(srv.server_port)] + list(a))


def start(files, db, objs=JKS, cams=()):
    FILES.clear(); FILES.update(files)
    DB.clear(); DB.update(copy.deepcopy(db))
    OBJS[:] = objs
    CAMS[:] = copy.deepcopy(list(cams))
    FAIL['after'] = None
    return dict(FILES), copy.deepcopy(DB)


def same_db(a, b):
    """Empty groups left behind by a removed key mean nothing."""
    return {k: v for k, v in a.items() if v} == {k: v for k, v in b.items() if v}


CSS = 'config/.fluidd-theme/custom.css'
# someone with nothing saved
f0, d0 = start({}, {})
run('--dry-run')
ok('dry run changes nothing', FILES == f0 and DB == d0)
ok('installs', run() == 0)
ok('css is there', FILES[CSS].startswith(b'/* JKS look'))
ok('pink and dark, with a logo Fluidd has', DB['uiSettings']['theme'] == {
    'color': jm.PINK, 'isDark': True, 'logo': {'src': 'logo_fluidd.svg'}, 'backgroundLogo': True})
cat = DB['macros']['categories']
st = {s['name']: s for s in DB['macros']['stored']}
ok('one category', len(cat) == 1 and cat[0]['name'] == 'JKS')
ok('buttons are in it', all(s['categoryId'] == cat[0]['id'] and s['visible'] for s in st.values()))
ok('no button for a macro this printer lacks', 'JKS_DRY' not in st and 'JKS_HELP' in st)
ok('calibrate is off while printing, pause is not', st['JKS_CALIBRATE']['disabledWhilePrinting'] and not st['JKS_PAUSE']['disabledWhilePrinting'])
snap = copy.deepcopy((FILES, DB))
run()
ok('a second run changes nothing', (FILES, DB) == snap)
OBJS.append('gcode_macro JKS_DRY')
run()
ok('a later run adds to the same category', len(DB['macros']['categories']) == 1 and 'JKS_DRY' in [s['name'] for s in DB['macros']['stored']])
ok('undo works', run('--undo') == 0)
ok('undo leaves nothing', FILES == {} and same_db(DB, d0))
ok('nothing left to undo', run('--undo') == 0)

# someone with their own look, categories and macro settings
OWN = {'uiSettings': {'theme': {'color': '#00ff00', 'isDark': False, 'logo': {'src': 'logo_voron.svg'}, 'backgroundLogo': False},
                      'general': {'locale': 'de'}},
       'macros': {'categories': [{'id': 'a', 'name': 'Mine'}], 'expanded': [0],
                  'stored': [{'name': 'jks_load', 'alias': 'Load it', 'visible': False, 'categoryId': 'a', 'color': '#123456', 'order': 3},
                             {'name': 'clean', 'categoryId': 'a', 'visible': True}]}}
f0, d0 = start({CSS: b'body{}'}, OWN)
run()
st = {s['name'].lower(): s for s in DB['macros']['stored']}
ok('own logo stays', DB['uiSettings']['theme']['logo'] == {'src': 'logo_voron.svg'} and DB['uiSettings']['general'] == {'locale': 'de'})
ok('own alias stays, no double entry', st['jks_load']['alias'] == 'Load it' and len(st) == len(DB['macros']['stored']))
ok('own macro and category untouched', st['clean'] == OWN['macros']['stored'][1] and DB['macros']['categories'][0] == OWN['macros']['categories'][0])
run()
ok('own css kept aside, once', FILES[CSS + '.before-jks'] == b'body{}')
run('--undo')
ok('everything of theirs is back', FILES == f0 and DB == d0)

# changed after the install: undo keeps it
start({}, OWN)
run()
DB['uiSettings']['theme']['color'] = '#0000ff'
mine = DB['macros']['categories'][1]['id']
DB['macros']['stored'].append({'name': 'other', 'categoryId': mine, 'visible': True})
next(s for s in DB['macros']['stored'] if s['name'] == 'JKS_HELP')['categoryId'] = 'a'
run('--undo')
st = {s['name']: s for s in DB['macros']['stored']}
ok('a colour picked since stays', DB['uiSettings']['theme']['color'] == '#0000ff')
ok('a macro they put in our category is kept, without it', st['other'] == {'name': 'other', 'visible': True})
ok('a macro of ours they moved stays where they put it', st['JKS_HELP']['categoryId'] == 'a')

# the connection drops at every possible point: undo must still put it all back
for n in range(0, 25):
    f0, d0 = start({CSS: b'body{}'}, OWN)
    FAIL['after'] = n
    r = run()
    FAIL['after'] = None
    run('--undo')
    ok('undo after a failure at write %d' % n, {k: v for k, v in FILES.items() if not k.endswith('.before-jks')} == f0 and DB == d0)
    if r == 0:
        break
else:
    ok('the install never finished', False)


# the JKS page as a camera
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
PG = ('--only', 'page', '--page-url', URL)
NOZZLE = {'uid': 'n', 'name': 'Nozzle', 'stream_url': '/webcam'}
start({}, {}, cams=[NOZZLE])
run('--page-url', URL)
ok('page: not in the normal install', CAMS == [NOZZLE])
run('--undo')
run(*PG, '--dry-run')
ok('page: dry run changes nothing', CAMS == [NOZZLE] and FILES == {})
ok('page: installs', run(*PG) == 0 and CAMS[1]['service'] == 'iframe' and CAMS[1]['stream_url'] == URL)
run(*PG)
ok('page: once', len(CAMS) == 2)
run('--only', 'page', '--page-url', URL + '2')
ok('page: a new address replaces ours', [c['stream_url'] for c in CAMS] == ['/webcam', URL + '2'])
run('--undo')
ok('page: undo takes only ours', CAMS == [NOZZLE] and FILES == {})
for n in range(0, 4):
    start({}, {}, cams=[NOZZLE])
    FAIL['after'] = n
    run(*PG)
    FAIL['after'] = None
    run('--undo')
    ok('page: undo after a failure at write %d' % n, CAMS == [NOZZLE] and FILES == {})
start({}, {}, cams=[dict(NOZZLE, name='JKS')])
ok('page: their own camera called JKS is left alone', run(*PG) == 1 and len(CAMS) == 1 and CAMS[0]['uid'] == 'n')
ok('page: no Engine there, nothing added', run('--only', 'page', '--page-url', 'http://127.0.0.1:%d/' % srv.server_port) == 1 and len(CAMS) == 1)
pg.shutdown()
pg.server_close()

# their own colours
start({}, {'uiSettings': {'theme': {'color': '#2196f3', 'isDark': False}}})
run('--only', 'buttons')
run('--only', 'theme')
ok('colours: buttons first, then the look: JKS pink', DB['uiSettings']['theme']['color'] == jm.PINK)
run('--color', '00AAFF', '--accent', 'fb0', '--background', '#101418')
css = FILES[CSS].decode()
ok('colours: in the css', '#00aaff' in css and '#ffbb00' in css and '#101418' in css and '#1b1f23' in css and 'ff2e93' not in css and '3dff7a' not in css)
ok('colours: in the app', DB['uiSettings']['theme']['color'] == '#00aaff')
run()
ok('colours: an update keeps them', FILES[CSS].decode() == css and DB['uiSettings']['theme']['color'] == '#00aaff')
DB['uiSettings']['theme']['color'] = '#aa00ff'
run()
ok('colours: one picked in the app since is kept', DB['uiSettings']['theme']['color'] == '#aa00ff' and '#aa00ff' in FILES[CSS].decode() and '#ffbb00' in FILES[CSS].decode())
run('--color', 'default', '--accent', 'default', '--background', 'default')
with open(jf.CSS, 'rb') as f:
    ok('colours: back to the JKS ones', FILES[CSS] == f.read())
run('--undo')
ok('colours: undone', not FILES and DB['uiSettings']['theme'] == {'color': '#2196f3', 'isDark': False})
for bad in (('--color', 'pinkish'), ('--background', 'ffffff'), ('--color', '12345')):
    try:
        run(*bad)
        ok('colours: %s refused' % bad[1], False)
    except SystemExit:
        ok('colours: %s refused' % bad[1], not FILES)

start({}, {}, ['extruder'])
ok('no JKS on the printer: no buttons, says so', run('--only', 'buttons') == 1 and 'macros' not in DB)
ok('look alone leaves the macros alone', run('--only', 'theme') == 0 and 'macros' not in DB)
srv.shutdown()
srv.server_close()
ok('no Moonraker: a plain message', run() == 1)
print('%d problem(s). %d Fluidd checks ran.' % (len(BAD), N[0]))
sys.exit(1 if BAD else 0)
