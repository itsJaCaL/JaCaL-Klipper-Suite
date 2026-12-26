"""Checks engine/jks_brim.py: the file with a brim must print exactly what the file did before, and the brim must lie next
to the part without touching anything it should not. Both files are played back here, without the brim's own code.

    python tools/check_brim.py [your own .gcode files]
"""
import math
import os
import re
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path[:0] = [os.path.join(ROOT, 'engine'), os.path.join(ROOT, 'tools')]
import check_convert  # noqa: E402
import jks_brim as B  # noqa: E402
import jks_convert as J  # noqa: E402

BAD, DONE = [], [0]


def ok(good, what):
    DONE[0] += 1
    if not good and len(BAD) < 60:
        BAD.append(what)
        print('FAIL', what[:400])
    return good


def play(path):
    """[(label, layer, from, points, mm of filament, speed, Z)] for all that moves, and the other commands."""
    x = y = z = e = f = 0.0
    rel, ab, layer, lab = False, True, 0, ''
    out, cmds = [], []
    with open(path, encoding='utf-8', errors='surrogateescape') as h:
        for line in h:
            if line[0] == ';':
                if line.startswith((';LAYER_CHANGE', ';LAYER:', '; CHANGE_LAYER')):
                    layer += 1
                elif line.startswith((';TYPE:', '; FEATURE: ')):
                    lab = line.split(':', 1)[1].strip().lower()
                continue
            w = line.split(';')[0].split()
            if not w:
                continue
            if not re.match(r'G[0123]$', w[0]):
                if w[0] in ('M82', 'M83'):
                    rel = w[0] == 'M83'
                elif w[0] in ('G90', 'G91'):
                    ab = w[0] == 'G90'
                elif w[0] == 'G92' and 'E' in line:
                    e = float(line.split('E')[1].split()[0])
                if w[0] != 'G92' and not line.startswith('_JKS_PRINT_START'):
                    cmds.append((lab, ' '.join(w)))
                continue
            p = {q[0]: float(q[1:]) for q in w[1:]}
            f = p.get('F', f)
            nx, ny, nz = (p.get('X', x), p.get('Y', y), p.get('Z', z)) if ab else (x + p.get('X', 0), y + p.get('Y', 0), z + p.get('Z', 0))
            de = 0.0
            if 'E' in p:
                de = p['E'] if rel else p['E'] - e
                e = p['E'] if not rel else e
            pts = [(nx, ny)]
            if 'I' in p or 'J' in p:
                i, j = p.get('I', 0), p.get('J', 0)
                a0 = math.atan2(-j, -i)
                a = (math.atan2(ny - y - j, nx - x - i) - a0) % (2 * math.pi) or 2 * math.pi
                a = a - 2 * math.pi if w[0] == 'G2' and a < 2 * math.pi else a
                pts = [(x + i + math.hypot(i, j) * math.cos(a0 + a * k / 60), y + j + math.hypot(i, j) * math.sin(a0 + a * k / 60)) for k in range(1, 61)]
            if len(p) > ('F' in p):
                out.append((lab, layer, (x, y), pts, de, f, nz))
            x, y, z = nx, ny, nz
    return out, cmds


def spots(moves, step=0.15):
    for lab, _, a, pts, de, _, _ in moves:
        if de <= 0:
            continue
        for b in pts:
            d = math.dist(a, b)
            n = int(d / step) + 1
            for k in range(n + 1):
                yield a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n
            a = b


