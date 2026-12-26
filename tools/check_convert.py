"""Checks engine/jks_convert.py: a sliced file changed to another material must draw the same thing, only cooler or
hotter, slower and with other fans. The before and after files are played back here, without the converter's own code.

    python tools/check_convert.py [your own .gcode files]
"""
import math
import os
import re
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, os.path.join(ROOT, 'engine'))
import jks_convert as J  # noqa: E402

BAD, DONE = [], [0]
AREA = math.pi * 1.75 ** 2 / 4
TO = {'PLA': dict(material='PLA', nozzle_temp=210, bed_temp=60, chamber=0, fan_min=100, fan_max=100, max_flow=15),
      'ABS': dict(material='ABS', nozzle_temp=250, bed_temp=100, chamber=45, fan_min=0, fan_max=30, max_flow=12, nozzle_max=295, bed_max=115),
      'TPU': dict(material='TPU', nozzle_temp=225, bed_temp=50, chamber=0, fan_min=50, fan_max=100, max_flow=4),
      'PETG': dict(material='PETG', nozzle_temp=240, bed_temp=80, chamber=0, fan_min=30, fan_max=60, max_flow=11, shrink=99.5, retract=0.6, flow=0.95, pa=0.05)}


def ok(good, what):
    DONE[0] += 1
    if not good and len(BAD) < 60:
        BAD.append(what)
        print('FAIL', what[:400])
    return good


def play(path):
    """Every move as (x, y, mm of filament, mm/s, layer, label), and every other command with its layer."""
    x = y = e = f = 0.0
    rel, ab, layer, label = True, True, 0, ''
    moves, cmds = [], []
    with open(path, encoding='utf-8', errors='surrogateescape') as h:
        for n, line in enumerate(h, 1):
            if line.startswith(';'):
                if line.startswith((';LAYER_CHANGE', ';LAYER:', '; CHANGE_LAYER')):
                    layer += 1
                elif line.startswith((';TYPE:', '; FEATURE: ')):
                    label = line.split(':', 1)[1].strip().lower()
                continue
            line = line.split(';')[0].strip()
            if not line:
                continue
            w = line.split()
            if not re.match(r'G[0123]$', w[0]):
                if w[0] in ('M82', 'M83'):
                    rel = w[0] == 'M83'
                elif w[0] in ('G90', 'G91'):
                    ab = w[0] == 'G90'
                elif w[0] == 'G92' and 'E' in line:
                    e = float(line.split('E')[1])
                cmds.append((layer, line, len(moves)))
                continue
            p = {q[0]: float(q[1:]) for q in w[1:]}
            f = p.get('F', f)
            nx, ny = (p.get('X', x), p.get('Y', y)) if ab else (x + p.get('X', 0), y + p.get('Y', 0))
            de = 0.0
            if 'E' in p:
                de = p['E'] if rel else p['E'] - e
                e = p['E']
            d = math.hypot(nx - x, ny - y)
            if 'I' in p or 'J' in p:
                i, j = p.get('I', 0), p.get('J', 0)
                a = math.atan2(ny - y - j, nx - x - i) - math.atan2(-j, -i)
                a = (-a if w[0] == 'G2' else a) % (2 * math.pi) or 2 * math.pi
                d = math.hypot(i, j) * a
            if len(p) > ('F' in p):             # a line with only F moves nothing
                moves.append((nx, ny, de, f / 60, layer, label, d, p.get('Z')))
            x, y = nx, ny
    return moves, cmds


