#!/usr/bin/env python3
"""Fills in a fresh jks_user_config.cfg for this printer, so nobody has to. Used by the installers, only on a copy they just made.

    python3 jks_fill_user.py CONFIG_FOLDER NEW_FILE [FOLDER THAT PLAYS / IN THE TESTS]

- turns [save_variables] on with the right path, when printer.cfg has none
- adds [pause_resume], [exclude_object] and [respond] when they are missing and this Klipper knows them
"""
import glob
import os
import re
import sys


def sections(path, seen):
    """Every section Klipper would read from here, [include] lines followed."""
    path = os.path.realpath(path)
    if path in seen or not os.path.isfile(path):
        return set()
    seen.add(path)
    out = set()
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = re.match(r'\[([^\]]+)\]', line)
            if not m:
                continue
            name = m.group(1).strip()
            if name.startswith('include '):
                # Klipper looks next to the file as it is named, and jks_user/ is not there yet
                for p in sorted(glob.glob(os.path.join(os.path.dirname(path), name[8:].strip()))):
                    out |= sections(p, seen)
            else:
                out.add(name.split()[0])
    return out


def klipper_extras(root):
    """The extras folder of the Klipper that runs here, or ''."""
    for p in glob.glob(root + '/proc/[0-9]*/cmdline'):
        try:
            with open(p, 'rb') as f:
                words = f.read().decode('utf-8', 'replace').split('\0')
        except OSError:
            continue
        for w in words:
            if w.endswith('/klippy.py') and os.path.isdir(root + os.path.dirname(w) + '/extras'):
                return root + os.path.dirname(w) + '/extras'
    return ''


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    conf, new, root = sys.argv[1].rstrip('/'), sys.argv[2], (sys.argv[3:] or [''])[0]
    if not os.path.isfile(conf + '/printer.cfg'):
        return 0
    have = sections(conf + '/printer.cfg', set())
    with open(new, encoding='utf-8', newline='') as f:
        text = f.read()
    did = []
    if 'save_variables' not in have:
        shown = conf[len(root):] if root and conf.startswith(root) else conf
        text, n = re.subn(r'(?m)^#\[save_variables\](\r?\n)#filename:[^\r\n]*',
                          lambda m: '[save_variables]%sfilename: %s/jks_user/jks_variables.cfg' % (m.group(1), shown), text)
        did += ['save_variables'] * n
    extras = klipper_extras(root)
    more = [s for s in ('pause_resume', 'exclude_object', 'respond') if s not in have and extras and os.path.isfile('%s/%s.py' % (extras, s))]
    if more:
        end = '\r\n' if '\r\n' in text else '\n'
        text = text.rstrip() + end * 2 + '# Put here by the JKS installer, because printer.cfg did not have them.' + end + end.join('[%s]' % s for s in more) + end
        did += more
    if did:
        with open(new, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        print('JKS: turned on in jks_user_config.cfg, because printer.cfg does not have them: ' + ', '.join('[%s]' % s for s in did))
    return 0


if __name__ == '__main__':
    sys.exit(main())
