#!/usr/bin/env python3
"""Attacks install.sh, engine/install.sh and the moonraker.conf entry: the power goes off after every single command, the
disk is full after every few bytes, and then the user simply runs it again. Linux (or WSL) only. Everything happens in a
temp folder, and sudo, systemctl, crontab, pkill and curl are made-up ones that only write down what they were asked.

    python3 tools/check_install.py [folder of another JKS]
"""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

REPO = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
CONF = '[server]\nhost: 0.0.0.0\n\n' + ''.join('# my note %d, which must never get lost\n' % i for i in range(120)) + '[authorization]\ntrusted_clients:\n    127.0.0.1\n'
CONF += '#' * (10 * 512 - 2 - len(CONF)) + '\n'           # its backup just fits on the disk, the new one with our lines in it does not
FAKE = {
    'id': 'echo 1000',
    'sudo': 'case "$1" in tee) cat > "$FAKE/unit";; *) echo "sudo $*" >> "$FAKE/log";; esac',
    'systemctl': 'echo "systemctl $*" >> "$FAKE/log"',
    'pkill': 'echo "pkill $*" >> "$FAKE/log"',
    'curl': 'echo klippy_state',
    'nohup': 'echo "nohup $*" >> "$FAKE/log"',
    'crontab': 'if [ "$1" = -l ]; then [ -f "$FAKE/cron" ] && cat "$FAKE/cron" || { echo "no crontab" >&2; exit 1; }; else cat > "$FAKE/cron.new" && mv "$FAKE/cron.new" "$FAKE/cron"; fi',
}
bad, checks = [], 0


def check(ok, what):
    global checks
    checks += 1
    if not ok:
        bad.append(what)


class Host:
    """A made-up printer with an earlier JKS on it."""
    def __init__(self, base, systemd=True, old='', cron=None, cfg=None):
        self.dir = d = tempfile.mkdtemp(dir=base)
        self.repo, self.data, self.fake = d + '/JKS', d + '/printer_data', d + '/fake'
        self.conf = self.data + '/config'
        os.makedirs(self.repo + '/engine')
        for f in ('jks', 'jks_user', 'tools/jks_update_entry.py', 'tools/jks_fill_user.py', 'install.sh', 'engine/install.sh', 'engine/jks_engine.py'):
            os.makedirs(os.path.dirname(self.repo + '/' + f), exist_ok=True)
            (shutil.copytree if os.path.isdir(REPO + '/' + f) else shutil.copy)(REPO + '/' + f, self.repo + '/' + f)
        os.makedirs(self.repo + '/test_files')
        os.makedirs(self.repo + '/.git')
        for f in ('config', 'gcodes', 'logs'):
            os.makedirs(self.data + '/' + f)
        os.makedirs(self.fake + '/bin')
        self.write(self.conf + '/moonraker.conf', CONF)
        self.write(self.conf + '/printer.cfg', '[include jks/jks_loader.cfg]\n[printer]\nkinematics: corexy\n')
        self.write(self.data + '/moonraker.asvc', 'klipper_mcu\nmoonraker\n')
        if old == 'copied':                     # uploaded by hand, with something of the user's own in it
            shutil.copytree(REPO + '/jks', self.conf + '/jks')
            self.write(self.conf + '/jks/mine.cfg', '# mine\n')
        elif old == 'link':
            os.symlink(self.repo + '/jks', self.conf + '/jks')
        if cron is not None:
            self.write(self.fake + '/cron', cron)
        if cfg:
            self.write(self.repo + '/engine/jks_engine.cfg', cfg)
        for name, what in FAKE.items():
            self.write(self.fake + '/bin/' + name, '#!/bin/sh\n' + what + '\n')
            os.chmod(self.fake + '/bin/' + name, 0o755)
        if systemd:
            os.makedirs(self.fake + '/systemd')
        s = self.read(self.repo + '/engine/install.sh')
        assert '/run/systemd/system' in s
        self.write(self.repo + '/engine/install.sh', s.replace('/run/systemd/system', self.fake + '/systemd'))
        self.write(self.fake + '/stop.sh', 'N=0\nset -T\ntrap \'N=$((N+1)); if [ $N -gt $STOP_AT ] && [ $BASHPID = $$ ]; then kill -9 $$; fi\' DEBUG\n')

    @staticmethod
    def write(path, text):
        with open(path, 'w') as f:
            f.write(text)

    @staticmethod
    def read(path):
        if not os.path.isfile(path):
            return None
        with open(path, errors='replace') as f:
            return f.read()

    def run(self, script, stop=None, blocks=None):
        env = dict(os.environ, HOME=self.dir, FAKE=self.fake, PATH=self.fake + '/bin:' + os.environ['PATH'], PRINTER_DATA=self.data, USER='pi')
        cmd = ['bash', self.repo + '/' + script]
        if stop is not None:
            env.update(BASH_ENV=self.fake + '/stop.sh', STOP_AT=str(stop))
        if blocks is not None:
            cmd = ['sh', '-c', 'trap "" XFSZ; ulimit -f %d; exec bash "$0"' % blocks, self.repo + '/' + script]
        r = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=self.dir)
        self.out = r.stdout.decode(errors='replace')
        return r.returncode

    def state(self):
        """Everything that counts, with this host's own folder taken out."""
        out = {}
        for top in (self.conf, self.data + '/gcodes', self.repo + '/engine'):
            for at, dirs, files in os.walk(top):
                for f in files + dirs:
                    p = os.path.join(at, f)
                    k = os.path.relpath(p, self.dir)
                    if '.jks-backup' in k or 'jks.old-' in k:
                        continue
                    if os.path.islink(p):
                        out[k] = 'link ' + os.readlink(p).replace(self.dir, '')
                    elif os.path.isfile(p):
                        out[k] = self.read(p).replace(self.dir, '')
                    else:
                        out[k] = 'folder'
        out['cron'] = (self.read(self.fake + '/cron') or '').replace(self.dir, '')
        out['asvc'] = self.read(self.data + '/moonraker.asvc')
        return out

    def mine(self):
        """How many copies of the user's old jks folder there are."""
        return sum(os.path.isfile(self.conf + '/' + f + '/mine.cfg') for f in os.listdir(self.conf) if f.startswith('jks'))


