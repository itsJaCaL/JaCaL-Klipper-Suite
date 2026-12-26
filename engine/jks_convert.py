"""Print a sliced file in another material: PLA file in, ABS or TPU file out.

Changes temperatures, fan, speed, pressure advance and the start line, by what each line is (outer wall, bridge,
infill...). It reads one layer at a time, so a big print needs no more memory than a small one. What is in the
shape stays: supports, brim, layer height, infill.

    python jks_convert.py in.gcode out.gcode '{"material": "ABS", "nozzle_temp": 250, ...}'
"""
import json
import math
import os
import re
import sys

MARK = '; JKS changed this file from '
# mm/s at most. Only ever slower than the file. 'other' is everything that has no number of its own.
SPEEDS = {
    'TPU': {'outer': 30, 'top': 30, 'overhang': 20, 'bridge': 25, 'first': 20, 'other': 45},
    'PETG': {'outer': 80, 'top': 80, 'overhang': 40, 'bridge': 40, 'first': 40},
    'ABS': {'outer': 120, 'overhang': 40, 'bridge': 60, 'first': 40},
    'PA': {'outer': 80, 'overhang': 40, 'bridge': 40, 'first': 30},
    'PC': {'outer': 60, 'overhang': 30, 'bridge': 40, 'first': 30},
    'PLA': {'first': 50},
}
LIKE = {'ASA': 'ABS', 'HIPS': 'ABS', 'PCTG': 'PETG', 'PET': 'PETG', 'TPE': 'TPU', 'PVA': 'PLA'}
DENSITY = {'PLA': 1.24, 'PETG': 1.27, 'PCTG': 1.23, 'ABS': 1.04, 'ASA': 1.07, 'HIPS': 1.04, 'TPU': 1.21, 'PA': 1.12, 'PC': 1.2}
SHRINKS = {'ABS': 0.7, 'ASA': 0.6, 'HIPS': 0.6, 'PC': 0.6, 'PA': 1.0}      # %, about, for the warning only
WARPS = 100         # mm: from here a part of these lifts off the bed easily
SLOWEST = 10.0      # mm/s: short layers are not made slower than this
FAN_TIME = 30.0     # s: layers shorter than this get more fan


class Refuse(Exception):
    pass


def base(material):
    return re.split(r'[-+ ]', (material or '').upper())[0]


def kind(name):
    """What a ;TYPE: label means, in the words of Orca, Bambu, PrusaSlicer, SuperSlicer, Creality and Cura."""
    n = name.strip().lower()
    if n in ('custom', 'none', 'undefined', ''):
        return 'custom'
    if 'bridge' in n:
        return 'bridge'
    if 'overhang' in n:
        return 'overhang'
    if n in ('outer wall', 'external perimeter', 'wall-outer'):
        return 'outer'
    if 'top' in n or 'ironing' in n:
        return 'top'
    return 'other'


def item(value, i):
    """The one for tool i out of 210,210,210 or PLA;PLA."""
    v = re.split('[;,]', value)
    return (v[i] if i < len(v) else v[0]).strip().strip('"')


def put(value, i, new):
    sep = ';' if ';' in value else ','
    v = value.split(sep)
    if i < len(v):
        v[i] = re.sub(r'\S(.*\S)?', lambda m: str(new), v[i], count=1) if v[i].strip() else str(new)
    return sep.join(v)


def number(text, other=None):
    m = re.match(r'\s*(-?\d*\.?\d+)', str(text))
    return float(m.group(1)) if m else other


def settings(path, size=400000):
    """The slicer's own settings: Orca, Prusa and Bambu write them at the end, some also at the start."""
    out = {}
    with open(path, 'rb') as f:
        head = f.read(size)
        f.seek(max(0, os.path.getsize(path) - size))
        tail = f.read()
    for part in (head, tail):
        for k, v in re.findall(r'^; ([a-z][a-z0-9_]*) = (.*?)\r?$', part.decode('utf-8', 'replace'), re.M):
            out[k] = v
    return out, head.decode('utf-8', 'replace')


def arc(x0, y0, x, y, i, j, clockwise):
    r = math.hypot(i, j)
    a = math.atan2(y - y0 - j, x - x0 - i) - math.atan2(-j, -i)
    if clockwise:
        a = -a
    if a <= 1e-9:
        a += 2 * math.pi
    return r * a