def same(name, a_path, b_path, c, info):
    a, ac = play(a_path)
    b, bc = play(b_path)
    if not ok(len(a) == len(b), '%s: %d moves became %d' % (name, len(a), len(b))):
        return
    k = 1 + info['grown'] / 100
    fam = c['material'].split('-')[0]
    walls = {'TPU': 30, 'PETG': 80, 'ABS': 120}.get(fam, 1e9)
    worst = {}

    def note(what, by, n):
        if by > worst.get(what, (0, 0))[0]:
            worst[what] = (by, n)
    mid = None
    for n, (p, q) in enumerate(zip(a, b)):
        custom = p[5] in ('custom', '') and p[4] > 0 and any(m[5] for m in a[n:n + 1])
        prints = p[2] > 0 and p[6] > 0 and p[5] != 'custom'
        if k == 1:
            note('moved', max(abs(p[0] - q[0]), abs(p[1] - q[1])) - 0.0005, n)
        elif prints and p[4] and p[6] > 1 and a[n - 1][5] == p[5] and a[n - 1][4] == p[4]:
            note('size', abs(q[6] / p[6] - k) * p[6] - 0.02, n)
        if p[7] != q[7]:
            note('Z', 1, n)
        if q[3] > p[3] * 1.011 + 0.01:
            note('faster', q[3] - p[3], n)
        if prints:
            if q[6] > 0.05 and p[4]:
                note('melts too much', q[2] * AREA / q[6] * q[3] / c['max_flow'] - 1.045, n)
            if p[4] and p[5] in ('outer wall', 'external perimeter', 'wall-outer'):
                note('outer wall too fast', q[3] / walls - 1.035, n)
        elif not custom and abs(q[3] - p[3]) > 0.032 * p[3] + 0.01 and p[6]:
            note('travel changed', abs(q[3] - p[3]), n)
        if p[4] == 0 or custom:
            note('start or end changed', abs(p[2] - q[2]) - 1e-9, n)
    for what, (by, n) in worst.items():
        ok(by <= 0, '%s: %s by %.4f at move %d: %s -> %s' % (name, what, by, n, a[n], b[n]))
    if k == 1 and not c.get('flow') and not c.get('retract'):
        ok(abs(sum(p[2] for p in a) - sum(q[2] for q in b)) < 1e-6 * len(a) + 1e-6, '%s: other amount of filament' % name)
    # heat: off stays off, the rest is what the material needs
    for (word, want, off) in (('M104', c['nozzle_temp'], 170), ('M109', c['nozzle_temp'], 170), ('M140', c['bed_temp'], 1), ('M190', c['bed_temp'], 1)):
        x = [float(m.group(1)) for _, l, _ in ac for m in [re.match(word + r' .*?S([\d.]+)', l)] if m]
        y = [float(m.group(1)) for _, l, _ in bc for m in [re.match(word + r' .*?S([\d.]+)', l)] if m]
        ok(len(x) == len(y) and all((t == s if s < off else abs(t - want) <= 10) for s, t in zip(x, y)), '%s: %s %s -> %s' % (name, word, x[:6], y[:6]))
    # fan
    on = {'PLA': 1}.get(fam, 3)
    fans = [(layer, float(m.group(1)) / 2.55, l) for layer, l, _ in bc for m in [re.match(r'M106 S([\d.]+)', l)] if m]
    ok(all(v == 0 or layer > on and c['fan_min'] - 1 <= v <= c['fan_max'] + 1 or not layer for layer, v, _ in fans), '%s: fan %s' % (name, fans[:5]))
    if c['fan_min'] > 5 and max(m[4] for m in a) > on + 2:
        ok(any(v for _, v, _ in fans), '%s: no fan at all' % name)
    # nothing else came in or went missing
    skip = re.compile(r'M10[46]|M107|M109|M1[49][01]|SET_PRESSURE|M900|T\d|M221|SET_HEATER|.*=')
    ok([l for _, l, _ in ac if not skip.match(l)] == [l for _, l, _ in bc if not skip.match(l)], '%s: other commands' % name)
    text = open(b_path, encoding='utf-8', errors='replace').read()
    ok('\n; JKS changed this file from ' in text[:3000], '%s: no mark' % name)
    pa = [l for layer, l, _ in bc if layer and l.startswith(('SET_PRESSURE', 'M900'))]
    ok(all('pa' in c and l == 'SET_PRESSURE_ADVANCE ADVANCE=%g' % c['pa'] for l in pa), '%s: pressure advance %s' % (name, pa[:2]))
    return text


