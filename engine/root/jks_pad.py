#!/usr/bin/env python3
"""Moonraker and JKS Deck on a rooted printer or pad that has neither, or only JKS Deck when Moonraker is there already
(a Sonic Pad on Creality's firmware). The root guide (tools/jks_root.py) sends this over
together with Moonraker itself and runs it. Nothing is compiled and nothing is downloaded on the printer.

    python3 jks_pad.py install --conf /usr/data/printer_data/config --uds /tmp/klippy_uds --service initd
    python3 jks_pad.py install-page --conf /mnt/UDISK/printer_config --port 7125 --service procd     (only JKS Deck)
    python3 jks_pad.py remove  --conf /usr/data/printer_data/config --service initd
    python3 jks_pad.py run     --data /usr/data/printer_data        (what the service does)
    python3 jks_pad.py page    --conf /mnt/UDISK/printer_config --port 7125                          (the same, only JKS Deck)

install starts it, looks if Moonraker really talks to Klipper, and takes everything out again when it does not.
remove leaves moonraker.conf and Moonraker's own data (history, settings).

STATUS: tested with the real Moonraker on a PC with Python 3.8, not on a real printer or pad yet.
"""
import argparse
import http.server
import json
import mimetypes
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SYS = os.environ.get('JKS_SYSROOT', '')         # only for the tests: a folder that plays the printer's /
OWN = ('database', 'certs', 'comms', 'misc', 'systemd', 'moonraker.asvc', '.moonraker.uuid', 'logs/moonraker.log', 'logs',
       'config/.moonraker.conf.bkp')
CONF = '''# Moonraker, put here by the JKS root guide. Yours to change; JKS does not touch it again.
[server]
host: 0.0.0.0
port: %(port)d
klippy_uds_address: %(uds)s

[machine]
provider: none
validate_service: False

# who may use it without a login: the home network
[authorization]
cors_domains:
    *.local
    *.lan
    *://*.local:*
trusted_clients:
    10.0.0.0/8
    127.0.0.0/8
    169.254.0.0/16
    172.16.0.0/12
    192.168.0.0/16
    FE80::/10
    ::1/128

[octoprint_compat]

[history]
'''
INITD = '''#!/bin/sh
# %(what)s, put here by the JKS root guide. Take it out with: %(py)s %(here)s/jks_pad.py remove
PIDFILE=/var/run/jks_pad.pid
running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }
case "$1" in
    start)
        if running; then echo "jks_pad is already running"; exit 0; fi
        %(run)s </dev/null >/dev/null 2>&1 &
        echo $! > "$PIDFILE" ;;
    stop) if running; then kill "$(cat "$PIDFILE")"; fi; rm -f "$PIDFILE" ;;
    restart|reload) "$0" stop; sleep 3; "$0" start ;;
    status) if running; then echo running; else echo stopped; exit 1; fi ;;
    *) echo "Usage: $0 {start|stop|restart|status}"; exit 1 ;;
esac
'''
PROCD = '''#!/bin/sh /etc/rc.common
# %(what)s, put here by the JKS root guide. Take it out with: %(py)s %(here)s/jks_pad.py remove
START=98
STOP=11
USE_PROCD=1
start_service() {
    procd_open_instance
    procd_set_param command %(run)s
    procd_set_param respawn 3600 10 0
    procd_close_instance
}
'''
UNIT = '''# %(what)s, put here by the JKS root guide. Take it out with: %(py)s %(here)s/jks_pad.py remove
[Unit]
Description=%(what)s
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=%(run)s
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
'''
SERVICES = {'initd': ('/etc/init.d/S98jks_pad', INITD), 'procd': ('/etc/init.d/jks_pad', PROCD), 'systemd': ('/etc/systemd/system/jks-pad.service', UNIT)}


def say(msg):
    print('JKS: ' + msg)
    sys.stdout.flush()


class Stop(Exception):
    pass


