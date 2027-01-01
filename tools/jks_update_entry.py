#!/usr/bin/env python3
"""Add or fix the [update_manager jks] block in moonraker.conf, so Mainsail / Fluidd
update JKS (macros and Engine) from GitHub with one click. Or the same for JKS Deck, which comes out of the
releases on GitHub, like Mainsail does.

    python3 jks_update_entry.py CONF REPO [SERVICE...]
    python3 jks_update_entry.py CONF --deck FOLDER

SERVICE is what Moonraker restarts after an update: klipper (the macros). Moonraker only
accepts klipper, moonraker or the entry's own name there, so anything else (jks-engine) is
left out: JKS Engine restarts itself when an update changes its code.
An older [update_manager jks-engine] block from the Engine installer is renamed to jks,
so there is only one entry for the one repo. When both are there, the old one goes.
Prints what it did. Keeps a backup, and never writes over an earlier one.
"""
import os
import re
import shutil
import subprocess
import sys
import time


def git(repo, *args, default=''):
    try:
        return subprocess.check_output(['git', '-C', repo] + list(args),
                                       stderr=subprocess.DEVNULL, text=True).strip() or default
    except Exception:
        return default


ALLOWED = ('klipper', 'moonraker', 'jks')   # what Moonraker allows for [update_manager jks]


def header(line):
    """'jks' or 'jks-engine' when this line starts one of our blocks."""
    mo = re.match(r'^\[update_manager\s+(jks|jks-engine)\s*\]\s*([#;].*)?$', line.strip())
    return mo.group(1) if mo else ''


def drop_old(lines):
    """Take [update_manager jks-engine] out when [update_manager jks] is there too. Notes above the next block stay."""
    if not {'jks', 'jks-engine'} <= {header(l) for l in lines}:
        return lines, False
    out, i = [], 0
    while i < len(lines):
        if header(lines[i]) != 'jks-engine':
            out.append(lines[i])
            i += 1
            continue
        i += 1
        end = last = i
        while end < len(lines) and not lines[end].strip().startswith('['):
            end += 1
            if lines[end - 1].strip() and not lines[end - 1].strip().startswith(('#', ';')):
                last = end
        i = last
    return out, True


def read(conf):
    if not os.path.exists(conf):
        return ''
    with open(conf, encoding='utf-8', errors='surrogateescape') as f:
        return f.read()


def deck(conf, folder):
    """[update_manager jks-deck]. One that is there stays as it is, only a wrong folder is put right."""
    text = read(conf)
    lines = text.split('\n')
    at = next((i for i, l in enumerate(lines) if re.match(r'^\[update_manager\s+jks-deck\s*\]', l.strip())), None)
    if at is None:
        new = text.rstrip('\n') + '\n' + '\n'.join([
            '', '[update_manager jks-deck]', 'type: web', 'channel: stable', 'repo: itsJaCaL/JaCaL-Klipper-Suite',
            'path: ' + folder, 'persistent_files:', '    config.json', 'info_tags:', '    desc=JKS Deck', ''])
        return save(conf, new, 'added [update_manager jks-deck], so JKS Deck has its own Update button')
    for i in range(at + 1, len(lines)):
        if lines[i].startswith('['):
            break
        mo = re.match(r'^path\s*[:=]\s*(.*?)\s*$', lines[i])
        if mo and os.path.realpath(os.path.expanduser(mo.group(1))) != os.path.realpath(folder):
            lines[i] = 'path: ' + folder
            return save(conf, '\n'.join(lines), 'put the folder of JKS Deck right in [update_manager jks-deck]')
    print('moonraker.conf already has [update_manager jks-deck].')
    return 0


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    if sys.argv[2] == '--deck':
        return deck(sys.argv[1], os.path.abspath(sys.argv[3]))
    conf, repo = sys.argv[1], os.path.abspath(sys.argv[2])
    want = [s for s in sys.argv[3:] if s in ALLOWED]
    text = read(conf)
    lines, dropped = drop_old(text.split('\n'))
    start = None
    for i, l in enumerate(lines):
        if header(l):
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
                # the list can go on over indented lines
                while j + 1 < len(body) and re.match(r'^\s+[^\s#;]', body[j + 1]):
                    have += body.pop(j + 1).split()
                break
        services = [s for s in have if s in ALLOWED] + [s for s in want if s not in have]
        services = list(dict.fromkeys(services))
        if mi is None:
            if services:
                at = max([j + 1 for j, l in enumerate(body) if l.strip() and not l.strip().startswith(('#', ';'))] or [0])
                body.insert(at, 'managed_services: ' + ' '.join(services))
        elif services:
            body[mi] = 'managed_services: ' + ' '.join(services)
        else:
            del body[mi]
        old = '[update_manager %s]' % header(lines[start])
        lines = lines[:start] + ['[update_manager jks]'] + body + lines[end:]
        new = '\n'.join(lines)
        restarts = 'restarts %s after an update' % (' '.join(services) or 'nothing')
        if old == '[update_manager jks]':
            what = 'updated [update_manager jks], which now %s' % restarts
        else:
            what = 'renamed %s to [update_manager jks], which now %s' % (old, restarts)
        if dropped:
            what += '. The old [update_manager jks-engine] is taken out'
        if new == text:
            print('moonraker.conf already has [update_manager jks] for %s.' % (' '.join(services) or 'JKS'))
            return 0
    return save(conf, new, what)


def save(conf, new, what):
    backup = ''
    if os.path.exists(conf):
        save = conf + '.jks-backup'
        if os.path.exists(save):                    # the first one is the original, keep it
            save += time.strftime('-%Y%m%d-%H%M%S')
        shutil.copy(conf, save)
        backup = ' Old copy saved as %s.' % os.path.basename(save)
    # all or nothing: with half a moonraker.conf (power off, disk full) Moonraker would not start at all
    real = os.path.realpath(conf)
    part = real + '.jks-new'
    try:
        with open(part, 'w', encoding='utf-8', errors='surrogateescape') as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(real):
            shutil.copymode(real, part)
            if hasattr(os, 'chown'):
                was = os.stat(real)
                try:
                    os.chown(part, was.st_uid, was.st_gid)
                except OSError:
                    pass
        os.replace(part, real)
    except OSError as e:
        if os.path.exists(part):
            os.remove(part)
        print('moonraker.conf is left as it was: %s. Make some room, then run this again.' % e)
        return 1
    print('moonraker.conf: %s.%s Restart Moonraker to see it.' % (what, backup))
    return 0


if __name__ == '__main__':
    sys.exit(main())
