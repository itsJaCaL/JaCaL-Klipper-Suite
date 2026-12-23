#!/usr/bin/env python3
"""JKS look and buttons for Mainsail. A skin on the real Mainsail, not a fork: Mainsail keeps
updating as normal, and --undo puts everything back.

    python3 tools/jks_mainsail.py --host 192.168.1.50            look and buttons
    python3 tools/jks_mainsail.py --host ... --only theme        just the look
    python3 tools/jks_mainsail.py --host ... --only buttons      just the buttons
    python3 tools/jks_mainsail.py --host ... --only page         just the JKS page in the side menu
    python3 tools/jks_mainsail.py --host ... --color 00aaff --accent ffb000 --background 101418
    python3 tools/jks_mainsail.py --host ... --dry-run           say what would change
    python3 tools/jks_mainsail.py --host ... --undo              put it back

Run it on the printer (leave --host out) or on any PC that can open Mainsail. Only talks to
Moonraker (--port, 7125), needs --api-key only if your Moonraker asks for one. Klipper does
not restart. Reload the Mainsail page afterwards.

Theme: files in config/.theme (your own files of the same name are kept and put back by --undo).
Buttons: two macro groups, "JKS" and "JKS print", saved in Mainsail's settings. Mainsail shows
macro groups only in its expert macro mode. If you are in simple mode, that is switched on and
your visible macros go in a group called "Macros", so none of them disappear.
Page: results per material, their history and the next step. JKS Engine serves it (page_port in
jks_engine.cfg) and Mainsail shows it from an entry in config/.theme/navi.json. Yours are kept.
If Engine runs on another computer, say where: --page-url http://192.168.1.60:7130/chris
"""
import argparse
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
THEME = os.path.join(os.path.dirname(HERE), 'mainsail', 'theme')
FILES = ('custom.css', 'sidebar-logo.svg', 'favicon-16x16.png', 'favicon-32x32.png')
UNDO = 'jks-undo.json'
PINK = '#ff2e93'
COLOURS = {'color': PINK, 'accent': '#3dff7a', 'background': '#0b0b0d'}


def lighter(colour, by):
    """The same colour, this much closer to white (0..255 a channel)."""
    return '#' + ''.join('%02x' % min(255, int(colour[i:i + 2], 16) + by) for i in (1, 3, 5))


def light(colour):
    return sum(int(colour[i:i + 2], 16) * k for i, k in ((1, 0.2126), (3, 0.7152), (5, 0.0722))) / 255


def pick_colours(asked, undo, now):
    """The colours to use: asked for now, else what is there from last time, else the JKS ones.
    now: the main colour the app has, which may be one picked in its own settings since."""
    was = undo.get('colours')
    out = dict(COLOURS, **(was or {}))
    if was and re.match(r'#[0-9a-fA-F]{6}$', str(now or '')):
        out['color'] = now.lower()
    for k, v in asked.items():
        if v:
            out[k] = COLOURS[k] if v == 'default' else v
    return out


def paint(data, c):
    """One of our theme files in these colours."""
    for old, new in ((PINK, c['color']), (COLOURS['accent'], c['accent']), (COLOURS['background'], c['background']),
                     ('#161618', lighter(c['background'], 11)), ('#1d1d1f', lighter(c['background'], 18))):
        if c != COLOURS:
            data = data.replace(old.encode(), new.encode())
    return data


def colour_arg(text):
    v = text.strip().lower().lstrip('#')
    if v == 'default':
        return v
    if re.match(r'[0-9a-f]{3}$', v):
        v = ''.join(q * 2 for q in v)
    if not re.match(r'[0-9a-f]{6}$', v):
        raise argparse.ArgumentTypeError('%s is not a colour. Use six hex digits like 00aaff, or default' % text)
    return '#' + v


def background_arg(text):
    v = colour_arg(text)
    if v != 'default' and light(v) > 0.2:
        raise argparse.ArgumentTypeError('%s is too light: the text is white. Pick a darker one' % text)
    return v


def add_colour_args(ap):
    ap.add_argument('--color', '--colour', type=colour_arg, help='main colour, like 00aaff (default: JKS pink)')
    ap.add_argument('--accent', type=colour_arg, help='second colour, for the active page (default: green)')
    ap.add_argument('--background', type=background_arg, help='a dark colour (default: near black)')
