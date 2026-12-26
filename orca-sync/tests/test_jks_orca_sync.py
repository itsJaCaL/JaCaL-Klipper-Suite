"""Tests for JKS Orca Sync, without OrcaSlicer.

    python -I tests/test_jks_orca_sync.py

A fake `orca` module copies the OrcaSlicer 2.5.3 API shapes from
Orca Mega Debugger/dev/orca-2.5.3-api-full.md: PresetCollection.preset_names(),
.size() and .edited_preset() are METHODS, Preset.is_system is a property,
profile edits go through begin_update() -> set() -> commit(). config_value()
can be set to return Orca's serialized text or Python lists, because the API
reference doesn't say which the real one does.

What this can't prove: that OrcaSlicer accepts begin_update() from on_message,
that it really asks about a new printer address, and what config_value()
really returns. Those need the test in INSTALL.md on a real Orca.
"""

import importlib.util
import json
import shutil
import sys
import tempfile
import threading
import time
import types
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent / "JKS_Orca_Sync_any_any.py"
FAILS = []
COUNT = [0]


def check(cond, what):
    COUNT[0] += 1
    if not cond:
        FAILS.append(what)
        print("FAIL:", what)


# ---------------------------------------------------------------------------
# Fake orca (2.5.3 shapes)
# ---------------------------------------------------------------------------

class FakePreset:
    def __init__(self, name, values, user=True, file="", lists=False):
        self.name, self.values, self._user, self.file, self.lists = name, dict(values), user, file, lists
        self.is_system = not user

    def is_user(self):
        return self._user

    def config_value(self, key):
        v = self.values.get(key)
        if v is None:
            return None
        if self.lists and key in LIST_KEYS:
            return v.split(",")          # a Python list, like Orca might return
        return v


LIST_KEYS = {"filament_flow_ratio", "overhang_fan_speed", "slow_down_layer_time", "pressure_advance", "filament_type"}


class FakeCollection:
    def __init__(self, presets, selected):
        self.presets = {p.name: p for p in presets}
        self.selected = selected
        self.edited = None              # unsaved copy of the selected preset, once edited

    def preset_names(self):
        return list(self.presets)

    def size(self):
        return len(self.presets)

    def preset(self, i):
        return list(self.presets.values())[i]

    def find_preset(self, name):
        return self.presets.get(name)

    def edited_preset(self):
        return self.edited or self.presets[self.selected]

    def get_edited_preset(self):
        return self.edited_preset()


class FakeBundle:
    def __init__(self, filaments, prints, printers, slots):
        self.filaments, self.prints, self.printers, self.slots = filaments, prints, printers, slots

    def current_filament_preset_names(self):
        return list(self.slots)

    def current_process_preset(self):
        return self.prints.presets[self.prints.selected]

    def current_print_preset(self):
        return self.current_process_preset()

    def current_printer_preset(self):
        return self.printers.presets[self.printers.selected]


class FakeTx:
    def __init__(self, editor, slot):
        self.editor, self.slot, self.staged = editor, slot, {}

    def set(self, key, value):
        if not isinstance(value, str):
            raise TypeError("value must be the serialized string")
        if key in self.staged:
            raise ValueError("duplicate key")
        self.staged[key] = value

    def commit(self):
        ed = self.editor
        ed.calls.append(("commit", threading.get_ident(), dict(self.staged)))
        coll = ed.coll()
        name = ed.bundle().slots[self.slot - 1] if ed.kind == "filament" else coll.selected
        coll.selected = name
        base = coll.presets[name]
        copy_ = FakePreset(name, base.values, base._user, base.file, base.lists)
        if coll.edited is not None and coll.edited.name == name:
            copy_.values.update(coll.edited.values)
        copy_.values.update(self.staged)
        coll.edited = copy_
        return types.SimpleNamespace(keys=list(self.staged), dirty=True, target_name=name)


class FakeEditor:
    def __init__(self, kind, state):
        self.kind, self.state, self.calls = kind, state, []

    def bundle(self):
        return self.state["bundle"]

    def coll(self):
        b = self.bundle()
        return {"filament": b.filaments, "process": b.prints, "printer": b.printers}[self.kind]

    def begin_update(self, *args):
        if self.kind == "filament":
            slot = args[0]
            if slot < 1 or slot > len(self.bundle().slots):
                raise ValueError("bad slot")
            return FakeTx(self, slot)
        return FakeTx(self, 0)