KINDS = {
    'install.sh, fresh': ('install.sh', {}),
    'install.sh, old folder uploaded by hand': ('install.sh', {'old': 'copied'}),
    'install.sh, old folder is one link': ('install.sh', {'old': 'link'}),
    'Engine, systemd': ('engine/install.sh', {}),
    'Engine, crontab empty': ('engine/install.sh', {'systemd': False}),
    'Engine, crontab with more in it': ('engine/install.sh', {'systemd': False, 'cron': '0 3 * * * backup\n@reboot sleep 30; python3 /old/jks_engine.py --config x\n'}),
    'Engine, own settings': ('engine/install.sh', {'cfg': '[engine]\nbeat_seconds: 7\n[printer my]\nhost: 10.0.0.9\n'}),
}


def same(host, want, what):
    got = host.state()
    diff = [k for k in set(got) | set(want) if got.get(k) != want.get(k)]
    check(not diff, '%s: afterwards different: %s' % (what, ['%s: %r, not %r' % (k, str(got.get(k))[:120], str(want.get(k))[:120]) for k in sorted(diff)[:3]]))


def attack(base, name, how, n, want):
    """One interrupted run, then a normal one."""
    script, kw = KINDS[name]
    h = Host(base, **kw)
    what = '%s, %s %d' % (name, how, n)
    rc = h.run(script, **{'stop' if how == 'power off after command' else 'blocks': n})
    now = h.read(h.conf + '/moonraker.conf')
    check(now in (CONF, want['printer_data/config/moonraker.conf'].replace('path: ', 'path: ' + h.dir) if want else CONF), '%s: moonraker.conf is damaged: %d of %d bytes' % (what, len(now or ''), len(CONF)))
    check(kw.get('old') != 'copied' or h.mine() == 1, '%s: %d copies of the old folder' % (what, h.mine()))
    first = h.out
    time.sleep(0)
    again = h.run(script)
    check(again == 0, '%s: running it again fails: %s' % (what, h.out[-300:]))
    same(h, want, what)
    check(kw.get('old') != 'copied' or h.mine() == 1, '%s: %d copies of the old folder at the end' % (what, h.mine()))
    shutil.rmtree(h.dir, True)
    return rc, first


def main():
    if not sys.platform.startswith('linux'):
        sys.exit('This one needs Linux (or WSL).')
    base = tempfile.mkdtemp(prefix='jksi')
    try:
        with ThreadPoolExecutor(8) as x:
            jobs = []
            for name, (script, kw) in KINDS.items():
                h = Host(base, **kw)
                rc = h.run(script)
                check(rc == 0, '%s: ends with %s: %s' % (name, rc, h.out[-300:]))
                want = h.state()
                mc = want['printer_data/config/moonraker.conf']
                check(mc.startswith(CONF.rstrip()) and mc.count('[update_manager jks]') == 1, '%s: moonraker.conf: %r' % (name, mc[-200:]))
                if script == 'install.sh':
                    check(os.path.isfile(h.conf + '/jks/jks_loader.cfg') and os.path.isfile(h.conf + '/jks_user/jks_user_config.cfg'), name + ': no loader or no jks_user')
                    check(kw.get('old') != 'copied' or h.mine() == 1, name + ': the old folder is gone')
                elif kw.get('systemd', True):
                    check('ExecStart=' in (h.read(h.fake + '/unit') or ''), name + ': no service')
                else:
                    cron = want['cron'].split('\n')
                    check(sum('jks_engine.py' in q for q in cron) == 1 and '/old/' not in want['cron'], '%s: crontab is %r' % (name, want['cron']))
                    check('cron' not in kw or '0 3 * * * backup' in cron, name + ": the user's own crontab line is gone")
                check('cfg' not in kw or want['JKS/engine/jks_engine.cfg'] == kw['cfg'], name + ': own Engine settings changed')
                rc = h.run(script)
                check(rc == 0, '%s, second time: ends with %s' % (name, rc))
                same(h, want, name + ', second time')
                shutil.rmtree(h.dir, True)
                steps = 0
                probe = Host(base, **kw)
                while steps < 400 and probe.run(script, stop=steps + 40) == -9:
                    steps += 40
                shutil.rmtree(probe.dir, True)
                jobs += [x.submit(attack, base, name, 'power off after command', n, want) for n in range(0, steps + 40)]
                jobs += [x.submit(attack, base, name, 'disk full after half KB', n, want) for n in range(0, 13)]
            cut = sum(j.result()[0] != 0 for j in jobs)
        check(cut > len(jobs) * 0.6, 'only %d of %d runs were really cut short' % (cut, len(jobs)))
    finally:
        shutil.rmtree(base, True)
    seen = {}
    for b in bad:
        seen.setdefault(b.split(': ', 1)[0].rsplit(' ', 1)[0] + b.split(': ', 1)[1][:60], []).append(b)
    for q in list(seen.values())[:25]:
        print('PROBLEM (%d times)' % len(q), q[0][:700])
    print('Installers: %d interrupted runs, %d checks, %d problems' % (len(jobs), checks, len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
