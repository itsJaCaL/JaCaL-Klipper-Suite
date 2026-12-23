"""The JKS page: calibration results, their history and the next step, as one small web page.

JKS Engine serves it when jks_engine.cfg has page_port (Mainsail shows it in its side menu, see
tools/jks_mainsail.py --only page). It only ever reads. It can't start, stop or change anything.

Standard library only, Python 3.7 or newer, like the rest of Engine.
"""
import asyncio
import json
import re
import urllib.parse

# key: (what to call it, unit, times). A test's result key, as _JKS_SAVE_CALIBRATION saves it.
KEYS = {
    'temp': ('Nozzle temperature', '\u00b0C', 1), 'temp_offset': ('Temperature offset', '\u00b0C', 1),
    'max_flow': ('Max flow', 'mm\u00b3/s', 1), 'pa': ('Pressure advance', '', 1),
    'pa_smooth': ('PA smooth time', 's', 1), 'flow': ('Flow', '%', 100),
    'retract': ('Retraction', 'mm', 1), 'retract_speed': ('Retraction speed', 'mm/s', 1),
    'bridge_flow': ('Bridge flow', '%', 100), 'bridge_speed': ('Bridge speed', 'mm/s', 1),
    'overhang_fan': ('Overhang fan', '%', 1), 'fan_cap': ('Fan limit', '', 1),
    'min_layer_time': ('Minimum layer time', 's', 1), 'shrink': ('Shrinkage XY', '%', 1),
    'shrink_z': ('Shrinkage Z', '%', 1), 'elephant_foot': ('Elephant foot', 'mm', 1),
    'hole_comp': ('Hole compensation', 'mm', 1), 'contour_comp': ('Contour compensation', 'mm', 1),
    'ironing_flow': ('Ironing flow', '%', 1), 'diameter': ('Filament diameter', 'mm', 1),
    'soak': ('Heat soak', 'min', 1), 'safc': ('Small area flow', '', 1),
    'scarf_len': ('Scarf length', 'mm', 1), 'scarf_flow': ('Scarf flow', '', 1), 'fit': ('Fit gap per side', 'mm', 1),
}
# the numbered steps of JKS_CALIBRATE, in its order
STEPS = [('hardware', '1. Hardware check'), ('pid', '2. Heater tuning (PID)'), ('extruder', '3. Extruder'),
         ('level', '4. Level the bed'), ('z_offset', '5. Z offset'), ('twist', '6. Axis twist'),
         ('shaper', '7. Input shaper'), ('speed', '8. Max speed and acceleration'), ('skew', '9. Skew'),
         ('dry', 'Dry the filament first'), ('temp', '10. Temperature tower'), ('max_flow', '11. Max flow'),
         ('pa', '12. Pressure advance'), ('flow', '13. Flow'), ('retract', '14. Retraction'), ('bridge', '15. Bridging')]
MATERIAL_STEPS = ('dry', 'temp', 'max_flow', 'pa', 'flow', 'retract', 'bridge')
NOT_RESULTS = ('jks_cal_done', 'jks_cal_pending')


def split_var(var):
    """jks_cal_petg_cf_retract_speed -> ('PETG-CF', 'retract_speed'), or None if it is no result."""
    if not var.startswith('jks_cal_') or var in NOT_RESULTS:
        return None
    rest = var[len('jks_cal_'):]
    for key in sorted(KEYS, key=len, reverse=True):
        if rest.endswith('_' + key):
            return rest[:-len(key) - 1].upper().replace('_', '-'), key
    return None


def number(v):
    return ('%.4f' % v).rstrip('0').rstrip('.') if isinstance(v, float) else str(v)


def shown(key, v):
    """The value as a person reads it: 0.9 flow is 90 %."""
    _, unit, times = KEYS[key]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = number(float(v) * times)
    return ('%s %s' % (v, unit)).strip()


def changes(known, variables):
    """What is new or different: [(var, material, key, value, old)], and updates known."""
    out = []
    for var in sorted(variables):
        got = split_var(var)
        if got and known.get(var) != variables[var]:
            out.append((var, got[0], got[1], variables[var], known.get(var)))
            known[var] = variables[var]
    return out