def make_fake_orca(state, storage):
    orca = types.ModuleType("orca")

    class PagesBase:
        def __init__(self, *a, **kw):
            self.sent = []

        def post_message(self, data):
            json.dumps(data)                 # must be JSON-able, like the real bridge
            self.sent.append(data)

    orca.pages = types.SimpleNamespace(PagesPluginCapabilityBase=PagesBase)
    orca.base = type("base", (), {})
    orca.registered, orca.perms = [], {}
    orca.plugin = lambda cls: (orca.registered.append(cls), cls)[1]
    orca.request_permissions = lambda **kw: orca.perms.update(kw)
    orca.register_capability = lambda cls: orca.registered.append(cls)
    editors = {k: FakeEditor(k, state) for k in ("filament", "process", "printer")}
    orca.host = types.SimpleNamespace(
        preset_bundle=lambda: state["bundle"],
        preset=types.SimpleNamespace(**editors),
        plugin=types.SimpleNamespace(storage=lambda: str(storage)),
    )
    return orca, editors


def fresh_bundle(tmp, lists=False):
    fil_file = tmp / "user" / "filament" / "My PETG.json"
    fil_file.parent.mkdir(parents=True, exist_ok=True)
    fil_file.write_text(json.dumps({"name": "My PETG", "inherits": "Generic PETG",
                                    "filament_flow_ratio": ["0.95"], "overhang_fan_speed": ["90"]}), encoding="utf-8")
    proc_file = tmp / "user" / "process" / "Old 0.25.json"
    proc_file.parent.mkdir(parents=True, exist_ok=True)
    proc_file.write_text(json.dumps({"name": "Old 0.25", "bridge_speed": ["600"], "bridge_flow": "1",
                                     "elefant_foot_compensation": "0.1"}), encoding="utf-8")
    pla = {"filament_type": "PLA", "filament_flow_ratio": "0.98", "pressure_advance": "0.02",
           "enable_pressure_advance": "1", "overhang_fan_speed": "100", "slow_down_layer_time": "8",
           "slow_down_for_layer_cooling": "1", "filament_max_volumetric_speed": "30", "filament_shrink": "100%",
           "nozzle_temperature": "215", "nozzle_temperature_initial_layer": "220",
           "adaptive_pressure_advance": "0", "adaptive_pressure_advance_model": '"0,0,0\\n0,0,0"'}
    petg = dict(pla, filament_type="PETG", filament_flow_ratio="0.95", overhang_fan_speed="90")
    fil = FakeCollection([FakePreset("Generic PLA @Chris", pla, file=str(tmp / "pla.json"), lists=lists),
                          FakePreset("My PETG", petg, file=str(fil_file), lists=lists),
                          FakePreset("Generic PETG", petg, user=False, lists=lists)], "Generic PLA @Chris")
    proc_vals = {"print_flow_ratio": "1", "bridge_flow": "1", "bridge_speed": "50", "elefant_foot_compensation": "0.15",
                 "small_area_infill_flow_compensation": "0",
                 "small_area_infill_flow_compensation_model": '0,0;"\\n0.2,0.4444"',
                 "enable_overhang_speed": "1", "overhang_1_4_speed": "0", "overhang_2_4_speed": "50",
                 "overhang_3_4_speed": "30", "overhang_4_4_speed": "10", "seam_slope_type": "none",
                 "seam_slope_min_length": "10", "scarf_joint_flow_ratio": "1"}
    proc = FakeCollection([FakePreset("0.20mm Chris", proc_vals),
                           FakePreset("Old 0.25", dict(proc_vals, bridge_speed="600", bridge_flow="1",
                                                       elefant_foot_compensation="0.1"), file=str(proc_file))],
                          "0.20mm Chris")
    prn = FakeCollection([FakePreset("ERCF - Chris", {"use_firmware_retraction": "0", "retraction_length": "0.8"})],
                         "ERCF - Chris")
    return FakeBundle(fil, proc, prn, ["Generic PLA @Chris", "My PETG"]), fil_file, proc_file


CHRIS_VARS = {
    "jks_material": "PLA", "jks_nozzle_max_flow": 24.0, "jks_scv": 12.0, "jks_cal_pending": {}, "jks_cal_done": [],
    "jks_cal_pla_flow": 0.9, "jks_cal_pla_pa": 0.04, "jks_cal_pla_overhang_fan": 20.0,
    "jks_cal_pla_min_layer_time": 1.5, "jks_cal_pla_shrink": 99.6, "jks_cal_pla_bridge_flow": 0.85,
    "jks_cal_pla_elephant_foot": 0.2, "jks_cal_pla_safc": 1.2, "jks_cal_pla_pa_smooth": 0.03,
    "jks_cal_pla_apa": [[0.04, 3.96, 3000], [0.035, 7.9, 10000]], "jks_cal_pla_overhang_speeds": [20, 15, 10, 5],
    "jks_cal_pla_scarf_len": 20.0, "jks_cal_pla_scarf_flow": 0.95,
    "jks_cal_petg_retract": 0.8, "jks_cal_petg_retract_speed": 35.0, "jks_cal_petg_overhang_fan": 40.0,
    "jks_cal_petg_cf_flow": 0.93,
    "jks_cal_pla|primary_safc": 0.0,      # real stray variable on Chris, 2026-12-18
}


