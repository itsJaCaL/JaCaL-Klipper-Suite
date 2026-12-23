#!/usr/bin/env python3
"""JKS look and buttons for Fluidd. A skin on the real Fluidd: it keeps updating as normal, and
--undo puts everything back.

    python3 tools/jks_fluidd.py --host 192.168.1.50            look and buttons
    python3 tools/jks_fluidd.py --host ... --only theme        just the look
    python3 tools/jks_fluidd.py --host ... --only buttons      just the buttons
    python3 tools/jks_fluidd.py --host ... --only page         the JKS page, in a camera card
    python3 tools/jks_fluidd.py --host ... --color 00aaff --accent ffb000 --background 101418
    python3 tools/jks_fluidd.py --host ... --dry-run           say what would change
    python3 tools/jks_fluidd.py --host ... --undo              put it back

Run it on the printer (leave --host out) or on any PC that can open Fluidd. Only talks to Moonraker
(--port, 7125), needs --api-key only if your Moonraker asks for one. Klipper does not restart.
Reload the Fluidd page afterwards.

Look: config/.fluidd-theme/custom.css (your own one is kept and put back by --undo) and Fluidd's
dark theme in pink. Your logo choice stays.
Buttons: the main JKS macros go in a macro category called "JKS". The ones that must not run during
a print are switched off while printing. Your other macros and categories are not touched.
Page: Fluidd can't add a page to its menu, so this one is not in the normal install. It adds a
"JKS" camera that shows the page JKS Engine serves (page_port in jks_engine.cfg). It also shows up
in other apps that list your cameras, Mainsail included.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jks_mainsail as jm

CSS = os.path.join(os.path.dirname(jm.HERE), 'fluidd', 'theme', 'custom.css')
CATEGORY = 'JKS'
# (macro, colour or '', off while printing)
BUTTONS = [('JKS', jm.PINK, 0), ('JKS_CALIBRATE', jm.PINK, 1), ('JKS_LOAD', '', 0), ('JKS_UNLOAD', '', 0),
           ('JKS_PAUSE', '', 0), ('JKS_RESUME', '', 0), ('JKS_SPEED', '', 0), ('JKS_CANCEL_PRINT', '', 0),
           ('JKS_COLD_PULL', '', 1), ('JKS_DRY', '', 1), ('JKS_PARK', '', 1), ('JKS_SPEED_TEST', '', 1),
           ('JKS_SETUP', '', 1), ('JKS_HELP', '', 0), ('JKS_BUG_REPORT', '', 0)]


class Moonraker(jm.Moonraker):
    space, folder = 'fluidd', '.fluidd-theme'


def load_undo(mr):
    raw = mr.read(jm.UNDO)
    return json.loads(raw.decode('utf-8')) if raw is not None else {}


def low(m):
    return str(m.get('name', '')).lower()


def install(mr, only, dry, say, page_url, host, colours=None):
    undo = load_undo(mr)
    pink = jm.pick_colours(colours or {}, undo, (mr.db_get('uiSettings.theme') or {}).get('color') if 'theme' in undo else None)
    colour_of = {jm.PINK: pink['color']}

    def save():
        # written before each change, so a dropped connection can still be undone
        if not dry:
            mr.write(jm.UNDO, json.dumps(undo, indent=1).encode())

    if only in ('all', 'theme'):
        undo['colours'] = pink
        with open(CSS, 'rb') as f:
            new = jm.paint(f.read(), pink)
        old = mr.read('custom.css')
        if old != new:
            if 'css' not in undo:
                if old is not None:
                    say('keeping your own .fluidd-theme/custom.css as custom.css.before-jks')
                    if not dry:
                        mr.write('custom.css.before-jks', old)
                undo['css'] = True
                save()
            say('look: .fluidd-theme/custom.css')
            if not dry:
                mr.write('custom.css', new)
        theme = mr.db_get('uiSettings.theme')
        want = dict(theme or {'logo': {'src': 'logo_fluidd.svg'}, 'backgroundLogo': True}, color=pink['color'], isDark=True)
        if theme != want:
            if 'theme' not in undo:
                undo['theme'] = theme
                save()
            say('look: dark, %s' % pink['color'])
            if not dry:
                mr.db_set('uiSettings.theme', want)
        save()

    code = 0
    if only in ('all', 'buttons'):
        objs = mr.req('GET', '/printer/objects/list')['objects']
        have = {o.split(' ', 1)[1].lower(): o.split(' ', 1)[1] for o in objs if o.startswith('gcode_macro ')}
        if 'jks' not in have:
            say('no JKS macros on this printer (is Klipper running, and JKS included?), so no buttons were added.')
            code = 1
        else:
            cats = mr.db_get('macros.categories') or []
            stored = mr.db_get('macros.stored') or []
            cat = next((c['id'] for c in cats if isinstance(c, dict) and c.get('id') == undo.get('category')), None)
            if cat is None:
                cat = str(uuid.uuid4())
                undo['category'] = cat
                undo.setdefault('macros', {})
                save()
                cats = [c for c in cats if isinstance(c, dict)] + [{'id': cat, 'name': CATEGORY}]
                if not dry:
                    mr.db_set('macros.categories', cats)
            names, out = [], list(stored)
            for i, (m, colour, idle_only) in enumerate(BUTTONS):
                if m.lower() not in have:
                    continue
                at = next((k for k, s in enumerate(out) if low(s) == m.lower()), None)
                if m.lower() not in undo['macros']:
                    undo['macros'][m.lower()] = None if at is None else out[at]
                entry = dict(out[at] if at is not None else {}, name=have[m.lower()], visible=True, categoryId=cat,
                             disabledWhilePrinting=bool(idle_only), color=colour_of.get(colour, colour), order=i)
                names.append(entry['name'])
                if at is None:
                    out.append(entry)
                else:
                    out[at] = entry
            if out != stored:
                save()
                say('macro category "%s": %s' % (CATEGORY, ', '.join(names)))
                if not dry:
                    mr.db_set('macros.stored', out)

    if only == 'page':
        url = page_url or 'http://%s:7130/' % jm.my_address(host)
        if not jm.page_answers(url):
            say('no JKS page at %s, so nothing was added. It needs JKS Engine 0.6.4 or newer with page_port: 7130 under '
                '[engine] in jks_engine.cfg (then restart Engine). Engine on another computer? Use --page-url.' % url)
            return 1
        cams = mr.req('GET', '/server/webcams/list')['webcams']
        mine = next((c for c in cams if undo.get('camera') and c.get('uid') == undo['camera']), None)
        if mine is None and any(c.get('name') == 'JKS' for c in cams):
            say('you already have a camera called JKS, so nothing was added. Rename it and run this again.')
            return 1
        if mine is None or mine.get('stream_url') != url:
            say('JKS page in a camera card: %s' % url)
            undo['camera_url'] = url         # said first: the answer with its id can get lost
            save()
            if not dry:
                cam = {'name': 'JKS', 'service': 'iframe', 'stream_url': url, 'snapshot_url': '', 'aspect_ratio': '4:3'}
                if mine:
                    cam['uid'] = mine['uid']
                undo['camera'] = mr.req('POST', '/server/webcams/item', json.dumps(cam).encode())['webcam']['uid']
                save()
    say('nothing was changed (--dry-run).' if dry else 'done. Reload the Fluidd page.')
    return code


def undo_all(mr, dry, say):
    undo = load_undo(mr)
    if not undo:
        say('nothing to undo.')
        return 0
    if undo.get('category'):
        say('taking the JKS macro category out')
        stored, cats = mr.db_get('macros.stored') or [], mr.db_get('macros.categories') or []
        out = []
        for s in stored:
            if low(s) in undo['macros'] and s.get('categoryId') == undo['category']:
                s = undo['macros'][low(s)]           # yours from before, or None
            elif s.get('categoryId') == undo['category']:
                s = {k: v for k, v in s.items() if k != 'categoryId'}      # one you put in our category yourself
            if s:
                out.append(s)
        if not dry:
            for key, left in (('macros.stored', out), ('macros.categories', [c for c in cats if c.get('id') != undo['category']])):
                mr.db_set(key, left) if left else mr.db_del(key)
    if 'theme' in undo:
        now = mr.db_get('uiSettings.theme') or {}
        if now.get('color') != (undo.get('colours') or jm.COLOURS)['color']:
            say('you picked another colour since, so that stays')
        else:
            say('theme colour: yours from before')
            if not dry:
                mr.db_del('uiSettings.theme') if undo['theme'] is None else mr.db_set('uiSettings.theme', undo['theme'])
    if undo.get('css'):
        mine = mr.read('custom.css.before-jks')
        say('custom.css: %s' % ('your own one is back' if mine is not None else 'removed'))
        if not dry:
            if mine is None:
                mr.delete('custom.css')
            else:
                mr.write('custom.css', mine)
                mr.delete('custom.css.before-jks')
    if undo.get('camera_url'):
        say('taking the JKS camera card out')
        for c in mr.req('GET', '/server/webcams/list')['webcams']:
            if not dry and (c.get('uid') == undo.get('camera') or (c.get('name'), c.get('stream_url')) == ('JKS', undo['camera_url'])):
                mr.req('DELETE', '/server/webcams/item?uid=' + urllib.parse.quote(c['uid']))
    if not dry:
        mr.delete(jm.UNDO)
    say('nothing was changed (--dry-run).' if dry else 'done. Reload the Fluidd page.')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--host', default='localhost')
    ap.add_argument('--port', type=int, default=7125)
    ap.add_argument('--api-key', default='')
    ap.add_argument('--only', choices=('all', 'theme', 'buttons', 'page'), default='all')
    ap.add_argument('--page-url', default='', help='where JKS Engine serves the JKS page')
    jm.add_colour_args(ap)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--undo', action='store_true')
    a = ap.parse_args(argv)

    def say(msg):
        print('JKS: ' + msg)
    mr = Moonraker(a.host, a.port, a.api_key)
    try:
        return undo_all(mr, a.dry_run, say) if a.undo else install(mr, a.only, a.dry_run, say, a.page_url, a.host,
                                                                  {k: getattr(a, k) for k in jm.COLOURS})
    except urllib.error.HTTPError as e:
        say('Moonraker refused (%s %s) on %s. %s' % (e.code, e.reason, e.url.split('?')[0],
                                                     'Try --api-key.' if e.code in (401, 403) else 'Run --undo to put back what was changed.'))
    except (urllib.error.URLError, OSError) as e:
        say("can't reach Moonraker at %s (%s)." % (mr.base, getattr(e, 'reason', e)))
    return 1


if __name__ == '__main__':
    sys.exit(main())
