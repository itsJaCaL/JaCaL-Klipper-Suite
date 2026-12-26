# /// script
# requires-python = ">=3.12"
# dependencies = []
#
# [tool.orcaslicer.plugin]
# name = "JKS Orca Sync"
# description = "Read JaCaL Klipper Suite calibration results from your printer and put them into your OrcaSlicer profiles, with a preview of every change."
# author = "JaCaL"
# version = "0.3.0"
# ///
"""JKS Orca Sync for OrcaSlicer (v0.3.0, internal testing).

Reads the calibration results JaCaL Klipper Suite (JKS) saved on a printer
(Klipper save_variables, through Moonraker), works out which OrcaSlicer
settings they belong in, shows every change (profile, old value, new value,
why) and applies only the ones you tick. Every applied change is backed up
first and can be put back from the Backups list.

Flow rule: JKS owns flow. It measured flow on the printer and sets it with
M221 at every print start, so this plugin sets Orca's flow ratios to 1 and the
two never multiply (0.98 x 90% = 88.2% was the bug this fixes).

Plugin type: Pages (a tab). Author: JaCaL.
See README.md, INSTALL.md and CHANGELOG.md.
"""

import copy
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import orca  # provided by OrcaSlicer
except ImportError:  # tests import the logic without Orca
    orca = None

PLUGIN_NAME = "JKS Orca Sync"
VERSION = "0.3.0"
DATA_FOLDER = "jks_orca_sync_data"      # fallback name if Orca gives no plugin storage folder
PRINTERS_FILE = "printers.json"         # no "conf"/"config"/"secret" words: Orca blocks those paths
BACKUP_FOLDER = "backups"
HTTP_TIMEOUT = 8
CHECK_TIMEOUT = 3                       # the quick reachability check made on Orca's plugin worker
HISTORY_FILE = "history.json"           # last applied results, per filament profile
HISTORY_KEEP = 30
SESSION_FILE = "session.json"           # the calibration session being worked through
SEEN_FILE = "seen.json"                 # PA / flow last seen per printer and material (for the PA re-check)
SETTINGS_FILE = "settings.json"
PA_RECHECK_FLOW = 0.03                  # flow change since PA was measured that makes PA worth re-checking

# ----------------------------------------------------------------------------
# JKS results
# ----------------------------------------------------------------------------

# Every key _JKS_SAVE_CALIBRATION accepts, plus the two lists the tuning tests save.
JKS_KEYS = ["pa", "flow", "temp", "retract", "temp_offset", "max_flow", "fan_cap", "bridge_flow",
            "bridge_speed", "retract_speed", "pa_smooth", "overhang_fan", "min_layer_time", "shrink",
            "elephant_foot", "hole_comp", "ironing_flow", "diameter", "soak", "contour_comp",
            "shrink_z", "safc", "scarf_len", "scarf_flow", "fit", "apa", "overhang_speeds"]
# Longest first, so "retract_speed" wins over "speed" style partial matches.
_KEYS_BY_LENGTH = sorted(JKS_KEYS, key=len, reverse=True)
JKS_GLOBALS = ["jks_nozzle_max_flow", "jks_scv", "jks_nozzle", "jks_material", "jks_nozzle_style",
               "jks_speed_curve", "jks_shaper_auto", "jks_shaper_cfg"]

KEY_LABELS = {
    "pa": "Pressure advance", "flow": "Flow (M221)", "temp": "Nozzle temperature",
    "retract": "Retraction length", "temp_offset": "Temperature offset", "max_flow": "Max flow",
    "fan_cap": "Fan cap", "bridge_flow": "Bridge flow", "bridge_speed": "Bridge speed",
    "retract_speed": "Retraction speed", "pa_smooth": "PA smooth time", "overhang_fan": "Overhang fan",
    "min_layer_time": "Minimum layer time", "shrink": "Shrinkage XY", "elephant_foot": "Elephant foot",
    "hole_comp": "Hole compensation", "ironing_flow": "Ironing flow", "diameter": "Filament diameter",
    "soak": "Heat soak", "contour_comp": "Contour compensation", "shrink_z": "Shrinkage Z",
    "safc": "Small area flow comp", "scarf_len": "Scarf length", "scarf_flow": "Scarf flow",
    "fit": "Fit gap", "apa": "Adaptive PA table", "overhang_speeds": "Overhang speeds",
}


def mat_key(material):
    """JKS's own material key: lower case, '-' and ' ' become '_' (PETG-CF -> petg_cf)."""
    return str(material or "").strip().lower().replace("-", "_").replace(" ", "_")


def _num(v):
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


def parse_jks(variables):
    """Split Klipper save_variables into JKS globals and per-material results.

    Returns {"globals": {...}, "materials": {"pla": {"pa": 0.04, ...}, ...}, "done": [...]}.
    """
    out = {"globals": {}, "materials": {}, "done": []}
    for name, value in (variables or {}).items():
        name = str(name)
        if name == "jks_cal_done" and isinstance(value, (list, tuple)):
            out["done"] = [str(x) for x in value]   # steps the JKS wizard has ticked off
            continue
        if name in JKS_GLOBALS:
            out["globals"][name] = value
            continue
        if not name.startswith("jks_cal_") or name in ("jks_cal_pending", "jks_cal_done"):
            continue
        rest = name[len("jks_cal_"):]
        for key in _KEYS_BY_LENGTH:
            if rest.endswith("_" + key) and len(rest) > len(key) + 1:
                mat = rest[: -(len(key) + 1)]
                # JKS material keys are letters, digits and _ only. Skip anything else, such as
                # "pla|primary" (a stray save seen on Chris 2026-12-18, from a JKS button bug).
                if re.fullmatch(r"[a-z0-9_]+", mat):
                    out["materials"].setdefault(mat, {})[key] = value
                break
    return out


# ----------------------------------------------------------------------------
# OrcaSlicer setting values
# ----------------------------------------------------------------------------
# Orca serializes vectors as "a,b", string vectors C-style quoted and joined
# with ";", percents with "%". Inside this plugin a "raw" value is a list of
# element strings for vector settings and a plain string for scalars.

VECTOR_KEYS = {
    # filament (one value per extruder / filament)
    "filament_flow_ratio", "enable_pressure_advance", "pressure_advance", "adaptive_pressure_advance",
    "adaptive_pressure_advance_model", "filament_max_volumetric_speed", "nozzle_temperature",
    "nozzle_temperature_initial_layer", "filament_retraction_length", "filament_retraction_speed",
    "overhang_fan_speed", "slow_down_layer_time", "slow_down_for_layer_cooling", "filament_shrink",
    "filament_shrinkage_compensation_z", "filament_diameter", "filament_type",
    # printer
    "retraction_length", "retraction_speed",
    # process: a list in some Orca versions' saved files, one value in Orca 2.5.3's own profiles.
    # Treating them as a list is harmless for live edits (one number has no comma); file edits
    # keep whatever shape the file already uses (see json_value).
    "bridge_speed", "enable_overhang_speed", "overhang_1_4_speed", "overhang_2_4_speed",
    "overhang_3_4_speed", "overhang_4_4_speed", "small_area_infill_flow_compensation_model",
}
STRING_VECTOR_KEYS = {"adaptive_pressure_advance_model", "filament_type", "small_area_infill_flow_compensation_model"}
SCOPE_LABEL = {"filament": "Filament", "process": "Process", "printer": "Printer"}


def unescape_strings_cstyle(s):
    """Orca's unescape_strings_cstyle: ';' separated, optional "..." with \\ escapes."""
    out, i, n = [], 0, len(s)
    if s == "":
        return []
    while True:
        if i < n and s[i] == '"':
            i += 1
            buf = []
            while i < n and s[i] != '"':
                c = s[i]
                if c == "\\" and i + 1 < n:
                    i += 1
                    c = {"n": "\n", "r": "\r", "t": "\t"}.get(s[i], s[i])
                buf.append(c)
                i += 1
            i += 1  # closing quote
            out.append("".join(buf))
            while i < n and s[i] != ";":
                i += 1
        else:
            j = s.find(";", i)
            j = n if j < 0 else j
            out.append(s[i:j])
            i = j
        if i >= n:
            break
        i += 1  # skip ';'
        if i >= n:
            out.append("")
            break
    return out


def escape_strings_cstyle(items):
    parts = []
    for item in items:
        item = str(item)
        if item == "" or any(c in item for c in ' \t;\\"\r\n'):
            esc = item.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n")
            parts.append('"' + esc + '"')
        else:
            parts.append(item)
    return ";".join(parts)


def to_raw(key, serialized):
    if serialized is None:
        return None
    s = str(serialized)
    if key in STRING_VECTOR_KEYS:
        return unescape_strings_cstyle(s)
    if key in VECTOR_KEYS:
        return [p.strip() for p in s.split(",")] if s != "" else []
    return s


def to_serialized(key, raw):
    if raw is None:
        return None
    if key in STRING_VECTOR_KEYS:
        return escape_strings_cstyle(raw)
    if key in VECTOR_KEYS:
        return ",".join(str(x) for x in raw)
    return str(raw)


