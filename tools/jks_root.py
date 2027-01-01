#!/usr/bin/env python3
"""JKS root guide for Creality printers and pads: K1 and K2 families, Ender-3 V3 family, Nebula Pad,
Sonic Pad. Run it on your PC, next to the printer:

    python tools/jks_root.py 192.168.1.50              guide me through it
    python tools/jks_root.py 192.168.1.50 --no-engine  guide me through it, but install the macros only (no JKS Engine)
    python tools/jks_root.py 192.168.1.50 --check      only look: the board and its rooting/recovery outlook, change nothing
    python tools/jks_root.py 192.168.1.50 --backup     only save a backup to this PC
    python tools/jks_root.py 192.168.1.50 --restore jks-root-backups/FILE.tar.gz

No PC with Python? Run it on the pad itself, with the word here in place of the address (needs Python 3.7 there):
    python3 tools/jks_root.py here

Root is a setting on the screen that Creality made. This shows you where it is and what it can cost you,
then: looks at the printer, saves your config on this PC, puts Moonraker and JKS Deck (the page in your browser) on it
when it has none, sends JKS over, installs it, and adds its one line to printer.cfg. If Klipper does not start with it, the old printer.cfg goes back by itself. It asks before
every change. Run it again any time: it looks at what is there and carries on from that.

Your PC's own ssh asks for the password, once for each step. This tool never sees it.
It does not flash firmware, does not use exploits and changes nothing else in your printer.cfg.
Moonraker is fetched by this PC (GitHub and PyPI, one fixed version, checksums checked). It needs Python 3.8 on the
printer, nothing is compiled there, and it is taken out again when it does not work.

STATUS: has run on one real Sonic Pad with Creality's firmware (with "here"). The rest is tested on fake printers only.
"""
import argparse
import io
import json
import os
import posixpath
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jks_pad_parts as parts  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INCLUDE = '[include jks/jks_loader.cfg]'
MOON_PORT = 7125
KLIPPER = '/usr/share/klipper'     # where a Creality pad has it, and where jks_loader.cfg looks for jks_fast.cfg
WAIT = 300              # seconds Klipper gets to start: a Sonic Pad can need more than 90 to read all of JKS
SETTLE = 6              # seconds after a restart in which an error can still be the old one
SEND = ('install_root.sh', 'LICENSE', 'README.md', 'CHANGELOG.md', 'jks', 'jks_user', 'test_files', 'engine', 'tools')
TEXT = ('.sh', '.py', '.cfg', '.md', '.procd', '.service', '.example', '.json', '.gcode', '.css')
# name, where the setting is, the way back
KINDS = [
    ('K1, K1C, K1 Max, K1 SE', 'Settings > Root account information', 'k1'),
    ('K2, K2 Plus, K2 Pro', 'Settings > Root account information', 'k2'),
    ('Ender-3 V3, V3 KE, V3 Plus, or a Nebula Pad', 'Settings > Root account information', 'k1'),
    ('Sonic Pad', 'Configure > Other settings > Root account', 'sonic'),
]
BACK = {
    'k1': "Switching root on changes nothing by itself. To go back: factory reset on the screen, or put the firmware file "
          "from Creality's site on a USB stick.",
    'k2': "Switching root on changes nothing by itself. To go back: factory reset on the screen, or put the firmware file "
          "from Creality's site on a USB stick.",
    'sonic': "Switching root on changes nothing by itself. To go back to stock, Creality has a guide and the files on "
             "https://www.creality.com/pages/download-creality-sonic-pad",
}
# Links for the devices this guide cannot root itself. These are community projects, not ours, and
# none of the case-2/case-3 claims below are verified by JKS - they are reports from those projects.
ROOT_HELP = {
    'exploit_2025': 'https://gist.github.com/C0DEbrained/c6f508109e34f43a39f4c22e901408dd',
    'nocry': 'https://github.com/destinal/nocry',
}
# A rough recovery outlook for someone who is already in (so --check has something to say): if the
# board ever bricks, is there a low-level way back over USB? Keyed on the family install_root.sh reports.
RECOVERY = {
    'K1 or Nebula Pad': 'Ingenic X2000E. A bricked board can be brought back over USB boot (e.g. nocry, '
                        '%s) - best installed before trouble. The 2025 K1C chip (X2600E) is locked and is NOT this.' % ROOT_HELP['nocry'],
    'K2': 'no community low-level recovery tool was found for the K2 family. Keep a stock firmware file '
          'from Creality on a USB stick as your only sure way back.',
    'Sonic Pad': 'Allwinner. Recoverable over USB (FEL mode) with PhoenixSuit and a USB-A-to-USB-A cable, '
                 'or with the recessed pinhole button if the software way fails.',
}


def say(msg=''):
    print(('JKS: ' + msg) if msg else '')


def ask(question):
    return input('JKS: ' + question + ' ').strip()


def yes(question):
    return ask(question + ' [y/N]').lower() in ('y', 'yes')


def pick(parts_, facts):
    """Which parts the user wants: the --parts list, or asked here."""
    if parts_ != 'ask':
        return set(parts_.split(','))
    have = lambda on: '  (you have it, this updates it)' if on else ''
    say()
    say('this is what you can install:')
    say('  JKS Macro    calibration, print start, filament, menus. This is JKS itself.%s' % have(facts.get('jks') == '1'))
    say('  JKS Deck     a web page with JKS built in, next to the page you have.%s' % have(facts.get('deck')))
    say('  JKS Engine   explains crashes, checks your slicer files, slices small STLs.')
    say()
    want = {'macros'}
    if ask('Install JKS Macro? [Y/n]').lower() not in ('', 'y', 'yes'):
        raise Stop('the other parts need it, so nothing was changed.')
    for key, name in (('deck', 'JKS Deck'), ('engine', 'JKS Engine')):
        if ask('Install %s? [Y/n]' % name).lower() in ('', 'y', 'yes'):
            want.add(key)
    return want


