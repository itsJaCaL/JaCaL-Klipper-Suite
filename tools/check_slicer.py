#!/usr/bin/env python3
"""Tests engine/jks_slicer.py on shapes whose maths is known: is every line inside the part, is a solid layer
really solid, does the plastic add up to the part's volume. The checks do not use the slicer's own geometry."""
import io
import json
import zlib
import base64
import math
import os
import random
import re
import struct
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'engine'))
import jks_slicer as js

BAD, N = [], [0]


def ok(what, cond):
    N[0] += 1
    if not cond:
        BAD.append(what)
        print('ERROR: ' + what)


# ---- shapes: triangles, and a function that says how far a point is outside (negative: inside)
def prism(outer, z0, z1, inner=None):
    """A straight wall around outer, with an optional hole that has as many corners."""
    t, n = [], len(outer)
    for i in range(n):
        a, b = outer[i], outer[(i + 1) % n]
        t += [((*a, z0), (*b, z0), (*b, z1)), ((*a, z0), (*b, z1), (*a, z1))]
        if inner:
            c, d = inner[i], inner[(i + 1) % n]
            t += [((*d, z0), (*c, z0), (*c, z1)), ((*d, z0), (*c, z1), (*d, z1)),
                  ((*a, z1), (*b, z1), (*d, z1)), ((*a, z1), (*d, z1), (*c, z1)),
                  ((*b, z0), (*a, z0), (*c, z0)), ((*b, z0), (*c, z0), (*d, z0))]
        elif 0 < i < n - 1:
            t += [((*outer[0], z1), (*a, z1), (*b, z1)), ((*outer[0], z0), (*b, z0), (*a, z0))]
    return t