def _scalar_text(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return fmt(v, 6)
    return str(v)


def as_serialized(key, value):
    """Orca's serialized text for a value from Preset.config_value().

    The API reference only says it returns "object": it may be the serialized
    string, or a Python list / bool / number. Turn any of those into the string
    form that PresetTransaction.set() takes, so old values display, compare and
    restore the same way whatever this Orca returns.
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        items = [_scalar_text(x) for x in value]
        if key in STRING_VECTOR_KEYS:
            return escape_strings_cstyle(items)
        return ",".join(items)
    return _scalar_text(value)


def fmt(v, places=4):
    """Short number text: 0.0400 -> 0.04, 1.0 -> 1."""
    if isinstance(v, str):
        return v
    s = ("%." + str(places) + "f") % float(v)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def like_old(key, old_raw, value):
    """New raw value shaped like the old one: a vector keeps its element count."""
    if key in VECTOR_KEYS:
        count = len(old_raw) if isinstance(old_raw, list) and old_raw else 1
        return [value] * count
    return value


def first(raw):
    if isinstance(raw, list):
        return raw[0] if raw else None
    return raw


def same(key, old_raw, new_raw):
    if old_raw is None:
        return False
    if key in STRING_VECTOR_KEYS or key not in VECTOR_KEYS:
        a = old_raw if isinstance(old_raw, list) else [old_raw]
        b = new_raw if isinstance(new_raw, list) else [new_raw]
    else:
        a, b = old_raw, new_raw
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        nx, ny = _num(x), _num(y)
        if nx is not None and ny is not None:
            if abs(nx - ny) > 1e-6:
                return False
        elif str(x).strip() != str(y).strip():
            return False
    return True


def fmt_value(v):
    if isinstance(v, list):
        return v[0] if len(v) == 1 else "%d values" % len(v)
    return str(v)


def safc_model(a):
    """JKS's small area flow model, same formula and points as the JKS macro."""
    pts = [0, 0.2, 0.4, 0.6, 0.8, 1.5, 2, 3, 5, 10]
    rows = []
    for i, L in enumerate(pts):
        f = (L / (L + a)) * ((10 + a) / 10) if L > 0 else 0.0
        rows.append(("" if i == 0 else "\n") + "%g,%.4f" % (L, f))  # Orca keeps each point after the first on a new line
    return rows


def apa_model(rows):
    """[[pa, flow, accel], ...] -> Orca's adaptive PA model text."""
    lines = []
    for r in rows or []:
        try:
            pa, flow, accel = float(r[0]), float(r[1]), float(r[2])
        except (TypeError, ValueError, IndexError):
            continue
        lines.append("%s,%s,%s" % (fmt(pa), fmt(flow, 2), fmt(accel, 0)))
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# JKS results -> Orca changes
# ----------------------------------------------------------------------------

class Ctx:
    """What build_changes needs from Orca: a value getter per profile kind."""

    def __init__(self, getters, names=None, fw_retract=False):
        self.getters = getters      # {"filament": fn(key)->serialized|None, ...}
        self.names = names or {}    # {"filament": "Generic PLA @Chris", ...}
        self.fw_retract = bool(fw_retract)

    def get(self, scope, key):
        fn = self.getters.get(scope)
        if not fn:
            return None
        try:
            return fn(key)
        except Exception:
            return None


# Klipper's suggested max_accel for a shaper is about k x frequency squared (its smoothing limit at
# square_corner_velocity 5). k fitted to Klipper's own suggestions, e.g. mzv 34.6 Hz -> 3500, ei 62.8 Hz -> 7300.
SHAPER_K = {"zv": 5.15, "mzv": 2.92, "zvd": 1.5, "ei": 1.84, "2hump_ei": 1.29, "3hump_ei": 0.88}


def shaper_accel_from_cfg(ish):
    """max_accel the printer.cfg shapers allow (the lower axis), or 0 if unknown."""
    out = []
    for ax in ("x", "y"):
        k = SHAPER_K.get(str((ish or {}).get("shaper_type_" + ax) or "").lower())
        f = _num((ish or {}).get("shaper_freq_" + ax))
        if k and f:
            out.append(k * f * f)
    return int(min(out) / 100) * 100 if out else 0


def build_changes(jks, material, ctx):
    """Return (changes, notes) for one material.

    A change: {id, scope, profile, key, label, old, new, old_raw, new_raw, why, tick}.
    Only settings that really differ are listed. notes: results with no Orca setting.
    """
    res = jks["materials"].get(mat_key(material), {})
    glb = jks.get("globals", {})
    changes, notes = [], []

    def add(scope, key, label, value, why, tick=True, raw=False):
        if ctx.getters.get(scope) is None:
            return
        old_s = ctx.get(scope, key)
        if old_s is None:   # this Orca has no such setting: setting it would fail
            notes.append("%s (%s): your Orca doesn't have the %s setting." % (label, fmt_value(value), key))
            return
        old_raw = to_raw(key, old_s)
        new_raw = value if raw else like_old(key, old_raw, value)
        if same(key, old_raw, new_raw):
            return
        changes.append({
            "id": "%s:%s" % (scope, key), "scope": scope, "profile": ctx.names.get(scope, ""),
            "key": key, "label": label, "old": old_s,
            "new": to_serialized(key, new_raw), "old_raw": old_raw, "new_raw": new_raw,
            "why": why, "tick": bool(tick),
        })

    def has(k):
        return k in res and _num(res[k]) is not None if k not in ("apa", "overhang_speeds") else bool(res.get(k))

    # 1. Flow: JKS owns it (M221 at print start). Orca must be 1 so the two never multiply.
    if has("flow"):
        jflow = _num(res["flow"])
        why = ("JKS sets %d%% flow with M221 at every print start. Orca's flow multiplies on top, "
               "so it has to be 1." % round(jflow * 100))
        add("filament", "filament_flow_ratio", "Flow ratio", "1", why)
        add("process", "print_flow_ratio", "Flow ratio (process)", "1", why)

    # 2. Pressure advance: JKS sets it at print start; Orca must not send a different one.
    if has("pa"):
        pa = fmt(_num(res["pa"]))
        add("filament", "pressure_advance", "Pressure advance", pa,
            "JKS sets PA %s at print start. If Orca's PA is on it sends its own value later, so make it match." % pa)
    if has("apa"):
        model = apa_model(res["apa"])
        if model:
            # The table goes first: Orca checks it the moment adaptive PA is switched on, and
            # its empty default (0,0,0) fails "flow must be greater than PA" (seen 2026-12-18).
            old = to_raw("adaptive_pressure_advance_model", ctx.get("filament", "adaptive_pressure_advance_model"))
            add("filament", "adaptive_pressure_advance_model", "Adaptive PA model",
                like_old("adaptive_pressure_advance_model", old, model),
                "The PA / flow / acceleration table from the JKS adaptive PA test.", raw=True)
            add("filament", "enable_pressure_advance", "Enable pressure advance", "1",
                "Needed for Orca's adaptive PA (JKS measured an adaptive PA table).")
            add("filament", "adaptive_pressure_advance", "Adaptive pressure advance", "1",
                "JKS measured PA at several speeds and accelerations.")

    # 3. Max volumetric speed: Orca's limit, kept under what JKS measured.
    if has("max_flow") or _num(glb.get("jks_nozzle_max_flow")):
        limits = [x for x in (_num(res.get("max_flow")), _num(glb.get("jks_nozzle_max_flow"))) if x]
        limit = min(limits)
        old = _num(first(to_raw("filament_max_volumetric_speed",
                                ctx.get("filament", "filament_max_volumetric_speed"))))
        target = fmt(round(limit * 0.85, 1), 1)
        over = old is None or old <= 0 or old > limit + 0.05
        add("filament", "filament_max_volumetric_speed", "Max volumetric speed", target,
            ("JKS measured %s mm3/s as the most it can melt. Orca's %s is over that." % (fmt(limit, 1), fmt(old or 0, 1))
             if over else "JKS measured %s mm3/s; about 85%% of that leaves headroom. Yours is already under it."
             % fmt(limit, 1)), tick=over)

    # 4. Temperature: Orca owns it (JKS only warns when the slicer asks for something else).
    if has("temp"):
        t = int(round(_num(res["temp"])))
        old_t = _num(first(to_raw("nozzle_temperature", ctx.get("filament", "nozzle_temperature"))))
        add("filament", "nozzle_temperature", "Nozzle temperature", str(t),
            "From the JKS temperature tower. JKS warns at print start when Orca asks for something else.")
        old_i = _num(first(to_raw("nozzle_temperature_initial_layer",
                                  ctx.get("filament", "nozzle_temperature_initial_layer"))))
        if old_t is not None and old_i is not None:
            add("filament", "nozzle_temperature_initial_layer", "First layer temperature",
                str(int(round(t + (old_i - old_t)))),
                "Keeps your first layer %+d C from the normal temperature." % int(round(old_i - old_t)))

    # 5. Retraction: firmware retraction means JKS sets it; otherwise it goes in the filament profile.
    if has("retract") or has("retract_speed"):
        if ctx.fw_retract:
            add("printer", "use_firmware_retraction", "Use firmware retraction", "1",
                "This printer has [firmware_retraction], and JKS sets length and speed with it at every print start.")
        else:
            if has("retract"):
                add("filament", "filament_retraction_length", "Retraction length", fmt(_num(res["retract"]), 2),
                    "From the JKS retraction test (no firmware retraction on this printer).")
            if has("retract_speed"):
                add("filament", "filament_retraction_speed", "Retraction speed",
                    fmt(_num(res["retract_speed"]), 0), "From the JKS retraction speed test.")

    # 6. Cooling.
    if has("overhang_fan"):
        add("filament", "overhang_fan_speed", "Overhang fan speed", str(int(round(_num(res["overhang_fan"])))),
            "From the JKS overhang fan test.")
    if has("min_layer_time"):
        mlt = _num(res["min_layer_time"])
        on = to_raw("slow_down_for_layer_cooling", ctx.get("filament", "slow_down_for_layer_cooling"))
        if mlt <= 0:
            add("filament", "slow_down_for_layer_cooling", "Slow down for layer cooling", "0",
                "JKS found this filament doesn't need a minimum layer time.")
        else:
            add("filament", "slow_down_layer_time", "Layer time", fmt(mlt, 1),
                "From the JKS minimum layer time test.")
            if on is not None and str(first(on)).strip() in ("0", "false"):
                add("filament", "slow_down_for_layer_cooling", "Slow down for layer cooling", "1",
                    "Needed so Orca uses the layer time.")

    # 7. Size and filament.
    if has("shrink"):
        add("filament", "filament_shrink", "Shrinkage (XY)", fmt(_num(res["shrink"]), 2) + "%",
            "From the JKS size test.")
    if has("shrink_z"):
        add("filament", "filament_shrinkage_compensation_z", "Shrinkage (Z)", fmt(_num(res["shrink_z"]), 2) + "%",
            "From the JKS size test.")
    if has("diameter"):
        add("filament", "filament_diameter", "Diameter", fmt(_num(res["diameter"]), 3),
            "Measured diameter. Run the JKS flow test again after changing it.")

    # 8. Process settings.
    simple = [("bridge_flow", "bridge_flow", "Bridge flow ratio", 3), ("bridge_speed", "bridge_speed", "Bridge speed", 0),
              ("elephant_foot", "elefant_foot_compensation", "Elephant foot compensation", 3),
              ("hole_comp", "xy_hole_compensation", "X-Y hole compensation", 3),
              ("contour_comp", "xy_contour_compensation", "X-Y contour compensation", 3)]
    for jk, ok, label, places in simple:
        if has(jk):
            add("process", ok, label, fmt(_num(res[jk]), places), "From the JKS %s test." % KEY_LABELS[jk].lower())
    if has("ironing_flow"):
        add("process", "ironing_flow", "Ironing flow", fmt(_num(res["ironing_flow"]), 0) + "%",
            "From the JKS ironing test.")
    if has("safc"):
        a = _num(res["safc"])
        if a > 0:
            add("process", "small_area_infill_flow_compensation", "Small area flow compensation", "1",
                "JKS measured small-area flow loss.")
            add("process", "small_area_infill_flow_compensation_model", "Small area flow model",
                safc_model(a), "The model JKS worked out from the test (a = %s)." % fmt(a, 3), raw=True)
        else:
            notes.append("Small area flow: JKS found no compensation needed, so leave it off.")
    if has("scarf_len"):
        ln = _num(res["scarf_len"])
        if ln > 0:
            cur = ctx.get("process", "seam_slope_type")
            if cur in (None, "none"):
                add("process", "seam_slope_type", "Scarf joint seam", "external",
                    "Turns scarf seams on for outer walls so the JKS scarf length is used.")
            add("process", "seam_slope_min_length", "Scarf length", fmt(ln, 1), "From the JKS scarf seam test.")
            if has("scarf_flow"):
                add("process", "scarf_joint_flow_ratio", "Scarf joint flow ratio", fmt(_num(res["scarf_flow"]), 2),
                    "From the JKS scarf seam test.")
        else:
            add("process", "seam_slope_type", "Scarf joint seam", "none", "JKS found scarf seams don't help here.")
    if has("overhang_speeds"):
        sp = [s for s in res["overhang_speeds"] if _num(s) is not None][:4]
        if len(sp) == 4:
            add("process", "enable_overhang_speed", "Slow down for overhangs", "1",
                "JKS measured safe overhang speeds.")
            for i, s in enumerate(sp):
                add("process", "overhang_%d_4_speed" % (i + 1),
                    "Overhang speed %s" % ["10-25%", "25-50%", "50-75%", "75-100%"][i],
                    fmt(_num(s), 0), "From the JKS overhang speed test.")

    # 8b. Speeds and accelerations from the JKS speed curve (motors), input shaper (walls) and max flow (melt).
    curve = glb.get("jks_speed_curve") if isinstance(glb.get("jks_speed_curve"), dict) else {}
    pts = [(_num(q[0]), _num(q[1])) for q in curve.get("pts") or [] if isinstance(q, (list, tuple)) and len(q) >= 2]
    pts = sorted((v, a) for v, a in pts if v and a)
    trav = curve.get("travel") or []
    if pts and len(trav) >= 2 and _num(trav[0]) and _num(trav[1]):
        tv, ta = _num(trav[0]), _num(trav[1])
        sh = glb.get("jks_shaper_auto") if isinstance(glb.get("jks_shaper_auto"), dict) else {}
        shaper = _num(sh.get("accel")) or _num(curve.get("shaper")) or 0
        from_cfg = not shaper
        if from_cfg:
            shaper = shaper_accel_from_cfg(glb.get("jks_shaper_cfg"))

        def accel_at(v):
            """Highest accel the curve allows at speed v (the next tested speed up; over the top = slowest point)."""
            for pv, pa in pts:
                if pv >= v:
                    return pa
            return pts[-1][1]

        add("process", "travel_speed", "Travel speed", fmt(tv, 0),
            "Best travel point on the JKS speed curve: fastest for typical move lengths, passed 8 warm rounds.")
        add("process", "travel_acceleration", "Travel acceleration", fmt(ta, 0),
            "The motors' safe acceleration at %s mm/s, from the JKS speed curve (20%% kept back)." % fmt(tv, 0))
        if shaper:
            add("process", "outer_wall_acceleration", "Outer wall acceleration", fmt(min(shaper, ta), 0),
                "%s limit for clean walls (%s mm/s2)%s." % ("The printer.cfg shaper's" if from_cfg else "Input shaper's", fmt(shaper, 0),
                ", lowered to the travel acceleration" if shaper > ta else ""))
        # print speeds: what the hotend can melt at this line, then the curve's accel at that speed
        flows = [x for x in (_num(res.get("max_flow")), _num(glb.get("jks_nozzle_max_flow"))) if x]
        layer = _num(first(to_raw("layer_height", ctx.get("process", "layer_height")))) or 0.2
        noz = _num(glb.get("jks_nozzle")) or 0.4
        for key, akey, label, wkey in (("inner_wall_speed", "inner_wall_acceleration", "Inner wall", "inner_wall_line_width"),
                                       ("sparse_infill_speed", "sparse_infill_acceleration", "Sparse infill", "sparse_infill_line_width"),
                                       ("internal_solid_infill_speed", "internal_solid_infill_acceleration",
                                        "Internal solid infill", "internal_solid_infill_line_width")):
            cur = _num(first(to_raw(key, ctx.get("process", key))))
            if not cur:
                continue
            w_s = str(ctx.get("process", wkey) or "").strip()
            w = _num(w_s)
            if not w or w_s.endswith("%"):
                w = noz * (w / 100 if w else 1.125)
            v = min(cur, tv)
            why = []
            if flows:
                cap = 0.85 * min(flows) / (w * layer)
                if cap < v:
                    v, why = cap, ["what the hotend can melt (85%% of %s mm3/s at %s x %s mm)" % (fmt(min(flows), 1), fmt(w, 2), fmt(layer, 2))]
            v = int(v)
            if v < cur:
                add("process", key, label + " speed", str(v), "Lowered to " + (why[0] if why else "the travel speed") + ".")
            add("process", akey, label + " acceleration", fmt(accel_at(v), 0),
                "The motors' safe acceleration at %d mm/s, from the JKS speed curve." % v)

    # 9. Results with no Orca setting (JKS uses them itself).
    if has("pa_smooth"):
        notes.append("PA smooth time %s: JKS sets it with PA at print start." % fmt(_num(res["pa_smooth"])))
    if has("soak"):
        notes.append("Heat soak %s min: JKS waits this long at print start." % fmt(_num(res["soak"]), 0))
    if has("fit"):
        notes.append("Fit gap %s mm per side: for your own designs (parts that slide or turn)." % fmt(_num(res["fit"]), 2))
    if _num(glb.get("jks_scv")):
        notes.append("Square corner velocity %s: JKS sets it at print start. Leave Orca's 'Emit limits to G-code' "
                     "off or Orca's jerk can change it." % fmt(_num(glb["jks_scv"]), 1))
    for k in ("temp_offset", "fan_cap"):
        if has(k):
            notes.append("%s %s: saved by JKS, no Orca setting." % (KEY_LABELS[k], fmt(_num(res[k]), 2)))
    return changes, notes


# ----------------------------------------------------------------------------
# Moonraker
# ----------------------------------------------------------------------------

def normalize_url(url):
    url = (url or "").strip().rstrip("/")
    if url and "://" not in url:
        url = "http://" + url
    return url


def origin_of(url):
    p = urllib.parse.urlsplit(normalize_url(url))
    return "%s://%s" % (p.scheme, p.hostname) if p.hostname else ""


def _get_json(url, api_key="", timeout=HTTP_TIMEOUT):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    if api_key:
        req.add_header("X-Api-Key", api_key)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _is_permission_error(e):
    return "permission" in str(e).lower() and "audit" in str(e).lower()


def permission_message(printer):
    return ("OrcaSlicer hasn't allowed %s's address. Press Read from printer again and press Yes when "
            "OrcaSlicer asks. If it doesn't ask, restart OrcaSlicer and try again."
            % printer.get("name", "this printer"))


def check_printer(printer, getter=None):
    """One quick request first, for a fast, clear error.

    A wrong address fails in 3 s instead of the full timeout, and an address
    Orca hasn't allowed gets a message saying how to allow it.
    """
    base = normalize_url(printer.get("url"))
    if not origin_of(base):
        raise ValueError("Add the printer's Moonraker address first.")
    get = getter or (lambda url, key: _get_json(url, key, CHECK_TIMEOUT))
    try:
        get(base + "/server/info", printer.get("api_key", ""))
    except Exception as e:
        if _is_permission_error(e):
            raise RuntimeError(permission_message(printer))
        _check_error(printer, base, e)


def _check_error(printer, base, e):
    try:
        raise e
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError("Moonraker on %s wants an API key." % printer.get("name", "the printer"))
        raise RuntimeError("Moonraker on %s answered with error %s." % (printer.get("name", "the printer"), e.code))
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError("Couldn't reach %s at %s (%s)." % (printer.get("name", "the printer"), base,
                                                            getattr(e, "reason", e)))


def fetch_printer(printer, getter=None):
    """Read save_variables and JKS hardware facts from Moonraker."""
    get = getter or _get_json
    base = normalize_url(printer.get("url"))
    key = printer.get("api_key", "")
    try:
        data = get(base + "/printer/objects/query?save_variables", key)
    except Exception as e:
        if _is_permission_error(e):
            raise RuntimeError(permission_message(printer))
        raise
    variables = (((data.get("result") or {}).get("status") or {}).get("save_variables") or {}).get("variables") or {}
    fw = False
    try:
        objs = get(base + "/printer/objects/list", key)
        names = ((objs.get("result") or {}).get("objects")) or []
        fw = "firmware_retraction" in names
        if "gcode_macro _JKS_HW" in names:
            hw = get(base + "/printer/objects/query?gcode_macro%20_JKS_HW", key)
            st = (((hw.get("result") or {}).get("status") or {}).get("gcode_macro _JKS_HW") or {})
            if "has_fw_retract" in st:
                fw = bool(st.get("has_fw_retract"))
        if True:
            # the shaper printer.cfg uses now, for outer wall acceleration when JKS has no shaper result.
            # Klipper's input_shaper object isn't in the object list and reports nothing (Larry,
            # 2026-12-22), so read printer.cfg's settings instead.
            q = get(base + "/printer/objects/query?configfile=settings", key)
            ish = ((((q.get("result") or {}).get("status") or {}).get("configfile") or {}).get("settings") or {}).get("input_shaper") or {}
            if ish:
                variables = dict(variables, jks_shaper_cfg=ish)
    except Exception as e:
        if _is_permission_error(e):
            raise RuntimeError(permission_message(printer))
    return {"variables": variables, "fw_retract": fw}


# ----------------------------------------------------------------------------
# Plugin files (printers, backups)
# ----------------------------------------------------------------------------

def data_dir():
    """<OrcaSlicer data>/orca_plugins/jks_orca_sync_data.

    orca.host.plugin.storage() is the plugin's INSTALL folder, which an update
    or reinstall can replace, so saved printers and backups live one level up
    in orca_plugins (the Cloud Uploader keeps its file there the same way).
    """
    try:
        p = orca.host.plugin.storage()
        if p:
            return Path(p).parent / DATA_FOLDER
    except Exception:
        pass
    try:
        for parent in Path(__file__).resolve().parents:
            if parent.name == "orca_plugins":
                return parent / DATA_FOLDER
    except NameError:
        pass
    return Path.home() / ".jks_orca_sync"


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".new")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