def read_history(path):
    """The saved records, oldest first. A line cut off by a power loss is skipped."""
    out = []
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and split_var(str(rec.get('var', ''))) and 'v' in rec:
                    out.append(rec)
    except OSError:
        pass
    return out


def model(name, variables, cal, history, state=''):
    """Everything the page shows, as plain data. cal: the _JKS_CAL macro's variables."""
    v = variables or {}
    cal = cal or {}
    mat = str(v.get('jks_material') or 'PLA').upper()
    since = {}
    for r in history:
        since[r['var']] = None if r.get('first') else r.get('t')
    mats = {}
    for var in v:
        got = split_var(var)
        if got:
            mats.setdefault(got[0], {})[got[1]] = {'text': shown(got[1], v[var]), 'since': since.get(var)}
    done = set(v.get('jks_cal_done') or [])
    done.discard('dry')
    if mat in (v.get('jks_dry_done') or []):
        done.add('dry')
    # _JKS_CAL.machine lists the machine steps this printer can do
    order = [k for k in cal.get('machine') or [] if k not in MATERIAL_STEPS] + list(MATERIAL_STEPS)
    nxt = next((k for k in order if k not in done), '') if cal else ''
    pend = v.get('jks_cal_pending') or {}
    printer = []
    use = v.get('jks_speed_use') or {}
    if use:
        printer.append(['Speed and acceleration in use', '%s mm/s, %s mm/s\u00b2' % (number(use.get('v', '?')), number(use.get('a', '?')))])
    sh = v.get('jks_shaper_auto') or {}
    if sh:
        printer.append(['Input shaper', ', '.join('%s %s' % (a.upper(), sh[a]) for a in ('x', 'y') if sh.get(a)) or '?'])
        if sh.get('accel'):
            printer.append(['Highest acceleration the shaper allows', '%s mm/s\u00b2' % number(sh['accel'])])
    if v.get('jks_scv'):
        printer.append(['Corner speed', '%s mm/s' % number(v['jks_scv'])])
    if v.get('jks_nozzle'):
        printer.append(['Nozzle', ('%s mm %s' % (number(v['jks_nozzle']), str(v.get('jks_nozzle_type') or '').replace('_', ' '))).strip()])
    if v.get('jks_plate'):
        printer.append(['Plate', str(v['jks_plate'])])
    keys = [k for k in KEYS if any(k in m for m in mats.values())]
    return {
        'name': name, 'state': state, 'material': mat, 'jks': bool(cal),
        'steps': [{'key': k, 'label': lab, 'done': k in done, 'next': k == nxt, 'here': k in order,
                   'material': k in MATERIAL_STEPS} for k, lab in STEPS],
        'next': dict(STEPS).get(nxt, ''),
        'pending': (cal.get('names') or {}).get(pend.get('test'), pend.get('test', '')) if pend else '',
        'keys': [[k, KEYS[k][0]] for k in keys],
        'materials': [{'name': m, 'loaded': m == mat, 'values': mats[m]} for m in sorted(mats)],
        'printer': printer,
        'history': [{'t': r.get('t'), 'first': bool(r.get('first')), 'material': split_var(r['var'])[0],
                     'what': KEYS[split_var(r['var'])[1]][0], 'value': shown(split_var(r['var'])[1], r['v']),
                     'old': None if r.get('old') is None else shown(split_var(r['var'])[1], r['old'])}
                    for r in reversed(history[-300:])],
    }


