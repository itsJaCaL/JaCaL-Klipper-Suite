"""Draw a brim around the parts in a file that is sliced already.

It finds the outer walls of the first layer, draws rings around them, and puts those in right before the first line of
the part. The rest of the file is copied as it is, so a big print takes no more memory than a small one.

    python jks_brim.py in.gcode out.gcode '{"width": 8, "bed": [0, 0, 220, 220]}'
"""
import json
import math
import os
import re
import sys

import jks_slicer
from jks_convert import DENSITY, Refuse, base, item, number, settings, spell

MARK = '; JKS drew a brim in this file'
LEAST = 2.0         # mm: less brim than this holds nothing
PIECE = 0.5         # mm: how fine a ring is looked at where something is in the way
EDGE = 1.5          # mm to stay off the edge of the bed
LAYER = (';LAYER_CHANGE', '; CHANGE_LAYER', ';LAYER:')
SHIELD = 3          # a skirt that goes on longer than so many layers is a draft shield
INSIDE = ('infill', 'inner', 'perimeter', 'surface', 'skin', 'fill', 'gap', 'ironing', 'bridge', 'thin')


def label(line):
    """What a ;TYPE: line means for the first layer."""
    n = line.split(':', 1)[1].strip().lower()
    if n in ('custom', 'none', 'undefined', ''):
        return 'custom'
    if 'skirt' in n or n == 'draft shield':             # PrusaSlicer says Skirt/Brim and Cura SKIRT for both
        return 'skirt'
    if 'brim' in n:
        return 'brim'
    if n in ('outer wall', 'external perimeter', 'wall-outer', 'overhang wall', 'overhang perimeter'):
        return 'wall'
    if any(q in n for q in INSIDE) and 'support' not in n:
        return 'inside'
    return 'other'                                      # supports, prime tower: a brim goes round those, not on them


def is_label(line):
    return line.startswith((';TYPE:', '; FEATURE:', ';FEATURE:', '; TYPE:'))


def flat(x0, y0, x, y, i, j, clockwise):
    """An arc as short lines."""
    r = math.hypot(i, j)
    a0 = math.atan2(-j, -i)
    a = math.atan2(y - y0 - j, x - x0 - i) - a0
    a %= 2 * math.pi
    if clockwise:
        a -= 2 * math.pi
    if abs(a) < 1e-6:
        a = -2 * math.pi if clockwise else 2 * math.pi
    n = max(2, int(abs(a) / max(0.004, 2 * math.acos(max(0.0, 1 - 0.01 / max(r, 0.011))))) + 1)
    return [(x0 + i + r * math.cos(a0 + a * k / n), y0 + j + r * math.sin(a0 + a * k / n)) for k in range(1, n)] + [(x, y)]


class Track:
    """Where the nozzle is and how much came out of it, line by line."""
    def __init__(self):
        self.x = self.y = self.z = self.e = self.f = 0.0
        self.rel, self.moves = False, True              # as Klipper starts: M82, G90

    def feed(self, line):
        """(points, mm of filament) for a move, else None."""
        words = line.split(';', 1)[0].split()
        if not words:
            return None
        g = words[0].upper()
        if g == 'M82':
            self.rel = False
        elif g == 'M83':
            self.rel = True
        elif g == 'G90':
            self.moves = True
        elif g == 'G91':
            self.moves = False
        if g not in ('G0', 'G1', 'G2', 'G3', 'G92'):
            return None
        p = {}
        try:
            for w in words[1:]:
                p[w[0].upper()] = float(w[1:])
        except ValueError:                              # {something} for a macro to fill in
            return None
        if g == 'G92':
            self.e = p.get('E', self.e if p else 0.0)
            return None
        self.f = p.get('F', self.f)
        x0, y0 = self.x, self.y
        if self.moves:
            self.x, self.y, self.z = p.get('X', x0), p.get('Y', y0), p.get('Z', self.z)
        else:
            self.x, self.y, self.z = x0 + p.get('X', 0), y0 + p.get('Y', 0), self.z + p.get('Z', 0)
        de = 0.0
        if 'E' in p:
            de = p['E'] if self.rel else p['E'] - self.e
            self.e = self.e + de
        if g in ('G2', 'G3') and ('I' in p or 'J' in p):
            return flat(x0, y0, self.x, self.y, p.get('I', 0.0), p.get('J', 0.0), g == 'G2'), de
        if abs(self.x - x0) + abs(self.y - y0) < 1e-9:
            return [], de
        return [(self.x, self.y)], de