class Stop(Exception):
    pass


def port_open(host, port, wait=3):
    try:
        with socket.create_connection((host, port), wait):
            return True
    except OSError:
        return False


HERE = [False]           # True: this runs on the printer itself


def api(host):
    """On the printer itself Moonraker is asked over 127.0.0.1: it lets that in without a login, its own address not always."""
    return '127.0.0.1' if HERE[0] and port_open('127.0.0.1', api.port) else host


api.port = 7125


def moonraker(host, port, path):
    api.port = int(port or 7125)
    try:
        with urllib.request.urlopen('http://%s:%s%s' % (api(host), port, path), timeout=5) as f:
            return json.loads(f.read().decode('utf-8'))['result']
    except (OSError, ValueError, KeyError, TypeError):
        return None


def web(host, facts, path, data=None, kind=None):
    """One call to Moonraker. data makes it a POST. Raises OSError when it does not work."""
    head = {'Content-Type': kind} if kind else {}
    api.port = int(facts.get('port') or 7125)
    req = urllib.request.Request('http://%s:%s%s' % (api(host), facts.get('port') or 7125, path), data=data, headers=head)
    with urllib.request.urlopen(req, timeout=20) as f:
        return f.read()


def get_cfg(host, facts):
    """printer.cfg as it is now. On the printer itself just the file, else through Moonraker."""
    if HERE[0]:
        with open(facts['conf'] + '/printer.cfg', 'rb') as f:
            return f.read()
    return web(host, facts, '/server/files/config/printer.cfg')