def closest(some, others, reach):
    """The smallest distance from a point of some to one of others, up to reach."""
    cells = {}
    for p in others:
        cells.setdefault((int(p[0] // reach), int(p[1] // reach)), []).append(p)
    best = reach, None
    for p in some:
        cx, cy = int(p[0] // reach), int(p[1] // reach)
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for q in cells.get((cx + i, cy + j), ()):
                    d = math.dist(p, q)
                    if d < best[0]:
                        best = d, p
    return best


def same(name, a_path, b_path, c, info):
    a, ac = play(a_path)
    b, bc = play(b_path)
    first = [m for m in b if m[1] == 1]
    ring = [m for m in first if m[0] == 'brim']
    if not ok(bool(ring), '%s: no brim' % name):
        return
    # what is printed, in the same order, with the same amount and speed, from the same place
    skirt = ('skirt', 'skirt/brim') if info['skirt'] else ()
    old = [m for m in a if m[4] > 0 and m[0] not in skirt and math.dist(m[2], m[3][-1]) > 0]
    new = [m for m in b if m[4] > 0 and m[0] != 'brim' and math.dist(m[2], m[3][-1]) > 0]
    if ok(len(old) == len(new), '%s: %d lines became %d' % (name, len(old), len(new))):
        for n, (p, q) in enumerate(zip(old, new)):
            if p[:2] != q[:2] or math.dist(p[2], q[2]) > 0.0006 or math.dist(p[3][-1], q[3][-1]) > 1e-6 or abs(p[4] - q[4]) > 2e-5 or abs(p[5] - q[5]) > 0.01 or p[6] != q[6]:
                ok(False, '%s: line %d is not the same: %s %s' % (name, n, p, q))
                break
    ok(ac == [q for q in bc if q[0] != 'brim' or not re.match(r'G1[01]$', q[1])], '%s: other commands' % name)
    # filament in and out of the nozzle: never more pushed back than was pulled
    for ms, what in ((a, 'before'), (b, 'after')):
        most = level = 0.0
        for m in ms:
            if m[1] == 1:
                level = min(0.0, level + m[4]) if m[4] < 0 or len(m[3]) == 1 and m[2] == m[3][-1] else level
                most = min(most, level)
        if what == 'before':
            deep = most
    ok(most >= min(deep, -info['pull']) - 1e-6, '%s: pulls back %.2f, was %.2f' % (name, most, deep))
    ok(abs(sum(m[4] for m in ring)) < info['mm'] * 1.01 + 0.6, '%s: brim uses %.1f, said %s' % (name, sum(m[4] for m in ring), info['mm']))
    if c.get('odd'):                # the part itself is drawn across the bed
        return open(b_path, encoding='utf-8', errors='replace').read()
    # where it lies
    w = info['line']
    drawn = [m for m in ring if m[4] > 0 and m[2] != m[3][-1]]
    high = next(m[6] for m in new if m[1] == 1 and m[0] in ('outer wall', 'external perimeter', 'wall-outer'))
    ok(all(m[6] == high for m in drawn), '%s: height of the brim' % name)
    bed = c.get('bed')
    pts = list(spots(drawn))
    if bed and not c.get('round'):
        ok(all(bed[0] + w / 2 <= x <= bed[2] - w / 2 and bed[1] + w / 2 <= y <= bed[3] - w / 2 for x, y in pts), '%s: over the edge of the bed' % name)
    elif bed:
        ok(all(math.hypot(x, y) < bed[2] - w / 2 for x, y in pts), '%s: over the edge of a round bed' % name)
    wall = [m for m in b if m[1] == 1 and m[4] > 0 and m[0] in ('outer wall', 'external perimeter', 'wall-outer')]
    d, at = closest(pts, spots(wall), 3.0)
    ok(0.9 * w < d < 1.25 * w or c.get('far'), '%s: the brim is %.2f mm from the wall at %s, lines are %.2f' % (name, d, at, w))
    other = [m for m in b if m[1] <= 1 and m[4] > 0 and m[0] not in ('brim', 'outer wall', 'external perimeter', 'wall-outer') and m[2] != m[3][-1]]
    d, at = closest(pts, spots(other), 3.0)
    ok(d > 0.9 * w, '%s: the brim is %.2f mm from another line at %s' % (name, d, at))
    # no two lines of the brim on top of each other: what every line covers, in small squares
    k, cover, run, last = 0.1, {}, -1, None
    for m in drawn:
        if last is None or math.dist(last, m[2]) > 1e-6:
            run += 1
        last = m[3][-1]
        for x, y in spots([m], 0.05):
            cover.setdefault((round(x / k), round(y / k)), set()).add(run)
    ok(sum(len(q) > 1 for q in cover.values()) < 0.002 * len(cover) + 3, '%s: %d places in the brim are printed twice' % (name, sum(len(q) > 1 for q in cover.values())))
    if not info['cut'] and wall:
        near = list(spots(wall, 1.0))
        far = max(min(math.dist(p, q) for q in near) for p in pts[::max(1, len(pts) // 150)])
        ok(info['width'] - 1.2 < far + w / 2 < info['width'] + 1.5, '%s: %.1f mm wide, asked for %s' % (name, far, info['width']))
    return open(b_path, encoding='utf-8', errors='replace').read()


def go(folder, name, text, **kw):
    a, b = os.path.join(folder, 'a.gcode'), os.path.join(folder, 'b.gcode')
    with open(a, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
        f.write(text)
    c = dict({'width': 5, 'bed': [0, 0, 350, 350]}, **kw)
    try:
        info = B.brim(a, b, c)
    except J.Refuse as e:
        return None, str(e)
    info['pull'] = 0.8
    return same(name, a, b, c, info), info


def flat(style='orca', parts=((100, 100, 40, 30),), hole=0, skirt=0, layers=3, absolute=False, start=None, extra='', purge=True, after='', fw=False, high=1):
    """Boxes (x, y, wide, deep) as a slicer prints them, with a hole in the middle and a skirt around it all."""
    names = {'cura': ('WALL-OUTER', 'WALL-INNER', 'SKIRT', ';LAYER:%d'), 'bambu': ('Outer wall', 'Inner wall', 'Skirt', '; CHANGE_LAYER ;%d'),
             'prusa': ('External perimeter', 'Perimeter', 'Skirt/Brim', ';LAYER_CHANGE ;%d')}.get(style, ('Outer wall', 'Inner wall', 'Skirt', ';LAYER_CHANGE ;%d'))
    lab = '; FEATURE: %s' if style == 'bambu' else ';TYPE:%s'
    lo = [min(p[i] for p in parts) for i in (0, 1)] + [max(p[i] + p[i + 2] for p in parts) for i in (0, 1)]
    out = ['; generated by OrcaSlicer 2.5.3', start or '_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA INITIAL_TOOL=0 MESH_MIN=%g,%g MESH_MAX=%g,%g WAIT=1' % tuple(lo),
           'G90', 'M82' if absolute else 'M83', 'T0', 'G92 E0'] + ['G1 X20 Y5 Z0.3 F6000', 'G1 X90 Y5 E8 F1500'] * purge
    e, at = [8.0 * purge], [0.0, 0.0]

    def ex(v):
        e[0] += v
        return 'E%.5f' % (e[0] if absolute else v)

    def pull(v):
        return ('G11' if v > 0 else 'G10') if fw else 'G1 %s F2400' % ex(v)

    def loop(pts, f=1500):
        out.extend([pull(-0.8), 'G1 X%.3f Y%.3f F9000' % pts[0], pull(0.8), 'G1 F%d' % f])
        for a, b in zip(pts, pts[1:] + pts[:1]):
            out.append('G1 X%.3f Y%.3f %s' % (b + (ex(math.dist(a, b) * 0.0333),)))
        at[:] = pts[0]

    def box(x, y, w, d, back=False):
        p = [(x, y), (x + w, y), (x + w, y + d), (x, y + d)]
        return p[::-1] if back else p
    for n in range(layers):
        out += [names[3] % n, ';Z:%.1f' % (0.2 * n + 0.2), ';HEIGHT:0.2', 'G1 Z%.1f F600' % (0.2 * n + 0.2)]
        if skirt and n < high:
            out.append(lab % names[2])
            for k in (0, 1):
                loop(box(lo[0] - skirt - k * 0.4, lo[1] - skirt - k * 0.4, lo[2] - lo[0] + 2 * skirt + 0.8 * k, lo[3] - lo[1] + 2 * skirt + 0.8 * k))
        for x, y, w, d in parts:
            out.append(lab % names[1])
            loop(box(x + 0.4, y + 0.4, w - 0.8, d - 0.8), 1800)
            out.append(lab % names[0])
            loop(box(x, y, w, d))
            if hole:
                loop(box(x + w / 2 - hole / 2, y + d / 2 - hole / 2, hole, hole, True))
        if n == 0 and extra:
            out += extra.split('\n')
    out += [lab % 'Custom', after, 'M104 S0', '; filament used [mm] = 100.00, 7.00', '; filament used [g] = 3.00', '; estimated printing time (normal mode) = 59m 30s', '; retraction_length = 0.8', '; initial_layer_print_height = 0.2', '']
    return '\n'.join(out)


def main():
    with tempfile.TemporaryDirectory() as d:
        if sys.argv[1:2] != ['--only']:                 # --only: just the files that follow
            made_up(d)
        real(d)
    print('%d problem(s). %d checks of files with a brim ran.' % (len(BAD), DONE[0]))
    return 1 if BAD else 0


def made_up(d):
    for style in ('orca', 'bambu', 'cura', 'prusa'):
        for ab in (False, True):
            for skirt in (0, 2, 14):
                for fw in (False, True):
                    text, info = go(d, '%s skirt %d%s%s' % (style, skirt, ' absolute' * ab, ' G10' * fw), flat(style, skirt=skirt, absolute=ab, fw=fw))
                    ok(text is not None and info['skirt'] == (skirt == 2) and not info['cut'], '%s %s: %s' % (style, skirt, info))
    for width in (3, 8, 15, 20):
        go(d, 'width %d' % width, flat(), width=width)
    text, info = go(d, 'notes', flat(), width=8)
    ok('MESH_MIN=91.9' in text and 'MESH_MAX=148.' in text, 'the mesh grows with it: %s' % text[:300])
    ok('; filament used [mm] = %.0f' % (100 + info['mm']) in re.sub(r'(= \d+)\.\d+', lambda m: '= %.0f' % float(m.group()[2:]), text) and '7.00' in text and 'time (normal mode) = 1h ' in text, 'notes: %s' % text[-400:])
    ok(text.index(B.MARK) < 200 and text.split('\n')[0] == '; generated by OrcaSlicer 2.5.3', 'the mark goes in line two')
    # parts next to each other, a hole, a part in the hole of another
    text, info = go(d, 'four', flat(parts=((100, 100, 40, 40), (141.6, 100, 40, 40), (100, 141.6, 40, 40), (141.6, 141.6, 40, 40)), skirt=2))
    ok(info['skirt'], 'four: %s' % info)
    text, info = go(d, 'hole', flat(parts=((100, 100, 60, 60),), hole=40))
    lines = [m for m in play(os.path.join(d, 'b.gcode'))[0] if m[0] == 'brim' and m[4] > 0]
    ok(not any(110 < p[0] < 150 and 110 < p[1] < 150 for m in lines for p in m[3]), 'nothing in a hole')
    ring = flat(parts=((100, 100, 80, 80),), hole=60)
    cube = ';TYPE:Outer wall\nG1 X130 Y130 F9000\n' + '\n'.join('G1 X%d Y%d E0.666 F1500' % p for p in ((150, 130), (150, 150), (130, 150), (130, 130)))
    text, info = go(d, 'in the hole', ring.replace(';LAYER_CHANGE ;1', cube + '\n;LAYER_CHANGE ;1'))
    lines = [m for m in play(os.path.join(d, 'b.gcode'))[0] if m[0] == 'brim' and m[4] > 0]
    ok(any(124 < p[0] < 130 and 124 < p[1] < 150 for m in lines for p in m[3]), 'a part in a hole gets its own')
    text, info = go(d, 'no room in the hole', flat(parts=((100, 100, 80, 80),), hole=24).replace(';LAYER_CHANGE ;1', cube.replace('150', '148').replace('130', '132') + '\n;LAYER_CHANGE ;1'))
    lines = [m for m in play(os.path.join(d, 'b.gcode'))[0] if m[0] == 'brim' and m[4] > 0]
    ok(not any(101 < p[0] < 179 and 101 < p[1] < 179 for m in lines for p in m[3]), 'not in a narrow gap')
    t = time.time()                 # a plate full of holes and a comb, as wide as it goes: this once took forever
    comb = [(60 + 1.5 * (n // 2), 60 if (n + 1) // 2 % 2 else 90) for n in range(120)] + [(150, 50), (57, 50)]
    comb = ';TYPE:Outer wall\nG1 X60 Y90 F9000\n' + '\n'.join('G1 X%.2f Y%.2f E%.4f F1500' % (b + (0.0333 * math.dist(a, b),)) for a, b in zip(comb, comb[1:] + comb[:1]))
    dots = ''.join('\nG1 X%.2f Y%.2f F9000\n' % (x + 2, y) + '\n'.join('G1 X%.3f Y%.3f E0.0349' % (x + 2 * math.cos(q / 6 * math.pi), y - 2 * math.sin(q / 6 * math.pi)) for q in range(1, 13))
                   for x in range(106, 195, 6) for y in range(126, 195, 6))
    go(d, 'holes and a comb', flat(parts=((100, 120, 100, 80),), extra=comb + dots), width=20)
    ok(time.time() - t < 40, 'it took %.0f s' % (time.time() - t))
    # what is in the way
    text, info = go(d, 'edge', flat(parts=((3, 100, 40, 30),)))
    ok(info['cut'] and any('bed ends' in q for q in info['warn']), 'at the edge: %s' % info)
    go(d, 'round', flat(parts=((-20, 60, 40, 30),), purge=False), bed=[-95, -95, 95, 95], round=True, far=1)
    text, info = go(d, 'purge line', flat(parts=((30, 8, 40, 30),)))
    ok(info['cut'], 'the purge line in the file: %s' % info)
    text, info = go(d, 'support', flat(extra=';TYPE:Support\nG1 X141 Y94 F9000\n' + '\n'.join('G1 X%.1f Y%d E1' % (141 + 2.5 * (n // 2), 95 if (n + 1) // 2 % 2 else 135) for n in range(1, 12))))
    ok(info['cut'], 'support in the way: %s' % info)
    text, info = go(d, 'strip', flat(parts=((12, 12, 40, 30),), purge=False), strip=9, width=8)
    ok(min(p[1] for m in play(os.path.join(d, 'b.gcode'))[0] if m[0] == 'brim' and m[4] > 0 for p in m[3]) >= 9 and info['cut'], 'room for the purge line of JKS: %s' % info)
    text, info = go(d, 'strip not needed', flat(parts=((60, 60, 40, 30),), purge=False), strip=59)
    ok(not info['cut'], 'room enough: %s' % info)
    text, info = go(d, 'other start', flat(start='START_PRINT BED=60 HOTEND=210'))
    ok(any('purge line' in q for q in info['warn']), 'other start: %s' % info)
    go(d, 'windows', flat(skirt=2).replace('\n', '\r\n'))
    go(d, 'no skirt travel', flat(skirt=2, absolute=True).replace('G1 X%.3f Y%.3f F9000' % (100.4, 100.4), 'G1 Z0.2'), odd=1)
    # after a change of filament, and that again after a brim
    a, b = os.path.join(d, 'c.gcode'), os.path.join(d, 'e.gcode')
    for ab in (False, True):
        with open(a, 'w') as f:
            f.write(check_convert.made(size=200, absolute=ab))
        info = J.convert(a, b, check_convert.TO['ABS'])
        ok(info.get('no_brim') is True, 'the popup can offer a brim: %s' % info)
        go(d, 'brim after ABS', open(b).read(), width=8)
        text, info = go(d, 'brim before ABS', open(a).read(), width=8)
        with open(a, 'w') as f:
            f.write(text)
        info = J.convert(a, b, check_convert.TO['ABS'])
        ok(not info['no_brim'] and info['from'] == 'PLA', 'changed with a brim in it: %s' % info)
        ok(check_convert.same('ABS after brim', a, b, check_convert.TO['ABS'], info) is not None, 'played back')
    # what it must not touch
    two = flat()
    again = two[two.index(';LAYER_CHANGE ;0'):two.index(';TYPE:Custom')]
    for name, text, want, kw in (('brim', flat().replace(';TYPE:Inner wall', ';TYPE:Brim'), 'has a brim already', {}), ('cura brim', flat('cura', skirt=0.45), 'has a brim already', {}),
                                 ('prusa brim', flat('prusa', skirt=0.45), 'has a brim already', {}), ('shield', flat(skirt=2, high=9, layers=9), 'draft shield', {}),
                                 ('one by one', two.replace(';TYPE:Custom', again + ';TYPE:Custom'), 'one object after the other', {}), ('no labels', flat().replace(';TYPE:', ';x:'), 'outer walls', {}),
                                 ('raft', flat().replace('Outer wall', 'Support interface'), 'raft', {}), ('no layers', flat().replace(';LAYER_CHANGE', ';x'), 'no marks for the layers', {}), ('empty', '', 'no marks', {}),
                                 ('test', flat(start='_JKS_PRINT_START FILAMENT_TYPE=PLA CAL=pa'), 'JKS test', {}), ('full', flat(parts=((1, 1, 218, 218),), purge=False), 'no room', {'bed': [0, 0, 220, 220]}),
                                 ('again', 'x\n' + B.MARK + ': 5 mm\n' + flat(), 'already', {})):
        got, why = go(d, name, text, **kw)
        ok(got is None and want in str(why), 'refuse %s: %s' % (name, why))


def real(d):
    for path in sys.argv[2:] if sys.argv[1:2] == ['--only'] else sys.argv[1:]:
        for width in (5, 12):
            b = os.path.join(d, 'b.gcode')
            c = {'width': width, 'bed': [0, 0, 350, 350]}
            try:
                info = B.brim(path, b, c)
            except J.Refuse as e:
                print('  %s: no, %s' % (os.path.basename(path), e))
                break
            info['pull'] = 8
            same('%s %d' % (os.path.basename(path), width), path, b, c, info)
            print('  %s %d mm: %s' % (os.path.basename(path), width, {k: info[k] for k in ('rings', 'line', 'grams', 'seconds', 'skirt', 'cut')}))


if __name__ == '__main__':
    sys.exit(main())
