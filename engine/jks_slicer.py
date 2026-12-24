#!/usr/bin/env python3
"""The JKS little slicer: one small, single-colour STL or 3MF in, G-code for JKS out.

JKS Engine runs it when an STL or 3MF lands in the G-code or config folder. By hand, for a look:

    python3 jks_slicer.py part.stl part.gcode '{"material": "PLA"}'

It is meant for simple parts: walls, solid top and bottom, plain line infill, a brim when the part
needs one, supports where it hangs over nothing. No colours, no arranging, no painting on. It lays the part down the way it is
in the file, in the middle of the bed. It refuses what it can't do well and says why, instead of
guessing. For anything that matters use a real slicer.

Standard library only, Python 3.7 or newer, so it also runs on a Sonic Pad or a rooted printer.
"""
import base64
import gc
import io
import json
import math
import mmap
import os
import pickle
import random
import re
import select
import struct
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib

DEFAULTS = {'picture': True, 'label': False, 
    'material': 'PLA', 'nozzle': 0.4, 'nozzle_temp': 210, 'bed_temp': 60, 'chamber': 0, 'fan_min': 100, 'fan_max': 100,
    'max_flow': 10.0, 'retract': 0.8, 'retract_speed': 35, 'filament': 1.75, 'shrink': 100.0, 'elephant_foot': 0.0,
    'bridge_flow': 1.0, 'bridge_speed': 25, 'min_layer_time': 8, 'accel': 3000, 'scv': 5.0, 'cruise': 0.5, 'max_speed': 250, 'max_accel': None,
    'bed': [0, 0, 220, 220], 'round': False, 'height': 250, 'tool': None, 'nozzle_type': '',
    'layer': 0, 'walls': 3, 'infill': 0.15, 'bottom': 0.8, 'top': 1.0, 'brim': None, 'supports': True, 'side': 0, 'name': 'part.stl',
    'helpers': 0, 'sides': None, 'color': 'FFFFFF', 'copies': 1, 'scale': 100,
}
SPEED = {'outer': 50, 'thin': 40, 'inner': 90, 'solid': 90, 'sparse': 110, 'first': 25, 'travel': 150, 'brim': 25, 'support': 70, 'roof': 50}
MAX_SIZE = 500          # mm, each way. The bed is the real limit
MAX_TRIANGLES = 300000
MAX_BYTES = 40 * 1024 * 1024
MAX_COPIES = 50


class Progress:
    """How far it is, for the bar on the screen. steps is [(name, its share of the time)]."""

    def __init__(self):
        self.tell, self.last = None, -1
        self.steps = [('outlines', 1), ('rest', 9)]     # until the outlines are there, nobody knows better

    def at(self, step, part):
        if not self.tell:
            return
        before = 0
        for name, share in self.steps:
            if name == step:
                now = min(99, int(100 * (before + share * min(1.0, max(0.0, part))) / sum(q[1] for q in self.steps)))
                if now > self.last:                     # only forwards, and 100 is for when the file is there
                    self.last = now
                    self.tell(now)
                return
            before += share


class Refuse(Exception):
    """This part is not for the little slicer. The text says why, for a person."""
    resize = False              # another size would help


class WrongSize(Refuse):
    resize = True


# ---- reading the file