def made(style='orca', temps=(215, 210), layers=8, size=60, tools='T0', start=None, absolute=False, extra='', per=0.0333, speed=200, brim=False):
    """A small file the way a slicer writes it."""
    lab = {'orca': ';TYPE:%s', 'bambu': '; FEATURE: %s', 'cura': ';TYPE:%s', 'none': ';%s'}[style]
    names = {'cura': ('WALL-OUTER', 'WALL-INNER', 'FILL', 'SKIN')}.get(style, ('Outer wall', 'Inner wall', 'Sparse infill', 'Bridge'))
    change = {'cura': ';LAYER:%d', 'bambu': '; CHANGE_LAYER ;%d'}.get(style, ';LAYER_CHANGE ;%d')
    out = ['; generated by OrcaSlicer 2.5.3 on 2026-12-08 at 11:05:32',
           'M140 S60', 'M104 S150', start or '_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=%d CHAMBER_TEMP=0 FILAMENT_TYPE=PLA NOZZLE_DIAMETER=0.4 INITIAL_TOOL=0 MESH_MIN=100,100 MESH_MAX=%d,%d PLATE="High Temp Plate" WAIT=1' % (temps[0], 100 + size, 100 + size),
           'G90', 'G21', 'M82' if absolute else 'M83', tools, 'M104 S%d ; set nozzle temperature' % temps[0], 'M106 S0', 'G1 X20 Y5 F6000', 'G1 X90 Y5 E8 F1500']
    e = [8.0]

    def ex(v):
        e[0] += v
        return 'E%.5f' % (e[0] if absolute else v)
    if absolute:
        out.append('G92 E0'), e.__setitem__(0, 0.0)
    for n in range(layers):
        out += [change % n, ';Z:%.2f' % (0.2 * n + 0.2), 'G1 %s F2400' % ex(-0.8), 'G1 Z%.2f F9000' % (0.2 * n + 0.2), 'G1 X100 Y100 F18000', 'G1 %s F2400' % ex(0.8)]
        if n == 1:
            out += ['M104 S%d' % temps[1], 'M106 S255', 'SET_PRESSURE_ADVANCE ADVANCE=0.03']
        if n == 0 and brim:
            out += [lab % 'Brim', 'G1 F3000', 'G1 X%d Y99 %s' % (100 + size, ex(size * per)), 'G1 X100 Y100 F18000']
        for i, name in enumerate(names):
            out += [lab % name, 'G1 F%d' % (speed * 60 * (1, 1.2, 1.5, 0.3)[i] if n else 3000)]
            s, o = size - 2 * i, 100 + i
            out += ['G1 X%.3f Y%.3f %s' % (o + s, o, ex(s * per)), 'G1 X%.3f Y%.3f %s' % (o + s, o + s / 2, ex(s * per / 2)),
                    'G3 X%.3f Y%.3f I%.3f J0 %s' % (o, o + s / 2, -s / 2, ex(s / 2 * math.pi * per)), 'G1 X%.3f Y%.3f %s' % (o, o, ex(s * per / 2)),
                    'G1 X%.3f Y%.3f %s F9000' % (o + 1, o, ex(-0.1)), 'G1 %s F2400' % ex(0.1), 'G1 X%.3f Y%.3f F18000' % (o + 1, o + 1)]
        if extra and n == 3:
            out += extra.split('\n')
    out += [lab % 'Custom', 'G1 %s F1800' % ex(-5), 'M106 S0', '_JKS_PRINT_END' if not start else 'PRINT_END', 'M104 S0', 'M140 S0',
            '; filament used [mm] = 1234.56, 0.00', '; filament used [g] = 3.68, 0.00', '; total filament used [g] = 3.68', '; estimated printing time (normal mode) = 1h 2m 3s',
            '; CONFIG_BLOCK_START', '; filament_type = PLA;PLA', '; filament_density = 1.24,1.24', '; filament_flow_ratio = 0.98,0.98', '; nozzle_temperature = %d,%d' % (temps[1], temps[1]),
            '; nozzle_temperature_initial_layer = %d,%d' % (temps[0], temps[0]), '; retraction_length = 0.8', '; enable_support = 1', '; first_layer_bed_temperature = 60', '; CONFIG_BLOCK_END', '']
    return '\n'.join(out)