def put_cfg(host, facts, data):
    """Save printer.cfg and read it back. True when it is there, byte for byte."""
    if HERE[0]:
        path = os.path.realpath(facts['conf'] + '/printer.cfg')
        try:
            with open(path + '.jks-new', 'wb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            shutil.copystat(path, path + '.jks-new')
            os.replace(path + '.jks-new', path)
            return get_cfg(host, facts) == data
        except OSError:
            if os.path.exists(path + '.jks-new'):
                os.remove(path + '.jks-new')
            return False
    edge = 'jks%d' % time.time()
    while edge.encode() in data:
        edge += 'x'
    body = ('--%s\r\nContent-Disposition: form-data; name="root"\r\n\r\nconfig\r\n--%s\r\nContent-Disposition: form-data; '
            'name="file"; filename="printer.cfg"\r\nContent-Type: application/octet-stream\r\n\r\n' % (edge, edge)).encode()
    try:
        web(host, facts, '/server/files/upload', body + data + ('\r\n--%s--\r\n' % edge).encode(), 'multipart/form-data; boundary=' + edge)
        return web(host, facts, '/server/files/config/printer.cfg') == data
    except OSError:
        return False


def restart(host, facts, with_jks):
    """Restart Klipper and wait. '' when it is ready with (or without) JKS in it, else what it says is wrong."""
    try:
        web(host, facts, '/printer/restart', b'')
    except OSError:
        pass                                            # Klipper can hang up before it answers
    end, info = time.time() + WAIT, {}
    while time.time() < end:
        time.sleep(1)
        info = moonraker(host, facts.get('port') or 7125, '/printer/info') or {}
        if info.get('state') in ('error', 'shutdown') and time.time() > end - WAIT + SETTLE:
            return ' '.join(str(info.get('state_message') or info['state']).split())[:300]
        if info.get('state') == 'ready':
            objs = (moonraker(host, facts.get('port') or 7125, '/printer/objects/list') or {}).get('objects') or []
            if ('gcode_macro JKS' in objs) == with_jks:
                return ''
    return 'it was not ready after %d seconds (%s)' % (WAIT, info.get('state') or 'no answer')


def add_line(host, facts, sure=False):
    """Put the include line in printer.cfg. Undone when Klipper does not start with it. True when JKS runs. sure: don't ask."""
    if not facts['moonraker']:
        say("Moonraker does not answer, so I can't see if Klipper starts with JKS, and I leave printer.cfg alone.")
        return False
    try:
        old = get_cfg(host, facts)
        if not HERE[0]:
            web(host, facts, '/server/files/config/jks/jks_loader.cfg')    # the same folder JKS went into
    except OSError as e:
        say('I could not read printer.cfg (%s), so I leave it alone.' % e)
        return False
    if any(line.strip().startswith(b'[include jks/') for line in old.splitlines()):
        return False                                    # not the way it was seen before, so a person should look
    if (moonraker(host, facts.get('port') or 7125, '/printer/info') or {}).get('state') != 'ready':
        say("Klipper is not running well right now, so I leave printer.cfg alone: afterwards nobody could tell what broke it.")
        return False
    say('Putting one line at the top of printer.cfg:  %s' % INCLUDE)
    if sure:
        say('If Klipper does not start with it, your old file goes back by itself.')
    elif not yes('Add it and restart Klipper now? If Klipper does not start, the old file goes back'):
        return False
    not_printing(host, facts)
    end = b'\r\n' if b'\r\n' in old else b'\n'
    mark = b'\xef\xbb\xbf' if old.startswith(b'\xef\xbb\xbf') else b''
    why = 'printer.cfg could not be saved'
    if put_cfg(host, facts, mark + INCLUDE.encode() + end + old[len(mark):]):
        say('added. Klipper is restarting. On a slow pad that can take a few minutes: leave the printer, its cable and its screen alone...')
        why = restart(host, facts, True)
        if not why:
            say('Klipper is ready, with JKS in it. Next: press JKS_SETUP in your macros.')
            return True
    say('that did not work: %s' % why)
    say('What really went wrong is in klippy.log: in Mainsail, Machine, Logs. Send that file when you ask for help.')
    try:
        if why.startswith('printer.cfg') and get_cfg(host, facts) == old:
            raise Stop('your printer.cfg is as it was. Is the disk full? JKS is on the printer but not switched on.')
    except OSError:
        pass
    for _ in range(3):
        if put_cfg(host, facts, old):
            bad = restart(host, facts, False)
            say('your old printer.cfg is back and Klipper %s.' % ('is ready' if not bad else 'says: %s' % bad))
            raise Stop('JKS is on the printer but not switched on. The message above says what it trips over.')
        time.sleep(2)
    raise Stop('the old printer.cfg could NOT be put back. Do this now: open printer.cfg in Mainsail or Fluidd, remove the line '
               '%s at the top, save and restart. Or use --restore with the backup.' % INCLUDE)


def own_address():
    """This pad's address on the network, for "here": what ssh came in on, or else what it would go out with."""
    came = (os.environ.get('SSH_CONNECTION') or '').split()
    if len(came) == 4:
        return came[2].replace('::ffff:', '')
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(('192.0.2.1', 9))         # sends nothing
            return s.getsockname()[0]
        except OSError:
            return '127.0.0.1'


class Remote:
    def __init__(self, host, user, port):
        self.old_keys = False
        self.host, self.user, self.port, self.here = host, user, port, False

    def cmd(self, line):
        if self.here:
            return ['sh', '-c', line]
        ssh = os.environ.get('JKS_SSH')                 # only for the tests
        base = json.loads(ssh) if ssh else ['ssh', '-p', str(self.port), '-o', 'ConnectTimeout=10']
        if self.old_keys and not ssh:
            base += ['-o', 'HostKeyAlgorithms=+ssh-rsa']
        return base + ['%s@%s' % (self.user, self.host), line]

    def run(self, line, give=None, take=None):
        """One ssh call. give: bytes to send in. take: an open file for what comes back, or None to get it as text."""
        with tempfile.TemporaryFile() as f, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            f.write(give or b'')
            f.seek(0)
            r = subprocess.run(self.cmd(line), stdin=f, stdout=take or out, stderr=err)
            out.seek(0)
            err.seek(0)
            text, bad = out.read().decode('utf-8', 'replace'), err.read().decode('utf-8', 'replace').strip()
        if r.returncode == 255 and 'no matching host key type' in bad and not self.old_keys:
            say('this one only speaks an older kind of ssh key. Using that, for this printer only.')
            self.old_keys = True
            if take:
                take.seek(0)
                take.truncate()
            return self.run(line, give, take)
        if r.returncode == 255:
            if 'IDENTIFICATION HAS CHANGED' in bad:
                raise Stop('ssh says this is not the machine it knew at this address. Normal after a factory reset or new firmware. '
                           'If that is what happened, run:  ssh-keygen -R %s' % self.host)
            raise Stop('ssh did not get in: %s' % ((bad.splitlines() or ['no reason given'])[-1]))
        return r.returncode, text, bad


def unix(data):
    return data.replace(b'\r\n', b'\n')


def look(remote, conf):
    """What install_root.sh sees, without putting a file on the printer."""
    with open(os.path.join(REPO, 'install_root.sh'), 'rb') as f:
        script = unix(f.read())
    code, text, bad = remote.run('sh -s -- --facts%s' % (' ' + quote('--config=' + conf) if conf else ''), script)
    facts = {'klipper': []}
    for line in text.splitlines():
        m = re.match(r'JKSFACT (\w+)=(.*)$', line)
        if m and m.group(1) == 'klipper':
            facts['klipper'].append(m.group(2))
        elif m:
            facts[m.group(1)] = m.group(2)
    if facts.get('conf'):
        facts['conf'] = posixpath.normpath(facts['conf'])      # a Sonic Pad starts Klipper with /mnt/UDISK//printer_config
    if 'end' not in facts:
        raise Stop('could not look at the printer: %s' % ((bad or text).strip()[-300:] or 'no answer'))
    return facts


def quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def is_printing(host, facts):
    """True, False, or None when nobody can say."""
    got = moonraker(host, facts.get('port') or 7125, '/printer/objects/query?print_stats')
    try:
        return got['status']['print_stats']['state'] in ('printing', 'paused')
    except (TypeError, KeyError):
        return None


def not_printing(host, facts):
    p = is_printing(host, facts)
    if p:
        raise Stop('it is printing (or paused). Run this again when the print is done.')
    if p is None and not yes("I can't see if it is printing. Is it idle?"):
        raise Stop('nothing was changed.')


def guide(host):
    """ssh is closed: show how to switch root on, and wait for it."""
    say("ssh is closed on %s, so root is not switched on yet (or this is not the printer's address)." % host)
    say('Which one is it?')
    for i, k in enumerate(KINDS, 1):
        say('  %d. %s' % (i, k[0]))
    n = ask('Number:')
    if n not in ('1', '2', '3', '4'):
        raise Stop('nothing was changed.')
    name, where, kind = KINDS[int(n) - 1]
    say()
    say('Before you do it:')
    say('  - Root lets you change anything, so it also lets you break it. Creality may refuse warranty for that.')
    say('  - Anyone on your network who knows the password can get in. The standard passwords are public.')
    say('  - A factory reset switches root off again and removes what you installed.')
    say('  - %s' % BACK[kind])
    say()
    say('On the screen of your %s:' % name)
    say('  1. %s' % where)
    say('  2. Read it, tick the box, wait about 30 seconds, press OK.')
    say('  3. Write down the user and password it shows.')
    say('No such menu? Then the firmware is too old. Update it on the screen first, then look again.')
    while True:
        if ask("Press Enter when it's done, or type stop:").lower() == 'stop':
            raise Stop('nothing was changed.')
        if port_open(host, 22):
            return
        say("ssh is still closed. Check the address on the printer's network screen, or restart the printer once.")


def report(host, facts):
    say('looks like:      %s' % facts.get('family', 'unknown'))
    if facts.get('firmware'):
        say('firmware:        %s' % facts['firmware'])
    say('config folder:   %s' % (facts.get('conf') or 'not found'))
    say('free space:      %s MB' % (facts.get('free') or '?'))
    say('JKS:             %s' % ('installed' if facts.get('jks') == '1' else 'not installed'))
    up = moonraker(host, facts.get('port') or 7125, '/server/info')
    facts['moonraker'] = '1' if up else ''
    say('Moonraker:       %s' % ('answers on port %s' % facts.get('port') if up else 'does not answer on port %s' % facts.get('port')))


def check_ok(facts):
    if len(facts['klipper']) > 1 and not facts.get('conf'):
        say('More than one printer runs on it:')
        for k in facts['klipper']:
            say('  %s' % k)
        raise Stop('say which one with --config=FOLDER')
    if not facts.get('conf'):
        raise Stop('no Klipper config found. Is Klipper running? Or say where it is with --config=FOLDER')
    if facts.get('notroot') == '1':
        raise Stop('Klipper runs as a normal user here, like on a Raspberry Pi. You do not need root: log in as that user '
                   'and run install.sh there.')


def backup(remote, facts, folder):
    conf = facts['conf']
    top, name = conf.rsplit('/', 1)
    names = [name] + (['database'] if name == 'config' and facts.get('database') == '1' else [])
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, '%s-%s.tar.gz' % (re.sub(r'[^\w.-]', '_', remote.host), time.strftime('%Y%m%d-%H%M%S')))
    part = path + '.part'
    say('saving %s to %s' % (' and '.join(names), os.path.abspath(folder) if remote.here else 'this PC'))
    try:
        with open(part, 'w+b') as f:
            # tar would save a folder that is a link as just the link, so then it gets what is in the folder
            _, _, bad = remote.run('cd %s && set -- && for d in %s; do if [ -L "$d" ]; then for f in "$d"/* "$d"/.[!.]*; do '
                                   'if [ -e "$f" ] || [ -L "$f" ]; then set -- "$@" "$f"; fi; done; else set -- "$@" "$d"; fi; done; tar cf - "$@" | gzip -c'
                                   % (quote(top or '/'), ' '.join(quote(n) for n in names)), take=f)
        try:
            with tarfile.open(part, 'r:gz') as t:
                have = [m.name for m in t if m.isfile() or m.issym() or m.islnk()]
        except (tarfile.TarError, OSError, EOFError):
            raise Stop('the backup came over damaged, so it was thrown away. Nothing was changed. %s' % bad[-200:])
        got = len([h for h in have if h.startswith(name + '/')])
        want = int(facts.get('files') or 0)
        if name + '/printer.cfg' not in have or got < want:
            raise Stop('the backup is not complete (%d of %d files), so it was thrown away. Nothing was changed. %s' % (got, want, bad[-200:]))
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)
    say('backup: %s (%d files, checked)' % (path, len(have)))
    say('It can hold passwords and keys from your config, so keep it to yourself.')
    return path