class Converter:
    def __init__(self, path, c):
        self.c, self.path = c, path
        self.new = c['material'].upper()
        self.fam = LIKE.get(base(self.new), base(self.new))
        s, head = settings(path)
        if MARK in head[:4000]:
            raise Refuse('this file was already changed from another material. Pick the first one, that your slicer made')
        self.start = next((q for q in head.split('\n') if re.match(r'(?!;).*\b(FILAMENT_TYPE|MATERIAL)=', q)), '')
        if re.search(r'\bCAL=', self.start):
            raise Refuse('this is a JKS test. Pick the test again from Calibrate instead, and it is made for what is loaded')
        first = re.search(r'^T(\d+)\s*(;.*)?$', head, re.M)
        begin = re.search(r'\bINITIAL_TOOL=(\d+)', head)
        self.tool = int(begin.group(1)) if begin else int(first.group(1)) if first else 0
        self.to = self.tool if c.get('tool') is None else int(c['tool'])
        said = re.search(r'\b(?:FILAMENT_TYPE|MATERIAL)="?([^\s"]+)', self.start)
        self.old = (item(s['filament_type'], self.tool) if 'filament_type' in s else item(said.group(1), 0) if said else '').upper()
        if base(self.old) == base(self.new) and self.old:
            raise Refuse('it is sliced for %s already' % self.old)
        nozzle = [number(item(s[k], self.tool)) for k in ('nozzle_temperature', 'temperature') if k in s]
        found = re.search(r'\b(?:EXTRUDER|HOTEND|NOZZLE)(?:_TEMP)?=(\d+)', head) or re.search(r'^M109 .*?S(\d+)', head, re.M) or re.search(r'^M104 .*?S(\d+)', head, re.M)
        self.nozzle = next((q for q in nozzle if q), None) or (float(found.group(1)) if found else None)
        bed = re.search(r'\bBED(?:_TEMP)?=(\d+)', head) or re.search(r'^M190 .*?S(\d+)', head, re.M) or re.search(r'^M140 .*?S(\d+)', head, re.M)
        self.bed = float(bed.group(1)) if bed else number(item(s.get('first_layer_bed_temperature', ''), self.tool))
        if not self.nozzle:
            raise Refuse('it does not say how hot the nozzle gets, so JKS can not change that')
        self.density = number(item(s.get('filament_density', ''), self.tool)) or DENSITY.get(base(self.old), 1.24)
        self.area = math.pi * (number(item(s.get('filament_diameter', ''), self.tool), 1.75) / 2) ** 2
        ratio = number(item(s.get('filament_flow_ratio', s.get('extrusion_multiplier', '')), self.tool), 1.0)
        self.ke = 1 / ratio if c.get('flow') and 0.5 < ratio < 1.5 else 1.0         # JKS puts its own flow on top
        own = number(item(s.get('filament_retraction_length', ''), self.tool)) or number(item(s.get('retraction_length', s.get('retract_length', '')), self.tool))
        self.kr = c['retract'] / own if c.get('retract') and own else 1.0
        was = number(s.get('filament_shrink') and item(s['filament_shrink'], self.tool), 100.0)
        self.k = 1.0
        if c.get('shrink') and 90 <= c['shrink'] <= 101 and 90 <= was <= 101:
            self.k = was / c['shrink']
        self.supports = s.get('enable_support', s.get('support_material', '0')) == '1'
        mesh = [re.search(r'\bMESH_%s=(-?[\d.]+),(-?[\d.]+)' % q, head) for q in ('MIN', 'MAX')]
        b = c.get('bed') or [0, 0, 0, 0]
        self.mid = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if all(mesh):
            lo, hi = [[float(q) for q in m.groups()] for m in mesh]
            self.mid = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
            if c.get('bed') and any(m + (q - m) * self.k > e for q, m, e in zip(hi, self.mid, b[2:])) or any(m + (q - m) * self.k < e for q, m, e in zip(lo, self.mid, b[:2])):
                self.k = 1.0            # it would hang over the edge
        self.speeds = dict(SPEEDS.get(self.fam, {}))
        if c.get('bridge_speed'):
            self.speeds['bridge'] = c['bridge_speed']
        self.fast = float(c['max_flow'])
        self.off = 1 if self.fam == 'PLA' else 3            # layers without fan
        self.least = c.get('min_layer_time') or (6.0 if self.fam == 'PLA' else 8.0)
        # where the printer is
        self.x = self.y = self.e = 0.0
        self.f = self.out_f = 0.0
        self.rel = True
        self.moves = True           # G90
        self.what, self.labels, self.layer, self.fan = 'other', False, 0, 0
        self.box = [1e9, 1e9, -1e9, -1e9]
        self.before = self.after = 0.0
        self.slowed, self.lines, self.temps, self.seen = 0, 0, 0, set()

    # ---- single commands
    def hot(self, old):
        if old < 120 or not self.layer and old < self.nozzle - 25:      # off, or only kept warm before the print
            return old
        return min(self.c['nozzle_temp'] + min(max(old - self.nozzle, -10), 10), self.c.get('nozzle_max', 999))

    def warm(self, old):
        if old <= 0:
            return old
        by = min(max(old - self.bed, -10), 10) if self.bed else 0
        return min(max(self.c['bed_temp'] + by, 0), self.c.get('bed_max', 999))

    def start_line(self, line):
        """Somebody's start macro: the numbers keep their names."""
        def temp(m):
            name, old = m.group(1), float(m.group(3))
            if name.startswith('BED'):
                v = self.warm(old)
            elif name.startswith('CHAMBER'):
                v = self.c.get('chamber', 0)
            else:
                v = self.hot(old)
                self.temps += v != old or old == self.c['nozzle_temp']
            return '%s%s=%g' % (name, m.group(2) or '', v)
        line = re.sub(r'\b(BED|EXTRUDER|HOTEND|NOZZLE|CHAMBER)(_TEMP)?=(\d+(?:\.\d+)?)', temp, line)
        line = re.sub(r'\b(FILAMENT_TYPE|MATERIAL)=("?)[^\s"]*("?)', lambda m: '%s=%s%s%s' % (m.group(1), m.group(2), self.new, m.group(3)), line)
        if self.c.get('chamber') and re.match(r'_?JKS_PRINT_START\b', line) and 'CHAMBER' not in line:
            line = re.sub(r'^(\S+)', r'\1 CHAMBER_TEMP=%g' % self.c['chamber'], line)
        line = re.sub(r'\b(INITIAL_TOOL|REFERENCED_TOOLS)=%d\b(?!,)' % self.tool, lambda m: '%s=%d' % (m.group(1), self.to), line)
        line = re.sub(r'\bTOOL_MATERIALS=([^\s!]+)', lambda m: 'TOOL_MATERIALS=' + put(m.group(1), self.to, self.new), line)
        return re.sub(r'\bTOOL_TEMPS=([^\s!]+)', lambda m: 'TOOL_TEMPS=' + put(m.group(1), self.to, '%g' % self.c['nozzle_temp']), line)

    def command(self, line, word):
        """Everything that is no move. None: leave it out."""
        if word in ('M104', 'M109'):
            self.temps += 1
            line = re.sub(r'\bS(\d+(?:\.\d+)?)', lambda m: 'S%g' % self.hot(float(m.group(1))), line, count=1)
            return re.sub(r'\bT%d\b' % self.tool, 'T%d' % self.to, line, count=1)
        if word in ('M140', 'M190'):
            return re.sub(r'\bS(\d+(?:\.\d+)?)', lambda m: 'S%g' % self.warm(float(m.group(1))), line, count=1)
        if word in ('M141', 'M191'):
            return re.sub(r'\bS(\d+(?:\.\d+)?)', lambda m: 'S%g' % (self.c.get('chamber', 0) if float(m.group(1)) else 0), line, count=1)
        if word == 'SET_HEATER_TEMPERATURE':
            how = self.warm if re.search(r'HEATER=heater_bed\b', line) else self.hot if re.search(r'HEATER=extruder\d*\b', line) else None
            return re.sub(r'\bTARGET=(\d+(?:\.\d+)?)', lambda m: 'TARGET=%g' % how(float(m.group(1))), line) if how else line
        if word in ('M106', 'M107'):
            other = re.search(r'\bP([1-9])\b', line)
            if other:                                           # the side fan: none for what warps
                return re.sub(r'\bS[\d.]+', 'S0', line) if other.group(1) == '2' and self.c['fan_max'] < 50 else line
            v = 0 if word == 'M107' else number((re.search(r'\bS([\d.]+)', line) or [0, '255'])[1], 255)
            if v and self.layer:
                return None                                     # the fan follows the new material
            if v:
                self.fan = -1
                return line
            self.fan = 0
            return line
        if word in ('SET_PRESSURE_ADVANCE', 'M900') and self.layer:
            return 'SET_PRESSURE_ADVANCE ADVANCE=%g\n' % self.c['pa'] if self.c.get('pa') is not None else None
        if re.match(r'T\d+$', word):
            self.seen.add(int(word[1:]))
            if len(self.seen) > 1 or int(word[1:]) != self.tool:
                raise Refuse('it uses more than one filament, and JKS can only change files with one')
            return 'T%d\n' % self.to
        if '=' in line:
            return self.start_line(line)
        return line

    # ---- one layer
    def read(self, line):
        """(line, words, mm, mm of filament, mm/s in the file, what) for a move, (line,) for the rest."""
        a = line[:1]
        if a == ';':
            m = re.match(r';\s?(?:TYPE|FEATURE):(.*)', line)
            if m:
                self.what, self.labels = kind(m.group(1)), True
                self.brim = self.brim or 'brim' in line.lower() or 'raft' in line.lower()
            return (line,)
        if a != 'G':
            word = line.split(None, 1)[0].upper() if line.strip() else ''
            if word == 'M82':
                self.rel = False
            elif word == 'M83':
                self.rel = True
            return (self.command(line, word) if word else line,)
        words = line.split(';', 1)[0].split()
        g = words[0]
        if g not in ('G1', 'G0', 'G2', 'G3'):
            if g == 'G90':
                self.moves = True
            elif g == 'G91':
                self.moves = False
            elif g == 'G92':
                for w in words[1:]:
                    if w[0] in 'Ee':
                        self.e = number(w[1:], 0.0)
            return (line,)
        x, y, i, j, r, e, f = self.x, self.y, 0.0, 0.0, 0.0, None, None
        try:
            for w in words[1:]:
                k, v = w[0], float(w[1:])
                if k == 'X':
                    x = v if self.moves else x + v
                elif k == 'Y':
                    y = v if self.moves else y + v
                elif k == 'E':
                    e = v
                elif k == 'F':
                    f = v
                elif k == 'I':
                    i = v
                elif k == 'J':
                    j = v
                elif k == 'R':
                    r = v
        except ValueError:                  # {something} for a macro to fill in
            return (line,)
        if f is not None:
            self.f = f
        de = 0.0
        if e is not None:
            de = e if self.rel else e - self.e
            self.e = e
        d = math.hypot(x - self.x, y - self.y)
        if (i or j) and g in ('G2', 'G3'):
            d = arc(self.x, self.y, x, y, i, j, g == 'G2')
        elif r and d:
            d = 2 * abs(r) * math.asin(min(1.0, d / 2 / abs(r)))
        self.x, self.y = x, y
        return (line, words, d, de, self.f, self.what if self.moves else 'custom')

    def want(self, d, de, f, what):
        """mm/min for this line."""
        top = self.speeds.get(what, self.speeds.get('other', 1e9))
        if self.layer <= 1:
            top = min(top, self.speeds.get('first', 1e9))
        if d > 0.02:
            top = min(top, self.fast * d / (de * self.area))
        return min(f, top * 60)

    def write(self, got, out):
        moves = [q for q in got if len(q) > 1]
        speeds, slow, rest, old = [], 0.0, 0.0, 0.0
        for q in moves:
            _, _, d, de, f, what = q
            prints = de > 0 and d > 0 and what != 'custom'
            v = self.want(d, de, f, what) if prints else f
            speeds.append(v)
            way = d or abs(de)
            old += way / f * 60 if f else 0
            if v:
                if prints:
                    slow += way / v * 60
                else:
                    rest += way / v * 60
        factor = 1.0
        if self.layer and slow > 2 and slow + rest < self.least:
            factor = slow / max(self.least - rest, slow)
        took = slow / factor + rest
        self.before += old
        self.after += took
        lo, hi = self.c['fan_min'], self.c['fan_max']
        fan = 0 if self.layer <= self.off else lo + (hi - lo) * min(max((FAN_TIME - took) / max(FAN_TIME - self.least, 1), 0), 1)
        over = 0 if self.layer <= self.off else hi
        n = 0
        kx, ky = self.mid[0] * (1 - self.k), self.mid[1] * (1 - self.k)
        for q in got:
            if len(q) == 1:
                if q[0] is not None:
                    out.append(q[0])
                continue
            line, words, d, de, f, what = q
            v = speeds[n]
            n += 1
            prints = de > 0 and d > 0 and what != 'custom'
            if prints and self.layer:
                if factor < 1:
                    v = max(v * factor, min(v, SLOWEST * 60))
                now = int(round((over if what in ('bridge', 'overhang') else fan) * 2.55))
                if abs(now - self.fan) > 6 or (now == 0) != (self.fan == 0):
                    out.append('M106 S%d\n' % now if now else 'M107\n')
                    self.fan = now
                self.slowed += v < f * 0.98
                if what != 'other' or not self.labels:
                    b = self.box
                    b[0], b[1], b[2], b[3] = min(b[0], self.at(words, 'X', b[0])), min(b[1], self.at(words, 'Y', b[1])), max(b[2], self.at(words, 'X', b[2])), max(b[3], self.at(words, 'Y', b[3]))
            has_f = any(w[0] == 'F' for w in words)
            if has_f and len(words) == 2:
                if what == 'custom' or not self.layer:
                    out.append(line)
                    self.out_f = f
                continue                                        # it goes out with the next move
            slower = v < self.out_f * 0.99
            change = slower or v > self.out_f * 1.03 or has_f and not prints
            scale = self.layer and what != 'custom' and self.rel
            touch = scale and (self.k != 1 or prints and self.ke != 1 or de and not prints and self.kr != 1)
            if not (change or has_f or touch):
                out.append(line)
                continue
            if not touch and not has_f:
                out.append('G1 F%d\n' % round(v))
                out.append(line)
                self.out_f = v
                continue
            if not touch and has_f and abs(v - f) < 0.5:
                out.append(line)
                self.out_f = f
                continue
            new = [words[0]]
            for w in words[1:]:
                a = w[0]
                if a == 'F':
                    continue
                if touch and a in 'XYIJRE':
                    z = float(w[1:])
                    if a == 'E':
                        z *= self.k * self.k * self.ke if prints else self.kr
                        w = 'E%s' % (('%.5f' % z).rstrip('0').rstrip('.') or '0')
                    elif self.k != 1:
                        z = z * self.k + (kx if a == 'X' else ky if a == 'Y' else 0)
                        w = '%s%s' % (a, ('%.3f' % z).rstrip('0').rstrip('.'))
                new.append(w)
            if change or has_f and v != self.out_f:
                new.append('F%d' % round(v))
                self.out_f = v
            out.append(' '.join(new) + '\n')

    @staticmethod
    def at(words, a, other):
        for w in words:
            if w[0] == a:
                return float(w[1:])
        return other

    def footer(self, line):
        """The slicer's notes, so that Moonraker shows the right material, weight and time."""
        m = re.match(r'; ([^=:]+?)( = |: )(.*?)(\r?\n?)$', line)
        if not m:
            return line
        k, eq, v, end = m.groups()
        new = {'filament_type': self.new, 'nozzle_temperature': '%g' % self.c['nozzle_temp'], 'nozzle_temperature_initial_layer': '%g' % self.c['nozzle_temp'],
               'temperature': '%g' % self.c['nozzle_temp'], 'filament_density': '%g' % DENSITY.get(base(self.new), self.density),
               'filament_max_volumetric_speed': '%g' % round(self.fast, 1)}
        weigh = DENSITY.get(base(self.new), self.density) / self.density * (self.k ** 2)
        if k in ('first_layer_bed_temperature', 'bed_temperature'):
            v = re.sub(r'\d+(\.\d+)?', '%g' % self.c['bed_temp'], v)
        elif k == 'first_layer_temperature':
            v = '%g' % self.c['nozzle_temp']
        elif k in new:
            v = put(v, self.to if len(re.split('[;,]', v)) > self.to else 0, new[k])
        elif k in ('filament used [g]', 'total filament used [g]', 'total filament weight [g]', 'filament used [mm]', 'filament used [cm3]'):
            v = ', '.join('%.2f' % (number(q, 0.0) * (weigh if '[g]' in k else 1)) for q in v.split(','))
            q = v.split(', ')
            if self.to != self.tool and max(self.to, self.tool) < len(q):
                q[self.to], q[self.tool] = q[self.tool], q[self.to]
                v = ', '.join(q)
        elif k.startswith('estimated printing time') and self.before > 0:
            t = sum(int(a) * {'d': 86400, 'h': 3600, 'm': 60, 's': 1}[b] for a, b in re.findall(r'(\d+)([dhms])', v))
            v = spell(t * self.after / self.before)
            self.time = t * self.after / self.before, t
        return '; %s%s%s%s' % (k, eq, v, end)

    def run(self, target, say=lambda pct: None):
        size, got, out, at, shown = os.path.getsize(self.path), [], [], 0, 0
        self.brim, self.time = False, None
        with open(self.path, encoding='utf-8', errors='surrogateescape', newline='\n') as f, open(target, 'w', encoding='utf-8', errors='surrogateescape', newline='\n') as w:
            first, done = True, False
            for line in f:
                at += len(line)
                if line[0] == ';':
                    if line.startswith((';LAYER_CHANGE', '; CHANGE_LAYER', ';LAYER:')):
                        self.write(got, out)
                        if not self.layer and not re.search(r'JKS_PRINT_START', self.start):
                            if self.c.get('pa') is not None:
                                out.append('SET_PRESSURE_ADVANCE ADVANCE=%g\n' % self.c['pa'])
                            if self.c.get('flow'):
                                out.append('M221 S%g\n' % round(self.c['flow'] * 100, 1))
                        w.write(''.join(out))
                        got, out = [], []
                        self.layer += 1
                        pct = min(99, at * 100 // max(size, 1))
                        if pct > shown:
                            shown = pct
                            say(pct)
                    elif ' = ' in line or ': ' in line:
                        if self.layer and got and (line.startswith(('; filament used', '; CONFIG', '; total', '; estimated'))):
                            self.write(got, out)
                            got = []
                        line = self.footer(line)
                got.append(self.read(line))
                if first:
                    first = False
                    got.append(('%s%s to %s\n' % (MARK, self.old or 'another material', self.new),))
            self.write(got, out)
            w.write(''.join(out))
        if self.layer < 1:
            raise Refuse('it has no marks for the layers, so JKS can not tell where they start. OrcaSlicer, PrusaSlicer, Bambu, Creality and Cura files have them')
        if not self.temps:
            raise Refuse('it never sets the nozzle temperature in a way JKS knows, so it would print too hot or too cold')
        return self.report()

    def report(self):
        w, box = [], self.box
        big = max(box[2] - box[0], box[3] - box[1]) if box[2] > box[0] else 0
        f = base(self.new)
        if f in SHRINKS and big >= WARPS:
            w.append('%s lifts off the bed at the corners, and this part is %d mm%s' % (f, big, '' if self.brim else ' with no brim. JKS can add one, and glue helps'))
        if f in SHRINKS and (self.k == 1 or not self.rel) and big >= WARPS:
            w.append('%s shrinks: expect it about %.1f mm too small. After the Size test JKS makes up for that' % (f, big * SHRINKS[f] / 100))
        if f in SHRINKS and not self.c.get('chamber') and big >= WARPS:
            w.append('keep the printer closed and warm, or it can split between layers')
        if self.supports:
            w.append('its supports were made for %s, and may hold on tighter in %s' % (self.old or 'the other material', self.new))
        if f == 'TPU' and self.c.get('retract') is None:
            w.append('it may string, because the retraction is still the one for %s' % (self.old or 'the other material'))
        if not self.labels:
            w.append('it does not say which line is a wall and which is a bridge, so everything got the same speed')
        if not self.rel and (self.c.get('shrink') or self.c.get('retract')):
            w.append('it counts filament in one long number, so size and retraction stay as they were')
        if self.c.get('guess'):
            w.append('the speed is a careful guess (%g mm3/s). The Max flow test finds the real one' % round(self.fast, 1))
        t = self.time or (self.after * 1.1, self.before * 1.1)
        return {'from': self.old, 'to': self.new, 'layers': self.layer, 'seconds': int(t[0]), 'was': int(t[1]), 'size': round(big), 'warn': w,
                'slowed': self.slowed, 'grown': round((self.k - 1) * 100, 2) if self.rel else 0.0, 'labels': self.labels,
                'no_brim': f in SHRINKS and big >= WARPS and not self.brim}


def spell(s):
    s = int(s)
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return ('%dd ' % d if d else '') + ('%dh ' % h if d or h else '') + '%dm %ds' % (m, s % 60)


def convert(path, target, cfg, say=lambda pct: None):
    return Converter(path, cfg).run(target, say)


def main():
    try:
        os.nice(15)                     # Klipper comes first
    except (AttributeError, OSError):
        pass
    try:
        r = convert(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), lambda p: print('%d%%' % p, flush=True))
    except Refuse as e:
        r = {'refused': str(e)}
    print(json.dumps(r))


if __name__ == '__main__':
    main()