class Near:
    """Is a point close to any of these lines?"""
    def __init__(self, reach):
        self.reach, self.cells = reach, {}

    def add(self, pts):
        for a, b in zip(pts, pts[1:]):
            n = int(jks_slicer.dist(a, b) / 0.4) + 1
            for k in range(n + 1):
                p = (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
                self.cells.setdefault((int(p[0] // self.reach), int(p[1] // self.reach)), []).append(p)

    def to(self, p):
        if not self.cells:
            return False
        r, cx, cy = self.reach * self.reach, int(p[0] // self.reach), int(p[1] // self.reach)
        for i in (cx - 1, cx, cx + 1):
            for j in (cy - 1, cy, cy + 1):
                for q in self.cells.get((i, j), ()):
                    if (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 < r:
                        return True
        return False


class Tight:
    """Between two parts that stand close, a ring comes back so near to itself that there is room for one line only."""
    def __init__(self, reach):
        self.reach, self.cells, self.loops = reach, {}, 0

    def look(self, loop):
        """None when the whole loop has room, else the pieces that do."""
        reach, cells, me = self.reach, self.cells, self.loops
        self.loops += 1
        pts, s = [], 0.0
        for a, b in zip(loop, loop[1:] + loop[:1]):
            d = jks_slicer.dist(a, b)
            n = int(d / (reach * 0.7)) + 1
            pts += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n, s + d * k / n) for k in range(n)]
            s += d
        good, r = [], reach * reach
        for x, y, at in pts:
            cx, cy, free = int(x // reach), int(y // reach), True
            for i in (cx - 1, cx, cx + 1):
                for j in (cy - 1, cy, cy + 1):
                    for u, v, t, l in cells.get((i, j), ()):
                        if (u - x) ** 2 + (v - y) ** 2 < r and (l != me or 4 * reach < abs(t - at) < s - 4 * reach):
                            free = False
            good.append(free)
            if free:
                cells.setdefault((cx, cy), []).append((x, y, at, me))
        if all(good):
            return None
        at = good.index(False)
        out, run = [], []
        for (x, y, _), g in zip(pts[at:] + pts[:at + 1], good[at:] + good[:at + 1]):
            if g:
                run.append((x, y))
            else:
                if len(run) > 1:
                    out.append(run)
                run = []
        return out


class Brim:
    def __init__(self, path, c):
        self.path, self.c = path, c
        self.want = float(c['width'])
        self.s, self.head = settings(path)
        if MARK in self.head[:4000]:
            raise Refuse('it has a brim from JKS already. Pick the first file to get another size')
        self.start = next((q for q in self.head.split('\n') if re.match(r'(?!;).*\b(FILAMENT_TYPE|MATERIAL)=', q)), '')
        if re.search(r'\bCAL=', self.start):
            raise Refuse('this is a JKS test, and those are made to go without')
        self.jks = 'JKS_PRINT_START' in self.start
        self.look()
        self.sizes()
        self.draw()

    # ---- the first layer
    def look(self):
        """Every line of the first layer, and what the start of the file drew on the bed."""
        t, what, layer, run = Track(), 'custom', 0, None
        self.runs = []              # [what, points, [(mm, mm of filament)], speed]
        self.pull, self.fw, self.travel, self.high, self.labels = (0.0, 0.0), False, 0.0, 0.0, set()
        self.tool = 0
        with open(self.path, encoding='utf-8', errors='surrogateescape', newline='\n') as f:
            for line in f:
                if line[0] == ';':
                    if line.startswith(LAYER):
                        layer += 1
                        run = None
                        if layer == 2:
                            break
                        what = 'custom'
                    elif is_label(line):
                        what = label(line)
                        run = None
                        if layer:
                            self.labels.add(what)
                    elif line.startswith((';HEIGHT:', '; LAYER_HEIGHT:')) and layer and not self.high:
                        self.high = number(line.split(':', 1)[1], 0.0)
                    continue
                a = line[:3].strip()
                if a in ('G10', 'G11') and layer:
                    self.fw = True
                    run = None
                elif re.match(r'T\d+\s*(;|$)', line) and not any(q[0] == 'wall' for q in self.runs):
                    self.tool = int(re.match(r'T(\d+)', line).group(1))
                x, y = t.x, t.y
                got = t.feed(line)
                if got is None:
                    continue
                pts, de = got
                if not pts:
                    if de > 0 and layer and what != 'custom' and self.pull[0] < de < 12:
                        self.pull = (de, t.f)
                    if de:
                        run = None
                    continue
                if de <= 0:
                    run = None
                    if de == 0 and layer:
                        self.travel = max(self.travel, t.f)
                    continue
                if run is None or run[0] != what:
                    run = [what, [(x, y)], [], t.f]
                    self.runs.append(run)
                    self.z = t.z if layer and what != 'custom' else 0.0
                ends = [(x, y)] + pts
                long = sum(jks_slicer.dist(p, q) for p, q in zip(ends, ends[1:]))
                run[1] += pts
                run[2].append((long, de, t.f))
        if layer < 1:
            raise Refuse('it has no marks for the layers, so JKS can not tell where they start. OrcaSlicer, PrusaSlicer, Bambu, Creality and Cura files have them')
        if 'brim' in self.labels:
            raise Refuse('it has a brim already')
        if not any(q[0] == 'wall' for q in self.runs):
            raise Refuse('JKS can not find the outer walls in the first layer. That is so when the part stands on a raft or on supports, or when the slicer does not say what each line is')

    def sizes(self):
        """How wide and how thick the first layer is, from what comes out of the nozzle."""
        s = self.s
        tall = [self.high] + [number(s.get(k, '').replace('%', 'x') if '%' not in s.get(k, '') else '', 0.0) for k in ('initial_layer_print_height', 'first_layer_height')] + [self.z]
        self.h = next((q for q in tall if q and 0.04 < q < 1.3), 0.0)
        d = number(item(s.get('filament_diameter', ''), self.tool), 1.75) or 1.75
        self.area = math.pi * d * d / 4
        segs = sorted((e / l, l, f) for q in self.runs if q[0] == 'wall' for l, e, f in q[2] if l > 0.2) or [(0, 1, 0)]
        half, at = sum(q[1] for q in segs) / 2, 0.0
        for per, l, _ in segs:
            at += l
            if at >= half:
                break
        self.per = per                                  # mm of filament for a mm of line
        self.step = per * self.area / self.h if self.h else 0
        if not 0.1 < self.step < 2.5:
            raise Refuse('JKS can not work out how thick the first layer is')
        self.w = self.step + self.h * (1 - math.pi / 4)
        by = {}
        for _, l, f in segs:
            by[f] = by.get(f, 0) + l
        self.f = max(300.0, min(max(by, key=by.get), 3600.0))
        self.travel = min(max(self.travel, 3000.0), 30000.0)
        own = number(item(s.get('filament_retraction_length', ''), self.tool)) or number(item(s.get('retraction_length', s.get('retract_length', '')), self.tool))
        if not self.pull[0]:
            self.pull = (min(own if own is not None else 0.5, 10.0), 0.0)
        self.pull = (self.pull[0], self.pull[1] if 300 <= self.pull[1] <= 9000 else 1800.0)

    # ---- the rings
    def outline(self):
        """The outer walls as loops with the part on their left, and thin walls as very narrow loops."""
        loops, out = [], []
        for what, pts, _, _ in self.runs:
            if what != 'wall':
                continue
            pts = [p for i, p in enumerate(pts) if not i or jks_slicer.dist(p, pts[i - 1]) > 1e-4]
            long = sum(jks_slicer.dist(a, b) for a, b in zip(pts, pts[1:]))
            if len(pts) > 3 and jks_slicer.dist(pts[0], pts[-1]) < min(1.5, 0.25 * long) and abs(jks_slicer.area(pts)) > 0.05:
                loop = jks_slicer.simplify(pts)
                loops.append(loop if jks_slicer.area(loop) > 0 else loop[::-1])
                continue
            for a, b in zip(pts, pts[1:]):
                l = jks_slicer.dist(a, b)
                if l > 1e-4:
                    nx, ny = (a[1] - b[1]) / l * 0.02, (b[0] - a[0]) / l * 0.02
                    out.append([(a[0] - nx, a[1] - ny), (b[0] - nx, b[1] - ny), (b[0] + nx, b[1] + ny), (a[0] + nx, a[1] + ny)])
        boxes = [(min(p[0] for p in l), min(p[1] for p in l), max(p[0] for p in l), max(p[1] for p in l)) for l in loops]
        self.solid = [list(q) for q in out]             # everything the part stands on, holes filled in
        holes, self.within = [], []                     # parts that stand in a hole of another part
        for i, l in enumerate(loops):
            x, y = l[0]
            deep = sum(1 for j, b in enumerate(boxes) if j != i and b[0] < x < b[2] and b[1] < y < b[3] and jks_slicer.inside((x, y), [loops[j]]))
            if deep % 2:
                holes.append(l)
            else:
                out.append(l)
            if not deep:
                self.solid.append(l)
            elif deep % 2 == 0:
                self.within.append(l)
        # Nothing is drawn in a hole with nothing in it, and a honeycomb of them grown by 10 mm is one big tangle.
        return out + [l[::-1] for l in holes if any(jks_slicer.inside(q[0], [l]) for q in self.within)]

    def draw(self):
        shape = self.outline()
        n = max(1, int(round(self.want / self.step)))
        box = [f(p[i] for q in self.runs if q[0] == 'wall' for p in q[1]) for f in (min, max) for i in (0, 1)]
        self.part = box
        bed = self.c.get('bed')
        lim = [bed[0] + EDGE + self.w / 2, bed[1] + EDGE + self.w / 2, bed[2] - EDGE - self.w / 2, bed[3] - EDGE - self.w / 2] if bed else [-1e9, -1e9, 1e9, 1e9]
        reach = self.want + self.w
        if bed and self.jks and self.c.get('strip') and not self.c.get('round'):
            # With no room in front or on the left JKS draws its purge line along the front edge. That stays free.
            m = self.c.get('margin', 10)
            if box[1] - reach - m < bed[1] + self.c.get('edge', 5) and box[0] - reach - m < bed[0] + self.c.get('edge', 5):
                lim[1] = max(lim[1], bed[1] + self.c['strip'])
        r = min(abs(bed[2] - bed[0]), abs(bed[3] - bed[1])) / 2 - EDGE - self.w / 2 if bed and self.c.get('round') else None
        mid = ((bed[0] + bed[2]) / 2, (bed[1] + bed[3]) / 2) if bed else (0, 0)
        self.off_bed = bool(bed) and (box[0] < bed[0] or box[1] < bed[1] or box[2] > bed[2] or box[3] > bed[3])
        # a skirt in the way goes, one that is far enough stays
        close = Near(1.0)
        for l in self.solid:
            close.add(l + l[:1])
        skirt = [q for q in self.runs if q[0] == 'skirt']
        if any(close.to(p) for q in skirt for p in q[1]):
            raise Refuse('it has a brim already')
        self.drop = False
        if skirt:
            space = Near(max(1.0, self.want + 1.5 * self.w))
            for l in self.solid:
                space.add(l + l[:1])
            self.drop = any(space.to(p) for q in skirt for a, b in zip(q[1], q[1][1:]) for p in self.cut(a, b))
        block = Near(self.w + 0.3)
        for what, pts, _, _ in self.runs:
            if what in ('other', 'custom') or what == 'skirt' and not self.drop:
                block.add(pts)

        def free(p):
            return lim[0] <= p[0] <= lim[2] and lim[1] <= p[1] <= lim[3] and (r is None or math.hypot(p[0] - mid[0], p[1] - mid[1]) <= r) and not block.to(p)
        self.rings, whole, kept = [], 0.0, 0.0
        near = {0: (shape, 0.0)}                        # the outline grown a bit, so the next ones have less to work out

        def grown(k):
            try:
                far, at = self.w + (k - 1) * self.step, (k - 1) // 8
                for q in range(1, at + 1):
                    if q not in near:
                        by = 8 * q * self.step
                        near[q] = jks_slicer.offset(near[q - 1][0], near[q - 1][1] - by), by
                return jks_slicer.offset(near[at][0], near[at][1] - far)
            except jks_slicer.Refuse:
                raise Refuse('the outline of the first layer is too tangled for JKS')
        # In a hole of another part only when all of it fits: out of a narrow gap a brim is hard to cut.
        wide = [q for q in grown(n) if jks_slicer.area(q) > 0 and jks_slicer.inside(q[0], self.solid)] if self.within else []
        roomy = [l for l in self.within if any(jks_slicer.inside(l[0], [q]) for q in wide)]
        for k in range(1, n + 1):
            tight = Tight(0.75 * self.step)
            for loop in grown(k):
                if jks_slicer.inside(loop[0], self.solid) and (jks_slicer.area(loop) < 0 or not any(jks_slicer.inside(l[0], [loop]) for l in roomy)):
                    continue                            # inside a hole of the part
                ok = tight.look(loop)
                whole += sum(jks_slicer.dist(a, b) for part in ([loop + loop[:1]] if ok is None else ok) for a, b in zip(part, part[1:]))
                for pts in self.clip(loop, free) if ok is None else [q for part in ok for q in self.pieces(part, free)]:
                    l = sum(jks_slicer.dist(a, b) for a, b in zip(pts, pts[1:]))
                    kept += l
                    self.rings.append((k, pts))
        if kept < 5 or kept < 0.15 * whole:
            raise Refuse('there is no room for a brim around it')
        self.cutoff = kept < 0.97 * whole
        self.lines, self.long = self.order(), kept
        self.box = [f(p[i] for _, q in self.rings for p in q) for f in (min, max) for i in (0, 1)]

    @staticmethod
    def cut(a, b):
        n = int(jks_slicer.dist(a, b) / PIECE) + 1
        return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]

    def clip(self, loop, free):
        """The loop, or the pieces of it that are free. The first point comes again at the end of a whole one."""
        fine = [loop[0]]
        for a, b in zip(loop, loop[1:] + loop[:1]):
            fine += self.cut(a, b)
        good = [free(p) for p in fine]
        if all(good):
            return [loop + loop[:1]]
        at = good.index(False)
        return self.pieces(fine[at:-1] + fine[:at + 1], free)

    def pieces(self, fine, free):
        """What is free of an open line, without the points in between that say nothing."""
        out, run = [], []
        for p in fine + [None]:
            if p is not None and free(p):
                run.append(p)
                continue
            if len(run) > 1 and sum(jks_slicer.dist(a, b) for a, b in zip(run, run[1:])) >= 3:
                out.append([q for i, q in enumerate(run) if i in (0, len(run) - 1) or self.bends(run[i - 1], q, run[i + 1])])
            run = []
        return out

    @staticmethod
    def bends(a, b, c):
        return abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) > 1e-6

    def order(self):
        """From the outside in, always on to the closest one."""
        todo, out = list(self.rings), []
        most = max(k for k, _ in todo)
        at = next(p[0] for k, p in todo if k == most)
        first = True
        while todo:
            best = None
            for n, (k, pts) in enumerate(todo):
                if first and k != most:
                    continue
                closed = pts[0] == pts[-1]
                for i in (range(len(pts) - 1) if closed else (0, len(pts) - 1)):
                    d = (pts[i][0] - at[0]) ** 2 + (pts[i][1] - at[1]) ** 2
                    if best is None or d < best[0]:
                        best = d, n, i, closed
            _, n, i, closed = best
            pts = todo.pop(n)[1]
            if closed:
                pts = pts[i:-1] + pts[:i + 1]
            elif i:
                pts = pts[::-1]
            out.append(pts)
            at, first = pts[-1], False
        return out

    # ---- the new file
    def gcode(self, t, mark, old):
        """The brim, from where the nozzle is and back to it. t: just before the first line of the part."""
        out, e, at = [], [0.0], (t.x, t.y)
        long = [0.0]

        def push(mm):
            e[0] += mm
            return 'E%.5f' % (mm if t.rel else t.e + e[0])

        def pull(back):
            if self.fw:
                out.append('G11' if back else 'G10')
            elif self.pull[0]:
                out.append('G1 %s F%d' % (push(self.pull[0] if back else -self.pull[0]), self.pull[1]))
            long[0] += self.pull[0] / self.pull[1] * 60

        def go(p):
            d = jks_slicer.dist(at, p)
            if d < 1e-4:
                return
            far = d > 2
            if far:
                pull(False)
            out.append('G0 X%.3f Y%.3f F%d' % (p[0], p[1], self.travel))
            long[0] += d / self.travel * 60
            if far:
                pull(True)
        if not t.moves:
            out.append('G90')
        if mark:
            out.append(mark)
        for pts in self.lines:
            go(pts[0])
            fast = ' F%d' % self.f
            for a, b in zip(pts, pts[1:]):
                d = jks_slicer.dist(a, b)
                if d < 1e-4:
                    continue
                out.append('G1 X%.3f Y%.3f %s%s' % (b[0], b[1], push(d * self.per), fast))
                long[0] += d / self.f * 60
                fast = ''
            at = pts[-1]
        go((t.x, t.y))
        if not t.moves:
            out.append('G91')
        if not t.rel:
            out.append('G92 E%.5f' % t.e)
        if t.f:
            out.append('G1 F%g' % t.f)
        if old:
            out.append(old)
        self.mm, self.seconds = self.long * self.per, long[0] * 1.1
        return '\n'.join(out) + '\n'

    def start_line(self, line):
        """The mesh and the purge line have to know that the print got bigger."""
        def grow(m):
            lo = m.group(1) == 'MIN'
            f, b = (min, self.box[:2]) if lo else (max, self.box[2:])
            return 'MESH_%s=%s' % (m.group(1), ','.join('%g' % round(f(float(q), v), 3) for q, v in zip(m.groups()[1:], b)))
        return re.sub(r'\bMESH_(MIN|MAX)=(-?[\d.]+),(-?[\d.]+)', grow, line)

    def footer(self, line):
        """The slicer's notes, so that Moonraker shows the right weight and time."""
        m = re.match(r'(; ?)([^=:]+?)(\s*[=:]\s*)(.*?)(\r?\n?)$', line)
        if not m:
            return line
        a, k, eq, v, end = m.groups()
        low, cm3 = k.lower(), self.mm * self.area / 1000
        heavy = cm3 * (number(item(self.s.get('filament_density', ''), self.tool)) or DENSITY.get(base(item(self.s.get('filament_type', 'PLA'), self.tool)), 1.24))
        more = {'filament used [mm]': self.mm, 'filament used [cm3]': cm3, 'filament used [g]': heavy, 'total filament used [g]': heavy,
                'total filament weight [g]': heavy, 'total filament length [mm]': self.mm, 'total filament volume [cm^3]': cm3 * 1000}.get(low)
        if more is not None:
            q = v.split(',')
            i = self.tool if self.tool < len(q) else 0
            if number(q[i]) is not None:
                q[i] = '%s%.2f' % (re.match(r'\s*', q[i]).group(), number(q[i]) + more)
                v = ','.join(q)
        elif low == 'filament used' and re.match(r'[\d.]+m', v):        # Cura
            v = re.sub(r'^[\d.]+', lambda q: '%.5f' % (float(q.group()) + self.mm / 1000), v, count=1)
        elif low == 'time' and re.match(r'\d+(\.\d+)?$', v):
            v = '%d' % (float(v) + self.seconds)
        elif low.startswith(('estimated printing time', 'total estimated time', 'model printing time')) and 'first layer' not in low or low.startswith('estimated first layer printing time'):
            def longer(q):
                return spell(sum(int(n) * {'d': 86400, 'h': 3600, 'm': 60, 's': 1}[u] for n, u in re.findall(r'(\d+)([dhms])', q.group())) + self.seconds)
            v = re.sub(r'\d+[dhms](?: ?\d+[dhms])*$', longer, v)
        return a + k + eq + v + end

    def run(self, target, say=lambda pct: None):
        # the notes at the start of the file come before the brim, so work it out once to know its size
        self.gcode(Track(), '', '')
        size, at, shown = os.path.getsize(self.path), 0, 0
        t, what, last, layer, done, low = Track(), 'custom', '', 0, False, None
        lost = held = False         # a dropped skirt: the nozzle is not where the file thinks, the E count neither
        with open(self.path, encoding='utf-8', errors='surrogateescape', newline='\n') as f, open(target, 'w', encoding='utf-8', errors='surrogateescape', newline='\n') as w:
            for n, line in enumerate(f):
                at += len(line)
                if n == 1:
                    w.write('%s: %g mm\n' % (MARK, self.want))
                if line[0] == ';':
                    if line.startswith(LAYER):
                        layer += 1
                        if layer > 1 and line.startswith(';LAYER:') and number(line[7:]) == 0:
                            raise Refuse('it prints one object after the other, and the brim would be in the way')
                        pct = min(99, at * 100 // max(size, 1))
                        if pct > shown:
                            shown = pct
                            say(pct)
                    elif is_label(line):
                        what, last = label(line), line.rstrip('\r\n')
                        if self.drop and what == 'skirt' and layer > SHIELD:
                            raise Refuse('it has a draft shield where the brim would be. Pick a smaller brim, or slice it without')
                    elif line.startswith((';Z:', '; Z_HEIGHT:')):
                        z = number(line.split(':', 1)[1])
                        if layer == 1 and low is None:
                            low = z
                        elif layer > 1 and z is not None and low is not None and z <= low + 1e-6:
                            raise Refuse('it prints one object after the other, and the brim would be in the way')
                    else:
                        line = self.footer(line)
                    w.write(line)
                    continue
                if done and not (self.drop and (what == 'skirt' or lost)):
                    if not self.drop:
                        w.write(line)
                        continue
                    t.feed(line)
                    w.write(line)
                    continue
                if not layer and '=' in line:
                    line = self.start_line(line)
                was = t.x, t.y, t.f, t.e
                got = t.feed(line)
                pts, de = got or ([], 0.0)
                prints = bool(pts) and de > 0
                if self.drop and what == 'skirt' and layer and prints:
                    lost = held = True
                    continue
                if held:                                # first line after a dropped one
                    if not t.rel:
                        w.write('G92 E%.5f\n' % was[3])
                    if was[2]:
                        w.write('G1 F%g\n' % was[2])
                    held = False
                if lost and pts:
                    if prints:                          # it goes on without going there first
                        w.write('G0 X%.3f Y%.3f F%d\nG1 F%g\n' % (was[0], was[1], self.travel, was[2]))
                    lost = False
                if layer == 1 and not done and prints and what not in ('custom', 'skirt'):
                    now = t.x, t.y, t.f, t.e
                    t.x, t.y, t.f, t.e = was
                    w.write(self.gcode(t, last.split(':')[0] + (': Brim' if ': ' in last else ':Brim'), last))
                    t.x, t.y, t.f, t.e = now
                    done = True
                w.write(line)
        if not done:
            raise Refuse('JKS can not find where the part starts')
        return self.report()

    def report(self):
        w = []
        if self.cutoff:
            w.append('it is not whole everywhere, because the bed ends there or something else is printed there')
        if self.drop:
            w.append('the skirt is left out, because the brim goes there')
        if self.off_bed:
            w.append('the part itself looks bigger than your bed')
        if not self.jks:
            w.append('your own start macro may draw a purge line close to the part. See that it stays off the brim')
        elif 'MESH_MIN' not in self.start:
            w.append('the start line does not say how big the print is, so see that the purge line stays off the brim')
        return {'width': round(self.want, 1), 'rings': max(k for k, _ in self.rings), 'line': round(self.w, 2), 'mm': round(self.mm), 'seconds': int(self.seconds),
                'grams': round(self.mm * self.area / 1000 * (number(item(self.s.get('filament_density', ''), self.tool)) or 1.24), 1),
                'box': [round(q, 1) for q in self.box], 'warn': w, 'skirt': self.drop, 'cut': self.cutoff}


def brim(path, target, cfg, say=lambda pct: None):
    return Brim(path, cfg).run(target, say)


def main():
    try:
        os.nice(15)                     # Klipper comes first
    except (AttributeError, OSError):
        pass
    try:
        r = brim(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), lambda p: print('%d%%' % p, flush=True))
    except Refuse as e:
        r = {'refused': str(e)}
    print(json.dumps(r))


if __name__ == '__main__':
    main()