def load_printers(folder=None):
    data = _read_json(Path(folder or data_dir()) / PRINTERS_FILE, None)
    if not isinstance(data, list):
        data = [{"name": "Printer 1", "url": "", "api_key": ""}]
    return [{"name": str(p.get("name", "")), "url": normalize_url(p.get("url", "")),
             "api_key": str(p.get("api_key", ""))} for p in data if isinstance(p, dict)]


def save_printers(printers, folder=None):
    clean = [{"name": str(p.get("name", "")).strip()[:40], "url": normalize_url(p.get("url", "")),
              "api_key": str(p.get("api_key", "")).strip()} for p in printers if str(p.get("name", "")).strip()]
    _write_json(Path(folder or data_dir()) / PRINTERS_FILE, clean)
    return clean


def backup_dir(folder=None):
    return Path(folder or data_dir()) / BACKUP_FOLDER


def write_backup(entries, label, folder=None):
    """entries: [{scope, profile, mode, slot, key, old, file}] -> backup id."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bid = stamp
    d = backup_dir(folder)
    n = 1
    while (d / (bid + ".json")).exists():
        n += 1
        bid = "%s-%d" % (stamp, n)
    _write_json(d / (bid + ".json"), {"id": bid, "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                                      "label": label, "entries": entries})
    return bid


def list_backups(folder=None):
    d = backup_dir(folder)
    out = []
    if d.is_dir():
        for p in sorted(d.glob("*.json"), reverse=True):
            b = _read_json(p, None)
            if isinstance(b, dict):
                out.append({"id": b.get("id", p.stem), "time": b.get("time", ""), "label": b.get("label", ""),
                            "count": len(b.get("entries", []))})
    return out[:50]


def read_backup(bid, folder=None):
    if not re.fullmatch(r"[0-9-]+", str(bid)):
        raise ValueError("Unknown backup.")
    return _read_json(backup_dir(folder) / (str(bid) + ".json"), None)


# ----------------------------------------------------------------------------
# Profile JSON files (for profiles that aren't the active ones)
# ----------------------------------------------------------------------------

def json_value(key, raw, existing=None):
    """How to store a raw value in a user preset .json file.

    Keep the shape the file already uses for this key: Orca versions differ
    (bridge_speed is ["600"] in a profile saved by Orca 2.3, "50" in Orca 2.5.3's
    own profiles). Only a key the file doesn't have yet falls back to VECTOR_KEYS.
    """
    items = [str(x) for x in (raw if isinstance(raw, list) else [raw])]
    if isinstance(existing, list):
        return items
    if isinstance(existing, str):
        return to_serialized(key, raw) if isinstance(raw, list) else str(raw)
    if key in VECTOR_KEYS:
        return items
    return str(raw)


def edit_preset_file(path, values, folder=None):
    """Write {key: raw} into a user preset JSON file. Keeps a copy of the file first."""
    path = Path(path)
    data = _read_json(path, None)
    if not isinstance(data, dict):
        raise ValueError("Couldn't read %s." % path.name)
    copy_dir = backup_dir(folder) / "files"
    copy_dir.mkdir(parents=True, exist_ok=True)
    keep = copy_dir / ("%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), path.name))
    shutil.copy2(path, keep)
    for key, raw in values.items():
        data[key] = json_value(key, raw, data.get(key))
    tmp = path.with_name(path.name + ".jks-new")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=4)
    os.replace(tmp, path)
    return str(keep)


# ----------------------------------------------------------------------------
# OrcaSlicer presets
# ----------------------------------------------------------------------------

def _host():
    return getattr(orca, "host", None) if orca else None


def _bundle():
    return _host().preset_bundle()


def _collection(scope):
    b = _bundle()
    return {"filament": b.filaments, "process": b.prints, "printer": b.printers}[scope]


def _val(obj, name, default=None):
    """obj.name, calling it if it's a method.

    Orca 2.5.3's API has PresetCollection.preset_names(), .size() and
    .edited_preset() as METHODS (0.1.0 read them as attributes, so the saved
    profile list was always empty and unsaved edits were never seen).
    """
    try:
        v = getattr(obj, name)
    except Exception:
        return default
    if callable(v):
        try:
            return v()
        except Exception:
            return default
    return v


def _preset_names(coll):
    names = _val(coll, "preset_names")
    if names is not None:
        try:
            return [str(n) for n in names]
        except Exception:
            pass
    try:
        return [coll.preset(i).name for i in range(int(_val(coll, "size", 0) or 0))]
    except Exception:
        return []


def _edited(coll):
    ed = _val(coll, "get_edited_preset")
    return ed if ed is not None else _val(coll, "edited_preset")


def _is_user(p):
    try:
        return bool(p.is_user())
    except Exception:
        return not bool(getattr(p, "is_system", False))


def live_edit_available():
    ed = getattr(getattr(_host(), "preset", None), "process", None)
    return ed is not None and (hasattr(ed, "begin_update") or hasattr(ed, "update"))


def orca_targets():
    """The profiles the page can pick: active ones (live edit) and saved user ones (file edit)."""
    try:
        b = _bundle()
    except Exception:
        raise RuntimeError("This OrcaSlicer doesn't let plugins read profiles. Update OrcaSlicer and try again.")
    live = live_edit_available()
    out = {"live": live, "filament": [], "process": [], "printer": []}
    try:
        slots = list(b.current_filament_preset_names())
    except Exception:
        slots = []
    for i, name in enumerate(slots):
        p = b.filaments.find_preset(name)
        ftype = ""
        try:
            ftype = first(to_raw("filament_type", as_serialized("filament_type", p.config_value("filament_type")))) or ""
        except Exception:
            pass
        out["filament"].append({"value": "slot:%d:%s" % (i + 1, name), "label": "Slot %d: %s" % (i + 1, name),
                                "name": name, "mode": "live", "slot": i + 1, "type": ftype, "ok": live})
    for scope, cur in (("process", b.current_process_preset()), ("printer", b.current_printer_preset())):
        out[scope].append({"value": "live:" + cur.name, "label": "Selected: " + cur.name, "name": cur.name,
                           "mode": "live", "ok": live})
    # With live editing the selected profiles are changed live; without it they're edited on disk too.
    active = {o["name"] for s in ("filament", "process", "printer") for o in out[s]} if live else set()
    for scope in ("filament", "process", "printer"):
        coll = _collection(scope)
        for name in _preset_names(coll):
            p = coll.find_preset(name)
            if p is None or not _is_user(p) or name in active or not getattr(p, "file", ""):
                continue
            item = {"value": "file:" + name, "label": name + " (saved file)", "name": name, "mode": "file", "ok": True}
            if scope == "filament":
                try:
                    item["type"] = first(to_raw("filament_type", as_serialized("filament_type", p.config_value("filament_type")))) or ""
                except Exception:
                    item["type"] = ""
            out[scope].append(item)
    return out


def parse_target(value):
    value = str(value or "")
    if value.startswith("slot:"):
        _, slot, name = value.split(":", 2)
        return {"mode": "live", "slot": int(slot), "name": name}
    if value.startswith("live:"):
        return {"mode": "live", "slot": 0, "name": value[5:]}
    if value.startswith("file:"):
        return {"mode": "file", "slot": 0, "name": value[5:]}
    return None


def preset_getter(scope, name):
    coll = _collection(scope)

    def get(key):
        p = coll.find_preset(name)
        if p is None:
            return None
        # The edited (unsaved) copy is what Orca slices with; read it when this preset is the edited one.
        ed = _edited(coll)
        try:
            if ed is not None and ed.name == name:
                p = ed
        except Exception:
            pass
        return as_serialized(key, p.config_value(key))
    return get


# Orca checks each setting as it is committed, in the order it was staged (seen 2026-12-18:
# adaptive PA switched on before its table failed "flow must be greater than PA" against the
# empty 0,0,0 table). So whatever order the changes come in (preview, Put these back, Re-apply
# from History), switches going OFF go first, then the tables, then everything else, and
# switches going ON go last.
SWITCH_KEYS = ("adaptive_pressure_advance", "enable_pressure_advance", "small_area_infill_flow_compensation")
MODEL_KEYS = ("adaptive_pressure_advance_model", "small_area_infill_flow_compensation_model")


def _switch_on(value):
    parts = [p.strip().strip('"').lower() for p in str(value).split(",")]
    return any(p not in ("", "0", "false") for p in parts)


def ordered_items(values):
    def rank(kv):
        k, v = kv
        if k in SWITCH_KEYS:
            return 3 if _switch_on(v) else 0
        if k in MODEL_KEYS:
            return 1
        return 2
    return sorted(values.items(), key=rank)   # sorted() is stable: same-rank keys keep their order


def _empty_apa_model(serialized):
    """True for Orca's default adaptive PA table (every number 0), which fails validation."""
    if serialized is None:
        return True
    nums = re.findall(r"-?\d+(?:\.\d+)?", str(serialized))
    return not nums or all(abs(float(n)) < 1e-12 for n in nums)