def ring(r, n, x=0, y=0):
    return [(x + r * math.cos(2 * math.pi * i / n), y + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def ball(r, n=48, cut=0.75):
    """A ball standing on a flat cut, so it can be printed."""
    rows = []
    lo = -math.acos(1 - cut) if cut < 1 else -math.pi / 2
    lo = -math.asin(cut)
    for k in range(n // 2 + 1):
        a = lo + (math.pi / 2 - lo) * k / (n // 2)
        rows.append((max(r * math.cos(a), 0), r * math.sin(a)))
    t = []
    for (r1, z1), (r2, z2) in zip(rows, rows[1:]):
        for i in range(n):
            a, b = 2 * math.pi * i / n, 2 * math.pi * ((i + 1) % n) / n
            p = [(q * math.cos(w), q * math.sin(w), z) for q, z, w in ((r1, z1, a), (r1, z1, b), (r2, z2, b), (r2, z2, a))]
            t.append((p[0], p[1], p[2]))
            if r2 > 1e-9:
                t.append((p[0], p[2], p[3]))
    r1, z1 = rows[0]
    for i in range(n):
        a, b = 2 * math.pi * i / n, 2 * math.pi * ((i + 1) % n) / n
        t.append(((0, 0, z1), (r1 * math.cos(b), r1 * math.sin(b), z1), (r1 * math.cos(a), r1 * math.sin(a), z1)))
    return t


def out_rect(x0, y0, x1, y1):
    return lambda x, y, z: max(x0 - x, x - x1, y0 - y, y - y1)


def stl(tris, text=False):
    if text:
        return ('solid x\n' + ''.join('facet normal 0 0 0\nouter loop\n' + ''.join('vertex %r %r %r\n' % p for p in t) + 'endloop\nendfacet\n'
                                      for t in tris) + 'endsolid x\n').encode()
    return b'\0' * 80 + struct.pack('<I', len(tris)) + b''.join(struct.pack('<12fH', 0, 0, 0, *t[0], *t[1], *t[2], 0) for t in tris)


CFG = {'picture': False, 'bed': [-150, -150, 150, 150], 'brim': 0}


def cut(tris, **cfg):
    job = js.Job(js.read_stl(stl(tris)), dict(CFG, **cfg))
    job.plan()
    f = io.StringIO()
    info = job.gcode(f)
    return job, info, f.getvalue()


def within(loops, x, y):
    into = False
    for l in loops:
        for (x1, y1), (x2, y2) in zip(l, l[1:] + l[:1]):
            if (y1 <= y) != (y2 <= y) and x1 + (y - y1) * (x2 - x1) / (y2 - y1) > x:
                into = not into
    return into


def shows(job, layer, a, b):
    """A drop from the nozzle on the way from a to b would show: outside the part, or on top of it."""
    n = int(math.dist(a, b) / 0.2) + 1 if hasattr(math, 'dist') else int(math.hypot(a[0] - b[0], a[1] - b[1]) / 0.2) + 1
    return layer >= len(job.outline) or not all(within(job.outline[q], a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
                                                for q in (layer - 1, layer) for k in range(n + 1))


def follow(text, job=None):
    """What the printer would do: {layer: [(kind, x1, y1, x2, y2, e)]}, plus the odd ones out."""
    x = y = z = None
    kind, layers, odd, pulled, layer = '', {}, [], 0.0, 0
    for line in text.splitlines():
        if line.startswith(';TYPE:'):
            kind = line[6:]
        m = re.match(r'_JKS_LAYER_HOOK LAYER=(\d+)', line)
        if m:
            layer = int(m.group(1))
        if not re.match(r'G[01] ', line):
            continue
        a = {k: float(v) for k, v in re.findall(r'([XYZEF])(-?[\d.]+)', line)}
        if 'Z' in a:
            z = a['Z']
        e = a.get('E', 0)
        if 'X' in a:
            if e > 0:
                if pulled > 1e-6:
                    odd.append('prints while pulled back: ' + line)
                layers.setdefault(layer, []).append((kind, x, y, a['X'], a['Y'], e, z))
            elif x is not None and math.hypot(a['X'] - x, a['Y'] - y) > 1.6 and pulled < 0.1 and (not job or shows(job, layer, (x, y), (a['X'], a['Y']))):
                odd.append('travels without pulling back: ' + line)
            x, y = a['X'], a['Y']
        elif 'E' in a:
            pulled -= e
            if pulled < -1e-6:
                odd.append('pushes out more than it pulled: ' + line)
    return layers, odd


def gap(p, segs):
    best = 9e9
    for _, x1, y1, x2, y2, _, _ in segs:
        dx, dy = x2 - x1, y2 - y1
        t = max(0, min(1, ((p[0] - x1) * dx + (p[1] - y1) * dy) / (dx * dx + dy * dy or 1)))
        best = min(best, math.hypot(p[0] - x1 - dx * t, p[1] - y1 - dy * t))
    return best


FIL = math.pi * 1.75 ** 2 / 4


def judge(name, tris, out, vol, box, tol=0.03, solid=0.06, layers_to_look=5, **cfg):
    """out(x, y, z): how far outside. vol: the true volume. box: where to throw the test points."""
    job, info, text = cut(tris, **cfg)
    layers, odd = follow(text, job)
    w = info['width']
    ok('%s: no odd moves %s' % (name, odd[:2]), not odd)
    ok('%s: every layer prints something' % name, len(layers) == info['layers'] and all(layers.values()))
    dz = -min(p[2] for t in tris for p in t)
    cx = [(min(p[i] for t in tris for p in t) + max(p[i] for t in tris for p in t)) / 2 for i in (0, 1)]

    def wide(s):                # as wide as the plastic makes it
        d = math.hypot(s[3] - s[1], s[4] - s[2])
        return s[5] * FIL / d / info['layer'] + info['layer'] * (1 - math.pi / 4) if d > 0.3 else w
    worst = max((out(s[1] + (s[3] - s[1]) * f + cx[0], s[2] + (s[4] - s[2]) * f + cx[1], (n - 0.5) * info['layer'] - dz) + wide(s) / 2, n, s[0])
                for n, q in layers.items() for s in q for f in (0, 0.5, 1))
    ok('%s: every line is inside the part (worst %.3f mm out, layer %d, %s)' % ((name,) + worst), worst[0] < tol)
    rnd = random.Random(1)
    for n in sorted({1, 2} | {info['layers'] - k for k in (0, 1)} if solid else ()):
        pts, miss = 0, 0
        for _ in range(4000):
            x, y = rnd.uniform(box[0], box[2]), rnd.uniform(box[1], box[3])
            if out(x, y, (n - 0.5) * info['layer'] - dz) < -0.12:
                pts += 1
                miss += gap((x - cx[0], y - cx[1]), layers[n]) > w / 2 + 0.03
            if pts >= 400:
                break
        ok('%s: layer %d is solid (%d of %d points missed)' % (name, n, miss, pts), pts > 50 and miss <= solid * pts)
    if vol:
        _, _, text = cut(tris, infill=1, **cfg)
        plastic = sum(s[5] for l in follow(text)[0].values() for s in l) * FIL
        ok('%s: printed full, the plastic is the part (%.1f of %.1f mm3)' % (name, plastic, vol), 0.94 < plastic / vol < 1.03)
    return job, info, text


t0 = time.time()
box = prism(rect(0, 0, 20, 20), 0, 10)
judge('cube', box, out_rect(0, 0, 20, 20), 4000, (0, 0, 20, 20))
judge('cube the 0.6 nozzle way', box, out_rect(0, 0, 20, 20), 4000, (0, 0, 20, 20), nozzle=0.6)
judge('washer', prism(ring(12, 90), 0, 4, ring(5, 90)), lambda x, y, z: max(math.hypot(x, y) - 12, 5 - math.hypot(x, y)),
      90 / 2 * math.sin(2 * math.pi / 90) * (144 - 25) * 4, (-12, -12, 12, 12))
judge('ball', ball(12), lambda x, y, z: math.hypot(x, y) - math.sqrt(max(0, 144 - z * z)), 0, (-12, -12, 12, 12), solid=0, tol=0.06)
star = [((14 if i % 2 else 6) * math.cos(math.pi * i / 5), (14 if i % 2 else 6) * math.sin(math.pi * i / 5)) for i in range(10)]


def poly_out(poly, x, y):
    best, into = 9e9, False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        dx, dy = x2 - x1, y2 - y1
        t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(x - x1 - dx * t, y - y1 - dy * t))
        if (y1 <= y) != (y2 <= y) and x1 + (y - y1) * dx / dy > x:
            into = not into
    return -best if into else best


walls = [t for t in prism(star, 0, 6) if len({p[2] for p in t}) == 2]
caps = [((0, 0, 6), (*star[i], 6), (*star[(i + 1) % 10], 6)) for i in range(10)] + [((0, 0, 0), (*star[(i + 1) % 10], 0), (*star[i], 0)) for i in range(10)]
judge('star', walls + caps, lambda x, y, z: poly_out(star, x, y), 5 * 14 * 6 * math.sin(math.pi / 5) * 6, (-14, -14, 14, 14), tol=0.07)
# two boxes pushed into each other, as many programs export them: one part, printed once
PLUS = [(0, 8), (8, 8), (8, 0), (12, 0), (12, 8), (20, 8), (20, 12), (12, 12), (12, 20), (8, 20), (8, 12), (0, 12)]
cross = prism(rect(0, 8, 20, 12), 0, 4) + prism(rect(8, 0, 12, 20), 0, 4)
judge('two bodies in one', cross, lambda x, y, z: poly_out(PLUS, x, y),
      (80 + 80 - 16) * 4, (0, 0, 20, 20))
judge('two bodies side by side', prism(rect(0, 0, 10, 10), 0, 4) + prism(rect(10, 0, 20, 10), 0, 4), out_rect(0, 0, 20, 10), 800, (0, 0, 20, 10))
step = prism(rect(0, 0, 30, 20), 0, 4) + prism(rect(0, 0, 12, 20), 4, 10)
job, info, text = judge('step', step, lambda x, y, z: out_rect(0, 0, 30, 20)(x, y, z) if z < 4 else out_rect(0, 0, 12, 20)(x, y, z), 0,
                        (0, 0, 30, 20))
rnd = random.Random(2)
top = follow(text)[0][20]
ok('step: the lower step has a closed top', sum(gap((rnd.uniform(13, 29) - 15, rnd.uniform(1, 19) - 10), top) > info['width'] / 2 + 0.03
                                                 for _ in range(300)) < 12)
_, _, text = cut(box)
seg = follow(text)[0]
ok('sparse inside, solid at top and bottom', {s[0] for s in seg[25]} == {'Outer wall', 'Inner wall', 'Sparse infill'}
   and all('Sparse infill' not in {s[0] for s in seg[n]} for n in (1, 4, 46, 50)))
ok('infill really is about 15 %', 0.10 < sum(s[5] for s in seg[25] if s[0] == 'Sparse infill') * FIL / 0.2 / (20 - 2.6) ** 2 < 0.20)
for want in (0, 5, 10, 15, 20, 25, 30, 40, 50, 70, 100):
    # walls and infill are what was typed, measured in the layers that are not covered
    for walls in (1, 4):
        _, info, text = cut(prism(rect(0, 0, 60, 60), 0, 10), infill=want / 100.0, walls=walls, brim=0)
        seg_ = follow(text)[0]
        got = [sum(s[5] for s in seg_[n] if s[0] == 'Sparse infill') * FIL / 0.2 / (60 - 2 * walls * 0.41) ** 2 for n in range(20, 30)]
        ok('%d %% infill with %d walls is %.1f %%' % (want, walls, 1000 * sum(got) / 100), abs(sum(got) / len(got) - want / 100.0) < 0.012 + 0.04 * want / 100)
        lines_ = len({round(s[2], 2) for s in seg_[25] if 'wall' in s[0] and abs(s[2] - s[4]) < 0.001 and abs(s[1] - s[3]) > 40})
        ok('%d walls: %d lines' % (walls, lines_), lines_ == 2 * walls and info['walls'] == walls and info['infill'] == want)
        ok('says when the top can sag', any('sag' in q for q in info['warn']) == (want < 5))
hashes = {hash(cut(box)[2]) for _ in range(2)}
ok('the same file gives the same G-code', len(hashes) == 1)
text_box = js.read_stl(stl(box, text=True))
ok('text and binary STL are the same', [tuple(map(tuple, t)) for t in text_box] == [tuple(map(tuple, t)) for t in js.read_stl(stl(box))])
inside_out = [(a, c, b) for a, b, c in box]
ok('an inside out model still prints', abs(cut(inside_out)[1]['grams'] - cut(box)[1]['grams']) < 0.05)
bridge = prism(rect(0, 0, 4, 10), 0, 6) + prism(rect(16, 0, 20, 10), 0, 6) + prism(rect(0, 0, 20, 10), 6, 9)
_, info, text = cut(bridge)
seg = follow(text)[0]
ok('a bridge is printed as one', 'Bridge' in {s[0] for s in seg[31]} and 'Bridge' not in {s[0] for n in seg if n != 31 for s in seg[n]})
ok('bridge lines are held at both ends', all(max(abs(s[1]), abs(s[3])) > 6 and min(abs(s[1]), abs(s[3])) > 5.5 and s[1] * s[3] < 0
   for s in seg[31] if s[0] == 'Bridge' and abs(s[1] - s[3]) > 1) and any(s[0] == 'Bridge' and abs(s[1] - s[3]) > 11 for s in seg[31]))
ok('a short bridge gives no warning', not any('overhang' in w for w in info['warn']))
side = [((y, x, z), (b, a, c), (e, d, f)) for (x, y, z), (d, e, f), (a, b, c) in bridge]
turned = follow(cut(side)[2])[0]
ok('a bridge the other way turns the lines', any(s[0] == 'Bridge' and abs(s[2] - s[4]) > 11 for s in turned[31]))
def refused(tris, **cfg):
    try:
        cut(tris, **cfg)
    except js.Refuse as e:
        return str(e)
    return ''


def supported(name, tris, out, **cfg):
    """Supports: clear of the part, standing on something, and really under what hangs."""
    job, info, text = cut(tris, **cfg)
    layers, odd = follow(text, job)
    w, h = info['width'], info['layer']
    cx = [(min(p[i] for t in tris for p in t) + max(p[i] for t in tris for p in t)) / 2 for i in (0, 1)]
    ok('%s: has supports, no odd moves %s' % (name, odd[:1]), info['supports'] and not odd)
    near, lost, seen = 9, [], 0
    top = lambda x, y, n: out(x + cx[0], y + cx[1], (n - 0.5) * h)
    for n, segs in layers.items():
        for s in segs:
            if not s[0].startswith('Support'):
                continue
            seen += 1
            steps = max(1, int(math.hypot(s[3] - s[1], s[4] - s[2]) / 0.7))
            for k in range(steps + 1):
                x, y = s[1] + (s[3] - s[1]) * k / steps, s[2] + (s[4] - s[2]) * k / steps
                near = min(near, top(x, y, n))
                if n > 1:
                    near = min(near, top(x, y, n - 1))
                if n < info['layers']:
                    if top(x, y, n + 1) < -0.01:
                        lost.append(('touches above', n, x, y))
                if n > 1 and k in (0, steps // 2, steps):
                    reach = 1.7 if s[0] != 'Support' or abs(s[4] - s[2]) > 0.01 else 0.35      # the hop between two walls may bridge
                    if gap((x, y), layers[n - 1]) > reach and (n < 3 or top(x, y, n - 2) > 0.75):
                        lost.append(('stands on nothing', s[0], n, round(x, 2), round(y, 2)))
    ok('%s: at least 0.45 mm beside the part (%.2f)' % (name, near - w / 2), near - w / 2 > 0.45)
    ok('%s: supports hold up and stay clear %s' % (name, lost[:3]), seen > 0 and len(lost) <= seen * 0.01)
    return info, layers, cx


def hangs(name, layers, cx, n, spots):
    """Every spot under the hanging layer n has a support line close to it, two layers down."""
    roof = [s for s in layers[n - 2] if s[0].startswith('Support')]
    far = [p for p in spots if gap((p[0] - cx[0], p[1] - cx[1]), roof) > 1.0]
    ok('%s: held everywhere (%d of %d spots not)' % (name, len(far), len(spots)), len(spots) > 20 and len(far) <= 0.03 * len(spots))


def box_out(*boxes):
    def f(x, y, z):
        d = [math.hypot(max(b[0] - x, x - b[3], 0), max(b[1] - y, y - b[4], 0)) or max(b[0] - x, x - b[3], b[1] - y, y - b[4])
             for b in boxes if b[2] <= z < b[5]]
        return min(d) if d else 9e9
    return f


def boxes(*bs):
    return [t for b in bs for t in prism(rect(b[0], b[1], b[3], b[4]), b[2], b[5])]


# the STLs that come with JKS
def shipped(name, **cfg):
    out = io.StringIO()
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'test_files', name), 'rb') as f:
        job = js.Job(js.read_stl(f.read()), dict(cfg))
    job.plan()
    job.gcode(out)
    return job


for name, volume, cfg in (('cube_20mm.stl', 8000, {}), ('scraper.stl', 8900, {}), ('3DBenchy_nosupport.stl', 15550, {'supports': False})):
    job = shipped(name, **cfg)
    grown = sum(sum(js.area(l) for l in q) for q in job.outline) * job.h
    ok('%s: its volume is right (%.0f)' % (name, grown), abs(grown - volume) < volume * 0.02)
    ok('%s: no supports %s' % (name, job.warn), not job.supported and (cfg or not job.warn))
rnd = random.Random(5)
B = [(0, 0, 0, 10, 20, 6), (0, 0, 6, 30, 20, 9)]
info, layers, cx = supported('shelf', boxes(*B), box_out(*B))
hangs('shelf', layers, cx, 31, [(rnd.uniform(11.5, 29.5), rnd.uniform(0.5, 19.5)) for _ in range(300)])
B = [(8, 8, 0, 12, 12, 8), (0, 0, 8, 20, 20, 10)]
info, layers, cx = supported('table on one leg', boxes(*B), box_out(*B))
hangs('table', layers, cx, 41, [p for p in ((rnd.uniform(0.5, 19.5), rnd.uniform(0.5, 19.5)) for _ in range(300)) if max(abs(p[0] - 10), abs(p[1] - 10)) > 3.5])
B = [(0, 0, 0, 30, 20, 3), (0, 0, 3, 8, 20, 10), (0, 0, 10, 26, 20, 12)]
info, layers, cx = supported('a shelf over the part', boxes(*B), box_out(*B))
hangs('over the part', layers, cx, 51, [(rnd.uniform(9.5, 25.5), rnd.uniform(0.5, 19.5)) for _ in range(300)])
B = [(0, 0, 0, 20, 20, 10), (0, 0, 10, 5, 20, 14), (15, 9, 5, 26, 11, 14)]
supported('a small arm', boxes(*B), box_out(*B))
B = [(0, 0, 0, 20, 20, 4), (18, 4, 2.4, 18.5, 4.5, 2.5)]
B = [(0, 0, 0, 20, 20, 6), (24, 8, 3, 26, 10, 6), (0, 0, 6, 26, 20, 8)]
info, layers, cx = supported('starts in mid air', boxes(*B), box_out(*B))
hangs('mid air bit', layers, cx, 16, [(rnd.uniform(24.1, 25.9), rnd.uniform(8.1, 9.9)) for _ in range(60)])
B = [(0, 0, 0, 20, 4, 14), (24, 1, 6, 24.5, 2, 9), (20, 0, 9, 26, 4, 10)]
info, layers, cx = supported('a sliver in mid air', boxes(*B), box_out(*B))
ok('sliver: a support right under it', gap((24.25 - cx[0], 1.5 - cx[1]), [s for s in layers[29] if s[0].startswith('Support')]) < 0.8)
B = [(0, 0, 0, 20, 4, 14), (20.2, 0, 6, 21.2, 4, 9), (20, 0, 9, 21.4, 4, 10), (21.4, 0, 0, 24.2, 4, 14)]
ok('mid air right beside a wall: no room, so it refuses', 'no support fits' in refused(boxes(*B)))
B = [(0, 0, 0, 20, 4, 14), (20.6, 1, 6, 21.4, 2, 9), (20, 0, 9, 22.2, 4, 10), (22.2, 0, 0, 24.2, 4, 14)]
ok('a tiny one there: it warns', any('mid-air' in w for w in cut(boxes(*B))[1]['warn']))
ok('a tiny one, supports off: still warns', any('mid-air' in w for w in cut(boxes(*B), supports=False)[1]['warn']))
job = js.Job(box, {})
line, wall = [(0, 0), (0, 5), (0, 10)], [((-3, y), (3, y)) for y in (0, 2.7, 5.4, 8.1)]
ok('a roof line needs walls or the part under it', job.carried(line, wall, [], 1.65) and job.carried(line, [], [rect(-1, -1, 1, 11)], 1.65)
   and not job.carried(line, [], [], 1.65) and not job.carried(line, [((5, 0), (9, 0))], [], 1.65))
# a slot of 1.9 mm: a roof line along it would fit, a wall across it would not
B = [(0, 0, 0, 20, 4, 14), (0, 5.9, 0, 20, 10, 14), (8, 4, 9, 12, 5.9, 14), (-6, 0, 12, 0, 10, 14)]
_, info, text = cut(boxes(*B))
layers = follow(text)[0]
cx = (7.0, 5.0)
lone = [n for n, q in layers.items() if n > 2 for s in q if s[0] == 'Support interface'
        and gap(((s[1] + s[3]) / 2, (s[2] + s[4]) / 2), layers[n - 1] + layers[n - 2]) > 1.7]
ok('a slot: no roof lines on air %s' % lone[:4], info['supports'] and not lone)
cone = [t for t in ball(12, cut=0.75)]
for what, tris in (('cube', box), ('bridge', bridge), ('washer', prism(ring(12, 90), 0, 4, ring(5, 90))), ('ball on a wide foot', cone)):
    ok('%s: no supports where none are needed' % what, not cut(tris)[1]['supports'])
low = ball(12, n=60, cut=0.93)
_, info, text = cut(low)
ok('ball on a small foot: supports under its lower side only', info['supports'] and 0.6 < max(n for n, s in follow(text)[0].items()
   if any(q[0].startswith('Support') for q in s)) * 0.2 < 1.6)
ok('supports work with a brim and other nozzles', all(cut(boxes((0, 0, 0, 10, 20, 6), (0, 0, 6, 30, 20, 9)), **c)[1]['supports']
                                                       for c in ({'brim': 5}, {'nozzle': 0.6}, {'nozzle': 0.25}, {'nozzle': 0.8})))
shelf = prism(rect(0, 0, 10, 20), 0, 6) + prism(rect(0, 0, 30, 20), 6, 9)
ok('a shelf in the air gives a warning', any('overhang' in w for w in cut(shelf, supports=False)[1]['warn']))

# speeds, flow, temperatures, the JKS lines
_, info, text = cut(box, material='PETG', nozzle_temp=245, bed_temp=80, max_flow=4, fan_min=30, fan_max=60, layer=0.2, min_layer_time=0)
fast, x, y = 0, 0, 0
speed = 0
for line in text.splitlines():
    a = {k: float(v) for k, v in re.findall(r'([XYEF])(-?[\d.]+)', line)} if re.match('G[01] ', line) else {}
    speed = a.get('F', speed)
    if 'X' in a:
        d = math.hypot(a['X'] - x, a['Y'] - y)
        if a.get('E', 0) > 0 and d > 0.5:
            fast = max(fast, a['E'] * FIL / d * speed / 60)
        x, y = a['X'], a['Y']
ok('never over the max flow (%.2f of 4 mm3/s)' % fast, 3 < fast <= 4)
start = next(l for l in text.splitlines() if l.startswith('_JKS_PRINT_START'))
ok('the start line', all(w in start.split() for w in ('BED_TEMP=80', 'EXTRUDER_TEMP=245', 'FILAMENT_TYPE=PETG', 'NOZZLE_DIAMETER=0.4', 'WAIT=1',
                                                      'MESH_MIN=-9.8,-9.8', 'MESH_MAX=9.8,9.8')))
ls = text.splitlines()
ok('waits twice, ends with JKS', ls[ls.index(start) + 1:ls.index(start) + 3] == ['_JKS_START_WAIT'] * 2 and ls[-1] == '_JKS_PRINT_END')
ok('a hook on every layer', [int(l.split('=')[1]) for l in ls if l.startswith('_JKS_LAYER_HOOK')] == list(range(1, info['layers'] + 1)))
ok('fan off on layer 1, then what the material wants', [l for l in ls if l.startswith('M106')][:2] == ['M106 S0', 'M106 S76'])
ok('nothing sets flow or pressure advance: JKS owns those', not re.search('M221|PRESSURE_ADVANCE|M900', text))
small = cut(prism(rect(0, 0, 6, 6), 0, 6))[1]
ok('a tiny part slows down for its layer time', small['seconds'] / small['layers'] > 6)
ok('no MMU lines without an MMU', 'MMU' not in text)
text = cut(box, tool=3)[2]
ok('MMU: its lines, with the tool', 'MMU_START_SETUP INITIAL_TOOL=3' in text and 'INITIAL_TOOL=3 MESH' in text and text.endswith('MMU_END\n_JKS_PRINT_END\n'))
for t in (0, 1, 3, 11):
    line = next(l for l in cut(box, tool=t, material='ABS', nozzle_temp=250)[2].split('\n') if l.startswith('MMU_START_SETUP'))
    lists = {k: v.split(',') for k, v in re.findall(r'(TOOL_\w+|FILAMENT_NAMES)=(\S+)', line)}
    ok('MMU: T%d has its own entry in every list: %s' % (t, line), len(lists) == 4 and all(len(v) > t and v[t] for v in lists.values())
       and lists['TOOL_TEMPS'][t] == '250' and lists['TOOL_MATERIALS'][t] == 'ABS')
wide = cut(box, shrink=99.0)[1]
ok('shrinkage makes it bigger', wide['size'][0] == 20.2)
tall = cut(prism(rect(0, 0, 8, 8), 0, 40), brim=None)[1]
ok('a slim part gets a brim', tall['brim'] == 5 and cut(box, brim=None)[1]['brim'] == 0)
ok('ABS gets a brim', cut(box, brim=None, material='ABS-GF')[1]['brim'] == 5)
job, info, text = cut(box, brim=5)
first = [s for s in follow(text)[0][1] if s[0] == 'Brim']
ok('the brim is outside and touches', first and min(max(abs(s[1]), abs(s[2])) for s in first) > 10 and 14 < max(abs(s[1]) for s in first) < 15.1)
foot = follow(cut(box, elephant_foot=0.2)[2])[0]
ok('elephant foot: only the first layer is smaller', abs(max(s[1] for s in foot[1]) - 9.575) < 0.02 and abs(max(s[1] for s in foot[2]) - 9.775) < 0.02)


# what it refuses
ok('a hole in the model', 'holes' in refused(box[2:]))
ok('a part in mid air', 'mid air' in refused(prism(rect(0, 0, 20, 20), 0, 4) + prism(rect(30, 0, 40, 10), 2, 6), supports=False))
ok('parts above each other', 'nothing at' in refused(prism(rect(0, 0, 20, 20), 0, 4) + prism(rect(0, 0, 20, 20), 6, 9)))
ok('too big', '500' in refused(prism(rect(0, 0, 560, 20), 0, 4), bed=[0, 0, 900, 900]))
job, info, text = cut(prism(rect(0, 0, 280, 20), 0, 1), bed=[0, 0, 300, 300])
ok('280 mm long is fine on a big bed', info['size'][0] == 280 and not follow(text, job)[1])
job, info, text = cut(prism(rect(0, 0, 180, 20), 0, 1), bed=[0, 0, 100, 200])
ok('it is turned a quarter when only that fits', info['size'][:2] == [20, 180])

# the height a part really gets
ok('a 0.3 mm plate says it prints 0.2 mm', any('0.30 mm tall and prints 0.20' in w for w in cut(prism(rect(0, 0, 20, 20), 0, 0.3))[1]['warn']))
ok('no height note when it is close', not any('tall and prints' in w for w in cut(prism(rect(0, 0, 20, 20), 0, 4.1))[1]['warn']))

# never more plastic per second than the hotend can melt, also on thick lines and bridges
def flow_peak(text):
    x = y = v = most = 0.0
    for line in text.splitlines():
        if line[:3] in ('G0 ', 'G1 '):
            w = {q[0]: float(q[1:]) for q in line.split()[1:]}
            a, b, v = w.get('X', x), w.get('Y', y), w.get('F', v)
            d = math.hypot(a - x, b - y)
            if w.get('E', 0) > 0 and d > 0.5:
                most = max(most, w['E'] * math.pi * 1.75 ** 2 / 4 / d * v / 60)
            x, y = a, b
    return most


gate = prism(rect(0, 0, 4, 12), 0, 10) + prism(rect(20, 0, 24, 12), 0, 10) + prism(rect(0, 0, 24, 12), 10, 14)
for nz, limit, more in ((1.2, 10.0, {}), (0.4, 1.0, {}), (0.8, 5.0, {'bridge_flow': 1.4, 'bridge_speed': 60}), (0.4, 30.0, {})):
    peak = flow_peak(cut(gate, nozzle=nz, max_flow=limit, brim=5, **more)[2])
    ok('nozzle %s: at most %s mm3/s (%.1f)' % (nz, limit, peak), 0 < peak <= limit * 1.03)

# random piles of boxes and posts: no crash, nothing beside the bed, a fair amount of plastic
dice = random.Random(610)
for n in range(40):
    pile = []
    for _ in range(dice.randint(1, 5)):
        x, y, z = dice.randint(0, 25), dice.randint(0, 25), dice.choice([0, 0, dice.randint(1, 12)])
        a, b, t = dice.uniform(0.5, 25), dice.uniform(0.5, 25), dice.uniform(0.5, 15)
        pile += prism(rect(x, y, x + a, y + b) if dice.random() < 0.6 else ring(a / 2 + 0.5, dice.randint(3, 20), x + 10, y + 10), z, z + t)
    if n % 3 == 0:
        k = [dice.gauss(0, 1) for _ in range(3)]
        pile = js.lay_down(pile, tuple(q / math.sqrt(sum(v * v for v in k)) for q in k))
    what, nz = 'random pile %d' % n, dice.choice([0.25, 0.4, 0.6, 1.0])
    try:
        job, info, text = cut(pile, nozzle=nz, max_flow=8.0, bed=[0, 0, 120, 120])
    except js.Refuse:
        continue
    except Exception as e:                              # noqa: BLE001
        ok('%s: %r' % (what, e), False)
        continue
    xy = [(float(a), float(b)) for a, b in re.findall(r'^G1 X(\S+) Y(\S+) E', text, re.M)]
    ok(what + ': on the bed', xy and all(0 <= a <= 120 and 0 <= b <= 120 for a, b in xy))
    ok(what + ': flow', flow_peak(text) <= 8.0 * 1.03)

# supports that can never come out
room = [(a, c, b) for a, b, c in prism(rect(5, 5, 25, 25), 5, 15)]
job, info, _ = cut(prism(rect(0, 0, 30, 30), 0, 20) + room)
ok('supports in a closed space: says they stay in there', info['supports'] and any('closed space' in w for w in info['warn']))
table = js.lay_down(prism([(0, 0), (4, 0), (4, 16), (26, 16), (26, 20), (0, 20)], 0, 30), (0.0, -1.0, 0.0))
job, info, _ = cut(table)
ok('supports you can reach: no such note', info['supports'] and not any('closed space' in w for w in info['warn']))
job, info, _ = cut(prism(rect(0, 0, 30, 30), 0, 20) + room, supports=False)
ok('no supports, no note', not any('closed space' in w for w in info['warn']))

# which side lies on the bed
def key(q):
    return tuple(int(round(v)) for v in q)


stool = js.lay_down(prism([(0, 0), (40, 0), (40, 4), (4, 4), (4, 20), (0, 20)], 0, 30), (0.0, -1.0, 0.0))      # an L, standing
found = js.sides(stool)
ok('sides: as in the file first', key(found[0]['down']) == (0, 0, -1) and found[0]['hang'] == 0 and sorted(found[0]['size'][:2]) == [30, 40] and found[0]['size'][2] == 20)
upside = js.lay_down(stool, (0.0, 0.0, 1.0))
ok('turned over: the volume stays', abs(js.Mesh(upside).volume - js.Mesh(stool).volume) < 0.01)
found = js.sides(upside)
ok('upside down L: a lot hangs, about 36 x 30 (%s)' % found[0]['hang'], abs(found[0]['hang'] - 1080) < 1)
ok('upside down L: the best side needs nothing', found[1]['hang'] == 0 and found[1]['flat'] >= 1000)
job, info, _ = cut(upside)
ok('it offers better sides', info['supports'] and job.better and all(q['hang'] == 0 for _, q in job.better))
j2, i2, _ = cut(upside, side=job.better[0][0])
ok('the side it offers prints without supports', not i2['supports'] and i2['size'] == [round(v, 1) for v in job.better[0][1]['size']])
ok('nothing to offer when it already lies well', not cut(stool)[0].better and not cut(box)[0].better)
tray = js.lay_down(prism([(50, 0), (100, 0), (100, 10), (60, 10), (55, 6), (45, 6), (40, 10), (0, 10), (0, 0)], 0, 100), (0.0, 1.0, 0.0))
found = js.sides(tray)
ok('a flat box with a groove below: standing on its edge would hang less', found[0]['hang'] > 900 and any(q['hang'] < 1 and q['size'][2] > 90 for q in found))
ok('but only the flat way is offered', [q['size'][2] for _, q in cut(tray)[0].better] == [10])
turned = js.lay_down(stool, (0.36, 0.48, -0.8))
found = js.sides(turned)
j3, i3, _ = cut(turned, side=1)
ok('a part drawn at an angle can be laid flat', not i3['supports'] and abs(j3.mesh.volume - js.Mesh(stool).volume) < 1 and i3['size'][2] in (20.0, 30.0, 40.0))
ok('a side that is not there', 'no side' in refused(box, side=9))
ok('a ball has no other side', len(js.sides(ball(12))) == 1)
import tempfile                                          # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, 'tall.stl')
    with open(path, 'wb') as f:
        f.write(stl(prism(rect(0, 0, 20, 20), 0, 100)))
    try:
        js.run(path, path + '.gcode', {'height': 90})
        ok('too tall: refused', False)
    except js.Refuse as e:
        ok('too tall: it says which way it fits %s' % e.sides, e.sides and e.sides[0]['size'][2] == 20)
ok('does not fit this bed', 'does not fit' in refused(prism(rect(0, 0, 120, 20), 0, 4), bed=[0, 0, 100, 100]))
ok('does not fit a round bed', 'does not fit' in refused(prism(rect(0, 0, 90, 90), 0, 4), bed=[-60, -60, 60, 60], round=True))
ok('too tall for this printer', 'tall' in refused(prism(rect(0, 0, 20, 20), 0, 100), height=90))
ok('drawn in metres', 'metres' in refused(prism(rect(0, 0, 0.02, 0.02), 0, 0.01)))
ok('thinner than half a line', 'thinner than half a line' in refused(prism(rect(0, 0, 0.15, 20), 0, 4)))
ok('a thin detail is left out, and it says so', any('left out' in w for w in cut(prism(rect(0, 0, 10, 10), 0, 4) + prism(rect(10, 4, 40, 4.15), 0, 4))[1]['warn']))
# narrow walls: the lines take the width that is there, never more plastic than wall, and nothing sticks out
for nozzle in (0.4, 0.8):
    for t in (0.6, 0.75, 1.0, 1.1, 1.25, 1.7, 2.0, 2.2, 2.45, 2.75, 3.0, 3.6, 4.4, 5.2):
        t = round(t * nozzle, 3)
        for what, tris, full, off in (
                ('wall', prism(rect(0, 0, 30, t), 0, 4), 30 * t, lambda x, y: max(abs(x) - 15, abs(y) - t / 2)),
                ('tube', prism(ring(10, 64), 0, 4, ring(10 - t, 64)), 32 * math.sin(2 * math.pi / 64) * (100 - (10 - t) ** 2),
                 lambda x, y: max(math.hypot(x, y) - 10, 10 - t - math.hypot(x, y)) - 0.02)):
            job, info, text = cut(tris, nozzle=nozzle, brim=0, supports=False)
            mid = follow(text)[0][info['layers'] // 2]
            got = sum(q[5] for q in mid) * FIL / full / info['layer']
            ok('%s of %.2f mm, nozzle %s: the plastic fits (%.2f)' % (what, t, nozzle, got), 0.97 < got < 1.03)
            wide = lambda q: q[5] * FIL / info['layer'] / math.hypot(q[3] - q[1], q[4] - q[2])
            out = max(off((q[1] + q[3]) / 2, (q[2] + q[4]) / 2) + wide(q) / 2 for q in mid if math.hypot(q[3] - q[1], q[4] - q[2]) > 0.2)
            ok('%s of %.2f mm, nozzle %s: nothing sticks out (%.3f)' % (what, t, nozzle, out), out < 0.05)
slot = [(0, 0), (20, 0), (20, 20), (10.1, 20), (10.1, 5), (10, 5), (10, 20), (0, 20)]
slot = [t for t in prism(slot, 0, 4) if len({p[2] for p in t}) == 2]          # no top or bottom needed to look at its walls
job = js.Job(slot, dict(CFG, brim=0, supports=False))
job.outlines()
flows = [f for ring in job.wall_lines(job.outline[10], 3)[0] for _, q in ring for f in (q if isinstance(q, list) else [q])]
ok('a slot between two thick walls leaves their lines alone (%.2f to %.2f)' % (min(flows), max(flows)), min(flows) == max(flows) == 1)
one = follow(cut(prism(rect(0, 0, 30, 0.95), 0, 4), walls=1, brim=0)[2])[0][10]
ok('one wall each side, and no gap between them', 0.97 < sum(q[5] for q in one) * FIL / 0.2 / (30 * 0.95) < 1.03)
fins = prism(rect(0, 0, 20, 20), 0, 4) + prism(rect(20, 5, 32, 5.35), 0, 4) + prism(rect(20, 12, 32, 12.6), 0, 4)
mid = follow(cut(fins, brim=0, infill=1)[2])[0][10]
ok('fins on a block are printed to the end', all(max(max(q[1], q[3]) for q in mid if abs((q[2] + q[4]) / 2 - y) < 0.4) > 15.5 for y in (-4.8, 2.3)))
ok('and the plastic is the part', 0.94 < sum(q[5] for q in mid) * FIL / 0.2 / (400 + 12 * 0.95) < 1.03)
for what, data in (('empty', b''), ('text', b'hello'), ('cut off', stl(box)[:-60]), ('no triangles', stl([])), ('nan', stl([((float('nan'),) * 3,) * 3])),
                   ('half a text file', stl(box, text=True)[:-300].rsplit(b'vertex', 1)[0]), ('a huge count', b'\0' * 80 + b'\xff\xff\xff\xff')):
    try:
        js.read_stl(data)
        ok('damaged file: ' + what, False)
    except js.Refuse:
        ok('damaged file: ' + what, True)

# many odd shapes: it must slice them right or refuse, never crash
crashed, wrong = [], []
for seed in range(60):
    rnd = random.Random(seed)
    shape = []
    for _ in range(rnd.randint(1, 5)):
        x, y, r = rnd.uniform(-12, 12), rnd.uniform(-12, 12), rnd.uniform(1.5, 12)
        pts = ring(r, rnd.choice((3, 4, 5, 8, 31)), x, y)
        if rnd.random() < 0.5:
            pts = [(round(a), round(b)) for a, b in pts]        # lots of shared and touching edges
        if abs(js.area(pts)) > 2:
            shape.append((pts if js.area(pts) > 0 else pts[::-1]))
    if not shape:
        continue
    try:
        job, info, text = cut([t for p in shape for t in prism(p, 0, 1.0)], infill=1)
    except js.Refuse as e:
        if 'tangled' in str(e) or 'holes' in str(e):
            wrong.append((seed, str(e)))
        continue
    except Exception as e:
        crashed.append((seed, repr(e)))
        continue
    layers, odd = follow(text, job)
    c = [(min(p[i] for s in shape for p in s) + max(p[i] for s in shape for p in s)) / 2 for i in (0, 1)]
    for _ in range(150):
        k, x, y, X, Y, _, _ = rnd.choice(layers[3])
        p = ((x + X) / 2 + c[0], (y + Y) / 2 + c[1])
        if not js.inside(p, shape):
            wrong.append((seed, 'a line outside at %.2f %.2f' % p))
            break
    if odd:
        wrong.append((seed, odd[0]))
ok('odd shapes: no crash %s' % crashed[:3], not crashed)
ok('odd shapes: right %s' % wrong[:3], not wrong)

# compared with OrcaSlicer this pulled back up to 11 times as often, and went to and fro between the pieces of a layer
job, info, text = cut(box, infill=0.15)
pulls = text.count('G1 E-') / info['layers']
ok('a cube pulls back about twice a layer (%.1f)' % pulls, pulls < 2.6)
job, info, text = cut([t for n in range(4) for t in prism(rect(n * 20, 0, n * 20 + 12, 12), 0, 4)])
for n, q in follow(text)[0].items():
    spots = [int((s[1] + 36) // 20) for s in q]
    hops = sum(a != b for a, b in zip(spots, spots[1:]))
    if hops != 3:
        break
ok('four blocks: one after the other, %d hops in layer %d' % (hops, n), hops == 3)
# labels: every body that stands apart has a name, so Klipper can skip one
def labels(text):
    """{name: box} and {name: extruding moves}. A skipped body must leave no pull-back behind, so each stretch adds up to 0."""
    boxes = {m[0]: [float(q) for q in re.findall(r'-?[\d.]+', m[1])] for m in re.findall(r'EXCLUDE_OBJECT_DEFINE NAME=(\S+) CENTER=\S+ POLYGON=(\S+)', text)}
    boxes = {n: (q[0], q[1], q[4], q[5]) for n, q in boxes.items()}
    now, x, y, pull, moves, wrong = None, 0, 0, 0, {}, []
    for line in text.splitlines():
        a = {k: float(v) for k, v in re.findall(r' ([XYE])(-?[\d.]+)', line)} if re.match('G[01] ', line) else {}
        if line.startswith('EXCLUDE_OBJECT_START'):
            wrong += ['two at once: ' + line] if now else []
            now, pull = line.split('NAME=')[1], 0
        elif line.startswith('EXCLUDE_OBJECT_END'):
            wrong += ['wrong end: ' + line] if line.split('NAME=')[1] != now else []
            wrong += ['%s ends %.2f mm off' % (now, pull)] if abs(pull) > 1e-6 else []
            now = None
        elif 'X' in a:
            if a.get('E', 0) > 0:
                wrong += ['no label: ' + line] if now not in boxes else []
                moves.setdefault(now, []).append((x, y, a['X'], a['Y']))
            x, y = a['X'], a['Y']
        elif 'E' in a and now:
            pull += a['E']
    return boxes, moves, wrong


apart = [t for dx, dy in ((0, 0), (30, 0), (0, 30), (30, 30)) for t in prism(rect(dx, dy, dx + 20, dy + 20), 0, 4)]
for what, tris, n, more in (('four blocks', apart, 4, {}), ('four blocks with brims', apart, 4, {'brim': 4}), ('one box', box, 1, {}),
                            ('a hollow box', box + [t[::-1] for t in prism(rect(5, 5, 10, 10), 3, 6)], 1, {}),
                            ('stacked bodies', prism(rect(0, 0, 20, 20), 0, 4) + prism(rect(5, 5, 15, 15), 4, 8), 1, {}),
                            ('two tables', [t for d in (0, 40) for t in prism(rect(d + 8, 8, d + 12, 12), 0, 10) + prism(rect(d, 0, d + 20, 20), 10, 12)], 2, {})):
    boxes, moves, wrong = labels(cut(tris, label=True, name='my part.stl', **more)[2])
    ok('labels, %s: %s %s' % (what, sorted(boxes), wrong[:2]), len(boxes) == n and not wrong and sorted(moves) == sorted(boxes))
    room = 0.1 + more.get('brim', 0) + (4 if 'tables' in what else 0)
    far = [(b, s) for b, q in moves.items() for s in q for x, y in (s[:2], s[2:]) if not (boxes[b][0] - room <= x <= boxes[b][2] + room and boxes[b][1] - room <= y <= boxes[b][3] + room)]
    ok('and every move is in its own part, %s: %s' % (what, far[:2]), not far)
close = [t for d in (0, 11.1) for t in prism(rect(d, 0, d + 10, 0.4), 0, 2)]
boxes, moves, wrong = labels(cut(close, label=True, nozzle=0.2, brim=3)[2])
ok('two thin walls end to end: a short hop, and still a pull-back: %s' % wrong[:2], len(boxes) == 2 and not wrong)
ok('a name Klipper can read', sorted(labels(cut(apart, label=True, name='my part (2).stl')[2])[0]) == ['my_part_2_%d' % n for n in (1, 2, 3, 4)])
ok('no labels without [exclude_object]', 'EXCLUDE' not in cut(apart)[2])
plain = [q for q in cut(box, label=True)[2].splitlines() if not q.startswith('EXCLUDE')]
ok('one part: the same moves with and without', plain == cut(box)[2].splitlines())

# the pictures, read the way Moonraker's metadata.py does
def pictures(text):
    out = {}
    for m in re.finditer(r"(thumbnail(?:_[A-Za-z0-9]+)?) begin([;/\+=\w\s]+?); \1 end", text):
        got = re.split(r"\r?\n", m.group(2).replace('; ', ''))
        w, h, n = [int(q) for q in re.findall(r'\d+', got[0])]
        data = ''.join(got[1:-1])
        ok('the length of the %d picture' % w, len(data) == n and w == h)
        raw = base64.b64decode(data)
        ok('it is a PNG', raw[:8] == b'\x89PNG\r\n\x1a\n' and struct.unpack('>II', raw[16:24]) == (w, h))
        size = struct.unpack('>I', raw[33:37])[0]
        flat = zlib.decompress(raw[41:41 + size])
        ok('whole', len(flat) == h * (4 * w + 1))
        out[w] = [[tuple(flat[y * (4 * w + 1) + 1 + 4 * x:][:4]) for x in range(w)] for y in range(h)]
    return out


# a plate with a post on its front right corner
post = prism(rect(0, 0, 40, 40), 0, 4) + prism(rect(30, 0, 40, 10), 4, 30)
text = cut(post, picture=True)[2]
pic = pictures(text[:200000])
ok('two pictures %s' % sorted(pic), sorted(pic) == [32, 300])
big = pic[300]
seen = [(x, y) for y in range(300) for x in range(300) if big[y][x][3] > 128]
ok('it fills the picture', 250 < max(max(q) for q in seen) - min(min(q) for q in seen) < 290)
high = [x for x, y in seen if y < min(q[1] for q in seen) + 40]
ok('the post is up, to the right of the middle', 150 < sum(high) / len(high) < 250)
left, right = big[200][60], max((big[y][x] for x, y in seen), key=sum)
ok('see-through around it', big[0][0][3] == 0 and big[299][0][3] == 0)
ok('the top is lighter than the sides', len({big[y][x][:3] for x, y in seen}) >= 3 and right[0] > 200)
ok('the start line is still close to the top', text.index('_JKS_PRINT_START') < 300000)
ok('no picture when it is off', 'thumbnail' not in cut(post)[2])
keep, js.draw = js.draw, None
ok('a picture that fails does not stop the slicing', '_JKS_PRINT_END' in cut(post, picture=True)[2])
js.draw = keep
flat_ = js.thumbnails([((0, 0, 0), (1, 0, 0), (1, 0, 0))])
ok('nothing to see: still a picture', len(pictures('\n'.join(flat_))) == 2)

# the first solid layer over infill: round threads, slower, with the fan, across the infill lines
job, info, text = cut(box, infill=0.15)
seg = follow(text)[0]
over = {n: [s for s in q if s[0] == 'Internal Bridge'] for n, q in seg.items()}
ok('one layer goes over the infill %s' % [n for n in over if over[n]], [n for n in over if over[n]] == [46])
long_ = [s for s in over[46] if math.hypot(s[3] - s[1], s[4] - s[2]) > 3]
thick = [2 * math.sqrt(s[5] * FIL / math.hypot(s[3] - s[1], s[4] - s[2]) / math.pi) for s in long_]
ok('with threads almost as thick as the nozzle (%.2f to %.2f)' % (min(thick), max(thick)), 0.36 < min(thick) and max(thick) < 0.41)
way = lambda s: math.degrees(math.atan2(s[4] - s[2], s[3] - s[1])) % 180
fill = [s for s in seg[45] if s[0] == 'Sparse infill']
ok('across the infill under it', all(abs(abs(way(a) - way(b)) - 90) < 1 for a in long_ for b in fill))
part = text.split(';TYPE:Internal Bridge')[1].split(';TYPE')[0]
ok('slower, at %s' % re.findall(r'E[\d.]+ F(\d+)', part)[0], re.findall(r'E[\d.]+ F(\d+)', part)[0] == '%d' % (1.5 * js.DEFAULTS['bridge_speed'] * 60))
ok('with the fan', 'M106 S255' in cut(box, infill=0.15, fan_min=20)[2].split('LAYER=46\n;LAYER')[1].split(';TYPE:Internal Bridge')[0])
ok('not in a part that is full', 'Internal Bridge' not in cut(box, infill=1)[2])
ok('and the step has it under its lower top too', {n for n, q in follow(cut(step)[2])[0].items() for s in q if s[0] == 'Internal Bridge'} == {16, 46})
hill = [t for n in range(16) for t in prism(rect(0, 0, 60 - 2 * n, 9), n * 0.4, n * 0.4 + 0.4)]
ok('no crumbs of it on a slope', not any(s[0] == 'Internal Bridge' for n, q in follow(cut(hill)[2])[0].items() if n < 28 for s in q))
lid = follow(cut(prism(rect(0, 0, 20, 20), 0, 4) + prism(rect(0, 0, 30, 20), 4, 5), supports=False)[2])[0][21]
edge = max(max(s[1], s[3]) for s in lid if s[0] == 'Internal Bridge')
ok('it stops at the walls under it (%.1f)' % edge, 2 < edge < 4.7)
ok('a nozzle of 0.8 keeps to its max flow', flow_peak(cut(box, nozzle=0.8, max_flow=8)[2]) <= 8 * 0.86)
for wide in (0.6, 0.75, 0.9, 1.0, 1.3):
    job, info, text = cut(prism(rect(0, 0, 30, wide), 0, 4), brim=0)
    edge = max(max(abs(s[2]), abs(s[4])) + (s[5] * FIL / abs(s[3] - s[1]) / 0.2 + 0.2 * (1 - math.pi / 4)) / 2
               for s in follow(text)[0][10] if abs(s[3] - s[1]) > 5)
    ok('a wall of %.2f mm comes out %.2f mm wide' % (wide, 2 * edge), abs(2 * edge - wide) < 0.045)

# almost nothing to print, layers that are the same, and helpers
try:
    cut(prism(rect(0, 0, 0.3, 3), 0, 0.2))
    ok('a speck is refused', False)
except js.Refuse as e:
    ok('a speck is refused: %s' % e, 'almost nothing' in str(e))
ok('a small pin is not', cut(prism(rect(0, 0, 2, 2), 0, 3))[1]['seconds'] > 5)
job = cut(prism(ring(12, 7), 0, 6))[0]
ok('a straight wall is worked out once: %d' % len({id(q) for q in job.outline}), len({id(q) for q in job.outline}) <= 2)
sq = [[(0, 0), (10, 0), (10, 10), (0, 10)]]
ok('alike: a point more on a side', js.alike(sq, [[(0, 0), (4, 0.004), (10, 0), (10, 10), (0, 10)]]))
ok('alike: a dent is a difference', not js.alike(sq, [[(0, 0), (4, 0.05), (10, 0), (10, 10), (0, 10)]]))
ok('alike: a small nick is a difference', not js.alike(sq, [[(0, 0), (4, 0), (4.5, 0.1), (5, 0), (10, 0), (10, 10), (0, 10)]]))
ok('alike: another size, or one loop more', not js.alike(sq, [[(0, 0), (10, 0), (10, 10.03), (0, 10.03)]]) and not js.alike(sq, sq + sq))
cone = []                                               # leans in 0.0008 mm a layer: too little to see, but it adds up
for n in range(40):
    a, b = rect(n * 0.0008, n * 0.0008, 20 - n * 0.0008, 20 - n * 0.0008), rect((n + 1) * 0.0008, (n + 1) * 0.0008, 20 - (n + 1) * 0.0008, 20 - (n + 1) * 0.0008)
    lo, hi = n * 0.2, (n + 1) * 0.2
    for k in range(4):
        p, q, u, v = a[k - 1], a[k], b[k], b[k - 1]
        cone += [((*p, lo), (*q, lo), (*u, hi)), ((*p, lo), (*u, hi), (*v, hi))]
    if n in (0, 39):
        c, z = (a, lo) if n == 0 else (b, hi)
        cone += [((*c[0], z), (*c[1], z), (*c[2], z))[::1 if n else -1], ((*c[0], z), (*c[2], z), (*c[3], z))[::1 if n else -1]]
job = cut(cone)[0]
off = max(abs((max(x for x, _ in job.outline[k][0]) - min(x for x, _ in job.outline[k][0])) - (20 - (k + 0.5) * 0.0016)) for k in range(1, job.count))
ok('a wall that leans in very slowly still does: %.3f' % off, off < 0.03 and len({id(q) for q in job.outline}) > 2)
# print time: what Klipper's own toolhead.py makes of the same moves
square = [(20, 90, 1, 0), (20, 90, 0, 1), (20, 90, -1, 0), (20, 90, 0, -1)]
zigzag = [(3, 110, 1, 0), (0.45, 110, 0, 1), (3, 110, -1, 0), (0.45, 110, 0, 1)] * 10
circle = [(0.5, 50, math.cos(k / 10), math.sin(k / 10)) for k in range(63)]
for name, path, one, two in (('square', square, 0.9992, 0.9255), ('zigzag', zigzag, 1.7356, 1.0124), ('circle', circle, 0.6467, 0.6362)):
    got = js.travel_time(path, 3000, 5, 0.5), js.travel_time(path, 8000, 12, 0)
    ok('print time of a %s: %.4f %.4f' % ((name,) + got), abs(got[0] - one) < 2e-4 and abs(got[1] - two) < 2e-4)
ok('no moves take no time', js.travel_time([], 3000, 5, 0.5) == 0)

# the inner wall ends next to where the outer wall starts, so nothing is pulled back and nothing strings
for name, shape in (('ball', ball(12)), ('two boxes', prism(rect(0, 0, 30, 20), 0, 4) + prism(rect(40, 0, 60, 20), 0, 4))):
    text, steps, at, last, pulls = cut(shape)[2], [], None, '', 0
    for line in text.splitlines():
        m = re.match(r'G[01] X(-?[\d.]+) Y(-?[\d.]+)', line)
        if m:
            p = float(m.group(1)), float(m.group(2))
            if line[1] == '0':
                step = math.hypot(p[0] - at[0], p[1] - at[1]) if at else 0
            at = p
        elif line.startswith('G1 E-'):
            pulls += 1
        elif line.startswith(';TYPE:'):
            if (last, line) == (';TYPE:Inner wall', ';TYPE:Outer wall'):
                steps.append((step, pulls))
            last, pulls = line, 0
        elif line.startswith(';LAYER'):
            last = ''
    near = sum(1 for d, n in steps if d < 1.5 and not n)
    ok('%s: %d of %d outer walls start next to the inner one' % (name, near, len(steps)), len(steps) > 15 and near >= 0.45 * len(steps))

# acceleration: set for the print, and given back
text = cut(prism(rect(0, 0, 10, 10), 0, 2), accel=4200, max_accel=9000, max_speed=400)[2]
limits = re.findall(r'^SET_VELOCITY_LIMIT .*$', text, re.M)
ok('acceleration is set and given back: %r' % limits, limits == ['SET_VELOCITY_LIMIT ACCEL=4200', 'SET_VELOCITY_LIMIT ACCEL=9000'])
ok('acceleration is set before the first line and given back after the last', text.index(limits[0]) < text.index(';TYPE') < text.rindex(' E0.') < text.index(limits[1]))
for most, want in ((400, 240), (765, 300), (100, 100), (200, 150)):
    got = {int(f) for f in re.findall(r'^G0 .*F(\d+)', cut(prism(rect(0, 0, 10, 10), 0, 2), max_speed=most)[2], re.M)}
    ok('travel at %d mm/s when the limit is %d: %r' % (want, most, got), got == {want * 60})

# which ways can it lie, before it slices, and how far it is
def look_at(tris, **c):
    d = tempfile.mkdtemp()
    f = os.path.join(d, 'p.stl')
    with open(f, 'wb') as h:
        h.write(b'\0' * 80 + struct.pack('<I', len(tris)) + b''.join(struct.pack('<12fH', 0, 0, 0, *a, *b, *e, 0) for a, b, e in tris))
    was, sys.stdout = sys.stdout, io.StringIO()
    try:
        js.look(f, os.path.join(d, 'x_'), c)
        return json.loads(sys.stdout.getvalue()), sorted(q for q in os.listdir(d) if q != 'p.stl')
    finally:
        sys.stdout = was


got, pics = look_at(prism(rect(0, 0, 20, 20), 0, 20))
ok('a cube has nothing to choose: %r' % got['ways'], len(got['ways']) == 1 and not pics)
plate = js.lay_down(prism(rect(0, 0, 60, 80), 0, 5), (0.0, 1.0, 0.0))
got, pics = look_at(plate)
flat_ = [i for i in got['ways'] if got['found'][i]['size'][2] == 5]
ok('a plate on its edge can lie flat: %r %r' % (got['ways'], pics), got['ways'][0] == 0 and flat_ and pics == ['x_%d.png' % i for i in got['ways']])
got, pics = look_at(plate, bed=[0, 0, 100, 100], height=50)
ok('only what fits: %r' % got, got['ways'] and all(got['found'][i]['size'][2] < 50 for i in got['ways']) and got['best'] in got['ways'])
got, pics = look_at(plate, bed=[0, 0, 30, 30], height=30)
ok('nothing fits: %r' % got['ways'], got['ways'] == [] and not pics)
try:
    look_at(plate[3:])
    ok('holes are refused before you choose', False)
except js.Refuse as e:
    ok('holes are refused before you choose', 'holes' in str(e))
for name, tris, c in (('plate', plate, {}), ('ball', ball(14, 60), {}), ('ball with helpers', ball(14, 90), {'helpers': 3}), ('no supports', ball(14, 60), {'supports': False})):
    job, seen = js.Job([tuple(q) for q in tris], dict({'bed': [0, 0, 220, 220]}, **c)), []
    job.progress.tell = seen.append
    job.plan()
    job.gcode(io.StringIO())
    ok('progress of a %s goes up to the end: %r' % (name, seen[-3:]), seen == sorted(set(seen)) and seen[0] >= 0 and 90 <= seen[-1] <= 99 and len(seen) > 5)
    ok('%s: what a step costs is a number: %r' % (name, job.progress.steps), all(q >= 0 for _, q in job.progress.steps) and sum(q for _, q in job.progress.steps) > 0)
found = js.sides(plate)
ok('sides that were worked out before give the same part', all(js.Job(plate, {'side': i, 'sides': json.loads(json.dumps(found))}).size == js.Job(plate, {'side': i}).size for i in range(len(found))))

# ---- more of the same part, another size
cube_ = prism(rect(0, 0, 20, 20), 0, 6)


def made(tris, **c):
    job = js.Job(tris, dict({'bed': [0, 0, 220, 220], 'label': True, 'picture': False}, **c))
    job.plan()
    f = io.StringIO()
    info = job.gcode(f)
    return job, info, f.getvalue()


one = made(cube_)
for n in (2, 3, 7):
    job, info, text = made(cube_, copies=n)
    names = re.findall(r'^EXCLUDE_OBJECT_DEFINE NAME=(\S+)', text, re.M)
    ok('%d copies: each has its own name: %r' % (n, names), len(set(names)) == n == info['copies'] and not info['warn'])
    ok('%d copies: that many times the plastic: %r %r' % (n, info['filament_mm'], one[1]['filament_mm']), abs(info['filament_mm'] / (n * one[1]['filament_mm']) - 1) < 0.02)
    boxes = [b for _, b in job.bodies]
    ok('%d copies: apart, on the bed, in the middle' % n, all(min(b[0] for b in boxes) >= 5 and max(b[2] for b in boxes) <= 215 for _ in (0,))
       and all(a[2] + 4.9 < b[0] or b[2] + 4.9 < a[0] or a[3] + 4.9 < b[1] or b[3] + 4.9 < a[1] for i, a in enumerate(boxes) for b in boxes[:i])
       and abs(min(b[0] for b in boxes) + max(b[2] for b in boxes) - 220) < 0.1 and abs(min(b[1] for b in boxes) + max(b[3] for b in boxes) - 220) < 0.1)
    for b in boxes:                                     # every copy is really printed, up to the top
        top = text.split(';LAYER_CHANGE')[-1]
        ok('%d copies: the top layer of each' % n, any(b[0] < float(x) < b[2] and b[1] < float(y) < b[3] for x, y in re.findall(r'^G1 X([\d.]+) Y([\d.]+) E', top, re.M)))
job, info, _ = made(prism(rect(0, 0, 90, 30), 0, 2), copies=20)
ok('as many as fit, and it says so: %r %r' % (info['copies'], info['warn']), 4 <= info['copies'] < 20 and '%d of the 20 copies fit' % info['copies'] in info['warn'][0])
job, info, _ = made(prism(rect(0, 0, 150, 60), 0, 2), copies=2, brim=0)
ok('two long ones side by side', info['copies'] == 2 and not info['warn'])
job, info, _ = made(prism(rect(0, 0, 200, 60), 0, 2), copies=3, bed=[0, 0, 120, 220], brim=0)
ok('long ones turned to fit: %r' % info['size'], info['copies'] == 1 and info['size'][:2] == [60, 200])
job, info, text = made(cube_, copies=30, bed=[-60, -60, 60, 60], round=True)
ok('round bed: all inside the circle: %r' % info['copies'], info['copies'] > 1 and all(math.hypot(float(x), float(y)) <= 56 for x, y in re.findall(r'^G1 X(-?[\d.]+) Y(-?[\d.]+) E', text, re.M)))
for bad in (0, 1):
    ok('copies=%r is one' % bad, made(cube_, copies=bad)[1]['copies'] == 1)
for size, wide, deep, n, want in (((20, 20), 100, 100, 4, 4), ((20, 20), 100, 100, 50, 16), ((90, 20), 100, 100, 9, 4), ((101, 20), 100, 100, 3, 0)):
    got = js.layout(size, wide, deep, n, 5)
    ok('layout %r of %d: %r' % (size, n, got), (min(n, got[0] * got[1]) if got else 0) == want)
job, info, _ = made(cube_, scale=150)
ok('150%%: %r' % info['size'], info['size'] == [30, 30, 9])
ok('150%: the volume goes with it', abs(info['volume'] / one[1]['volume'] - 1.5 ** 3) < 0.001)
job, info, _ = made([tuple(tuple(q / 25.4 for q in p) for p in t) for t in cube_], scale=2540)
ok('drawn in inches: %r' % info['size'], info['size'] == [20, 20, 6])
try:
    made([tuple(tuple(q / 25.4 for q in p) for p in t) for t in cube_])
    ok('drawn in inches: says what to do', False)
except js.Refuse as e:
    ok('drawn in inches: says what to do', '2540%' in str(e))
tee = [tuple(t) for t in js.lay_down(prism(rect(0, 0, 40, 60), 0, 5), (0.0, 1.0, 0.0))]
a_, b_ = look_at(tee)[0], look_at(tee, scale=50)[0]
ok('another size: the same sides under the same numbers', a_['found'] == b_['found'] and set(b_['ways']) <= set(range(len(a_['found']))))
ok('the sides are still right at another size', all(made(tee, side=i, scale=200, sides=a_['found'])[1]['size'][2] == round(2 * a_['found'][i]['size'][2], 1) for i in a_['ways']))

# ---- 3MF
CORE = 'http://schemas.microsoft.com/3dmanufacturing/core/2015/02'


def mesh_xml(tris):
    pts = sorted({p for t in tris for p in t})
    at = {p: i for i, p in enumerate(pts)}
    return '<mesh><vertices>%s</vertices><triangles>%s</triangles></mesh>' % (
        ''.join('<vertex x="%r" y="%r" z="%r"/>' % tuple(float(q) for q in p) for p in pts), ''.join('<triangle v1="%d" v2="%d" v3="%d" paint_color="4"/>' % tuple(at[p] for p in t) for t in tris))


def zipped(**files):
    f = io.BytesIO()
    with zipfile.ZipFile(f, 'w', zipfile.ZIP_DEFLATED) as z:
        for n, text in files.items():
            z.writestr({'main': '3D/3dmodel.model', 'obj': '3D/Objects/object_1.model', 'conf': 'Metadata/model_settings.config', 'gcode': 'Metadata/plate_1.gcode'}[n], text)
    return f.getvalue()


def model(objects, items, unit='millimeter', head=''):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n%s<model unit="%s" xmlns="%s" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"><metadata name="Title">a</metadata>'
            '<resources>%s</resources><build>%s</build></model>' % (head, unit, CORE, objects, items))


def span(tris):
    return [round(max(p[i] for t in tris for p in t) - min(p[i] for t in tris for p in t), 3) for i in range(3)]


def full(tris):
    return round(js.Mesh(tris).volume, 1)


M = mesh_xml(cube_)
got, say = js.read_model(zipped(main=model('<object id="1" type="model">%s</object>' % M, '<item objectid="1"/>')))
ok('3MF: the same part as the STL', sorted(map(sorted, got)) == sorted(map(sorted, [tuple(tuple(float(q) for q in p) for p in t) for t in cube_])) and not say)
ok('3MF: slices', made(got)[1]['size'] == [20, 20, 6])
got, _ = js.read_model(zipped(main=model('<object id="1">%s</object>' % M, '<item objectid="1" transform="2 0 0 0 1 0 0 0 1 5 5 5"/>', 'centimeter')))
ok('3MF: unit and transform: %r' % span(got), span(got) == [400, 200, 60] and min(p[0] for t in got for p in t) == 50)
got, _ = js.read_model(zipped(main=model('<object id="1">%s</object>' % M, '<item objectid="1" transform="0 1 0 -1 0 0 0 0 1 0 0 0"/><item objectid="1" transform="-1 0 0 0 1 0 0 0 1 100 0 0"/><item objectid="1" printable="0"/>')))
ok('3MF: a turned and a mirrored one, and one that is switched off: %r' % full(got), len(got) == 2 * len(cube_) and full(got) == round(2 * 20 * 20 * 6, 1))
orca = dict(main=model('<object id="3" type="model"><components><component p:path="/3D/Objects/object_1.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
                       '<component p:path="/3D/Objects/object_1.model" objectid="2" transform="1 0 0 0 1 0 0 0 1 0 0 6"/></components></object><object id="4"><components><component p:path="/3D/Objects/object_1.model" objectid="1"/></components></object>',
                       '<item objectid="3" transform="1 0 0 0 1 0 0 0 1 50 50 0"/><item objectid="4" transform="1 0 0 0 1 0 0 0 1 400 50 0"/>'),
            obj=model('<object id="1" type="model">%s</object><object id="2" type="model">%s</object>' % (M, M), ''))
ok('3MF from Orca: parts in other files: %r' % span(js.read_model(zipped(**orca))[0]), span(js.read_model(zipped(**orca))[0]) == [370, 20, 12])
part = '<config><object id="3"><metadata key="name" value="x"/><part id="1" subtype="normal_part"/><part id="2" subtype="%s"/></object>%s</config>'
plate_ = '<plate><metadata key="plater_id" value="%d"/><model_instance><metadata key="object_id" value="%d"/></model_instance></plate>'
got, say = js.read_model(zipped(conf=part % ('modifier_part', plate_ % (1, 3) + plate_ % (2, 4)), **orca))
ok('3MF from Orca: no modifier, only the first plate: %r %r' % (span(got), say), span(got) == [20, 20, 6] and len(say) == 1 and '2 plates' in say[0])
for name, data, word in (('hole', zipped(conf=part % ('negative_part', ''), **orca), 'negative'), ('sliced', zipped(gcode='G28'), 'sliced already'), ('empty', zipped(main=model('', '')), 'nothing to print'),
                         ('cut off', zipped(**orca)[:900], 'damaged'), ('not xml', zipped(main='hello'), 'damaged'), ('entity', zipped(main=model('', '', head='<!DOCTYPE a [<!ENTITY b "c">]>')), 'does not belong'),
                         ('bad number', zipped(main=model('<object id="1">%s</object>' % M.replace('x="0.0"', 'x="abc"'), '<item objectid="1"/>')), 'damaged'),
                         ('not a number', zipped(main=model('<object id="1">%s</object>' % M.replace('x="0.0"', 'x="nan"'), '<item objectid="1"/>')), 'damaged'),
                         ('corner that is not there', zipped(main=model('<object id="1">%s</object>' % M.replace('v1="0"', 'v1="99"'), '<item objectid="1"/>')), 'damaged'),
                         ('negative corner', zipped(main=model('<object id="1">%s</object>' % M.replace('v1="0"', 'v1="-1"'), '<item objectid="1"/>')), 'damaged'),
                         ('itself', zipped(main=model('<object id="1"><components><component objectid="1"/></components></object>', '<item objectid="1"/>')), 'damaged'),
                         ('missing file', zipped(main=orca['main']), 'damaged'), ('missing object', zipped(main=model('', '<item objectid="7"/>')), 'damaged')):
    try:
        js.read_model(data)
        ok('3MF %s: refused' % name, False)
    except js.Refuse as e:
        ok('3MF %s: refused with a reason: %s' % (name, e), word in str(e))
rnd_ = random.Random(5)
whole_ = zipped(**orca)
for _ in range(150):                                    # damaged on the way: a reason, never a crash
    data = bytearray(whole_)
    for _ in range(rnd_.randint(1, 6)):
        data[rnd_.randrange(4, len(data))] = rnd_.randrange(256)
    try:
        js.read_model(bytes(data))
    except js.Refuse:
        pass
    except Exception as e:
        ok('3MF with random damage: %r' % e, False)
ok('3MF with random damage', True)


def helped_with(places):
    was, js.room = js.room, lambda: places
    try:
        return few[1].helped(few[1].outline)
    finally:
        js.room = was


if hasattr(os, 'fork'):
    ball_ = ball(14, 90)
    few = [js.Job([tuple(t) for t in ball_], {'bed': [0, 0, 220, 220], 'helpers': k}) for k in (0, 3)]
    texts = []
    for job in few:
        job.plan()
        f = io.StringIO()
        job.gcode(f)
        texts.append(f.getvalue())
    ok('with helpers: the same file', texts[0] == texts[1])
    got = few[1].with_helpers(list(range(few[1].count)), 3)
    ok('the helpers did the work', len(got) == few[1].count)
    ok('with little memory free: no helpers', helped_with(0) == 1 and helped_with(1) == 2 and helped_with(9) == 3)
    few[1].wall_lines = None                            # they all fail
    ok('a helper that fails is no problem', few[1].with_helpers(list(range(few[1].count)), 3) == {})
print('%d problem(s). %d slicer checks ran in %.0f s.' % (len(BAD), N[0], time.time() - t0))
sys.exit(1 if BAD else 0)
