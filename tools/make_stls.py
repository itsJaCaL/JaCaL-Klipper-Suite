#!/usr/bin/env python3
"""Makes test_files/cube_20mm.stl and test_files/scraper.stl. 3DBenchy_nosupport.stl is the public domain
(CC0) 3DBenchy with fewer triangles, so it loads faster on a pad."""
import math
import os
import struct

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'test_files')


def solid(low, high):
    """Between two outlines with the same number of corners: (x, y, z) each, seen from above counter-clockwise."""
    n, t = len(low), []
    for i in range(n):
        a, b, c, d = low[i], low[(i + 1) % n], high[(i + 1) % n], high[i]
        t += [(a, b, c), (a, c, d)]
        if 0 < i < n - 1:
            t += [(high[0], d, c), (low[0], b, a)]
    return t


def tube(low, high, low_in, high_in):
    """The same with a hole."""
    n, t = len(low), []
    for i in range(n):
        j = (i + 1) % n
        for a, b, c, d in ((low[i], low[j], high[j], high[i]), (low_in[j], low_in[i], high_in[i], high_in[j]),
                           (high[i], high[j], high_in[j], high_in[i]), (low[j], low[i], low_in[i], low_in[j])):
            t += [(a, b, c), (a, c, d)]
    return t


def save(name, tris):
    with open(os.path.join(OUT, name), 'wb') as f:
        f.write(b'JaCaL Klipper Suite'.ljust(80) + struct.pack('<I', len(tris)))
        for a, b, c in tris:
            f.write(struct.pack('<12fH', 0, 0, 0, *a, *b, *c, 0))


def cube(s=20.0):
    c = [(0, 0), (s, 0), (s, s), (0, s)]
    return solid([(x, y, 0) for x, y in c], [(x, y, s) for x, y in c])


def scraper():
    # blade: 40 mm wide, from 0.6 mm at the edge to 4 mm. Handle: 24 mm wide with a round end and a hole to hang it.
    top = [(0, -20, 0.6), (24, -20, 4), (24, 20, 4), (0, 20, 0.6)]
    # blade: starts at x = 0, the handle runs into it
    blade = solid([(x, y, 0) for x, y, _ in top], top)
    n, cx, r = 64, 84.0, 12.0
    arc = [(cx + r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(-n // 4, n // 4 + 1)]
    outer = arc[n // 4:]                                                    # from the tip, counter-clockwise
    outer += [(cx - (cx - 16) * i / 8, r) for i in range(1, 9)]
    outer += [(16.0, r - 2 * r * i / 16) for i in range(1, 16)]
    outer += [(16 + (cx - 16) * i / 8, -r) for i in range(0, 8)]
    outer += arc[:n // 4]
    hole = [(cx + 4 * math.cos(a), 4 * math.sin(a)) for a in (2 * math.pi * i / n for i in range(n))]
    return blade + tube([(x, y, 0) for x, y in outer], [(x, y, 4) for x, y in outer],
                        [(x, y, 0) for x, y in hole], [(x, y, 4) for x, y in hole])


if __name__ == '__main__':
    save('cube_20mm.stl', cube())
    save('scraper.stl', scraper())