def go(folder, name, text, c, **kw):
    a, b = os.path.join(folder, 'a.gcode'), os.path.join(folder, 'b.gcode')
    with open(a, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
        f.write(text)
    c = dict(c, **kw)
    try:
        info = J.convert(a, b, c)
    except J.Refuse as e:
        return None, str(e)
    return same(name, a, b, c, info), info


def main():
    with tempfile.TemporaryDirectory() as d:
        for to, c in TO.items():
            if to == 'PLA':
                continue
            for style in ('orca', 'bambu', 'cura', 'none'):
                for size in (12, 60, 200):
                    for ab in (False, True):
                        go(d, '%s %s %d%s' % (to, style, size, ' absolute' if ab else ''), made(style, size=size, absolute=ab), c)
        text, info = go(d, 'ABS', made(size=200), TO['ABS'])
        ok('BED_TEMP=100 EXTRUDER_TEMP=255 CHAMBER_TEMP=45 FILAMENT_TYPE=ABS NOZZLE_DIAMETER=0.4 INITIAL_TOOL=0' in text and 'PLATE="High Temp Plate" WAIT=1' in text, 'start line: %s' % text[:500])
        ok('M104 S150\n' in text and 'M104 S255 ; set nozzle' in text and 'M104 S250\n' in text and text.count('M104 S0') == 1, 'temperatures')
        ok('; filament_type = ABS;PLA' in text and '; filament used [g] = 3.09, 0.00' in text and '; nozzle_temperature = 250,210' in text, 'notes: %s' % text[-700:])
        ok(any('no brim' in w for w in info['warn']) and any('1.4 mm too small' in w for w in info['warn']) and any('supports' in w for w in info['warn']), 'warnings: %s' % info['warn'])
        ok('SET_PRESSURE' not in text and info['from'] == 'PLA' and info['size'] == 200, 'info: %s' % info)
        info = go(d, 'brim', made(size=200, brim=True), TO['ABS'])[1]
        ok(not any('no brim' in w for w in info['warn']), 'has a brim: %s' % info['warn'])
        ok(not any('lifts' in w for w in go(d, 'small', made(size=40), TO['ABS'])[1]['warn']), 'a small part does not lift')
        # tool of a filament changer
        mmu = 'MMU_START_SETUP INITIAL_TOOL=0 REFERENCED_TOOLS=0 TOOL_COLORS=ff0000,00ff00 TOOL_TEMPS=215,215 TOOL_MATERIALS=PLA,PLA FILAMENT_NAMES=a,b\n_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=215 FILAMENT_TYPE=PLA INITIAL_TOOL=0'
        text = go(d, 'mmu', made(start=mmu), TO['ABS'], tool=1)[0]
        ok('INITIAL_TOOL=1 REFERENCED_TOOLS=1 TOOL_COLORS=ff0000,00ff00 TOOL_TEMPS=215,250 TOOL_MATERIALS=PLA,ABS' in text and '\nT1\n' in text and '\nT0\n' not in text, 'other tool: %s' % text[:600])
        ok('_JKS_PRINT_START CHAMBER_TEMP=45 BED_TEMP=100' in text and '; filament_type = PLA;ABS' in text and '; filament used [mm] = 0.00, 1234.56' in text, 'other tool: %s' % text[-600:])
        text = go(d, 'placeholders', made(start=mmu.replace('REFERENCED_TOOLS=0', 'REFERENCED_TOOLS=!referenced_tools!').replace('PLA,PLA', '!materials!')), TO['ABS'])[0]
        ok('REFERENCED_TOOLS=!referenced_tools!' in text and '!materials!' in text, "Happy Hare's own words stay")
        # somebody else's start macro, and one that only heats by hand
        text = go(d, 'other macro', made(start='START_PRINT BED=60 HOTEND=215 MATERIAL="PLA" CHAMBER=0'), TO['PETG'])[0]
        ok('START_PRINT BED=80 HOTEND=245 MATERIAL="PETG" CHAMBER=0' in text and 'M221 S95' in text and text.count('SET_PRESSURE_ADVANCE ADVANCE=0.05') == 2, 'other macro: %s' % text[:900])
        text = go(d, 'by hand', made(start='M190 S60\nM109 S215\nSET_HEATER_TEMPERATURE HEATER=extruder TARGET=215\nSET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60'), TO['ABS'])[0]
        ok('M190 S100\nM109 S255\nSET_HEATER_TEMPERATURE HEATER=extruder TARGET=255\nSET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=100' in text, 'by hand: %s' % text[:500])
        # hotter lines for fast parts, side fan, windows line ends, odd bytes
        text = go(d, 'odd', made(extra='M104 S231.8 ; FlowTemp\nM104 S180\nM106 P2 S200\nM106 P3 S180\nM117 caf\udce9\nG91\nG1 Z1\nG90'), TO['ABS'])[0]
        ok('M104 S260 ;' in text and 'M104 S240\n' in text and 'M106 P2 S0' in text and 'M106 P3 S180' in text, 'odd ones')
        go(d, 'windows', made().replace('\n', '\r\n'), TO['TPU'])
        text = go(d, 'hot end limit', made(), TO['ABS'], nozzle_max=252)[0]
        ok('EXTRUDER_TEMP=252' in text, 'not hotter than it can')
        # what it must not touch
        for name, text, want, kw in (('two', made(extra='T1'), 'more than one filament', {}), ('same', made(), 'sliced for PLA already', dict(material='PLA')),
                                     ('no layers', made().replace(';LAYER_CHANGE', ';x'), 'no marks for the layers', {}),
                                     ('test', made(start='_JKS_PRINT_START BED_TEMP=60 EXTRUDER_TEMP=210 FILAMENT_TYPE=PLA CAL=pa'), 'JKS test', {}),
                                     ('no heat', 'G28\n;LAYER_CHANGE\nG1 X10 Y10 E1 F600\n', 'how hot', {}), ('empty', '', 'how hot', {}),
                                     ('again', J.MARK + 'PLA to ABS\n' + made(), 'already changed', {})):
            got, why = go(d, name, text, TO['ABS'], **kw)
            ok(got is None and want in why, 'refuse %s: %s' % (name, why))
        for path in sys.argv[1:]:
            for to, c in TO.items():
                b = os.path.join(d, 'b.gcode')
                try:
                    info = J.convert(path, b, c)
                except J.Refuse as e:
                    print('  %s to %s: no, %s' % (os.path.basename(path), to, e))
                    continue
                same('%s to %s' % (os.path.basename(path), to), path, b, c, info)
    print('%d problem(s). %d checks of changed files ran.' % (len(BAD), DONE[0]))
    return 1 if BAD else 0


if __name__ == '__main__':
    sys.exit(main())
