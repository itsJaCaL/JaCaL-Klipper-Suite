"""Write the JKS test files (test_files/*.gcode).

    python tools/make_test_files.py          write them
    python tools/make_test_files.py --check  exit 1 if any is missing or out of date

Each file starts a JKS calibration test the same way the Calibrate menu does,
then draws it one part per line, so Klipper times it and counts the filament
like any sliced print, and Pause / Cancel work as usual. The macros work out
the shapes for the printer they run on, so one file fits every printer.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'test_files')
LINES = 400

# file name, what it is, the command the Calibrate menu button sends
TESTS = [
    ('JKS_first_layer', 'First layer - 5 thin patches, babystep while it prints', '_JKS_CAL_FIRST_LAYER GO=1'),
    ('JKS_flow', 'Flow - squares from 85% to 115%', '_JKS_CAL_FLOW GO=1 CENTER=1.0 STEP=0.05'),
    ('JKS_temperature_tower', 'Temperature tower', '_JKS_CAL_TEMP GO=1'),
    ('JKS_pressure_advance_direct', 'Pressure advance lines, direct drive (0 to 0.1)', '_JKS_CAL_PA GO=1 START=0 STEP=0.01'),
    ('JKS_pressure_advance_bowden', 'Pressure advance lines, bowden (0 to 1.0)', '_JKS_CAL_PA GO=1 START=0 STEP=0.1'),
    ('JKS_pressure_advance_tower_direct', 'Pressure advance tower, direct drive', '_JKS_CAL_PA_TOWER GO=1 START=0 STEP=0.01'),
    ('JKS_pressure_advance_tower_bowden', 'Pressure advance tower, bowden', '_JKS_CAL_PA_TOWER GO=1 START=0 STEP=0.1'),
    ('JKS_pressure_advance_smooth_time', 'Pressure advance smooth time', '_JKS_CAL_PA_SMOOTH GO=1'),
    ('JKS_retraction_direct', 'Retraction length, direct drive', '_JKS_CAL_RETRACT GO=1 START=0.2 STEP=0.2'),
    ('JKS_retraction_bowden', 'Retraction length, bowden', '_JKS_CAL_RETRACT GO=1 START=1 STEP=1'),
    ('JKS_retraction_speed', 'Retraction speed', '_JKS_CAL_RETRACT_SPEED GO=1'),
    ('JKS_ringing', 'Ringing (input shaper by eye)', '_JKS_CAL_RINGING GO=1'),
    ('JKS_bridge_flow', 'Bridging - flow', '_JKS_CAL_BRIDGE GO=1 KIND=flow START=0.7 STEP=0.1'),
    ('JKS_bridge_speed', 'Bridging - speed', '_JKS_CAL_BRIDGE GO=1 KIND=speed START=10 STEP=10'),
    ('JKS_overhang_fan', 'Overhangs and fan', '_JKS_CAL_OVERHANG GO=1'),
    ('JKS_min_layer_time', 'Minimum layer time', '_JKS_CAL_MIN_LAYER GO=1'),
    ('JKS_min_layer_time_fast', 'Minimum layer time, strong cooling (5 to 1 s)', '_JKS_CAL_MIN_LAYER GO=1 KIND=fast'),
    ('JKS_corner_speed', 'Corner speed (square corner velocity)', '_JKS_CAL_SCV GO=1'),
    ('JKS_size', 'Size and elephant foot', '_JKS_CAL_SIZE GO=1'),
    ('JKS_holes', 'Hole sizes', '_JKS_CAL_HOLES GO=1'),
    ('JKS_ironing', 'Ironing flow', '_JKS_CAL_IRONING GO=1'),
    ('JKS_second_nozzle', 'Second nozzle offset (IDEX only)', '_JKS_CAL_TOOLS GO=1'),
    ('JKS_z_offset_strip', 'Z offset strip with a ruler (0.1 mm up to as low as is safe)', '_JKS_CAL_Z_STRIP GO=1'),
    ('JKS_z_offset_strip_fine', 'Z offset strip, fine pass (+0.04 to -0.04 mm)', '_JKS_CAL_Z_STRIP GO=1 START=0.04 END=-0.04'),
    ('JKS_adaptive_pa_direct', 'Adaptive pressure advance, direct drive (0 to 0.1)', '_JKS_CAL_APA GO=1 START=0 STEP=0.01'),
    ('JKS_adaptive_pa_bowden', 'Adaptive pressure advance, bowden (0 to 1.0)', '_JKS_CAL_APA GO=1 START=0 STEP=0.1'),
    ('JKS_small_area_flow', 'Small area flow compensation', '_JKS_CAL_SAFC GO=1'),
    ('JKS_scarf_seam', 'Scarf seam length and flow', '_JKS_CAL_SCARF GO=1'),
    ('JKS_overhang_speeds', 'Overhang speeds for 4 steepness levels', '_JKS_CAL_OVERHANG_SPEED GO=1'),
    ('JKS_size_xy_compensation', 'Size, holes and X-Y compensation (3 tubes)', '_JKS_CAL_DIMS GO=1'),
    ('JKS_fit_tolerance', 'Fit tolerance (rings with pins printed in place)', '_JKS_CAL_FIT GO=1'),
    ('JKS_menu_test', 'the test you picked in the JKS menu (started by the menu, not by hand)', '_JKS_CAL_FROM_MENU'),
]


def body(title, cmd):
    head = ['; JKS test file: %s' % title,
            '; From JaCaL Klipper Suite (JKS). JKS works the test out for the printer it runs on,',
            '; so this file fits any printer with JKS installed. It uses the material JKS has saved;',
            '; add MATERIAL=PETG (or another) to the line below to test a different one.',
            '; Each _JKS_CAL_RUN line draws the next part of the test.',
            '%s FILE=1' % cmd]
    return '\n'.join(head + ['_JKS_CAL_RUN LINES=%d' % LINES] * LINES + ['_JKS_CAL_FILE_END', ''])


def main():
    check = '--check' in sys.argv
    os.makedirs(OUT, exist_ok=True)
    bad = []
    want = set()
    for name, title, cmd in TESTS:
        path = os.path.join(OUT, name + '.gcode')
        want.add(name + '.gcode')
        text = body(title, cmd)
        old = open(path, encoding='utf-8', newline='').read() if os.path.exists(path) else None
        if old != text:
            if check:
                bad.append(name)
            else:
                with open(path, 'w', encoding='utf-8', newline='\n') as f:
                    f.write(text)
    extra = [f for f in os.listdir(OUT) if f.endswith('.gcode') and f not in want]
    if check:
        if bad or extra:
            print('test files out of date: %s - run python tools/make_test_files.py' % ', '.join(bad + extra))
            return 1
        return 0
    for f in extra:
        os.remove(os.path.join(OUT, f))
    print('wrote %d test files to test_files/' % len(TESTS))
    return 0


if __name__ == '__main__':
    sys.exit(main())