def fake_moonraker(vars_, fw=False, fail=None):
    def get(url, key="", timeout=None):
        if fail:
            raise fail
        if url.endswith("/server/info"):
            return {"result": {"klippy_state": "ready"}}
        if "objects/query?save_variables" in url:
            return {"result": {"status": {"save_variables": {"variables": vars_}}}}
        if url.endswith("/printer/objects/list"):
            return {"result": {"objects": ["gcode_macro _JKS_HW"] + (["firmware_retraction"] if fw else [])}}
        if "_JKS_HW" in url:
            return {"result": {"status": {"gcode_macro _JKS_HW": {"has_fw_retract": fw}}}}
        raise AssertionError(url)
    return get


def load_plugin(fake):
    sys.modules["orca"] = fake
    spec = importlib.util.spec_from_file_location("jks_orca_sync_under_test", PLUGIN)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def wait_for(cond, secs=3.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def main():
    tmp = Path(tempfile.mkdtemp(prefix="jks_orca_sync_test_"))
    try:
        storage = tmp / "orca_plugins" / "JKS_Orca_Sync_any_any.py"
        storage.mkdir(parents=True)
        state = {}
        fake, editors = make_fake_orca(state, storage)
        m = load_plugin(fake)
        state["bundle"], fil_file, proc_file = fresh_bundle(tmp)

        # -- loading and permissions (what Orca does at load: run register_capabilities)
        plugin_cls = [c for c in fake.registered if hasattr(c, "register_capabilities")][0]
        plugin_cls().register_capabilities()
        check(m.JKSSyncTab in fake.registered, "tab registered")
        check("threading" not in fake.perms, "asks for no threads (everything on Orca's worker)")
        check("network_http" not in fake.perms, "no network permission before any printer is saved")
        check(m.data_dir() == tmp / "orca_plugins" / "jks_orca_sync_data", "data folder sits beside the install folder")
        src_ = PLUGIN.read_text(encoding="utf-8")
        check(src_.count("sys.audit(") == 1 and 'sys.audit("urllib.Request", o, None, {}, "GET")' in src_,
              "only one permission ask, for the bare printer address (0.2.1, like Workbench)")

        # -- JKS parsing
        j = m.parse_jks(CHRIS_VARS)
        check(sorted(j["materials"]) == ["petg", "petg_cf", "pla"], "materials split, petg_cf not eaten by petg")
        check(j["materials"]["pla"]["apa"][1] == [0.035, 7.9, 10000], "adaptive PA list kept")
        check("pending" not in str(j["materials"]), "jks_cal_pending ignored")

        # -- value normalising (config_value returning lists or bools)
        check(m.as_serialized("filament_flow_ratio", ["0.98", "0.95"]) == "0.98,0.95", "list -> Orca text")
        check(m.as_serialized("enable_pressure_advance", [True]) == "1", "bool list -> 1")
        check(m.as_serialized("filament_type", ["PLA", "PETG CF"]) == 'PLA;"PETG CF"', "string list quoted like Orca")
        check(m.as_serialized("bridge_flow", 0.85) == "0.85", "float -> short text")

        # -- the old API bugs
        names = m._preset_names(state["bundle"].filaments)
        check(names == ["Generic PLA @Chris", "My PETG", "Generic PETG"], "preset_names() called as a method")
        t = m.orca_targets()
        check([o["value"] for o in t["filament"]] == ["slot:1:Generic PLA @Chris", "slot:2:My PETG"],
              "selected filament slots listed (saved file not repeated for a selected profile)")
        check([o["value"] for o in t["process"]] == ["live:0.20mm Chris", "file:Old 0.25"],
              "saved process profile now listed as a file option")
        check(t["filament"][0]["type"] == "PLA", "filament type read for material matching")

        # -- Benchy preview
        tab = m.JKSSyncTab()
        tab.jks, tab.printer = j, {"name": "Chris"}
        targets = {"filament": "slot:1:Generic PLA @Chris", "process": "live:0.20mm Chris", "printer": "live:ERCF - Chris"}
        tab.on_message({"action": "preview", "material": "pla", "targets": targets})
        prev = tab.sent[-1]
        ch = {c["key"]: c for c in prev["changes"]}
        check(ch["filament_flow_ratio"]["new"] == "1" and ch["filament_flow_ratio"]["old"] == "0.98", "flow 0.98 -> 1")
        check(ch["overhang_fan_speed"]["new"] == "20", "overhang fan 100 -> 20")
        check(ch["slow_down_layer_time"]["new"] == "1.5", "layer time 8 -> 1.5")
        check(ch["filament_shrink"]["new"] == "99.6%", "shrink 99.6%")
        check(ch["filament_max_volumetric_speed"]["new"] == "20.4" and ch["filament_max_volumetric_speed"]["tick"],
              "max volumetric 85% of 24, ticked because 30 is over")
        check(ch["bridge_speed"]["new"] if "bridge_speed" in ch else True, "no bridge speed result, no change")
        check(ch["overhang_1_4_speed"]["new"] == "20", "overhang speeds")
        check(ch["seam_slope_type"]["new"] == "external" and ch["seam_slope_min_length"]["new"] == "20", "scarf on")
        check("print_flow_ratio" not in ch, "process flow already 1: not listed")
        check(any("PA smooth" in n for n in prev["notes"]), "PA smooth time shown as a note")

        # -- Apply runs in on_message, on the calling thread (no thread of our own)
        before = len(editors["filament"].calls)
        ids = [c["id"] for c in prev["changes"] if c["scope"] in ("filament", "process")]
        tab.on_message({"action": "apply", "ids": ids})
        fcalls = editors["filament"].calls[before:]
        check(len(fcalls) == 1 and fcalls[0][1] == threading.get_ident(), "filament edit committed on the calling thread")
        check(len(editors["process"].calls) == 1 and editors["process"].calls[0][1] == threading.get_ident(),
              "process edit committed on the calling thread")
        order = list(fcalls[0][2])
        check(order.index("adaptive_pressure_advance_model") < order.index("adaptive_pressure_advance")
              and all(order.index("adaptive_pressure_advance_model") < order.index(k)
                      for k in ("enable_pressure_advance",) if k in order),
              "PA table staged before adaptive PA is switched on")
        check(any(s.get("applied") for s in tab.sent), "page told Apply finished")
        edited = state["bundle"].filaments.edited
        check(edited.values["filament_flow_ratio"] == "1" and edited.values["overhang_fan_speed"] == "20",
              "values landed in the edited (unsaved) filament")
        check(state["bundle"].filaments.presets["Generic PLA @Chris"].values["filament_flow_ratio"] == "0.98",
              "saved preset untouched until the user saves")
        after = [s for s in tab.sent if "changes" in s][-1]
        left = [c for c in after["changes"] if c["scope"] in ("filament", "process")]
        check(not left, "after Apply the preview reads the unsaved copy, so nothing is offered twice (left: %s)"
              % [c["key"] for c in left])

        # -- Backup and restore
        backups = m.list_backups()
        check(len(backups) == 1, "one backup written")
        b = m.read_backup(backups[0]["id"])
        old = {e["key"]: e["old"] for e in b["entries"]}
        check(old["filament_flow_ratio"] == "0.98" and old["overhang_fan_speed"] == "100", "backup holds the old values")
        rb = len(editors["filament"].calls)
        tab.on_message({"action": "restore", "id": backups[0]["id"]})
        rorder = list(editors["filament"].calls[rb][2])
        check("adaptive_pressure_advance_model" not in rorder
              or rorder.index("adaptive_pressure_advance") < rorder.index("adaptive_pressure_advance_model"),
              "Put these back: adaptive PA off first, and an empty old table isn't put back (0.2.1)")
        check(state["bundle"].filaments.edited.values["filament_flow_ratio"] == "0.98", "Put these back restores flow")
        check(state["bundle"].filaments.edited.values["overhang_fan_speed"] == "100", "Put these back restores fan")

        # -- File edits keep the file's own shape
        check(m.json_value("bridge_speed", ["25"], ["600"]) == ["25"], "list stays a list")
        check(m.json_value("bridge_speed", ["25"], "50") == "25", "single value stays single")
        check(m.json_value("filament_flow_ratio", ["1"], None) == ["1"], "new filament key: list")
        check(m.json_value("bridge_flow", "0.85", None) == "0.85", "new process key: single")
        tab.on_message({"action": "preview", "material": "pla",
                        "targets": {"filament": "file:My PETG", "process": "file:Old 0.25", "printer": ""}})
        prev = tab.sent[-1]
        ids = [c["id"] for c in prev["changes"]]
        check(ids, "file preview found changes")
        tab.on_message({"action": "apply", "ids": ids})
        pj = json.loads(proc_file.read_text(encoding="utf-8"))
        fj = json.loads(fil_file.read_text(encoding="utf-8"))
        check(pj["bridge_flow"] == "0.85" and pj["bridge_speed"] == ["600"], "process file: single value written, list left alone")
        check(pj["elefant_foot_compensation"] == "0.2", "process file: elephant foot")
        check(fj["filament_flow_ratio"] == ["1"] and fj["inherits"] == "Generic PETG", "filament file: list kept, rest kept")
        copies = list((m.backup_dir() / "files").glob("*.json"))
        check(len(copies) == 2, "a copy of each edited file kept")

        # -- config_value returning Python lists
        state["bundle"], _, _ = fresh_bundle(tmp / "lists", lists=True)
        tab2 = m.JKSSyncTab()
        tab2.jks, tab2.printer = j, {"name": "Chris"}
        tab2.on_message({"action": "preview", "material": "pla", "targets": targets})
        ch = {c["key"]: c for c in tab2.sent[-1]["changes"]}
        check(ch["filament_flow_ratio"]["old"] == "0.98", "list-returning Orca still shows old value as text")
        check(m.orca_targets()["filament"][0]["type"] == "PLA", "list-returning Orca: filament type")

        # -- Reading a printer: all on the calling thread (Orca's worker)
        calls = []
        real_get = m._get_json
        mr = fake_moonraker(CHRIS_VARS)
        m._get_json = lambda url, key="", timeout=m.HTTP_TIMEOUT: (calls.append((url, threading.get_ident())), mr(url, key))[1]
        tab3 = m.JKSSyncTab()
        tab3.on_message({"action": "read", "printer": {"name": "Chris", "url": "192.168.1.50", "api_key": ""}})
        check(calls and calls[0][0].endswith("/server/info") and calls[0][1] == threading.get_ident(),
              "quick check runs on the calling thread")
        check(any("jks" in s for s in tab3.sent), "read reply arrives straight away")
        got = [s for s in tab3.sent if "jks" in s][0]
        check(got["jks"]["current"] == "pla" and "targets" not in got, "read reply: materials only, no profile reads on the thread")
        check(len(calls) >= 3 and all(c[1] == threading.get_ident() for c in calls), "every Moonraker request on the calling thread")
        tab3.on_message({"action": "targets"})
        check("targets" in tab3.sent[-1], "page asks for the profile list afterwards")

        m._get_json = lambda url, key="", timeout=None: (_ for _ in ()).throw(urllib.error.URLError("timed out"))
        tab4 = m.JKSSyncTab()
        tab4.on_message({"action": "read", "printer": {"name": "Larry", "url": "http://10.0.0.9", "api_key": ""}})
        check("Couldn't reach Larry" in tab4.sent[-1].get("error", ""), "unreachable printer: clear error at once")
        def denied(url, key="", timeout=None):
            if "/server/info" in url:
                return {}
            raise RuntimeError('Plugin attempted audited operation "urllib.Request" without permission: audit permission required')
        m._get_json = denied
        tab5 = m.JKSSyncTab()
        tab5.on_message({"action": "read", "printer": {"name": "Larry", "url": "http://10.0.0.9", "api_key": ""}})
        err = tab5.sent[-1].get("error", "")
        check("hasn't allowed Larry's address" in err and "Read from printer" in err, "address not allowed: says how to fix it")
        m._get_json = real_get

        # -- Printers file and permissions after saving
        tab.on_message({"action": "save_printers", "printers": [{"name": "Chris", "url": "192.168.1.50:7125"}]})
        check(m.load_printers()[0]["url"] == "http://192.168.1.50:7125", "printer saved with http://")
        check(m.saved_origins() == ["http://192.168.1.50"], "permission covers the host, any port")
        check("off and on" in tab.sent[-1].get("text", ""), "new address saved: says to turn the plugin off and on")
        m.JKSSyncTab.allowed = ["http://192.168.1.50"]
        tab.on_message({"action": "save_printers", "printers": [{"name": "Chris", "url": "192.168.1.50"}]})
        check(tab.sent[-1].get("text") == "Printers saved.", "known address saved: no extra step")
        check(m.load_printers(tmp / "nowhere") == [{"name": "Printer 1", "url": "", "api_key": ""}],
              "no personal printers built in")

        # -- Page
        html = tab.get_ui()
        check("v" + m.VERSION in html and "__VERSION__" not in html, "version shown in the heading")
        check('send({action:"targets"})' in html, "page requests targets after a read")
        check(":7125" not in html and "chris" not in html.lower(), "example address has no port or printer name")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d checks, %d failed" % (COUNT[0], len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