def check_dependencies(chosen, all_changes, getter=None):
    """Stop Apply before Orca shows "Adaptive Pressure Advance model validation failed".

    Turning adaptive PA on is only safe if the table is being set too, or the profile
    already has a real table. Returns an error message, or "" when it's fine.
    """
    keys = {c["key"]: c for c in chosen}
    adaptive = keys.get("adaptive_pressure_advance")
    if not adaptive or not _switch_on(adaptive["new"]) or "adaptive_pressure_advance_model" in keys:
        return ""
    current = None
    for c in all_changes:
        if c["key"] == "adaptive_pressure_advance_model":
            current = c.get("old")
            break
    else:
        if getter:
            try:
                current = getter("adaptive_pressure_advance_model")
            except Exception:
                current = None
        else:
            return ""
    if _empty_apa_model(current):
        return ("Adaptive pressure advance needs its table. Tick 'Adaptive PA model' too, "
                "or untick 'Adaptive pressure advance'.")
    return ""


def apply_live(scope, slot, values):
    """Set {key: serialized} on the active preset.

    Call this straight from on_message, which Orca runs on its own plugin
    worker. Orca's API says begin_update() belongs on "the background Script
    worker, never the UI thread"; 0.1.0 called it from a thread the plugin
    started itself, which the API doesn't cover. Dynamic Flow Temp's "Switch
    on" button edits the process preset from on_message the same way and
    worked in a real test (2026-12-02).
    """
    ed = getattr(_host().preset, scope)
    items = ordered_items(values)
    if hasattr(ed, "begin_update"):
        tx = ed.begin_update(slot) if scope == "filament" else ed.begin_update()
        for k, v in items:
            tx.set(k, v)
        result = tx.commit()
        applied = getattr(result, "keys", None)
        if applied is not None:
            missing = [k for k in values if k not in list(applied)]
            if missing:
                raise RuntimeError("OrcaSlicer didn't take: %s." % ", ".join(missing))
        return
    for k, v in items:
        if scope == "filament":
            ed.update(slot, k, v)
        else:
            ed.update(k, v)


def apply_changes(selected, targets, label, folder=None):
    """selected: change dicts; targets: {scope: parsed target}. Backs up, then writes.

    Returns {"backup": id, "live": n, "file": n, "files": [...]}.
    """
    by_scope = {}
    for ch in selected:
        by_scope.setdefault(ch["scope"], []).append(ch)
    entries = []
    for scope, chs in by_scope.items():
        t = targets[scope]
        p = _collection(scope).find_preset(t["name"])
        file = getattr(p, "file", "") if p is not None else ""
        get = preset_getter(scope, t["name"])
        for ch in chs:
            entries.append({"scope": scope, "profile": t["name"], "mode": t["mode"], "slot": t.get("slot", 0),
                            "key": ch["key"], "old": get(ch["key"]), "new": ch["new"], "file": file})
    bid = write_backup(entries, label, folder)
    done = {"backup": bid, "live": 0, "file": 0, "files": []}
    for scope, chs in by_scope.items():
        t = targets[scope]
        if t["mode"] == "live":
            apply_live(scope, t.get("slot", 0), {ch["key"]: ch["new"] for ch in chs})
            done["live"] += len(chs)
        else:
            p = _collection(scope).find_preset(t["name"])
            if p is None or not getattr(p, "file", ""):
                raise RuntimeError("%s has no saved file to edit." % t["name"])
            edit_preset_file(p.file, {ch["key"]: ch["new_raw"] for ch in chs}, folder)
            done["file"] += len(chs)
            done["files"].append(t["name"])
    return done


def restore_backup(bid, folder=None):
    """Put back the old values of one backup (live presets must still be the active ones)."""
    b = read_backup(bid, folder)
    if not b:
        raise ValueError("Backup not found.")
    live, files = {}, {}
    # Reverse order, so switches go off before what they depend on goes back.
    for e in reversed(b.get("entries", [])):
        if e.get("old") is None:
            continue
        if e.get("mode") == "file":
            files.setdefault(e["file"], {})[e["key"]] = to_raw(e["key"], e["old"])
        else:
            live.setdefault((e["scope"], e.get("slot", 0), e["profile"]), {})[e["key"]] = e["old"]
    skipped, restored = [], []
    b_ = _bundle()
    for (scope, slot, name), values in live.items():
        if scope == "filament":
            names = list(b_.current_filament_preset_names())
            if slot < 1 or slot > len(names) or names[slot - 1] != name:
                skipped.append(name)
                continue
        else:
            cur = (b_.current_process_preset() if scope == "process" else b_.current_printer_preset()).name
            if cur != name:
                skipped.append(name)
                continue
        # Orca checks the adaptive PA table the moment it's set and pops up "validation failed"
        # for its own empty 0,0,0 default, even with adaptive PA off. The old state had adaptive
        # PA off (an empty table can't work with it on), so the JKS table can stay: it does nothing.
        if "adaptive_pressure_advance_model" in values and _empty_apa_model(values["adaptive_pressure_advance_model"]):
            del values["adaptive_pressure_advance_model"]
        if values:
            apply_live(scope, slot, values)
        restored.append((scope, slot, name))
    for path, values in files.items():
        edit_preset_file(path, values, folder)
    return {"skipped": skipped, "live": restored}


# ----------------------------------------------------------------------------
# Saving the profile automatically (OrcaSlicer's plugin tools, newer Orca only)
# ----------------------------------------------------------------------------
# Current OrcaSlicer master (2.6 and later) gives plugins orca.host.tools.call(name, args),
# with tools such as "preset_save" and "view_set". Orca 2.5.3 doesn't have them, and their
# argument names aren't in Orca's published docs yet (checked 2026-12-22), so everything here
# checks first, never assumes, and falls back to "save it in Orca yourself" with a note.

def host_tools():
    h = _host()
    t = getattr(h, "tools", None) if h is not None else None
    return t if t is not None and callable(getattr(t, "call", None)) else None


def tool_names(tools):
    """The tool names Orca lists, or None if this Orca has no way to list them."""
    for attr in ("list", "names", "available", "list_tools"):
        fn = getattr(tools, attr, None)
        if not callable(fn):
            continue
        try:
            listed = fn()
        except Exception:
            continue
        names = set()
        if isinstance(listed, dict):
            listed = list(listed)
        for x in listed or []:
            if isinstance(x, str):
                names.add(x)
            elif isinstance(x, dict):
                names.add(str(x.get("name", "")))
            else:
                names.add(str(getattr(x, "name", x)))
        return names
    return None


def autosave_support():
    """{"ok": bool, "why": text, "view_set": bool} for the page and for Apply."""
    t = host_tools()
    if t is None:
        return {"ok": False, "view_set": False,
                "why": "This OrcaSlicer can't save profiles from a plugin (that comes with OrcaSlicer 2.6). "
                       "Save them in Orca yourself after Apply."}
    names = tool_names(t)
    if names is not None and "preset_save" not in names:
        return {"ok": False, "view_set": "view_set" in names,
                "why": "This OrcaSlicer's plugin tools have no preset_save. Save the profile in Orca yourself after Apply."}
    return {"ok": True, "view_set": names is None or "view_set" in names,
            "why": "Profiles are saved automatically after Apply." if names is not None else
                   "Profiles are saved automatically after Apply (this Orca doesn't list its tools, so the first "
                   "save is the test)."}


def _preset_save_args(scope, slot, name):
    # Not yet confirmed against a real Orca 2.6 / master build: if Orca refuses these, its
    # error is shown on the page and the profile stays unsaved (nothing is lost).
    args = {"type": scope, "name": name}
    if scope == "filament" and slot:
        args["slot"] = int(slot)
    return args


def autosave_live(saves):
    """saves: [(scope, slot, name)] of live profiles just changed.

    Returns {"saved": [names], "manual": [names], "notes": [text]}. Never raises: a failed save
    only means the user saves by hand, the same as before 0.2.0.
    """
    out = {"saved": [], "manual": [], "notes": []}
    if not saves:
        return out
    sup = autosave_support()
    if not sup["ok"]:
        out["manual"] = [n for _, _, n in saves]
        out["notes"].append(sup["why"])
        return out
    t = host_tools()
    for scope, slot, name in saves:
        p = None
        try:
            p = _collection(scope).find_preset(name)
        except Exception:
            pass
        if p is not None and not _is_user(p):
            out["manual"].append(name)
            out["notes"].append("%s is a system profile: save it in Orca as your own profile." % name)
            continue
        try:
            result = t.call("preset_save", _preset_save_args(scope, slot, name))
            if isinstance(result, dict) and (result.get("ok") is False or result.get("error")):
                raise RuntimeError(result.get("error") or "Orca said no")
            if result is False:
                raise RuntimeError("Orca said no")
            out["saved"].append(name)
        except Exception as e:  # noqa: BLE001
            out["manual"].append(name)
            out["notes"].append("Couldn't save %s automatically (%s). Save it in Orca yourself."
                                % (name, str(e) or e.__class__.__name__))
    return out


# ----------------------------------------------------------------------------
# "What's wrong?" picker and the calibration session
# ----------------------------------------------------------------------------
# The plugin only recommends JKS tests and names the JKS menu button / macro. It never starts
# a test or any motion: the user runs it on the printer (JKS_CALIBRATE in Mainsail/Fluidd).

# In the order the JKS calibration menu runs them (cal_wizard.cfg, then 16/17 More tests).
CAL_STEPS = [
    {"key": "temp", "title": "Temperature tower", "menu": "JKS_CALIBRATE > 10. Temperature tower",
     "macro": "_JKS_CAL_TEMP", "results": ["temp"],
     "fixes": "Finds the temperature this filament prints best at: less stringing, stronger layers, better surface."},
    {"key": "max_flow", "title": "Max flow", "menu": "JKS_CALIBRATE > 11. Max flow",
     "macro": "_JKS_CAL_MAX_FLOW", "results": ["max_flow"],
     "fixes": "Finds how fast the hot end can melt this filament, so fast prints don't run out of plastic."},
    {"key": "pa", "title": "Pressure advance", "menu": "JKS_CALIBRATE > 12. Pressure advance",
     "macro": "_JKS_CAL_PA", "results": ["pa"],
     "fixes": "Stops corners bulging and line ends blobbing when the print head speeds up and slows down."},
    {"key": "flow", "title": "Flow", "menu": "JKS_CALIBRATE > 13. Flow",
     "macro": "_JKS_CAL_FLOW", "results": ["flow"],
     "fixes": "Gets the amount of plastic right: no gaps between lines, no rough over-stuffed top surface."},
    {"key": "retract", "title": "Retraction", "menu": "JKS_CALIBRATE > 14. Retraction",
     "macro": "_JKS_CAL_RETRACT", "results": ["retract"],
     "fixes": "Pulls the filament back between moves so it doesn't leave strings and hairs."},
    {"key": "retract_speed", "title": "Retraction speed", "menu": "JKS_CALIBRATE > 16. More material tests > Retraction speed",
     "macro": "_JKS_CAL_RETRACT_SPEED", "results": ["retract_speed"],
     "fixes": "Fine-tunes how fast the filament pulls back; too slow strings, too fast grinds."},
    {"key": "apa", "title": "Adaptive pressure advance", "menu": "JKS_CALIBRATE > 16. More material tests > Adaptive pressure advance",
     "macro": "_JKS_CAL_APA", "results": ["apa"],
     "fixes": "PA that changes with speed and acceleration, so corners stay sharp on fast and slow parts alike."},
    {"key": "scv", "title": "Corner speed", "menu": "JKS_CALIBRATE > 17. More printer checks > Corner speed",
     "macro": "_JKS_CAL_SCV", "results": [], "global": "jks_scv",
     "fixes": "How fast the printer takes corners: lower stops bulging and ringing at corners."},
    {"key": "min_layer", "title": "Minimum layer time", "menu": "JKS_CALIBRATE > 16. More material tests > Minimum layer time",
     "macro": "_JKS_CAL_MIN_LAYER", "results": ["min_layer_time"],
     "fixes": "Gives small layers time to cool, so tops of small parts don't sag or melt."},
    {"key": "overhang", "title": "Overhangs and fan", "menu": "JKS_CALIBRATE > 16. More material tests > Overhangs and fan",
     "macro": "_JKS_CAL_OVERHANG", "results": ["overhang_fan"],
     "fixes": "Sets the fan for overhangs and bridges, so they don't droop or curl up."},
    {"key": "diameter", "title": "Filament diameter", "menu": "JKS_CALIBRATE > 16. More material tests > Filament diameter",
     "macro": "_JKS_CAL_DIAMETER", "results": ["diameter"],
     "fixes": "Uses the real filament thickness, so every amount Orca works out starts from the right number."},
    {"key": "dims", "title": "Size, holes and X-Y compensation", "menu": "JKS_CALIBRATE > 16. More material tests > Size, holes and X-Y compensation",
     "macro": "_JKS_CAL_DIMS", "results": ["shrink", "hole_comp", "contour_comp", "elephant_foot"],
     "fixes": "Makes parts come out the size you drew: shrinkage, holes, outer size and the squashed first layer."},
]
STEP_BY_KEY = {s["key"]: s for s in CAL_STEPS}

