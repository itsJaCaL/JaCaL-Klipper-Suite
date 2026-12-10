#!/usr/bin/env python3
"""Add or fix the [update_manager jks] block in moonraker.conf, so Mainsail / Fluidd
update JKS (macros and Engine) from GitHub with one click.

    python3 jks_update_entry.py CONF REPO [SERVICE...]

SERVICE is what Moonraker restarts after an update: klipper (the macros). Moonraker only
accepts klipper, moonraker or the entry's own name there, so anything else (jks-engine) is
left out: JKS Engine restarts itself when an update changes its code.
An older [update_manager jks-engine] block from the Engine installer is renamed to jks,
so there is only one entry for the one repo. Prints what it did. Keeps a backup.
"""
import os
import re
import shutil
import subprocess
import sys


def git(repo, *args, default=''):
    try:
        return subprocess.check_output(['git', '-C', repo] + list(args),
                                       stderr=subprocess.DEVNULL, text=True).strip() or default
    except Exception:
        return default


ALLOWED = ('klipper', 'moonraker', 'jks')   # what Moonraker allows for [update_manager jks]


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    conf, repo = sys.argv[1], os.path.abspath(sys.argv[2])
    want = [s for s in sys.argv[3:] if s in ALLOWED]
    text = open(conf, encoding='utf-8').read() if os.path.exists(conf) else ''
    lines = text.split('\n')
    start = None
    for i, l in enumerate(lines):
        if re.match(r'^\[update_manager (jks|jks-engine)\]\s*$', l.strip()):
            start = i
            break
    if start is None:
        origin = git(repo, 'remote', 'get-url', 'origin', default='https://github.com/itsJaCaL/JaCaL-Klipper-Suite.git')
        branch = git(repo, 'rev-parse', '--abbrev-ref', 'HEAD', default='main')
        block = ['', '[update_manager jks]', 'type: git_repo', 'path: ' + repo, 'origin: ' + origin,
                 'primary_branch: ' + branch] + (['managed_services: ' + ' '.join(want)] if want else [])
        new = text.rstrip('\n') + '\n' + '\n'.join(block) + '\n'
        what = 'added [update_manager jks], which restarts %s after an update' % (' '.join(want) or 'nothing')
    else:
        end = start + 1
        while end < len(lines) and not lines[end].strip().startswith('['):
            end += 1
        body = lines[start + 1:end]
        have = []
        mi = None
        for j, l in enumerate(body):
            mo = re.match(r'^\s*managed_services\s*[:=]\s*(.*)$', l)
            if mo:
                mi = j
                have = mo.group(1).split()
        services = [s for s in have if s in ALLOWED] + [s for s in want if s not in have]
        if mi is None:
            if services:
                body.append('managed_services: ' + ' '.join(services))
        elif services:
            body[mi] = 'managed_services: ' + ' '.join(services)
        else:
            del body[mi]
        old = lines[start].strip()
        lines = lines[:start] + ['[update_manager jks]'] + body + lines[end:]
        new = '\n'.join(lines)
        restarts = 'restarts %s after an update' % (' '.join(services) or 'nothing')
        if old == '[update_manager jks]':
            what = 'updated [update_manager jks], which now %s' % restarts
        else:
            what = 'renamed %s to [update_manager jks], which now %s' % (old, restarts)
        if new == text:
            print('moonraker.conf already has [update_manager jks] for %s.' % (' '.join(services) or 'JKS'))
            return 0
    backup = ''
    if os.path.exists(conf):
        shutil.copy(conf, conf + '.jks-backup')
        backup = ' Old copy saved as moonraker.conf.jks-backup.'
    with open(conf, 'w', encoding='utf-8') as f:
        f.write(new)
    print('moonraker.conf: %s.%s Restart Moonraker to see it.' % (what, backup))
    return 0


if __name__ == '__main__':
    sys.exit(main())