NAVI = 'navi.json'
ICON = ('M19,3H14.82C14.4,1.84 13.3,1 12,1C10.7,1 9.6,1.84 9.18,3H5A2,2 0 0,0 3,5V19A2,2 0 0,0 5,21H19A2,2 0 0,0 21,19V5A2,2 0 0,0 '
        '19,3M12,3A1,1 0 0,1 13,4A1,1 0 0,1 12,5A1,1 0 0,1 11,4A1,1 0 0,1 12,3M7,7H17V5H19V19H5V5H7V7M7.5,13.5L9,12L11,14L15.5,9.5'
        'L17,11L11,17L7.5,13.5Z')     # Material Design Icons, clipboard-check-outline (Apache 2.0)
# (macro, colour, standby, printing, paused)
IDLE = [('JKS', 'primary', 1, 0, 0), ('JKS_CALIBRATE', 'primary', 1, 0, 0), ('JKS_LOAD', 'group', 1, 0, 1),
        ('JKS_UNLOAD', 'group', 1, 0, 1), ('JKS_COLD_PULL', 'group', 1, 0, 0), ('JKS_DRY', 'group', 1, 0, 0),
        ('JKS_PARK', 'group', 1, 0, 0), ('JKS_SPEED_TEST', 'group', 1, 0, 0), ('JKS_SETUP', 'group', 1, 0, 0),
        ('JKS_HELP', 'group', 1, 0, 0), ('JKS_BUG_REPORT', 'warning', 1, 0, 1)]
PRINT = [('JKS', 'primary', 0, 1, 1), ('JKS_PAUSE', 'warning', 0, 1, 0), ('JKS_RESUME', 'success', 0, 0, 1),
         ('JKS_SPEED', 'group', 0, 1, 1), ('JKS_CANCEL_PRINT', 'error', 0, 1, 1)]


class Moonraker:
    space, folder = 'mainsail', '.theme'          # jks_fluidd.py uses its own

    def __init__(self, host, port, key=''):
        self.base = 'http://%s:%d' % (host, port)
        self.key = key

    def req(self, method, path, body=None, ctype='application/json', raw=False):
        r = urllib.request.Request(self.base + path, data=body, method=method)
        if body is not None:
            r.add_header('Content-Type', ctype)
        if self.key:
            r.add_header('X-Api-Key', self.key)
        with urllib.request.urlopen(r, timeout=15) as f:
            data = f.read()
        return data if raw else json.loads(data.decode('utf-8')).get('result')

    def db_get(self, key):
        try:
            return self.req('GET', '/server/database/item?namespace=%s&key=%s' % (self.space, urllib.parse.quote(key)))['value']
        except urllib.error.HTTPError as e:
            if e.code == 404:           # not saved yet: Mainsail uses its default
                return None
            raise

    def db_set(self, key, value):
        self.req('POST', '/server/database/item', json.dumps({'namespace': self.space, 'key': key, 'value': value}).encode())

    def db_del(self, key):
        try:
            self.req('DELETE', '/server/database/item?namespace=%s&key=%s' % (self.space, urllib.parse.quote(key)))
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise

    def read(self, name):
        try:
            return self.req('GET', '/server/files/config/%s/%s' % (self.folder, urllib.parse.quote(name)), raw=True)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def write(self, name, data):
        b = uuid.uuid4().hex
        parts = b''
        for k, v in (('root', 'config'), ('path', self.folder)):
            parts += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode()
        parts += ('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
                  'Content-Type: application/octet-stream\r\n\r\n' % (b, name)).encode() + data + ('\r\n--%s--\r\n' % b).encode()
        self.req('POST', '/server/files/upload', parts, 'multipart/form-data; boundary=' + b)

    def delete(self, name):
        try:
            self.req('DELETE', '/server/files/config/%s/%s' % (self.folder, urllib.parse.quote(name)))
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise


def group(name, macros, have, color='primary', custom=PINK):
    """One Mainsail macro group, with only the macros this printer has, spelled the way Klipper lists them."""
    out = []
    for m, col, idle, printing, pause in macros:
        if m.lower() in have:
            out.append({'pos': len(out) + 1, 'name': have[m.lower()], 'color': col, 'showInStandby': bool(idle),
                        'showInPrinting': bool(printing), 'showInPause': bool(pause)})
    return {'name': name, 'color': color, 'colorCustom': custom, 'macros': out,
            'showInStandby': any(m['showInStandby'] for m in out), 'showInPrinting': any(m['showInPrinting'] for m in out),
            'showInPause': any(m['showInPause'] for m in out)}