def read_stl(data):
    """Triangles as ((x, y, z), (x, y, z), (x, y, z)), binary or text."""
    if len(data) > MAX_BYTES:
        raise Refuse('the file is over %d MB' % (MAX_BYTES // 1048576))
    n = struct.unpack('<I', data[80:84])[0] if len(data) >= 84 else -1
    if n >= 0 and len(data) >= 84 + n * 50 and not (data[:5] == b'solid' and len(data) != 84 + n * 50 and b'facet' in data[:2000]):
        if n > MAX_TRIANGLES:
            raise Refuse('it has %d triangles, more than %d' % (n, MAX_TRIANGLES))
        out = [(t[3:6], t[6:9], t[9:12]) for t in struct.iter_unpack('<12fH', data[84:84 + n * 50])]
    elif data.lstrip()[:5].lower() == b'solid':
        pts = []
        for line in data.decode('latin-1').splitlines():
            w = line.split()
            if len(w) == 4 and w[0].lower() == 'vertex':
                try:
                    pts.append((float(w[1]), float(w[2]), float(w[3])))
                except ValueError:
                    raise Refuse('the STL file is damaged')
        if len(pts) % 3:
            raise Refuse('the STL file is damaged')
        if len(pts) > 3 * MAX_TRIANGLES:
            raise Refuse('it has more than %d triangles' % MAX_TRIANGLES)
        out = [tuple(pts[i:i + 3]) for i in range(0, len(pts), 3)]
    else:
        raise Refuse('this is not an STL file, or it did not arrive whole')
    if not out:
        raise Refuse('the STL file is empty')
    if not all(math.isfinite(c) for t in out for p in t for c in p):
        raise Refuse('the STL file is damaged')
    return out


UNITS = {'micron': 0.001, 'millimeter': 1.0, 'centimeter': 10.0, 'inch': 25.4, 'foot': 304.8, 'meter': 1000.0}
EXTRA = ('modifier_part', 'parameter_modifier', 'support_blocker', 'support_enforcer', 'parametermodifier', 'supportblocker', 'supportenforcer')


def bare(tag):
    return tag.rsplit('}', 1)[-1]


def xml_parts(z, name, want):
    """Every element of a file in the zip whose name is in want, thrown away after use. Big models never sit in memory whole."""
    with z.open(name) as f:
        head = f.read(65536)
        if b'<!DOCTYPE' in head or b'<!ENTITY' in head or head[:2] in (b'\xff\xfe', b'\xfe\xff'):
            raise Refuse('the 3MF file has something in it that does not belong there')
    with z.open(name) as f:
        above = []
        for event, e in ET.iterparse(f, ('start', 'end')):
            if event == 'start':
                if not above:
                    yield 'root', e
                above.append(e)
                continue
            above.pop()
            if bare(e.tag) in want:
                yield bare(e.tag), e
                if above:
                    above[-1].remove(e)


def read_3mf(data):
    """(triangles, things to tell) from a 3MF: every printable item where the file has it. Colours and settings are not used."""
    say = []
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = {q.filename.lstrip('/').lower(): q for q in z.infolist()}
        if sum(q.file_size for q in names.values() if q.filename.lower().endswith(('.model', '.config'))) > 10 * MAX_BYTES:
            raise Refuse('the 3MF file is too big for this printer when it is unpacked')
        main = next((q for n, q in names.items() if n == '3d/3dmodel.model'), None) or next((q for n, q in names.items() if n.endswith('.model')), None)
        if not main:
            raise Refuse('there is no model in this 3MF file. Is it one that was sliced already?')
        skip, plates = set(), []                        # what Orca, Bambu Studio and PrusaSlicer say about the parts
        conf = names.get('metadata/model_settings.config')
        for tag, e in xml_parts(z, conf, ('object', 'plate')) if conf else ():
            if tag == 'object':
                for p in e:
                    if bare(p.tag) == 'part' and p.get('subtype') in EXTRA + ('negative_part',):
                        if p.get('subtype') == 'negative_part':
                            raise Refuse('it has a part that cuts a hole in another one (a negative part). Export it as an STL first')
                        skip.add((e.get('id'), p.get('id')))
            elif tag == 'plate':
                ids = {m.get('value') for i in e if bare(i.tag) == 'model_instance' for m in i if m.get('key') == 'object_id'}
                if ids:
                    plates.append(ids)
        files, count = {}, [0]                          # file name -> {object id: (points, triangles, components)}

        def load(info):
            key = info.filename.lstrip('/').lower()
            if key in files:
                return files[key]
            objs, k, items = {}, [1.0], []
            files[key] = objs, k, items
            pts, tris, comps = [], [], []
            for tag, e in xml_parts(z, info, ('vertex', 'triangle', 'component', 'object', 'item')):
                if tag == 'root':
                    k[0] = UNITS.get(e.get('unit', 'millimeter'), 1.0)
                elif tag == 'vertex':
                    pts.append((float(e.get('x')), float(e.get('y')), float(e.get('z'))))
                elif tag == 'triangle':
                    tris.append((int(e.get('v1')), int(e.get('v2')), int(e.get('v3'))))
                    if len(tris) > MAX_TRIANGLES:
                        raise Refuse('it has more than %d triangles' % MAX_TRIANGLES)
                elif tag == 'component':
                    path = next((v for a, v in e.attrib.items() if bare(a) == 'path'), None)
                    comps.append((e.get('objectid'), e.get('transform'), path))
                elif tag == 'object':
                    objs[e.get('id')] = pts, tris, comps, e.get('type', 'model')
                    pts, tris, comps = [], [], []
                elif tag == 'item':
                    path = next((v for a, v in e.attrib.items() if bare(a) == 'path'), None)
                    if e.get('printable', '1') != '0':
                        items.append((e.get('objectid'), e.get('transform'), path))
            return files[key]

        def place(text, ways):
            """The 12 numbers of a transform, added in front of the ones that come after it."""
            m = [float(q) for q in text.split()] if text else [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
            if len(m) != 12:
                raise ValueError('transform')
            return [m] + ways

        def add(info, oid, ways, deep, out):
            objs, k, _ = load(info)
            if deep > 8 or oid not in objs:
                raise ValueError('objects')
            pts, tris, comps, kind = objs[oid]
            if kind in ('support', 'solidsupport', 'surface', 'other'):
                return
            count[0] += len(tris)
            if count[0] > MAX_TRIANGLES:
                raise Refuse('it has more than %d triangles' % MAX_TRIANGLES)
            if tris:
                for m in ways:
                    pts = [(x * m[0] + y * m[3] + v * m[6] + m[9], x * m[1] + y * m[4] + v * m[7] + m[10], x * m[2] + y * m[5] + v * m[8] + m[11]) for x, y, v in pts]
                    if m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6]) + m[2] * (m[3] * m[7] - m[4] * m[6]) < 0:
                        tris = [(a, c, b) for a, b, c in tris]          # mirrored
                if any(min(t) < 0 for t in tris):
                    raise ValueError('corner')
                out += [tuple(tuple(q * k[0] for q in pts[i]) for i in t) for t in tris]
            for sub, text, path in comps:
                if (oid, sub) not in skip:
                    add(names[path.lstrip('/').lower()] if path else info, sub, place(text, ways), deep + 1, out)
        items, out = load(main)[2], []
        if len(plates) > 1 and any(q[0] in plates[0] for q in items):
            items = [q for q in items if q[0] in plates[0]]
            say.append('the file has %d plates, and this is the first one' % len(plates))
        for oid, text, path in items:
            add(names[path.lstrip('/').lower()] if path else main, oid, place(text, []), 0, out)
    except Refuse:
        raise
    except (zipfile.BadZipFile, ET.ParseError, zlib.error, KeyError, ValueError, TypeError, IndexError, EOFError, NotImplementedError, RuntimeError, OSError, OverflowError):
        raise Refuse('the 3MF file is damaged, or it did not arrive whole')
    if not out:
        raise Refuse('there is nothing to print in the 3MF file%s' % ('. It was sliced already, for one printer' if any(n.endswith('.gcode') for n in names) else ''))
    if not all(math.isfinite(c) for t in out for p in t for c in p):
        raise Refuse('the 3MF file is damaged')
    return out, say


def read_model(data):
    """(triangles, things to tell) from whatever it is."""
    if len(data) > MAX_BYTES:
        raise Refuse('the file is over %d MB' % (MAX_BYTES // 1048576))
    return read_3mf(data) if data[:4] == b'PK\x03\x04' else (read_stl(data), [])


def bigger(found, k):
    """What sides() found, for the part made k times as big."""
    return [dict(q, size=[v * k for v in q['size']], hang=q['hang'] * k * k, flat=q['flat'] * k * k) for q in found] if k != 1 else found


def layout(size, wide, deep, most, gap, round_bed=False):
    """How copies go on the bed: (columns, rows, turned a quarter), as compact as it can. It may hold fewer than asked."""
    best = None
    for turned in (False, True):
        a, b = (size[1], size[0]) if turned else (size[0], size[1])
        for n in range(1, most + 1):
            w = n * a + (n - 1) * gap
            if w > wide + 1e-6:
                break
            rows = 0
            while rows < -(-most // n):
                d = (rows + 1) * b + rows * gap
                if d > deep + 1e-6 or round_bed and math.hypot(w, d) > wide + 1e-6:
                    break
                rows += 1
            if rows:
                d = rows * b + (rows - 1) * gap
                key = (-min(most, n * rows), max(w / wide, d / deep), turned)
                if best is None or key < best[0]:
                    best = key, (n, rows, turned)
    return best[1] if best else None


class Mesh:
    def __init__(self, tris, scale=1.0, scale_z=1.0):
        ids, self.v, self.t = {}, [], []
        for tri in tris:
            f = []
            for p in tri:
                k = (round(p[0] * scale, 3), round(p[1] * scale, 3), round(p[2] * scale_z, 3))
                if k not in ids:
                    ids[k] = len(self.v)
                    self.v.append(k)
                f.append(ids[k])
            if len(set(f)) == 3:
                self.t.append(tuple(f))
        if not self.t:
            raise Refuse('the STL file is empty')
        self.lo = tuple(min(p[i] for p in self.v) for i in range(3))
        self.hi = tuple(max(p[i] for p in self.v) for i in range(3))
        vol = 0.0
        for a, b, c in self.t:
            (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = (self._rel(self.v[i]) for i in (a, b, c))
            vol += x1 * (y2 * z3 - y3 * z2) - x2 * (y1 * z3 - y3 * z1) + x3 * (y1 * z2 - y2 * z1)
        self.volume = abs(vol) / 6
        if vol < 0:                                 # inside out
            self.t = [(a, c, b) for a, b, c in self.t]

    def repeat(self, places):
        """The part again at every (dx, dy)."""
        n, v, t = len(self.v), self.v, self.t
        self.v = [(x + dx, y + dy, z) for dx, dy in places for x, y, z in v]
        self.t = [(a + i * n, b + i * n, c + i * n) for i in range(len(places)) for a, b, c in t]
        for i, f in ((0, min), (1, min), (0, max), (1, max)):
            to = self.lo if f is min else self.hi
            by = f(p[i] for p in places)
            to = tuple(q + by if j == i else q for j, q in enumerate(to))
            if f is min:
                self.lo = to
            else:
                self.hi = to
        self.volume *= len(places)

    def _rel(self, p):
        return p[0] - self.lo[0], p[1] - self.lo[1], p[2] - self.lo[2]

    def move(self, dx, dy, dz):
        self.v = [(x + dx, y + dy, z + dz) for x, y, z in self.v]
        self.lo = (self.lo[0] + dx, self.lo[1] + dy, self.lo[2] + dz)
        self.hi = (self.hi[0] + dx, self.hi[1] + dy, self.hi[2] + dz)


def slice_mesh(mesh, heights):
    """The outlines at each height: closed loops, solid on their left."""
    v = mesh.v
    order = sorted(mesh.t, key=lambda t: min(v[t[0]][2], v[t[1]][2], v[t[2]][2]))
    active, at = [], 0
    for z in heights:
        z += 0.00037                                # no corner is ever exactly at this height
        while at < len(order) and min(v[i][2] for i in order[at]) < z:
            active.append((max(v[i][2] for i in order[at]), order[at]))
            at += 1
        active = [a for a in active if a[0] > z]
        nxt, pts = {}, {}
        for _, (a, b, c) in active:
            up = [v[i][2] > z for i in (a, b, c)]
            if up[0] == up[1]:
                a, b, c, lone = c, a, b, up[2]
            elif up[0] == up[2]:
                a, b, c, lone = b, c, a, up[1]
            else:
                lone = up[0]
            # a is alone on its side; the cut goes through a-b and a-c. Counter clockwise from outside.
            ends = []
            for i, j in ((a, b), (a, c)):
                k = (i, j) if i < j else (j, i)
                if k not in pts:
                    p, q = v[k[0]], v[k[1]]
                    f = (z - p[2]) / (q[2] - p[2])
                    pts[k] = (p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f)
                ends.append(k)
            s, e = ends if lone else ends[::-1]
            nxt.setdefault(s, []).append(e)
        yield z, chain(nxt, pts)


def chain(nxt, pts):
    loops, open_ = [], []
    ins = {}
    for s, es in nxt.items():
        for e in es:
            ins[e] = ins.get(e, 0) + 1
    starts = [s for s in nxt if len(nxt[s]) > ins.get(s, 0)] + list(nxt)
    for s in starts:
        while nxt.get(s):
            path, k = [s], s
            while nxt.get(k):
                k = nxt[k].pop()
                if k == s:
                    break
                path.append(k)
            p = [pts[i] for i in path]
            if k == s:
                loops.append(p)
            else:
                open_.append(p)
    # small gaps from a sloppy export are closed, real holes are not
    while open_:
        p = open_.pop()
        while True:
            best = min(range(len(open_)), key=lambda i: dist(p[-1], open_[i][0]), default=None)
            own = dist(p[-1], p[0])
            if best is not None and dist(p[-1], open_[best][0]) < own:
                if dist(p[-1], open_[best][0]) > 0.05:
                    raise Refuse('the model has holes in it. Repair it first (Orca and Windows 3D Builder can)')
                p += open_.pop(best)
                continue
            if own > 0.05:
                raise Refuse('the model has holes in it. Repair it first (Orca and Windows 3D Builder can)')
            loops.append(p)
            break
    return [l for l in loops if len(l) > 2]


# ---- flat shapes: lists of loops, solid on the left of every line

def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def area(loop):
    x0, y0 = loop[-1]
    a = 0.0
    for x, y in loop:
        a += x0 * y - x * y0
        x0, y0 = x, y
    return a / 2


def simplify(loop, tol=0.008):
    """Fewer points, never further than tol from the outline."""
    n = len(loop)
    if n < 5:
        return loop
    far = max(range(n), key=lambda i: dist(loop[0], loop[i]))
    keep = {0, far}
    ring = loop + [loop[0]]
    todo = [(0, far), (far, n)]
    while todo:
        i, j = todo.pop()
        if j - i < 2:
            continue
        (x1, y1), (x2, y2) = ring[i], ring[j]
        dx, dy = x2 - x1, y2 - y1
        l = math.hypot(dx, dy) or 1e-9
        k = max(range(i + 1, j), key=lambda m: abs((ring[m][0] - x1) * dy - (ring[m][1] - y1) * dx))
        d = abs((ring[k][0] - x1) * dy - (ring[k][1] - y1) * dx) / l
        if d > tol or math.hypot(ring[k][0] - x1, ring[k][1] - y1) > l + tol:
            keep.add(k)
            todo += [(i, k), (k, j)]
    return [loop[i] for i in sorted(keep)]


def clean(loops, small=0.01):
    out = []
    for l in loops:
        l = simplify(l)
        l = [p for i, p in enumerate(l) if dist(p, l[i - 1]) > 0.004]
        if len(l) > 2 and abs(area(l)) > small:
            out.append(l)
    return out


def tidy(loops):
    """Every loop from its own first corner, so layers that are the same come out the same: where a triangle's
    slanted edge meets a flat wall, the outline has a point that moves along with the height."""
    out = []
    for l in loops:
        k = min(range(len(l)), key=lambda i: (round(l[i][0], 2), round(l[i][1], 2)))
        out.append(l[k:] + l[:k])
    return clean(sorted(out, key=lambda l: (round(l[0][0], 2), round(l[0][1], 2), len(l))))


def alike(a, b, tol=0.017):
    """The same outlines to within tol, even when their points sit elsewhere on it. Both come from tidy(), and
    simplify() moves each by up to 0.008. It only looks a little further along the loop each time, so now and then
    it says no when it could have said yes."""
    def on(p, q):
        k, m = 0, len(q)
        for c in p:
            for d in (0, 1, 2, 3, 4, -1, -2):
                if to_seg(c, q[(k + d - 1) % m], q[(k + d) % m]) < tol:
                    k += d
                    break
            else:
                return False
        return True
    return len(a) == len(b) and all(on(p, q) and on(q, p) and abs(area(p) - area(q)) < 0.1 for p, q in zip(a, b))


def resolve(loops):
    """What is inside at least once, as loops that do not cross. Every corner moves by a few thousandths of
    a hundredth of a mm first, so no two lines ever lie exactly on each other."""
    for tries in range(4):
        rnd = random.Random(tries * 7919 + len(loops))
        out = _resolve(loops, rnd, 0.0004 * (tries + 1))
        if out is not None:
            return out
    raise Refuse('its shape is too tangled')


def _resolve(loops, rnd, wobble):
    edges, ends = [], []
    for l in loops:
        p = [(x + rnd.uniform(-wobble, wobble), y + rnd.uniform(-wobble, wobble)) for x, y in l]
        edges += [(p[i - 1], p[i]) for i in range(len(p))]
        ends.append(len(edges))
    if not edges:
        return []
    ys = [e[0][1] for e in edges]
    y0, span = min(ys), max(ys) - min(ys) or 1
    cell = max(span / (len(edges) / 2.0 + 1), 0.05)
    rows, inv = {}, 1.0 / cell
    for i, ((x1, y1), (x2, y2)) in enumerate(edges):
        if x1 > x2:
            x1, x2 = x2, x1
        if y1 > y2:
            y1, y2 = y2, y1
        q, r, last = (x1, x2, i, y1, y2), int((y1 - y0) * inv), int((y2 - y0) * inv)
        while r <= last:
            if r in rows:
                rows[r].append(q)
            else:
                rows[r] = [q]
            r += 1
    cuts = {}
    for r, row in rows.items():
        row.sort()
        for n, (_, right, i, low, high) in enumerate(row, 1):
            if n == len(row) or row[n][0] > right:
                continue
            a, b = edges[i]
            ax, ay = a
            dx, dy = b[0] - ax, b[1] - ay
            for m in range(n, len(row)):
                left, _, j, y1, y2 = row[m]
                if left > right:
                    break
                if y1 > high or y2 < low:
                    continue
                c, d = edges[j]
                if a is d or b is c:
                    continue
                ex, ey = d[0] - c[0], d[1] - c[1]
                den = dx * ey - dy * ex
                if not den:
                    continue
                fx, fy = c[0] - ax, c[1] - ay
                t = (fx * ey - fy * ex) / den
                if not 0 < t < 1:
                    continue
                u = (fx * dy - fy * dx) / den
                if not 0 < u < 1:
                    continue
                p = (ax + dx * t, ay + dy * t)
                if int((p[1] - y0) * inv) != r:        # the row it is in finds it, once
                    continue
                turn = -1 if den > 0 else 1                 # what is on the left of i after it. For j the other way round
                cuts.setdefault(i, []).append((t, p, turn))
                cuts.setdefault(j, []).append((u, p, -turn))
    out, keep, first, by_place = {}, [], 0, lambda c: c[0]
    for last in ends:
        # From one crossing to the next a line has the same on its left all the way, and a crossing changes that by one.
        # So one good look for each loop is enough: the rest is counting.
        runs, run, turns = [], [], []
        best, at = -1.0, 0
        for i in range(first, last):
            a, b = edges[i]
            if i in cuts:
                found = cuts[i]
                if len(found) > 1:
                    found.sort(key=by_place)
                for _, p, turn in found:
                    run.append((a, p, i))
                    runs.append(run)
                    turns.append(turn)
                    run, a = [], p
            run.append((a, b, i))
        first = last
        if runs and run:
            runs[0] = run + runs[0]                     # round the corner where the loop was opened
        elif run:
            runs.append(run)
            turns.append(0)
        for n, run in enumerate(runs):
            for s, e, _ in run:
                if abs(e[1] - s[1]) > best:
                    best, at = abs(e[1] - s[1]), n

        def look(run):
            s, e, i = max(run, key=lambda q: abs(q[1][1] - q[0][1]))
            mx, my = (s[0] + e[0]) / 2, (s[1] + e[1]) / 2
            w = 0
            for _, _, j, _, _ in rows.get(int((my - y0) * inv), ()):
                if j == i:
                    continue
                (x1, y1), (x2, y2) = edges[j]
                if (y1 <= my) != (y2 <= my) and x1 + (my - y1) * (x2 - x1) / (y2 - y1) > mx:
                    w += 1 if y2 > y1 else -1
            return w + 1 if edges[i][1][1] > edges[i][0][1] else w

        counted = sum(turns) == 0                       # all the way round it has to come out where it began
        left = look(runs[at]) if runs and counted else 0
        for n in range(at, at + len(runs)):
            run = runs[n % len(runs)]
            if not counted:
                left = look(run)
            if left == 1:
                keep.append((first, n % len(runs), run))
            left += turns[n % len(runs)]
    keep.sort(key=lambda k: k[:2])
    for _, _, run in keep:
        out.setdefault(run[0][0], []).append([q[1] for q in run])
    res = []
    for s in list(out):
        while out.get(s):
            path = list(out[s].pop())
            while path[-1] != s:
                if not out.get(path[-1]):
                    return None                         # does not close: try again with another wobble
                path += out[path[-1]].pop()
            res.append(path)
    return res


def offset(loops, d):
    """Every line moved d to its left: shrinks the shape by d, or grows it when d is negative."""
    raw = []
    for l in loops:
        n = len(l)
        ln, nm = [], []
        for i in range(n):
            (x1, y1), (x2, y2) = l[i], l[(i + 1) % n]
            q = math.hypot(x2 - x1, y2 - y1) or 1e-9
            ln.append(q)
            nm.append(((y1 - y2) / q, (x2 - x1) / q))
        r = []
        for i in range(n):
            x, y = l[i]
            (ax, ay), (bx, by) = nm[i - 1], nm[i]
            cross, dot = ax * by - ay * bx, ax * bx + ay * by
            t = abs(d) * math.sqrt(max(0.0, (1 - dot) / (1 + dot))) if dot > -0.99 else 1e9
            if cross * d > 0:                   # an inner corner of the move: the lines meet, or are swallowed
                if t < 0.45 * min(ln[i - 1], ln[i]):
                    r.append((x + (ax + bx) * d / (1 + dot), y + (ay + by) * d / (1 + dot)))
                else:
                    r += [(x + ax * d, y + ay * d), (x, y), (x + bx * d, y + by * d)]
            elif dot > 0.25:
                r.append((x + (ax + bx) * d / (1 + dot), y + (ay + by) * d / (1 + dot)))
            else:                               # a sharp outer corner: round it
                a0 = math.atan2(ay * d, ax * d)
                turn = math.atan2(by * d, bx * d) - a0
                turn = (turn + math.pi) % (2 * math.pi) - math.pi
                steps = max(2, int(abs(turn) / 0.5) + 1)
                r += [(x + abs(d) * math.cos(a0 + turn * k / steps), y + abs(d) * math.sin(a0 + turn * k / steps))
                      for k in range(steps + 1)]
        raw.append(r)
    return clean(resolve(raw))


def inside(p, loops):
    w = 0
    x, y = p
    for l in loops:
        x1, y1 = l[-1]
        for x2, y2 in l:
            if (y1 <= y) != (y2 <= y) and x1 + (y - y1) * (x2 - x1) / (y2 - y1) > x:
                w += 1 if y2 > y1 else -1
            x1, y1 = x2, y2
    return w > 0


def across(loops, reach):
    """Where the shape is narrow: [[(from, to, how far to the other side, or None)]] for every loop, in pieces of
    half a mm at most. None when it is less than reach nowhere, which most layers are, and that has to be quick."""
    cells, runs = {}, []
    for l in loops:
        run = []
        for i, b in enumerate(l):
            a = l[i - 1]
            d = dist(a, b)
            if d < 1e-6:
                continue
            ux, uy = (b[0] - a[0]) / d, (b[1] - a[1]) / d
            seg = (a, b, ux, uy, d, int(math.atan2(uy, ux) * 8 / math.pi + 16.5) % 16)
            run.append(seg)
            n = int(d / reach * 2) + 1
            for q in {(int((a[0] + (b[0] - a[0]) * k / n) // reach), int((a[1] + (b[1] - a[1]) * k / n) // reach)) for k in range(n + 1)}:
                cells.setdefault(q, []).append(seg)
        runs.append(run)
    masks = {q: sum({1 << s[5] for s in c}) for q, c in cells.items()}
    hot = {}
    for (x, y), m in masks.items():
        around = 0
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                around |= masks.get((x + i, y + j), 0)
        far = ((around << 8) | (around >> 8)) & 0xffff
        wide = 0
        for k in range(-3, 4):                      # within 60 degrees of the other way
            wide |= (far << k | far >> (16 - k)) if k >= 0 else (far >> -k | far << (16 + k))
        if m & wide:
            hot[x, y] = [s for i in (-1, 0, 1) for j in (-1, 0, 1) for s in cells.get((x + i, y + j), ())]
    if not hot:
        return None
    out, found = [], False
    for run in runs:
        got = []
        for a, b, ux, uy, d, _ in run:
            n = int(d / 0.5) + 1
            p = a
            for k in range(1, n + 1):
                q = (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) if k < n else b
                mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
                best = reach
                for c, e, vx, vy, f, _ in hot.get((int(mx // reach), int(my // reach)), ()):
                    if ux * vx + uy * vy > -0.5:
                        continue
                    t = max(0.0, min(f, (mx - c[0]) * vx + (my - c[1]) * vy))
                    gx, gy = c[0] + vx * t - mx, c[1] + vy * t - my
                    g = math.hypot(gx, gy)
                    if g < best and gy * ux - gx * uy > 0.5 * g - 0.01:     # on the inside, and roughly straight across
                        best = g
                found = found or best < reach
                got.append((p, q, best if best < reach else None))
                p = q
        out.append(got)
    return out if found else None


def shifted(p, one, two):
    """p moved by so much away from two edges that meet there: (edge, how far to its left)."""
    (a, b, m), (c, d, n) = one, two
    if not m and not n:
        return p
    k, q = dist(a, b) or 1, dist(c, d) or 1
    x1, y1, x2, y2 = (a[1] - b[1]) / k, (b[0] - a[0]) / k, (c[1] - d[1]) / q, (d[0] - c[0]) / q
    det = x1 * y2 - x2 * y1
    if abs(det) > 0.3:
        x, y = (m * y2 - n * y1) / det, (n * x1 - m * x2) / det
    else:
        x, y = (x1 * m + x2 * n) / 2, (y1 * m + y2 * n) / 2
    long = math.hypot(x, y)
    most = 1.5 * max(abs(m), abs(n))
    k = most / long if long > most else 1
    return p[0] + x * k, p[1] + y * k


def fitted(narrow, flow, aside=None):
    """Loops from across() with the flow of every stretch: [(points, flows)]. Stretches that are alike stay one line.
    aside: how far a line moves inwards there, so a line that is not the normal width still ends where the part ends."""
    out = []
    for run in narrow:
        pts, flows = [], []
        if aside:
            far = [(a, b, aside(g)) for a, b, g in run]
            corner = [shifted(e[0], far[n - 1], e) for n, e in enumerate(far)]
            run = [(corner[n], corner[(n + 1) % len(run)], e[2]) for n, e in enumerate(run)]
        for a, b, g in run:
            f = round(flow(g), 3)
            straight = len(pts) and abs((b[0] - pts[-1][0]) * (a[1] - pts[-1][1]) - (b[1] - pts[-1][1]) * (a[0] - pts[-1][0])) < 1e-6 * dist(b, pts[-1])
            if straight and abs(f - flows[-1]) < 0.03:
                continue
            pts.append(a)
            flows.append(f)
        if len(pts) > 1:
            out.append((pts, flows))
    return out


# ---- infill: each fill line crosses the shape in stretches, and stretches are easy to add and subtract

def scan(loops, angle, step):
    """{line number: [(from, to), ...]} along the direction angle, lines step apart."""
    c, s = math.cos(angle), math.sin(angle)
    hits = {}
    for l in loops:
        r = [(x * c + y * s, (y * c - x * s) / step + 0.000123) for x, y in l]
        x1, y1 = r[-1]
        for x2, y2 in r:
            if y1 != y2:
                lo, hi, sign = (y1, y2, 1) if y2 > y1 else (y2, y1, -1)
                k = (x2 - x1) / (y2 - y1)
                for n in range(math.ceil(lo), math.ceil(hi)):
                    hits.setdefault(n, []).append((x1 + (n - y1) * k, sign))
            x1, y1 = x2, y2
    out = {}
    for n, h in hits.items():
        h.sort()
        w, start, got = 0, 0, []
        # going along +x the solid is entered where the outline runs down
        for x, sign in h:
            was, w = w, w - sign
            if was <= 0 < w:
                start = x
            elif w <= 0 < was and x > start:
                got.append((start, x))
        if got:
            out[n] = got
    return out


def both(a, b):
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if lo < hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def minus(a, b):
    out = []
    for lo, hi in a:
        for s, e in b:
            if e <= lo or s >= hi:
                continue
            if s > lo:
                out.append((lo, s))
            lo = max(lo, e)
        if lo < hi:
            out.append((lo, hi))
    return out


def grow(a, by, within):
    m = []
    for lo, hi in ((s - by, e + by) for s, e in a):
        if m and lo <= m[-1][1]:
            m[-1] = (m[-1][0], max(hi, m[-1][1]))
        else:
            m.append((lo, hi))
    return both(m, within)


def to_seg(p, a, b):
    x, y = b[0] - a[0], b[1] - a[1]
    n = x * x + y * y
    t = max(0.0, min(1.0, ((p[0] - a[0]) * x + (p[1] - a[1]) * y) / n)) if n else 0.0
    return dist(p, (a[0] + x * t, a[1] + y * t))


def union(a, b):
    m = []
    for lo, hi in sorted(a + b):
        if m and lo <= m[-1][1]:
            m[-1] = (m[-1][0], max(hi, m[-1][1]))
        else:
            m.append((lo, hi))
    return m


def total(a):
    return sum(e - s for s, e in a)


# ---- the job

def cross(a, b):
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def lay_down(tris, down):
    """The part turned so that the direction down points at the bed."""
    x, y, z = down
    if z < -0.99999:
        return tris
    if max(abs(x), abs(y), abs(z)) > 0.99999:       # a quarter or half turn keeps every number exact
        down = tuple(float(round(q)) for q in down)
    up = tuple(-q for q in down)
    side = (1.0, 0.0, 0.0) if abs(up[0]) < 0.9 else (0.0, 1.0, 0.0)
    k = dot(side, up)
    side = tuple(s - k * u for s, u in zip(side, up))
    n = math.sqrt(dot(side, side))
    side = tuple(s / n for s in side)
    other = cross(up, side)
    return [tuple((dot(side, p), dot(other, p), dot(up, p)) for p in t) for t in tris]


def sides(tris):
    """The ways this part can lie flat: [{'down', 'size', 'hang', 'flat'}], first the way it is in the file, then the
    best. hang: mm2 that would want support. flat: mm2 that touches the bed."""
    faces, flats = [], {}
    for t in tris:
        a, b, c = t
        n = cross([q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)])
        size = math.sqrt(dot(n, n))
        if size < 1e-9:
            continue
        n = tuple(q / size for q in n)
        at = dot(n, a)
        faces.append((n, size / 2, at))
        key = (round(n[0], 2), round(n[1], 2), round(n[2], 2), round(at, 1))
        old = flats.get(key)
        flats[key] = (old[0] + size / 2, old[1]) if old else (size / 2, n)
    pts = list({p for t in tris for p in t})
    if sum(s * at for _, s, at in faces) < 0:       # inside out
        faces = [(tuple(-q for q in n), s, -at) for n, s, at in faces]
        flats = {k: (s, tuple(-q for q in n)) for k, (s, n) in flats.items()}
    ways = [(0.0, 0.0, -1.0)]
    for _, n in sorted(flats.values(), key=lambda q: (-round(q[0], 3), q[1]))[:40]:
        if all(dot(n, w) < 0.999 for w in ways):
            ways.append(n)
    out = []
    for i, d in enumerate(ways):
        far = max(dot(d, p) for p in pts)
        flat = hang = 0.0
        for n, s, at in faces:
            k = dot(n, d)
            if k > 0.82:                            # hangs over more than 55 degrees
                if k > 0.9995 and at > far - 0.1:
                    flat += s
                else:
                    hang += s
        if i and flat < 60:
            continue
        lo_hi = [(min(q), max(q)) for q in zip(*(p for t in lay_down([tuple(pts)], d) for p in t))]
        out.append({'down': d, 'size': [round(b - a, 1) for a, b in lo_hi], 'hang': round(hang, 1), 'flat': round(flat, 1)})
    return out[:1] + sorted(out[1:], key=lambda q: (round(q['hang'] / 25), q['size'][2], -q['flat'], q['down']))[:5]


def better_sides(found, now, bed, height):
    """[(number, side)] of up to 3 ways that need clearly less support than how it lies now. Never a part stood on its
    edge to save some: not much taller than now, and wide enough at the bottom to stay put."""
    out, seen, tall = [], set(), found[now]['size'][2]
    for i, q in enumerate(found):
        room = q['size'][2] < height - 1 and any(a <= bed[0] and b <= bed[1] for a, b in (q['size'][:2], q['size'][1::-1]))
        steady = q['size'][2] <= max(tall * 1.3, tall + 5) and q['flat'] * 12 >= q['size'][2] ** 2
        if i != now and room and steady and str((q['size'], q['hang'])) not in seen and q['hang'] < found[now]['hang'] * 0.6 and found[now]['hang'] - q['hang'] > 50:
            seen.add(str((q['size'], q['hang'])))
            out.append((i, q))
    return out[:3]


class Fence:
    """The outline of a layer in squares of 2 mm, to see quickly if a move stays inside the part."""
    SIZE = 2.0

    def __init__(self, loops):
        self.loops, self.at, self.known = loops, {}, {}
        for l in loops:
            for n, b in enumerate(l):
                for q in self.squares(l[n - 1], b):
                    self.at.setdefault(q, []).append((l[n - 1], b))

    def squares(self, a, b):
        k = self.SIZE
        if a[0] > b[0]:
            a, b = b, a
        first, last = int(a[0] // k), int(b[0] // k)
        for x in range(first, last + 1):
            y0 = a[1] if x == first else a[1] + (b[1] - a[1]) * (x * k - a[0]) / (b[0] - a[0])
            y1 = b[1] if x == last else a[1] + (b[1] - a[1]) * ((x + 1) * k - a[0]) / (b[0] - a[0])
            for y in range(int(min(y0, y1) // k), int(max(y0, y1) // k) + 1):
                yield x, y

    def crossed(self, a, b):
        for q in self.squares(a, b):
            for c, d in self.at.get(q, ()):
                dx, dy, ex, ey = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
                if (dx * (c[1] - a[1]) - dy * (c[0] - a[0])) * (dx * (d[1] - a[1]) - dy * (d[0] - a[0])) <= 0 \
                        and (ex * (a[1] - c[1]) - ey * (a[0] - c[0])) * (ex * (b[1] - c[1]) - ey * (b[0] - c[0])) <= 0:
                    return True
        return False

    def holds(self, p):
        q = int(p[0] // self.SIZE), int(p[1] // self.SIZE)
        if q in self.at:
            return inside(p, self.loops)
        if q not in self.known:
            self.known[q] = inside(p, self.loops)       # no outline in this square, so it is the same all over
        return self.known[q]


class Job:
    def __init__(self, tris, cfg):
        c = self.c = dict(DEFAULTS, **{k: v for k, v in cfg.items() if v is not None})
        nz = c['nozzle']
        if not 0.15 <= nz <= 1.2:
            raise Refuse('nozzle size %s is not one it knows' % nz)
        self.h = c['layer'] or round(nz * 0.5, 3)
        self.w = round(nz * 1.125, 3)
        self.s = self.w - self.h * (1 - math.pi / 4)      # distance between lines that just touch
        self.warn = []
        k = 100.0 / c['shrink'] if 90 <= c['shrink'] <= 101 else 1.0
        by = min(max(float(c['scale']), 1), 10000) / 100
        self.sides = bigger(c['sides'] or sides(tris), by)      # Engine may have asked before, see look()
        k *= by
        if not 0 <= c['side'] < len(self.sides):
            raise Refuse('it has no side number %s' % c['side'])
        if c['side']:
            tris = lay_down(tris, self.sides[c['side']]['down'])
        bx0, by0, bx1, by1 = c['bed']
        rim = 0 if c['round'] else 10
        self.better = better_sides(self.sides, c['side'], ((bx1 - bx0) * (0.7 if c['round'] else 1) - rim, (by1 - by0) * (0.7 if c['round'] else 1) - rim), c['height'])
        size = self.sides[c['side']]['size']
        wide, deep = bx1 - bx0 - rim, by1 - by0 - rim
        if not c['round'] and (size[0] > wide or size[1] > deep) and size[1] <= wide and size[0] <= deep:
            tris = [tuple((-p[1], p[0], p[2]) for p in t) for t in tris]        # it fits the other way round
        m = self.mesh = Mesh(tris, k, by)
        size = self.size = [m.hi[i] - m.lo[i] for i in range(3)]
        if max(size) < 2:
            raise WrongSize('it is only %.2f mm big. Was it drawn in inches or metres? For inches set Size to 2540%%' % max(size))
        x0, y0, x1, y1 = c['bed']
        edge = 0 if c['round'] else 5
        if max(size) > MAX_SIZE:
            raise WrongSize('it is %.0f x %.0f x %.0f mm. The little slicer stops at %d mm' % (size[0], size[1], size[2], MAX_SIZE))
        if size[2] > c['height'] - 1:
            raise WrongSize('it is %.0f mm tall and the printer has %.0f mm' % (size[2], c['height']))
        fits = math.hypot(size[0], size[1]) <= x1 - x0 - 10 if c['round'] else size[0] <= x1 - x0 - 2 * edge and size[1] <= y1 - y0 - 2 * edge
        if not fits:
            raise WrongSize('it is %.0f x %.0f mm and does not fit on the bed' % (size[0], size[1]))
        self.copies = 1
        if c['copies'] > 1:
            self.spread(min(int(c['copies']), MAX_COPIES))
        m.move((x0 + x1) / 2 - (m.lo[0] + m.hi[0]) / 2, (y0 + y1) / 2 - (m.lo[1] + m.hi[1]) / 2, -m.lo[2])
        self.count = max(1, int(round(size[2] / self.h)))
        if abs(self.count * self.h - size[2]) > 0.05 * size[2]:
            self.warn.append('it is %.2f mm tall and prints %.2f mm, because layers are %s mm' % (size[2], self.count * self.h, self.h))
        self.bodies = self.separate() if c['label'] else []
        self.pictures = []
        if c['picture']:
            try:
                self.pictures = thumbnails(tris if self.copies == 1 else [tuple(m.v[q] for q in t) for t in m.t])
            except Exception:                       # a file without a picture prints just as well
                pass
        self.paths = []
        self.progress = Progress()
        self.midair = []            # (layer, outline) of every bit that starts on nothing

    def spread(self, want):
        """Put more of the same part on the bed. As many as fit, and it says so when that is fewer."""
        c, m = self.c, self.mesh
        x0, y0, x1, y1 = c['bed']
        room = [x1 - x0 - 10, y1 - y0 - 10]
        most = min(want, max(1, MAX_TRIANGLES // len(m.t)))
        gap = max(5, 3 + 2 * (5 if c['brim'] is None else c['brim']))       # both brims, and the nozzle between them
        got = layout(self.size, room[0], room[1], most, gap, c['round'])
        if not got:
            return
        n, rows, turned = got
        if turned:
            m.v = [(-y, x, z) for x, y, z in m.v]
            m.lo, m.hi = (-m.hi[1], m.lo[0], m.lo[2]), (-m.lo[1], m.hi[0], m.hi[2])
            self.size = [self.size[1], self.size[0], self.size[2]]
        self.copies = min(want, most, n * rows)
        m.repeat([(i % n * (self.size[0] + gap), i // n * (self.size[1] + gap)) for i in range(self.copies)])
        if self.copies < want:
            self.warn.append('%d of the %d copies fit%s' % (self.copies, want, '' if most == want else '. It is too detailed for more'))

    def pieces(self):
        """The triangles of the mesh, sorted into pieces that hang together."""
        m, up = self.mesh, list(range(len(self.mesh.v)))

        def root(i):
            while up[i] != i:
                up[i] = up[up[i]]
                i = up[i]
            return i
        for a, b, c in m.t:
            up[root(a)] = up[root(b)] = root(c)
        parts = {}
        for t in m.t:
            parts.setdefault(root(t[0]), []).append(t)
        return list(parts.values())

    def separate(self):
        """The bodies that stand apart on the bed, as (name, box). Klipper can skip one of them and print the rest."""
        v, boxes = self.mesh.v, []
        for ts in self.pieces():
            xs, ys = [v[q][0] for t in ts for q in t], [v[q][1] for t in ts for q in t]
            boxes.append([min(xs), min(ys), max(xs), max(ys)])
        if len(boxes) > 500:                            # loose bits, like engraved text: one part
            boxes = [[f(b[i] for b in boxes) for i, f in enumerate((min, min, max, max))]]
        done = []
        while boxes:
            b = boxes.pop()
            near = [q for q in boxes + done if b[0] - 1 < q[2] and q[0] < b[2] + 1 and b[1] - 1 < q[3] and q[1] < b[3] + 1]
            if near:
                boxes = [q for q in boxes if q not in near] + [[f(q[i] for q in near + [b]) for i, f in enumerate((min, min, max, max))]]
                done = [q for q in done if q not in near]
            else:
                done.append(b)
        name = re.sub('[^A-Za-z0-9]+', '_', os.path.splitext(self.c['name'])[0]).strip('_')[:30] or 'part'
        done.sort(key=lambda b: (round(b[1]), b[0]))
        return [('%s_%d' % (name, n + 1) if len(done) > 1 else name, b) for n, b in enumerate(done)]

    def body(self, p):
        """The name of the body a point belongs to. Brim and supports go with the closest one."""
        return min(self.bodies, key=lambda q: math.hypot(max(q[1][0] - p[0], 0, p[0] - q[1][2]), max(q[1][1] - p[1], 0, p[1] - q[1][3])))[0]

    def closed_spaces(self):
        """Hollows with no way out: pieces of the mesh that face inwards."""
        m, parts = self.mesh, self.pieces()
        out = []
        for ts in parts if len(parts) > 1 else ():
            if sum(dot(m._rel(m.v[a]), cross(m._rel(m.v[b]), m._rel(m.v[c]))) for a, b, c in ts) < -6:
                hole = Mesh.__new__(Mesh)
                hole.v, hole.t = m.v, [(a, c, b) for a, b, c in ts]
                out.append(hole)
        return out

    def shut_in(self, scaffold):
        """True when some of the supports are in a closed space, where nobody can get them out."""
        for hole in self.closed_spaces():
            for q, (_, loops) in zip(scaffold, slice_mesh(hole, [(i + 0.5) * self.h for i in range(self.count)])):
                if loops and any(inside(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), loops) for l in q if l for a, b in zip(l, l[1:])):
                    return True
        return False

    def outlines(self):
        self.outline = []
        last, was = [], None
        for z, loops in slice_mesh(self.mesh, [(i + 0.5) * self.h for i in range(self.count)]):
            self.progress.at('outlines', z / self.h / self.count)
            loops = tidy(loops)
            if was and alike(loops, was):
                self.outline.append(last)               # nothing changed, so everything worked out for it still holds
                continue
            was = loops
            loops = clean(resolve(loops))
            if not loops:
                if self.outline and len(self.outline) >= self.count - 1:
                    break                       # a last sliver
                raise Refuse('there is nothing at %.1f mm height. Two parts above each other?' % z)
            lost = self.floating(loops, last) if last else []
            if lost:
                self.midair += [(len(self.outline), l) for l in lost]
                if not self.c['supports'] and max(abs(area(l)) for l in lost) > 2:
                    raise Refuse('a part of it starts in mid air at %.1f mm height, so it needs supports. Take nosupport out of the file name, or turn the part over' % z)
            self.outline.append(loops)
            last = loops
        self.count = len(self.outline)
        foot = self.c['elephant_foot']
        if 0 < foot <= 0.4:
            self.outline[0] = offset(self.outline[0], foot) or self.outline[0]

    def floating(self, loops, below):
        lost = []
        for l in loops:
            if area(l) <= 0:
                continue
            # most sit on the layer below: a few spots just inside its longest edges say so at once
            for d, a, b in sorted(((dist(l[k - 1], q), l[k - 1], q) for k, q in enumerate(l)), reverse=True)[:4]:
                p = ((a[0] + b[0]) / 2 - (b[1] - a[1]) / d * 0.05, (a[1] + b[1]) / 2 + (b[0] - a[0]) / d * 0.05)
                if inside(p, [l]) and inside(p, below):
                    break
            else:
                d = 0
            if d:
                continue
            inner = offset([l], 0.05) or [l]
            pts = [p for q in inner for p in q]
            pts += [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for q in inner for a, b in zip(q, q[1:])]
            if not any(inside(p, below) for p in pts) and not any(inside(p, [l]) for q in below for p in q):
                lost.append(l)
        return lost

    def supports(self):
        """Where supports go: [(body, roof, base)] per layer, or [] when the part does not need any.

        They are thin walls along X that go straight down to the bed or to the part, with a closer grid on top.
        Nothing touches the part: a gap of at least 0.5 mm beside it, one empty layer above and below."""
        h, w, shape, n = self.h, self.w, self.outline, self.count
        fine, wide = 2 * w, 3                       # roof lines this far apart, a wall on every third
        back, lean = 5, 1.43 * h                    # up to 55 degrees prints without help, judged over 5 layers
        gap = max(1, int(round(0.2 / h)))
        ways = (0.0, math.pi / 2)
        tops = [[{} for _ in range(n)] for _ in ways]
        some = False
        for i in range(gap + 1, n):
            self.progress.at('supports', 0.6 * i / n)
            plain = (scan(shape[i], ways[0], self.s), scan(shape[i - 1], ways[0], self.s))
            if self.hanging(*plain) or self.hanging(scan(shape[i], ways[1], self.s), scan(shape[i - 1], ways[1], self.s)):
                if not min(self.hanging(scan(shape[i], q, self.s), scan(shape[i - 1], q, self.s))
                           for q in (0.0, math.pi / 4, math.pi / 2, 3 * math.pi / 4)):
                    continue                        # a bridge: held at both ends
            held = offset(shape[max(0, i - back)], -lean * min(i, back))
            for a, q in enumerate(ways):
                under = scan(held, q, fine)
                over = {m: minus(row, under.get(m, [])) for m, row in scan(shape[i], q, fine).items()}
                for j in range(i - 1 - gap, i):     # not through what is right below it
                    solid = scan(shape[j], q, fine)
                    over = {m: minus(row, solid.get(m, [])) for m, row in over.items()}
                over = {m: [p for p in row if p[1] - p[0] > 0.2] for m, row in over.items()}
                over = {m: row for m, row in over.items() if row}
                if over:
                    some = True
                    tops[a][i - 1 - gap] = over
        for i, l in self.midair:                    # these may be thinner than the lines are apart
            j = i - 1 - gap
            if j < 0:
                continue
            some = True
            box = [(min(p[a] for p in l), max(p[a] for p in l)) for a in (0, 1)]
            for a in (0, 1):
                (lo, hi), (u, v) = box[1 - a], box[a]
                if a:
                    lo, hi = -hi, -lo
                for m in range(int(math.floor(lo / fine)), int(math.ceil(hi / fine)) + 1):
                    tops[a][j][m] = union(tops[a][j].get(m, []), [(u - 0.5, v + 0.5)])
        if not some:
            return []

        def under_roof(j, more):
            """The walls that carry the roof of layer j: one on both sides of every bit of it."""
            got = {}
            for m, row in tops[0][j].items():
                c = m // wide * wide
                for t in (c, c + wide):
                    got[t] = union(got.get(t, []), [(s - more, e + more) for s, e in row])
            for m, row in tops[1][j].items():       # these run along Y, at x = -m
                for s, e in row:
                    for t in range(int(math.floor(s / fine / wide)) * wide, int(math.ceil(e / fine / wide)) * wide + 1, wide):
                        got[t] = union(got.get(t, []), [(-m * fine - more, -m * fine + more)])
            return got
        out, body, most, above = [None] * n, {}, 0.0, {}
        for j in range(n - 1, -1, -1):
            self.progress.at('supports', 1 - 0.4 * j / n)
            above[j] = dict(body)                   # walls that go on up past this roof
            for t, row in under_roof(j, 1.0).items():
                body[t] = union(body.get(t, []), row)
            keep = 0.5 + w / 2
            clear = offset(shape[j], -max(keep, self.brim + w if j == 0 and self.brim else 0))
            if j:
                clear = clear + offset(shape[j - 1], -keep)
            free = [scan(clear, q, fine) for q in ways]
            body = {m: minus(row, free[0].get(m, [])) for m, row in body.items()}
            body = {m: row for m, row in body.items() if row}
            roof, close = {}, {}
            for up in (j, j + 1):
                if up < n:
                    for m, row in tops[1][up].items():
                        roof[m] = union(roof.get(m, []), [(s - 0.4, e + 0.4) for s, e in row])
                    near = {m: [(s - 0.3, e + 0.3) for s, e in row] for m, row in tops[0][up].items()}
                    for m, row in tops[1][up].items():
                        for s, e in row:
                            for t in range(int(math.ceil((s - 0.4) / fine / wide)) * wide, int((e + 0.4) // (fine * wide)) * wide + 1, wide):
                                near[t] = union(near.get(t, []), [(-m * fine - w, -m * fine + w)])
                    for t, row in under_roof(up, 1.1).items():      # no walls in the roof, no stubs beside it
                        close[t] = union(close.get(t, []), union(near.get(t, []), minus(row, above[up].get(t, []))))
            roof = {m: minus(row, free[1].get(m, [])) for m, row in roof.items()}
            most = max(most, sum(total(r) for r in body.values()) * fine * wide)
            foot = {}
            if j == 0:                              # a closer first layer, so it sticks
                for m in body:
                    for t in range(m - 1, m + 2):
                        foot[t] = minus(union(foot.get(t, []), body[m]), free[0].get(t, []))
            walls = foot if j == 0 else {m: minus(row, close.get(m, [])) for m, row in body.items()}
            out[j] = (self.snake(walls, ways[0], fine, 1 if j == 0 else wide, clear) + [None]
                      + self.snake(roof, ways[1], fine, 1, clear))
        for j in range(1, n):                       # in a narrow slot a roof can fit where its walls do not
            at = out[j].index(None)
            if at + 1 < len(out[j]):
                below = [(a, b) for q in out[j - 1] if q for a, b in zip(q, q[1:])]
                out[j][at + 1:] = [q for q in out[j][at + 1:] if self.carried(q, below, shape[max(0, j - 1 - gap)], fine * wide / 2 + 0.3)]
        bare = 0
        for i, l in self.midair:                    # is every one of them really held?
            segs = [(a, b) for q in (out[i - 1 - gap] if i > gap else []) if q for a, b in zip(q, q[1:])]
            size = abs(area(l))
            mid = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(l, l[1:] + l[:1])]
            held = sum(any(to_seg(p, a, b) < 1.2 for a, b in segs) for p in mid)
            if held < 0.6 * len(mid):
                if size > 2:
                    raise Refuse('a part of it starts in mid-air at %.1f mm height, where no support fits' % (i * h))
                bare += 1
        if bare and (most >= 25 or any(abs(area(l)) > 2 for _, l in self.midair)):
            self.warn.append('%d tiny bit%s start%s in mid-air where no support fits, so look there in the viewer' % (bare, 's'[:bare > 1], 's'[:bare == 1]))
        if most < 25 and not any(abs(area(l)) > 2 for _, l in self.midair):           # a few crumbs do not need a scaffold
            return []
        return out

    def carried(self, path, below, part, reach):
        """Does at least a third of this line lie on support lines, or on the part under it?"""
        pts = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(path, path[1:])] + [path[0], path[-1]]
        got = 0
        for p in pts:
            got += (any(min(a[0], b[0]) - reach < p[0] < max(a[0], b[0]) + reach and min(a[1], b[1]) - reach < p[1] < max(a[1], b[1]) + reach
                        and to_seg(p, a, b) < reach for a, b in below) or inside(p, part))
        return got * 3 >= len(pts)

    def snake(self, rows, angle, step, every, clear):
        """Support lines, joined at their ends into one wall where the part is not in the way."""
        c, sn = math.cos(angle), math.sin(angle)

        def xy(u, m):
            v = (m - 0.000123) * step
            return u * c - v * sn, u * sn + v * c
        left = {m: [p for p in row if p[1] - p[0] > 0.4] for m, row in rows.items()}
        left = {m: row for m, row in left.items() if row}
        out = []
        while left:
            m = min(left)
            lo, hi = left[m].pop(0)
            path, u, forward = [xy(lo, m), xy(hi, m)], hi, True
            while True:
                if not left[m]:
                    del left[m]
                m += every
                a = path[-1]
                q = min(left.get(m, []), key=lambda p: abs((p[1] if forward else p[0]) - u), default=None)
                if q is None:
                    break
                b = xy(q[1] if forward else q[0], m)
                if dist(a, b) > every * step + 2 or any(
                        inside((a[0] + (b[0] - a[0]) * t / 6, a[1] + (b[1] - a[1]) * t / 6), clear) for t in range(1, 6)):
                    break
                left[m].remove(q)
                u = q[0] if forward else q[1]
                path += [b, xy(u, m)]
                forward = not forward
            if sum(dist(a, b) for a, b in zip(path, path[1:])) > 1.5:      # a speck only comes loose
                out.append(path)
        return out

    def plan(self):
        """Every layer as [(kind, points, closed, flow)], in printing order."""
        c, w, s, h = self.c, self.w, self.s, self.h
        self.outlines()
        self.progress.steps = self.costs()
        up, down = max(2, int(math.ceil(c['top'] / h - 0.01))), max(2, int(math.ceil(c['bottom'] / h - 0.01)))
        walls = max(1, int(c['walls']))
        dense = min(1.0, max(0.0, c['infill']))

        def filled(n, i):
            """Is there an infill line in row n? The rows it takes add up to the percentage that was asked for."""
            n += (i % 2) / 2.0 / dense
            return math.floor(n * dense + 1e-9) != math.floor((n - 1) * dense + 1e-9)
        first = self.outline[0]
        base = abs(sum(area(l) for l in first)) / self.copies
        brim = c['brim']
        if brim is None:
            slim = self.size[2] > 3 * min(self.size[0], self.size[1]) or base < 80 or self.size[2] ** 2 > 12 * base
            brim = 5 if slim or c['material'].split('-')[0] in ('ABS', 'ASA', 'PC', 'PA', 'HIPS') else 0
        self.brim = brim
        scaffold = self.supports() if c['supports'] else []
        if self.midair and not scaffold:
            self.warn.append('%d tiny bit%s in mid-air without support, so look there in the viewer' % (len(self.midair), 's'[:len(self.midair) > 1]))
        self.supported = any(l for q in scaffold for l in q)
        if self.supported and self.shut_in(scaffold):
            self.warn.append('it has a closed space inside with supports in it, and those stay in there')
        whole = {}

        def lines(i, a):
            i = twin[i]
            if (i, a) not in whole:
                whole[i, a] = scan(self.outline[i], a, s)
            return whole[i, a]
        air, sags = 0.0, False
        self.laid = self.wanted = 0.0
        # the walls of the layer below will do when the outline is the same, as on most parts
        twin = [0]                                      # the first layer with this outline
        for i in range(1, self.count):
            twin.append(twin[-1] if self.outline[i] is self.outline[i - 1] else i)
        # over infill a line hangs from one infill line to the next: a round thread as thick as the nozzle holds there
        round_ = max(1.0, 0.9 * math.pi / 4 * c['nozzle'] ** 2 / (h * s))
        inner = []

        def others(i):
            """The outlines that decide what is solid in layer i, or None when all of it is."""
            if i < down or i + up >= self.count:
                return None
            return sorted({twin[j] for j in range(max(0, i - down), min(self.count, i + up + 1))} - {twin[i]})

        def covered(near, a, n, here):
            """The part of a stretch that has the part under and over it, so it gets infill."""
            if near is None:
                return []
            for j in near:
                here = both(here, lines(j, a).get(n, []))
                if not here:
                    break
            return here
        new = sorted(set(twin))
        ahead, new = self.with_helpers(new, walls), set(new)
        for i, shape in enumerate(self.outline):
            self.progress.at('lines', i / self.count)
            todo = []
            inner_below = inner
            if i in new:
                rings, bits, inner = ahead.pop(i, None) or self.wall_lines(shape, walls)
            if not rings and not bits and i and (self.count - i) * h <= 3 and abs(sum(area(l) for l in shape)) < 4:
                self.warn.append('the pointed tip is left off (%.1f mm)' % ((self.count - i) * h))
                self.count = i
                break
            if not rings and not bits:
                raise Refuse('at %.1f mm height it is thinner than half a line (%.2f mm)' % ((i + 0.5) * h, w / 2))
            if scaffold:
                kind = 'support'
                for l in scaffold[i]:
                    if l is None:
                        kind = 'roof'
                    else:
                        todo.append((kind, l, False, 1.0))
            if i == 0 and brim:
                n = int(brim / s)
                for k in range(n, 0, -1):
                    todo += [('brim', l, True, 1.0) for l in offset(shape, w / 2 - k * s) if area(l) > 0]
            for k in range(len(rings) - 1, -1, -1):
                todo += [('outer' if k == 0 else 'inner', l, True, f) for l, f in rings[k]]
            todo += bits
            room = inner
            a = (math.pi / 4, 3 * math.pi / 4)[i % 2]
            if i:
                # where it hangs over nothing, the lines go the way that is held at both ends
                free = [(self.hanging(lines(i, q), lines(i - 1, q)), n, q) for n, q in
                        enumerate((a, math.pi - a, 0.0, math.pi / 2))] if self.hanging(lines(i, a), lines(i - 1, a)) else [(0, 0, a)]
                area_, _, a = min(free)
                air += area_
            region = scan(room, a, s) if room else {}
            # under and over it: other outlines only, and nothing at all at the very bottom and top
            near, near_below = others(i), others(i - 1) if i else None
            below = None
            solid, sparse, bridge, over, plain = [], [], [], [], []
            for n in sorted(region):
                here = region[n]
                cover = covered(near, a, n, here)
                full = [p for p in minus(here, cover) if p[1] - p[0] > 0.3]
                full = whole_row = grow(full, 0.8, here) if full else []
                hang = []
                if i and full:
                    hang = [p for p in minus(full, lines(i - 1, a).get(n, [])) if p[1] - p[0] > 1.5]
                    hang = grow(hang, 0.6, full) if hang else []
                full = minus(full, hang)
                plain += [(n, p) for p in full if p[1] - p[0] > 0.2]
                if full and near_below is not None and dense < 1 and inner_below:
                    if below is None:
                        below = scan(inner_below, a, s)
                    airy = covered(near_below, a, n, both(full, below.get(n, [])))
                    airy = [p for p in airy if p[1] - p[0] > 3]
                    airy = grow(airy, 0.6, full) if airy else []
                    over += [(n, p) for p in airy]
                    full = minus(full, airy)
                solid += [(n, p) for p in full if p[1] - p[0] > 0.2]
                bridge += [(n, p) for p in hang]
                if dense and filled(n, i):
                    sparse += [(n, p) for p in minus(here, whole_row) if p[1] - p[0] > 1.0]
            sags = sags or dense < 0.05 and any(p[1] - p[0] > 10 for _, p in over)
            if sum(p[1] - p[0] for _, p in over) * s < 20:          # a strip on a slope: the walls hold most of it
                solid, over = plain, []
            for kind, part, flow in (('solid', solid, 1.0), ('sparse', sparse, 1.0), ('over', over, round_), ('bridge', bridge, c['bridge_flow'])):
                todo += [(kind, l, False, flow) for l in self.join(part, a, kind)]
            if i and (i % 5 == 1 or self.count < 40):       # a look at some layers says enough
                gone = offset(shape, w / 2 + (len(rings) - 0.5) * s) if inner else []
                got = sum(s * (sum(dist(q, p[(n + 1) % len(p)]) * f[n] for n, q in enumerate(p)) if isinstance(f, list) else length(p) + dist(p[0], p[-1]))
                          for k, p, _, f in todo if k in ('outer', 'inner', 'thin'))
                self.laid += got
                self.wanted += sum(area(l) for l in shape) - sum(area(l) for l in gone)
            for j in list(whole):
                if j[0] < twin[max(0, i - down - 1)]:
                    del whole[j]
            self.paths.append(todo)
        if sum(length(p) for q in self.paths for kind, p, _, _ in q if kind not in ('brim', 'support', 'roof')) < 10:
            raise Refuse('it is only %.1f x %.1f x %.1f mm, so there is almost nothing to print. Was it saved in another unit?' % tuple(self.size))
        if self.wanted and self.laid > 1.12 * self.wanted:
            self.warn.append('parts of it are thinner than two lines (%.1f mm), so those come out a bit fat' % (2 * w))
        thin = self.thin()
        if thin > 0.02:
            self.warn.append('details thinner than %.2f mm are left out' % (w / 2))
        if air > 30 and not self.supported:
            self.warn.append('it has overhangs that want supports (about %.1f cm2), so expect a rough underside there' % (air / 100))
        if sags:
            self.warn.append('with %d%% infill the top has almost nothing under it, so it can sag' % round(100 * dense))
        if base < 20 and not brim:
            self.warn.append('it stands on only %.0f mm2' % base)

    def costs(self):
        """About how long each step takes, compared to the others. Measured on parts from a cube to an 82000 triangle Santa."""
        new = [l for i, l in enumerate(self.outline) if not i or l is not self.outline[i - 1]]
        n = self.count / 1000.0
        corners, each = (sum(len(l) for q in some for l in q) / 1000.0 for some in (self.outline, new))
        walls = 0.06 * each + 0.0125 * len(new)
        helpers = self.helped(new)
        return [('outlines', 0.02 * len(self.mesh.t) / 1000 + 0.026 * corners), ('supports', (0.02 * corners + 4.5 * n) if self.c['supports'] else 0),
                ('walls', walls / helpers if helpers > 1 else 0), ('lines', 0.008 * corners + n + (0 if helpers > 1 else walls)),
                ('file', 0.01 * corners + 1.3 * n + 0.001)]

    def helped(self, shapes):
        """How many copies of this program work on the walls at once, itself included. Starting more takes time and memory."""
        if self.c['helpers'] < 2 or not hasattr(os, 'fork') or sum(len(l) for q in shapes for l in q) < 5000:
            return 1
        return max(1, min(self.c['helpers'], 1 + room()))

    def wall_lines(self, shape, walls):
        """[[(loop, flow)]] from the outside in, and the thin lines for what is left between them.
        Walls take the width that is there. Two lines side by side in a wall get what fits between its faces,
        and what is too narrow for a line of its own, but more than half of one, gets a thin one."""
        w, s = self.w, self.s
        rings = []
        bits, narrow = [], across(shape, w + 0.03)
        for k in range(walls):
            cur = offset(shape, w / 2 + k * s)
            # only where a thin line would fit, as this costs time
            if narrow and any(g is not None and (not k or g >= 2 * s - w / 2) for run in narrow for _, _, g in run):
                space = offset(shape, k * s) if k else shape
                rest = clean(resolve(space + [l[::-1] for l in offset(cur, -w / 2 - 0.01)])) if cur else space
                slim = [l for l in offset(rest, w / 4) if length(l) > 2 * w] if rest else []
                if slim:
                    bits += [('thin', p, True, f) for p, f in fitted(across(slim, w) or [[(l[q - 1], l[q], None) for q in range(len(l))] for l in slim],
                                                                     lambda g: ((w / 2 if g is None else g) + w / 2) / (2 * s))]
            if not cur:
                break
            narrow = across(cur, 2 * s + 0.03)
            most = w / 4 / s + 1                    # wider than that, and a thin line or fill goes in between
            def two(g):
                return g is not None and (g + w) / (2 * s) < most       # two lines side by side, with nothing between them
            rings.append(fitted(narrow, lambda g: (g + w) / (2 * s) if two(g) else 1.0, None if k else lambda g: (g - w) / 4 if two(g) else 0.0)
                         if narrow else [(l, 1.0) for l in cur])
        return rings, bits, offset(shape, w / 2 + (walls - 1) * s + 0.6 * s) if len(rings) == walls else []

    def with_helpers(self, todo, walls):
        """{layer: its walls}, worked out by this program and a few copies of it at once: most of the time goes there.
        A layer that is missing is done the normal way, so nothing depends on a helper."""
        done, pipes = {}, []
        many = self.helped([self.outline[i] for i in todo])
        if many < 2:
            return done
        me = os.getpid()
        ticks = mmap.mmap(-1, 4 * many)                 # how many layers each has done
        gc.collect()
        gc.freeze()                                     # what is there now stays shared, instead of a copy for each

        def work(k, got):
            for n, i in enumerate(todo[k::many]):
                struct.pack_into('<I', ticks, 4 * k, n)
                if k and os.getppid() != me:            # stopped, so stop too: nobody reads this any more
                    os._exit(1)
                if not k:
                    self.progress.at('walls', sum(struct.unpack('<%dI' % many, ticks[:])) / len(todo))
                got[i] = self.wall_lines(self.outline[i], walls)
            return got
        for k in range(1, many):
            try:
                r, w = os.pipe()
            except OSError:
                break
            try:
                child = os.fork()
            except OSError:                             # no memory for another one
                os.close(r)
                os.close(w)
                break
            if not child:
                try:
                    gc.disable()
                    die_with_parent()
                    got = work(k, {})
                    with os.fdopen(w, 'wb') as f:
                        pickle.dump(got, f, 4)
                except BaseException:                   # noqa: B902
                    pass
                finally:
                    os._exit(0)
            os.close(w)
            pipes.append((child, r))
        try:
            work(0, done)
        except Exception:                               # the normal way says what is wrong with it
            pass
        for child, r in pipes:
            while self.progress.tell and not select.select([r], [], [], 1)[0]:
                self.progress.at('walls', sum(struct.unpack('<%dI' % many, ticks[:])) / len(todo))
            try:
                with os.fdopen(r, 'rb') as f:
                    done.update(pickle.load(f))
            except (EOFError, OSError, pickle.UnpicklingError):
                pass
            os.waitpid(child, 0)
        gc.unfreeze()
        ticks.close()
        return done

    def hanging(self, here, under):
        """mm2 that hangs further out than a line can, with nothing under it on one side."""
        air = 0.0
        for n, row in here.items():
            below = under.get(n, [])
            for lo, hi in minus(row, below):
                held = sum(1 for q in below if abs(q[1] - lo) < 0.01) + sum(1 for q in below if abs(q[0] - hi) < 0.01)
                if (hi - lo > 2 * self.h + 0.3 and held < 2) or hi - lo > 15:
                    air += (hi - lo) * self.s
        return air

    def thin(self):
        """The part of the shape no line can reach, looked at in up to 12 layers."""
        lost = whole = 0.0
        for i in range(0, self.count, max(1, self.count // 12)):
            a = sum(area(l) for l in self.outline[i])
            core = offset(self.outline[i], self.w / 4)
            back = offset(core, -self.w / 4) if core else []
            lost += max(0.0, a - sum(area(l) for l in back))
            whole += a
        return lost / whole if whole else 0

    def join(self, part, angle, kind):
        """Fill lines into zigzags: go on to a line next to it when its end is close."""
        c, sn, s = math.cos(angle), math.sin(angle), self.s

        def xy(u, n):
            v = (n - 0.000123) * s
            return u * c - v * sn, u * sn + v * c
        left = {}
        for n, (lo, hi) in part:
            left.setdefault(n, []).append((lo, hi))
        out, pos = [], None
        ends = [(xy(p[0], n), xy(p[1], n)) for n, p in part]
        if kind == 'sparse' or not part:
            # far apart: each on its own, the nearest one next
            while ends:
                if pos is None:
                    a, b = ends.pop(0)
                else:
                    i = min(range(len(ends)), key=lambda k: min(dist(pos, ends[k][0]), dist(pos, ends[k][1])))
                    a, b = ends.pop(i)
                    if dist(pos, b) < dist(pos, a):
                        a, b = b, a
                out.append([a, b])
                pos = b
            return out
        while left:
            n = min(left)
            lo, hi = left[n].pop(0)
            path, u, forward = [xy(lo, n), xy(hi, n)], hi, True
            while True:
                if not left[n]:
                    del left[n]
                n += 1
                nxt = [q for q in left.get(n, []) if abs((q[1] if forward else q[0]) - u) < 2.5 * s]
                if not nxt:
                    break
                q = nxt[0]
                left[n].remove(q)
                a, b = (q[1], q[0]) if forward else q
                path += [xy(a, n), xy(b, n)]
                u, forward = b, not forward
            out.append(path)
        return out

    def fence(self, i):
        shape = self.outline[i]
        for l, f in self.fences:
            if l is shape:
                return f
        self.fences = self.fences[-2:] + [(shape, Fence(shape))]
        return self.fences[-1][1]

    def hidden(self, i, a, b):
        """True when a move stays inside the part and the next layer covers it. Then a drop from the nozzle shows nowhere."""
        if i + 1 >= self.count or dist(a, b) > 40:
            return False
        here, over = self.fence(i), self.fence(i + 1)
        if here.crossed(a, b) or not here.holds(a):
            return False
        return over is here or not over.crossed(a, b) and over.holds(a)

    @staticmethod
    def seam(pts):
        return max(range(len(pts)), key=lambda q: (round(pts[q][1], 1), pts[q][0]))

    def in_order(self, i, pos):
        """The paths of a layer, one piece of the part after the other, and what is closest first. Inside a piece the
        order stays: walls from the inside out, then the fill."""
        paths = self.paths[i]
        head = [p for p in paths if p[0] in ('support', 'roof', 'brim')]
        rest = paths[len(head):]
        seams = [p[1][self.seam(p[1])] for p in rest if p[0] == 'outer' and p[2]]
        edges = sorted((l for l in self.outline[i] if area(l) > 0), key=area)
        boxes = [(min(p[0] for p in l), min(p[1] for p in l), max(p[0] for p in l), max(p[1] for p in l)) for l in edges]
        groups = {}
        for p in rest:
            x, y = p[1][0]
            k = 0
            if len(edges) > 1:
                k = next((n for n, (l, b) in enumerate(zip(edges, boxes)) if b[0] <= x <= b[2] and b[1] <= y <= b[3] and inside((x, y), [l])), -1)
            groups.setdefault(k, []).append(p)
        at = [pos]

        def ready(p):
            """A loop turned so that it starts where it should: an outer wall at the back, and an inner wall next to that spot,
            so the nozzle only steps across to the outer wall."""
            kind, pts, closed, flow = p
            if not closed or kind == 'brim':
                return p
            n = 0
            if kind == 'outer':
                n = self.seam(pts)
            elif seams:
                few = pts[::max(1, len(pts) // 12)]
                x, y = min(seams, key=lambda s: min([(q[0] - s[0]) ** 2 + (q[1] - s[1]) ** 2 for q in few]))
                n = min(range(len(pts)), key=lambda k: (pts[k][0] - x) ** 2 + (pts[k][1] - y) ** 2)
            elif at[0][0] is not None:
                return p
            return (kind, pts[n:] + pts[:n], closed, flow[n:] + flow[:n] if isinstance(flow, list) else flow, True)

        groups = {k: [ready(p) for p in g] for k, g in groups.items()}
        spots = {id(p): (p[1][0],) if len(p) > 4 else p[1][::max(1, len(p[1]) // 4)] if p[2] else (p[1][0], p[1][-1])
                 for g in [head] + list(groups.values()) for p in g}

        def far(p):
            x, y = at[0]
            return min([(q[0] - x) ** 2 + (q[1] - y) ** 2 for q in spots[id(p)]])

        out, left = [], list(groups.values())
        while head or left:
            if head:
                now, head = head, []
            else:
                now = left.pop(min(range(len(left)), key=lambda n: min(map(far, left[n][:20]))) if at[0][0] is not None and len(left) > 1 else 0)
            while now:
                n = next((n for n, p in enumerate(now) if p[0] != now[0][0]), len(now))
                alike, now = now[:n], now[n:]
                while alike:
                    p = alike.pop(min(range(len(alike)), key=lambda k: far(alike[k])) if at[0][0] is not None and 1 < len(alike) < 300 else 0)
                    if p[2] and len(p) == 4:            # start where the nozzle is
                        pts, flow = p[1], p[3]
                        n = min(range(len(pts)), key=lambda q: dist(at[0], pts[q])) if at[0][0] is not None else 0
                        p = (p[0], pts[n:] + pts[:n], True, flow[n:] + flow[:n] if isinstance(flow, list) else flow)
                    out.append(p[:4])
                    if p[2]:
                        at[0] = p[1][0]
                    else:
                        at[0] = p[1][0] if at[0][0] is not None and dist(at[0], p[1][-1]) < dist(at[0], p[1][0]) else p[1][-1]
        return out

    def gcode(self, out):
        c, h, w = self.c, self.h, self.w
        self.fences = []
        x0, y0, x1, y1 = c['bed']
        first = [p for _, path, _, _ in self.paths[0] for p in path]
        box = [min(p[0] for p in first), min(p[1] for p in first), max(p[0] for p in first), max(p[1] for p in first)]
        if not c['round'] and (box[0] < x0 or box[1] < y0 or box[2] > x1 or box[3] > y1):
            raise Refuse('with its brim it does not fit on the bed')
        fil = math.pi * c['filament'] ** 2 / 4
        per_mm = h * self.s / fil
        top = c['max_flow'] * 0.85 / (h * self.s)
        e_all = [0.0]
        t_all = [0.0]
        pos = [None, None]
        lines = []
        rs = c['retract_speed']
        # as fast as the printer allows, within reason: nothing comes out of the nozzle on the way
        travel = min(300, c['max_speed'], max(SPEED['travel'], 0.6 * c['max_speed']))

        moves = []                                  # since the last stop: [(length, speed, x and y direction)]

        def move(p, speed, e=0.0):
            d = dist(pos, p) if pos[0] is not None else 0
            if d > 1e-6:
                moves.append((d, speed, (p[0] - pos[0]) / d, (p[1] - pos[1]) / d))
            pos[0], pos[1] = p
            e_all[0] += e

        def stop(more=0.0):
            t_all[0] += travel_time(moves, c['accel'], c['scv'], c['cruise']) + more
            del moves[:]
        pull = c['retract'] / rs

        def layer(i, slow, todo):
            z = (i + 1) * h
            lines.append('G1 Z%.3f F600' % z)
            stop(h / 10 + 0.01)
            fan = None
            pulled = True
            name = None
            for k, (kind, path, closed, flow) in enumerate(todo):
                pts = list(path)
                if closed:
                    pts.append(pts[0])              # in_order chose the start
                elif pos[0] is not None and dist(pos, pts[-1]) < dist(pos, pts[0]):
                    pts.reverse()
                flows = flow if isinstance(flow, list) else [flow] * len(pts)
                v = min({'bridge': c['bridge_speed'], 'over': min(1.5 * c['bridge_speed'], SPEED['solid'])}.get(kind) or SPEED[kind], top / max(0.1, max(flows)))
                if i == 0:
                    v = min(v, SPEED['first'])
                if kind not in ('bridge', 'over'):
                    v = max(min(v, 10), v * slow)
                far = pos[0] is None or dist(pos, pts[0]) > 1.5
                new = self.body(path[0]) if self.bodies else None
                if not pulled and (new != name or far and (kind == 'outer' or not self.hidden(i, tuple(pos), pts[0]))):
                    lines.append('G1 E-%.3f F%d' % (c['retract'], rs * 60))
                    stop(pull)
                    pulled = True
                if new != name:                         # always with the filament pulled back, so a skipped part leaves nothing behind
                    if name:
                        lines.append('EXCLUDE_OBJECT_END NAME=%s' % name)
                    lines.append('EXCLUDE_OBJECT_START NAME=%s' % new)
                    name = new
                lines.append('G0 X%.3f Y%.3f F%d' % (pts[0][0], pts[0][1], travel * 60))
                move(pts[0], travel)
                if pulled:
                    lines.append('G1 E%.3f F%d' % (c['retract'], rs * 60))
                    stop(pull)
                    pulled = False
                want = 0 if i == 0 else (c['fan_max'] if kind in ('bridge', 'over') or slow < 0.8 else c['fan_min'])
                if want != fan:
                    lines.append('M106 S%d' % round(want * 2.55))
                    fan = want
                lines.append(';TYPE:%s' % {'outer': 'Outer wall', 'inner': 'Inner wall', 'thin': 'Gap infill', 'solid': 'Internal solid infill',
                                           'sparse': 'Sparse infill', 'bridge': 'Bridge', 'over': 'Internal Bridge', 'brim': 'Brim', 'support': 'Support', 'roof': 'Support interface'}[kind])
                f = ' F%d' % round(v * 60)
                for p, flow in zip(pts[1:], flows):
                    d = dist(pos, p)
                    if d < 0.001:
                        continue
                    e = d * per_mm * flow
                    move(p, v, e)
                    lines.append('G1 X%.3f Y%.3f E%.5f%s' % (p[0], p[1], e, f))
                    f = ''
            lines.append('G1 E-%.3f F%d' % (c['retract'], rs * 60))
            stop(pull)
            if name:
                lines.append('EXCLUDE_OBJECT_END NAME=%s' % name)
        body = []
        for i in range(self.count):
            self.progress.at('file', i / self.count)
            keep = (list(pos), e_all[0], t_all[0])
            slow = 1.0
            todo = self.in_order(i, list(pos))
            for _ in range(4):
                pos[:], e_all[0], t_all[0] = list(keep[0]), keep[1], keep[2]
                lines = []
                layer(i, slow, todo)
                took = t_all[0] - keep[2]
                if i == 0 or took >= c['min_layer_time'] or slow <= 0.1:
                    break
                slow = max(0.1, slow * took / c['min_layer_time'] * 0.97)
            body.append('\n'.join(['SET_PRINT_STATS_INFO CURRENT_LAYER=%d' % (i + 1), '_JKS_LAYER_HOOK LAYER=%d' % (i + 1),
                                   ';LAYER_CHANGE', ';Z:%.3f' % ((i + 1) * h), ';HEIGHT:%.3f' % h] + lines))
        grams = e_all[0] * fil / 1000 * DENSITY.get(c['material'].split('-')[0], 1.24)
        self.info = {'layers': self.count, 'grams': round(grams, 1), 'filament_mm': round(e_all[0]), 'seconds': int(t_all[0]),
                     'size': [round(q, 1) for q in self.size], 'layer': h, 'width': w, 'walls': max(1, int(c['walls'])), 'infill': int(round(100 * c['infill'])), 'brim': self.brim, 'supports': self.supported, 'warn': self.warn,
                     'copies': self.copies, 'scale': c['scale'], 'material': c['material'], 'volume': round(self.mesh.volume, 1)}
        tool = c['tool']
        start = ['; generated by JKS little slicer 1', '; file: %s' % ''.join(q for q in c['name'] if 31 < ord(q) < 127),
                 '; layer_height = %s' % h, '; line_width = %s' % w, '; wall_loops = %d' % self.info['walls'], '; sparse_infill_density = %d%%' % self.info['infill'],
                 '; filament_type = %s' % c['material'],
                 '; total filament used [g] = %.2f' % grams, '; estimated printing time = %d s' % self.info['seconds']]
        start += ['; note: %s' % q for q in self.warn] + self.pictures
        for name, (a, b, p, q) in self.bodies:
            start.append('EXCLUDE_OBJECT_DEFINE NAME=%s CENTER=%.2f,%.2f POLYGON=[[%.2f,%.2f],[%.2f,%.2f],[%.2f,%.2f],[%.2f,%.2f]]'
                         % (name, (a + p) / 2, (b + q) / 2, a, b, p, b, p, q, a, q))
        if tool is not None:
            # Happy Hare looks up entry number tool in each list, so every list needs that many
            each = [','.join([str(q)] * (tool + 1)) for q in (c['color'], c['nozzle_temp'], c['material'], c['material'])]
            start += ['MMU_START_SETUP INITIAL_TOOL=%d TOTAL_TOOLCHANGES=0 REFERENCED_TOOLS=%d TOOL_COLORS=%s TOOL_TEMPS=%s TOOL_MATERIALS=%s FILAMENT_NAMES=%s'
                      % (tool, tool, *each), 'MMU_START_CHECK']
        start += ['_JKS_PRINT_START BED_TEMP=%d EXTRUDER_TEMP=%d CHAMBER_TEMP=%d FILAMENT_TYPE=%s NOZZLE_DIAMETER=%s%s LAYER_HEIGHT=%s '
                  'LINE_WIDTH=%s INITIAL_TOOL=%d MESH_MIN=%.1f,%.1f MESH_MAX=%.1f,%.1f WAIT=1'
                  % (c['bed_temp'], c['nozzle_temp'], c['chamber'], c['material'], c['nozzle'],
                     ' NOZZLE_TYPE=%s' % c['nozzle_type'] if c['nozzle_type'] else '', h, w, tool or 0, box[0], box[1], box[2], box[3]),
                  '_JKS_START_WAIT', '_JKS_START_WAIT', 'SET_PRINT_STATS_INFO TOTAL_LAYER=%d' % self.count,
                  'SET_VELOCITY_LIMIT ACCEL=%d' % c['accel'], 'G21', 'G90', 'M83', 'G1 E-%.3f F%d' % (c['retract'], rs * 60)]
        end = ['SET_VELOCITY_LIMIT ACCEL=%d' % (c['max_accel'] or c['accel']), 'M107'] + (['MMU_END'] if tool is not None else []) + ['_JKS_PRINT_END']
        out.write('\n'.join(start) + '\n' + '\n'.join(body) + '\n' + '\n'.join(end) + '\n')
        return self.info


def travel_time(moves, accel, scv, cruise):
    """Seconds for moves [(length, speed, x and y direction)] from stop to stop. The same sums as Klipper's toolhead.py:
    how fast it may take a corner, and with minimum_cruise_ratio how fast it goes on a short line."""
    n = len(moves)
    if not n:
        return 0.0
    turn, full, slow = scv * scv * (math.sqrt(2) - 1), 2.0 * accel, 2.0 * accel * (1 - cruise)
    start, calm = [0.0] * n, [0.0] * n              # speed squared at the start of each move, by both rules
    d0, s0, x0, y0 = moves[0]
    for i in range(1, n):
        d, s, x, y = moves[i]
        most = min(s * s, s0 * s0, start[i - 1] + full * d0)
        cos = x * x0 + y * y0                       # 1: straight on, -1: back
        half = math.sqrt(max(0.5 * (1 + cos), 0.0))
        side = math.sqrt(max(0.5 * (1 - cos), 0.0))
        if half < 1 and side > 0:
            most = min(most, half / (1 - half) * turn, 0.25 * half / side * full * min(d, d0))
        start[i] = most
        calm[i] = min(most, calm[i - 1] + slow * d0)
        d0, s0, x0, y0 = d, s, x, y
    after = after_calm = peak = 0.0
    waiting, plan = 0, []
    for i in range(n - 1, -1, -1):
        d, s = moves[i][0], moves[i][1]
        reach, reach_calm = after + full * d, after_calm + slow * d
        v2, v2_calm, top = min(start[i], reach), min(calm[i], reach_calm), None
        waiting += 1
        if v2_calm < reach_calm:
            if v2_calm + slow * d > after_calm or waiting > 1:
                peak = (v2_calm + reach_calm) / 2
            top = min((v2 + reach) / 2, s * s, peak)
            waiting = 0
        plan.append((d, v2, top, after))
        after, after_calm = v2, v2_calm
    t = last = 0.0
    for d, v2, top, end in reversed(plan):
        if top is None:                             # only slows down
            top = min(last, v2)
        a, b, v = math.sqrt(min(v2, top)), math.sqrt(min(end, top)), math.sqrt(top)
        t += (2 * v - a - b) / accel + (d - (2 * v * v - a * a - b * b) / full) / v
        last = top
    return t


DENSITY = {'PLA': 1.24, 'PETG': 1.27, 'PCTG': 1.23, 'ABS': 1.04, 'ASA': 1.07, 'TPU': 1.21, 'PA': 1.14, 'PC': 1.2, 'HIPS': 1.04, 'PVA': 1.23}


def png(size, rows):
    """A PNG file from rows of RGBA bytes."""
    def part(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + part(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0))
            + part(b'IDAT', zlib.compress(b''.join(b'\0' + bytes(r) for r in rows), 9)) + part(b'IEND', b''))


def draw(tris, size, color=(255, 46, 147)):
    """The part seen from the front, a bit from the right and above: {pixel: brightness} on a square of size x size."""
    a, b = math.radians(30), math.radians(30)
    ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
    # to the right, down on the picture, and towards you
    flat = [[(p[0] * ca + p[1] * sa, (p[0] * sa - p[1] * ca) * sb - p[2] * cb, (p[0] * sa - p[1] * ca) * cb + p[2] * sb) for p in t] for t in tris]
    us, vs = [p[0] for t in flat for p in t], [p[1] for t in flat for p in t]
    u0, v0 = min(us), min(vs)
    wide, high = max(us) - u0, max(vs) - v0
    k = 0.92 * size / max(wide, high, 1e-6)
    du, dv = (size - wide * k) / 2 - u0 * k, (size - high * k) / 2 - v0 * k
    deep, seen = {}, {}
    for t in flat:
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = [(p[0] * k + du, p[1] * k + dv, p[2] * k) for p in t]
        nx, ny, nz = (y1 - y0) * (z2 - z0) - (z1 - z0) * (y2 - y0), (z1 - z0) * (x2 - x0) - (x1 - x0) * (z2 - z0), (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        n = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nz >= 0 or not n:                        # y goes down, so a face you see turns the other way
            continue
        light = 0.35 + 0.65 * max(0.0, (0.35 * nx + 0.75 * ny - 0.56 * nz) / n)
        zx, zy = -nx / nz, -ny / nz                 # how the depth changes along the picture
        for y in range(max(0, math.ceil(min(y0, y1, y2) - 0.5)), min(size - 1, math.floor(max(y0, y1, y2) - 0.5)) + 1):
            c = y + 0.5
            cross = [xa + (c - ya) * (xb - xa) / (yb - ya) for xa, ya, xb, yb in ((x0, y0, x1, y1), (x1, y1, x2, y2), (x2, y2, x0, y0))
                     if (ya <= c) != (yb <= c)]
            if len(cross) < 2:
                continue
            for x in range(max(0, math.ceil(min(cross) - 0.5)), min(size - 1, math.floor(max(cross) - 0.5)) + 1):
                z, at = z0 + (x + 0.5 - x0) * zx + (c - y0) * zy, y * size + x
                if z > deep.get(at, -1e18):
                    deep[at], seen[at] = z, light
    return seen


def thumbnails(tris, big=300, small=32, color=(255, 46, 147)):
    """The two pictures Mainsail, Fluidd and KlipperScreen show, as G-code comments."""
    fine = 2 * big if len(tris) < 60000 else big
    seen, out = draw(tris, fine), []
    for size in (small, big):
        total = [[0.0, 0] for _ in range(size * size)]
        for at, light in seen.items():
            q = total[at // fine * size // fine * size + at % fine * size // fine]
            q[0] += light
            q[1] += 1
        full = [0] * size                           # how many fine pixels go in each column or row
        for i in range(fine):
            full[i * size // fine] += 1
        rows = []
        for y in range(size):
            row = bytearray()
            for x in range(size):
                light, n = total[y * size + x]
                row += bytes([int(v * light / n) for v in color] + [min(255, 255 * n // (full[x] * full[y]))]) if n else b'\0\0\0\0'
            rows.append(row)
        text = base64.b64encode(png(size, rows)).decode('ascii')
        out += ['; thumbnail begin %dx%d %d' % (size, size, len(text))] + ['; ' + text[i:i + 78] for i in range(0, len(text), 78)] + ['; thumbnail end']
    return out


def length(pts):
    return sum(dist(a, b) for a, b in zip(pts, pts[1:]))


def choices(better):
    return [{'side': i, 'size': [int(round(v)) for v in q['size']], 'hang': round(q['hang'] / 100, 1)} for i, q in better]


def run(stl, gcode, cfg, tell=None):
    """Slice one file. Returns what to tell the user, or raises Refuse. tell(percent) hears how far it is."""
    with open(stl, 'rb') as f:
        data = f.read(MAX_BYTES + 1)
    cfg = dict(DEFAULTS, **{k: v for k, v in dict({'name': os.path.basename(stl)}, **cfg).items() if v is not None})
    tris, say = read_model(data)
    del data
    better = []
    try:
        job = Job(tris, cfg)
        job.warn += say
        better = job.better
        job.progress.tell = tell
        if cfg.get('show'):                             # a picture to look at while it works
            show(job.pictures, cfg['show'])
        job.plan()
    except Refuse as e:
        if not better and tris:                     # stopped before it looked: too tall, or it does not fit
            found = bigger(sides(tris), cfg['scale'] / 100.0)
            x0, y0, x1, y1 = cfg['bed']
            k = 0.7 if cfg['round'] else 1
            if 0 <= cfg['side'] < len(found):
                bed = ((x1 - x0) * k - 10, (y1 - y0) * k - 10)
                better = [(i, q) for i, q in enumerate(found) if i != cfg['side'] and q['size'][2] < cfg['height'] - 1
                          and any(a <= bed[0] and b <= bed[1] for a, b in (q['size'][:2], q['size'][1::-1]))][:3]
                now = found[cfg['side']]['size']
                if now[2] < cfg['height'] - 1 and any(a <= bed[0] and b <= bed[1] for a, b in (now[:2], now[1::-1])):
                    better = []                     # its size was not the problem
        e.sides = choices(better)
        raise
    part = gcode + '.part'
    try:
        with open(part, 'w', encoding='ascii', newline='\n') as f:
            info = job.gcode(f)
        os.replace(part, gcode)
    finally:
        if os.path.exists(part):
            os.remove(part)
    info['sides'] = choices(better)
    return info


def look(stl, base, cfg):
    """Which ways can it lie? Prints them at once, and then draws a picture of each, as that takes longer."""
    with open(stl, 'rb') as f:
        tris, _ = read_model(f.read(MAX_BYTES + 1))
    c = dict(DEFAULTS, **cfg)
    found = sides(tris)
    x0, y0, x1, y1 = c['bed']
    k = 100.0 / c['shrink'] if 90 <= c['shrink'] <= 101 else 1.0
    big = bigger(found, c['scale'] / 100.0)
    ways, seen = [], set()
    for i, q in enumerate(big):
        a, b, high = (v * k for v in q['size'])
        fits = math.hypot(a, b) <= x1 - x0 - 10 if c['round'] else any(p <= x1 - x0 - 10 and r <= y1 - y0 - 10 for p, r in ((a, b), (b, a)))
        same = (sorted((round(a), round(b))), round(high), round(q['hang'] / 25), round(q['flat'] / 25))
        if fits and high <= c['height'] - 1 and str(same) not in seen:
            seen.add(str(same))
            ways.append(i)
    if len(ways) > 1:                               # a model with holes is refused before anyone has to choose
        mesh = Mesh(tris)
        for _ in slice_mesh(mesh, [mesh.lo[2] + (mesh.hi[2] - mesh.lo[2]) * (i + 0.5) / 12 for i in range(12)]):
            pass
        del mesh
    best = [i for i, _ in better_sides(big, 0, (x1 - x0 - 10, y1 - y0 - 10), c['height']) if i in ways] + ways + [0]
    print(json.dumps({'found': found, 'ways': ways, 'best': best[0]}), flush=True)
    if len(ways) > 1:
        for i in ways:
            show(thumbnails(lay_down(tris, found[i]['down'])), '%s%d.png' % (base, i))


def keep_memory_free():
    """Use at most 60% of the memory that is free now, so a big part can't push Klipper out."""
    try:
        import resource
        with open('/proc/meminfo') as f:
            free = next(int(q.split()[1]) for q in f if q.startswith('MemAvailable')) * 1024
        most = max(int(free * 0.6), 60 * 1024 * 1024)
        resource.setrlimit(resource.RLIMIT_DATA, (most, most))
    except (ImportError, OSError, StopIteration, ValueError):
        pass                            # not Linux


def die_with_parent():
    """Engine kills a slicer when a print starts. Its helpers have to go at that moment too, not a layer later."""
    try:
        import ctypes
        ctypes.CDLL(None).prctl(1, 9)                   # PR_SET_PDEATHSIG, SIGKILL
    except (ImportError, OSError, AttributeError):
        pass                                            # it still looks between two layers


def spare_cores():
    """How many cores it may use. One stays free for Klipper."""
    try:
        return min(len(os.sched_getaffinity(0)) - 1, 4)
    except (AttributeError, OSError):
        return 0


def room():
    """How many copies of this program fit in the memory that is free now. A copy shares most of it: measured, it
    takes about a quarter of its own. 100 MB stays free for the rest of the printer."""
    try:
        with open('/proc/meminfo') as f:
            free = next(int(q.split()[1]) for q in f if q.startswith('MemAvailable')) / 1024
        with open('/proc/self/statm') as f:
            mine = int(f.read().split()[1]) * os.sysconf('SC_PAGE_SIZE') / 1048576
        return max(0, int((free - 100) / (15 + 0.35 * mine)))
    except (AttributeError, OSError, StopIteration, ValueError, IndexError):
        return 0


def show(pictures, path):
    """Save the biggest picture as a PNG file."""
    try:
        text = '\n'.join(pictures).split('; thumbnail begin ')[1:]
        big = max(text, key=len).split('; thumbnail end')[0]
        with open(path + '.part', 'wb') as f:
            f.write(base64.b64decode(''.join(q.lstrip('; ') for q in big.split('\n')[1:])))
        os.replace(path + '.part', path)
    except (OSError, ValueError):
        pass


def tell(percent):
    """A line for Engine. The last line is the answer."""
    print('%d%%' % percent, flush=True)


def main():
    if len(sys.argv) not in (3, 4):
        print(__doc__)
        return 2
    if hasattr(os, 'nice'):
        os.nice(15)                     # Klipper always comes first
    keep_memory_free()
    t = time.time()
    try:
        cfg = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        if cfg.get('look'):
            look(sys.argv[1], sys.argv[2], cfg)
            return 0
        info = run(sys.argv[1], sys.argv[2], dict({'helpers': spare_cores()}, **cfg), tell)
    except Refuse as e:
        print(json.dumps({'refused': str(e), 'sides': getattr(e, 'sides', []), 'resize': e.resize}))
        return 1
    except MemoryError:
        print(json.dumps({'refused': 'it needs more memory than this printer has free. Use a real slicer for it', 'sides': []}))
        return 1
    info['took'] = round(time.time() - t, 1)
    print(json.dumps(info))
    return 0


if __name__ == '__main__':
    sys.exit(main())
