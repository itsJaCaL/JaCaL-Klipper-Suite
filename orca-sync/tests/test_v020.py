"""Tests for what 0.2.0 added, without OrcaSlicer.

    python -I tests/test_v020.py

Reuses the fake OrcaSlicer 2.5.3 API from test_jks_orca_sync.py, plus a fake
orca.host.tools (the newer Orca's plugin tools). The real tools' argument names
aren't published yet, so these checks prove the plugin checks first and falls
back safely, not that a real Orca 2.6 accepts the call.
"""

import importlib.util
import json
import shutil
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("base_tests", HERE / "test_jks_orca_sync.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

FAILS = []
COUNT = [0]


def check(cond, what):
    COUNT[0] += 1
    if not cond:
        FAILS.append(what)
        print("FAIL:", what)


class FakeTools:
    def __init__(self, names=("preset_save", "view_set"), listable=True, fail=None):
        self.names, self.fail, self.calls = list(names), fail, []
        if listable:
            self.list = lambda: [{"name": n} for n in self.names]

    def call(self, name, args):
        self.calls.append((name, dict(args)))
        if self.fail:
            raise RuntimeError(self.fail)
        return {"ok": True}


TARGETS = {"filament": "slot:1:Generic PLA @Chris", "process": "live:0.20mm Chris", "printer": "live:ERCF - Chris"}


def setup(tmp, name):
    root = tmp / name
    storage = root / "orca_plugins" / "JKS_Orca_Sync_any_any.py"
    storage.mkdir(parents=True)
    state = {}
    fake, editors = B.make_fake_orca(state, storage)
    m = B.load_plugin(fake)
    state["bundle"], fil_file, proc_file = B.fresh_bundle(root)
    return m, fake, editors, state


def new_tab(m, jks=None):
    tab = m.JKSSyncTab()
    tab.jks, tab.printer = jks, {"name": "Chris"}
    return tab


def last(tab, key):
    for s in reversed(tab.sent):
        if key in s:
            return s
    return {}


def main():
    tmp = Path(tempfile.mkdtemp(prefix="jks_orca_sync_v020_"))
    try:
        m, fake, editors, state = setup(tmp, "a")
        j = m.parse_jks(dict(B.CHRIS_VARS, jks_cal_done=["hardware", "pid", "scv", "pa"]))

        # -- version
        check(m.VERSION == "0.3.0", "version is 0.3.0")
        src = B.PLUGIN.read_text(encoding="utf-8")
        check('version = "0.3.0"' in src and "(v0.3.0," in src, "version in the header and docstring")
        check("APPDATA" not in src and "AppData" not in src, "never names %APPDATA% itself (only Orca's own data folder)")
        check(str(m.data_dir()).startswith(str(tmp)), "test data folder is the fake one, not the real Orca folder")

        # -- jks_cal_done is read
        check(j["done"] == ["hardware", "pid", "scv", "pa"], "jks_cal_done read as the done list")

        # -- Fix 1: order of staged settings, whatever order they come in
        items = [k for k, _ in m.ordered_items({"adaptive_pressure_advance": "1", "pressure_advance": "0.04",
                                                "enable_pressure_advance": "1",
                                                "adaptive_pressure_advance_model": '"0.04,3.96,3000"'})]
        check(items[0] == "adaptive_pressure_advance_model" and items[-2:] == ["adaptive_pressure_advance", "enable_pressure_advance"],
              "switches ON go after the table (got %s)" % items)
        items = [k for k, _ in m.ordered_items({"adaptive_pressure_advance_model": '"0,0,0"', "adaptive_pressure_advance": "0"})]
        check(items == ["adaptive_pressure_advance", "adaptive_pressure_advance_model"], "switch OFF goes before the table")
        check(m._switch_on("1,1") and not m._switch_on("0,0") and not m._switch_on("false"), "switch on/off read from vectors")
        check(m._empty_apa_model('"0,0,0\\n0,0,0"') and not m._empty_apa_model('"0.04,3.96,3000"'), "empty PA table spotted")

        # -- Fix 1: unticking the table but keeping adaptive PA is stopped before Orca's pop-up
        tab = new_tab(m, j)
        tab.on_message({"action": "preview", "material": "pla", "targets": TARGETS})
        ch = last(tab, "changes")["changes"]
        ids = [c["id"] for c in ch if c["key"] != "adaptive_pressure_advance_model"]
        before = len(editors["filament"].calls)
        tab.on_message({"action": "apply", "ids": ids})
        check("Tick 'Adaptive PA model' too" in tab.sent[-1].get("error", ""), "adaptive PA without its table: clear message")
        check(len(editors["filament"].calls) == before, "nothing written when the table is missing")
        check(m.check_dependencies([{"key": "adaptive_pressure_advance", "new": "1"}], [],
                                   lambda k: '"0.04,3.96,3000"') == "", "adaptive PA alone is fine when a real table is already there")

        # -- Apply with no tools: the save-by-hand note, as before
        ids = [c["id"] for c in ch if c["scope"] in ("filament", "process")]
        tab.on_message({"action": "apply", "ids": ids})
        done = last(tab, "applied")
        check("Save them in Orca" in done.get("text", "") and "2.6" in done.get("text", ""), "no tools: visible save-by-hand note")
        check(done.get("kind") == "warn", "no tools: note shown as a warning")
        check(not m.autosave_support()["ok"], "no tools: auto-save reported as unavailable")

        # -- History was recorded
        h = m.list_history("Generic PLA @Chris")
        check(len(h) == 1 and h[0]["count"] == len(ids), "history entry written per filament profile")
        check(done.get("history_profile") == "Generic PLA @Chris" and done.get("history"), "page gets the history after Apply")
        entry = m.find_history("Generic PLA @Chris", h[0]["id"])
        check(entry["profiles"] == {"filament": "Generic PLA @Chris", "process": "0.20mm Chris"}, "history keeps the profiles")
        check(entry.get("backup") and m.read_backup(entry["backup"]), "history entry points to its backup")

        # -- Auto-save with tools that list preset_save
        tools = FakeTools()
        fake.host.tools = tools
        sup = m.autosave_support()
        check(sup["ok"] and sup["view_set"], "tools with preset_save: auto-save available")
        state["bundle"].filaments.edited = None
        state["bundle"].prints.edited = None
        tab2 = new_tab(m, j)
        tab2.on_message({"action": "preview", "material": "pla", "targets": TARGETS})
        ids = [c["id"] for c in last(tab2, "changes")["changes"] if c["scope"] in ("filament", "process")]
        tab2.on_message({"action": "apply", "ids": ids})
        names = [c[0] for c in tools.calls]
        check(names == ["preset_save", "preset_save"], "one preset_save per changed profile (got %s)" % names)
        fargs = [a for n, a in tools.calls if a.get("type") == "filament"]
        check(fargs and fargs[0] == {"type": "filament", "name": "Generic PLA @Chris", "slot": 1}, "filament save names slot 1")
        check("view_set" not in names, "view_set never called (it would change what the user is looking at)")
        done = last(tab2, "applied")
        check("saved in Orca" in done.get("text", "") and done.get("kind") == "ok", "auto-save success message")
        check(len(m.list_history("Generic PLA @Chris")) == 2, "second Apply adds a second history entry")
        bid = m.list_backups()[0]["id"]
        tools.calls.clear()
        tab2.on_message({"action": "restore", "id": bid})
        check([c[0] for c in tools.calls] == ["preset_save", "preset_save"] and "Saved in Orca" in tab2.sent[-1].get("text", ""),
              "Put these back saves the old values too when auto-save is on")
        check(state["bundle"].filaments.edited.values["filament_flow_ratio"] == "0.98", "Put these back restored flow")

        # -- tools that fail: falls back with Orca's error shown
        fake.host.tools = FakeTools(fail="unknown argument 'slot'")
        state["bundle"].filaments.edited = None
        tab3 = new_tab(m, j)
        tab3.on_message({"action": "preview", "material": "pla", "targets": TARGETS})
        tab3.on_message({"action": "apply", "ids": [c["id"] for c in last(tab3, "changes")["changes"] if c["scope"] == "filament"]})
        done = last(tab3, "applied")
        check("unknown argument 'slot'" in done.get("text", "") and done.get("kind") == "warn", "failed save: Orca's error shown, warning")
        check(state["bundle"].filaments.edited.values["filament_flow_ratio"] == "1", "failed save: the changes are still applied")

        # -- tools without preset_save, tools that can't list, system preset, setting off
        fake.host.tools = FakeTools(names=("view_set",))
        check(not m.autosave_support()["ok"], "tools without preset_save: not available")
        fake.host.tools = FakeTools(listable=False)
        check(m.autosave_support()["ok"], "tools that can't list: tries the save")
        fake.host.tools = types.SimpleNamespace()
        check(not m.autosave_support()["ok"], "host.tools with no call(): not available")
        t4 = FakeTools()
        fake.host.tools = t4
        out = m.autosave_live([("filament", 3, "Generic PETG")])
        check(out["manual"] == ["Generic PETG"] and not t4.calls and "system profile" in out["notes"][0], "system profile never auto-saved")
        tab.on_message({"action": "settings", "settings": {"autosave": False}})
        check(last(tab, "settings")["settings"] == {"autosave": False}, "auto-save can be switched off")
        state["bundle"].filaments.edited = None
        tab5 = new_tab(m, j)
        tab5.on_message({"action": "preview", "material": "pla", "targets": TARGETS})
        tab5.on_message({"action": "apply", "ids": [c["id"] for c in last(tab5, "changes")["changes"] if c["scope"] == "filament"]})
        check(not t4.calls, "auto-save off: no save call")
        tab.on_message({"action": "settings", "settings": {"autosave": True}})
        del fake.host.tools

        # -- History: keep 30, newest first; re-apply
        hroot = tmp / "hist"
        for i in range(35):
            m.add_history("P", {"label": "n%d" % i, "changes": []}, hroot)
        hl = m.list_history("P", hroot)
        check(len(hl) == 30 and hl[0]["label"] == "n34" and hl[-1]["label"] == "n5", "history keeps the newest 30")
        check(len({x["id"] for x in hl}) == 30, "history ids unique within one second")
        first_entry = m.find_history("Generic PLA @Chris", h[0]["id"])
        state["bundle"].filaments.edited = None   # as if the user threw the edits away
        check(state["bundle"].filaments.edited_preset().values["filament_flow_ratio"] == "0.98", "edits gone before re-apply")
        n_backups = len(m.list_backups())
        tab.on_message({"action": "reapply", "profile": "Generic PLA @Chris", "id": first_entry["id"]})
        check(state["bundle"].filaments.edited.values["filament_flow_ratio"] == "1"
              and state["bundle"].filaments.edited.values["overhang_fan_speed"] == "20", "re-apply puts the values back in")
        order = list(editors["filament"].calls[-1][2])
        check(order.index("adaptive_pressure_advance_model") < order.index("adaptive_pressure_advance"),
              "re-apply keeps the PA table before the switch")
        check(len(m.list_backups()) == n_backups + 1, "re-apply writes a backup first")
        check(m.list_history("Generic PLA @Chris")[0]["label"].startswith("Re-applied"), "re-apply is recorded in history")
        state["bundle"].slots = ["My PETG", "Generic PLA @Chris"]
        tab.on_message({"action": "reapply", "profile": "Generic PLA @Chris", "id": first_entry["id"]})
        check(editors["filament"].calls[-1][2] and state["bundle"].filaments.selected == "Generic PLA @Chris",
              "re-apply finds the profile in its new slot")
        state["bundle"].slots = ["My PETG"]
        pla = state["bundle"].filaments.presets["Generic PLA @Chris"]
        pla_file, pla.file = pla.file, ""          # not selected and no saved file: can't be changed
        tab.on_message({"action": "reapply", "profile": "Generic PLA @Chris", "id": first_entry["id"]})
        check("isn't selected" in tab.sent[-1].get("text", "") or "can be changed now" in tab.sent[-1].get("error", ""),
              "re-apply of a profile that isn't selected or saved: skipped with a message")
        check("Generic PLA @Chris" in tab.sent[-1].get("text", ""), "the skipped profile is named")
        pla.file = pla_file
        state["bundle"].slots = ["Generic PLA @Chris", "My PETG"]
        tab.on_message({"action": "reapply", "profile": "Generic PLA @Chris", "id": "nope"})
        check("gone" in tab.sent[-1].get("error", ""), "unknown history entry: clear error")

        # -- "What's wrong?" picker
        rec = m.recommend(["stringing", "corners"], j, "pla")
        keys = [r["key"] for r in rec]
        check(keys == ["temp", "pa", "retract", "retract_speed", "apa", "scv"], "picker: JKS order, each once (got %s)" % keys)
        check(all(r["fixes"] and r["macro"].startswith("_JKS_CAL_") and r["menu"].startswith("JKS_CALIBRATE") for r in rec),
              "every recommendation has a fixes line, macro and menu path")
        d = {r["key"]: r["done"] for r in rec}
        check(d["pa"] and d["apa"] and d["scv"] and not d["temp"] and not d["retract"], "picker marks which have a result")
        r2 = m.recommend(["extrusion", "fast"], None, "")
        check([r["key"] for r in r2] == ["temp", "max_flow", "flow", "apa"], "poor extrusion + fast prints")
        check(next(r for r in r2 if r["key"] == "max_flow")["for"] == ["Poor extrusion", "Fast prints failing"],
              "a test needed for two problems says both")
        check([r["key"] for r in m.recommend(["layers"])] == ["temp", "min_layer", "overhang"], "layer problems")
        check([r["key"] for r in m.recommend(["size"])] == ["flow", "diameter", "dims"], "wrong size")
        check(m.recommend(["nonsense"]) == [], "unknown symptom ignored")
        check(len(m.SYMPTOMS) == 6, "six symptoms offered")
        jks_dir = B.PLUGIN.parent.parent / "JaCaL Klipper Suite" / "jks"
        if not jks_dir.is_dir():
            jks_dir = B.PLUGIN.parent.parent / "jks"    # inside the JKS folder itself
        if jks_dir.is_dir():
            cfg = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in jks_dir.rglob("*.cfg"))
            missing = [s["macro"] for s in m.CAL_STEPS if "[gcode_macro %s]" % s["macro"] not in cfg]
            check(not missing, "every recommended macro exists in JKS (missing: %s)" % missing)
        else:
            print("NOTE: JKS folder not found, macro names not cross-checked")
        tabx = new_tab(m, j)
        tabx.on_message({"action": "advise", "symptoms": ["corners"], "material": "pla"})
        check([a["key"] for a in last(tabx, "advice")["advice"]] == ["pa", "apa", "scv"], "advise message answers")
        for bad in ("/printer/gcode/script", "print/start", "printer/print", "SET_PRESSURE_ADVANCE", "G28"):
            check(bad not in src, "plugin never sends motion or G-code (%s)" % bad)

        # -- PA re-check after a flow change
        seen, e = m.track_seen({}, "Chris", "pla", {"pa": 0.04, "flow": 0.90})
        check(m.pa_recheck(e) == "", "first read: no warning (no history yet)")
        seen, e = m.track_seen(seen, "Chris", "pla", {"pa": 0.04, "flow": 0.92})
        check(m.pa_recheck(e) == "", "flow moved 0.02: no warning")
        seen, e = m.track_seen(seen, "Chris", "pla", {"pa": 0.04, "flow": 0.93})
        check("from 90% to 93%" in m.pa_recheck(e), "flow moved 0.03: suggests re-checking PA")
        seen, e = m.track_seen(seen, "Chris", "pla", {"pa": 0.035, "flow": 0.93})
        check(m.pa_recheck(e) == "" and e["flow_at_pa"] == 0.93, "PA re-measured: warning clears")
        seen, e = m.track_seen(seen, "Chris", "pla", {"pa": 0.035, "flow": 0.89})
        check(m.pa_recheck(e) != "", "flow down 0.04: warning again")
        seen, e = m.track_seen({}, "Larry", "petg", {"pa": 0.05})
        seen, e = m.track_seen(seen, "Larry", "petg", {"pa": 0.05, "flow": 0.95})
        check("from 100% to 95%" in m.pa_recheck(e), "PA measured before any flow result (100%): flow 95% suggests re-check")
        check(set(seen) == {"Larry|petg"}, "kept per printer and material")
        seen, e = m.track_seen({}, "X", "abs", {"flow": 0.95})
        check(m.pa_recheck(e) == "" and e["flow_at_pa"] is None, "no PA result: nothing to re-check")

        # -- Read: remembers PA/flow and warns on the next read
        real_get = m._get_json
        vars1 = dict(B.CHRIS_VARS)
        m._get_json = lambda url, key="", timeout=None: B.fake_moonraker(vars1)(url, key)
        tr = m.JKSSyncTab()
        tr.on_message({"action": "read", "printer": {"name": "Chris", "url": "192.168.1.50"}})
        check(last(tr, "jks").get("kind") == "ok" and not last(tr, "jks")["jks"]["rechecks"], "first read: no re-check")
        vars1["jks_cal_pla_flow"] = 0.95
        tr.on_message({"action": "read", "printer": {"name": "Chris", "url": "192.168.1.50"}})
        got = last(tr, "jks")
        check(got.get("kind") == "warn" and "Pressure advance again" in got.get("text", ""), "flow 90% -> 95%: read warns to re-check PA")
        tr.on_message({"action": "preview", "material": "pla", "targets": TARGETS})
        check("since pressure advance was measured" in last(tr, "changes")["notes"][0], "preview notes lead with the PA re-check")

        # -- Session progress
        tr.on_message({"action": "session_start", "steps": ["scv", "pa", "flow", "temp"], "material": "pla"})
        v = last(tr, "session")["session"]
        check([s["key"] for s in v["steps"]] == ["temp", "pa", "flow", "scv"], "session steps in JKS order")
        check(v["done"] == 0 and v["steps"][0]["state"] == "next" and v["steps"][1]["state"] == "todo",
              "old results don't count: first step is next")
        check(v["recheck"] and v["total"] == 4, "session shows the PA re-check")
        tr.on_message({"action": "session_mark", "key": "temp", "done": True})
        v = last(tr, "session")["session"]
        check(v["steps"][0]["state"] == "done" and v["steps"][1]["state"] == "next" and v["done"] == 1, "mark done by hand")
        vars1["jks_cal_pla_pa"] = 0.038
        tr.on_message({"action": "read", "printer": {"name": "Chris", "url": "192.168.1.50"}})
        v = last(tr, "session")["session"]
        check(v["steps"][1]["state"] == "done" and v["steps"][1]["auto"], "new PA result ticks the PA step off")
        check(v["recheck"] == "", "PA re-measured: re-check gone from the session")
        check(v["steps"][2]["state"] == "next", "flow is next")
        tr.on_message({"action": "session_mark", "key": "temp", "done": False})
        check(last(tr, "session")["session"]["steps"][0]["state"] == "next", "untick a step")
        th = m.JKSSyncTab()
        th.on_message({"action": "hello"})
        hv = last(th, "session")["session"]
        check(hv and hv["total"] == 4 and not hv["have_results"], "session survives a restart (read again for results)")
        check(last(th, "symptoms")["symptoms"] and "autosave" in last(th, "autosave"), "hello sends symptoms and auto-save state")
        tr.on_message({"action": "session_end"})
        check(last(tr, "session")["session"] is None and m.load_session() is None, "end session")
        tr.on_message({"action": "session_start", "steps": [], "material": "pla"})
        check("at least one" in tr.sent[-1].get("error", ""), "empty session refused")

        # -- Fix 2: a second printer added after load
        def denied(url, key="", timeout=None):
            raise RuntimeError('Plugin attempted audited operation "urllib.Request" without permission: audit permission required')
        m._get_json = denied
        m.save_printers([{"name": "Chris", "url": "192.168.1.50"}])
        m.JKSSyncTab.allowed = ["http://192.168.1.50"]
        tp = m.JKSSyncTab()
        both = [{"name": "Chris", "url": "192.168.1.50"}, {"name": "Larry", "url": "10.0.0.9"}]
        tp.on_message({"action": "read", "printer": both[1], "printers": both})
        err = tp.sent[-1].get("error", "")
        check("hasn't allowed Larry's address" in err and "Read from printer" in err, "second printer: says how to allow it")
        check(m.saved_origins() == ["http://192.168.1.50", "http://10.0.0.9"], "second printer saved for the next load")
        fake.perms.clear()
        plugin_cls = [c for c in fake.registered if hasattr(c, "register_capabilities")][0]
        plugin_cls().register_capabilities()
        check(fake.perms.get("network_http") == ["http://192.168.1.50", "http://10.0.0.9"],
              "after turning the plugin off and on, both addresses are asked for at load")
        check("threading" not in fake.perms, "still asks for no threads")
        m._get_json = real_get

        # -- page
        html = new_tab(m).get_ui()
        for bit in ("What's wrong?", 'id="autosave"', 'id="scard"', 'id="sstop"', "History", "v0.3.0", "JKS_CALIBRATE"):
            check(bit in html, "page has %s" % bit)
        check('id="send"' not in html, "no element id clashes with the send() function")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d checks, %d failed" % (COUNT[0], len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