# ---------------------------------------------------------------- the service
def moon_env():
    """Moonraker's packages, and stand-ins for the ones that have to be compiled."""
    env = dict(os.environ)
    paths = [os.path.join(HERE, 'moonraker'), os.path.join(HERE, 'stand_ins'), os.path.join(HERE, 'site')]
    if subprocess.call([sys.executable, '-c', 'import PIL.Image'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
        paths.append(os.path.join(HERE, 'stand_ins', 'last'))
    env['PYTHONPATH'] = os.pathsep.join(paths)
    env.pop('PYTHONHOME', None)
    return env


class Deck(http.server.BaseHTTPRequestHandler):
    """JKS Deck is a folder of plain files, so this only hands those out. The page talks to Moonraker by itself."""
    root = ''
    port = 7125
    protocol_version = 'HTTP/1.1'
    timeout = 30

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        if '\0' in path:
            return self.answer(404, b'')
        full = os.path.realpath(os.path.join(self.root, path.lstrip('/')))
        if not (full + os.sep).startswith(self.root + os.sep):
            return self.answer(404, b'')
        if not os.path.isfile(full):
            if '.' in os.path.basename(path):
                return self.answer(404, b'')
            full = os.path.join(self.root, 'index.html')            # its own pages, like /slice
        name = os.path.basename(full)
        with open(full, 'rb') as f:
            data = f.read()
        if name == 'config.json':
            # the page is on another port than Moonraker
            data = json.dumps(dict(json.loads(data.decode('utf-8')), port=self.port)).encode()
        kind = {'.js': 'text/javascript', '.webmanifest': 'application/manifest+json', '.wasm': 'application/wasm',
                '.woff2': 'font/woff2'}.get(os.path.splitext(name)[1]) or mimetypes.guess_type(name)[0] or 'application/octet-stream'
        keep = '/assets/' in path
        self.answer(200, data, kind, 'max-age=31536000, immutable' if keep else 'no-cache')

    def answer(self, code, data, kind='text/plain', cache='no-cache'):
        self.send_response(code)
        for k, v in (('Content-Type', kind), ('Content-Length', str(len(data))), ('Cache-Control', cache), ('X-Content-Type-Options', 'nosniff')):
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)


class DeckServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass                                            # a browser that hung up


def port_of(conf, other=7125):
    """The port in moonraker.conf, so changing it there is enough. other: when that file is not in this folder."""
    on = False
    try:
        with open(os.path.join(conf, 'moonraker.conf'), encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.split('#')[0].strip()
                if line.startswith('['):
                    on = line == '[server]'
                k, _, v = line.replace('=', ':', 1).partition(':')
                if on and k.strip() == 'port' and v.strip().isdigit():
                    return int(v)
    except OSError:
        pass
    return other


def run_page(a):
    """Only JKS Deck. Moonraker belongs to the printer, so nothing here touches it."""
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    Deck.root, Deck.port = os.path.realpath(os.path.join(HERE, 'deck')), port_of(a.conf, a.port)
    try:
        server = DeckServer(('0.0.0.0', a.deck_port), Deck)
    except OSError as e:
        raise Stop('JKS Deck has no port: %s' % e)
    server.serve_forever()


def run(a):
    child, going = [None], [True]

    def end(*_):
        going[0] = False
        if child[0] and child[0].poll() is None:
            child[0].terminate()

    signal.signal(signal.SIGTERM, end)
    signal.signal(signal.SIGINT, end)
    Deck.root, Deck.port = os.path.realpath(os.path.join(HERE, 'deck')), port_of(os.path.join(a.data, 'config'))
    if os.path.isfile(Deck.root + '/index.html'):
        try:
            threading.Thread(target=DeckServer(('0.0.0.0', a.deck_port), Deck).serve_forever, daemon=True).start()
        except OSError as e:
            print('JKS Deck has no port: %s' % e)       # Moonraker goes on without the page
    env = moon_env()
    while going[0]:
        t = time.time()
        child[0] = subprocess.Popen([sys.executable, '-m', 'moonraker', '-d', a.data], env=env, cwd=HERE)
        if not going[0]:                                # told to stop just before it was there
            child[0].terminate()
        while child[0].poll() is None:
            time.sleep(0.5)
        for _ in range(0 if time.time() - t > 60 else 20):
            if going[0]:
                time.sleep(0.5)
    return 0


# ---------------------------------------------------------------- putting it in and taking it out
def free_port(port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(('0.0.0.0', port))
            return True
        except OSError:
            return False


def service(kind, what):
    """start, stop, enable or disable the service."""
    path = SYS + SERVICES[kind][0]
    if kind == 'systemd':
        cmds = {'start': [['systemctl', 'daemon-reload'], ['systemctl', 'start', 'jks-pad']], 'stop': [['systemctl', 'stop', 'jks-pad']],
                'enable': [['systemctl', 'enable', 'jks-pad']], 'disable': [['systemctl', 'disable', 'jks-pad']]}[what]
    elif kind == 'procd' or what in ('start', 'stop'):
        cmds = [[path, what]]
    else:
        return
    for c in cmds:
        subprocess.call(c, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get(port, path):
    try:
        with urllib.request.urlopen('http://127.0.0.1:%d%s' % (port, path), timeout=5) as f:
            return json.loads(f.read().decode('utf-8'))['result']
    except (OSError, ValueError, KeyError, TypeError):
        return None


def take_out(kind, path):
    if os.path.exists(path):
        service(kind, 'stop')
        service(kind, 'disable')
        os.remove(path)
        if kind == 'systemd':
            subprocess.call(['systemctl', 'daemon-reload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def install(a):
    conf = os.path.realpath(a.conf)
    data = os.path.dirname(a.conf.rstrip('/'))
    path, text = SYS + SERVICES[a.service][0], SERVICES[a.service][1]
    if os.path.basename(a.conf.rstrip('/')) != 'config' or not os.path.isfile(conf + '/printer.cfg'):
        raise Stop('Moonraker wants printer.cfg in a folder called config, and here it is in %s.' % a.conf)
    if os.path.exists(conf + '/moonraker.conf'):
        raise Stop('there is a moonraker.conf already, so somebody put Moonraker here before.')
    if os.path.exists(path):
        raise Stop('%s is there already.' % path)
    if ' ' in HERE + data:
        raise Stop('a folder name with a space in it does not work here.')
    for p in (a.port, a.deck_port):
        if not free_port(p):
            raise Stop('something else uses port %d already.' % p)
    r = subprocess.run([sys.executable, '-c', 'import sys, sqlite3, ssl; assert sys.version_info >= (3, 8), "Python is older than 3.8"\n'
                        'import moonraker.server, moonraker.components.application, moonraker.components.authorization, '
                        'moonraker.components.dbus_manager, moonraker.components.machine, moonraker.components.file_manager.metadata'],
                       env=moon_env(), cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode:
        raise Stop("this printer's Python can't run Moonraker: %s" % (r.stdout.decode('utf-8', 'replace').strip().splitlines() or ['?'])[-1])
    new = [n for n in OWN if not os.path.lexists(os.path.join(data, n))]
    why = 'it was stopped'
    try:
        with open(conf + '/moonraker.conf', 'w') as f:
            f.write(CONF % {'port': a.port, 'uds': a.uds})
        words = {'what': 'Moonraker and JKS Deck', 'py': sys.executable, 'here': HERE, 'run': '%s %s/jks_pad.py run --data %s --deck-port %d' % (sys.executable, HERE, data, a.deck_port)}
        with open(path, 'w') as f:
            f.write(text % words)
        os.chmod(path, 0o644 if a.service == 'systemd' else 0o755)
        say('starting Moonraker, the first time takes a while...')
        service(a.service, 'start')
        end, info = time.time() + a.wait, None
        while time.time() < end:
            info = get(a.port, '/server/info')
            if info and info.get('klippy_connected'):
                break
            time.sleep(2)
        if not info:
            why = 'Moonraker did not start within %d seconds' % a.wait
        elif not info.get('klippy_connected'):
            why = 'Moonraker runs but gets no answer from Klipper on %s' % a.uds
        elif info.get('failed_components'):
            why = 'Moonraker could not load: %s' % ', '.join(info['failed_components'])
        else:
            why = ''
            service(a.service, 'enable')
            say('Moonraker runs on port %d and talks to Klipper.' % a.port)
            if os.path.isfile(HERE + '/deck/index.html'):
                say('JKS Deck is on port %d.' % a.deck_port)
    except OSError as e:
        why = str(e)
    finally:
        if why:
            log = ''
            try:
                with open(os.path.join(data, 'logs', 'moonraker.log'), encoding='utf-8', errors='replace') as f:
                    log = ' | '.join([x.strip() for x in f if 'Error' in x or 'error' in x][-3:])[:400]
            except OSError:
                pass
            take_out(a.service, path)
            time.sleep(3)
            for p in [conf + '/moonraker.conf'] + [os.path.join(data, n) for n in new]:
                # only what was not there before
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p, True)
                elif os.path.lexists(p):
                    os.remove(p)
    if why:
        raise Stop('%s. Everything it added is taken out again.%s' % (why, ' From its log: ' + log if log else ''))


def install_page(a):
    conf = a.conf.rstrip('/')
    path, text = SYS + SERVICES[a.service][0], SERVICES[a.service][1]
    if not os.path.isfile(HERE + '/deck/index.html'):
        raise Stop('there is no JKS Deck in %s/deck.' % HERE)
    if not os.path.isfile(conf + '/printer.cfg'):
        raise Stop('there is no printer.cfg in %s.' % a.conf)
    if os.path.exists(path):
        raise Stop('%s is there already.' % path)
    if ' ' in HERE + conf:
        raise Stop('a folder name with a space in it does not work here.')
    port = port_of(conf, a.port)
    if get(port, '/server/info') is None:
        raise Stop('Moonraker does not answer on port %d.' % port)
    if not free_port(a.deck_port):
        raise Stop('something else uses port %d already.' % a.deck_port)
    why = 'it was stopped'
    try:
        with open(path, 'w') as f:
            f.write(text % {'what': 'JKS Deck', 'py': sys.executable, 'here': HERE, 'run': '%s %s/jks_pad.py page --conf %s --port %d --deck-port %d'
                            % (sys.executable, HERE, conf, a.port, a.deck_port)})
        os.chmod(path, 0o644 if a.service == 'systemd' else 0o755)
        service(a.service, 'start')
        end, why = time.time() + min(a.wait, 30), 'JKS Deck did not start'
        while why and time.time() < end:
            try:
                with urllib.request.urlopen('http://127.0.0.1:%d/config.json' % a.deck_port, timeout=5) as f:
                    if json.loads(f.read().decode('utf-8')).get('port') == port:
                        why = ''
            except (OSError, ValueError):
                time.sleep(1)
        if not why:
            service(a.service, 'enable')
            say('JKS Deck is on port %d. It uses the Moonraker that was there, on port %d.' % (a.deck_port, port))
    except OSError as e:
        why = str(e)
    finally:
        if why:
            take_out(a.service, path)
    if why:
        raise Stop('%s. It is taken out again.' % why)


def remove(a):
    path = SYS + SERVICES[a.service][0]
    if not os.path.exists(path):
        raise Stop('there is no %s, so there is nothing to take out.' % path)
    with open(path) as f:
        only = 'jks_pad.py page ' in f.read()
    take_out(a.service, path)
    if only:
        say('JKS Deck is off. Moonraker was not touched. The files are still in %s.' % HERE)
    else:
        say('Moonraker and JKS Deck are off. Kept: moonraker.conf, the history, and the files in %s.' % HERE)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('what', choices=('install', 'install-page', 'remove', 'run', 'page'))
    ap.add_argument('--conf', default='')
    ap.add_argument('--data', default='')
    ap.add_argument('--uds', default='')
    ap.add_argument('--service', default='initd', choices=sorted(SERVICES))
    ap.add_argument('--port', type=int, default=7125)
    ap.add_argument('--deck-port', type=int, default=7140)
    ap.add_argument('--wait', type=int, default=120)
    a = ap.parse_args()
    try:
        return {'install': install, 'install-page': install_page, 'remove': remove, 'run': run, 'page': run_page}[a.what](a) or 0
    except Stop as e:
        say('STOPPED - %s' % e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