def restore(remote, facts, path):
    name = facts['conf'].rsplit('/', 1)[1]
    try:
        with tarfile.open(path, 'r:gz') as t:
            members = t.getmembers()
    except (tarfile.TarError, OSError, EOFError) as e:
        raise Stop("can't read %s (%s)" % (path, e))
    for m in members:
        parts = m.name.split('/')
        if (m.name.startswith('/') or '..' in parts or parts[0] not in (name, 'database')
                or m.islnk() and (not m.linkname.startswith(parts[0] + '/') or '..' in m.linkname.split('/'))):
            raise Stop('that file is not a backup of this printer (%s in it). Nothing was changed.' % m.name)
    if not any(m.name == name + '/printer.cfg' for m in members):
        raise Stop('there is no %s/printer.cfg in that file. Nothing was changed.' % name)
    if not yes('Put back %d files over what is in %s now?' % (len([m for m in members if m.name.startswith(name + '/') and (m.isfile() or m.issym() or m.islnk())]), facts['conf'])):
        raise Stop('nothing was changed.')
    return name


def do_restore(remote, facts, path):
    # only the config: writing into Moonraker's database while it runs breaks it
    name = facts['conf'].rsplit('/', 1)[1] + '/'
    buf = io.BytesIO()
    with tarfile.open(path, 'r:gz') as src, tarfile.open(fileobj=buf, mode='w:gz', format=tarfile.GNU_FORMAT) as t:
        for m in src:
            if not m.name.startswith(name):
                continue
            inside = src.extractfile(m) if m.isfile() else None
            m.name = m.name[len(name):]             # unpacked inside the folder, so a folder that is a link stays one
            if m.islnk():
                m.linkname = m.linkname[len(name):]
            m.pax_headers = {}
            t.addfile(m, inside)
    code, out, bad = remote.run('cd %s && gzip -dc | tar xf -' % quote(facts['conf']), buf.getvalue())
    if code:
        raise Stop('putting it back failed: %s' % (bad or out)[-300:])
    say('your config is back. Restart Klipper. Files made since the backup are still there.')
    say("Moonraker's own data (history, UI settings) is in the backup but was not put back.")


