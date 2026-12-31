#!/usr/bin/env python3
"""Gets Moonraker and the packages it needs onto your PC and packs them for a printer that has no compiler and maybe no
internet. Used by jks_root.py. Everything comes from GitHub and PyPI, at one fixed version, and is only used when its
checksum is the one written here.

Moonraker 0.10.0 is the last one that runs on the old Python (3.8) these printers have."""
import hashlib
import io
import os
import re
import tarfile
import time
import urllib.request
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYPI = 'https://files.pythonhosted.org/packages/'
MOON = '16e530eb663218faa6ccd97ffb0583f1880e2983'
MOON_URL = 'https://github.com/Arksine/moonraker/archive/%s.zip' % MOON
MOON_SUM = 'd104b2e66818d4dee6e4f4eac33104accd3c203e91dd7819d7a26e5790e44dc9'     # over the files, because GitHub may pack them differently one day
# where it is, its checksum, the folders to take from it ('' = all of it)
PARTS = [
    ('59/45/a0daf161f7d6f36c3ea5fc0c2de619746cc3dd4c76402e9db545bd920f63/tornado-6.4.2.tar.gz', '92bad5b4746e9879fd7bf1eb21dce4e3fc5128d71601f80005afa39237ad620b', 'tornado-6.4.2/tornado/'),
    ('87/5b/aae44c6655f3801e81aa3eef09dbbf012431987ba564d7231722f68df02d/MarkupSafe-2.1.5.tar.gz', 'd283d37a890ba4c1ae73ffadf8046435c76e7bc2247bbb63c00bd1a709c6544b', 'MarkupSafe-2.1.5/src/markupsafe/'),
    ('62/a1/3d680cbfd5f4b8f15abc1d571870c5fc3e594bb582bc3b64ea099db13e56/jinja2-3.1.6-py3-none-any.whl', '85ece4451f492d0c13c5dd7c13a64681a86afae63a5f347908daf103ce6d2f67', ''),
    ('12/b3/231ffd4ab1fc9d679809f356cebee130ac7daa00d6d6f3206dd4fd137e9e/distro-1.9.0-py3-none-any.whl', '7bffd925d65168f85027d8da9af6bddab658135b840670a223589bc0c8ef02b2', ''),
    ('e3/86/8be1ac7e90f80b413e81f1e235148e8db771218886a2353392f02da01be3/inotify_simple-2.0.1-py3-none-any.whl', 'e5da495f2064889f8e68b67f9358b0d102e03b783c2d42e5b8e132ab859a5d8a', ''),
    ('1f/91/b04e2dca706bddcd419352b5f623e8860c04adf2dd6ceef6116df4de4f6a/dbus_fast-2.24.4.tar.gz', '58f97e8342d6cd11ebb2c8ac959c5bb342eb83e29180528690b323a5a5def41c', 'dbus_fast-2.24.4/src/dbus_fast/'),
    ('a0/d9/a1e041c5e7caa9a05c925f4bdbdfb7f006d1f74996af53467bc394c97be7/importlib_metadata-8.5.0-py3-none-any.whl', '45e54197d28b7a7f1559e60b95e7c567032b602131fbd588f1497f47880aa68b', ''),
    ('62/8b/5ba542fa83c90e09eac972fc9baca7a88e7e7ca4b221a89251954019308b/zipp-3.20.2-py3-none-any.whl', 'a817ac80d6cf4b23bf7f2828b7cabf326f15a001bea8b1f9b49631780ba28350', ''),
    ('32/24/498d0e7fffbe3da1b2d1495f5b901a34768cb3d55e74da862635757139be/preprocess_cancellation-0.2.1-py3-none-any.whl', '1b7e7f63057d09d3f85bd545c28700afdadc350be3380a1f7e5ff9f4cefea129', ''),
    ('0d/e4/2a744dd9e3be04a0c0907414e2a01a7c88bb3915cbe3c8cc06e209f59c30/pyserial-3.4-py2.py3-none-any.whl', 'e0770fadba80c31013896c7e6ef703f72e7834965954a78e71a3049488d4d7d8', ''),
    ('c4/cb/00451c3cf31790287768bb12c6bec834f5d292eaf3022afc88e14b8afc94/paho_mqtt-2.1.0-py3-none-any.whl', '6db9ba9b34ed5bc6b6e3812718c7e06e2fd7444540df2455d2c51bd58808feee', ''),
    ('a7/fa/e01228c2938de91d47b307831c62ab9e4001e747789d0b05baf779a6488c/async_timeout-4.0.3-py3-none-any.whl', '7405140ff1230c310e51dc27b3145b9092d659ce68ff733fb0cefe3ee42be028', ''),
]


