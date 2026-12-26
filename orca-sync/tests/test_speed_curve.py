"""Speed curve -> Orca process settings (0.3.0), without OrcaSlicer.

    python -I tests/test_speed_curve.py
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("sync", HERE.parent / "JKS_Orca_Sync_any_any.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
FAILS, COUNT = [], [0]


def check(cond, what):
    COUNT[0] += 1
    if not cond:
        FAILS.append(what)
        print("FAIL:", what)


PROC = {"travel_speed": "500", "travel_acceleration": "10000", "outer_wall_acceleration": "5000",
        "inner_wall_speed": "300", "inner_wall_acceleration": "10000", "inner_wall_line_width": "0.45",
        "sparse_infill_speed": "270", "sparse_infill_acceleration": "10000", "sparse_infill_line_width": "0.45",
        "internal_solid_infill_speed": "250", "internal_solid_infill_acceleration": "10000",
        "internal_solid_infill_line_width": "110%", "layer_height": "0.2"}


def run(var, proc=PROC):
    ctx = S.Ctx({"process": lambda k: proc.get(k), "filament": lambda k: None})
    ch, _ = S.build_changes(S.parse_jks(var), "PLA", ctx)
    return {c["key"]: c for c in ch}


curve = {"pts": [[120, 4000, 1], [219, 4000, 1], [295, 3200, 1], [399, 2900, 1], [538, 1700, 1]],
         "travel": [399, 2900], "shaper": 3500, "t": 1}
c = run({"jks_speed_curve": curve, "jks_cal_pla_max_flow": 20})
check(c["travel_speed"]["new"] == "399" and c["travel_acceleration"]["new"] == "2900", "travel from the curve")
check(c["outer_wall_acceleration"]["new"] == "2900", "outer wall: shaper 3500 lowered to travel 2900")
# 0.85*20/(0.45*0.2) = 188 mm/s
check(c["inner_wall_speed"]["new"] == "188", "inner wall capped by flow: %s" % c.get("inner_wall_speed"))
check(c["inner_wall_acceleration"]["new"] == "4000", "inner wall accel from curve at 188 mm/s")
# 110% of 0.4 = 0.44 -> 193
check(c["internal_solid_infill_speed"]["new"] == "193", "percent line width: %s" % c.get("internal_solid_infill_speed"))
# shaper under travel accel, saved from the shaper test
c = run({"jks_speed_curve": curve, "jks_shaper_auto": {"accel": 2000}})
check(c["outer_wall_acceleration"]["new"] == "2000", "outer wall from shaper test")
check("inner_wall_speed" not in c and c["inner_wall_acceleration"]["new"] == "2900", "no flow: speed kept, accel at 300 mm/s")
# nothing saved: nothing touched
check(not any(k in run({}) for k in PROC), "no curve, no speed changes")
check(not run({"jks_speed_curve": "junk"}), "bad curve ignored")
# no shaper test (Larry has no accelerometer): printer.cfg's shaper instead
check(S.shaper_accel_from_cfg({"shaper_type_x": "ei", "shaper_freq_x": 62.8, "shaper_type_y": "mzv", "shaper_freq_y": 34.6}) == 3400,
      "Larry printer.cfg shapers -> about Klipper's 3500")
check(S.shaper_accel_from_cfg({"shaper_type_x": "mzv", "shaper_freq_x": 98, "shaper_type_y": "mzv", "shaper_freq_y": 56.4}) == 9200,
      "Chris printer.cfg shapers -> Klipper's 9200")
check(S.shaper_accel_from_cfg({}) == 0 and S.shaper_accel_from_cfg({"shaper_type_x": "odd", "shaper_freq_x": 50}) == 0, "unknown shaper: 0")
c = run({"jks_speed_curve": dict(curve, shaper=0), "jks_shaper_cfg": {"shaper_type_x": "ei", "shaper_freq_x": 62.8,
                                                                      "shaper_type_y": "mzv", "shaper_freq_y": 34.6}})
check(c["outer_wall_acceleration"]["new"] == "2900" and "printer.cfg" in c["outer_wall_acceleration"]["why"], "outer wall from printer.cfg shaper")
c = run({"jks_speed_curve": dict(curve, shaper=0, travel=[538, 1700]), "jks_shaper_cfg": {"shaper_type_y": "mzv", "shaper_freq_y": 20}})
check(c["outer_wall_acceleration"]["new"] == "1100", "printer.cfg shaper under travel accel is used: %s" % c.get("outer_wall_acceleration"))
print("\n%d problem(s). %d checks ran." % (len(FAILS), COUNT[0]))
sys.exit(1 if FAILS else 0)