SYMPTOMS = [
    {"key": "stringing", "label": "Stringing or hairs between parts", "steps": ["temp", "retract", "retract_speed"]},
    {"key": "extrusion", "label": "Poor extrusion (gaps, thin or weak walls, rough tops)", "steps": ["temp", "max_flow", "flow"]},
    {"key": "corners", "label": "Corners bulging or blobs at line ends", "steps": ["pa", "apa", "scv"]},
    {"key": "fast", "label": "Fast prints failing (under-extrusion when going fast)", "steps": ["max_flow", "apa"]},
    {"key": "layers", "label": "Layer problems (weak layers, drooping small tops, curling)", "steps": ["temp", "min_layer", "overhang"]},
    {"key": "size", "label": "Parts the wrong size (holes too small, parts too big)", "steps": ["flow", "diameter", "dims"]},
]
SYMPTOM_BY_KEY = {s["key"]: s for s in SYMPTOMS}


def step_done(step, jks, material):
    """Done if JKS has a result for it on this material (or the JKS wizard ticked it off)."""
    if not jks:
        return False
    res = (jks.get("materials") or {}).get(mat_key(material), {})
    if any(k in res for k in step["results"]):
        return True
    if step.get("global") and _num((jks.get("globals") or {}).get(step["global"])):
        return True
    # jks_cal_done holds machine steps and the main material steps for the material loaded
    # when they ran, so only trust it for steps with no per-material result.
    return not step["results"] and step["key"] in (jks.get("done") or [])


def recommend(symptoms, jks=None, material=""):
    """Ticked symptoms -> the JKS tests to run, in JKS's own order, each listed once."""
    wanted, why = [], {}
    for s in symptoms or []:
        sym = SYMPTOM_BY_KEY.get(s)
        if not sym:
            continue
        for k in sym["steps"]:
            why.setdefault(k, []).append(sym["label"].split(" (")[0])
            if k not in wanted:
                wanted.append(k)
    out = []
    for step in CAL_STEPS:
        if step["key"] in wanted:
            out.append({"key": step["key"], "title": step["title"], "menu": step["menu"], "macro": step["macro"],
                        "fixes": step["fixes"], "for": why[step["key"]],
                        "done": step_done(step, jks, material)})
    return out


def pa_recheck(seen_entry):
    """Text suggesting a PA re-check, or "" (flow moved PA_RECHECK_FLOW or more since PA was measured)."""
    if not seen_entry:
        return ""
    flow, at = _num(seen_entry.get("flow")), _num(seen_entry.get("flow_at_pa"))
    if seen_entry.get("pa") is None or flow is None or at is None:
        return ""
    if abs(flow - at) >= PA_RECHECK_FLOW - 1e-9:
        return ("Flow changed from %d%% to %d%% since pressure advance was measured. PA depends on flow, "
                "so run Pressure advance again (JKS_CALIBRATE > 12. Pressure advance)."
                % (round(at * 100), round(flow * 100)))
    return ""


def track_seen(seen, printer_name, material, res, now=None):
    """Remember PA and flow per printer and material, and the flow at the time PA was measured.

    JKS doesn't save when a result was taken, so the plugin notices changes between reads:
    - first time this printer/material is seen: today's flow is taken as PA's flow (no warning);
    - PA changed: it was just re-measured, at today's flow;
    - PA was there before any flow result: JKS printed that PA test at 100% flow.
    Returns (seen, entry).
    """
    seen = dict(seen or {})
    key = "%s|%s" % (printer_name or "printer", mat_key(material))
    pa, flow = _num(res.get("pa")), _num(res.get("flow"))
    old = seen.get(key)
    if old is None:
        entry = {"pa": pa, "flow": flow, "flow_at_pa": (flow if flow is not None else 1.0) if pa is not None else None}
    else:
        entry = dict(old)
        if pa is not None and (old.get("pa") is None or abs(pa - _num(old["pa"])) > 1e-9):
            entry["flow_at_pa"] = flow if flow is not None else 1.0
        elif pa is not None and entry.get("flow_at_pa") is None:
            entry["flow_at_pa"] = 1.0
        entry["pa"], entry["flow"] = pa, flow
    entry["time"] = now or time.strftime("%Y-%m-%d %H:%M:%S")
    seen[key] = entry
    return seen, entry


def load_seen(folder=None):
    d = _read_json(Path(folder or data_dir()) / SEEN_FILE, {})
    return d if isinstance(d, dict) else {}


def save_seen(seen, folder=None):
    _write_json(Path(folder or data_dir()) / SEEN_FILE, seen)


def load_session(folder=None):
    s = _read_json(Path(folder or data_dir()) / SESSION_FILE, None)
    return s if isinstance(s, dict) and isinstance(s.get("steps"), list) else None


def save_session(session, folder=None):
    path = Path(folder or data_dir()) / SESSION_FILE
    if session is None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return None
    _write_json(path, session)
    return session


def _step_values(step, jks, material):
    """The JKS values behind one step, for spotting a re-run (JSON-safe)."""
    res = ((jks or {}).get("materials") or {}).get(mat_key(material), {})
    vals = {k: res.get(k) for k in step["results"] if k in res}
    if step.get("global"):
        g = ((jks or {}).get("globals") or {}).get(step["global"])
        if g is not None:
            vals["g:" + step["global"]] = g
    if not step["results"]:
        vals["ticked"] = step["key"] in ((jks or {}).get("done") or [])
    return vals


def new_session(steps, material, printer_name, symptoms=None, jks=None):
    """Start tracking a list of tests. The JKS values at the start are kept, so a step only
    counts as done when JKS saves a NEW result for it (an old result doesn't count)."""
    keys = [s["key"] for s in CAL_STEPS if s["key"] in (steps or [])]
    if not keys:
        raise ValueError("Pick at least one test for the session.")
    return {"material": mat_key(material), "printer": printer_name or "", "steps": keys, "manual": [],
            "symptoms": list(symptoms or []), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "baseline": {k: _step_values(STEP_BY_KEY[k], jks, material) for k in keys} if jks else None}


def _rerun(step, jks, session):
    if not jks:
        return False
    now = _step_values(step, jks, session["material"])
    base = session.get("baseline")
    if base is None:                 # session started before any read: any result counts
        return step_done(step, jks, session["material"])
    before = base.get(step["key"], {})
    if not step["results"] and not step.get("global"):
        return bool(now.get("ticked")) and not before.get("ticked")
    changed = [k for k, v in now.items() if k != "ticked" and json.dumps(v, sort_keys=True) != json.dumps(before.get(k), sort_keys=True)]
    return bool(changed)


def session_view(session, jks=None, seen_entry=None):
    """What the progress card shows: each step done / next / to do, and the PA re-check."""
    if not session:
        return None
    steps, nxt = [], None
    for k in session["steps"]:
        step = STEP_BY_KEY.get(k)
        if not step:
            continue
        auto = _rerun(step, jks, session)
        done = auto or k in session.get("manual", [])
        state = "done" if done else ("next" if nxt is None else "todo")
        if not done and nxt is None:
            nxt = k
        steps.append({"key": k, "title": step["title"], "menu": step["menu"], "macro": step["macro"],
                      "fixes": step["fixes"], "state": state, "auto": auto})
    return {"material": session["material"], "printer": session.get("printer", ""), "started": session.get("started", ""),
            "steps": steps, "done": sum(1 for s in steps if s["state"] == "done"), "total": len(steps),
            "recheck": pa_recheck(seen_entry), "have_results": bool(jks)}


# ----------------------------------------------------------------------------
# History of applied results (per filament profile)
# ----------------------------------------------------------------------------

def load_history(folder=None):
    d = _read_json(Path(folder or data_dir()) / HISTORY_FILE, {})
    return d if isinstance(d, dict) else {}


def add_history(profile, entry, folder=None):
    """Newest first, at most HISTORY_KEEP per filament profile. Returns the entry with its id."""
    hist = load_history(folder)
    items = [e for e in hist.get(profile, []) if isinstance(e, dict)]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    ids = {e.get("id") for e in items}
    eid, n = stamp, 1
    while eid in ids:
        n += 1
        eid = "%s-%d" % (stamp, n)
    entry = dict(entry, id=eid, time=time.strftime("%Y-%m-%d %H:%M:%S"))
    hist[profile] = ([entry] + items)[:HISTORY_KEEP]
    _write_json(Path(folder or data_dir()) / HISTORY_FILE, hist)
    return entry


def list_history(profile, folder=None):
    out = []
    for e in load_history(folder).get(profile, []):
        if isinstance(e, dict):
            out.append({"id": e.get("id", ""), "time": e.get("time", ""), "label": e.get("label", ""),
                        "count": len(e.get("changes", [])),
                        "summary": ", ".join("%s %s" % (c.get("label", c.get("key")), fmt_value(c.get("new", "")))
                                             for c in e.get("changes", [])[:4])
                                   + (" ..." if len(e.get("changes", [])) > 4 else "")})
    return out


def find_history(profile, eid, folder=None):
    for e in load_history(folder).get(profile, []):
        if isinstance(e, dict) and e.get("id") == eid:
            return e
    raise ValueError("That history entry is gone.")


def resolve_target(scope, name):
    """Where a profile can be changed right now: live if selected, its file if saved, else None."""
    b = _bundle()
    if scope == "filament":
        try:
            slots = list(b.current_filament_preset_names())
        except Exception:
            slots = []
        if name in slots and live_edit_available():
            return {"mode": "live", "slot": slots.index(name) + 1, "name": name}
    else:
        cur = b.current_process_preset() if scope == "process" else b.current_printer_preset()
        if cur is not None and cur.name == name and live_edit_available():
            return {"mode": "live", "slot": 0, "name": name}
    p = _collection(scope).find_preset(name)
    if p is not None and _is_user(p) and getattr(p, "file", ""):
        return {"mode": "file", "slot": 0, "name": name}
    return None


def history_changes(entry):
    """A history entry -> (change dicts ready for apply_changes, targets, skipped profile names)."""
    targets, skipped, changes = {}, [], []
    for scope, name in (entry.get("profiles") or {}).items():
        t = resolve_target(scope, name)
        if t:
            targets[scope] = t
        else:
            skipped.append(name)
    for c in entry.get("changes", []):
        if c.get("scope") in targets and c.get("new") is not None:
            changes.append({"id": "%s:%s" % (c["scope"], c["key"]), "scope": c["scope"], "key": c["key"],
                            "label": c.get("label", c["key"]), "new": c["new"], "new_raw": to_raw(c["key"], c["new"])})
    return changes, targets, skipped


def load_settings(folder=None):
    s = _read_json(Path(folder or data_dir()) / SETTINGS_FILE, {})
    s = s if isinstance(s, dict) else {}
    return {"autosave": bool(s.get("autosave", True))}


def save_settings(settings, folder=None):
    clean = {"autosave": bool((settings or {}).get("autosave", True))}
    _write_json(Path(folder or data_dir()) / SETTINGS_FILE, clean)
    return clean


# ----------------------------------------------------------------------------
# The tab
# ----------------------------------------------------------------------------

TAB_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 1024 1024"><rect width="1024" height="1024" rx="224" fill="#1a1d21"/><defs><linearGradient id="js" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ff4fb3"/><stop offset="1" stop-color="#39ff88"/></linearGradient></defs><path d="M300 360h300a110 110 0 0 1 0 220H420" fill="none" stroke="url(#js)" stroke-width="76" stroke-linecap="round"/><path d="M500 480l-100 100 100 100" fill="none" stroke="url(#js)" stroke-width="76" stroke-linecap="round" stroke-linejoin="round"/><circle cx="300" cy="360" r="56" fill="#f1f5f9"/><rect x="560" y="640" width="180" height="120" rx="28" fill="#f1f5f9"/></svg>"""