class Stop(Exception):
    pass


def cache_dir():
    return os.environ.get('JKS_PARTS') or os.path.join(os.path.expanduser('~'), '.cache', 'jks-root')


def fetch(url, sha=''):
    path = os.path.join(cache_dir(), hashlib.sha256(url.encode()).hexdigest()[:16] + '-' + url.rsplit('/', 1)[1])
    if os.path.isfile(path):
        with open(path, 'rb') as f:
            data = f.read()
        if not sha or hashlib.sha256(data).hexdigest() == sha:
            return data
    for n in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as f:
                data = f.read()
            break
        except OSError as e:
            if n == 2:
                raise Stop('could not get %s (%s)' % (url, e))
            time.sleep(2)
    if sha and hashlib.sha256(data).hexdigest() != sha:
        raise Stop('%s is not the file it should be, so it was not used.' % url)
    os.makedirs(cache_dir(), exist_ok=True)
    with open(path + '.part', 'wb') as f:
        f.write(data)
    os.replace(path + '.part', path)
    return data


def files_in(data, name):
    """{path: bytes} of a zip, wheel or tar.gz."""
    if name.endswith('.tar.gz'):
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as t:
            return {m.name: t.extractfile(m).read() for m in t if m.isfile()}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}


def safe(name):
    return bool(re.match(r'^[\w.+@ -]+(/[\w.+@ -]+)*$', name)) and '..' not in name.split('/')


def moon_files():
    got = files_in(fetch(MOON_URL), '.zip')
    out = {k.split('/', 1)[1]: v for k, v in got.items() if k.split('/', 1)[1].startswith('moonraker/')}
    total = hashlib.sha256(''.join('%s %s\n' % (k, hashlib.sha256(out[k]).hexdigest()) for k in sorted(out)).encode()).hexdigest()
    if total != MOON_SUM:
        raise Stop('Moonraker from GitHub is not the version it should be, so it was not used.')
    return out


def site_files():
    out = {}
    for url, sha, take in PARTS:
        for k, v in files_in(fetch(PYPI + url, sha), url).items():
            if take and not k.startswith(take):
                continue
            k = k[len(take.rsplit('/', 2)[0]) + 1:] if take else k
            if not k.endswith(('.c', '.pyx', '.pyi', '.pxd', '.so')) and '/test/' not in k and '.data/' not in k:
                out[k] = v
    return out


def deck_file():
    """The JKS Deck zip: your own in this folder or next to it, or else the one that comes with JKS."""
    for d in (REPO, os.path.dirname(REPO), os.path.join(REPO, 'deck')):
        p = os.path.join(d, 'jks-deck.zip')
        if os.path.isfile(p):
            return p
    return ''


def pack(deck='', moon=True):
    """Everything for the printer's jks-pad folder as a tar.gz. moon=False: only the page, nothing is downloaded."""
    files = {}
    if moon:
        files = {'moonraker/' + k: v for k, v in moon_files().items()}
        files.update(('site/' + k, v) for k, v in site_files().items())
    root = os.path.join(REPO, 'engine', 'root')
    for d, _, fs in os.walk(os.path.join(root, 'stand_ins')) if moon else ():
        for f in fs:
            if f.endswith('.py'):
                with open(os.path.join(d, f), 'rb') as h:
                    files[os.path.relpath(os.path.join(d, f), root).replace(os.sep, '/')] = h.read().replace(b'\r\n', b'\n')
    with open(os.path.join(root, 'jks_pad.py'), 'rb') as h:
        files['jks_pad.py'] = h.read().replace(b'\r\n', b'\n')
    if deck:
        try:
            with open(deck, 'rb') as h:
                page = files_in(h.read(), '.zip')
        except (OSError, zipfile.BadZipFile) as e:
            raise Stop("can't read %s (%s)" % (deck, e))
        if 'index.html' not in page or 'config.json' not in page:
            raise Stop('%s is not JKS Deck (no index.html and config.json in it).' % deck)
        files.update(('deck/' + k, v) for k, v in page.items())
    bad = [k for k in files if not safe(k)]
    if bad:
        raise Stop('a file with a strange name (%s), so nothing was used.' % bad[0])
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz', format=tarfile.GNU_FORMAT) as t:
        for k in sorted(files):
            info = tarfile.TarInfo(k)
            info.size, info.mode, info.mtime = len(files[k]), 0o644, int(time.time())
            t.addfile(info, io.BytesIO(files[k]))
    return buf.getvalue()