def bundle():
    """JKS as a tar, with Linux line ends also when this PC has Windows ones."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz', format=tarfile.USTAR_FORMAT) as t:
        for top in SEND:
            full = os.path.join(REPO, top)
            paths = [full] if os.path.isfile(full) else [os.path.join(d, f) for d, _, fs in os.walk(full) for f in fs]
            for p in sorted(paths):
                rel = os.path.relpath(p, REPO).replace(os.sep, '/')
                if '__pycache__' in rel or rel.startswith('engine/data') or rel == 'engine/jks_engine.cfg':
                    continue            # this PC's own Engine settings and data stay here
                with open(p, 'rb') as f:
                    data = f.read()
                if rel.endswith(TEXT) or '.' not in os.path.basename(rel):
                    data = unix(data)
                info = tarfile.TarInfo(rel)
                info.size, info.mtime = len(data), int(time.time())
                info.mode = 0o755 if data[:2] == b'#!' else 0o644
                t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def home_for(facts):
    conf = facts['conf']
    for d in ('/mnt/UDISK', '/usr/data'):
        if conf.startswith(facts.get('sys', '') + d + '/'):
            return facts.get('sys', '') + d + '/JaCaL-Klipper-Suite'
    return conf.rsplit('/', 2)[0] + '/JaCaL-Klipper-Suite'


def in_place(remote):
    """The guide runs on the pad from a git clone: that clone is what gets installed, so JKS shows in the update list."""
    return remote.here and os.path.isdir(os.path.join(REPO, '.git')) and bool(shutil.which('git'))


def in_memory(path):
    """True when this folder is gone after the power is off."""
    try:
        with open('/proc/mounts') as f:
            mounts = [q.split()[1:3] for q in f if len(q.split()) > 2]
    except OSError:
        return False
    under = [m for m in mounts if (path + '/').startswith(m[0].rstrip('/') + '/')]
    return bool(under) and max(under, key=lambda m: len(m[0]))[1] in ('tmpfs', 'ramfs')


def finish(host, conf):
    """The end of install.sh on a Raspberry Pi: the line in printer.cfg, Klipper, and Moonraker for its update list."""
    facts = {'conf': conf, 'port': '7125'}
    HERE[0] = True
    try:
        with open(os.path.join(conf, 'moonraker.conf'), encoding='utf-8', errors='replace') as f:
            m = re.search(r'(?ms)^\[server\][^\[]*?^port[ \t]*[:=][ \t]*(\d+)', f.read())
        facts['port'] = m.group(1) if m else '7125'
        with open(os.path.join(conf, 'printer.cfg'), encoding='utf-8', errors='replace') as f:
            on = any(re.match(r'\[include +(\./)?jks/', line) for line in f)
    except OSError as e:
        raise Stop('%s' % e)
    facts['moonraker'] = '1' if moonraker(host, facts['port'], '/server/info') else ''
    if not facts['moonraker']:
        raise Stop('Moonraker does not answer on port %s. Last step, yours: add  %s  near the top of printer.cfg, then restart Moonraker and Klipper.' % (facts['port'], INCLUDE))
    if on:
        if ask('Restart Klipper now, so it uses this JKS? [Y/n]').lower() in ('', 'y', 'yes'):
            not_printing(host, facts)
            bad = restart(host, facts, True)
            say('Klipper is ready.' if not bad else 'Klipper says: %s' % bad)
    elif not add_line(host, facts, True):
        say('Last step, yours: add  %s  near the top of printer.cfg, then restart Klipper.' % INCLUDE)
    update_list(host, facts)
    return 0


def update_list(host, facts):
    """Moonraker only reads a new [update_manager ...] when it restarts. That does not touch Klipper."""
    got = moonraker(host, facts.get('port') or 7125, '/machine/update/status')
    try:
        with open(os.path.join(facts['conf'], 'moonraker.conf'), encoding='utf-8', errors='replace') as f:
            want = set(re.findall(r'(?m)^\[update_manager +(jks|jks-deck) *\]', f.read()))
    except OSError:
        want = {'jks'}
    if not got or want <= set(got.get('version_info') or {}) or is_printing(host, facts) is not False:
        return
    try:
        web(host, facts, '/server/restart', b'')
        say('Moonraker is restarting, so JKS shows in the update list.')
    except OSError:
        say('Restart Moonraker once, then JKS shows in the update list.')


def install(remote, facts, no_engine=False, sure=False):
    if in_place(remote):
        if in_memory(REPO):
            raise Stop('%s is gone when the power is off. Move the folder to %s and run it there.' % (REPO, os.path.dirname(home_for(facts))))
        flag, conf = ' --no-engine' if no_engine else '', quote('--config=' + facts['conf'])
        if not sure and not yes('Install JKS now?'):
            raise Stop('nothing was installed. Your config was not touched.')
        code, out, bad = remote.run('cd %s && JKS_GUIDE=1 sh ./install_root.sh%s %s' % (quote(REPO), flag, conf))
        print(out.rstrip())
        if code:
            raise Stop('the installer stopped. %s' % bad[-300:])
        return
    data = bundle()
    if facts.get('free', '').isdigit() and int(facts['free']) < 50:
        raise Stop('only %s MB free on the printer. Make room first (old G-code files).' % facts['free'])
    where = home_for(facts)
    conf = quote('--config=' + facts['conf'])
    flag = ' --no-engine' if no_engine else ''
    say('sending JKS to %s (%d KB) and having its installer look around' % (where, len(data) // 1024))
    code, out, bad = remote.run('d=%s; if [ -d "$d/.git" ]; then echo JKSGIT; exit 0; fi; mkdir -p "$d" && cd "$d" && gzip -dc | tar xf - '
                                '&& sh ./install_root.sh --check%s %s' % (quote(where), flag, conf), data)
    if 'JKSGIT' in out:
        raise Stop('%s was made with git. Update it there with: git pull --ff-only, then: sh install_root.sh' % where)
    print(out.rstrip())
    if code:
        raise Stop('that did not work, so JKS was not installed. %s' % bad[-300:])
    say('Engine too: crash reports, Spoolman and slicer checks (needs Python 3 on the printer).' if not no_engine
        else 'Macros only, no JKS Engine.')
    if not sure and not yes('Install JKS now?'):
        raise Stop('JKS is on the printer in %s but not installed. Your config was not touched.' % where)
    code, out, bad = remote.run('cd %s && JKS_GUIDE=1 sh ./install_root.sh%s %s' % (quote(where), flag, conf))
    print(out.rstrip())
    if code:
        raise Stop('the installer stopped. %s' % bad[-300:])


def put_fast(host, remote, facts):
    """A slow pad needs minutes to read all of JKS, at every start, and programs that wait for it can make Klipper stop.
    So jks_fast.py goes next to Klipper's own extras, with everything translated beforehand. Its .py and .cfg sit together: when
    a firmware update removes them, jks_loader.cfg finds nothing to include, and Klipper starts the slow way."""
    info = moonraker(host, facts.get('port') or 7125, '/printer/info') or {}
    klipper, python = str(info.get('klipper_path') or ''), str(info.get('python_path') or '')
    if klipper != KLIPPER or not python:
        return False
    where = REPO if in_place(remote) else home_for(facts)
    say('Getting the macros ready beforehand, so Klipper starts quickly. This can take some minutes on a pad...')
    code, out, bad = remote.run(
        'cd %s && e=%s/klippy/extras && c=$(pwd)/.cache && mkdir -p "$c" && rm -f "$e/jks_fast.cfg" && '
        'cp tools/klipper/jks_fast.py "$e/jks_fast.py" && echo "[include "%s"/jks/jks_loader.cfg]" > "$c/all.cfg" && '
        'nice -n 10 %s -B tools/klipper/jks_fast.py %s/klippy "$c/all.cfg" "$c/macros.bin" && [ -s "$c/macros.bin" ] && '
        'printf "[jks_fast]\ncache: %%s\n" "$c/macros.bin" > "$e/jks_fast.new" && mv "$e/jks_fast.new" "$e/jks_fast.cfg" || '
        '{ rm -f "$e/jks_fast.cfg" "$e/jks_fast.new" "$e/jks_fast.py"; exit 1; }'
        % (quote(where), quote(klipper), quote(facts['conf']), quote(python), quote(klipper)))
    if code:
        say('that did not work, so Klipper reads JKS the slow way. %s' % (bad or out).strip()[-300:])
        return False
    say(out.strip().splitlines()[-1] if out.strip() else 'done.')
    return True


def no_moonraker(facts):
    """Why this guide can't put Moonraker on it, or ''."""
    if facts.get('moonconf') == '1':
        return 'there is a moonraker.conf, so Moonraker is on it but not running. Restart the printer and run this again'
    if facts['conf'].rsplit('/', 1)[1] != 'config':
        return 'Moonraker wants printer.cfg in a folder called config, and here it is in %s' % facts['conf']
    if not facts.get('uds'):
        return "Klipper is not running, or was started without the socket Moonraker needs (-a)"
    if facts.get('service') not in ('initd', 'procd', 'systemd'):
        return 'there is no service system that could start it'
    if facts.get('free', '').isdigit() and int(facts['free']) < 80:
        return 'only %s MB is free and it needs 80 MB. Delete old G-code files first' % facts['free']
    return ''