def load_undo(mr):
    raw = mr.read(UNDO)
    if raw is None:
        return {'files': [], 'db': {}, 'groups': []}
    return json.loads(raw.decode('utf-8'))


def my_address(host):
    """The address a browser can use for this printer. localhost only works on the printer itself."""
    if host not in ('localhost', '127.0.0.1', '::1'):
        return host
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(('192.0.2.1', 9))       # sends nothing, only picks the network card
            return s.getsockname()[0]
        except OSError:
            return host


def page_answers(url):
    p = urllib.parse.urlsplit(url)
    try:
        with urllib.request.urlopen('%s://%s/printers.json' % (p.scheme, p.netloc), timeout=5) as f:
            return json.loads(f.read().decode('utf-8')).get('jks_page') == 1
    except (OSError, ValueError, AttributeError):
        return False


def install_page(mr, url, asked, undo, save, dry, say):
    """Our entry in navi.json, next to whatever is there."""
    if not page_answers(url):
        say('no JKS page at %s, so no menu entry. It needs JKS Engine 0.6.4 or newer with page_port: 7130 under '
            '[engine] in jks_engine.cfg (then restart Engine). Engine on another computer? Use --page-url.' % url)
        return 1 if asked else 0
    old = mr.read(NAVI)
    try:
        items = json.loads(old.decode('utf-8')) if old is not None else []
        if not isinstance(items, list):
            raise ValueError
    except ValueError:
        say("your .theme/navi.json is not a list Mainsail can read, so it was left alone. Fix it and run this again.")
        return 1
    entry = {'title': 'JKS', 'href': url, 'target': 'embed', 'position': 85, 'icon': ICON}
    before = (undo.get('navi') or {}).get('href')
    if entry in items:
        return 0
    items = [i for i in items if not (before and isinstance(i, dict) and i.get('title') == 'JKS' and i.get('href') == before)] + [entry]
    new = json.dumps(items, indent=2, ensure_ascii=False)
    if before is None:
        undo['navi'] = {'old': None if old is None else old.decode('utf-8')}
    undo['navi'].update(href=url, new=new)
    save()
    say('JKS page in the side menu: %s' % url)
    if not dry:
        mr.write(NAVI, new.encode('utf-8'))
    return 0


def undo_page(mr, rec, dry, say):
    now = mr.read(NAVI)
    if now is None:
        return
    text = now.decode('utf-8')
    if text == rec['new']:
        back = rec['old']                     # nobody touched it since: exactly as it was
    else:
        try:                                  # you changed it since: take only our entry out
            items = json.loads(text)
            left = [i for i in items if not (isinstance(i, dict) and i.get('title') == 'JKS' and i.get('href') == rec['href'])]
        except (ValueError, TypeError):
            say('your .theme/navi.json can not be read any more, so it was left alone. The entry to delete is called JKS.')
            return
        if left == items:
            return
        back = json.dumps(left, indent=2, ensure_ascii=False) if left or rec['old'] is not None else None
    say('taking the JKS page out of the side menu')
    if not dry:
        mr.delete(NAVI) if back is None else mr.write(NAVI, back.encode('utf-8'))