HTML = r'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JKS</title><style>
:root{--pink:#ff2e93;--green:#3dff7a;--bg:#0b0b0d;--card:#16161a;--line:#2c2c33;--text:#ececf0;--dim:#a2a2ad}
*{box-sizing:border-box}body{margin:0;padding:16px;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,Roboto,sans-serif}
main{max-width:1200px;margin:auto;display:grid;gap:16px;grid-template-columns:repeat(12,1fr)}
section{background:var(--card);border:1px solid var(--line);border-radius:6px;grid-column:span 12;min-width:0}
h2{font-size:15px;font-weight:600;margin:0;padding:10px 16px;border-bottom:1px solid #ff2e9355}
.in{padding:12px 16px}.dim{color:var(--dim)}p{margin:0 0 8px}
#next{border-color:var(--pink)}#next b{font-size:20px;display:block}code{background:#26262d;padding:2px 6px;border-radius:4px}
ol{list-style:none;margin:0;padding:8px 16px 12px}li{padding:4px 0 4px 26px;position:relative}
li:before{content:"";position:absolute;left:2px;top:9px;width:12px;height:12px;border:2px solid #666672;border-radius:50%}
li.done:before{border-color:var(--green);background:var(--green)}li.next{font-weight:600}li.next:before{border-color:var(--pink)}
li.off{color:var(--dim)}li small{color:var(--dim);font-weight:400;margin-left:6px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px 16px;border-top:1px solid var(--line);white-space:nowrap}
tr:first-child th,tr:first-child td{border-top:0}th{font-weight:600}thead th{color:var(--dim);font-weight:500}td{font-variant-numeric:tabular-nums}
#ptab td{white-space:normal;vertical-align:top}.now{color:var(--green)}nav{grid-column:span 12;display:flex;gap:8px;flex-wrap:wrap}nav a{color:var(--text);text-decoration:none;border:1px solid var(--line);border-radius:6px;padding:6px 14px}
nav a.on{border-color:var(--pink)}#msg{grid-column:span 12;color:var(--dim)}[hidden]{display:none!important}
a:focus-visible{outline:2px solid var(--green)}
@media(min-width:900px){#steps,#printer{grid-column:span 4}#results{grid-column:span 8}#left{grid-column:span 4;display:grid;gap:16px;align-content:start}#right{grid-column:span 8;display:grid;gap:16px;align-content:start;min-width:0}}
@media(max-width:899px){#left,#right{grid-column:span 12;display:grid;gap:16px;min-width:0}}
</style></head><body><main>
<nav id="nav" hidden></nav><div id="msg" role="status">Loading...</div>
<section id="next" hidden><h2>Next step</h2><div class="in"><b id="nx"></b><span class="dim" id="how"></span></div></section>
<div id="left"><section id="stepbox" hidden><h2>Calibration steps</h2><ol id="list"></ol></section>
<section id="pbox" hidden><h2>This printer</h2><table id="ptab"></table></section></div>
<div id="right"><section id="rbox" hidden><h2>Results per material</h2><div class="scroll"><table id="rtab"></table></div></section>
<section id="hbox" hidden><h2>History</h2><div class="scroll"><table id="htab"></table></div></section></div>
</main><script>
"use strict";
const $=i=>document.getElementById(i);
const el=(t,x,c)=>{const e=document.createElement(t);if(x!=null)e.textContent=x;if(c)e.className=c;return e};
const row=(t,cells)=>{const r=el("tr");cells.forEach(c=>r.append(c));t.append(r)};
const day=t=>t?new Date(t*1000).toLocaleDateString(undefined,{day:"numeric",month:"short",year:"numeric"}):"";
const me=decodeURIComponent(location.pathname.split("/")[1]||"");
let last="";
function draw(d){
 $("msg").hidden=true;
 if(!d.jks){$("msg").hidden=false;$("msg").textContent=d.state=="ready"?"JKS is not on this printer yet, or Klipper has not finished starting.":"Klipper is not running, so there is nothing to read yet."}
 else if(d.state!="ready"){$("msg").hidden=false;$("msg").textContent="Klipper is not running. This is what it was before it stopped."}
 $("next").hidden=$("stepbox").hidden=!d.jks;
 if(d.pending){$("nx").textContent="Pick the result of your "+d.pending+" test";$("how").textContent="Open JKS_CALIBRATE and press Pick result."}
 else if(d.next){$("nx").textContent=d.next;$("how").textContent="Open JKS_CALIBRATE: it is the button marked next. Material steps use "+d.material+"."}
 else{$("nx").textContent="Everything is done";$("how").textContent="Run a material step again when you change filament brand."}
 $("list").textContent="";
 d.steps.forEach(s=>{const l=el("li",s.label+(s.material?" ("+d.material+")":""),(s.done?"done ":"")+(s.next?"next ":"")+(s.here?"":"off"));
  l.append(el("small",s.done?"done":s.next?"next":s.here?"":"not set up"));$("list").append(l)});
 $("pbox").hidden=!d.printer.length;$("ptab").textContent="";
 d.printer.forEach(p=>row($("ptab"),[el("td",p[0],"dim"),el("td",p[1])]));
 $("rbox").hidden=!d.jks;$("rtab").textContent="";
 if(d.materials.length){const h=el("thead");$("rtab").append(h);const b=el("tbody");$("rtab").append(b);
  row(h,[el("th","")].concat(d.materials.map(m=>el("th",m.name+(m.loaded?" (loaded)":""),m.loaded?"now":""))));
  d.keys.forEach(k=>row(b,[el("th",k[1])].concat(d.materials.map(m=>{const v=m.values[k[0]];const c=el("td",v?v.text:"-",v?"":"dim");if(v&&v.since)c.title="Saved "+day(v.since);return c}))))}
 else row($("rtab"),[el("td","No results yet. Each calibration test you finish shows up here.","dim")]);
 $("hbox").hidden=!d.history.length;$("htab").textContent="";
 d.history.forEach(h=>row($("htab"),[el("td",h.first?"before JKS Engine kept dates":day(h.t),"dim"),el("td",h.material),el("td",h.what),el("td",h.old==null?h.value:h.old+" \u2192 "+h.value)]))
}
async function tick(){
 try{const p=await(await fetch("/printers.json")).json();const n=me||p.printers[0];
  $("nav").hidden=p.printers.length<2;$("nav").textContent="";
  p.printers.forEach(x=>{const a=el("a",x,x==n?"on":"");a.href="/"+encodeURIComponent(x);if(x==n)a.setAttribute("aria-current","page");$("nav").append(a)});
  const r=await fetch("/data/"+encodeURIComponent(n)+".json");if(!r.ok)throw 0;
  const t=await r.text();if(t!=last||!$("msg").hidden){last=t;draw(JSON.parse(t))}
 }catch(e){last="";$("msg").hidden=false;$("msg").textContent="JKS Engine is not answering. Trying again..."}
}
tick();setInterval(()=>{if(!document.hidden)tick()},10000);
</script></body></html>
'''
CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'"


async def answer(path, sessions):
    """(status, content type, body) for one GET."""
    by_name = {s.name: s for s in sessions}
    path = urllib.parse.unquote(path.split('?')[0])
    if path == '/printers.json':
        return 200, 'application/json', json.dumps({'jks_page': 1, 'printers': list(by_name)})
    mo = re.match(r'^/data/(.+)\.json$', path)
    if mo and mo.group(1) in by_name:
        return 200, 'application/json', json.dumps(await by_name[mo.group(1)].page_model())
    if path == '/' or path[1:] in by_name:
        return 200, 'text/html; charset=utf-8', HTML
    return 404, 'text/plain; charset=utf-8', 'Not here.'


async def serve(sessions, port, log, host=None):
    """Start the page. Returns the server, or None when the port is taken."""
    async def client(reader, writer):
        try:
            head = (await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 10)).decode('latin-1')
            method, path = (head.split('\r\n')[0].split(' ') + ['', ''])[:2]
            if method in ('GET', 'HEAD'):
                status, ctype, body = await answer(path, sessions)
            else:
                status, ctype, body = 405, 'text/plain; charset=utf-8', 'This page only shows things.'
            raw = body.encode('utf-8')
            writer.write(('HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: no-store\r\n'
                          'X-Content-Type-Options: nosniff\r\nContent-Security-Policy: %s\r\nConnection: close\r\n\r\n'
                          % (status, {200: 'OK', 404: 'Not Found', 405: 'Method Not Allowed'}[status], ctype, len(raw), CSP)).encode()
                         + (raw if method != 'HEAD' else b''))
            await asyncio.wait_for(writer.drain(), 10)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, OSError):
            pass
        except Exception as e:
            log('page', 'error: %r' % (e,))
        finally:
            writer.close()
    try:
        srv = await asyncio.start_server(client, host, port, limit=16384)
    except OSError as e:
        log('page', "can't open port %s for the JKS page (%s). Change page_port in jks_engine.cfg." % (port, e))
        return None
    log('page', 'the JKS page is on port %d' % port)
    return srv