def put_moonraker(host, remote, facts, deck):
    """Send Moonraker and the Deck, start them, and see if they answer. The printer's side undoes itself when they don't."""
    say('getting Moonraker (checked against its known checksums)...')
    try:
        data = parts.pack(deck)
    except parts.Stop as e:
        raise Stop('%s Nothing was changed.' % e)
    where = home_for(facts).rsplit('/', 1)[0] + '/jks-pad'
    say('sending it to %s (%d KB)' % (where, len(data) // 1024))
    code, out, bad = remote.run(
        'd=%s; if [ -e "$d" ]; then echo JKSTHERE; exit 0; fi; mkdir -p "$d" && cd "$d" && gzip -dc | tar xf - && '
        'python3 jks_pad.py install --conf %s --uds %s --service %s; r=$?; '
        'if [ $r != 0 ]; then cd / && rm -rf "$d"; fi; exit $r' % (quote(where), quote(facts['conf']), quote(facts['uds']), facts['service']), data)
    if 'JKSTHERE' in out:
        raise Stop('%s is there already, but Moonraker does not answer. Restart the printer and run this again. To start over, take it '
                   'out first:  python3 %s/jks_pad.py remove --service %s  and delete that folder.' % (where, where, facts['service']))
    print(out.rstrip())
    if code:
        raise Stop('Moonraker is not on it, and your printer is as it was. %s' % bad[-300:])
    if not moonraker(host, MOON_PORT, '/server/info'):
        raise Stop("Moonraker runs on the printer, but this PC can't reach http://%s:%d. Is something blocking that port?" % (host, MOON_PORT))
    facts.update(moonraker='1', port=str(MOON_PORT), moonconf='1')
    if deck:
        say('open http://%s:7140 in your browser: that is JKS Deck.' % host)


def new_page(remote, facts, deck):
    """A newer JKS Deck over the one this guide put there. The service hands out files, so it can stay on."""
    try:
        data = parts.pack(deck, moon=False)
    except parts.Stop as e:
        say('JKS Deck is as it was: %s' % e)
        return
    code, _, bad = remote.run('cd %s && rm -rf new deck.old && mkdir new && gzip -dc | tar xf - -C new && [ -s new/deck/index.html ] && mv deck deck.old && '
                              '{ mv new/deck deck || { mv deck.old deck; false; }; } && rm -rf new deck.old' % quote(pad_home(facts)), data)
    say('JKS Deck is updated. Reload its page.' if not code else 'JKS Deck is as it was, the update did not work. %s' % bad[-300:])


def deck_updates(remote, facts):
    """Its own Update button for JKS Deck. Without it the page works the same, so a problem is only told.
    Creality's own moonraker.conf stays as it is, unless JKS has its line in it already."""
    where = REPO if in_place(remote) else home_for(facts)
    code, out, bad = remote.run('grep -Eqs "^.update_manager +jks|put here by the JKS root guide" %s || exit 0; python3 %s %s --deck %s' % (
        quote(facts['conf'] + '/moonraker.conf'), quote(where + '/tools/jks_update_entry.py'), quote(facts['conf'] + '/moonraker.conf'),
        quote(pad_home(facts) + '/deck')))
    if out.strip():
        print(out.rstrip())
    if code:
        say('JKS Deck has no Update button yet: %s' % (bad or out).strip()[-200:])


def pad_home(facts):
    return home_for(facts).rsplit('/', 1)[0] + '/jks-pad'


def has_page(remote, facts):
    d = quote(pad_home(facts))
    return remote.run('[ -f %s/jks_pad.py ] && [ -f %s/deck/index.html ]' % (d, d))[0] == 0


def put_page(host, remote, facts, deck, sure=False):
    """JKS Deck next to a Moonraker that was there already, like on a Sonic Pad with Creality's firmware. JKS is on by now,
    so a problem here is only told."""
    port = facts.get('port') or '7125'
    if has_page(remote, facts):
        if sure or yes('Update JKS Deck too?'):
            new_page(remote, facts, deck)
        return
    if port_open(host, 7140):
        say('JKS Deck: something already answers on port 7140, so nothing was added. Try http://%s:7140' % host)
        return
    if facts.get('service') not in ('initd', 'procd', 'systemd'):
        return
    file = (moonraker(host, port, '/printer/info') or {}).get('config_file') or ''
    if file and posixpath.dirname(posixpath.normpath(file)) != facts['conf'][len(facts.get('sys', '')):]:
        say('JKS Deck: Moonraker on port %s belongs to %s, not to %s, so nothing was added.' % (port, file, facts['conf']))
        return
    if not sure and not yes("Put JKS Deck on it too, at http://%s:7140? Your normal page and Moonraker stay as they are" % host):
        return
    try:
        data = parts.pack(deck, moon=False)
    except parts.Stop as e:
        say('JKS Deck is not on it: %s' % e)
        return
    where = home_for(facts).rsplit('/', 1)[0] + '/jks-pad'
    say('sending JKS Deck to %s (%d KB)' % (where, len(data) // 1024))
    code, out, bad = remote.run(
        'd=%s; if [ -e "$d" ]; then echo JKSTHERE; exit 0; fi; mkdir -p "$d" && cd "$d" && gzip -dc | tar xf - && '
        'python3 jks_pad.py install-page --conf %s --port %s --service %s; r=$?; '
        'if [ $r != 0 ]; then cd / && rm -rf "$d"; fi; exit $r' % (quote(where), quote(facts['conf']), quote(str(port)), facts['service']), data)
    if 'JKSTHERE' in out:
        say('%s is there already, so nothing was changed. To start over, take it out first:  python3 %s/jks_pad.py remove --service %s  '
            'and delete that folder.' % (where, where, facts['service']))
        return
    print(out.rstrip())
    if code:
        say('JKS Deck is not on it, the rest is as it was. %s' % bad[-300:])
        return
    say('open http://%s:7140 in your browser: that is JKS Deck.' % host)
    # the page is on another port than Moonraker, and Moonraker decides if that is allowed
    page = 'http://%s:7140' % host
    try:
        with urllib.request.urlopen(urllib.request.Request('http://%s:%s/server/info' % (host, port), headers={'Origin': page}), timeout=5) as f:
            let_in = f.headers.get('Access-Control-Allow-Origin') in (page, '*')
    except OSError:
        let_in = False
    if not let_in:
        say("Moonraker does not let that page in yet. Add this line under cors_domains: in [authorization] in moonraker.conf and "
            "restart Moonraker:  %s" % page)


def root_paths():
    """The three kinds of device, for someone deciding whether they can root it at all.
    Prints only; adds no ssh call and asks nothing."""
    say()
    say('There are three kinds of device, and only the first has a root switch this guide can use:')
    say('  1. Root switch on the screen: K1 / K1C / K1 Max / K1 SE, the K2 family, the')
    say('     Ender-3 V3 family, Nebula Pad, and the Sonic Pad on 2024-and-earlier firmware.')
    say('     Turn it on, then run this guide. This is the supported way.')
    say('  2. No root menu, but the chip is still open: the 2025 K1C and newer K1-series,')
    say('     where Creality took the menu away. People get in with a community software')
    say('     exploit, not a cable - it is a bug, it is not part of JKS, and a firmware')
    say('     update can close it again. At your own risk: %s' % ROOT_HELP['exploit_2025'])
    say('  3. Secure boot locked: X2600E boards, the 2025 K1C chip. The chip checks a')
    say('     signature before it runs anything, so USB boot and the board buttons do not')
    say('     help - it answers the PC but refuses unsigned code, and that is permanent.')
    say('     There is no software way in. Stop here.')
    say()
    say('The screen tells you which you have: a "Root account" menu means case 1. No such')
    say('menu on a 2025 K1C or later means case 2 or 3, and this guide cannot do it for you.')
    say('Cases 2 and 3 are community reports, not checked by JKS.')


def go(a):
    say('JKS root guide. It has only run on one real pad so far, so stay with the printer.')
    here = HERE[0] = a.host == 'here'
    if here:
        a.host = own_address()
    elif not shutil.which('ssh') and not os.environ.get('JKS_SSH'):
        raise Stop('this PC has no ssh. Windows: Settings > System > Optional features > OpenSSH Client.')
    host = a.host or ask("The printer's address (on its network screen, like 192.168.1.50):")
    if not re.match(r'^[A-Za-z0-9][A-Za-z0-9.:_-]*$', host):
        raise Stop('that is not an address.')
    if not here and not port_open(host, a.ssh_port):
        if a.check:
            say('ssh is closed on %s, so root is not switched on yet (or this device cannot be rooted this way).' % host)
            root_paths()
            raise Stop('ssh is closed, so there is nothing on the printer to look at yet. '
                       'Switch root on (case 1 above), then run --check again.')
        if a.backup or a.restore:
            raise Stop('ssh is closed on %s. Run this without options and it shows how to switch root on.' % host)
        guide(host)
    if here:
        say('Working on this pad itself, %s.' % host)
    else:
        say('ssh is open. Log in with the user "%s" and the password the screen showed. You type it into ssh, once for each step.' % a.user)
    remote = Remote(host, a.user, a.ssh_port)
    remote.here = here
    facts = look(remote, a.config)
    report(host, facts)
    check_ok(facts)
    if a.check:
        say('rooted:          yes - ssh is open, so this device has the screen root switch (case 1).')
        say('recovery:        %s' % RECOVERY.get(facts.get('family'),
                                                  'unknown board. Keep a stock firmware file from the maker as your way back.'))
        say('only looked, nothing was changed.')
        return 0
    if a.restore:
        restore(remote, facts, a.restore)
        not_printing(host, facts)
        backup(remote, facts, a.folder)
        do_restore(remote, facts, a.restore)
        return 0
    if a.backup:
        backup(remote, facts, a.folder)
        return 0
    pad, deck, want = False, '', None
    if a.parts:
        facts['deck'] = has_page(remote, facts)
        want = pick(a.parts, facts)
        a.no_engine = 'engine' not in want
    if not facts['moonraker']:
        say('Without Moonraker the macros work, but there is no page for your browser, and JKS Engine has nothing to talk to.')
        why = no_moonraker(facts)
        if why:
            say("I can't put it on: %s." % why)
        else:
            deck = '' if want and 'deck' not in want else a.deck or parts.deck_file()
            if not deck and not want:
                say('There is no jks-deck.zip next to this folder, so you get Moonraker without a page. Or stop, get it, and add --deck FILE.')
            pad = yes('Put Moonraker%s on it? It is taken out again when it does not work' % (' and JKS Deck' if deck else ''))
        if not pad and not yes('Go on with only the JKS macros?'):
            raise Stop('nothing was changed. Run this again any time, it carries on from there.')
    not_printing(host, facts)
    if not want and not yes('Save a backup %s, then put JKS on it?' % ('in %s' % os.path.abspath(a.folder) if here else 'on this PC')):
        raise Stop('nothing was changed.')
    path = backup(remote, facts, a.folder)
    if pad:
        put_moonraker(host, remote, facts, deck)
    install(remote, facts, a.no_engine, bool(want))
    if facts['moonraker']:
        put_fast(host, remote, facts)
    say('To put your config back as it was:  python tools/jks_root.py %s --restore "%s"' % ('here' if here else host, os.path.abspath(path) if here else path))
    if facts.get('included') != '1' and not add_line(host, facts, bool(want)):
        say('Last step, yours: add  [include jks/jks_loader.cfg]  to printer.cfg near the top, then restart Klipper.')
    if facts['moonraker'] and not pad and (not want or 'deck' in want):
        deck = a.deck or parts.deck_file()
        if deck:
            put_page(host, remote, facts, deck, bool(want))
    if facts['moonraker'] and has_page(remote, facts):
        deck_updates(remote, facts)
    if facts['moonraker'] and in_place(remote):
        update_list(host, facts)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('host', nargs='?', default='', help='its address, or the word here when you run this on the pad itself')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--backup', action='store_true')
    ap.add_argument('--no-engine', action='store_true', help='install the macros only, not JKS Engine')
    ap.add_argument('--restore', default='', metavar='FILE')
    ap.add_argument('--config', default='', help='the folder printer.cfg is in, if it finds the wrong one')
    ap.add_argument('--user', default='root')
    ap.add_argument('--ssh-port', type=int, default=22)
    ap.add_argument('--parts', default='', help=argparse.SUPPRESS)              # from install.sh: ask, or macros,deck,engine
    ap.add_argument('--finish', action='store_true', help=argparse.SUPPRESS)    # from install.sh on a Raspberry Pi
    ap.add_argument('--deck', default='', metavar='FILE', help='jks-deck.zip, if it is not next to the JKS folder')
    ap.add_argument('--folder', default='jks-root-backups', help='where backups go on this PC')
    a = ap.parse_args(argv)
    try:
        return finish('127.0.0.1', a.config) if a.finish else go(a)
    except Stop as e:
        say('STOPPED - %s' % e)
    except (KeyboardInterrupt, EOFError):
        print()
        say('STOPPED - you ended it.')
    return 1


if __name__ == '__main__':
    sys.exit(main())