def install(mr, only, dry, say, page_url='', host='localhost', colours=None):
    undo = load_undo(mr)
    c = pick_colours(colours or {}, undo, mr.db_get('uiSettings.primary') if 'uiSettings.primary' in undo['db'] else None)

    def save():
        # written before each change, so a dropped connection can still be undone
        if not dry:
            mr.write(UNDO, json.dumps(undo, indent=1).encode())

    def setting(key, value):
        old = mr.db_get(key)
        if old == value:
            return
        if key not in undo['db']:
            undo['db'][key] = old
            save()
        say('setting %s: %s -> %s' % (key, json.dumps(old), json.dumps(value)))
        if not dry:
            mr.db_set(key, value)

    if only in ('all', 'theme'):
        undo['colours'] = c
        for name in FILES:
            with open(os.path.join(THEME, name), 'rb') as f:
                new = f.read()
            if name.endswith(('.css', '.svg')):
                new = paint(new, c)
            old = mr.read(name)
            if old == new:
                continue
            if name not in undo['files']:
                if old is not None:
                    say('keeping your own .theme/%s as %s.before-jks' % (name, name))
                    if not dry:
                        mr.write(name + '.before-jks', old)
                undo['files'].append(name)
                save()
            say('theme file %s' % name)
            if not dry:
                mr.write(name, new)
        setting('uiSettings.primary', c['color'])
        setting('uiSettings.logo', c['color'])
        save()

    code = 0
    if only in ('all', 'page'):
        code = install_page(mr, page_url or 'http://%s:7130/' % my_address(host), only == 'page' or bool(page_url), undo, save, dry, say)
    if only in ('all', 'buttons'):
        objs = mr.req('GET', '/printer/objects/list')['objects']
        have = {o.split(' ', 1)[1].lower(): o.split(' ', 1)[1] for o in objs if o.startswith('gcode_macro ')}
        if 'jks' not in have:
            say('no JKS macros on this printer (is Klipper running, and JKS included?), so no buttons were added.')
            return 1
        macros = mr.db_get('macros') or {}
        groups = macros.get('macrogroups') or {}
        want = [group('JKS', IDLE, have, custom=c['color']), group('JKS print', PRINT, have, custom=c['color'])]
        if macros.get('mode', 'simple') != 'expert':
            hidden = {h.lower() for h in macros.get('hiddenMacros') or []}
            rest = sorted(n for k, n in have.items()
                          if not k.startswith('_') and k not in hidden and k != 'jks' and not k.startswith('jks_'))
            if rest and not groups:
                want.append(group('Macros', [(n, 'group', 1, 1, 1) for n in rest], have, 'secondary'))
        for g in want:
            # run twice: update our own group, never add a second one or touch yours
            gid = next((i for i in undo['groups'] if i in groups and groups[i].get('name') == g['name']), None)
            if gid:
                if g['name'] == 'Macros' or groups[gid] == g:
                    continue
            else:
                gid = str(uuid.uuid4())
                undo['groups'].append(gid)
                save()
            say('button group "%s": %s' % (g['name'], ', '.join(m['name'] for m in g['macros'])))
            if not dry:
                mr.db_set('macros.macrogroups.' + gid, g)
        setting('macros.mode', 'expert')
    say('nothing was changed (--dry-run).' if dry else 'done. Reload the Mainsail page.')
    return code


def undo_all(mr, dry, say):
    undo = load_undo(mr)
    if not (undo['files'] or undo['db'] or undo['groups'] or undo.get('navi')):
        say('nothing to undo.')
        return 0
    for gid in undo['groups']:
        say('removing a JKS button group')
        if not dry:
            mr.db_del('macros.macrogroups.' + gid)
    for key, old in undo['db'].items():
        say('setting %s back to %s' % (key, json.dumps(old)))
        if not dry:
            mr.db_del(key) if old is None else mr.db_set(key, old)
    for name in undo['files']:
        mine = mr.read(name + '.before-jks')
        say('theme file %s: %s' % (name, 'your own one is back' if mine is not None else 'removed'))
        if not dry:
            if mine is None:
                mr.delete(name)
            else:
                mr.write(name, mine)
                mr.delete(name + '.before-jks')
    if undo.get('navi'):
        undo_page(mr, undo['navi'], dry, say)
    if not dry:
        mr.delete(UNDO)
    say('nothing was changed (--dry-run).' if dry else 'done. Reload the Mainsail page.')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--host', default='localhost')
    ap.add_argument('--port', type=int, default=7125)
    ap.add_argument('--api-key', default='')
    ap.add_argument('--only', choices=('all', 'theme', 'buttons', 'page'), default='all')
    ap.add_argument('--page-url', default='', help='where JKS Engine serves the JKS page')
    add_colour_args(ap)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--undo', action='store_true')
    a = ap.parse_args(argv)

    def say(msg):
        print('JKS: ' + msg)
    mr = Moonraker(a.host, a.port, a.api_key)
    try:
        return undo_all(mr, a.dry_run, say) if a.undo else install(mr, a.only, a.dry_run, say, a.page_url, a.host,
                                                                  {k: getattr(a, k) for k in COLOURS})
    except urllib.error.HTTPError as e:
        say('Moonraker refused (%s %s) on %s. %s' % (e.code, e.reason, e.url.split('?')[0],
                                                     'Try --api-key.' if e.code in (401, 403) else 'Run --undo to put back what was changed.'))
    except (urllib.error.URLError, OSError) as e:
        say("can't reach Moonraker at %s (%s)." % (mr.base, getattr(e, 'reason', e)))
    return 1


if __name__ == '__main__':
    sys.exit(main())