TAB_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>JKS Orca Sync</title>
<style>
body{margin:0;background:var(--rl-bg);color:var(--rl-fg);font:13px var(--rl-font)}
main{max-width:1100px;margin:0 auto;padding:16px}
h1{font-size:18px;margin:0 0 4px}.ver{font-size:12px;font-weight:500;color:var(--rl-muted)}h2{font-size:14px;margin:0 0 8px}
.card{background:var(--rl-card);border:1px solid var(--rl-border);border-radius:10px;padding:12px;margin:10px 0}
.muted{color:var(--rl-muted)}.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:6px 0}
input,select{background:var(--rl-field);color:var(--rl-fg);border:1px solid var(--rl-border);border-radius:6px;padding:5px 7px;font:inherit}
button{background:var(--rl-field);color:var(--rl-fg);border:1px solid var(--rl-border);border-radius:6px;padding:6px 12px;font:inherit;cursor:pointer}
button.primary{background:var(--rl-accent);color:var(--rl-on-accent);border-color:var(--rl-accent);font-weight:600}
button:disabled{opacity:.5;cursor:default}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:5px 6px;border-bottom:1px solid var(--rl-border);vertical-align:top}
th{color:var(--rl-muted);font-weight:500}#history .why{word-break:break-all;max-height:4.5em;overflow:hidden}#history td:last-child{white-space:nowrap}td.v{font-family:ui-monospace,Consolas,monospace;white-space:pre-wrap;word-break:break-all;max-width:220px}
.old{color:var(--rl-muted)}.new{color:var(--rl-accent)}.why{color:var(--rl-muted);font-size:12px}
.msg{padding:8px 10px;border-radius:6px;margin:8px 0}.msg.ok{border:1px solid var(--rl-ok)}.msg.err{border:1px solid var(--rl-danger)}.msg.warn{border:1px solid var(--rl-warn)}
.tag{font-size:11px;border:1px solid var(--rl-border);border-radius:10px;padding:1px 7px;color:var(--rl-muted)}
ul{margin:4px 0 0 18px;padding:0}
.bar{height:8px;border-radius:6px;background:var(--rl-well);border:1px solid var(--rl-border);overflow:hidden;margin:4px 0 8px}
.bar div{height:100%;width:0;background:var(--rl-accent)}
.st{font-size:11px;border-radius:10px;padding:1px 8px;border:1px solid var(--rl-border);white-space:nowrap}
.st.done{border-color:var(--rl-ok);color:var(--rl-ok)}.st.next{border-color:var(--rl-accent);color:var(--rl-accent)}.st.todo{color:var(--rl-muted)}
code{font-family:ui-monospace,Consolas,monospace;font-size:12px}
label.sym{display:block;margin:3px 0}
/* ==== 3D RoyaL Lab theme: start (copied from _shared/theme.css by apply_theme.py; edit it there) ==== */
/* Follows OrcaSlicer's light / dark theme and Windows contrast themes.
   Orca injects --orca-bg/fg/muted/border/accent/accent-fg/font and sets
   <html data-orca-theme="dark|light">, and updates both live when the theme changes.
   Plugins use only the --rl-* names below, never fixed colours. */
:root{
  color-scheme:dark;
  --rl-bg:var(--orca-bg,#16181c);
  --rl-fg:var(--orca-fg,#eef1f4);
  --rl-muted:var(--orca-muted,#98a1ad);
  --rl-font:var(--orca-font,system-ui,-apple-system,"Segoe UI",sans-serif);
  /* surfaces (dark fallbacks; mixed from Orca's colours below when supported) */
  --rl-canvas:#16181c; --rl-panel:#1c2025; --rl-card:#23282f; --rl-card2:#2b3139; --rl-hover:#2f353e;
  --rl-field:#16181c; --rl-well:#111418; --rl-faint:#3b434d;
  --rl-border:#343942; --rl-border-strong:#4a525e; --rl-scroll:#3a414c;
  /* brand + status */
  --rl-accent:#19b3a3; --rl-accent-2:#64d8cb; --rl-accent-text:#4fd1c1;
  --rl-accent-soft:rgba(25,179,163,.18); --rl-accent-glow:rgba(25,179,163,.22);
  --rl-on-accent:#04110a;
  --rl-grad:linear-gradient(135deg,#19b3a3,#64d8cb);
  --rl-grad-text:linear-gradient(90deg,#19b3a3,#64d8cb);
  --rl-halo:rgba(25,179,163,.13);
  --rl-sheen:rgba(255,255,255,.035);
  --rl-danger:#ff7b72; --rl-warn:#f0b429; --rl-ok:#37c871; --rl-info:#8ec5ff;
  --rl-shadow:rgba(0,0,0,.35); --rl-overlay:rgba(0,0,0,.55);
}
@supports (color:color-mix(in srgb,red,blue)){
  :root{
    --rl-canvas:var(--rl-bg);
    --rl-field:var(--rl-bg);
    --rl-panel:color-mix(in srgb,var(--rl-bg) 95%,var(--rl-fg));
    --rl-card:color-mix(in srgb,var(--rl-bg) 91%,var(--rl-fg));
    --rl-card2:color-mix(in srgb,var(--rl-bg) 87%,var(--rl-fg));
    --rl-hover:color-mix(in srgb,var(--rl-bg) 84%,var(--rl-fg));
    --rl-well:color-mix(in srgb,var(--rl-bg) 72%,#000);
    --rl-faint:color-mix(in srgb,var(--rl-bg) 78%,var(--rl-fg));
    --rl-border:color-mix(in srgb,var(--rl-bg) 80%,var(--rl-fg));
    --rl-border-strong:color-mix(in srgb,var(--rl-bg) 66%,var(--rl-fg));
    --rl-scroll:color-mix(in srgb,var(--rl-bg) 76%,var(--rl-fg));
  }
}
:root[data-orca-theme="light"]{
  color-scheme:light;
  --rl-bg:var(--orca-bg,#ffffff);
  --rl-fg:var(--orca-fg,#262e30);
  --rl-muted:var(--orca-muted,#5f6b76);
  --rl-canvas:#f3f4f6; --rl-panel:#ffffff; --rl-card:#ffffff; --rl-card2:#f6f7f9; --rl-hover:#eef0f3;
  --rl-field:#ffffff; --rl-well:#eef0f3; --rl-faint:#b9c0c8;
  --rl-border:#d5d9de; --rl-border-strong:#aab2bc; --rl-scroll:#c3c9d0;
  --rl-accent:#00796b; --rl-accent-2:#00a392; --rl-accent-text:#00695c;
  --rl-accent-soft:rgba(0,137,123,.12); --rl-accent-glow:rgba(0,137,123,.20);
  --rl-on-accent:#ffffff;
  --rl-grad:linear-gradient(135deg,#00695c,#00796b);
  --rl-grad-text:linear-gradient(90deg,#00796b,#00a392);
  --rl-halo:rgba(0,137,123,.08);
  --rl-sheen:rgba(255,255,255,0);
  --rl-danger:#b42318; --rl-warn:#a15c00; --rl-ok:#137333; --rl-info:#2563aa;
  --rl-shadow:rgba(16,24,40,.10); --rl-overlay:rgba(16,24,40,.40);
}
@supports (color:color-mix(in srgb,red,blue)){
  :root[data-orca-theme="light"]{
    --rl-canvas:color-mix(in srgb,var(--rl-bg) 96%,var(--rl-fg));
    --rl-panel:var(--rl-bg);
    --rl-card:var(--rl-bg);
    --rl-field:var(--rl-bg);
    --rl-card2:color-mix(in srgb,var(--rl-bg) 96%,var(--rl-fg));
    --rl-hover:color-mix(in srgb,var(--rl-bg) 93%,var(--rl-fg));
    --rl-well:color-mix(in srgb,var(--rl-bg) 94%,var(--rl-fg));
    --rl-faint:color-mix(in srgb,var(--rl-bg) 70%,var(--rl-fg));
    --rl-border:color-mix(in srgb,var(--rl-bg) 82%,var(--rl-fg));
    --rl-border-strong:color-mix(in srgb,var(--rl-bg) 62%,var(--rl-fg));
    --rl-scroll:color-mix(in srgb,var(--rl-bg) 74%,var(--rl-fg));
  }
}
/* "Increase contrast" without a full contrast theme: stronger lines and grey text */
@media (prefers-contrast:more){
  :root{--rl-border:var(--rl-border-strong);}
  @supports (color:color-mix(in srgb,red,blue)){
    :root{--rl-muted:color-mix(in srgb,var(--orca-muted,#98a1ad) 40%,var(--rl-fg));}
  }
}

/* ---- always on: scrollbars and keyboard focus ---- */
::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-track{background:transparent}::-webkit-scrollbar-thumb{background:var(--rl-scroll);border-radius:8px}::-webkit-scrollbar-thumb:hover{background:var(--rl-accent)}
:focus-visible{outline:2px solid var(--rl-accent);outline-offset:1px;}

/* ---- 3D RoyaL Lab look: start (left out for a page that has the comment rl: no-look) ---- */
html,body{font-family:var(--rl-font);background:radial-gradient(1100px 460px at 50% -220px,var(--rl-halo) 0%,var(--rl-canvas) 62%) fixed !important;color:var(--rl-fg);}
.topbar,.top{background:linear-gradient(180deg,var(--rl-sheen),transparent),var(--rl-panel) !important;border-bottom:1px solid transparent !important;
  border-image:linear-gradient(90deg,transparent,var(--rl-accent) 30%,var(--rl-accent-2) 70%,transparent) 1 !important;box-shadow:0 6px 24px var(--rl-shadow);}
.brand{font-size:16px !important;letter-spacing:.2px;}
.brand svg{color:var(--rl-accent);}
.brand .bt{background:var(--rl-grad-text);-webkit-background-clip:text;background-clip:text;color:transparent;font-weight:800;}
.unoff{font-size:10.5px;color:var(--rl-muted);border:1px solid var(--rl-border);border-radius:999px;padding:2px 8px;font-weight:600;}
.card,.panel,.modal,.lib-card,.model-card,.grid-card,section{border-radius:12px !important;}
.card:hover,.model-card:hover,.lib-card:hover{border-color:var(--rl-accent) !important;box-shadow:0 8px 22px var(--rl-shadow),0 0 0 1px var(--rl-accent-glow);}
.btn-primary,.primary-btn,.btn.primary,.search-wrap button{background:var(--rl-grad) !important;color:var(--rl-on-accent) !important;border:0 !important;box-shadow:0 4px 14px var(--rl-accent-glow);}
.btn-primary:hover,.primary-btn:hover,.btn.primary:hover{transform:translateY(-1px);filter:brightness(1.08);}
input:focus,select:focus,textarea:focus,.search:focus-within,.search-wrap:focus-within{box-shadow:0 0 0 3px var(--rl-accent-glow) !important;border-color:var(--rl-accent) !important;}
nav button.on,nav button.active,.cat-tab.on,.cat-tab.active,.tab.on,.tab.active{background:linear-gradient(90deg,var(--rl-accent-soft),transparent) !important;box-shadow:inset 3px 0 0 var(--rl-accent);}
.pill.on,.chip.on,.pill.active{background:var(--rl-grad) !important;color:var(--rl-on-accent) !important;border-color:transparent !important;}
/* ---- 3D RoyaL Lab look: end ---- */

/* ---- Windows contrast themes ----
   The browser swaps every colour for the user's contrast colours. Undo the effects that
   would hide things (gradient text, background-only selection) and mark state with
   system colours, which are kept as written. */
@media (forced-colors:active){
  html,body{background:Canvas !important;}
  .topbar,.top{background:Canvas !important;border-image:none !important;border-bottom:1px solid CanvasText !important;box-shadow:none;}
  .brand .bt{background:none;-webkit-background-clip:border-box;background-clip:border-box;color:CanvasText;}
  .btn-primary,.primary-btn,.btn.primary,.search-wrap button{background:ButtonFace !important;color:ButtonText !important;border:2px solid ButtonText !important;box-shadow:none;}
  button:disabled,.btn:disabled{color:GrayText !important;border-color:GrayText !important;}
  /* Only controls (buttons, links, list rows, tabs...): pages and panels shown with .on/.active stay
     normal. Add class rl-sel to any other element whose selected state should show.
     :root lifts these above the look rules (.chip.on etc.). forced-color-adjust:none stops the
     browser drawing a Canvas box behind the HighlightText; every colour set here is a system one. */
  :root :is(button,a,li,label,option,summary,[role="tab"],[role="option"],.rl-sel,.chip,.pill,.trow,.cfs-row,.cat-btn,.tag-chip,.prof-item,.lib-row,.file-opt):is(.on,.active,[aria-selected="true"],[aria-pressed="true"]){forced-color-adjust:none;background:Highlight !important;color:HighlightText !important;border-color:Highlight !important;box-shadow:none !important;}
  .sel{outline:3px solid Highlight !important;outline-offset:-1px;border-color:Highlight !important;box-shadow:none !important;}
  :root :is(button,a,li,label,option,summary,[role="tab"],[role="option"],.rl-sel,.chip,.pill,.trow,.cfs-row,.cat-btn,.tag-chip,.prof-item,.lib-row,.file-opt):is(.on,.active,[aria-selected="true"],[aria-pressed="true"]) *:not(input,select,textarea,option){forced-color-adjust:none;color:HighlightText !important;}
  :root :is(button,a,li,label,option,summary,[role="tab"],[role="option"],.rl-sel,.chip,.pill,.trow,.cfs-row,.cat-btn,.tag-chip,.prof-item,.lib-row,.file-opt):is(.on,.active,[aria-selected="true"],[aria-pressed="true"]) :is(input,select,textarea){forced-color-adjust:auto;}
  /* Colour data (filament swatches, colour pickers) keeps its real colour. Give such elements
     class "sw" or "swatch" (or a data-colour attribute). */
  .sw,.swatch,[data-colour]{forced-color-adjust:none;border:1px solid CanvasText !important;}
  .card:hover,.model-card:hover,.lib-card:hover{border-color:Highlight !important;box-shadow:none;}
  input:focus,select:focus,textarea:focus,.search:focus-within,.search-wrap:focus-within,:focus-visible{outline:2px solid Highlight !important;outline-offset:1px;box-shadow:none !important;}
  ::-webkit-scrollbar-thumb{background:CanvasText}
}
/* ==== 3D RoyaL Lab theme: end ==== */
</style></head><body><main>
<h1>JKS Orca Sync <span class="ver">v__VERSION__</span></h1>
<div class="muted">Reads what JKS calibrated on your printer and puts it into your Orca profiles. Nothing changes until you tick it and press Apply.</div>
<div id="msg"></div>

<div class="card"><h2>Printers</h2>
<div class="muted">Moonraker address, like http://192.168.1.50 (no port needed). API key only if Moonraker asks for one.</div>
<div id="printers"></div>
<div class="row"><button id="addp">Add printer</button><button id="savep">Save printers</button></div>
</div>

<div class="card"><h2>Read JKS results</h2>
<div class="row"><select id="psel"></select><button class="primary" id="read">Read from printer</button><span id="readinfo" class="muted"></span></div>
<div class="row"><label>Material <select id="msel"></select></label></div>
<div class="row"><label>Filament <select id="tfil"></select></label></div>
<div class="row"><label>Process <select id="tproc"></select></label><label>Printer <select id="tprn"></select></label></div>
<div class="muted" id="modeinfo"></div>
<div class="row"><button id="preview">Preview changes</button></div>
</div>

<div class="card" id="pcard" style="display:none"><h2>Changes</h2>
<div class="row"><button id="all">Tick all</button><button id="none">Untick all</button></div>
<table><thead><tr><th></th><th>Setting</th><th>Profile</th><th>Now</th><th>New</th><th>Why</th></tr></thead><tbody id="rows"></tbody></table>
<div id="notes"></div>
<div class="row"><button class="primary" id="apply">Apply ticked</button><span class="muted">A backup of the old values is kept first.</span></div>
<div class="row"><label><input type="checkbox" id="autosave"> Save the changed profiles in Orca automatically after Apply</label></div>
<div class="muted" id="asinfo"></div>
</div>

<div class="card"><h2>What's wrong?</h2>
<div class="muted">Tick what you see in your prints. You get the JKS tests to run, in order, and what each one fixes.
This only recommends: nothing starts on the printer. Run the tests from <b>JKS_CALIBRATE</b> in Mainsail or Fluidd.</div>
<div id="symptoms"></div>
<div class="row"><button id="advise">What should I run?</button></div>
<div id="advice"></div>
</div>

<div class="card" id="scard" style="display:none"><h2 id="stitle">Calibration session</h2>
<div class="bar"><div id="sbar"></div></div>
<div class="muted" id="sinfo"></div>
<div id="srecheck"></div>
<table><tbody id="srows"></tbody></table>
<div class="row"><button id="sread">Read from printer to tick off results</button><button id="sstop">End session</button></div>
</div>

<div class="card"><h2 id="htitle">History</h2>
<div class="muted">The last 30 results applied to the selected filament profile. Re-apply puts those values in again (a backup is kept first).</div>
<div id="history" class="muted">Pick a filament profile above.</div></div>

<div class="card"><h2>Backups</h2><div id="backups" class="muted">None yet.</div></div>
</main>
<script>
const $=id=>document.getElementById(id);
let S={printers:[],targets:null,jks:null,changes:[],advice:[],symptoms:[]};
function send(m){orca.postMessage(m)}
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
function msg(text,kind){$("msg").innerHTML=text?`<div class="msg ${kind||"ok"}">${esc(text)}</div>`:""}
function drawPrinters(){
  $("printers").innerHTML=S.printers.map((p,i)=>`<div class="row"><input data-i="${i}" data-f="name" value="${esc(p.name)}" placeholder="Name" style="width:110px">
  <input data-i="${i}" data-f="url" value="${esc(p.url)}" placeholder="http://printer-address" style="width:260px">
  <input data-i="${i}" data-f="api_key" value="${esc(p.api_key)}" placeholder="API key (optional)" type="password" style="width:170px">
  <button data-del="${i}">Remove</button></div>`).join("");
  $("psel").innerHTML=S.printers.map((p,i)=>`<option value="${i}">${esc(p.name||("Printer "+(i+1)))}</option>`).join("");
}
$("printers").addEventListener("input",e=>{const t=e.target;if(t.dataset.i!==undefined)S.printers[+t.dataset.i][t.dataset.f]=t.value});
$("printers").addEventListener("click",e=>{const d=e.target.dataset.del;if(d!==undefined){S.printers.splice(+d,1);drawPrinters()}});
$("addp").onclick=()=>{S.printers.push({name:"",url:"",api_key:""});drawPrinters()};
$("savep").onclick=()=>send({action:"save_printers",printers:S.printers});
$("read").onclick=()=>{const i=+$("psel").value;if(!S.printers[i]||!S.printers[i].url){msg("Add the printer's Moonraker address first.","warn");return}
  $("readinfo").textContent="Reading...";send({action:"read",printer:S.printers[i],printers:S.printers})};
function opts(sel,list,pick){sel.innerHTML=list.map(o=>`<option value="${esc(o.value)}" ${o.ok?"":"disabled"}>${esc(o.label)}${o.ok?"":" (needs a newer Orca)"}</option>`).join("");
  if(pick)sel.value=pick}
function drawTargets(){const t=S.targets;if(!t)return;
  const mat=$("msel").value;let fil=t.filament;let pick="";
  const m=(t.filament.find(o=>o.ok&&o.type&&o.type.toLowerCase().replace(/[- ]/g,"_")===mat)||t.filament.find(o=>o.ok));if(m)pick=m.value;
  opts($("tfil"),fil,pick);askHistory();opts($("tproc"),t.process,(t.process.find(o=>o.ok)||{}).value);opts($("tprn"),t.printer,(t.printer.find(o=>o.ok)||{}).value);
  $("modeinfo").textContent=t.live?"Selected profiles change straight away (save them in Orca to keep). Saved files are edited on disk; restart Orca to see those.":
   "This Orca can't edit profiles live, so only saved user profiles can be changed. Restart Orca after applying.";}
$("msel").onchange=drawTargets;
function filName(){return String($("tfil").value||"").replace(/^slot:\d+:|^file:|^live:/,"")}
function askHistory(){const n=filName();if(n)send({action:"history",profile:n})}
$("tfil").addEventListener("change",askHistory);
$("autosave").onchange=()=>send({action:"settings",settings:{autosave:$("autosave").checked}});
function drawSymptoms(){$("symptoms").innerHTML=S.symptoms.map(x=>`<label class="sym"><input type="checkbox" data-s="${esc(x.key)}"> ${esc(x.label)}</label>`).join("")}
function ticked(){return [...document.querySelectorAll("#symptoms input:checked")].map(e=>e.dataset.s)}
$("advise").onclick=()=>{const t=ticked();if(!t.length){msg("Tick at least one problem first.","warn");return}
  send({action:"advise",symptoms:t,material:$("msel").value||""})};
function drawAdvice(list){S.advice=list||[];if(!S.advice.length){$("advice").innerHTML="";return}
  $("advice").innerHTML=`<table><thead><tr><th>#</th><th>JKS test</th><th>What this fixes</th><th>Where to find it</th><th></th></tr></thead><tbody>${
  S.advice.map((a,i)=>`<tr><td>${i+1}</td><td>${esc(a.title)}<div class="why">for: ${esc(a.for.join(", "))}</div></td><td>${esc(a.fixes)}</td>
  <td>${esc(a.menu)}<div class="why"><code>${esc(a.macro)}</code></div></td><td>${S.jks?(a.done?'<span class="st done">has a result</span>':'<span class="st todo">not run yet</span>'):""}</td></tr>`).join("")}</tbody></table>
  <div class="row"><button id="track">Track these as a session</button><span class="muted">Shows your progress and ticks each test off when JKS saves a new result.</span></div>`;
  $("track").onclick=()=>send({action:"session_start",steps:S.advice.map(a=>a.key),symptoms:ticked(),material:$("msel").value||""})}
function drawSession(v){if(!v){$("scard").style.display="none";return}
  $("scard").style.display="";$("stitle").textContent=`Calibration session: ${v.material.toUpperCase().replace(/_/g,"-")}${v.printer?" on "+v.printer:""}`;
  $("sbar").style.width=(v.total?Math.round(100*v.done/v.total):0)+"%";
  $("sinfo").textContent=`${v.done} of ${v.total} done. Started ${v.started}.`+(v.have_results?"":" Read from the printer to tick off new results.");
  $("srecheck").innerHTML=v.recheck?`<div class="msg warn">${esc(v.recheck)}</div>`:"";
  $("srows").innerHTML=v.steps.map((x,i)=>`<tr><td>${i+1}</td><td><span class="st ${x.state}">${x.state==="todo"?"to do":x.state}</span></td>
  <td>${esc(x.title)}<div class="why">${esc(x.fixes)}</div></td><td>${esc(x.menu)}<div class="why"><code>${esc(x.macro)}</code></div></td>
  <td>${x.auto?'<span class="why">new JKS result</span>':`<button data-mk="${esc(x.key)}" data-done="${x.state==="done"?0:1}">${x.state==="done"?"Not done":"Mark done"}</button>`}</td></tr>`).join("")}
$("srows").addEventListener("click",e=>{const k=e.target.dataset.mk;if(k)send({action:"session_mark",key:k,done:e.target.dataset.done==="1"})});
$("sread").onclick=()=>$("read").onclick();
$("sstop").onclick=()=>send({action:"session_end"});
function drawHistory(list,profile){$("htitle").textContent=profile?"History: "+profile:"History";
  $("history").innerHTML=list&&list.length?`<table>${list.map(h=>`<tr><td>${esc(h.time)}</td><td>${esc(h.label)}<div class="why">${esc(h.summary)}</div></td><td>${h.count} settings</td>
  <td><button data-ra="${esc(h.id)}" data-p="${esc(profile)}">Re-apply</button></td></tr>`).join("")}</table>`:"Nothing applied to this profile yet."}
$("history").addEventListener("click",e=>{const r=e.target.dataset.ra;if(r){msg("Re-applying...","ok");send({action:"reapply",profile:e.target.dataset.p,id:r})}});
$("preview").onclick=()=>{if(!S.jks){msg("Read from the printer first.","warn");return}
  send({action:"preview",material:$("msel").value,targets:{filament:$("tfil").value,process:$("tproc").value,printer:$("tprn").value}})};
function drawChanges(){$("pcard").style.display="";
  $("rows").innerHTML=S.changes.length?S.changes.map((c,i)=>`<tr><td><input type="checkbox" data-c="${i}" ${c.tick?"checked":""}></td>
  <td>${esc(c.label)}<div class="why">${esc(c.key)}</div></td><td><span class="tag">${esc(c.scope)}</span><div class="why">${esc(c.profile)}</div></td>
  <td class="v old">${esc(c.old)}</td><td class="v new">${esc(c.new)}</td><td class="why">${esc(c.why)}</td></tr>`).join(""):
  `<tr><td colspan="6" class="muted">Your Orca profiles already match JKS for this material.</td></tr>`}
$("rows").addEventListener("change",e=>{const i=e.target.dataset.c;if(i!==undefined)S.changes[+i].tick=e.target.checked});
$("all").onclick=()=>{S.changes.forEach(c=>c.tick=true);drawChanges()};
$("none").onclick=()=>{S.changes.forEach(c=>c.tick=false);drawChanges()};
$("apply").onclick=()=>{const ids=S.changes.filter(c=>c.tick).map(c=>c.id);if(!ids.length){msg("Nothing ticked.","warn");return}
  $("apply").disabled=true;msg("Applying...","ok");send({action:"apply",ids})};
function drawBackups(list){$("backups").innerHTML=list&&list.length?`<table>${list.map(b=>`<tr><td>${esc(b.time)}</td><td>${esc(b.label)}</td><td>${b.count} settings</td>
  <td><button data-r="${esc(b.id)}">Put these back</button></td></tr>`).join("")}</table>`:"None yet."}
$("backups").addEventListener("click",e=>{const r=e.target.dataset.r;if(r){msg("Putting the old values back...","ok");send({action:"restore",id:r})}});
orca.onMessage(m=>{
  if(m.printers){S.printers=m.printers;drawPrinters()}
  if(m.backups)drawBackups(m.backups);
  if(m.symptoms){S.symptoms=m.symptoms;drawSymptoms()}
  if(m.settings)$("autosave").checked=!!m.settings.autosave;
  if(m.autosave)$("asinfo").textContent=m.autosave.why||"";
  if(m.advice)drawAdvice(m.advice);
  if("session" in m)drawSession(m.session);
  if(m.history)drawHistory(m.history,m.history_profile||filName());
  if(m.targets){S.targets=m.targets;drawTargets()}
  if(m.jks){S.jks=m.jks;$("readinfo").textContent=m.jks.summary||"";
    $("msel").innerHTML=m.jks.materials.map(x=>`<option value="${esc(x.key)}">${esc(x.label)}</option>`).join("");
    if(m.jks.current)$("msel").value=m.jks.current;send({action:"targets"})}
  if(m.changes){S.changes=m.changes;drawChanges();
    $("notes").innerHTML=m.notes&&m.notes.length?`<div class="muted" style="margin-top:8px">JKS also has these, which have no Orca setting:</div><ul>${m.notes.map(n=>`<li class="muted">${esc(n)}</li>`).join("")}</ul>`:""}
  if(m.applied)$("apply").disabled=false;
  if(m.error){$("readinfo").textContent="";$("apply").disabled=false;msg(m.error,"err")}
  else if(m.text)msg(m.text,m.kind||"ok");
});
send({action:"hello"});
</script></body></html>"""


def _material_label(key, res):
    return "%s (%d results)" % (key.upper().replace("_", "-"), len(res))


class JKSSyncTab(orca.pages.PagesPluginCapabilityBase if orca else object):
    allowed = []   # addresses approved when the plugin loaded
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.jks = None
        self.fw_retract = False
        self.printer = None
        self.last = None   # (changes, targets, material)

    def get_name(self):
        return "JKS Sync"

    def get_icon(self):
        try:
            icon = data_dir() / "jks_sync_tab_v1.svg"
            icon.parent.mkdir(parents=True, exist_ok=True)
            if not icon.is_file():
                icon.write_text(TAB_ICON_SVG, encoding="utf-8")
            return str(icon)
        except Exception:
            return "menu_obj_cube"

    def has_config_ui(self):
        return False

    def get_ui(self):
        return TAB_HTML.replace("__VERSION__", VERSION)

    def reply(self, msg):
        try:
            self.post_message(msg)
        except Exception:
            pass

    # ---- messages ----
    # Everything runs right here in on_message, on Orca's own plugin worker: profile
    # edits must, and a Moonraker request made from a thread of our own can't show
    # Orca's permission prompt (it fails at once; seen 2026-12-18). No threads.
    def on_message(self, data):
        action = data.get("action") if isinstance(data, dict) else None
        try:
            if action == "hello":
                self.reply({"printers": load_printers(), "backups": list_backups(), "symptoms": SYMPTOMS,
                            "settings": load_settings(), "autosave": autosave_support(),
                            "session": self._session_view()})
            elif action == "save_printers":
                printers = save_printers(data.get("printers") or [])
                new = [o for o in saved_origins() if o not in self.allowed]
                if new:
                    self.reply({"printers": printers, "kind": "warn",
                                "text": "Printers saved. New address: in Plugins, turn JKS Orca Sync off and on again "
                                        "(or restart OrcaSlicer) and allow it once."})
                else:
                    self.reply({"printers": printers, "text": "Printers saved."})
            elif action == "read":
                self._read_action(data)
            elif action == "targets":
                self.reply({"targets": orca_targets()})
            elif action == "preview":
                self.reply(self._preview(data.get("material"), data.get("targets") or {}))
            elif action == "apply":
                self._apply(set(data.get("ids") or []))
            elif action == "restore":
                self._restore(data.get("id"))
            elif action == "settings":
                self.reply({"settings": save_settings(data.get("settings") or {}), "autosave": autosave_support()})
            elif action == "advise":
                self.reply({"advice": recommend(data.get("symptoms") or [], self.jks, self._material(data)),
                            "symptoms_ticked": list(data.get("symptoms") or [])})
            elif action == "session_start":
                session = new_session(data.get("steps") or [], self._material(data),
                                      (self.printer or {}).get("name", ""), data.get("symptoms"), self.jks)
                save_session(session)
                self.reply({"session": self._session_view(), "text": "Session started. Run the first test on the printer, "
                                                                      "then press Read from printer to tick it off."})
            elif action == "session_mark":
                session = load_session()
                if not session:
                    raise ValueError("No session running.")
                manual = [k for k in session.get("manual", []) if k != data.get("key")]
                if data.get("done"):
                    manual.append(str(data.get("key")))
                session["manual"] = manual
                save_session(session)
                self.reply({"session": self._session_view()})
            elif action == "session_end":
                save_session(None)
                self.reply({"session": None, "text": "Session ended."})
            elif action == "history":
                self.reply({"history": list_history(str(data.get("profile") or "")),
                            "history_profile": str(data.get("profile") or "")})
            elif action == "reapply":
                self._reapply(str(data.get("profile") or ""), str(data.get("id") or ""))
        except Exception as e:  # noqa: BLE001
            self.reply({"error": str(e) or e.__class__.__name__})

    # ---- work ----
    def _material(self, data):
        m = mat_key((data or {}).get("material") or "")
        if m:
            return m
        if self.jks:
            return mat_key(self.jks["globals"].get("jks_material", ""))
        return ""

    def _session_view(self):
        session = load_session()
        if not session:
            return None
        seen = load_seen().get("%s|%s" % (session.get("printer") or "printer", session["material"]))
        same_printer = self.printer and self.printer.get("name", "") == session.get("printer", "")
        return session_view(session, self.jks if same_printer else None, seen)

    def _approve(self, url):
        """Ask Orca once for the whole printer. Orca's prompt for an address with no path covers
        every page on that host; a prompt raised by a real request covers only that one URL, so
        without this a Read asked four times (seen 2026-12-22). Workbench does the same."""
        o = origin_of(url)
        done = self.__dict__.setdefault("_approved", set())
        if o and o not in done:
            try:
                sys.audit("urllib.Request", o, None, {}, "GET")
                done.add(o)
            except Exception:
                pass   # declined: the Read below shows the usual message

    def _read_action(self, data):
        p = data.get("printer") or {}
        self._approve(p.get("url", ""))
        try:
            check_printer(p)
        except RuntimeError as e:
            # A printer added after Orca loaded the plugin isn't approved yet (the "audit permission"
            # error). Save it, so turning the plugin off and on asks Orca for its address.
            if "hasn't allowed" in str(e) and origin_of(p.get("url")) not in saved_origins() and data.get("printers"):
                save_printers(data.get("printers"))
                self.reply({"printers": load_printers()})
            raise
        self._read(p)

    def _read(self, printer):
        """Moonraker only (three small requests). The page asks for the profile list next."""
        got = fetch_printer(printer)
        jks = parse_jks(got["variables"])
        self.jks, self.fw_retract, self.printer = jks, got["fw_retract"], printer
        self.last = None
        mats = [{"key": k, "label": _material_label(k, v)} for k, v in sorted(jks["materials"].items())]
        if not mats:
            self.reply({"error": "No JKS results on %s yet. Run a JKS calibration first." % printer.get("name", "it")})
            return
        cur = mat_key(jks["globals"].get("jks_material", ""))
        if cur not in jks["materials"]:
            cur = mats[0]["key"]
        # Remember PA and flow, so a later flow change can suggest re-checking PA.
        seen, rechecks = load_seen(), {}
        for k, res in jks["materials"].items():
            seen, entry = track_seen(seen, printer.get("name", ""), k, res)
            if pa_recheck(entry):
                rechecks[k] = pa_recheck(entry)
        try:
            save_seen(seen)
        except OSError:
            pass
        text = "Read %s. Pick the material and profiles, then Preview." % printer.get("name", "printer")
        kind = "ok"
        if cur in rechecks:
            text += " " + rechecks[cur]
            kind = "warn"
        self.reply({"jks": {"materials": mats, "current": cur, "rechecks": rechecks,
                            "summary": "%d materials found%s." % (len(mats), ", firmware retraction on" if self.fw_retract else "")},
                    "session": self._session_view(), "text": text, "kind": kind})

    def _preview(self, material, targets):
        if not self.jks:
            return {"error": "Read from the printer first."}
        parsed = {s: parse_target(targets.get(s)) for s in ("filament", "process", "printer")}
        getters = {s: preset_getter(s, t["name"]) for s, t in parsed.items() if t}
        names = {s: t["name"] for s, t in parsed.items() if t}
        changes, notes = build_changes(self.jks, material, Ctx(getters, names, self.fw_retract))
        self.last = (changes, parsed, material)
        entry = load_seen().get("%s|%s" % ((self.printer or {}).get("name", ""), mat_key(material)))
        if pa_recheck(entry):
            notes = [pa_recheck(entry)] + notes
        return {"changes": [{k: v for k, v in c.items() if k not in ("old_raw", "new_raw")} for c in changes],
                "notes": notes}

    def _finish_apply(self, done, parsed, chosen, label, material):
        """After a write: save live profiles automatically if this Orca can, then record history."""
        saves = []
        for scope, t in parsed.items():
            if t and t["mode"] == "live" and any(c["scope"] == scope for c in chosen):
                saves.append((scope, t.get("slot", 0), t["name"]))
        auto = autosave_live(saves) if load_settings()["autosave"] else \
            {"saved": [], "manual": [n for _, _, n in saves], "notes": []}
        parts = []
        if done["live"]:
            if auto["saved"] and not auto["manual"]:
                parts.append("%d changed and saved in Orca (%s)." % (done["live"], ", ".join(auto["saved"])))
            elif auto["saved"]:
                parts.append("%d changed. Saved: %s. Save %s in Orca yourself to keep them."
                             % (done["live"], ", ".join(auto["saved"]), ", ".join(auto["manual"])))
            else:
                parts.append("%d changed in the selected profiles. Save them in Orca to keep them." % done["live"])
        if done["file"]:
            parts.append("%d written to %s. Restart Orca to load them." % (done["file"], ", ".join(done["files"])))
        parts += auto["notes"]
        fil = (parsed.get("filament") or {}).get("name") or next((t["name"] for t in parsed.values() if t), "")
        profile_of = {s: t["name"] for s, t in parsed.items() if t and any(c["scope"] == s for c in chosen)}
        if chosen and fil:
            add_history(fil, {"label": label, "material": mat_key(material),
                              "printer": (self.printer or {}).get("name", ""), "profiles": profile_of,
                              "backup": done["backup"],
                              "changes": [{"scope": c["scope"], "key": c["key"], "label": c.get("label", c["key"]),
                                           "new": c["new"]} for c in chosen]})
        warn = bool(done["live"] and auto["manual"])   # something still needs saving by hand
        self.reply({"applied": True, "backups": list_backups(), "history": list_history(fil), "history_profile": fil,
                    "kind": "warn" if warn else "ok", "text": " ".join(parts) or "Nothing changed."})

    def _apply(self, ids):
        if not self.last:
            raise RuntimeError("Preview first.")
        changes, parsed, material = self.last
        chosen = [c for c in changes if c["id"] in ids]
        fil_t = parsed.get("filament")
        problem = check_dependencies(chosen, changes, preset_getter("filament", fil_t["name"]) if fil_t else None)
        if problem:
            raise RuntimeError(problem)
        label = "%s from %s" % (material.upper(), (self.printer or {}).get("name", "printer"))
        done = apply_changes(chosen, parsed, label)
        self._finish_apply(done, parsed, chosen, label, material)
        self.reply(self._preview(material, {s: _target_value(t) for s, t in parsed.items() if t}))

    def _reapply(self, profile, eid):
        entry = find_history(profile, eid)
        chosen, targets, skipped = history_changes(entry)
        if not chosen:
            raise RuntimeError("None of the profiles in that entry can be changed now (%s). Select them in Orca "
                               "and try again." % ", ".join(skipped or ["none"]))
        fil_t = targets.get("filament")
        problem = check_dependencies(chosen, [], preset_getter("filament", fil_t["name"]) if fil_t else None)
        if problem:
            raise RuntimeError(problem)
        label = "Re-applied: %s" % entry.get("label", "")
        done = apply_changes(chosen, targets, label)
        self._finish_apply(done, targets, chosen, label, entry.get("material", ""))
        if skipped:
            self.reply({"kind": "warn", "text": "Re-applied, but skipped %s because it isn't selected or saved now."
                        % ", ".join(skipped)})

    def _restore(self, bid):
        out = restore_backup(bid)
        text = "Old values put back."
        warn = bool(out["skipped"])
        if out["live"]:
            # Saved automatically after Apply? Then save the old values the same way, or the
            # saved profile would keep the new ones.
            auto = autosave_live(out["live"]) if load_settings()["autosave"] else \
                {"saved": [], "manual": [n for _, _, n in out["live"]], "notes": []}
            if auto["saved"]:
                text += " Saved in Orca: %s." % ", ".join(auto["saved"])
            if auto["manual"]:
                text += " Save %s in Orca to keep the old values." % ", ".join(auto["manual"])
                warn = True
        if out["skipped"]:
            text += " Skipped %s because it isn't selected now; select it and try again." % ", ".join(out["skipped"])
        self.reply({"text": text, "kind": "warn" if warn else "ok", "backups": list_backups()})


def _target_value(t):
    if t["mode"] == "file":
        return "file:" + t["name"]
    if t.get("slot"):
        return "slot:%d:%s" % (t["slot"], t["name"])
    return "live:" + t["name"]


def saved_origins():
    out = []
    for p in load_printers():
        o = origin_of(p.get("url", ""))
        if o and o not in out:
            out.append(o)
    return out


if orca is not None:
    @orca.plugin
    class JKSOrcaSyncPlugin(orca.base):
        def register_capabilities(self):
            # network_http: only the Moonraker addresses saved in this tab (host-wide, so any port).
            # A new address is only covered after the plugin is turned off and on (Orca's prompt
            # at Read time covers one exact URL, and each read uses three).
            # No threads: everything runs in on_message on Orca's plugin worker.
            # Files: this plugin's own storage folder and Orca's user profile files (for the
            # "saved file" option), both inside OrcaSlicer's data folder. Not yet tested whether
            # Orca asks about the profile files: if it does, that shows on the first file Apply.
            origins = saved_origins()
            JKSSyncTab.allowed = list(origins)
            if origins:
                orca.request_permissions(network_http=origins)
            orca.register_capability(JKSSyncTab)
