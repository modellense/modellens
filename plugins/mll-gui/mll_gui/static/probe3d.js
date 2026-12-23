// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Filip Palian
// mll-gui 0.52.0 (plan): the 3D probe skin of New analysis
// (Endpoint and Probe all). A picture of the same flow as the Classic form: it holds the choices, newanalysis.js plans,
// confirms, runs and stops them, and the job's own progress lines (`mll probe -v`) move the picture. Nothing here talks
// to the server or decides what is sent, and nothing shown is made up: counts come from the plan and the job.
//
// Hand-written WebGL 1, no library, no asset. The digits running over a model during a run are decoration.
// The one script with a frame loop (requestAnimationFrame: a recorded exception, tests/test_v0520_skins.py): it runs only
// while the view is on screen, a hold is timed by it, and there are no timers. Without WebGL the page stays Classic.
"use strict";
(function (root) {
const M = root.MLL = root.MLL || {};

/* ---------------------------------------------------------------- DOM-free parts (node tests) */
/* which part of the picture a plan stage belongs to */
function stageKind(name) {
  const n = String(name || "");
  if (/^keyless|^listing paths \(no key\)|^anonymous/.test(n)) return "anon";
  if (/^host details|^rdap|^dns/.test(n)) return "host";
  if (/^guardrails/.test(n)) return "guard";
  if (/^custom prompts/.test(n)) return "prompts";
  if (/^media/.test(n)) return "media";
  return "core";
}
function stageLabel(name) {
  const n = String(name || ""), set = /^custom prompts ([^@]+)/.exec(n), t = set ? "prompt set " + set[1] : n.replace(/^guardrails:(\d)$/, "guardrails, level $1");
  return t.charAt(0).toUpperCase() + t.slice(1);
}
/* [label, min, max (null = no upper bound), kind, name] a stage of the plan's first target */
function planStages(doc) {
  const t = doc && Array.isArray(doc.targets) ? doc.targets[0] : null;
  return ((t && t.stages) || []).map((s) => [stageLabel(s.name), Number(s.requests_min) || 0,
    s.requests_max === null || s.requests_max === undefined ? null : Number(s.requests_max) || 0, stageKind(s.name), String(s.name)]);
}
const bareHost = (h) => String(h || "").replace(/[[\]]/g, "").toLowerCase();
/* one progress line of `mll probe -v`: {kind: "stage", i, n, name, host} | {kind: "request", host} | {kind: "done", sent} |
   {kind: "row", ok, url} | null. A `[host]` prefix is there only when several hosts run side by side. */
function readLine(text) {
  let s = String(text || ""), host = null;
  const p = /^\[([^\]\s/]+(?:\]:\d+)?)\] (?=\[\d+\/\d+\] | {2}\S)/.exec(s);
  if (p) { host = bareHost(p[1]); s = s.slice(p[0].length); }
  let m = /^\[(\d+)\/(\d+)\] (.*)$/.exec(s);
  if (m) return { kind: "stage", i: Number(m[1]), n: Number(m[2]), name: m[3].replace(/ \([^()]*\)$/, ""), host };
  if (/^ {2}[A-Z]{3,9} \S/.test(s)) return { kind: "request", host };
  m = /^probe: (?:done, |stopped after )(\d+) HTTP request/.exec(s);
  if (m) return { kind: "done", sent: Number(m[1]) };
  m = /^\d+\/\d+ {2}\S+ {2}(ok|error|not served) {2}(\S+)/.exec(s);       // a stopped or not run target is not finished
  if (m) return { kind: "row", ok: m[1] === "ok", url: m[2] };
  return null;
}
/* the index of a stage by its name, from the current one on (a stage never runs twice); -1 when the plan lacks it */
function stageAt(stages, name, from) {
  for (let i = Math.max(0, from || 0); i < stages.length; i++) if (stages[i][4] === name) return i;
  return -1;
}
const span = (a, b) => (b === null || b === undefined ? a + "+" : a === b ? String(a) : a + "–" + b);
/* an origin of the key hosts as the parts name it: the host, `:port` only when not the scheme's own */
function originHost(origin) {
  const m = /^(\w+):\/\/(.+?):(\d+)$/.exec(String(origin || ""));
  if (!m) return bareHost(origin);
  return bareHost(m[2]) + (Number(m[3]) === (m[1] === "https" ? 443 : 80) ? "" : ":" + m[3]);
}
/* the host of a finished row's URL, named as the parts name it (a scheme's own port is left out) */
function rowHost(url) {
  const m = /^(https?):\/\/(\[[^\]]*\]|[^/?#:]*)(?::(\d+))?/i.exec(String(url || ""));
  if (!m) return "";
  return originHost(m[1].toLowerCase() + "://" + m[2] + ":" + (m[3] || (m[1].toLowerCase() === "https" ? 443 : 80)));
}
/* every host of every part, once: a host's lines may be spread over several parts (of 256 lines each), and may be sent in
   more than one API style. `by` = its lines in each part; the counts stay whole */
function allSites(parts, keyHosts) {
  const offers = new Map((keyHosts || []).map((h) => [originHost(h.origin), h.origin])), seen = new Map();
  for (const p of parts || []) for (const h of Array.isArray(p && p.hosts) ? p.hosts : []) {
    const id = bareHost(h.host), n = Number(h.lines) || 0;
    if (!seen.has(id)) seen.set(id, { id, name: String(h.host), lines: 0, by: {}, origin: offers.get(id) || null, key: false, done: 0, cur: 0, begun: 0, rows: 0, el: null });
    const s = seen.get(id);
    s.lines += n; s.by[p.n] = (s.by[p.n] || 0) + n;
    if (p.kind === "keyed") s.key = true;
  }
  return [...seen.values()].sort((a, b) => b.lines - a.lines || (a.name < b.name ? -1 : 1));
}
/* how many of a host's targets are finished: those of the parts that ended, and in the part at work a new target begins
   when the one before it ended */
function finished(h, over) { return over ? h.lines : Math.min(h.lines, h.done + Math.min(h.cur, Math.max(h.begun - 1, h.rows, 0))); }
/* a place in one picture for every target of every host: hosts [{n, name}], most targets first; area [x0, y0, x1, y1].
   The models are as large as the area allows. A name is written where it fits under its host; every host has one when
   there are few. Past `cap` models one stands for `per` targets. */
function packHosts(hosts, area, cap, font) {
  const [X0, Y0, X1, Y1] = area, W = X1 - X0, H = Y1 - Y0, total = hosts.reduce((a, h) => a + Math.max(1, h.n), 0);
  let per = 1;
  while (hosts.reduce((a, h) => a + Math.max(1, Math.ceil(h.n / per)), 0) > cap && per < 1e6) per++;
  const cnt = hosts.map((h) => Math.max(1, Math.ceil(h.n / per)));
  const attempt = (p, all) => {
    const q = p / 2, C = Math.floor(W / q), R = Math.floor(H / q), occ = new Uint8Array(C * R), from = {}, out = [];
    const textRows = Math.ceil(font * 1.5 / q), gap = Math.max(1, Math.ceil(5 / q));
    for (let i = 0; i < hosts.length; i++) {
      const n = cnt[i], w = Math.min(Math.floor(C / 2), Math.ceil(Math.sqrt(n * 1.5))), h = Math.ceil(n / w);
      const want = Math.min(hosts[i].name.length, 24) * font * 0.62 + 10, named = all || (w * p >= Math.min(want, 96) && n > 3);
      const bw = Math.max(2 * w, all ? Math.ceil(want / q) : 0) + gap, bh = 2 * h + (named ? textRows : 0) + gap, key = bw + "x" + bh;
      let at = -1;
      for (let c = from[key] || 0; c < C * R && at < 0; c++) {
        const x = c % C, y = (c / C) | 0;
        if (y + bh > R) break;
        if (x + bw > C || occ[c]) continue;
        let ok = true;
        for (let yy = y; yy < y + bh && ok; yy++) for (let xx = x; xx < x + bw; xx++) if (occ[yy * C + xx]) { ok = false; break; }
        if (ok) at = c;
      }
      if (at < 0) return null;
      from[key] = at + bw;
      const x = at % C, y = (at / C) | 0;
      for (let yy = y; yy < y + bh; yy++) occ.fill(1, yy * C + x, yy * C + x + bw);
      out.push({ x: x + (bw - gap - 2 * w) / 2, y, w, h, bw: bw - gap, named });
    }
    return { q, out };
  };
  let got = null, p = 0;
  if (hosts.length <= 24) for (p = 84; p >= 24 && !got; p *= 0.95) got = attempt(p, true);
  if (!got) for (p = Math.min(48, Math.sqrt(W * H / Math.max(1, total / per)) * 1.05); p > 1 && !got; p *= 0.97) got = attempt(p, false);
  if (!got) return { per, pitch: 1, size: 1, blocks: [], first: [], cnt: [], box: [], named: [] };
  const q = got.q, u = Math.max(...got.out.map((o) => Math.max(o.x + 2 * o.w, o.x + o.w + o.bw / 2))), v = Math.max(...got.out.map((o) => o.y + 2 * o.h));
  const ox = X0 + (W - u * q) / 2, oy = Y0 + Math.max(0, (H - v * q) / 2 - font), blocks = [], first = [];
  got.out.forEach((o, i) => {
    first.push(blocks.length);
    for (let k = 0; k < cnt[i]; k++) blocks.push([ox + (o.x + 1 + 2 * (k % o.w)) * q, oy + (o.y + 1 + 2 * Math.floor(k / o.w)) * q, i]);
  });
  return { per, pitch: 2 * q, size: 2 * q * 0.84, blocks, first, cnt, named: got.out.map((o) => (o.named ? Math.max(o.bw, 2 * o.w) * q : 0)),
           box: got.out.map((o) => [ox + o.x * q, oy + o.y * q, ox + (o.x + 2 * o.w) * q, oy + (o.y + 2 * o.h) * q]) };
}
/* the probe options the choices stand for (newanalysis.js endpointValues) */
function choices(s) {
  const f = { base_url: String(s.url || "").trim(), model: String(s.model || "").trim(), verbose: true };
  if (!s.auth) { f.no_key = true; return f; }
  if (s.guard !== 1) f.guardrail_level = String(s.guard);
  const m = [["img", "image-in"], ["ain", "audio-in"], ["aout", "audio-out"]].filter((x) => s[x[0]]).map((x) => x[1]);
  if (m.length) f.media_names = m.join(",");
  if (s.prompts) f.prompts = s.prompts;
  return f;
}

/* ---------------------------------------------------------------- the view (one a page: it is kept and shown again) */
/* the shape of the picture, clockwise from the top left: cut corners, a step in the middle of the top edge, and in the wide
   picture two long cuts at the bottom that follow the controller. w, h in px; the picture is 1320 by 1000 units, fitted */
function edgeOf(w, h, tall) {
  const c = tall ? 18 : 26, m = w / 2, s = Math.min(tall ? w * 0.17 : 130, m - c - 30), t = tall ? 7 : 10;
  const top = [[c, 0], [m - s - t, 0], [m - s, t], [m + s, t], [m + s + t, 0], [w - c, 0], [w, c]];
  const bx = tall ? c : Math.max(c, m - 480 * Math.min(w / 1320, h / 1000)), by = tall ? c : Math.min(h * 0.36, Math.max(c, bx * 0.75));
  return [...top, [w, h - by], [w - bx, h], [bx, h], [0, h - by], [0, c]];
}
/* the same outline (clockwise, y down) moved d inwards */
function inset(P, d) {
  const n = P.length, side = (i) => { const [a, b] = P[i], [x, y] = P[(i + 1) % n], l = Math.hypot(x - a, y - b) || 1; return [-(y - b) / l, (x - a) / l]; };
  return P.map(([x, y], i) => { const a = side((i + n - 1) % n), b = side(i), k = d / Math.max(0.2, 1 + a[0] * b[0] + a[1] * b[1]); return [x + (a[0] + b[0]) * k, y + (a[1] + b[1]) * k]; });
}
function build(el) {
  const btn = (id, label, extra) => el("button", Object.assign({ type: "button", id: "p3-" + id, "aria-label": label }, extra || {}));
  const group = (id, label, extra) => el("div", Object.assign({ id: "p3-" + id, role: "group", "aria-label": label }, extra || {}));
  const field = (id, label, extra) => el("label", {}, el("span", { text: label }),
    el("input", Object.assign({ type: "text", id: "p3-" + id, spellcheck: "false", autocomplete: "off" }, extra || {})));
  const scene = el("div", { class: "p3" },
    el("canvas", { id: "p3-sky", role: "img", "aria-label": "A robotic probe in front of the model it analyses, with a controller below. The controller's buttons and readings are listed after this picture." }),
    el("canvas", { id: "p3-led", hidden: true }),
    group("labs", "Connected checks", { "aria-hidden": "true" }),
    group("sites", "Hosts", { hidden: true }),
    M.svgEl("svg", { id: "p3-rim", "aria-hidden": "true" }),
    btn("edit", "Edit endpoint"),
    el("div", { id: "p3-deck" },
      btn("stick", "Trackpad: turns the view, and steers the probe while it is on a model. Drag, scroll or use the arrow keys"),
      group("chk", "Checks"), group("keys", "Keyboard", { hidden: true }), group("miss", "Preset"), group("auth", "API key"),
      group("ask", "Run this plan?", { hidden: true }), btn("go", "Plan")),
    el("form", { id: "p3-goal", hidden: true }, field("url", "URL", { list: "dl-endpoints", "aria-label": "Endpoint URL or known name" }), field("model", "Model")));
  scene.querySelector("#p3-ask").append(btn("yes", "Yes, run them"), btn("no", "No, drop the plan"));
  return { scene,
           wrap: el("div", { class: "p3-wrap" }, scene, el("p", { class: "muted small", id: "p3-hint" }), el("p", { class: "p3-say", id: "p3-say", "aria-live": "polite" }),
                    el("section", { class: "p3-plan" }, el("h3", { id: "p3-planT" }), el("ol", { id: "p3-track" }))) };
}

function create(page) {
const el=M.el,clear=M.clear,{scene:scn,wrap}=build(el),now=()=>performance.now();
const $=i=>wrap.querySelector('#p3-'+i),all=q=>[...wrap.querySelectorAll(q.replace(/#/g,'#p3-'))],sysStill=matchMedia('(prefers-reduced-motion: reduce)'),opt=k=>M.skins?M.skins.option('probe3d',k):undefined,
 /* 0.53.0: Settings → 3D probe → Motion; the system's reduced motion unless one is chosen */
 still={get matches(){const m=opt('motion');return m==='still'||m!=='full'&&sysStill.matches}};
const cv=$('sky'),gl=cv.getContext('webgl',{antialias:true,alpha:false});if(!gl)return null;
/* what is chosen. In Probe all the core sets the checks, so ONE keeps the Endpoint tab's choices meanwhile */
const S={url:'',model:'',auth:1,guard:1,tok:false,fp:false,img:false,ain:false,aout:false,prompts:'',phase:'idle',now:null,all:false,hold:false,ask:false,sent:0,base:0,batch:0,inStage:0,cut:0};
let ONE=null,U9={phase:'idle',action:'plan'},PLAN=[],KNOWN={},NAMEOF={},SETS=[],DOC=null,PARTS=[],SITES=[],BYNAME=new Map(),SCH=null,runT0=0,pz=0,busyKeys=false,sayKeys='',picked=[],hov='',held='';
const CHOICES=['auth','guard','img','ain','aout','prompts'],K=()=>S.auth>0,act=()=>busyKeys?'none':U9.action||'none',narrow=()=>NW;let NW=false;
const live=()=>scn.isConnected&&!document.hidden;
const stages=()=>PLAN.length?PLAN:[['Checks',0,0,'core','']];
/* the button starts a run now: it takes a hold */
const needHold=()=>(act()==='run'||act()==='skip')&&!asks();
const offers=()=>DOC&&Array.isArray(DOC.key_hosts)?DOC.key_hosts:[],boundOf=()=>offers().filter(h=>h.bound||h.ticked).map(h=>h.origin),keyed=h=>h.key;
const simT=()=>S.phase==='running'||S.phase==='stopped'&&SCH?(now()-runT0)/1000:S.phase==='done'?1e6:-1;
/* SCH: when the run of Probe all ended or was stopped (Infinity = still at work) */
const SW=[],HN=[],runT=()=>S.phase==='running'?simT():SCH?(now()-runT0)/1000:-1,overAt=()=>Math.min(stopAt(),SCH?SCH.end:0),stopAt=()=>SCH&&SCH.stop!=null?SCH.stop:Infinity;
const NAMES={guard:'Guardrails',prompts:'Prompt set',img:'Image in',ain:'Audio in',aout:'Audio out'},MODS=Object.keys(NAMES),NAME3={...NAMES,core:'Basic checks'};
const MI=[['Anonymous',{auth:0}],['Default',{guard:1}]];
const preset=i=>S.all?false:i?K()&&Object.entries(MI[i][1]).every(([k,v])=>S[k]===v):!K();
const preName=i=>MI[i][0];
const tileOff=k=>k==='type'?S.all||S.phase==='running':!K()||S.all&&!S[k]||k==='prompts'&&!SETS.length;
const REQ={guard:()=>S.guard?'level '+S.guard:'off',prompts:()=>S.prompts||'off',img:()=>'1',ain:()=>'1',aout:()=>'1'};
/* the overlay's buttons: the panel draws their faces, these take the presses and speak to screen readers */
const LABS={};for(const k in NAME3)$('labs').append(LABS[k]=el('span',{class:'p3-lab',text:NAME3[k]}));
for(const k of[...MODS,'type'])$('chk').append(el('button',{type:'button',id:'p3-c-'+k},el('span',{text:k==='type'?'Endpoint':NAMES[k]}),' ',el('small')));
for(let i=0;i<2;i++)$('miss').append(el('button',{type:'button'}));for(let i=0;i<3;i++)$('auth').append(el('button',{type:'button'}));

/* ---- geometry: y down, z towards the viewer; 9 floats a vertex: position, normal, material, uv ---- */
const HULL=0,TRIM=1,ACC=2,GLASS=3,DARK=4,EMIS=5,LAYER=6,SCREEN=7,CABLE=8,CELL=9,BTN=10,HAZ=11,BODY=12,KEY=13,PANE=14,X=[1,0,0],Z=[0,0,1];
const sub=(a,b)=>a.map((x,i)=>x-b[i]),add=(a,b)=>a.map((x,i)=>x+b[i]),mul=(a,k)=>a.map(x=>x*k),dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2],cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]],unit=a=>mul(a,1/(Math.hypot(...a)||1));
const quad=(m,p,n,t,uv)=>{for(const i of[0,1,2,0,2,3])m.push(...p[i],...(n.length===4?n[i]:n),t,...(uv?uv[i]:[0,0]))};
/* a profile of [along, radius] turned around an axis; flat = a faceted prism instead of a round part */
function lathe(m,o,ax,prof,t,seg=40,flat=false,arc=[0,Math.PI*2]){ax=unit(ax);const u=unit(cross(ax,Math.abs(ax[1])<.9?[0,1,0]:[1,0,0])),v=cross(ax,u);
 const N=prof.slice(1).map((b,i)=>{const a=prof[i],d=Math.hypot(b[0]-a[0],b[1]-a[1])||1;return[(a[1]-b[1])/d,(b[0]-a[0])/d]}),dir=a=>add(mul(u,Math.cos(a)),mul(v,Math.sin(a)));
 for(let i=0;i<prof.length-1;i++)for(let j=0;j<seg;j++){const an=x=>arc[0]+(x+(flat?.5:0))/seg*(arc[1]-arc[0]),P=(k,x)=>add(o,add(mul(ax,prof[i+k][0]),mul(dir(an(j+x)),prof[i+k][1]))),n=x=>unit(add(mul(ax,N[i][0]),mul(dir(flat?an(j+.5):an(j+x)),N[i][1])));
  quad(m,[P(0,0),P(1,0),P(1,1),P(0,1)],[n(0),n(0),n(1),n(1)],t)}return m}
const rod=(m,a,b,r,t=TRIM,seg=10)=>{const d=sub(b,a),l=Math.hypot(...d);return lathe(m,a,d,[[0,0],[0,r],[l,r],[l,0]],t,seg)};
const ring=(m,o,ax,q,w,h,t,seg=40)=>lathe(m,o,ax,[[0,q-w],[h,q-w],[h,q+w],[0,q+w],[0,q-w]],t,seg);
const ball=(m,c,r,t)=>lathe(m,c,[0,1,0],Array.from({length:9},(_,i)=>[-r*Math.cos(i/8*Math.PI),r*Math.sin(i/8*Math.PI)]),t,14);
function box(m,c,z,t){const h=mul(z,.5);for(let a=0;a<3;a++)for(const s of[-1,1]){const b=(a+1)%3,d=(a+2)%3,n=[0,0,0];n[a]=s;quad(m,[[-1,-1],[1,-1],[1,1],[-1,1]].map(([p,q])=>{const v=[...c];v[a]+=s*h[a];v[b]+=p*h[b];v[d]+=q*h[d];return v}),n,t)}return m}
const G={},SL=.84,PORT=[0,180,64,142,90,-72,116,-108,38,-38,-142].map(g=>{const a=g*Math.PI/180;return[0,-Math.cos(a),Math.sin(a)]});/* one limb a check, then the three that come with the basic checks */
/* probe: built like the model it probes: layers of cells round a lit core, with lenses in the front and tentacles from the rear */
const PAN=[];/* armour plates that fold: h hinge at the front edge, u outwards, row, side */
const vox=(m,c,z,t)=>{const h=mul(z,.5);for(let a=0;a<3;a++)for(const s of[-1,1]){const b=(a+1)%3,d=(a+2)%3,n=[0,0,0];n[a]=s;quad(m,[[-1,-1],[1,-1],[1,1],[-1,1]].map(([p,q])=>{const v=[...c];v[a]+=s*h[a];v[b]+=p*h[b];v[d]+=q*h[d];return v}),n,t,[[0,0],[1,0],[1,1],[0,1]])}},
 seeded=q=>()=>(q=q*16807%2147483647)/2147483647;
{const m=G.bus=[],rnd=seeded(29),key={};
 for(const[own,top,row]of[['key',1,0],['guard',1,1],['tok',1,2],['prompts',1,3],['fp',1,4],['img',0,0],['ain',0,1],['aout',0,2],['fp',0,3]])for(const side of[1,-1]){const am=top?(side>0?.42:Math.PI-.42):Math.PI*1.5+side*.42,u=[0,-Math.sin(am),Math.cos(am)],g='pl'+PAN.length,x=top?[84,44,0,-48,-92][row]:[70,28,-26,-80][row];G[g]=[];key[[top,row,side]]=g;PAN.push({g,h:add([x,0,0],mul(u,97*SL)),u,row,top,side,own})}
 const E=19;for(let ix=-8;ix<4;ix++)for(let iy=-5;iy<=5;iy++)for(let iz=-5;iz<=5;iz++){const st=Math.floor(ix/2),x=st*44+(ix-2*st)*E+9.5,y=iy*E,z=iz*E,q=Math.hypot(y,z),R0=x>10?96-.22*(x-10):96-34*((10-x)/180)**1.3,lat=(Math.abs(y)/R0)**3+(Math.abs(z)/R0)**3,w=rnd(),t=CELL+rnd()*.9,end=ix<-6;
  if(lat>1||!end&&lat<((R0-40)/R0)**3||rnd()<(end?.34:lat<.4?.4:.06)||x>34&&q<72)continue;
  const push=1+(w>.8?.10*rnd():.02*rnd()),c=[x-(end&&w>.6?14*rnd():0),y*push,z*push],k=()=>E*(.80+.17*rnd());let to=m;
  if(lat>.34&&!end){const top=-y/(q||1)>-.48,row=top?(x>44?0:x>0?1:x>-44?2:x>-88?3:4):(x>28?0:x>-26?1:x>-80?2:3),side=z===0?(iy+ix)%2?1:-1:Math.sign(z);to=G[key[[+top,row,side]]]}
  vox(to,c,[k(),k(),k()],t);if(w>.93&&lat>.5){const b=c.map((v,i)=>i?v*(1+12/q):v+(rnd()-.5)*8);vox(to,b,[7+8*rnd(),8,8],t)}}
 lathe(m,[0,0,0],X,Array.from({length:17},(_,i)=>[-48-96*Math.cos(i/16*Math.PI),54*Math.sin(i/16*Math.PI)]),LAYER,40);
 lathe(m,[0,0,0],X,[[52,0],[52,58]].reverse(),DARK,40);
 /* main lens seat */
 lathe(m,[0,0,0],X,[[88,58],[102,52],[106,48],[100,44],[92,43]],HULL,48);ring(m,[101,0,0],X,46,1.6,3,EMIS,56);
 /* eyes: [angle, forward tilt, size] */
 const eye=(a,t,z,w=92)=>{const u=[0,-Math.sin(a),Math.cos(a)],d=unit(add(mul(X,Math.cos(t)),mul(u,Math.sin(t)))),x=[94,84,70,52][Math.round((t-.55)/.25)]??70,c=add([x,0,0],mul(u,[62,71,78,84][Math.round((t-.55)/.25)]??88));
  lathe(m,c,d,[[-14,z+5],[7,z+5],[9,z+3],[9,z],[4,z*.9]],DARK,24);ring(m,add(c,mul(d,8)),d,z+1.5,1,2.5,TRIM,24);lathe(m,c,d,[[3,z*.95],[8,z*.62],[10,0]],EMIS,22)};
 for(const[a,t,z]of[[1.0,.55,8],[1.9,.55,10],[3.6,.55,9],[5.5,.55,10],[-.32,.8,7],[.55,.8,9],[2.4,.8,7],[3.25,.8,10],[4.05,.8,7],[5.0,.8,8],[-.05,1.05,6],[3.05,1.05,7],[5.45,1.05,7]])eye(a,t,z);
 {const m=G.eye=[],u=[0,-1,0],z=13;lathe(m,[0,0,0],u,[[-20,0],[-20,z-1],[-9,z+1],[-9,z+5],[7,z+5],[9,z+3],[9,z],[4,z*.9]],DARK,28);ring(m,[0,-8,0],u,z+1.5,1,2.5,TRIM,28);ring(m,[0,14,0],u,z-.5,1.4,2,EMIS,28);lathe(m,[0,0,0],u,[[3,z*.95],[8,z*.62],[10,0]],EMIS,24);for(let i=0;i<6;i++){const a=i*Math.PI/3;box(m,[(z+5)*Math.cos(a),0,(z+5)*Math.sin(a)],[5,9,5],HULL)}}
 /* tentacle roots */
 for(const o of PORT){const c=add([-4,0,0],mul(o,72)),d=unit(add(o,[-.25,0,0]));lathe(m,c,d,[[0,19],[14,19],[20,15],[20,0]],DARK,8,true);ring(m,add(c,mul(d,11)),d,19,1.2,3,HULL,8)}
 G.lens=[];lathe(G.lens,[0,0,0],X,[[66,64],[92,64],[103,57],[106,50],[100,44],[92,43]],HULL,8,true);ring(G.lens,[102,0,0],X,46,1.8,3,EMIS,56);const g=(x,q,b)=>{const n=20,cv=2*b/(q*q);for(let i=0;i<n;i++)for(let j=0;j<56;j++){const pt=(i,j)=>{const r=q*i/n,a=j/56*Math.PI*2,y=r*Math.cos(a),z=r*Math.sin(a);return[[x+b*(1-(r/q)**2),y,z],unit([1,cv*y,cv*z]),[y/q,z/q]]},c=[pt(i,j),pt(i+1,j),pt(i+1,j+1),pt(i,j+1)];quad(G.lens,c.map(v=>v[0]),c.map(v=>v[1]),GLASS,c.map(v=>v[2]))}};g(94,44,18)}
/* the API key lens: a second, faceted lens on the crown. Local x is its line of sight. Its pupil is a keyhole behind eight shutter blades */
{const m=G.key=[];lathe(m,[0,0,0],X,[[-34,0],[-34,20],[-28,30],[-14,41],[2,46],[12,46],[17,42],[17,31],[10,30]],HULL,8,true);lathe(m,[0,0,0],X,[[-6,0],[-6,31]],DARK,40);ring(m,[16.5,0,0],X,36.5,1.3,1.6,EMIS,48);ring(m,[-14,0,0],X,40,3,7,DARK,8);
 for(let i=0;i<8;i++){const a=i*Math.PI/4+.3927;box(m,[14,43*Math.cos(a),43*Math.sin(a)],[9,7,7],TRIM)}
 const n=18,q=30,b=8;for(let i=0;i<n;i++)for(let j=0;j<48;j++){const pt=(i,j)=>{const r=q*i/n,a=j/48*Math.PI*2,y=r*Math.cos(a),z=r*Math.sin(a);return[[-3+b*(1-(r/q)**2),y,z],unit([1,.6*y/q,.6*z/q]),[y/q,z/q]]},c=[pt(i,j),pt(i+1,j),pt(i+1,j+1),pt(i,j+1)];quad(m,c.map(v=>v[0]),c.map(v=>v[1]),GLASS,c.map(v=>v[2]))}}
{const m=G.kslot=[];lathe(m,[6.4,-6,0],X,[[0,10],[1,9.4],[1.4,0]],EMIS,28);quad(m,[[7.2,-1,-4.4],[7.2,-1,4.4],[7.2,19,8.4],[7.2,19,-8.4]],X,EMIS);ring(m,[5.6,0,0],X,23,.7,1,EMIS,48)}
{const m=G.kblade=[],P=[[-34,-9],[-29,-13.5],[-1,-1.5],[1.5,1.5],[-27,14.5],[-34,10]],c=[-16,0];/* hinge at 0,0; the tip reaches the middle */
 for(let i=0;i<6;i++){const a=P[i],b=P[(i+1)%6],o=v=>[v[0]+33,v[1]];const A=o(a),B=o(b),C=o(c);quad(m,[[1.2,...A],[1.2,...B],[1.2,...C],[1.2,...C]],unit([1,.12,.2]),i%2?TRIM:HULL);quad(m,[[0,...A],[0,...B],[1.2,...B],[1.2,...A]],unit([0,b[1]-a[1],a[0]-b[0]]),DARK)}}
{const m=G.kring=[];for(let i=0;i<3;i++){const a=i*Math.PI*2/3;lathe(m,[4,0,0],X,[[0,50],[5,50],[5,54],[0,54],[0,50]],TRIM,16,false,[a,a+1.45]);lathe(m,[9.2,0,0],X,[[0,51],[.6,51.2],[.6,52.8],[0,53]],EMIS,16,false,[a+.2,a+1.25]);for(const e of[.04,1.41])box(m,[6.5,52*Math.cos(a+e)*0+52*Math.cos(a+e),52*Math.sin(a+e)],[9,5,5],HULL)}}
{const m=G.kmast=[];for(const z of[-24,24]){rod(m,[30,-84,z],[22,-146,z*1.3],7.5,HULL,8);ball(m,[22,-146,z*1.3],9.5,DARK);rod(m,[22,-146,z*1.3],[78,-196,30+z*.9],5.4,TRIM,8)}rod(m,[8,-90,0],[70,-188,24],3,DARK,8);box(m,[28,-108,0],[34,12,50],DARK)}
/* tentacle joint: one ball with a lit seam, and a plain collar on either side */
{const m=G.knee=[];lathe(m,[0,0,0],Z,Array.from({length:19},(_,i)=>[-17*Math.cos(i/18*Math.PI),17*Math.sin(i/18*Math.PI)]),HULL,36);ring(m,[0,0,0],Z,17,1,2.6,EMIS,36);const c=G.sleeve=[];lathe(c,[0,0,0],X,[[11,12],[15,14.5],[21,14],[40,10],[46,8.5]],DARK,20)}
/* three-pronged tip */
{const m=G.plug=[];lathe(m,[0,0,0],X,[[-34,6],[-28,10],[-14,11],[-8,7],[-8,0]],TRIM,18);ring(m,[-22,0,0],X,10.6,1.2,3,EMIS,20);for(let i=0;i<3;i++){const a=i*2.094+.5,p=(x,q)=>[x,q*Math.cos(a),q*Math.sin(a)];rod(m,p(-14,9),p(0,17),2.8,HULL,8);rod(m,p(0,17),p(20,6),2.1,HULL,8)}lathe(m,[0,0,0],X,[[-8,4],[4,2.5],[6,0]],EMIS,12)}
/* the model: thousands of weights as a floating mass of dark cells in five strata around a lit core */
const MA=172,MB=226,MC=150,shape=(x,y,z)=>Math.abs(x/MA)**2.6+Math.abs(y/MB)**2.6+Math.abs(z/MC)**2.6;
{const m=G.model=[];let sd=11;const rnd=()=>(sd=sd*16807%2147483647)/2147483647,cell=(c,z,t)=>{const h=mul(z,.5);for(let a=0;a<3;a++)for(const s of[-1,1]){const b=(a+1)%3,d=(a+2)%3,n=[0,0,0];n[a]=s;quad(m,[[-1,-1],[1,-1],[1,1],[-1,1]].map(([p,q])=>{const v=[...c];v[a]+=s*h[a];v[b]+=p*h[b];v[d]+=q*h[d];return v}),n,t,[[0,0],[1,0],[1,1],[0,1]])}};
 const P=25,carve={};for(let iy=-8;iy<=8;iy++)for(let ix=-7;ix<=7;ix++)for(let iz=-6;iz<=6;iz++){const st=Math.floor((iy+8)/3.4),y=iy*P+(st-2)*9,x=ix*P,z=iz*P,f=shape(x,y,z);const key=[ix>>1,iy>>1,iz>>1].join();carve[key]??=rnd();const w=rnd(),t=CELL+rnd()*.9;
  if(f>1||f<.34||carve[key]<.13||(Math.abs(x-8)<140&&Math.abs(y+22)<74&&z>70))continue;
  const push=1+(w>.8?.10*rnd():.02*rnd()),k=.78+.18*rnd();cell([x*push,y,z*push],[P*(.78+.2*rnd()),P*(.80+.18*rnd()),P*k],t);
  if(w>.90&&f>.6){const o=[x,y*.6,z],a=Math.abs(o[0])>Math.abs(o[2])?0:2,q=[8,8,8];q[a]=30+40*rnd();const c=[x*push+(rnd()-.5)*12,y+(rnd()-.5)*12,z*push];c[a]+=Math.sign(o[a]||1)*16;cell(c,q,t)}}
 for(let i=0;i<70;i++){const a=rnd()*6.28,e=(rnd()-.5)*2.6,k=1.12+.55*rnd()**2,z=5+13*rnd();const c=[MA*k*Math.cos(a)*Math.cos(e),MB*k*Math.sin(e)*1.02,MC*k*Math.sin(a)*Math.cos(e)];if(c[2]>60&&Math.abs(c[0])<150&&Math.abs(c[1]+22)<90||c[0]<-120&&Math.abs(c[1])<170)continue;cell(c,[z,z*(.6+rnd()),z],CELL+rnd()*.9)}
 lathe(m,[0,0,0],[0,1,0],Array.from({length:17},(_,i)=>[-150*Math.cos(i/16*Math.PI),108*Math.sin(i/16*Math.PI)]),LAYER,40);
 const TX=28,TY=14,tw=280/TX,th=140/TY,sz=(x,y)=>MC*Math.max(.05,1-Math.abs(x/MA)**2.6-Math.abs(y/MB)**2.6)**(1/2.6);
 for(let i=0;i<TX;i++)for(let j=0;j<TY;j++){const x=-140+(i+.5)*tw,y=-92+(j+.5)*th,z=sz(x,y)-7+1.6*rnd(),q=Math.min(i,TX-1-i,j,TY-1-j);if(rnd()<[.5,.16][q])continue;if(q<2&&rnd()<.6){cell([x,y,z-13+rnd()*2.5],[tw*.95,th*.95,26],CELL+.05+rnd()*.5);continue}cell([x,y,z-13],[tw*.95,th*.95,26],TRIM);const a=tw*.475,b=th*.475,u=k=>(k+140)/280,v=k=>(k+92)/140;
  const f=z+1.2;quad(m,[[x-a,y-b,f],[x+a,y-b,f],[x+a,y+b,f],[x-a,y+b,f]],unit([x*.45,y*.3,150]),SCREEN,[[u(x-a),v(y-b)],[u(x+a),v(y-b)],[u(x+a),v(y+b)],[u(x-a),v(y+b)]])}}
const SOCK=i=>{const y=-146+i*42,z=i%2?-26:52;return[-MA*Math.max(.1,1-Math.abs(y/MB)**2.6-Math.abs(z/MC)**2.6)**(1/2.6)-6,y,z]};
for(const[gn,n,k]of[['cable',208,12],['thread',40,6]]){const m=G[gn]=[];for(let i=0;i<n;i++)for(let j=0;j<k;j++){const q=[[0,0],[1,0],[1,1],[0,1]],v=q.map(([a,b])=>{const w=(j+b)/k*Math.PI*2;return[(i+a)/n,Math.cos(w),Math.sin(w)]});quad(m,v,Z,CABLE,q.map(([a,b])=>[(i+a)/n,(j+b)/k]))}}

{const m=G.needle=[];rod(m,[-70,0,0],[10,0,0],4.6,DARK,10);rod(m,[10,0,0],[46,0,0],3.2,TRIM,10);lathe(m,[0,0,0],X,[[44,3.2],[48,4.6],[54,4.6],[58,2.4],[84,.3]],HULL,10);ring(m,[51,0,0],X,4.6,.7,2,EMIS,12)}
{const m=G.barrel=[];lathe(m,[0,0,0],X,[[-100,40],[-52,40],[-52,43],[-46,43],[-46,37],[-8,37],[-8,39],[0,39]],TRIM,40);for(let i=0;i<4;i++)ring(m,[-90+i*11,0,0],X,40.4,.8,2,DARK,40);ring(m,[-49,0,0],X,43.2,.8,1.6,EMIS,40)}
{const m=G.cam=[];lathe(m,[0,0,0],X,[[-30,0],[-30,9],[-24,13],[-2,15],[2,19],[14,19],[17,16],[17,12],[10,11]],HULL,8,true);lathe(m,[0,0,0],X,[[9,12],[14,8],[17,0]],EMIS,24);ring(m,[13,0,0],X,19.4,.9,2,EMIS,24);ring(m,[-12,0,0],X,15,1.6,5,DARK,8);for(const q of[-1,1])box(m,[-14,q*18,0],[22,5,9],TRIM)}
{const m=G.dish=[],p=[[14,33],[6,25],[1,14],[-2,0]];lathe(m,[0,0,0],X,p,DARK,32);lathe(m,[0,0,0],X,[[-6,0],[-4,15],[3,27],[12,35],[14,33]],HULL,32);ring(m,[13,0,0],X,34,1,2,EMIS,32);rod(m,[-2,0,0],[24,0,0],1.6,TRIM,8);ball(m,[25,0,0],3.6,EMIS);lathe(m,[0,0,0],X,[[-26,0],[-26,7],[-14,10],[-5,10]],TRIM,14)}
{const m=G.tip=[];lathe(m,[0,0,0],X,[[-7,1.6],[-4,3.2],[1,3],[3,1.6],[9,0]],TRIM,8);lathe(m,[0,0,0],X,[[-3.4,3.4],[-1.6,3.4]],EMIS,8);for(let i=0;i<3;i++){const a=i*2.094,p=(x,q)=>[x,q*Math.cos(a),q*Math.sin(a)];rod(m,p(0,2.4),p(3,7),1,HULL,5);rod(m,p(3,7),p(10,4.6),.7,HULL,5)}}
/* parts that deploy one step at a time as checks are added; each grows out of the shell */
{const rad=(x,a,q)=>[x,-Math.sin(a)*q,Math.cos(a)*q],
 blade=(m,P,U,w,h,t=HULL)=>{const S=P.map((p,i)=>{const d=unit(sub(P[Math.min(i+1,P.length-1)],P[Math.max(i-1,0)])),v=unit(cross(d,U)),u=unit(cross(v,d));return[add(p,mul(u,w[i])),add(p,mul(v,h[i])),sub(p,mul(u,w[i])),sub(p,mul(v,h[i]))]});
  for(let i=0;i<S.length-1;i++)for(let j=0;j<4;j++){const k=(j+1)%4,a=S[i][j],b=S[i][k],c=S[i+1][k],d=S[i+1][j];const n=unit(cross(sub(b,a),sub(add(c,d),add(a,b))));quad(m,[a,b,c,d],n,t,[[0,0],[1,0],[1,1],[0,1]])}},
 seam=(m,P,o,z)=>{for(let i=0;i<P.length-1;i++)rod(m,add(P[i],o),add(P[i+1],o),z,EMIS,6)};
 const arc=(m,x,q,c,w,t=HULL,d=5,h=3)=>lathe(m,[0,0,0],X,[[x+d,q-2],[x+d*.5,q+h],[x-d*.5,q+h],[x-d,q-2]],t,10,false,[c-w,c+w]);
 /* 1: a collar of blocks with lit marks */
 {const m=G.d1=[],R9=seeded(7);lathe(m,[0,0,0],X,[[30,108],[30,113],[17,113],[17,108],[30,108]],DARK,64);for(let i=0;i<44;i++){const a=(i+.5)/44*Math.PI*2,w=.058;lathe(m,[0,0,0],X,[[31,110],[31,117+3*R9()],[16,117+3*R9()],[16,110]],i%4===1?TRIM:HULL,2,false,[a-w,a+w]);if(i%4===1)lathe(m,[0,0,0],X,[[27,121],[20,121]],EMIS,3,false,[a-.045,a+.045])}}
 /* 2: one scale of the crest: three blocks, each smaller than the last; seven scales are drawn, each on its own hinge */
 {const m=G.d2=[];vox(m,[0,-2,0],[17,13,20],CELL+.3);vox(m,[-18,-6,0],[15,11,15],CELL+.78);vox(m,[-34,-9,0],[13,8,10],CELL+.5);vox(m,[-46,-11,0],[8,5,5],CELL+.8);box(m,[-18,-12,0],[9,1.6,5],EMIS);box(m,[-34,-13.4,0],[7,1.4,3.4],EMIS)}
 /* 3: a row of blocks along each flank */
 {const m=G.d3=[],R9=seeded(5);for(const s of[1,-1])for(let i=0;i<9;i++){const x=54-i*17,q=113-(i>5?(i-5)*4:0);vox(m,[x,0,s*q],[14,15+7*R9(),9+6*R9()],CELL+R9()*.9);box(m,[x,0,s*(q+8)],[8,2.4,1.6],EMIS)}}
 /* 4: more small eyes, set into the shell */
 {const m=G.d4=[];[.42,.74,1.30,1.84,2.40,2.72,3.75,4.2,4.98,5.42].forEach((a,i)=>{const z=[6,4.5,5.5,5.5,4.5,6,5,4,4,5][i],d=unit(add([.8,0,0],rad(0,a,.6))),c=rad(60-3*(i%2),a,107);lathe(m,c,d,[[-10,z+4],[3,z+3],[5,z+1.5],[2,z*.9]],DARK,18);ring(m,add(c,mul(d,4)),d,z+1,.8,2,TRIM,18);lathe(m,c,d,[[1,z*.95],[5,z*.6],[6.5,0]],EMIS,16)})}
 /* 5: vents: four rows of thin tiles on each quarter */
 {const m=G.d5=[];for(const c of[.62,Math.PI-.62,-.62,Math.PI+.62])for(let i=0;i<4;i++){const x=6-i*15,q=113-i*1.5;for(let j=-1;j<2;j++){const a=c+j*.155;lathe(m,[0,0,0],X,[[x+5,q-3],[x+4,q+6],[x-4,q+3],[x-5,q-3]],j?HULL:TRIM,2,false,[a-.068,a+.068]);lathe(m,[0,0,0],X,[[x-6,q+1],[x-9,q+1]],EMIS,2,false,[a-.06,a+.06])}}}
 /* 6: two thin feelers that sweep back from the brow, like ears */
 for(const s of[1,-1]){const m=G['d6'+(s>0?'a':'b')]=[],P=Array.from({length:15},(_,i)=>{const t=i/14;return[-t*215+38*Math.sin(t*3.1),-96*Math.sin(t*1.75)-6*t,s*(62*t+16*Math.sin(t*3.1))]});for(let i=0;i<14;i++)rod(m,P[i],P[i+1],4.2*(1-i/14)+.8,i<2?DARK:i%4===3?TRIM:HULL,8);ball(m,P[0],8,DARK);ball(m,P[14],2.6,EMIS);ring(m,P[4],unit(sub(P[5],P[3])),4.4,.8,2.4,EMIS,14)}
 /* with a key loaded: heat vents at the rear */
{const m=G.talon=[];blade(m,[[-16,0,0],[-4,0,0],[12,1.5,0],[30,5,0],[48,12,0]],[0,1,0],[5,6.4,5.4,3.4,.2],[5,5,4,2.4,.2],HULL);ring(m,[-10,0,0],X,5.6,1,3,EMIS,10)}
 /* a spine: blocks that shrink along a swept-back curve and end in a point */
 {const m=G.spine=[],R9=seeded(41),P=t=>[-t*128,-(t*40+t*t*50),0];for(let i=0;i<13;i++){const t=i/13,z=23*(1-t*.74),p=P(t);vox(m,p,[z*1.05,z*(.8+.25*R9()),z*.72],CELL+R9()*.9);if(i%3===1)box(m,add(p,[0,-z*.52,0]),[z*.6,1.6,z*.2],EMIS)}blade(m,[P(.86),P(1.06),P(1.36)],Z,[4,3,.1],[3.6,2.6,.1],HULL)}
 {const m=G.dkv=[];for(let i=0;i<3;i++)for(const c of[.55,1.2,1.95,2.6])lathe(m,[0,0,0],X,[[-112-i*13,76-i*8],[-117-i*13,73-i*8]],EMIS,8,false,[c-.2,c+.2])}
 /* key required, or a run that uses the key: six petals close around the lens */
 {const m=G.dq=[];for(let i=0;i<6;i++){const a=i*Math.PI/3+.52;blade(m,[rad(76,a,76),rad(104,a,80),rad(124,a,72),rad(138,a,60)],rad(0,a+Math.PI/2,1),[9,9,6,.4],[4,3.4,2.4,.4]);seam(m,[rad(92,a,78),rad(122,a,73)],[0,0,0],1.1)}}
 /* 7: a turning ring of blocks at the rear; every fifth is missing */
 {const m=G.d7=[],R9=seeded(3);lathe(m,[0,0,0],X,[[-76,106],[-76,109],[-88,109],[-88,106],[-76,106]],DARK,64);ring(m,[-83,0,0],X,110,.9,1.6,EMIS,64);for(let i=0;i<30;i++){const a=(i+.5)/30*Math.PI*2;if(i%5===4)continue;lathe(m,[0,0,0],X,[[-75,108],[-75,113+4*R9()],[-89,113+4*R9()],[-89,108]],i%5===2?TRIM:HULL,2,false,[a-.085,a+.085])}}}

for(const g of['d1','d3','d4','d5','d7'])for(let i=0;i<G[g].length;i+=9){G[g][i+1]*=SL;G[g][i+2]*=SL}
/* digits and math symbols that run down the cells of a model while it is checked */
const GLY=[...'012345678901234567890123456789012345678901234567-+=<>()[]{}/*%^xyzpkn×÷±√∑∏∂∇∫∞≈≠≤≥∈θλσμπφαβγδεηωΔ'];
/* the probe: 26 blocks round a lit core. The front middle one is the lens. Every face is the same, so a layer can turn a quarter and match again */
const CP=62;for(const[g,t]of[['cub0',.42],['cub1',.62],['cub2',.30]]){const m=G[g]=[];box(m,[0,0,0],[51,51,51],DARK);for(let a=0;a<3;a++)for(const q of[-1,1]){const c=[0,0,0],z=[47,47,47],d=[0,0,0],y=[29,29,29];c[a]=q*26.6;z[a]=4;d[a]=q*28.9;y[a]=1.8;vox(m,c,z,CELL+t);vox(m,d,y,CELL+t*.55)}}
{const m=G.heart=[];box(m,[0,0,0],[112,112,112],LAYER)}
/* one string of blocks for every tentacle: p is a corner, m counts the blocks */
{const m=G.chain=[];for(let i=0;i<150;i++){const q=[];vox(q,[0,0,0],[1,1,1],i);for(const v of q)m.push(v)}}
{const m=G.tiny=[];for(let x=-1;x<2;x++)for(let y=-1;y<2;y++)for(let z=-1;z<2;z++){if(!x&&!y&&!z||x===1&&!y&&!z)continue;vox(m,[x*18.6,y*18.6,z*18.6],[17,17,17],CELL+[.3,.62,.42][Math.abs(x)+Math.abs(y)+Math.abs(z)-1]);if(x===1&&y&&z)lathe(m,[27,y*18.6,z*18.6],X,[[0,5.4],[2.4,4.6],[3.4,0]],EMIS,8)}box(m,[0,0,0],[34,34,34],LAYER);lathe(m,[0,0,0],X,[[8,12],[28,12],[32,10],[31,8]],HULL,8,true);lathe(m,[0,0,0],X,[[27,8.5],[32,6],[34,0]],EMIS,20)}
/* hardware that clamps on to the cube, a set for each check. Parts are 100 long along x; y is the inner side of a joint */
const prism=(m,S,ch,t)=>{const Q=S.map(([x,y,h,w])=>{const c=Math.min(h,w)*ch,H=h/2,W=w/2;return[[-H,-W+c],[-H,W-c],[-H+c,W],[H-c,W],[H,W-c],[H,-W+c],[H-c,-W],[-H+c,-W]].map(([a,b])=>[x,y+a,b])});for(let i=0;i<Q.length-1;i++)for(let j=0;j<8;j++){const a=Q[i][j],b=Q[i+1][j],c=Q[i+1][(j+1)%8],d=Q[i][(j+1)%8];let n=unit(cross(sub(b,a),sub(d,a)));const o=[0,(a[1]+d[1])/2-S[i][1],(a[2]+d[2])/2];if(dot(n,o)<0)n=mul(n,-1);quad(m,[a,b,c,d],n,t)}for(const[q,n]of[[Q[0],[-1,0,0]],[Q[Q.length-1],[1,0,0]]])for(const j of[1,3,5])quad(m,[q[0],q[j],q[j+1],q[(j+2)%8]],n,t)};
const joint=(m,q,w)=>{lathe(m,[0,0,-w],Z,[[0,0],[0,q-2],[2,q],[2*w-2,q],[2*w,q-2],[2*w,0]],DARK,8,true);for(const z of[-1,1]){ring(m,[0,0,z*w],[0,0,z],q*.55,1.6,1,EMIS,16);lathe(m,[0,0,z*w],[0,0,z],[[0,q*.32],[2.5,q*.28],[2.5,0]],TRIM,6,true)}};
{const m=G.seg=[];joint(m,15,14);prism(m,[[8,0,16,14],[18,-1,28,19],[60,-1,25,18],[86,0,16,14],[99,0,14,12]],.26,HULL);prism(m,[[24,-15,3,11],[30,-17,5,12],[54,-16,5,12],[60,-14,3,11]],.2,TRIM);rod(m,[16,19,0],[56,17,0],5.2,DARK,12);rod(m,[56,17,0],[94,9,0],2.6,TRIM,8);for(const z of[-1,1])box(m,[42,-1,z*9.6],[30,2.6,1],EMIS)}
{const m=G.fang=[];joint(m,13,11);prism(m,[[6,0,13,12],[18,-3,24,15],[44,-7,17,11],[72,-2,10,7],[100,13,2,2]],.26,HULL);prism(m,[[20,6,5,6],[46,3,5,5],[70,4,3,3]],.2,DARK);for(const z of[-1,1])box(m,[31,-4,z*6.9],[18,2.2,1],EMIS)}
/* one overlapping armour plate for the back of the cube */
{const m=G.rib=[],P=[[-86,34],[-82,4],[-56,-12],[56,-12],[82,4],[86,34]];for(let i=0;i<5;i++){const[a,b]=[P[i],P[i+1]],n=unit([0,-(b[0]-a[0]),b[1]-a[1]]),q=(p,x,h)=>[x,p[1]+n[1]*0-h,p[0]*(1+h*.004)];quad(m,[q(a,-19,9),q(b,-19,9),q(b,17,1),q(a,17,1)],unit([-.2,n[1],n[2]]),HULL);quad(m,[q(a,-19,9),q(b,-19,9),q(b,-19,1),q(a,-19,1)],[-1,0,0],DARK);quad(m,[q(a,-14,8.6),q(b,-14,8.6),q(b,-11.5,8.1),q(a,-11.5,8.1)],n,i===2?EMIS:TRIM)}prism(m,[[-12,-21,3,14],[-7,-22,7,18],[6,-19,6,18],[12,-15,2,14]],.2,DARK)}
/* a row of bent contact pins, like the legs of a chip */
{const m=G.pins=[];prism(m,[[-70,0,16,16],[-66,0,20,20],[66,0,20,20],[70,0,16,16]],.22,DARK);box(m,[0,-10.4,2],[112,1,3],EMIS);for(let i=0;i<9;i++){const x=-56+i*14;box(m,[x,0,16],[6,4,16],TRIM);box(m,[x,12,23],[6,26,4],TRIM);box(m,[x,27,23],[3.6,8,3],ACC)}}
/* a listening pod and a sounding coil */
{const m=G.pod=[];lathe(m,[0,0,0],Z,[[-4,36],[7,36],[12,31],[12,27],[6,25]],HULL,8,true);lathe(m,[0,0,0],Z,[[6,25],[3,15],[8,9],[13,0]],DARK,32);for(const q of[21,14])ring(m,[0,0,q===21?6:4],Z,q,.9,1.6,EMIS,32);for(let i=0;i<4;i++){const a=(i+.5)*Math.PI/2;rod(m,[30*Math.cos(a),30*Math.sin(a),10],[30*Math.cos(a),30*Math.sin(a),15],3,TRIM,6)}}
{const m=G.coil=[];for(let i=0;i<4;i++){const z=i*9,q=30-i*4;lathe(m,[0,0,z],Z,[[0,q-3],[1,q],[5,q],[6,q-3]],i%2?TRIM:HULL,8,true);lathe(m,[0,0,z+6],Z,[[0,q-7],[3,q-7]],DARK,8,true)}lathe(m,[0,0,33],Z,[[0,15],[3,12],[3,0]],DARK,8,true);ring(m,[0,0,36],Z,8,1,1,EMIS,20)}
const hwR=(d,y)=>{const a=unit(d),b=unit(sub(y,mul(a,dot(y,a))));return[...a,...b,...cross(a,b)]};
/* the spider: a carapace over the lit core, a round rear body, eight legs. AB is the middle of the rear body, AR its half sizes */
const AB=[-158,-34,0],AR=[92,68,76];
{const R9=seeded(67),shell=(m,C,Q,E,keep)=>{const N=Q.map(q=>Math.ceil(q/E));for(let x=-N[0];x<=N[0];x++)for(let y=-N[1];y<=N[1];y++)for(let z=-N[2];z<=N[2];z++){const p=[x*E,y*E,z*E],f=p.reduce((a,v,i)=>a+Math.abs(v/Q[i])**2.3,0),w=R9();if(f>1||f<.50||!keep(p,w))continue;const k=()=>E*(.80+.17*R9()),u=1+(w>.8?.09*R9():.02*R9());vox(m,add(C,mul(p,u)),[k(),k(),k()],CELL+R9()*.9)}};
 shell(G.thx=[],[2,2,0],[78,50,58],15,(p,w)=>w>.05&&!(p[0]>40&&Math.hypot(p[1],p[2])<44));
 const m=G.abd=[];shell(m,AB,AR,17,(p,w)=>w>.07&&!(p[1]>-6&&p[1]<11&&w<.8));lathe(m,AB,X,Array.from({length:13},(_,i)=>[-74*Math.cos(i/12*Math.PI),50*Math.sin(i/12*Math.PI)]),LAYER,24);
 lathe(m,[-78,-10,0],X,[[-16,20],[-6,15],[8,15],[18,24]],DARK,8,true);for(const[y,z]of[[-10,-12],[-10,12],[8,0]])lathe(m,add(AB,[-82,y,z]),X,[[-20,0],[-20,3],[-8,7],[8,9]],HULL,8,true)}
{const j=(m,q,w)=>{lathe(m,[0,0,-w],Z,[[0,0],[0,q-1.6],[1.6,q],[2*w-1.6,q],[2*w,q-1.6],[2*w,0]],DARK,8,true);for(const z of[-1,1])ring(m,[0,0,z*w],[0,0,z],q*.55,1.3,1,EMIS,14)};
 let m=G.lega=[];j(m,11,9);prism(m,[[5,0,11,9],[14,-1,18,13],[58,-1,16,12],[88,0,11,10],[99,0,10,8]],.26,HULL);prism(m,[[18,-10,2,8],[24,-12,5,9],[50,-11,5,9],[56,-9,2,8]],.2,TRIM);rod(m,[12,12,0],[84,7,0],2.6,DARK,8);for(const z of[-1,1])box(m,[38,-1,z*6.6],[30,2,.9],EMIS);
 m=G.legb=[];j(m,10,8);prism(m,[[5,0,9,8],[14,-1,14,10],[60,-1,11,8],[99,0,8,6]],.26,HULL);rod(m,[12,9,0],[80,5,0],2,TRIM,8);for(const z of[-1,1])box(m,[34,-1,z*5.2],[22,1.6,.9],EMIS);
 m=G.legc=[];j(m,7,6);prism(m,[[4,0,7,6],[16,-2,10,7],[56,-4,6,4.4],[100,0,1.2,1.2]],.26,DARK);for(const z of[-1,1])box(m,[26,-2.4,z*3.4],[16,1.4,.8],EMIS)}
for(const[g,L9]of[['lns',14],['lnl',34]]){const m=G[g]=[],q=15;lathe(m,[0,0,0],X,[[-46,q-3],[-17,q-3],[-16,q]],TRIM,24);for(const x of[-40,-33,-26])ring(m,[x,0,0],X,q-2.4,.7,1.6,DARK,24);lathe(m,[0,0,0],X,[[-16,q],[-14,q+4],[-6,q+4],[-5,q+1],[L9-10,q+1],[L9-9,q+4],[L9,q+4],[L9+3,q+2],[L9+3,q-1],[L9-4,q-3]],HULL,28);ring(m,[-9.5,0,0],X,q+4.2,.8,3,EMIS,28);if(L9>20)for(const x of[2,9,16])ring(m,[x,0,0],X,q+1.6,.9,2.2,DARK,16);
 const g9=(x,q,b)=>{const n=5,c9=2*b/(q*q);for(let i=0;i<n;i++)for(let j=0;j<32;j++){const pt=(i,j)=>{const r=q*i/n,a=j/32*Math.PI*2,y=r*Math.cos(a),z=r*Math.sin(a);return[[x+b*(1-(r/q)**2),y,z],unit([1,c9*y,c9*z]),[y/q,z/q]]},c=[pt(i,j),pt(i+1,j),pt(i+1,j+1),pt(i,j+1)];quad(m,c.map(v=>v[0]),c.map(v=>v[1]),GLASS,c.map(v=>v[2]))}};g9(L9-4,q-2,6)}
{const m=G.holo=[],n=72;for(let i=0;i<n;i++)for(const[a,y]of[[0,-1],[1,-1],[1,1],[0,-1],[1,1],[0,1]])m.push((i+a)/n,y,0,0,0,1,17,0,0)}
/* legs: where each joins the body, where its foot rests, and the way it bends (knee and ankle from hip H to foot F, U up) */
const HIPX=[50,20,-10,-40],LEGS=Array.from({length:8},(_,i)=>{const q=i%2?1:-1,j=i>>1;return{q,j,g:(i+j)%2,h:[HIPX[j],6,q*50],f:[[158,52,-52,-150][j],92,q*[118,182,186,142][j]]}}),
 bend=(H,F,U,a,b)=>{const v=sub(F,H),D=Math.max(1,Math.min(Math.hypot(...v),(a+b)*.985)),d=unit(v),u=unit(sub(U,mul(d,dot(U,d)))),c=Math.max(-1,Math.min(1,(a*a+D*D-b*b)/(2*a*D))),K=add(H,add(mul(d,a*c),mul(u,a*Math.sqrt(1-c*c)))),w=sub(F,K),o=unit(sub(u,mul(unit(w),dot(u,unit(w)))));return[H,K,add(add(K,mul(w,.54)),mul(o,b*.09)),F]};
/* many lenses: a cluster round the main one, rows down the front body and round the rear one. Place, direction, size, long barrel or not. 28 at first, about five more with each check, spread over the whole body */
const EYES=(()=>{const A9=[],two=(p,d,k,l)=>{for(const q of[1,-1])A9.push([[p[0],p[1],q*p[2]],unit([d[0],d[1],q*d[2]]),k,l])};
 for(const[x,y,z,a,b,c,k,l]of[[76,-60,18,.9,-.30,.12,.92,1],[66,-54,52,.8,-.3,.45,.74,0],[72,-16,70,.8,-.05,.6,.72,1],[52,-80,30,.65,-.75,.2,.58,0],[40,-46,72,.5,-.35,.8,.54,0],[60,22,60,.8,.25,.6,.52,0]])two([x,y,z],[a,b,c],k,l);
 for(const[x,y,z,a,b,c,k,l]of[[14,-62,46,.2,-.8,.6,.50,0],[8,-24,68,.15,-.25,.95,.56,1],[-24,-20,66,-.1,-.2,.97,.46,0],[-20,-54,44,-.1,-.8,.6,.42,0],[34,16,68,.4,.2,.9,.38,0]])two([x,y,z],[a,b,c],k,l);
 for(const[t,xs,m]of[[.80,[-.70,0,.70],1.17],[1.30,[-.98,-.36,.30,.90],1.04],[1.82,[-.72,-.10,.52],1.04]])xs.forEach((e,i)=>{const o=[Math.sin(e),-Math.cos(e)*Math.cos(t),Math.cos(e)*Math.sin(t)],q=o.reduce((a,v,j)=>a+Math.abs(v/AR[j])**2.3,0)**(-1/2.3),n=unit(o.map((v,j)=>Math.sign(v)*Math.abs(v*q/AR[j])**1.3/AR[j]));two(add(AB,mul(o,q*m)),n,[.60,.74,.50][(i+Math.round(t*3))%3],(i+Math.round(t*2))%2)});
 const h=A9.slice(0,12),b=A9.slice(12),o=[];for(let i=0,j=0;i<b.length;i++,j=(j+7)%b.length)o.push(b[j]);return[...h,...o]})(),
 eyeR=d=>{const y=mul(d,-1),x=unit(cross(y,Math.abs(d[1])<.9?[0,1,0]:[1,0,0]));return[...x,...y,...cross(x,y)]};
const top9=x=>{const f=Math.sqrt(Math.max(.05,1-((x-AB[0])/AR[0])**2));return[AB[1]-AR[1]*f,f]};
/* every part of a check's set: [mesh, directions, place, scale]. g fitted, rd poised, lg at the model */
const HW={key:(g,rd,lg)=>[[-1,-1],[1,-1],[1,1],[-1,1]].map(([a,b])=>['fang',hwR([.86,-a*(.42-.5*lg-.15*rd),-b*(.42-.5*lg-.15*rd)],[0,-a,-b]),[72,a*40,b*40],.34*g]),
 req:(g,rd,lg)=>[[-1,0],[1,0],[0,-1],[0,1]].map(([a,b])=>['fang',hwR([.86,-a*(.5-.5*lg),-b*(.5-.5*lg)],[0,-a,-b]),[72,a*54,b*54],.40*g]),
 guard:(g,rd,lg,t)=>[0,1,2,3,4,5,6].map(i=>{const x=-90-i*22,[y,f]=top9(x);return['rib',hwR([1,(x-AB[0])/AR[0]*.55-.10-.16*rd-.03*Math.sin(t*1.3-i*.7),0],[0,1,0]),[x,y-2-6*g,0],(.30+.60*f)*(.4+.6*g)]}),
 lv:(g,rd)=>[[-34,-52,.62],[-10,-58,.68],[16,-56,.64]].map(([x,y,z])=>['rib',hwR([1,-.10-.14*rd,0],[0,1,0]),[x,y-4*g,0],z*g]),
 tok:g=>[-1,1].map(q=>['pins',[1,0,0,0,1,0,0,0,q],[4,40,q*(44+6*g)],.78*g]),
 prompts:(g,rd,lg,t)=>[-1,1].flatMap(q=>{const o=.10*Math.sin(t*2.1)*(1+2*lg)+.25*rd,d=unit([.72,.62,q*(.30+o)]),p=[66,40,q*24],l=44,e=unit([.35,.86,-q*(.42-o)]);return[['seg',hwR(d,[0,0,-q]),p,.44*g],['fang',hwR(e,[0,0,-q]),add(p,mul(d,l*g)),.56*g]]}),
 img:()=>[],
 ain:g=>[-1,1].map(q=>['pod',[q,0,0,0,1,0,0,0,q],[-146,-34,q*(70+8*g)],.95*g]),
 aout:g=>[-1,1].map(q=>['coil',[...unit([q*.8,0,.6]),0,1,0,...unit([-.6,0,q*.8])],[-218,-38,q*(48+6*g)],.72*g]),fp:()=>[]};
/* hoses: strings of blocks from the front body over the waist into the rear one */
const HOSE=[[[-22,-44,-34],[-50,-150,-66],[-150,-190,-60],[-190,-84,-34]],[[-22,-44,34],[-50,-150,66],[-150,-190,60],[-190,-84,34]],[[-30,-52,0],[-60,-130,0],[-110,-150,0],[-134,-98,0]]];
/* the whole spider in small, in three pieces: the body, and two sets of legs that swing in turn */
{const bake=(m,g,R,p,z)=>{const v=G[g],t=(a,b,c)=>[0,1,2].map(j=>R[j]*a+R[3+j]*b+R[6+j]*c);for(let i=0;i<v.length;i+=9)m.push(...add(p,mul(t(v[i],v[i+1],v[i+2]),z)),...t(v[i+3],v[i+4],v[i+5]),v[i+6],v[i+7],v[i+8])};
 const b=G.tsp=[],I=[1,0,0,0,1,0,0,0,1];bake(b,'thx',I,[0,0,0],1);bake(b,'abd',I,[0,0,0],1);box(b,[0,0,0],[80,60,70],LAYER);lathe(b,[0,0,0],X,[[20,44],[78,44],[90,36],[88,30]],HULL,8,true);lathe(b,[0,0,0],X,[[78,32],[92,22],[98,0]],EMIS,20);
 for(const[p,d,k]of EYES.slice(0,18))lathe(b,p,d,[[-4,16*k],[5,16*k],[9,0]],EMIS,7);
 for(const l of LEGS){const m=G['tl'+l.g]??=[],P=bend(l.h,l.f,[0,-1,0],125,182);[[9,11],[8,7],[7,0]].forEach(([a,b],i)=>{const d=sub(P[i+1],P[i]),n=Math.hypot(...d);lathe(m,P[i],unit(d),[[0,0],[0,a],[n*.3,a+3],[n,b]],HULL,6,true);lathe(m,P[i],unit(d),[[-9,0],[-7,a+5],[7,a+5],[9,0]],i?EMIS:DARK,6)})}}
{const m=G.rot=[];for(const[x,z]of[[1,1],[1,-1],[-1,1],[-1,-1]]){const c=[x*112-30,-26,z*112];rod(m,[x*40-30,-14,z*40],c,9,HULL,8);lathe(m,c,[0,1,0],[[-9,58],[9,58],[9,48],[-9,48],[-9,58]],HULL,20);lathe(m,c,[0,1,0],[[-12,12],[12,12],[16,0]],DARK,10);ring(m,add(c,[0,-9,0]),[0,-1,0],53,2.5,4,EMIS,20);for(const a of[0,1,2]){const t=a*Math.PI/3;box(m,c,[a?14:92,3,a===1?92:14],LAYER)}}}
/* the same sets, each in one piece, for the tiny probes */
for(const k in HW){const m=G['hw_'+k]=[];for(const[g,R,p,z]of HW[k](1,.2,.35,0)){const v=G[g];for(let i=0;i<v.length;i+=9){const t=(a,b,c)=>[0,1,2].map(j=>R[j]*a+R[3+j]*b+R[6+j]*c);m.push(...add(p,mul(t(v[i],v[i+1],v[i+2]),z)),...t(v[i+3],v[i+4],v[i+5]),v[i+6],v[i+7],v[i+8])}}}
/* the rear body in three pieces: a hollow base, and two lids that open sideways to let the small probes out */
{const v=G.abd,a=[],q=[[],[]];for(let i=0;i<v.length;i+=27){const y=(v[i+1]+v[i+10]+v[i+19])/3,z=(v[i+2]+v[i+11]+v[i+20])/3,x=(v[i]+v[i+9]+v[i+18])/3,t=v.slice(i,i+27);(y<AB[1]-3&&x>-236?q[z>0?0:1]:a).push(...t)}
 for(let i=0;i<5;i++)for(let j=-1;j<2;j++)box(a,[AB[0]-44+i*22,AB[1]+14-4*Math.abs(j),j*22],[15,5,15],(i+j)&1?DARK:EMIS);
 for(const z of[-1,1])box(a,[AB[0],AB[1]+2,z*50],[110,4,4],EMIS);
 G.abd=a;G.abl=q[0];G.abr=q[1]}
/* the console: one slab for wide screens, one for narrow ones; positions are shared with the page's buttons */
const DECK={w:{T:[660,718,30],p:-.60,hr:.755,ctr:[0,-60],body:[[0,-214],[150,-216],[270,-212],[342,-182],[384,-100],[404,0],[414,110],[410,208],[380,254],[338,240],[300,208],[250,187],[190,181],[90,181]],pan:[0,-38,440,312],btn:[298,-62],go:[298,-62,124,124],stk:[-298,-62],pad:126,ant:[318,-172,62,.46],bump:[292,-202,124,46],grip:[[374,176,32,58]],logo:[0,142,31]},
 n:{T:[350,1392,30],p:-.56,hr:1,ctr:[0,-20],body:[[0,-440],[160,-442],[290,-436],[340,-392],[347,-200],[345,20],[347,200],[342,330],[304,402],[244,404],[190,378],[100,370]],pan:[0,-137,652,574],btn:[222,268],go:[222,268,150,150],stk:[-222,268],pad:158,ant:[327,220,96,1.5708],bump:[256,-428,130,44],grip:[],logo:[0,276,62]}};
const HX=[-Math.PI/6,Math.PI*11/6],outline=B=>{const h=[...B.filter(p=>p[0]>0),...[...B].filter(p=>p[0]>0).reverse().map(([x,y])=>[-x,y])],P=[];h.forEach((p1,i)=>{const n=h.length,p0=h[(i+n-1)%n],p2=h[(i+1)%n],p3=h[(i+2)%n];for(let k=0;k<6;k++){const t=k/6;P.push([0,1].map(a=>.5*(2*p1[a]+(p2[a]-p0[a])*t+(2*p0[a]-5*p1[a]+4*p2[a]-p3[a])*t*t+(3*p1[a]-p0[a]-3*p2[a]+p3[a])*t*t*t)))}});return P},
 shrink=(P,w)=>P.map((p,i)=>{const a=P[(i+P.length-1)%P.length],b=P[(i+1)%P.length],d=[b[0]-a[0],b[1]-a[1]],l=Math.hypot(...d)||1;return[p[0]-d[1]/l*w,p[1]+d[0]/l*w]});
const rrect=(w,h,q,x=0,y=0)=>{const P=[];for(let c=0;c<4;c++)for(let i=0;i<=5;i++){const a=(c+i/5)*Math.PI/2,sx=c===0||c===3?1:-1,sy=c<2?1:-1;P.push([x+sx*(w/2-q)+q*Math.cos(a),y+sy*(h/2-q)+q*Math.sin(a)])}return P},
 slab=(m,P,I,a,b,t,w=2)=>{const n=P.length,c=P.ctr?[...P.ctr,0]:mul(P.reduce((u,p)=>add(u,[...p,0]),[0,0,0]),1/n);for(let i=0;i<n;i++){const j=(i+1)%n,A=P[i],B=P[j],q=unit(sub(mul(add([...A,0],[...B,0]),.5),c));quad(m,[[...A,a],[...B,a],[...B,b-w],[...A,b-w]],q,t);quad(m,[[...A,b-w],[...B,b-w],[...I[j],b],[...I[i],b]],unit(add(q,Z)),t);quad(m,[[c[0],c[1],b],[...I[i],b],[...I[j],b],[c[0],c[1],b]],Z,t)}},
 plate=(m,x,y,w,h,q,a,b,t,v=2)=>slab(m,rrect(w,h,q,x,y),rrect(w-2*v,h-2*v,q-v,x,y),a,b,t,v),
 trace=(m,x,y,w,h,q,z,v)=>{const P=rrect(w,h,q,x,y),I=rrect(w-2*v,h-2*v,Math.max(.5,q-v),x,y);P.forEach((p,i)=>{const j=(i+1)%P.length;quad(m,[[...p,z],[...P[j],z],[...I[j],z],[...I[i],z]],Z,EMIS)})};
/* the ModeLLens lockup, cut into the face: shading comes from the same metal as the face around it */
for(const k in DECK){const[x,y,h]=DECK[k].logo,w=h*760/240/2,m=G['logo_'+k]=[];quad(m,[[x-w,y-h/2,.7],[x+w,y-h/2,.7],[x+w,y+h/2,.7],[x-w,y+h/2,.7]],Z,BODY,[[.001,0],[1,0],[1,1],[.001,1]])}
for(const k in DECK){const c=DECK[k],m=G['deck_'+k]=[],P=outline(c.body),I=shrink(P,16),I2=shrink(P,9);P.ctr=I2.ctr=c.ctr;slab(m,I2,P,-52,-34,BODY,14);slab(m,P,I,-34,0,BODY,15);I2.forEach((p,i)=>{const j=(i+1)%P.length,a=P[i],b=P[j],n=unit([p[0],p[1],0]);quad(m,[[a[0],a[1],-17],[b[0],b[1],-17],[b[0],b[1],-20],[a[0],a[1],-20]],n,EMIS)});{const A=shrink(P,17),B=shrink(P,19.4);A.forEach((p,i)=>{const j=(i+1)%A.length;if(k!=='w')return;quad(m,[[...A[i],.8],[...A[j],.8],[...B[j],.8],[...B[i],.8]].map(q=>[q[0],q[1],.8]),Z,EMIS)})}
 for(const s of[1,-1])for(const[x,y,w,h]of c.grip)for(let i=0;i<7;i++)plate(m,s*(x-i*1.5),y-h/2+i*h/6,w,8,4,0,3,DARK,1.5);
 /* trackpad: glass in a thin frame. Its dots light under the finger */
 {const[x,y]=c.stk,v=c.hr,R=82*v,g=G['pad_'+k]=[],h=(P,t)=>lathe(m,[x,y,0],Z,P,t,6,true,HX);h([[0,90*v],[7,88*v],[10,85.5*v],[10,83*v],[3,81*v]],TRIM);h([[1,95*v],[2.6,95*v],[2.6,97.4*v],[1,97.4*v]],EMIS);h([[3,83*v],[3,0]],DARK);for(let i=0;i<6;i++){const p=[0,1].map(q=>{const a=(i+q)*Math.PI/3;return[Math.cos(a),Math.sin(a)]}),e=p.map(q=>[x+R*q[0],y+R*q[1],4.2]),u=p.map(q=>[q[0]/2+.5,q[1]/2+.5]);quad(g,[[x,y,4.2],e[0],e[1],[x,y,4.2]],Z,PANE,[[.5,.5],u[0],u[1],[.5,.5]])}}
 /* run: the same glass on the other side. Nothing on it moves; see goTex */
 {const[x,y]=c.btn,v=c.hr,R=82*v,g=G['run_'+k]=[],h=(P,t)=>lathe(m,[x,y,0],Z,P,t,6,true,HX);h([[0,90*v],[7,88*v],[10,85.5*v],[10,83*v],[3,81*v]],TRIM);h([[1,95*v],[2.6,95*v],[2.6,97.4*v],[1,97.4*v]],EMIS);h([[3,83*v],[3,0]],DARK);for(let i=0;i<6;i++){const p=[0,1].map(q=>{const a=(i+q)*Math.PI/3;return[Math.cos(a),Math.sin(a)]}),e=p.map(q=>[x+R*q[0],y+R*q[1],4.2]),u=p.map(q=>[q[0]/2+.5,q[1]/2+.5]);quad(g,[[x,y,4.2],e[0],e[1],[x,y,4.2]],Z,PANE,[[.5,.5],u[0],u[1],[.5,.5]])}}
 /* shoulders and the aerials set flush in the shell */
 {const g=G['ant_'+k]=[],[x,y,l,an]=c.ant,[bx,by,bw,bh]=c.bump;for(const s of[1,-1]){plate(m,s*bx,by,bw,bh,20,-46,-15,TRIM,9);const tr=P=>{const co=Math.cos(s*an),si=Math.sin(s*an);return P.map(p=>[s*x+p[0]*co-p[1]*si,y+p[0]*si+p[1]*co])},A=tr(rrect(l,11,5.4)),B=tr(rrect(l-3,8,3.9)),C=tr(rrect(l-14,2.8,1.3));slab(m,A,B,0,2.2,DARK,1);slab(g,C,C,2.2,2.8,EMIS,0)}}}
/* the touch panel: a sheet of glass in a thin frame */
for(const k in DECK){const[x,y,w,h]=DECK[k].pan,g=G['deck_'+k],m=G['pane_'+k]=[];plate(g,x,y,w+12,h+12,15,0,3.4,TRIM,2);plate(g,x,y,w+5,h+5,12,2,3.8,DARK,.6);quad(m,[[x-w/2,y-h/2,4.2],[x+w/2,y-h/2,4.2],[x+w/2,y+h/2,4.2],[x-w/2,y+h/2,4.2]],Z,PANE,[[0,0],[1,0],[1,1],[0,1]])}

/* Probe all: a small target, and the small probe that visits it */
{const m=G.mini=[],mg=G.minig=[];let sd=5;const rnd=()=>(sd=sd*16807%2147483647)/2147483647;ball(m,[0,0,0],12,EMIS);for(let x=-2;x<3;x++)for(let y=-2;y<3;y++)for(let z=-2;z<3;z++){const q=Math.abs(x/2.4)**2.6+Math.abs(y/2.4)**2.6+Math.abs(z/2.4)**2.6;if(q>1.12||q<.24||(y===0&&rnd()<.72)||rnd()<.10)continue;const j=()=>(rnd()-.5)*2,c=[x*9.4+j(),y*9.4+j(),z*9.4+j()];box(m,c,[8.3,8.3,8.3],rnd()<.5?DARK:TRIM);
 for(const[u,n]of[[[1,0,0],[0,0,1]],[[-1,0,0],[0,0,-1]],[[0,0,-1],[1,0,0]],[[0,0,1],[-1,0,0]]]){const o=add(c,mul(n,4.4)),P=(a,b)=>add(add(o,mul(u,a*4)),[0,b*4,0]);quad(mg,[P(-1,-1),P(1,-1),P(1,1),P(-1,1)],n,15+.9*Math.abs(Math.sin(c[0]*3.1+c[1]*7.7+c[2]*5.3+n[0]*2)),[[0,0],[1,0],[1,1],[0,1]])}}for(let i=0;i<5;i++){const a=i*1.3+.5;box(m,[31*Math.cos(a),25*Math.sin(a*1.4),16*Math.sin(a)],[4,4,4],TRIM)}}
{const m=G.drone=[];lathe(m,[0,0,0],X,[[-46,4],[-44,7],[-37,8.4],[-36,5.4],[-34,8.4],[-27,10],[-26,6.6],[-24,10],[-17,11.6],[-16,8]],DARK,20);
 /* a cube of eight chamfered blocks round a dark core; the front four slide apart to let the hooks out */
 const cb=(m,c,h,q,t)=>{const p=(v)=>add(c,v),sg=[-1,1];for(let a=0;a<3;a++){const b=(a+1)%3,d=(a+2)%3,V=(x,y,z)=>{const v=[0,0,0];v[a]=x;v[b]=y;v[d]=z;return v},k=h.map(x=>x-q);
   for(const s of sg)quad(m,[[-1,-1],[1,-1],[1,1],[-1,1]].map(([y,z])=>p(V(s*h[a],y*k[b],z*k[d]))),V(s,0,0),t);
   for(const s of sg)for(const u of sg)quad(m,[[s*h[b],u*k[d],-1],[s*k[b],u*h[d],-1],[s*k[b],u*h[d],1],[s*h[b],u*k[d],1]].map(([y,z,x])=>p(V(x*k[a],y,z))),unit(V(0,s,u)),t)}
  for(const x of sg)for(const y of sg)for(const z of sg){const k=h.map(v=>v-q),A=p([x*h[0],y*k[1],z*k[2]]),B=p([x*k[0],y*h[1],z*k[2]]),C=p([x*k[0],y*k[1],z*h[2]]);quad(m,[A,B,C,C],unit([x,y,z]),t)}};
 cb(m,[-17,0,0],[2.5,9,9],1.5,TRIM);cb(m,[0,0,0],[13,12.6,12.6],1,DARK);
 for(const y of[-1,1])for(const z of[-1,1])cb(m,[-8,y*8,z*8],[6.9,6.9,6.9],1.6,HULL);
 for(const[a,s]of[[1,1],[1,-1],[2,1],[2,-1]]){const c=[0,0,0],h=[4.6,4.6,4.6];c[a]=s*14.2;h[a]=1.8;cb(m,c,h,1,TRIM);const e=[0,0,0],g=[2.6,2.6,2.6];e[a]=s*15.8;g[a]=.7;cb(m,e,g,.4,EMIS)}
 cb(m,[14,0,0],[2,5.4,5.4],1.2,TRIM);cb(m,[16,0,0],[1,3.4,3.4],.6,EMIS);
 cb(G.dblk=[],[8,8,8],[6.9,6.9,6.9],1.6,HULL);
}
/* one long hook, hinged at its root: out, forward, then back in to a point */
{const m=G.hook=[],B=[[0,0,0],[6,17,0],[31,17,0],[33,-7,0]],at=t=>{const u=1-t;return[0,1,2].map(i=>u*u*u*B[0][i]+3*u*u*t*B[1][i]+3*u*t*t*B[2][i]+t*t*t*B[3][i])};ball(m,[0,0,0],3.8,TRIM);for(let i=0;i<12;i++)rod(m,at(i/12),at((i+1)/12),.35+3*(1-i/12)**.8,i<5?HULL:EMIS,9)}

/* ---- renderer ---- */
/* ---- renderer ---- */
const DIST=2100,U={},PU={},A3={};let tex=null,prog,post,vb,qb,qa,fb=[],fw=0,fh=0;
const COMMON=`precision highp float;
float h1(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
float ns(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(h1(i),h1(i+vec2(1,0)),f.x),mix(h1(i+vec2(0,1)),h1(i+vec2(1,1)),f.x),f.y);}
`;
box(G.unit=[],[0,0,0],[1,1,1],DARK);{const mk=(v,f)=>{const p=gl.createProgram();for(const[t,c]of[[gl.VERTEX_SHADER,v],[gl.FRAGMENT_SHADER,f]]){const x=gl.createShader(t);gl.shaderSource(x,c);gl.compileShader(x);if(!gl.getShaderParameter(x,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(x));gl.attachShader(p,x)}gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(p));return p};
 prog=mk(`precision highp float;attribute vec3 p,n;attribute float m;attribute vec2 t;uniform mat3 R;uniform vec3 T,O,Q;uniform float s,k,D;uniform vec2 C,K;uniform vec3 pal[9],B0,B1,B2,B3;uniform float cab,rad,len,t0,wave,flow,time,taper,lk,ll,soft,und,phs,hel,grow,opn,own,sha;uniform vec3 shp;uniform vec4 SK[22];uniform float AL[9];varying vec3 vn,vc,vp;varying vec2 vt;varying float vm,wz;
float bd(float h,float a,float b){return smoothstep(a-.06,a+.06,h)*(1.-smoothstep(b-.06,b+.06,h));}
/* outline of one link: h along it, a around it */
float r1(float h,float a,float i){float x=2.*h-1.;
 if(lk<.5)return 1.12-.34*h;
 if(lk<1.5)return .46+.74*sqrt(max(0.,1.-x*x));
 if(lk<2.5)return mix(.62,1.26,bd(h,.28,.78));
 if(lk<3.5)return mix(.58,.98/cos(mod(a,1.0472)-.5236),bd(h,.14,.90));
 if(lk<4.5)return .74+.22*bd(h,.2,.8)+.95*pow(max(0.,cos(a*3.)),4.)*bd(h,.30,.62);
 if(lk<5.5)return mix(.55,.82/cos(mod(a+.5236*mod(i,2.),1.5708)-.7854),bd(h,.12,.92));
 if(lk<6.5)return h<.70?mix(.62,1.02,bd(h,.05,.66)):.40+.58*sqrt(max(0.,1.-pow((h-.85)/.15,2.)));
 return .92+.30*sin(a*2.+h*6.2832);}
float rr(float h,float a,float i){return mix(.94+.10*sqrt(max(0.,1.-pow(2.*h-1.,4.))),r1(h,a,i),soft);}
/* a tap: the cells shake from the place that was hit outwards, each at its own pace, and settle */
vec3 shv(float sd){float l=sha-length(p-shp)/1500.;return l<=0.?vec3(0.):exp(-l*4.6)*8.*vec3(sin(l*88.+sd*190.),sin(l*97.+sd*130.),sin(l*79.+sd*70.));}
void main(){vec3 a=R*((Q+(p-Q)*k+O*(1.-k))*s)+T;vn=R*n;vp=p;vt=t;if(own<.5&&m>8.9&&m<9.95){if(abs(n.x)>.5)vt=vec2(n.x>0.?1.-t.y:t.y,t.x);else if(abs(n.y)>.5)vt=t.yx;}
 if(cab>2.5){float t=p.x,u=1.-t;vec3 d=3.*u*u*(B1-B0)+6.*u*t*(B2-B1)+3.*t*t*(B3-B2);vec2 e=normalize(vec2(-d.y,d.x)+vec2(1e-3,0.));a=u*u*u*B0+3.*u*u*t*B1+3.*u*t*t*B2+t*t*t*B3+vec3(e*p.y*rad*mix(1.,1.-taper,t),0.);vn=vec3(d.x<0.?-1.:1.,0.,0.);vp=vec3(t*ll,p.y,t);}
 else if(cab>1.5){float N=len,q=1.-taper,u0=min(1.,(1.-pow(q,m/N))/taper),u1=min(1.,(1.-pow(q,(m+1.)/N))/taper),um=.5*(u0+u1),lf=grow*(N+6.)-m,v=smoothstep(0.,1.,lf),x=um*8.;int k0=int(min(floor(x),7.));
  float t=mix(AL[k0],AL[k0+1],x-float(k0)),u=1.-t,w=rad*(1.-taper*um)*mix(.26,1.,clamp(lf/6.,0.,1.))+hel*smoothstep(.6,1.,um);vec3 d=normalize(3.*u*u*(B1-B0)+6.*u*t*(B2-B1)+3.*t*t*(B3-B2)),e=normalize(cross(d,vec3(.13,.21,1.))),f=cross(e,d);
  a=u*u*u*B0+3.*u*u*t*B1+3.*u*t*t*B2+t*t*t*B3+e*und*sin(3.14159*um)*sin(um*9.-time*1.2+phs)+d*(p.x*.90*v-.5*(1.-v))*(u1-u0)*ll+(e*p.y+f*p.z)*w*.93*v;vn=d*n.x+e*n.y+f*n.z;vp=vec3((t0+um)*420.,0.,0.);}
 else if(cab>.5){float t=p.x,u=1.-t;vec3 d=3.*u*u*(B1-B0)+6.*u*t*(B2-B1)+3.*t*t*(B3-B2),e=normalize(cross(d,vec3(.13,.21,1.)));float G=p.x*.5+t0,en=sin(3.14159*G),wv=G*11.-time*1.1+phs;vec3 wo=e*und*en*sin(wv);d+=e*und*.5*(3.14159*cos(3.14159*G)*sin(wv)+11.*en*cos(wv));e=normalize(cross(d,vec3(.13,.21,1.)));vec3 f=cross(e,normalize(d));
  if(hel>.01){float hr=hel*(1.-taper*pow(G,.8))*smoothstep(0.,.07,G)*(1.-smoothstep(.90,1.,G)),ha=G*40.+time*.5;wo+=hr*(e*cos(ha)+f*sin(ha));d+=hr*20.*(f*cos(ha)-e*sin(ha));}
  d=normalize(d);e=normalize(cross(d,vec3(.13,.21,1.)));f=cross(e,d);vec3 q=p.y*e+p.z*f;float g=p.x*len/16.,h=fract(g+.0001),i=floor(g+.0001),an=atan(p.z,p.y),r0=rr(h,an,i),rh=(rr(min(h+.05,1.),an,i)-rr(max(h-.05,0.),an,i))*10.,ra=(rr(h,an+.12,i)-rr(h,an-.12,i))/.24;a=u*u*u*B0+3.*u*u*t*B1+3.*u*t*t*B2+t*t*t*B3+wo+q*rad*(1.-smoothstep(grow-.05,grow,G))*(1.-taper*pow(G,.8))*(1.+step(.01,und)*.07*exp(-pow((G-.5)*110.,2.)))*r0;vn=normalize(q-(p.y*f-p.z*e)*ra/r0-d*clamp(rh*rad/ll,-2.5,2.5));vt.x=p.x*.5+t0;vp=vec3(p.x*len,p.yz);}
 if(cab<.5&&m>8.9&&m<9.95){float dy=opn*(p.y<-126.?-26.:p.y>153.?42.:p.y>69.?20.:0.),sd=(m-9.)/.9,ph=fract(p.x/420.+.5-wave+sd*.10),o=length(p)>205.?1.:0.;if(own>.5){float la=floor((p.x+3.)/44.);a=R*((Q+(p-Q)*k+O*(1.-k)+vec3(opn*la*5.,normalize(p.yz+.001)*(.8+1.6*opn)*sin(time*.7+sd*40.)))*s)+T;}
  else{float dn=0.;for(int i=0;i<22;i++){float q=1.-smoothstep(44.,74.,length(p-SK[i].xyz));dn=max(dn,q*SK[i].w);}
  a=R*((p*(1.-.24*dn)+vec3(0.,dy,0.)+normalize(p)*(flow*26.*sd*pow(1.-ph,10.)+1.5*sin(time*.7+sd*40.)+o*7.*sin(time*.4+sd*25.))+shv(sd))*s)+T;}}
 float w=D-a.z,f=D+1300.,e=D-900.;wz=a.z;gl_Position=vec4((a.x-C.x)*K.x*D,-(a.y-C.y)*K.y*D,(f+e)/(f-e)*w-2.*f*e/(f-e),w);vc=pal[m>8.9||cab>1.5?0:int(m+.5)];vm=cab>1.5&&cab<2.5?9.+.88*fract(sin(m*12.9898+phs*3.7)*43758.5453):m;}`,
 COMMON+`varying vec3 vn,vc,vp;varying vec2 vt;varying float vm,wz;uniform float own,day,low,em,flow,pulse,wave,time,und,rad,taper,ll,hel;uniform vec3 hot,host,fog,Ax,pal2,pal2h;uniform sampler2D X,GX;uniform float gly,glt,grow,phs,lk;
/* one symbol on a face: q its brightness, from a wave that runs down */
vec2 sym(vec2 uv,float sd,vec3 p,float H){float id=floor(fract(sin(floor(glt*(.7+2.2*sd)+sd*31.)*12.9898+sd*78.233)*43758.5453)*96.);vec2 u=(uv-.5)*1.12+.5;float al=texture2D(GX,(vec2(mod(id,16.),floor(id/16.))+clamp(u,.02,.98))/vec2(16.,8.)).r;
 float q=pow(1.-fract(glt*.30-p.y/H+.35*sin(p.x*7.3/H)+.30*sin(p.z*9.1/H+2.)),2.2);return vec2(smoothstep(.35,.65,al),q)*vec2(gly*step(.18,fract(sd*57.3)),1.);}
vec3 env(vec3 r){float u=-r.y;vec3 c=mix(vec3(.010,.013,.018),vec3(.05,.06,.075),smoothstep(-.3,.9,u));
 c+=vec3(.95,1.,1.08)*smoothstep(.50,.62,u)*smoothstep(.93,.82,u)*smoothstep(.62,.45,abs(r.x+.15))*.85;
 c+=mix(vec3(.30,.42,.62),host,.45)*smoothstep(.62,.95,r.x)*.95;c+=hot*smoothstep(.70,.97,-r.x)*.14;c+=vec3(.10,.12,.15)*smoothstep(.02,.0,abs(u-.08))*.8;
 return mix(c,vec3(.13,.14,.155)+c*.75+vec3(.20,.21,.22)*smoothstep(-.2,.9,u),day);}
/* a fine line of light. lk 1 carries data: bits run along it in bursts, an unfinished one thins out into single bits, a finished one ends on a square contact */
float h1(float x){return fract(sin(x*12.9898+phs*78.233)*43758.5453);}
void holo(){float t=vp.z,s=vp.x,y=vp.y;if(t>grow)discard;float a,c,pk=0.,head=0.,w=max(rad,1.),aa=1.3/w,run=clamp(flow,0.,1.),open_=step(grow,.999);
 if(lk>.5){float v=s/7.-time*(5.+17.*run)*(.75+.5*fract(phs*.37)),q=floor(v),bit=step(.42,h1(q))*step(.10,fract(v)),burst=step(.52-.14*run,h1(floor(q/9.)+31.)),u=t/max(grow,.01),core=smoothstep(.30+aa,.30,abs(y));
  pk=bit*burst;c=core;a=core*(.26+.10*run+pk*(.55+.45*run))+pk*(1.-y*y)*.22;
  float thin=mix(1.,step(h1(floor(s/6.)+7.),1.-smoothstep(.45,1.,u))*(1.-smoothstep(.55,1.,u)),open_);a*=thin;
  float rem=s*(1.-t)/max(t,.01);a=mix(a,.95,(1.-open_)*step(rem,2.*w)*step(.02,t));}
 else{pk=pow(fract(s/230.+time*.55+phs*.37),7.);c=smoothstep(.20+aa,.20,abs(y));a=c*(.52+.30*run+.9*pk*run)+(1.-abs(y))*(1.-abs(y))*.20;a*=.80+.20*step(.22,fract(s/11.));}
 a*=smoothstep(0.,.02,t)*em*(1.-clamp(-wz/1000.,0.,.85));a=clamp(a*mix(1.,1.9,day),0.,1.);
 vec3 q=mix(hot*mix(1.,.85,day),mix(vec3(1.,.95,.86),hot*.50,day),clamp(c*.45+pk*.4*run+head*.5,0.,.8));gl_FragColor=vec4(q*a,a*mix(mix(.45,1.,day),1.,low));}
void main(){if(vm>16.5){holo();return;}vec3 n=normalize(vn);if(n.z<0.)n=-n;vec3 r=reflect(vec3(0.,0.,-1.),n),L=normalize(vec3(-.35,-.8,.5)),c=vc;float fr=pow(1.-n.z,4.),d=max(dot(n,L),0.),e=0.;
 vec3 ho=mix(host,hot,own);if(vm>8.9&&vm<9.95){float sd=(vm-9.)/.9;vec2 g=min(vt,1.-vt);float ed=smoothstep(.07,.03,min(g.x,g.y)),ph=fract(vp.x/420.+.5-wave+sd*.10),act=flow*pow(1.-ph,6.)*step(.25,sd);
  c=mix(vec3(.036,.042,.052),vec3(.17,.18,.20),day)*(1.+sd)*(.5+d)+env(r)*mix(.34+.40*sd+fr*.6,.16+.16*sd,day)*(1.+ed*1.8)+ed*mix(vec3(.050,.058,.070),vec3(.10),day);
  float lit=step(.80,sd)*(.55+.45*sin(time*(.4+sd)+sd*90.)),sl=smoothstep(.10,.06,abs(vt.y-.5))*step(.18,vt.x)*step(vt.x,.18+.64*fract(sd*37.));c+=ho*(lit*sl*mix(.9,.35+1.5*em,own)+act*(.30+.7*ed)+own*ed*em*.10);c*=1.+own*mix(.55,.45,day);c/=1.+own*.55*max(c.r,max(c.g,c.b));
  float inn=smoothstep(1.05,.55,own>.5?length(vec3((vp.x+48.)/128.,vp.yz/92.))+.12:length(vp/vec3(172.,226.,150.)))*(own>.5?step(.99,own):1.);c+=ho*inn*.55;e=min(1.,lit*sl*.8+act*(.25+.5*ed)+inn*.2);if(own<.5&&gly>.01){vec2 g2=sym(vt,sd,vp,520.);vec3 k=mix(host*(.34+.95*g2.y),vec3(1.,.95,.84),smoothstep(.72,1.,g2.y)*.8);c=mix(c*(1.-.35*gly),k,g2.x);e=max(e*(1.-.4*gly),g2.x*g2.y*.75);}}
 else if(vm>14.5){vec2 g2=sym(vt,(vm-15.)/.9,vp,60.);if(g2.x<.4)discard;c=mix(hot*(.40+.9*g2.y),vec3(1.,.95,.84),smoothstep(.6,1.,g2.y)*.8);e=g2.y*.7;}
 else if(vm>9.95&&vm<10.5){c=hot*(.16+.62*d)*mix(.55,.8,day)+env(r)*(.30+fr)+hot*em*(.35+.75*pow(max(n.z,0.),2.));e=min(1.,em*.6);}
 else if(vm>13.5){vec3 t=texture2D(X,vt).rgb;c=t*1.06+vec3(.012,.015,.019)+env(r)*.035;e=min(1.,max(t.r,max(t.g,t.b))*.22);}
 else if(vm>12.5){c=mix(vec3(.150,.166,.190),vec3(.098,.107,.122),day)*(.40+1.15*d)+env(r)*mix(.16,.09,day)+vec3(.30,.33,.38)*fr+hot*em*.035;}
 else if(vm>11.5){vec3 a=pal2h;float cut=0.,amb=0.,shd=0.;
  if(vt.x>0.){vec2 o=vec2(.0062,.0196);vec4 t=texture2D(X,vt);cut=t.r;amb=t.g;vec2 g=vec2(texture2D(X,vt+vec2(o.x,0.)).r-texture2D(X,vt-vec2(o.x,0.)).r,texture2D(X,vt+vec2(0.,o.y)).r-texture2D(X,vt-vec2(0.,o.y)).r);
   shd=cut*(1.-texture2D(X,vt-o*vec2(.8,1.7)).r);n=normalize(n+vec3(g.x,g.y*.81,-g.y*.58)*1.5);r=reflect(vec3(0.,0.,-1.),n);d=max(dot(n,L),0.);}vec3 q=normalize(r+vec3(vp.x*.0022,vp.y*.0034-.10,0.));float g=ns(vp.xy*.045)*.6+ns(vp.xy*.21)*.4,sc=ns(vec2(vp.x*.02,vp.y*.9));
  c=a*(mix(.36,.55,day)+d*mix(.62,.6,day))*(mix(.93,.96,day)+mix(.12,.07,day)*g)+env(q)*(a*1.6+.16+fr*.9)*mix(.42*(.9+.2*sc),.74,day)+mix(vec3(.30,.33,.38),vec3(.10),day)*fr;
  c=mix(c,mix(c*mix(.20,.30,day),pal2*(.30+.75*d),amb*.92),cut)*(1.-.55*shd);}
 else if(vm>10.5){c=mix(vec3(.022,.028,.036),vec3(.012,.015,.020),day)*(.6+d)+env(r)*mix(.10,.055,day)+vec3(.05,.07,.09)*fr*.8;}
 else if(vm>6.5&&vm<7.5){vec3 t=texture2D(X,vt).rgb;vec2 g=fract(vt*vec2(28.,14.));g=min(g,1.-g);float sm=smoothstep(.0,.07,min(g.x,g.y)),l=max(t.r,max(t.g,t.b)),sw=flow*exp(-pow((fract(vt.x*.5-wave+vt.y*.12)-.5)*16.,2.));
  c=mix(vec3(.034,.040,.050),vec3(.105,.112,.128),day)*(.5+d)*(.72+.56*fract(sin(dot(floor(vt*vec2(28.,14.)),vec2(12.99,78.23)))*4375.5))+env(r)*mix(.26,.07,day)+(1.-sm)*mix(vec3(.040,.047,.058),vec3(.06),day);c=c*(1.-.75*l)+t*(.72+.48*sm)+host*sw*(.12+.5*l);e=min(1.,l*mix(.42,.05,day)+sw*.2);}
 else if(vm>4.5&&vm<5.5){c=hot*(.10+em*(.55+.8*pow(max(n.z,0.),3.)));e=min(1.,em);}
 else if(vm>5.5&&vm<6.5){float a=ns(vp.xy*.022+time*.22)*.6+ns(vp.zy*.05+vp.xy*.03-time*.2)*.4,fl=pow(1.-abs(2.*a-1.),7.),fc=pow(max(n.z,0.),1.6),rg=smoothstep(.80,1.,sin(vp.y*.42+a*3.));float w=.10+.30*fc+.85*fl+.30*rg*fc+flow*.30*(.5+.5*sin(wave*6.2832));c=mix(ho*w,vec3(1.),.22*fl*fc);e=min(1.,w);}
 else{vec2 q=abs(n.z)>.6?vp.xy:abs(n.y)>.6?vp.xz:vp.zy;float g=ns(q*.045)*.6+ns(q*.21)*.4,sc=ns(vec2(q.x*.9,q.y*.06)),metal=1.;
  if(vm>7.5){float h=fract(vp.x/16.);c*=mix(.25,1.,smoothstep(.02,.16,h))*(1.-.25*h);metal=1.15*smoothstep(.0,.12,h);g=.6;}
  vec3 a=c;c=a*(mix(.10,.55,day)+d*mix(.55,.6,day))*(mix(.86,.95,day)+mix(.26,.08,day)*g);
  if(vm>2.5&&vm<3.5){float q=length(vt),k=atan(vt.y,vt.x);vec2 s=vt-vec2(.16,-.10)*(1.-q);float o=length(s),hx=cos(mod(atan(s.y,s.x)+.5236,1.0472)-.5236)*o;
   c=vec3(.006,.007,.010)+vec3(.030,.034,.042)*smoothstep(.30,1.,q);c+=vec3(.05,.055,.065)*(smoothstep(.02,.0,abs(o-.78))+smoothstep(.014,.0,abs(o-.62))*.8);
   float bl=fract(k*8./6.2832+o*1.1);c+=vec3(.022,.024,.028)*smoothstep(.36,.38,hx)*smoothstep(.60,.58,o)*(.35+bl);c+=hot*(.05+.9*em)*smoothstep(.36,.0,hx)*smoothstep(.0,.36,hx)*.8;
   c+=env(r)*mix(.85,.45,day)*smoothstep(1.,.9,q)*mix(vec3(1.,.93,.82),vec3(.82,.95,.93),smoothstep(-.5,.5,vt.x));c+=vec3(.55,.6,.66)*smoothstep(.05,.0,abs(o-.90+.05*vt.x))*smoothstep(.1,.9,-vt.x)*.5;c+=host*.10*smoothstep(.55,1.,q)*smoothstep(-.2,.8,vt.y);{float tk=smoothstep(.22,.10,abs(fract(k*24./6.2832)-.5))*smoothstep(.80,.83,o)*smoothstep(.93,.90,o);c+=vec3(.26,.28,.31)*tk;c+=vec3(1.,.98,.94)*(smoothstep(.115,.085,length(vt-vec2(-.36,-.42)))*.95+smoothstep(.055,.035,length(vt-vec2(.34,.40)))*.45);c+=mix(vec3(.10,.04,.16),vec3(.02,.12,.10),q)*smoothstep(.62,.66,o)*smoothstep(.78,.74,o)*.55;}float gl=max(0.,em-.42);c+=hot*gl*(1.5*smoothstep(.36,.0,o)+.35*smoothstep(.95,.3,o));e=min(1.,em*.4*smoothstep(.4,.0,o)+gl*smoothstep(.5,.0,o));}
  else c+=env(r)*(a*1.6+.16+fr*.9)*metal*mix((.72+.42*g)*(.94+.10*sc),.88+.12*g,day);
  if(vm>7.5&&und>0.){float R1=rad*(1.-taper*pow(vt.x,.8)),an=atan(vp.z,vp.y)-1.98,h=fract(vp.x/16.)-.5,cr=min(ll*.44,R1*.46),q=length(vec2(h*ll,an*R1))/cr;
   c=mix(c,mix(vec3(.27,.30,.34),vec3(.50,.53,.57),day)*(.45+.75*d),smoothstep(1.,.86,q)*.9);c=mix(c,vec3(.012,.014,.018),smoothstep(.62,.48,q));c+=hot*em*.55*smoothstep(.34,.1,q);
   float b=smoothstep(.0052,.0034,abs(vt.x-.5));c=mix(c,hot*(.25+.75*em)*(.55+.6*max(n.z,0.)),b);e=max(e,b*em*.8);}
  if(vm>7.5&&hel>.01){float h=fract(vp.x/16.);c=mix(c,hot*(.22+.62*d+.35*max(n.z,0.))*em,.72*smoothstep(.10,.30,h));e=max(e,.55*em*smoothstep(.1,.3,h));}
  if(vm>7.5&&flow>0.){float b=fract(vt.x*3.-pulse),w=flow*pow(b,5.)*smoothstep(1.,.985,b);c+=hot*w*1.05;e=max(e,min(1.,w));}}
 float mx=max(c.r,max(c.g,c.b));if(mx>1.)c=mix(c/mx,vec3(1.),min(.12,(mx-1.)*.1));c=mix(c,fog,clamp(-wz/1000.,0.,.85));gl_FragColor=vec4(c,mix(1.,e,low));}`);
 post=mk('attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}',COMMON+`uniform sampler2D A,B;uniform vec2 res,step_,C2,K2;uniform float mode,day,thr,floorY,baseY,time;uniform vec3 fog,host,hot;uniform vec4 tw;
void main(){vec2 u=gl_FragCoord.xy/res;
 if(mode<.5){vec4 s=vec4(0.);float w=0.;for(int i=-6;i<=6;i++){float f=float(i),g=exp(-f*f*.09);vec4 t=texture2D(A,u+step_*f);s+=vec4(t.rgb*mix(1.,t.a,step(.001,step_.x)),t.a)*g;w+=g;}gl_FragColor=vec4(s.rgb/w,1.);}
 else if(mode<1.5){gl_FragColor=vec4(texture2D(A,u).rgb*mix(.62,.25,day),0.);}
 else{vec2 p=C2+(u*2.-1.)*vec2(1.,-1.)/K2;float y=p.y;vec3 c=fog*mix(mix(.55,.92,day),1.05,smoothstep(floorY-760.,floorY,y));
  /* machine hall, out of focus */
  for(int l=0;l<2;l++){float f=float(l),W=mix(92.,150.,f),i=floor(p.x/W+f*7.),x=fract(p.x/W+f*7.),b=h1(vec2(i,f+2.));float col=smoothstep(.0,.25,x)*smoothstep(1.,.75,x);
   float hh=floorY-mix(420.,640.,b)-f*60.;float in_=col*smoothstep(hh-30.,hh+50.,y);c=mix(c,c*mix(.60,.94,day),in_*.75);
   float row=floor(y/mix(13.,19.,f)),v=h1(vec2(row,i*3.+f)),dx=smoothstep(.42,.0,abs(x-.5-(v-.5)*.3));c+=mix(vec3(.42,.52,.68),hot,step(.72,h1(vec2(i,row+9.))))*step(.80,v)*dx*in_*.10*(1.-day)*smoothstep(.5,.2,abs(fract(y/mix(13.,19.,f))-.5));}
  c+=host*mix(.13,.05,day)*exp(-dot((p-tw.xy)/vec2(330.,360.),(p-tw.xy)/vec2(330.,360.)));c+=mix(mix(vec3(.10,.12,.15),vec3(.30,.055,.030),thr),mix(vec3(.05),vec3(.10,-.03,-.05),thr),day)*exp(-dot((p-tw.zw)/vec2(420.,300.),(p-tw.zw)/vec2(420.,300.)));
  float fl=smoothstep(floorY-10.,floorY+26.,y);if(fl>0.){float d=max(0.,y-floorY),n=ns(vec2(p.x*.02,d*.25))*.6+ns(vec2(p.x*.09,d*.9))*.4,wet=smoothstep(.30,.62,ns(vec2(p.x*.006,d*.035)+4.));
   vec3 g=mix(fog*mix(.60,.98,day),fog*mix(.30,.84,day),smoothstep(0.,190.,d));g*=1.+(n-.5)*mix(.2,.05,day);g+=(host*.10*exp(-pow((p.x-tw.x)/260.,2.))+vec3(.05,.06,.08)*exp(-pow((p.x-tw.z-60.)/300.,2.)))*mix(1.,.3,day)*wet*exp(-d*.010);
   float b=y-baseY;if(b>0.){vec3 s=vec3(0.);for(int i=0;i<7;i++){float f=float(i)-3.;vec2 q=vec2(p.x+f*(2.+b*.05)+(n-.5)*14.,baseY-b*(1.+f*.04)-2.);s+=texture2D(A,(q-C2)*K2*vec2(.5,-.5)+.5).rgb;}g+=s/7.*mix(.75,.20,day)*exp(-b*.009)*(.4+.6*wet);}
   c=mix(c,g,fl);}
  c+=(h1(gl_FragCoord.xy*.7+time)-.5)*.018;gl_FragColor=vec4(c,1.);}
}`);
 for(const x of['R','T','O','Q','s','k','D','C','K','pal','day','low','em','flow','pulse','wave','hot','host','fog','Ax','cab','rad','len','t0','time','taper','lk','ll','soft','und','phs','hel','grow','opn','own','sha','shp','SK','AL','GX','gly','glt','pal2h','pal2','B0','B1','B2','B3','X'])U[x]=gl.getUniformLocation(prog,x);
 for(const x of['A','res','step_','C2','K2','mode','day','thr','floorY','baseY','time','fog','host','hot','tw'])PU[x]=gl.getUniformLocation(post,x);
 for(const g in G)if(/^(bus|pl\d+|d[1-7][ab]?|drone|dblk|dkv|dq|spine|talon|arm[12]|hand|claw|brace|knee|sleeve|plug|cable|thread|tip|barrel|kmast|hook)$/.test(g))delete G[g];let all_=[];for(const g in G){const v=G[g];G[g]={at:all_.length/9,n:v.length/9,own:/^(bus|pl\d+)$/.test(g)?1:/^(d[1-7][ab]?|arm[12]|tiny|eye|cub\d|heart|chain|thx|abd|abl|abr|rot|leg[abc]|tsp|tl\d|seg|fang|rib|pins|pod|coil|hw_\w+)$/.test(g)?.98:0};for(const x of v)all_.push(x)}
 vb=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,vb);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(all_),gl.STATIC_DRAW);qb=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,qb);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,3,-1,-1,3]),gl.STATIC_DRAW);qa=gl.getAttribLocation(post,'a');
 for(const a of['p','n','m','t'])A3[a]=gl.getAttribLocation(prog,a);
 tex=gl.createTexture()}
const useScene=()=>{gl.useProgram(prog);gl.bindBuffer(gl.ARRAY_BUFFER,vb);for(const[a,z,o]of[['p',3,0],['n',3,12],['m',1,24],['t',2,28]])if(A3[a]>=0){gl.enableVertexAttribArray(A3[a]);gl.vertexAttribPointer(A3[a],z,gl.FLOAT,false,36,o)}gl.enable(gl.DEPTH_TEST);gl.bindTexture(gl.TEXTURE_2D,tex)};
const usePost=()=>{gl.useProgram(post);for(const a in A3)if(A3[a]>=0)gl.disableVertexAttribArray(A3[a]);gl.bindBuffer(gl.ARRAY_BUFFER,qb);gl.enableVertexAttribArray(qa);gl.vertexAttribPointer(qa,2,gl.FLOAT,false,0,0);gl.disable(gl.DEPTH_TEST)};
function targets(w,h){w=Math.max(2,w>>2);h=Math.max(2,h>>2);if(w===fw&&h===fh)return;fw=w;fh=h;for(const f of fb){gl.deleteTexture(f.t);gl.deleteFramebuffer(f.f);if(f.d)gl.deleteRenderbuffer(f.d)}
 fb=[1,0,0].map(z=>{const t=gl.createTexture(),f=gl.createFramebuffer();gl.bindTexture(gl.TEXTURE_2D,t);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);for(const[a,b]of[['MIN_FILTER','LINEAR'],['MAG_FILTER','LINEAR'],['WRAP_S','CLAMP_TO_EDGE'],['WRAP_T','CLAMP_TO_EDGE']])gl.texParameteri(gl.TEXTURE_2D,gl['TEXTURE_'+a],gl[b]);gl.bindFramebuffer(gl.FRAMEBUFFER,f);gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,t,0);let d=null;if(z){d=gl.createRenderbuffer();gl.bindRenderbuffer(gl.RENDERBUFFER,d);gl.renderbufferStorage(gl.RENDERBUFFER,gl.DEPTH_COMPONENT16,w,h);gl.framebufferRenderbuffer(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.RENDERBUFFER,d)}return{t,f,d}})}
const mat=(roll,pitch,yaw)=>{const[a,b,c,d,e,f]=[Math.cos(roll),Math.sin(roll),Math.cos(pitch),Math.sin(pitch),Math.cos(yaw),Math.sin(yaw)],ry=v=>[v[0]*e-v[2]*f,v[1],v[0]*f+v[2]*e],rx=v=>[v[0],v[1]*c+v[2]*d,-v[1]*d+v[2]*c],rz=v=>[v[0]*a-v[1]*b,v[0]*b+v[1]*a,v[2]];return[[1,0,0],[0,1,0],[0,0,1]].flatMap(v=>rz(rx(ry(v))))};
const app=(R,v)=>[0,1,2].map(i=>R[i]*v[0]+R[i+3]*v[1]+R[i+6]*v[2]),ID=[1,0,0,0,1,0,0,0,1];
function draw(g,o){if(g==='cells')return cells(o);if(o.tex){gl.bindTexture(gl.TEXTURE_2D,o.tex);const t=o.tex;o.tex=null;draw(g,o);o.tex=t;gl.bindTexture(gl.TEXTURE_2D,tex);return}const m=G[g],f=(n,v)=>gl.uniform1f(U[n],v),v3=(n,v)=>gl.uniform3fv(U[n],v);gl.uniformMatrix3fv(U.R,false,o.R||ID);v3('T',o.T||[0,0,0]);f('s',o.s??1);f('k',o.k??1);v3('O',o.off||[0,0,0]);v3('Q',o.c||[0,0,0]);f('em',o.em||0);v3('hot',o.hot||HOT);f('flow',o.flow||0);f('pulse',o.pulse||0);f('wave',o.wave||0);f('opn',o.opn||0);f('sha',o.sha||0);v3('shp',o.shp||[0,0,0]);f('own',m.own);if(o.sk)gl.uniform4fv(U.SK,o.sk);f('cab',o.cab||(o.B?1:0));f('gly',o.gly||0);f('glt',o.gly?rn.t+(o.gt||0):0);if(o.al)gl.uniform1fv(U.AL,o.al);if(o.B){o.B.forEach((b,i)=>v3('B'+i,b));f('rad',o.rad);f('len',o.len);f('t0',o.t0);f('taper',o.taper||0);f('lk',o.lk||0);f('ll',o.ll||16);f('soft',o.soft??.6);f('und',o.und||0);f('phs',o.ph||0);f('hel',o.hel||0);f('grow',o.grow??2)}gl.drawArrays(gl.TRIANGLES,m.at,o.cnt||m.n)}
/* ---- colours, names, text on the panel ---- */
const PC=[['#2457c5','#7aa2ff'],['#1a7f37','#4ac26b'],['#b42318','#ff7b72'],['#7c4dcc','#c29bff'],['#8a5a00','#d29922'],['#0e6f86','#39c5cf'],['#b0306f','#f778ba'],['#57606a','#9aa1ab']];
const rgb=h=>[1,3,5].map(i=>parseInt(h.slice(i,i+2),16)/255),mix=(a,b,k)=>a.map((x,i)=>x*(1-k)+b[i]*k),hex=c=>'#'+c.map(x=>Math.round(x*255).toString(16).padStart(2,'0')).join('');
let texKey='',HOT=[1,.6,.2],ALERT=[1,.2,.1],thr=0;
/* exact shapes of mll-lockup: red = cut, green = the amber letters and rings */
let logoT=null,logoOk=false;const logoTex=()=>{if(logoT&&logoOk)return logoT;logoT=logoT||gl.createTexture();logoOk=true;const c=document.createElement('canvas');c.width=1024;c.height=512;const x=c.getContext('2d'),I='#f00',A='#ff0';x.fillStyle='#000';x.fillRect(0,0,1024,512);x.scale(1024/760,512/240);x.lineCap='round';
 const st=(p,w,col,dash)=>{x.strokeStyle=col;x.lineWidth=w;x.setLineDash(dash||[]);x.stroke(new Path2D(p))};st('M181 105A76 76 0 1 1 29 105A76 76 0 1 1 181 105Z',13,I);st('M161 161L214 214',22,I);st('M97.0 118.9A16 16 0 1 1 113.0 118.9',7,A);st('M90.0 131.0A30 30 0 1 1 120.0 131.0',7,I,[.1,11]);st('M83.0 143.1A44 44 0 1 1 127.0 143.1',7,I);st('M76.0 155.2A58 58 0 1 1 134.0 155.2',7,I,[.1,11]);
 x.fillStyle=A;x.beginPath();x.arc(105,105,5,0,7);x.fill();let q=262;for(const[t,b]of[['M',1],['o'],['d'],['e'],['L',1],['L',1],['e'],['n'],['s']]){x.font=(b?700:400)+' 92px "Space Grotesk",Inter,"Helvetica Neue",Arial,sans-serif';x.fillStyle=b?A:I;x.fillText(t,q,152);q+=x.measureText(t).width-1}
 gl.bindTexture(gl.TEXTURE_2D,logoT);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,c);gl.generateMipmap(gl.TEXTURE_2D);for(const[a,b]of[['MIN_FILTER','LINEAR_MIPMAP_LINEAR'],['WRAP_S','CLAMP_TO_EDGE'],['WRAP_T','CLAMP_TO_EDGE']])gl.texParameteri(gl.TEXTURE_2D,gl['TEXTURE_'+a],gl[b]);const an=gl.getExtension('EXT_texture_filter_anisotropic');if(an)gl.texParameterf(gl.TEXTURE_2D,an.TEXTURE_MAX_ANISOTROPY_EXT,8);return logoT};
function theme3(){const dk=isDark(),e=ends(),pc=rgb(PC[e.i][+dk]),am=rgb(dk?'#F2A541':'#C9771A');
 const pal=[rgb(dk?'#323a43':'#5d6770'),rgb(dk?'#181d23':'#39414a'),am,[0,0,0],rgb(dk?'#07090b':'#1a1f24'),am,pc,[0,0,0],rgb(dk?'#38414b':'#272c32')];
 const f={hot:am,host:pc,fog:rgb(dk?'#10151b':'#d9dcde')};
 FOG=f.fog;HOT=am;ALERT=rgb(dk?'#ff3a1c':'#d42a10');gl.uniform3fv(U.pal,pal.flat());gl.uniform3fv(U.pal2,am);gl.uniform3fv(U.pal2h,pal[0]);gl.uniform1f(U.day,dk?0:1);for(const k in f)gl.uniform3fv(U[k],f[k]);gl.useProgram(post);gl.uniform1f(PU.day,dk?0:1);for(const k in f)gl.uniform3fv(PU[k],f[k]);gl.useProgram(prog);
 const key=[dk,e.name,e.url,S.model].join('\n');if(key===texKey)return;texKey=key;
 const c=document.createElement('canvas');c.width=1024;c.height=512;const x=c.getContext('2d');x.fillStyle='#000';x.fillRect(0,0,1024,512);x.textAlign='center';const tint=hex(rgb(PC[e.i][1]));
 const line=(t,y,max,min,f,col,glow)=>{let z=max;const fit=()=>{x.font=f.replace('$',z);return x.measureText(t).width<=750};while(!fit()&&z>min)z-=2;if(!fit()){let n=t.length;const full=t;while(n>4&&!fit()){n--;t=full.slice(0,Math.ceil(n/2))+'…'+full.slice(-Math.floor(n/2))}}x.fillStyle=col;x.shadowColor=glow;for(const b of[42,14,0]){x.shadowBlur=b;x.fillText(t,512,y)}};
 line(e.name,192,112,60,'600 $px "JetBrains Mono",monospace','#FFFFFF',tint);line(e.url.replace(/^https:\/\//,'')||'no URL set',276,58,48,'600 $px "JetBrains Mono",monospace',tint,tint);line(S.model||'no model set',402,86,50,'600 $px "JetBrains Mono",monospace','#FFB44F','#B4690E');
 gl.bindTexture(gl.TEXTURE_2D,tex);gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL,gl.NONE);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,c);gl.generateMipmap(gl.TEXTURE_2D);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR_MIPMAP_LINEAR);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);const an=gl.getExtension('EXT_texture_filter_anisotropic');if(an)gl.texParameterf(gl.TEXTURE_2D,an.TEXTURE_MAX_ANISOTROPY_EXT,8)}

/* ---- trackpad ---- */
const pad={x:0,y:0,a:0,to:0,on:false,vx:0,vy:0};let padT=null,padC=null,padSig='';
let glyT=null;function glyTex(){if(glyT)return;glyT=gl.createTexture();const c=document.createElement('canvas');c.width=1024;c.height=512;const x=c.getContext('2d');x.fillStyle='#000';x.fillRect(0,0,1024,512);x.fillStyle='#fff';x.textAlign='center';x.textBaseline='middle';x.font='600 58px "JetBrains Mono",ui-monospace,Menlo,monospace';GLY.slice(0,96).forEach((g,i)=>x.fillText(g,(i%16)*64+32,(i>>4)*64+35,58));
 gl.activeTexture(gl.TEXTURE1);gl.bindTexture(gl.TEXTURE_2D,glyT);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,c);gl.generateMipmap(gl.TEXTURE_2D);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR_MIPMAP_LINEAR);gl.activeTexture(gl.TEXTURE0);gl.useProgram(prog);gl.uniform1i(U.GX,1)}
/* rn.a: how strongly the symbols show, rn.t: their own clock, which stops on pause */
const rn={a:0,t:0};
function padTex(){const sig=[pad.x.toFixed(2),pad.y.toFixed(2),pad.a.toFixed(2),+steers()].join();if(sig===padSig)return padT;padSig=sig;padT=padT||gl.createTexture();const c=padC=padC||document.createElement('canvas');c.width=c.height=512;const x=c.getContext('2d');x.fillStyle='#070b0f';x.fillRect(0,0,512,512);const X1=256+pad.x*256,Y1=256+pad.y*256;
 if(pad.a>.01){const g=x.createRadialGradient(X1,Y1,0,X1,Y1,170);g.addColorStop(0,`rgba(255,176,60,${.42*pad.a})`);g.addColorStop(1,'rgba(255,176,60,0)');x.fillStyle=g;x.fillRect(0,0,512,512)}
 for(let i=-1;i<14;i++)for(let j=0;j<15;j++){const a=40+i*36+(j%2?0:18),b=256+(j-7)*31.2,q=Math.abs(b-256)/256,z=Math.abs(a-256)/256;if(q>.79||z+q/1.732>.92)continue;const d=Math.hypot(a-X1,b-Y1),k=pad.a*Math.exp(-d*d/9000),e=j===7?.16:0;x.fillStyle=k>.05?`rgba(255,${190+40*k|0},${100+90*k|0},${.30+e+.7*k})`:`rgba(150,166,180,${.30+e})`;x.beginPath();x.arc(a,b,3.6+5*k,0,7);x.fill()}
 /* four arrows while it steers */
 if(steers())for(const[a,b]of[[1,0],[-1,0],[0,1],[0,-1]]){const k=pad.on?Math.max(0,pad.x*a+pad.y*b):0;x.strokeStyle=`rgba(255,184,72,${.62+.38*k})`;x.lineWidth=9+6*k;x.lineCap=x.lineJoin='round';const u=256+a*150,v=256+b*138;x.beginPath();x.moveTo(u-a*14-b*24,v-b*14-a*24);x.lineTo(u+a*12,v+b*12);x.lineTo(u-a*14+b*24,v-b*14+a*24);x.stroke()}
 gl.bindTexture(gl.TEXTURE_2D,padT);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,c);gl.generateMipmap(gl.TEXTURE_2D);for(const[a,b]of[['MIN_FILTER','LINEAR_MIPMAP_LINEAR'],['WRAP_S','CLAMP_TO_EDGE'],['WRAP_T','CLAMP_TO_EDGE']])gl.texParameteri(gl.TEXTURE_2D,gl['TEXTURE_'+a],gl[b]);return padT}
const asks=()=>S.all&&S.phase==='planned'&&!!S.ask;
/* ---- run: hold to start. HO.p fills over HOLD_MS while it is held, and drains when it is let go too early ---- */
const HOLD_MS=1000,HO={p:0,t0:0,on:false,timer:0,ate:false,tip:0};let goT=null,goC=null,goSig='';
function goTex(){const ph=S.phase,run=ph==='running',ask=asks(),arm=needHold(),hv=hov==='go'&&!ask&&act()!=='none',pu=still.matches||!(run&&!S.hold||arm)?0:Math.floor((clock*(run?1.1:.7)%1)*24),sig=[ph,ask,arm,act(),HO.p.toFixed(3),HO.on,hv,held==='go',pu].join();if(sig===goSig)return goT;goSig=sig;
 goT=goT||gl.createTexture();const c=goC=goC||document.createElement('canvas');c.width=c.height=512;const x=c.getContext('2d'),A='255,184,72',B='255,96,66',C=run||arm?B:A,pt=(r,t)=>{const i=Math.floor(t),f=t-i,a=i*Math.PI/3,b=(i+1)*Math.PI/3;return[256+r*(Math.cos(a)*(1-f)+Math.cos(b)*f),256+r*(Math.sin(a)*(1-f)+Math.sin(b)*f)]},
  hex=(r,t=1)=>{x.beginPath();for(let q=0;q<=6*t+1e-6;q+=.05)x.lineTo(...pt(r,Math.min(5.9999,q)))};
 x.fillStyle='#070b0f';x.fillRect(0,0,512,512);const gw=arm?.10+.45*HO.p:run?.30:hv?.12:.04,g=x.createRadialGradient(256,256,0,256,256,230);g.addColorStop(0,`rgba(${C},${gw+(held==='go'?.12:0)})`);g.addColorStop(1,`rgba(${C},0)`);x.fillStyle=g;x.fillRect(0,0,512,512);
 /* the ring: 48 short bars, eight a side, filling clockwise from the top */
 const n=48,top=4;for(let i=0;i<n;i++){const t=(top+(i+.5)*6/n+.5)%6,[a,b]=[t-.044,t+.044].map(v=>(v+6)%6),on=run||i/n<HO.p&&HO.p>.001,d=run&&!S.hold?((pu/24*n-i)%n+n)%n:99,k=run?(S.hold?.35:.42+.58*Math.max(0,1-d/12)):on?1:arm?.30:.20+(hv?.12:0);
  for(const[wd,al]of on?[[34,.16*k],[20,k]]:[[15,k]]){x.strokeStyle=`rgba(${on||arm?C:'160,176,190'},${al})`;x.lineWidth=wd;x.beginPath();x.moveTo(...pt(212,a));x.lineTo(...pt(212,b));x.stroke()}}
 x.lineJoin=x.lineCap='round';const col=v=>`rgba(${C},${v})`,b=hv||HO.on?1:.86;
 if(run){x.fillStyle=col(b);x.beginPath();x.roundRect(204,204,104,104,12);x.fill()}
 else if(arm){const P=[[218,186],[218,326],[334,256]],path=()=>{x.beginPath();P.forEach(p=>x.lineTo(...p));x.closePath()};x.strokeStyle=col(b);x.lineWidth=12;path();x.stroke();if(HO.p>.001){x.save();path();x.clip();x.fillStyle=col(1);x.fillRect(206,170,140*HO.p,172);x.restore()}
  if(!HO.p&&!still.matches){const q=pu/24;x.strokeStyle=col(.34*(1-q));x.lineWidth=5;hex(120+66*q);x.closePath();x.stroke()}}
 else if(ask){x.strokeStyle='rgba(160,176,190,.34)';x.lineWidth=12;x.beginPath();[[218,186],[218,326],[334,256]].forEach(p=>x.lineTo(...p));x.closePath();x.stroke()}
 else{x.strokeStyle=col(b*.92);x.fillStyle=col(b*.92);x.lineWidth=12;[[196,1],[256,.8],[316,.55]].forEach(([y,w])=>{x.beginPath();x.arc(186,y,9,0,7);x.fill();x.beginPath();x.moveTo(222,y);x.lineTo(222+122*w,y);x.stroke()})}
 gl.bindTexture(gl.TEXTURE_2D,goT);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,c);gl.generateMipmap(gl.TEXTURE_2D);for(const[a,b]of[['MIN_FILTER','LINEAR_MIPMAP_LINEAR'],['WRAP_S','CLAMP_TO_EDGE'],['WRAP_T','CLAMP_TO_EDGE']])gl.texParameteri(gl.TEXTURE_2D,gl['TEXTURE_'+a],gl[b]);return goT}
/* ---- the touch panel: tiles for the checks, or the keyboard while an endpoint is typed ---- */
const ICON={guard:'M12 3l8 3v6c0 5-3.500 8-8 9.500C7.500 20 4 17 4 12V6z',prompts:'M4 6h16M4 12h12M4 18h8',img:'M3 5h18v14H3zM3 16l5-5 4 4 3-3 6 5M15.500 9.500h.01',ain:'M12 3a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3zM6 11a6 6 0 0 0 12 0M12 17v4',aout:'M4 9h4l5-4v14l-5-4H4zM16.500 9a4 4 0 0 1 0 6M19 6.500a8 8 0 0 1 0 11',type:'M2 6h20v12H2zM6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8'},TILES=[...MODS,'type'];
const zones=(w,h)=>w>500?{led:[10,10,w-20,138],cap:170,pre:S.all?[]:[0,1].map(i=>[10+i*136,182,128,74]),key:S.all?[0,1,2].map(i=>[10+i*(w-20)/3,182,(w-20)/3,74]):[0,1].map(i=>[292+i*175.5,182,174.5,74]),y:266,kb:154}:{led:[8,8,w-16,92],cap:110,pre:S.all?[]:[0,1].map(i=>[8+i*95,118,90,36]),key:S.all?[0,1,2].map(i=>[8+i*(w-16)/3,118,(w-16)/3,36]):[0,1].map(i=>[206+i*113.1,118,113.1,36]),y:162,kb:102};
const tileAt=(i,w,h)=>{const g=w>500?10:8,y=zones(w,h).y,W=(w-4*g)/3,H=(h-y-2*g)/2;return[g+(i%3)*(W+g),y+Math.floor(i/3)*(H+g),W,H]};
const US={},USS={};'Backquote`~ Digit11! Digit22@ Digit33# Digit44$ Digit55% Digit66^ Digit77& Digit88* Digit99( Digit00) Minus-_ Equal=+ BracketLeft[{ BracketRight]} Backslash\\| Semicolon;: Quote\'" Comma,< Period.> Slash/?'.split(' ').forEach(x=>{const c=x.slice(0,-2);US[c]=x.at(-2);USS[c]=x.at(-1)});for(const c of'ABCDEFGHIJKLMNOPQRSTUVWXYZ')US['Key'+c]=c.toLowerCase();
const LAY={},SHF={},rowOf=t=>[...t].map(c=>['Key'+c,1]),digs=[...'1234567890'].map(c=>['Digit'+c,1]);
const KB={w:[[['Backquote',1],...digs,['Minus',1],['Equal',1],['Backspace',2]],[['Tab',1.5],...rowOf('QWERTYUIOP'),['BracketLeft',1],['BracketRight',1],['Backslash',1.5]],[['CapsLock',1.75],...rowOf('ASDFGHJKL'),['Semicolon',1],['Quote',1],['Enter',2.25]],[['ShiftLeft',2.25],...rowOf('ZXCVBNM'),['Comma',1],['Period',1],['Slash',1],['ShiftRight',2.75]],[['Escape',2.5],['Space',7.5],['ArrowLeft',1],['ArrowRight',1],['Done',3]]],
 n:[[...digs,['Backspace',1]],[...rowOf('QWERTYUIOP'),['=-',1]],[...rowOf('ASDFGHJKL'),['=:',1],['=_',1]],[['ShiftLeft',2],...rowOf('ZXCVBNM'),['=.',1],['=/',1]],[['Escape',2],['Tab',2.5],['Space',3],['Done',3.5]]]};
const keyRects=(kd,w,h)=>{const g=kd==='w'?4:5,p=8,y0=zones(w,h).kb,H=(h-y0-p+g)/5;return KB[kd].flatMap((row,j)=>{const n=row.reduce((a,k)=>a+k[1],0),u=(w-2*p+g)/n;let x=p;return row.map(k=>{const q=[x,y0+j*H,k[1]*u-g,H-g];x+=k[1]*u;return q})})};
/* the keys carry the letters of the keyboard in front of the user: the browser's layout map where there is one, else learnt from each key pressed */
const legend=c=>c[0]==='='?c[1]:LAY[c]||US[c],upper=c=>{if(c[0]==='=')return c[1];const a=legend(c);return SHF[c]||(a&&a.toLowerCase()!==a.toUpperCase()?a.toUpperCase():a===US[c]?USS[c]:'')};
const askLayout=()=>{try{navigator.keyboard?.getLayoutMap?.().then(m=>{for(const[c,k]of m)if(k.length===1)LAY[c]=k;kick()},()=>{})}catch{}};
const DOWN={},LIFT={},press=c=>{DOWN[c]=1;kick()},lift=c=>{if(DOWN[c]){delete DOWN[c];LIFT[c]=performance.now();kick()}},glow=c=>DOWN[c]?1:still.matches||!LIFT[c]?0:Math.max(0,1-(performance.now()-LIFT[c])/420);
let shiftOn=false,realShift=false,caps=false,paneT=null,paneC=null,paneSig='';
function paneTex(kd,[,,w,h]){{const q=zones(w,h).led;ledDraw(q[3]/q[2])}const now=typing||V.kb>.01,run=S.phase==='running',codes=KB[kd].flat(),e=ends(),sh=shiftOn||realShift,
 sig=[kd,LED.key,S.hold,V.m0.toFixed(2),V.m1.toFixed(2),V.dial.toFixed(2),V.kb.toFixed(3),hov,held,run,S.all,K(),S.guard,S.prompts,SETS.length,offers().length,e.name,logoOk,...MODS.map(k=>V[k].toFixed(2)+(glow('t'+k)).toFixed(1)),V.lv.toFixed(2),run&&!S.all?MODS.map(k=>through(k).toFixed(2)).join():'',...(now?[sh,caps,fld,JSON.stringify(LAY),JSON.stringify(SHF),...codes.map(k=>glow(k[0]).toFixed(2))]:[])].join();
 if(sig===paneSig)return paneT;paneSig=sig;const CW=1024,CH=1024;paneT=paneT||gl.createTexture();const c=paneC=paneC||document.createElement('canvas');c.width=CW;c.height=CH;const x=c.getContext('2d');x.scale(CW/w,CH/h);x.fillStyle='#05080b';x.fillRect(0,0,w,h);x.textBaseline='middle';
 const box=(q,rad)=>{x.beginPath();x.roundRect(q[0],q[1],q[2],q[3],rad)},A='#ffb648',fit=(t,mx)=>{if(x.measureText(t).width<=mx)return t;while(t.length>2&&x.measureText(t+'…').width>mx)t=t.slice(0,-1);return t+'…'},big=kd==='n';
 const tiles=()=>TILES.forEach((k,i)=>{const q=tileAt(i,w,h),ty=k==='type',v=ty?0:V[k],off=tileOff(k),hot2=hov==='c'+k&&!run?1:0,PR=run&&!S.all&&!ty&&V[k]>.5?through(k):-1,dn=held==='c'+k||DOWN['t'+k],lv=k==='guard';x.save();x.globalAlpha=off?.5:1;
  const G1=x.createLinearGradient(0,q[1],0,q[1]+q[3]);G1.addColorStop(0,dn?'#3b2c14':hot2?'#1b242d':'#121920');G1.addColorStop(1,dn?'#2a1f0e':hot2?'#151c23':'#0d1217');box(q,8);x.fillStyle=G1;x.fill();if(v>.01){x.globalAlpha*=v;const G2=x.createLinearGradient(0,q[1],0,q[1]+q[3]);G2.addColorStop(0,'#4a3210');G2.addColorStop(1,'#2a1c09');x.fillStyle=G2;x.fill();x.globalAlpha=off?.5:1}
  x.lineWidth=v>.5?1.8:1;x.strokeStyle=v>.5?A:hot2?'#6d7a87':'#33404b';x.stroke();
  const z=big?1.75:.98,ix=q[0]+(big?(q[2]-24*z)/2:9),iy=q[1]+(big?14:8);x.save();x.translate(ix,iy);x.scale(z,z);x.lineWidth=1.7;x.lineCap=x.lineJoin='round';x.strokeStyle=v>.5?A:'#9aa7b3';if(v>.5){x.shadowColor=A;x.shadowBlur=16}x.stroke(new Path2D(ICON[k]));x.restore();
  const mid=q[0]+q[2]/2;x.textAlign=big?'center':'left';x.fillStyle=v>.5?'#fff3dc':'#dbe3ea';x.font=`500 ${big?23:14.5}px "Space Grotesk",sans-serif`;x.fillText(fit(ty?'Endpoint':NAME3[k],q[2]-14),big?mid:q[0]+10,q[1]+q[3]*(big?.56:.63));
  x.fillStyle=v>.5?A:'#a3b0bc';x.font=`400 ${big?20:12.5}px "JetBrains Mono",monospace`;const val=ty?(S.all?(big?'per host':'n/a'):big?e.name:'edit'):!K()?'key off':PR>=0?(PR>=1?'done':PR>0?Math.round(PR*100)+'%':'waiting'):S[k]?(lv&&!big?'level '+S.guard:REQ[k]()):k==='prompts'&&!SETS.length?'no sets':'off';if(big)x.fillText(fit(val,q[2]-12),mid,q[1]+q[3]*.75);else{x.textAlign='right';x.fillText(val,q[0]+q[2]-9,q[1]+20)}
  /* state bar: one segment, two for the guardrail levels */
  if(!ty){const n=lv?2:1,L=q[2]-20,b=q[1]+q[3]-(big?12:9);for(let a=0;a<n;a++){const W=(L-(n-1)*5)/n,X1=q[0]+10+a*(W+5),f=PR>=0?(lv&&a&&V.lv<.5?0:PR):lv?(a?V.lv:v):v;x.fillStyle='#2a343d';x.fillRect(X1,b,W,3);x.fillStyle=A;x.fillRect(X1,b,W*f,3)}}
  x.restore()});
 const NM={Backspace:'⌫',Tab:big?(fld==='url'?'→ model':'→ URL'):'tab',CapsLock:'caps',Enter:'enter',ShiftLeft:big?'⇧':'shift',ShiftRight:'shift',Escape:big?'esc':'cancel',ArrowLeft:'←',ArrowRight:'→',Done:'Done',Space:''};
 const keys=()=>{const R=keyRects(kd,w,h);codes.forEach(([k],i)=>{const q=R[i],on=Math.max(glow(k),(k==='ShiftLeft'||k==='ShiftRight')&&sh||k==='CapsLock'&&caps?.55:0),nm=NM[k],a=legend(k),u=upper(k),let1=a&&a.toLowerCase()!==a.toUpperCase(),done=k==='Done';box(q,big?8:5);x.fillStyle=hov==='k'+k?'#25303a':nm!==undefined?'#10161c':'#19212a';x.fill();x.lineWidth=1;x.strokeStyle=done?A:'#36434f';x.stroke();
   if(on>.01){x.save();x.globalAlpha=on;x.shadowColor=A;x.shadowBlur=30*on;x.fillStyle=A;x.fill();x.restore()}const ink=on>.5?'#1a1002':done?A:nm!==undefined?'#b4c0cb':'#eef3f7';x.fillStyle=ink;x.textAlign='center';const cx=q[0]+q[2]/2,cy=q[1]+q[3]/2+.5;
   if(nm!==undefined){x.font=`500 ${big?21:12.5}px "Space Grotesk",sans-serif`;x.fillText(nm,cx,cy)}else{x.font=`500 ${big?27:16}px "JetBrains Mono",monospace`;if(let1||k[0]==='='||big)x.fillText((let1?sh!==caps:sh)?u||a:a,cx,cy);else{x.fillText(sh&&u?u:a,cx-(u?6:0),cy);if(u){x.globalAlpha=.72;x.font='400 11.5px "JetBrains Mono",monospace';x.fillText(sh?a:u,cx+9,cy-4);x.globalAlpha=1}}}
   if(k==='KeyF'||k==='KeyJ'){x.fillStyle=ink;x.fillRect(cx-5,q[1]+q[3]-4,10,1.4)}})};
 const strip=()=>{const Z1=zones(w,h),R9=big?10:7,F=(z,wt=500)=>`${wt} ${z}px "Space Grotesk",sans-serif`;x.textAlign='left';x.fillStyle='#95a3af';x.font=`400 ${big?18:12}px "JetBrains Mono",monospace`;if(!S.all)x.fillText('Preset',Z1.pre[0][0]+2,Z1.cap);x.fillText(S.all?'Send key to':'API key',Z1.key[0][0]+2,Z1.cap);x.textAlign='center';
  Z1.pre.forEach((q,i)=>{const v=V['m'+i],hv=hov==='m'+i;box(q,R9);x.fillStyle=held==='m'+i?'#3b2c14':hv?'#1b242d':'#121920';x.fill();x.save();x.globalAlpha=v;x.fillStyle='#3e2a0e';x.fill();x.restore();x.lineWidth=v>.5?1.8:1;x.strokeStyle=v>.5?A:hv?'#6d7a87':'#33404b';x.globalAlpha=run?.45:1;x.stroke();x.fillStyle=v>.5?'#ffdca6':'#dbe3ea';x.font=F(big?21:13.5);x.fillText(preName(i),q[0]+q[2]/2,q[1]+q[3]/2+.5);x.globalAlpha=1});
  const k0=Z1.key[0],kn=Z1.key.length-1,k2=Z1.key[kn],q=[k0[0],k0[1],k2[0]+k2[2]-k0[0],k0[3]];box(q,R9);x.fillStyle='#0c1116';x.fill();x.lineWidth=1;x.strokeStyle='#33404b';x.stroke();const t=[k0[0]+(k2[0]-k0[0])*Math.min(1,V.dial/kn)+3,k0[1]+3,k0[2]-6,k0[3]-6];box(t,R9-2);x.fillStyle='#3e2a0e';x.fill();x.lineWidth=1.8;x.strokeStyle=A;x.stroke();
  (S.all?['No hosts','Chosen','All hosts']:['Off','On']).forEach((n,i)=>{const c=Z1.key[i],on=Math.abs(V.dial-i)<.5;x.fillStyle=S.all&&!offers().length?'#75808a':on?'#ffdca6':hov==='a'+i?'#fff':'#c0cad3';x.font=F(big?20:12);x.fillText(n,c[0]+c[2]/2,c[1]+c[3]/2+.5)})};
 {const q=zones(w,h).led;x.save();box(q,big?10:7);x.clip();x.fillStyle='#0a0a09';x.fillRect(...q);x.globalAlpha=1-ease(V.kb);ledDraw(q[3]/q[2]);x.imageSmoothingQuality='high';x.drawImage($('led'),...q);x.restore();box(q,big?10:7);x.lineWidth=1;x.strokeStyle='#4a3a20';x.stroke()}
 /* a bright line sweeps across and leaves the other face behind it */
 const t=ease(V.kb),xs=w*t;if(t<.999){x.save();x.beginPath();x.rect(xs,0,w-xs,h);x.clip();strip();tiles();x.restore()}if(t>.001){x.save();x.beginPath();x.rect(0,0,xs,h);x.clip();keys();x.restore()}if(t>.004&&t<.996){const g=x.createLinearGradient(xs-46,0,xs+3,0);g.addColorStop(0,'#ffb64800');g.addColorStop(1,'#ffb648cc');x.fillStyle=g;x.fillRect(xs-46,zones(w,h).led[3]+12,49,h)}
 gl.bindTexture(gl.TEXTURE_2D,paneT);gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL,gl.NONE);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,c);gl.generateMipmap(gl.TEXTURE_2D);for(const[a,b]of[['MIN_FILTER','LINEAR_MIPMAP_LINEAR'],['WRAP_S','CLAMP_TO_EDGE'],['WRAP_T','CLAMP_TO_EDGE']])gl.texParameteri(gl.TEXTURE_2D,gl['TEXTURE_'+a],gl[b]);const an=gl.getExtension('EXT_texture_filter_anisotropic');if(an)gl.texParameterf(gl.TEXTURE_2D,an.TEXTURE_MAX_ANISOTROPY_EXT,8);return paneT}
/* ---- typing: the panel's keys and the real ones do the same thing ---- */
let fld='url',keysKd='';
function strike(c){const f=$(fld);if(c==='Escape')return close_(true);if(c==='Done'||c==='Enter')return close_(false);if(c==='Tab')return $(fld==='url'?'model':'url').select();if(c==='CapsLock'){caps=!caps;return kick()}if(c.startsWith('Shift')){shiftOn=!shiftOn;return kick()}
 let a=f.selectionStart,b=f.selectionEnd;if(c.startsWith('Arrow')){const p=Math.max(0,Math.min(f.value.length,c==='ArrowLeft'?a-1:b+1));f.setSelectionRange(p,p);return}
 if(c==='Backspace'){if(a===b)a=Math.max(0,a-1);f.setRangeText('',a,b,'end')}else{const l=legend(c),let1=l&&l.toLowerCase()!==l.toUpperCase(),sh=shiftOn||realShift;f.setRangeText(c==='Space'?' ':(let1?sh!==caps:sh)?upper(c)||l:l,a,b,'end');shiftOn=false}
 f.dispatchEvent(new Event('input',{bubbles:true}))}
/* ---- frame ---- */
/* one cable a check: port on the probe, socket on the model, place of its in-line unit, and that place on narrow screens */
const CAB={guard:[0,0,[590,112],[84,404],0],tok:[1,4,[752,166],[84,468],5],prompts:[2,1,[604,222],[84,532],6],core:[3,3,[752,264],[84,596],3],fp:[4,2,[616,326],[84,660],7],img:[5,6,[756,368],[84,724],2],ain:[6,7,[604,430],[84,788],1],aout:[7,5,[752,466],[84,852],4]},LINK=[16,17,11,21,20,22,34,26];
const MO={},mfo=k=>MO[k].p-Math.floor(MO[k].p),PART={tok:1,guard:2,aout:5,img:4,prompts:3,ain:6,fp:7},ease=x=>{x=Math.max(0,Math.min(1,x));return x*x*(3-2*x)},moKey=()=>({key:S.auth,...Object.fromEntries(MODS.map(k=>[k,K()?+S[k]:0]))});for(const k of['key',...Object.keys(PART)])MO[k]={p:0,n:0};
const rotv=(v,a,t)=>{const c=Math.cos(t),z=Math.sin(t),q=cross(a,v),d=a[0]*v[0]+a[1]*v[1]+a[2]*v[2];return[0,1,2].map(i=>v[i]*c+q[i]*z+a[i]*d*(1-c))},turn=(R,a,t)=>[X,[0,1,0],Z].flatMap(v=>app(R,rotv(v,a,t)));
const dotv=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2],keyUsed=()=>K()&&(S.all?SITES.some(keyed):true);
const owns=(k,c)=>k===c||k==='core'&&['core','anon','host'].includes(c)||c==='media'&&['img','ain','aout'].includes(k),runs=k=>S.phase==='running'&&S.now!==null&&owns(k,stages()[S.now][3]);
const GROW={},HIT={};let TAILS=0,gp=0;
function grow(dt){const on=S.phase==='running'&&!S.all&&S.now!==null,z=S.phase==='idle'||S.phase==='planned'||V.reach<.02&&!on;
 if(z){for(const k in CAB)GROW[k]=HIT[k]=0;TAILS=gp=0;return}if(!on)return;
 const st=stages(),f=frac(),use=Object.keys(CAB).filter(k=>st.some(x=>owns(k,x[3]))),cap=Math.max(20,Math.min(40,160/use.length)),go=(a,b,q)=>still.matches?b:a+(b-a)*Math.min(1,dt*q);
 gp=(S.now+f)/st.length;for(const k of use){let own=0,past=0,begun=false;st.forEach((x,i)=>{if(!owns(k,x[3]))return;own++;if(i<=S.now)begun=true;past+=i<S.now?1:i===S.now?f:0});
  HIT[k]=go(HIT[k]||0,+begun,6);GROW[k]=go(GROW[k]||0,begun?(4+past/own*(cap*.6-4)+gp*cap*.4)*(k==='guard'?1+.35*V.lv:1):0,3.2)}
 TAILS=go(TAILS,1+3.6*gp,4)}
/* how far each tentacle is out: .36 poised, 1 at the model, 2 split in four, 3 split again and holding */
const TG={x0:0,x1:0,...Object.fromEntries(Object.keys(CAB).map(k=>[k,0]))};function tent(dt){const p=S.phase,on=p==='running'&&!S.all;for(const k of[...Object.keys(CAB),'x0','x1']){const have=k==='core'||k[0]==='x'||S[k]&&K(),b=k[0]==='x'?HIT.core:HIT[k],to=have&&on&&b>.02?3:0,d=to-(TG[k]||0);TG[k]=still.matches||Math.abs(d)<.003?to:TG[k]+Math.sign(d)*Math.min(Math.abs(d),dt*(on?1-pz:1)*Math.min(2.7,.12+Math.abs(d)*4.5))}}
/* the crawl: l how far the probe is on to the model, u its way round the model, f its feet */
const CR={l:0,u:0,v:0,f:[],c:0,free:false,n:null,h:null,idle:0,sp:0,tr:[]};function crawl(dt){const on=S.phase==='running'&&!S.all&&S.now!==null&&(TG.core>.9||CR.l>.02);if(still.matches){CR.l=+on;walk(dt,on,true);return}dt*=S.phase==='running'?1-pz:1;CR.l=on?Math.min(1,CR.l+dt/1.7):Math.max(0,CR.l-dt/1.3);
 const go=CR.l>.97&&Math.sin(clock*1.25)>-.62?1:0;CR.v+=(go-CR.v)*Math.min(1,dt*7);if(!CR.free)CR.u=CR.l?CR.u+dt*.27*CR.v:0;walk(dt,on,false)}
/* the trackpad steers the spider while it is on a model. It walks where the finger points, faster further from the middle.
   Let go, and it waits a moment, then goes back to its own way round */
const steers=()=>S.phase==='running'&&!S.all,V9=(v,n)=>{const d=v[0]*n[0]+v[1]*n[1]+v[2]*n[2];return v.map((x,i)=>x-d*n[i])};
function walk(dt,on,jump){if(!CR.l||!on){CR.free=false;CR.idle=CR.sp=pad.vx=pad.vy=0;if(!CR.l){CR.tr=[];CR.h=null}return}
 const k=Math.exp(-dt*4);let x=(pad.on?pad.x:0)+pad.vx,y=(pad.on?pad.y:0)+pad.vy;pad.vx*=k;pad.vy*=k;const m=Math.hypot(x,y),go=steers()&&CR.l>.97&&!S.hold&&m>.14;
 let p=CR.free?surf(CR.n):way(CR.u),want=sub(way(CR.u+.05),way(CR.u));
 const step=(v,sp)=>{const t=V9(v,grad(p)),q=add(p,mul(t,sp*dt));let n=unit(q);if(n[2]<.10){n[2]=.10;n=unit(n)}CR.n=n;p=surf(n);if(Math.hypot(...t)>.05)want=t};
 if(go){if(!CR.free){CR.free=true;CR.n=unit(p)}CR.idle=0;const f=Math.min(1,(m-.10)/.65);CR.sp+=(f-CR.sp)*Math.min(1,dt*8);step([x/m,y/m,0],150*(jump?f:CR.sp));CR.v=0}
 else if(CR.free){CR.idle+=dt;CR.sp=0;want=CR.h||want;if(CR.idle>1.4||jump&&CR.idle>.1){const u=Math.atan2(-CR.n[1],-CR.n[0]),a=way(u),d=sub(a,p),D=Math.hypot(...d);if(jump||D<3){let e=u;while(e<CR.u-Math.PI)e+=2*Math.PI;while(e>CR.u+Math.PI)e-=2*Math.PI;CR.u=e;CR.free=false;CR.v=0;p=way(e)}else step(mul(d,1/D),Math.min(70,14+D*2.2))}}
 const h=CR.h?unit(CR.h):null,w=unit(want);CR.h=h&&!jump?unit(add(add(h,mul(sub(w,h),Math.min(1,dt*(CR.free?7:5)))),mul(cross(h,grad(p)),dot(h,w)<-.7?.06:0))):w;
 const t0=CR.tr[0];if(!t0||Math.hypot(...sub(p,t0))>9){CR.tr.unshift(p);CR.tr.length=Math.min(CR.tr.length,26)}}
/* the point a given distance back along the way it came */
const back=d=>{const T=CR.tr;let g=0;for(let i=1;i<T.length;i++){const l=Math.hypot(...sub(T[i],T[i-1]));if(g+l>=d)return lerp(T[i-1],T[i],(d-g)/l);g+=l}return T.length>1?T[T.length-1]:way(CR.u-d/170)};
/* its way: a ring round the lettering. grad: out of the surface */
const grad=p=>unit([MA,MB,MC].map((q,i)=>Math.sign(p[i])*Math.abs(p[i]/q)**1.6/q)),way=u=>{const c=Math.cos(u),z=Math.sin(u);return surf(unit([-c*1.02,-z*1.02,.40+.34*z*z]))};
const FLY={},OWN=['core','key',...Object.keys(PART)];let OP=0;
function dock(dt){const on=S.phase==='running'&&!S.all&&S.now!==null,st=on?stages():[],go=(v,to,up,dn)=>still.matches?to:to>v?Math.min(to,v+dt*up):Math.max(to,v-dt*dn);dt*=on?1-pz:1;
 OP=go(OP,+on,1.1,1.3);for(const k of OWN){const i=k==='key'?0:st.findIndex(x=>owns(k,x[3]));FLY[k]=go(FLY[k]||0,+(on&&i>=0&&i<=S.now&&(k==='core'||K())),1.05,1.0)}}
const sprout=(n,i)=>ease(Math.max(0,Math.min(1,(n-i)/1.6)));
let typing=false,cr=0,crv=0,lg=0,lgv=0,ph0='',planAt=0;const want=k=>{if(k==='kb')return+typing;if(k.startsWith('t:'))return+runs(k.slice(2));const p=S.phase,r=p==='running';return+(k==='all'?S.all:k==='sw'?S.all&&(r||!!SCH&&!still.matches&&runT()-overAt()<1.5):k==='reach'?r:k==='spi'?K()&&MODS.some(m=>S[m])||p==='planned'||r:k==='coc'?K()&&!MODS.some(m=>S[m])&&p!=='planned'&&!r:k==='rdy'?(p==='planned'?1:r?.4:0):k==='scan'?p==='planned':k==='zoom'?p==='planned'||r:k==='key'?K():k==='kopen'?(keyUsed()?r||p==='planned'?1:.8:0):k==='core'?true:k==='lv'?S.guard===2&&K():k==='req'?r&&K():k==='dial'?keyPos():k[0]==='m'&&k.length===2?+preset(+k[1]):!!S[k]&&K())},V={};for(const k of['key',...Object.keys(CAB),'req','dial','m0','m1','kb','all','sw','reach','rdy','spi','coc','scan','zoom','lv','kopen',...Object.keys(CAB).map(k=>'t:'+k)])V[k]=want(k);
const YAW=.62,PITCH=.10;let pulse=0,wave=0,yaw=YAW,pitch=PITCH,raf=0,last=0,clock=0,seen3=true,odd=0;
const stk=[0,0,0,0];function frame(t){raf=0;if(!live())return;if(resized){resized=false;size()}const dt=Math.min(.05,(t-last)/1000||0);last=t;const run=S.phase==='running';let busy=!still.matches;
 for(const k in V){const d=want(k)-V[k];if(still.matches||Math.abs(d)<.002)V[k]+=d;else{V[k]+=d*Math.min(1,dt*(k==='sw'?5:k[0]==='m'?14:k==='reach'?(d>0?4.6:2.2):k==='rdy'?6:k==='spi'||k==='coc'?2.6:k[1]===':'?7:4.5));busy=true}}
 {if(HO.on){HO.p=Math.min(1,(performance.now()-HO.t0)/HOLD_MS);busy=true}else if(HO.p>0){HO.p=still.matches||S.phase!=='planned'?0:Math.max(0,HO.p-dt*3.2);busy=true}if(HO.on&&HO.p>=1)fireHold();if(HO.tip){if(performance.now()>=HO.tip)HO.tip=0;busy=true}}
 {const p=S.phase,to=p==='planned'?1+.22*HO.p:p==='running'?-.22:0;if(p!==ph0){if(p==='planned')planAt=clock;if(p==='running'&&ph0==='planned')crv-=11;ph0=p}
  if(still.matches){cr=to;crv=0}else if(Math.abs(to-cr)+Math.abs(crv)>.002){const[K1,C1]=p==='planned'?[230,17]:p==='running'?[150,11]:[60,15];for(let q=dt;q>0;q-=1/120){const h=Math.min(q,1/120);crv+=(K1*(to-cr)-C1*crv)*h;cr+=crv*h}busy=true}}
 {const to=S.phase==='running'?S.hold?.93:1:0;if(still.matches){lg=to;lgv=0}else if(Math.abs(to-lg)+Math.abs(lgv)>.002){const[K1,C1]=to?[95,12.5]:[30,10];for(let q=dt;q>0;q-=1/120){const h=Math.min(q,1/120);lgv+=(K1*(to-lg)-C1*lgv)*h;lg+=lgv*h}busy=true}}
 for(const k in MO){const m=MO[k];if(m.p<m.n){m.p=still.matches?m.n:Math.min(m.n,m.p+dt/1.4*Math.max(1,(m.n-m.p)*.9));busy=true}}{const h=+(run&&!!S.hold);pz=still.matches||Math.abs(h-pz)<.004?h:pz+(h-pz)*Math.min(1,dt*6)}grow(dt);dock(dt);tent(dt);crawl(dt);{const to=run&&(S.all||HIT.core>.02)?1:0;rn.a=still.matches?to:rn.a+(to-rn.a)*Math.min(1,dt*2.2);if(!to&&rn.a<.01)rn.a=0;if(!still.matches)rn.t+=dt*(1-pz)}if(!still.matches){clock+=dt*(1-.8*pz);if(run){pulse=(pulse+dt*1.5*(1-pz))%1;wave=(wave+dt*.42*(1-pz))%1}}
 {const d=pad.to-pad.a;if(Math.abs(d)<.01||still.matches)pad.a=pad.to;else{pad.a+=d*Math.min(1,dt*9);busy=true}}stk[2]+=(stk[0]-stk[2])*Math.min(1,dt*14);stk[3]+=(stk[1]-stk[3])*Math.min(1,dt*14);yaw=Math.max(-.1,Math.min(1.15,yaw-stk[2]*dt*1.1));pitch=Math.max(-.4,Math.min(.5,pitch-stk[3]*dt*.8));if(steers()&&(pad.on||Math.abs(pad.vx)+Math.abs(pad.vy)>.02||CR.free&&still.matches))busy=true;if(Math.abs(stk[2])+Math.abs(stk[3])>.004)busy=true;{const n=performance.now();if(hov!==hovWas||run&&!S.hold&&!S.all&&n-told>110){hovWas=hov;told=n;tell()}}render();scn.classList.add('drawn');if(busy&&seen3)kick();else last=0}
/* ---- Probe all: the picture of the whole catalogue ---- */
const CELLS_MAX=4000,SWARM_MAX=36;let SWARM=[],SITEGEN=0,LAY9=null,LAY9K='',FOG=[0,0,0],LOW=0;
/* a host is at work while the batch holding it runs and it has targets left there */
const working=h=>h.cur>0&&h.begun>0&&finished(h)<h.done+h.cur;
function layout3(sm,wide){const right=sm?654:Math.max(1290,Math.min(1640,660+wide/2-34)),k=[sm,Math.round(right/8),SITEGEN].join();if(k===LAY9K)return LAY9;LAY9K=k;if(!SITES.length)return LAY9=null;
 const old=LAY9,p=packHosts(SITES.map(h=>({n:h.lines,name:h.name})),sm?[40,30,right,560]:[612,34,right,482],CELLS_MAX,sm?17:14),n=p.blocks.length,o=LAY9={...p,n,t:now(),dk:-1,pos:new Float32Array(n*4),col:new Float32Array(n*4),st:new Float32Array(n*4),key:p.blocks.map(b=>SITES[b[2]].key),gen:SITEGEN};
 p.blocks.forEach(([x,y],i)=>{o.pos.set([x,y,(HB(i,3)-.5)*p.pitch*.5,p.size],i*4);o.col[i*4+3]=HB(i,7)});if(old&&old.gen===SITEGEN&&old.n===n)o.st.set(old.st);place9='';return o}
let cel=null,ANG=null,place9='';
/* the shiver: where (in the picture, and on the model) and when. It lasts a second */
const SHV={t:-1e9,at:[0,0],p:[0,0,0]};let HITS=null;
const shAge=()=>{const a=(now()-SHV.t)/1000;return still.matches||a>1.6?0:a},shake=()=>{const a=shAge(),e=a?Math.exp(-a*5.2):0;return[4.5*e*Math.sin(a*67),3*e*Math.sin(a*83+1),0]};
function shiver(at){SHV.t=now();SHV.at=at;const x=(at[0]-HITS.TT[0])/HITS.ts,y=(at[1]-HITS.TT[1])/HITS.ts;SHV.p=[x,y,MC*Math.sqrt(Math.max(0,1-(x/MA)**2-(y/MB)**2))];kick()}
/* one draw for all of them: the same small body, a place, a colour and a state for each */
function cells(o){if(!cel){ANG=gl.getExtension('ANGLE_instanced_arrays');const mk=(t,c)=>{const x=gl.createShader(t);gl.shaderSource(x,c);gl.compileShader(x);if(!gl.getShaderParameter(x,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(x));return x},p=gl.createProgram();
  gl.attachShader(p,mk(gl.VERTEX_SHADER,`precision highp float;attribute vec3 p,n;attribute float m;attribute vec4 A,B,S;uniform vec4 H;uniform vec2 C,K;uniform float D,time,big;varying vec3 vn,vp,vc;varying vec4 vs;varying float vm,vh,wz;
void main(){float s=A.w*S.x*(1.+.22*S.y+.10*S.w)*mix(1.,1./62.,big),y=-.42+.14*sin(time*.5+B.w*40.)+S.y*time*1.4,x=.34+.08*sin(time*.6+B.w*70.),cy=cos(y),sy=sin(y),cx=cos(x),sx=sin(x);
 mat3 R=mat3(1.,0.,0.,0.,cx,sx,0.,-sx,cx)*mat3(cy,0.,-sy,0.,1.,0.,sy,0.,cy);float hd=length(A.xy-H.xy),hl=H.z-hd/900.,he=hl>0.?exp(-hl*4.6)*(1.-smoothstep(H.w*.35,H.w,hd)):0.;y+=he*.7*sin(hl*61.+B.w*50.);x+=he*.6*sin(hl*53.+B.w*90.);R=mat3(1.,0.,0.,0.,cos(x),sin(x),0.,-sin(x),cos(x))*mat3(cos(y),0.,-sin(y),0.,1.,0.,sin(y),0.,cos(y));
 vec3 a=R*p*s+A.xyz+vec3(A.w*.16*he*sin(hl*88.+B.w*190.),A.w*.13*he*sin(hl*97.+B.w*130.),A.w*.5*he)+vec3(0.,A.w*.05*sin(time*.9+B.w*40.),A.w*S.y*.4);vn=R*n;vp=p;vc=B.rgb;vs=S;vm=m;vh=B.w;wz=a.z;
 float w=D-a.z,f=D+1300.,e=D-900.;gl_Position=vec4((a.x-C.x)*K.x*D,-(a.y-C.y)*K.y*D,(f+e)/(f-e)*w-2.*f*e/(f-e),w);}`));
  gl.attachShader(p,mk(gl.FRAGMENT_SHADER,`precision highp float;varying vec3 vn,vp,vc;varying vec4 vs;varying float vm,vh,wz;uniform float day,low,time,big,glt;uniform vec3 fog;uniform sampler2D GX;
float h1(float x){return fract(sin(x*12.9898)*43758.5453);}
void main(){vec3 n=normalize(vn);if(n.z<0.)n=-n;float d=max(dot(n,normalize(vec3(-.35,-.8,.5))),0.),fr=pow(1.-n.z,3.),em=.62+vs.y*(1.05+.25*sin(time*9.+vh*20.))+vs.z*.55+vs.w*.5,e=0.;
 vec3 body=mix(vec3(.052,.062,.076),vec3(.25,.275,.30),day)*(.45+1.1*d)+mix(vec3(.10,.12,.15),vec3(.16),day)*fr+vec3(.05,.055,.06)*smoothstep(.2,.9,-n.y),c=body;
 vec2 q=abs(vn.z)<0.?vp.xy:abs(vp.z)>.499?vp.xy:abs(vp.y)>.499?vp.xz:vp.zy;
 if(big>.5){if(vm>4.5){c=vc*(.06+(em-.34)*1.25);e=clamp(em-.4,0.,1.);}}
 else{float g=max(abs(q.x),abs(q.y)),pane=smoothstep(.40,.33,g),seam=smoothstep(.03,.07,min(abs(q.x),abs(q.y)));c=body*(1.+.5*smoothstep(.42,.5,g));
  c=mix(c,vc*(.34+.75*d)*mix(.40,.62,day)+vc*em*mix(.30,.16,day),pane*mix(.6,1.,seam));e=pane*clamp(vs.y*.9+vs.z*.28+vs.w*.4,0.,1.);c+=vc*pane*(vs.y*.7+vs.z*mix(.42,.22,day)+vs.w*.3);}
 if(vs.y>.05){vec2 u=big>.5?fract(vp.xy/18.):fract(q*2.),cell=big>.5?floor(vp.xy/18.):floor(q*2.);float sd=h1(dot(cell,vec2(3.1,7.7))+vh*31.),id=floor(h1(floor(glt*(2.+4.*sd)+sd*31.)+sd*78.)*96.);
  float a=smoothstep(.35,.65,texture2D(GX,(vec2(mod(id,16.),floor(id/16.))+clamp(u,.02,.98))/vec2(16.,8.)).r)*vs.y*step(.2,n.z);c=mix(c,mix(vc,vec3(1.,.95,.84),.65),a*.9);e=max(e,a*.7);}
 float mx=max(c.r,max(c.g,c.b));if(mx>1.)c=mix(c/mx,vec3(1.),min(.2,(mx-1.)*.2));c=mix(c,fog,clamp(-wz/1000.,0.,.85));gl_FragColor=vec4(c,mix(1.,e,low));}`));
  gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(p));cel={p,u:{},a:{},b:['pos','col','st'].map(()=>gl.createBuffer())};
  for(const x of['H','C','K','D','time','big','day','low','fog','GX','glt'])cel.u[x]=gl.getUniformLocation(p,x);for(const x of['p','n','m','A','B','S'])cel.a[x]=gl.getAttribLocation(p,x)}
 const u=cel.u,a=cel.a,big=o.size>=26,m=G[big?'mini':'unit'],par=PASS9;for(const k in A3)if(A3[k]>=0)gl.disableVertexAttribArray(A3[k]);gl.useProgram(cel.p);
 gl.uniform4f(u.H,SHV.at[0],SHV.at[1],shAge(),Math.max(70,o.size*3.2));gl.uniform1f(u.D,DIST);gl.uniform2f(u.C,par[0],par[1]);gl.uniform2f(u.K,par[2],par[3]);gl.uniform1f(u.time,clock%600);gl.uniform1f(u.big,+big);gl.uniform1f(u.day,isDark()?0:1);gl.uniform1f(u.low,LOW);gl.uniform1f(u.glt,rn.t%600);gl.uniform3fv(u.fog,FOG);gl.uniform1i(u.GX,1);
 gl.bindBuffer(gl.ARRAY_BUFFER,vb);for(const[k,z,q]of[['p',3,0],['n',3,12],['m',1,24]])if(a[k]>=0){gl.enableVertexAttribArray(a[k]);gl.vertexAttribPointer(a[k],z,gl.FLOAT,false,36,q)}
 const I=[['A',o.pos],['B',o.col],['S',o.st]];
 if(ANG){I.forEach(([k,v],i)=>{gl.bindBuffer(gl.ARRAY_BUFFER,cel.b[i]);gl.bufferData(gl.ARRAY_BUFFER,v,gl.DYNAMIC_DRAW);gl.enableVertexAttribArray(a[k]);gl.vertexAttribPointer(a[k],4,gl.FLOAT,false,0,0);ANG.vertexAttribDivisorANGLE(a[k],1)});ANG.drawArraysInstancedANGLE(gl.TRIANGLES,m.at,m.n,o.n);for(const[k]of I){ANG.vertexAttribDivisorANGLE(a[k],0);gl.disableVertexAttribArray(a[k])}}
 else for(let i=0;i<o.n;i++){for(const[k,v]of I)gl.vertexAttrib4f(a[k],v[i*4],v[i*4+1],v[i*4+2],v[i*4+3]);gl.drawArrays(gl.TRIANGLES,m.at,m.n)}
 for(const k of['p','n','m'])if(a[k]>=0)gl.disableVertexAttribArray(a[k]);useScene()}
let PASS9=[0,0,1,1];
/* the names and the places to press, over the picture: only written when something moved */
function placeSites(px,r){const o=LAY9;if(!o)return;const k=[o.gen,r.width|0,r.height|0,cv.offsetTop,LAY9K].join();if(k===place9)return;place9=k;SITES.forEach((h,i)=>{const b=o.box[i],[x0,y0]=px([b[0],b[1],0]),[x1,y1]=px([b[2],b[3],0]);Object.assign(h.el.style,{left:x0+'px',top:y0+'px',width:x1-x0+'px',height:y1-y0+'px'});h.el.classList.toggle('named',!!o.named[i]);h.el.classList.toggle('r',x0>r.width*.72);h.el.classList.toggle('l',x0<r.width*.16);h.el.style.setProperty('--mw',(o.named[i]||0)*(x1-x0)/Math.max(1,b[2]-b[0])+'px')})}

const lerp=(a,b,k)=>a.map((x,i)=>x+(b[i]-x)*k),bez=(B,t)=>{const u=1-t;return[0,1,2].map(i=>u*u*u*B[0][i]+3*u*u*t*B[1][i]+3*u*t*t*B[2][i]+t*t*t*B[3][i])};
const head=(L,d,T,z,hot,em,spread,out)=>{const c=along(d),c1=c.slice(3,6),c2=c.slice(6);{const D1=c.slice(0,3),a=.5,y=add(mul(c1,Math.cos(a)),mul(c2,Math.sin(a))),w=add(mul(c2,Math.cos(a)),mul(c1,-Math.sin(a)));L.push(['drone',{R:[...D1,...y,...w],T,s:z,hot,em}]);
  for(let q=0;q<4;q++){const Y=q===0?y:q===1?mul(w,1):q===2?mul(w,-1):mul(y,-1),W=q===0?w:q===1?mul(y,-1):q===2?y:mul(w,-1),o=6.5*out;L.push(['dblk',{R:[...D1,...Y,...W],T:add(T,mul(add(mul(D1,-2*out),add(mul(Y,o),mul(W,o))),z)),s:z,hot,em}])}}};
const PLACE={key:[[1,-.08,.10]],guard:[[.62,-1,-.10]],tok:[[1,-.72,.05]],prompts:[[1,.34,-.25]],fp:[[.85,1,.10],[.30,1,.55]],img:[[.95,-.40,-.75]],ain:[[.95,.50,-.70]],aout:[[.90,.62,.45]]};
const Y1=[0,1,0],Y0=[0,-1,0],inView=p=>narrow()?p:[p[0],Math.max(96,Math.min(452,p[1])),p[2]];
const surf=d=>mul(d,(Math.abs(d[0]/MA)**2.6+Math.abs(d[1]/MB)**2.6+Math.abs(d[2]/MC)**2.6)**(-1/2.6)),HOLD=[[[-.15,-1,.6],[-.75,-.95,.35],[-1,-.62,.3],[-1,.66,.3],[-.7,.85,.45],[-.1,.74,.75],[.5,-.9,.7],[.5,.72,.75]],[[-1,-.6,.45],[-1,.15,.45],[-.75,.75,.5],[.75,.75,.5],[1,.15,.45],[1,-.6,.45],[-.25,1,.6],[.3,1,.6]]].map(l=>l.map(unit)),
 onText=p=>p[2]>50&&Math.abs(p[0])<158&&Math.abs(p[1]+22)<84,
 GRIP=HOLD.map(l=>{let q=77;const rnd=()=>(q=q*16807%2147483647)/2147483647;return l.map(h=>{const a=[],c=surf(h);let tries=0;while(a.length<54&&tries++<12000){const n=unit([h[0]+(rnd()-.5)*1.7,h[1]+(rnd()-.5)*1.7,h[2]+(rnd()-.5)*1.7]),p=surf(n);if(onText(p)||p[2]<-70||Math.hypot(...sub(p,c))>84+a.length*2.4)continue;a.push({p,n,w:rnd()})}return a})}),
 /* the tail tentacles hold on by the side that faces the probe */
 TAIL=[Array.from({length:18},(_,j)=>{const a=j*2.4+.4,y=-Math.cos(a);return unit([-.8-.2*(j%3),(y<0?-1:1)*(.45+.5*Math.abs(y)),.75*Math.sin(a)])}),Array.from({length:10},(_,j)=>{const a=j*2.4+.4;return unit([Math.sin(a)*.95,.95+.1*(j%3),.55*Math.cos(a)])})];
const along=d=>{d=unit(d);const e=unit(cross(d,[.13,.21,1])),f=cross(d,e);return[...d,...mul(e,-1),...mul(f,-1)]};
/* a string of blocks along a bezier: w0 and w1 wide at its ends, g is how far it has come out (0 to 1) */
const beam=(L,B,w,g,o)=>{if(g<.004)return;let l=0,q=B[0];for(let i=1;i<=6;i++){const p=bez(B,i/6);l+=Math.hypot(...sub(p,q));q=p}if(l<1)return;L.push(['holo',{B,cab:3,ll:l,rad:w,taper:0,grow:g>=1?2:g,t0:0,len:1,...o}])};
const chain=(L,B,w0,w1,g,o)=>{if(g<.004)return;const n=16,D=[0];let q=B[0],l=0;for(let i=1;i<=n;i++){const p=bez(B,i/n);l+=Math.hypot(p[0]-q[0],p[1]-q[1],p[2]-q[2]);D.push(l);q=p}if(l<1)return;const al=[0];for(let j=1,i=1;j<8;j++){const w=l*j/8;while(D[i]<w)i++;al.push((i-1+(w-D[i-1])/(D[i]-D[i-1]))/n)}al.push(1);
 const ta=Math.max(.03,1-w1/w0),N=Math.min(149,Math.max(1.5,-l*Math.log(1-ta)/(ta*w0)));L.push(['chain',{B,cab:2,al,len:N,cnt:Math.min(Math.ceil(N),Math.ceil(g*(N+6))+1)*36,ll:l,rad:w0,taper:ta,grow:g,t0:0,...o}])};
/* where each tentacle takes hold: four places, and four smaller ones round each */
const HOLDS=[0,1].map(z=>{let q=91;const rnd=()=>(q=q*16807%2147483647)/2147483647-.5,near=(n0,w,u)=>{for(let i=0;i<60;i++){const n=unit([0,1,2].map(a=>n0[a]+w*(u[a]+rnd()*(.35+i*.03)))),p=surf(n);if(!onText(p))return{n,p}}return{n:n0,p:surf(n0)}};
 return[...HOLD[z],...TAIL[z].slice(0,2)].map(n0=>{const f=along(n0),a=f.slice(3,6),b=f.slice(6),four=(n,w)=>[[-1,-1],[1,-1],[1,1],[-1,1]].map(([x,y])=>near(n,w,add(mul(a,x*.7),mul(b,y*.7))));return four(n0,.40).map(h=>({...h,leaf:four(h.n,.17)}))})});
/* a web for each hold: a middle, eight spokes and three rings that lie on the model's surface; x marks points on the lettering */
const WEB=[0,1].map(z=>[...HOLD[z],...TAIL[z].slice(0,2)].map((n0,h)=>{const f=along(n0),a=f.slice(3,6),b=f.slice(6),pt=n=>{const p=surf(n);return{p,n:grad(p),x:onText(p)}};return{...pt(n0),n:n0,arm:Array.from({length:8},(_,i)=>{const t=(i+.25*Math.sin(i*5+h))*Math.PI/4;let R=.62+.12*Math.sin(i*3.7+h*2);const at=q=>pt(unit(add(n0,add(mul(a,q*Math.cos(t)),mul(b,q*Math.sin(t))))));while(R>.16&&at(R).x)R-=.05;return[.38,.68,1].map(q=>at(R*q))})}}));
const B1=[-1,0,0],F1=[1,0,0],fr=d=>{const e=unit(cross(d,[.13,.21,1]));return[e,cross(e,d)]},Q4=[[-1,-1],[1,-1],[1,1],[-1,1]];
const NODES=[0,1].map(z=>WEB[z].map((w,h)=>{let q=313+h*77;const rnd=()=>(q=q*16807%2147483647)/2147483647-.5,o=[];for(let i=0,g=0;i<22&&g<900;g++){const k=.35+1.05*(i/22),n=unit(w.n.map(v=>v+rnd()*k)),p=surf(n);if(onText(p)||p[2]<-60)continue;o.push({p,n:grad(p)});i++}return o}));
/* a lens finds its focus: quick moves with rests between them */
const rack=i=>{if(still.matches)return 1;const t=clock*(.55+.13*(i%5))+i*.77,n=Math.floor(t),h=k=>.38+.62*HB(i,k);return lerp([h(n)],[h(n+1)],ease((t-n)*4))[0]};
const DA={},HB=(a,b)=>{const x=Math.sin(a*127.1+b*311.7)*43758.5453;return x-Math.floor(x)};
/* cells a lens may look at in the plan state: near side only, off the lettering */
const LOOK=[0,1].map(z=>NODES[z].flat().filter(q=>q.p[0]<40));
function render(){const r=cv.getBoundingClientRect(),d=Math.min(opt('sharpness')==='standard'?1:2,devicePixelRatio||1),w=Math.round(r.width*d),h=Math.round(r.height*d);if(!w||!h)return;if(cv.width!==w||cv.height!==h){cv.width=w;cv.height=h}
 const sm=narrow(),W=sm?700:1320,H=sm?1847:1000,sc=Math.min(r.width/W,r.height/H),cx=W/2,cy=H/2,cur=S.now===null||S.phase!=='running'?null:stages()[S.now][3],run=S.phase==='running',KX=2*sc/r.width,KY=2*sc/r.height;
 thr=0;const al=V.all*V.all*(3-2*V.all),ga=Math.max(0,Math.min(1,lg)),rd=Math.max(0,Math.min(1.25,cr)),pt=clock-planAt,hold=rd*(1-Math.exp(-pt/1.6)),
  /* twitch(j): a short jerk at its own moment for each limb. wig: the rear shifts its weight in short bursts while the head stays fixed on the model */
  twitch=j=>{const q=(pt*(.42+.11*(j%4))+j*.37+.3)%1;return q<.10?rd*Math.sin(q/.10*Math.PI*2)*(1-q/.10):0},bt=pt<.55?-1:(pt-.55)%2.7,wig=bt>=0&&bt<.95?rd*Math.sin(bt/.95*Math.PI)*Math.sin(bt*Math.PI*2*4.2):0,jerk=twitch(2),
  calm=1-.94*Math.min(1,rd),nT=['guard','tok','prompts','fp','img','ain','aout'].reduce((a,k)=>a+V[k],0),P=.35,spi=ease(V.spi),s0=(sm?.75:.98)*(1-(sm?.04:.08)*spi),sw=(a,b)=>Math.sin(clock*.55*a+b),
  squash=R=>R.map((v,i)=>v*(i<3?1-.055*cr-.02*hold:1+.02*cr+.01*hold)),
  pose=(w,j)=>{const z=.085*cr+.03*hold+.040*w,y=-.10*cr+.075*w;return squash(turn(sm?mat(-1.18+.02*sw(1,0)*calm+z-(.36-.16*al)*lg,pitch+.1,(yaw-.05)*(1-.45*lg)+y):mat(-.05+.07*P+(.018+.014*P)*sw(1,0)*calm+z,pitch+.20+.015*sw(1.3,2)*calm,yaw*(1-(.42-.22*al)*lg)+(.02+.025*P)*sw(.8,1)*calm+y),X,.07*w+.05*j))},
  A0=(()=>{const R0=pose(0,0),R=pose(wig,jerk),h=[96,0,0],T0=lerp(sm?[420,868+4*sw(1.2,1)*calm,0]:[300+40*spi,350-10*spi+6*sw(1.2,1)*calm+8*cr+4*hold,14],lerp(sm?[392,846+4*sw(1.1,1),40]:[350,344+5*sw(1.1,1),50],sm?[430,860,20]:[405,318+5*sw(1.2,1),60],al),lg);return{R,T:add(add(T0,mul(app(R0,X),(-46*cr-10*hold)*s0)),mul(sub(app(R0,h),app(R,h)),s0)),s:s0}})(),oa=ease(OP)*(1-al),TT=add(sm?[462-90*oa,262+120*oa,0]:[1050-220*oa,316-14*oa+3*sw(.7,3),0],S.all?[0,0,0]:shake()),ts=(sm?.84:1.06)*(1-(sm?.02:.13)*oa),TR=mat(.012*sw(.6,0),.08,-.15+.02*sw(.5,1)),us=sm?.86:1,ln=CR.l*(1-al),
  /* on the model: x along its way, y into the surface */
  A=(()=>{if(ln<=0)return A0;const p=CR.free?surf(CR.n):way(CR.u),n=grad(p),q=CR.h?add(p,CR.h):way(CR.u+.05),z1=sm?.48:.60,N=app(TR,n),D=app(TR,unit(sub(q,p))),R1=(()=>{const y=mul(N,-1),x=unit(sub(D,mul(y,dot(D,y))));return[...x,...y,...cross(x,y)]})(),T1=add(add(app(TR,mul(p,ts)),TT),mul(N,(64+3*sw(3,0)*calm)*z1)),t=ease(ln*1.05),x=unit(lerp(A0.R.slice(0,3),R1.slice(0,3),t)),y0=lerp(A0.R.slice(3,6),R1.slice(3,6),t),y=unit(sub(y0,mul(x,dot(y0,x))));
   return{R:t>.999?R1:[...x,...y,...cross(x,y)],T:add(lerp(A0.T,T1,t),[0,-60*Math.sin(Math.PI*t),70*Math.sin(Math.PI*t)]),s:s0+(z1-s0)*t}})(),s=A.s;
 const mf=mfo('key'),mg=Math.sin(Math.PI*mf);
 if(sm&&al>.001){A.R=turn(A.R,X,-1.05*ease(al));A.T=add(A.T,[0,-34*ease(al),0])}
 const lit=k=>run&&(k===cur||k==='core'&&['core','anon','host'].includes(cur)||cur==='media'&&['img','ain','aout'].includes(k)),wp=v=>add(app(A.R,mul(v,s)),A.T),at={},px=v=>{const f=DIST/(DIST-v[2]);return[r.width/2+(v[0]-cx)*f*sc,cv.offsetTop+r.height/2+(v[1]-cy)*f*sc]};
 const ax=app(A.R,X),out=app(TR,unit([-1,0,.25])),L=[];
 thr=nT/7;const heat=Math.max(0,Math.min(1,(nT-1.5+1.1*V.key+.8*V.req+1.3*rd)/4.6)),eyes=lerp(HOT,ALERT,heat*heat*(3-2*heat));
 const fix=(x,y)=>{const a=unit(x),b=unit(sub(y,mul(a,dotv(y,a))));return[...a,...b,...cross(a,b)]},oy=p=>[p[0],p[1]+OP*(p[1]<-126?-26:p[1]>153?42:p[1]>69?20:0),p[2]],
  /* RIG: x runs up the model, -y faces the viewer, z points to its right side */
  RIG=fix(app(TR,[0,-1,0]),app(TR,[0,0,-1])),on3=p=>add(app(TR,mul(p,ts)),TT),
  carry=(k,lag,R,T,z,bow=1)=>{const o=L[L.length-1][1],t=ease((FLY[k]||0)*1.45-lag*.45)*(1-al);if(t<=0)return 0;const s0=o.s??1,h=Math.sin(Math.PI*t),r0=o.R||ID;
   o.R=fix(lerp(r0.slice(0,3),R.slice(0,3),t),lerp(r0.slice(3,6),R.slice(3,6),t));o.T=add(lerp(o.T,T,t),mul(sm?[(lag>.5?1:-1)*90,0,150]:[0,-150+300*lag,130],h*bow));o.s=s0+(z-s0)*t;o.em=Math.max(o.em||0,(o.em||0)*(1-t)+(run&&runs(k)?1.35:.75)*t);if(o.k!==undefined)o.k=o.k+(1-o.k)*t;return t},
  /* seat a part over the surface: n points out of the model, c is the part's own middle, u its outward side */
  seat=(n,gap,z,c,u)=>{const w=unit(app(TR,n)),up=app(TR,Math.abs(n[1])>.93?[0,0,1]:[0,-1,0]),x=unit(sub(up,mul(w,dotv(up,w)))),y=cross(w,x),v=cross(u,X),M=q=>add(add(mul(x,q[0]),mul(w,dotv(q,u))),mul(y,dotv(q,v))),R=[...M(X),...M([0,1,0]),...M(Z)];return[R,sub(add(on3(oy(surf(n))),mul(w,gap*us)),mul(app(R,c),z))]};
 const SKT=new Float32Array(88);if(al<.98)L.push(['model',{sha:shAge(),shp:SHV.p,R:TR,T:TT,s:ts*(1-al),sk:SKT,opn:OP,flow:run?1:0,wave,gly:rn.a}]);if(rn.a>0)glyTex();
 const pt3=(o,x,q)=>add(add(A.T,mul(ax,x*s)),mul(o,q*s)),turnOf=k=>{const u=mfo(k);return u<1e-6?0:ease(u)},busyOf=(...k)=>Math.max(0,...k.map(x=>Math.sin(Math.PI*turnOf(x)))),Wt=k=>k==='key'?V.key:k==='req'?V.req:V[k]||0,glowOf=k=>k==='core'?.35:Wt(k)*((run?.9:.55)+.45*rd)+(hov==='c'+k?.5:0),
  QT=Math.PI/2,front=['key','img','ain','prompts'],rear=['guard','fp','aout'],spin3={1:QT*front.reduce((a,k)=>a+turnOf(k),0),0:QT*turnOf('tok'),'-1':-QT*rear.reduce((a,k)=>a+turnOf(k),0)},hush={1:1-busyOf(...front),0:1-busyOf('tok'),'-1':1-busyOf(...rear)},gap=1+.035*rd+.05*ga+.012*nT+.012*sw(1.1,0)*calm,brk=ease(V.fp);
 /* one block's place: its layer turns about the line of sight, and each check moves its own blocks */
 const hatch=al<.5?0:ease(V.sw)*ease(V.spi*2-1),HG=(z,x)=>z>1?1:z<-1?-1:Math.round(Math.abs(x)/22)%2?1:-1,
  lidA=(d,q)=>{const a=-1.35*hatch*q,c=Math.cos(a),n=Math.sin(a);return[d[0],d[1]*c-d[2]*n,d[1]*n+d[2]*c]},
  /* anything mounted on a lid moves with it */
  lid=(p,...d)=>{if(hatch<.001||p[0]>-84||p[1]>-40)return[p,...d];const q=HG(p[2],p[0]),h=[0,-34,66*q];return[add(h,lidA(sub(p,h),q)),...d.map(v=>lidA(v,q))]};
 const place=(x,y,z)=>{const q=hush[x],g=ease(V.guard)*q*(1+.6*V.lv),jaw=ease(V.prompts)*q,im=ease(V.img)*q,ao=ease(V.aout)*q,ky=ease(V.key)*q;let h=mul([x,y,z],CP*gap),tl=0,tz=0;
  if(V.spi<.01)if(x===-1){h[0]-=26*brk*q;if(y===-1){h=add(h,[-6*g,0,0])}if(y===1&&z){h=add(h,[-12*ao,8*ao,z*14*ao]);tz=z*.22*ao}if(!y&&z)h[2]+=z*12*brk*q}
  if(V.spi<.01&&x===1){h[0]+=7*ky;if(y===1){h=add(h,[18*jaw,9*jaw,0]);tl=-.20*jaw}if(!y&&z)h=add(h,[4*im,0,z*15*im]);if(y===-1)tl=.14*ky;if(y&&z)tz=-z*.12*ky}
  const i=(x+1)*9+(y+1)*3+z+1,sp=ease(V.spi*1.5-(i%9)/9*.5);if(sp<1)h=lerp(h,app(turn(ID,X,-spin3[x]),h),0);const an=spin3[x]*(1-sp),w9=0,R=turn(turn(turn(A.R,X,an),Z,-tl),Y1,tz);let T=wp(app(turn(ID,X,an),h)),z1=1;if(sp>0){let p,u,f=[1,0,0],zz;if(x===1){p=[56,y*41-2,z*43];f=unit([1,-y*-.16,z*.16]);u=[0,1,0];zz=.60}else if(!x){const a=z||(y||1),n=y===-1?(z<0?0:z>0?0:1):y===0?(z<0?2:1):(z<0?3:z>0?3:2);p=[HIPX[n],4,a*46];f=[1,0,0];u=[0,1,0];zz=.50}else{const a=y*.78,b=z*.86,o=[-Math.sin(a),-Math.cos(a)*Math.cos(b),Math.cos(a)*Math.sin(b)];p=add(AB,o.map((v,i)=>v*AR[i]*.90));u=mul(o,-1);f=[1,0,0];zz=.74;[p,f,u]=lid(p,f,u)}
   const M=hwR(add(f,mul(u,-dot(f,u))),u),W=[0,3,6].map(k=>app(A.R,M.slice(k,k+3)));T=add(lerp(T,wp(p),sp),mul(app(A.R,[x*.4,y,z]),46*Math.sin(Math.PI*sp)*s));const x2=lerp(R.slice(0,3),W[0],sp),y2=lerp(R.slice(3,6),W[1],sp);R.splice(0,9,...fix(x2,y2));z1=1+(zz-1)*sp}
  if(w9<=0||al<.5)return{R,T,z:z1};const q9=SW[i*3%10],u=add(lerp(T,q9.T,w9),mul(unit(sub(T,A.T)),70*Math.sin(Math.PI*w9)));return{R:fix(lerp(R.slice(0,3),q9.R.slice(0,3),w9),lerp(R.slice(3,6),q9.R.slice(3,6),w9)),T:u,z:lerp([z1],[q9.z*.40],w9)[0]*(1-ease(w9*4-3))}},apart=0;
 L.push(['heart',{...A,s:s*(1-.34*spi)*(1-apart),hot:eyes,em:.8,flow:run?1:.3,wave}]);
 {const OWNER={'-1,-1,1':'guard','-1,1,1':'aout','-1,0,1':'fp','0,-1,1':'ain','0,1,1':'prompts','0,0,1':'img','0,1,0':'tok','1,1,0':'key'};let slot=0;const E4=[[-.60,-.62,.62],[.66,-.60,.60],[-.66,.62,.62],[.60,.66,.60]];let eyeN=0;
  for(let x=1;x>=-1;x--)for(let y=-1;y<2;y++)for(let z=-1;z<2;z++){const n=Math.abs(x)+Math.abs(y)+Math.abs(z);if(!n||n===1&&x===1)continue;const p=place(x,y,z);if(p.z<.02)continue;const own=OWNER[[x,y,Math.abs(z)]]||(x===0&&!z||x===1&&!z&&y?OWNER[[x,Math.abs(y),0]]:null),side=z||y;
   L.push(['cub'+(n===3?0:n===2?1:2),{R:p.R,T:p.T,s:s*p.z*(1-.02*busyOf(own||'key')),hot:eyes,em:own?glowOf(own):.3}]);
   /* basic lenses: one on each front corner, and a smaller one on the middle block of each side */
   if(x===1&&n===3){const y1=mul(p.R.slice(0,3),-1),x1=p.R.slice(3,6),q=1.35*us,i=eyeN++;L.push(['eye',{R:[...x1,...y1,...cross(x1,y1)],T:add(p.T,mul(y1,-30*s*p.z)),s:s*.92*p.z,hot:eyes,em:(run?1:.7)+.45*rd}]);}
   if(!x&&n===1){const u=unit(app(p.R,[0,y,z])),y1=mul(u,-1);L.push(['eye',{R:[...ax,...y1,...cross(ax,y1)],T:add(p.T,mul(u,29*s*p.z)),s:s*.7*p.z*(1-spi),hot:eyes,em:(run?.9:.55)+.4*rd}])}}}
 /* the spider's own parts: they come out of the cube as its blocks move apart */
 if(spi>.01&&apart<.98){const g=ease(V.spi*1.4-.25)*(1-apart),em=(run?1.15:.5)+.4*rd;if(g>.01){L.push(['thx',{...A,s:s*g,hot:eyes,em}],['abd',{...A,T:wp([-40*(1-g),0,0]),s:s*g*(.90+.012*nT+.012*sw(1.6,1)),hot:eyes,em:em+hatch*(.9+.3*Math.sin(clock*7))}]);{const k9=g*(.90+.012*nT+.012*sw(1.6,1));for(const q of[1,-1]){const h=[0,-34,66*q],o=mul(sub(h,lidA(h,q)),k9);L.push([q>0?'abl':'abr',{R:[X,Y1,Z].flatMap(v=>app(A.R,lidA(v,q))),T:wp(add([-40*(1-g),0,0],o)),s:s*k9,hot:eyes,em}])}}
   const n=28+(EYES.length-28)/7*nT,zm=ease(V.zoom);EYES.forEach(([p,d,k,l9],i)=>{const e=Math.max(0,Math.min(1,(n-i)))*g;if(e<.02)return;[p,d]=lid(p,d);const D=app(A.R,d);{const b=i<12?1.12:1.25,fo=zm*rack(i)*(l9?28:15)*k*b;L.push([l9?'lnl':'lns',{R:hwR(D,app(A.R,[.13,-1,.21])),T:wp(add(mul(p,.6+.4*g),mul(d,fo))),s:s*k*b*e,hot:eyes,em:em*(.95-.25*zm)+.6*Math.max(0,Math.sin(clock*1.3+i*2.4))*(1-.4*zm)}])}})}
  /* legs: a foot stays where it is until the body has moved on, then steps; the two sets of four take turns */
  const U=app(A.R,[0,-1,0]),on=ln>.985,free=ln>0&&!on,dc=Math.max(0,Math.min(.1,clock-CR.c)),lf=.88+.15*nT/7,air=al>.01;CR.c=clock;
  LEGS.forEach((l,i)=>{const e=ease(V.spi*1.9-.5-l.j*.13)*(1-apart);if(e<.02){CR.f[i]=null;return}const H=wp(l.h);let F,mp=null;
   if(on){const d=sub(wp([l.f[0]*.92*lf+22,60,l.f[2]*.92*lf]),TT);let m=surf(unit([0,3,6].map(k=>dot(d,TR.slice(k,k+3)))));if(m[2]>40&&Math.abs(m[0])<146&&Math.abs(m[1]+22)<80){const y=m[1]+22,x=m[0];m=80-Math.abs(y)<(146-Math.abs(x))?[x,(y<0?-80:80)-22,m[2]]:[Math.sign(x)*146,m[1],m[2]];m=surf(unit(m))}mp=m;F=on3(oy(m))}
   else{const w=free?clock*13+l.g*Math.PI:0,k=free?1:0;F=wp([l.f[0]*lf+k*34*Math.sin(w),l.f[1]*(1-.12*rd)-k*34*Math.max(0,Math.cos(w))-44*Math.max(0,twitch(i)),l.f[2]*lf*(1+.05*rd)])}
   let f=CR.f[i];if(!f||still.matches||air||e<.98)f=CR.f[i]={p:F,a:F,b:F,t:1,mp};
   else if(free){f.p=lerp(f.p,F,Math.min(1,dc*14));f.t=1;f.mp=null}
   else{const gone=Math.hypot(...sub(f.p,F));if(f.t>=1&&gone>(on?30:26)*s&&(gone>120*s||!CR.f.some((o,j)=>o&&LEGS[j].g!==l.g&&o.t<1))){f.a=f.p;f.b=on?F:add(F,mul(sub(F,f.p),.2));f.t=0;f.mp=mp}
    if(f.t<1){f.t=Math.min(1,f.t+dc/(on?.15-.05*CR.sp:.19));if(on)f.b=lerp(f.b,F,.25);f.p=add(lerp(f.a,f.b,ease(f.t)),mul(U,34*s*Math.sin(Math.PI*f.t)))}}
   if(on&&f.mp)SKT.set([...f.mp,.62*(f.t>=1?1:.2)],i*4);
   const p=lerp(H,f.p,e),K=bend(H,p,U,125*s*lf*e,182*s*lf*e);['lega','legb','legc'].forEach((g,q)=>{const d=sub(K[q+1],K[q]);L.push([g,{R:fix(d,add(mul(U,-1),mul(app(A.R,[0,0,-l.q]),.3))),T:K[q],s:Math.hypot(...d)/100,hot:eyes,em}])})})}
 /* each check's hardware */
 {const lgx=ease(V.reach)*(1-V.all);for(const k in HW){const g=ease(k==='lv'?V.lv*V.key:Wt(k))*(1-.9*busyOf(k==='lv'?'guard':k==='req'?'key':k))*(1-apart);if(g<.02)continue;const em=(run?.95:.55)+.4*rd+(hov==='c'+k?.5:0);for(const[m,Q,p,z]of HW[k](g,rd,lgx,still.matches?0:clock)){const[p2,a2,b2,c2]=lid(p,Q.slice(0,3),Q.slice(3,6),Q.slice(6));L.push([m,{R:[...app(A.R,a2),...app(A.R,b2),...app(A.R,c2)],T:wp(p2),s:s*z,hot:eyes,em}])}
   if(k==='fp')HOSE.forEach((B,i)=>chain(L,B.map((v,j)=>wp(j>1?lid(v)[0]:v)),12*s,10*s,g,{hot:eyes,em,flow:run?1:0,wave,ph:i+70}))}
  /* image checks add two larger lenses beside the main one */
  if(V.img>.02)for(const q of[-1,1]){const p=place(1,0,q),g=ease(V.img)*hush[1]*(1-apart);if(g>.02)L.push(['cam',{R:turn(A.R,Y1,-q*.16),T:add(p.T,add(mul(ax,(14+12*g)*s),mul(app(A.R,Z),q*10*s))),s:s*1.0*g,hot:eyes,em:.8+.4*rd}])}}
 /* needles for the basic checks slide into the gaps between layers and stay there; cameras and dishes ride out from the hull */
 {const pt=(g,k,lag,h,n,gap,z,lk)=>{const f=FLY[k]||0;if(f<.01||al>.98)return;const p=on3(oy(n.y===undefined?surf(n):[n.r*Math.sin(n.a),n.y,n.r*Math.cos(n.a)])),w=n.y===undefined?unit(app(TR,n)):unit(app(TR,[Math.sin(n.a),0,Math.cos(n.a)])),d=mul(w,-1),R=fix(add(d,mul(app(TR,[0,1,0]),lk||0)),app(TR,[0,1,.01]));L.push([g,{...A,T:wp(h),s:.2*s,hot:eyes,em:.6}]);carry(k,lag,R,add(p,mul(w,gap*us)),z*us*(.15+.85*Math.min(1,f*3)))};
  if(V.img>.02)[[-1,-.42,.62],[1,-.42,.62],[-1,.30,.70],[1,.30,.70]].forEach((n,i)=>pt('cam','img',i/4,[56,-60+40*i,50],unit(n),62,1.05,.16*sw(1.4,i*1.6)));
  if(V.ain>.02)[[-.92,.86,.5],[.92,.86,.5]].forEach((n,i)=>pt('dish','ain',i/2,[34,-70,i?-34:34],unit(n),60,1.05,.05*sw(1.8,i*2)))}
 {const g=Math.sin(Math.PI*ease(mf*1.2));}

 /* the lens seat holds one lens at a time: the plain one backs into the hull before the key lens comes forward */
 {const o=ease(1-V.key*2)*(1-apart);if(o>.01)L.push(['lens',{...A,T:add(A.T,app(A.R,[(30-60*(1-o)+8*lg+15*ease(V.zoom)*rack(3))*s,0,0])),s:s*.72,k:.55+.45*o,c:[94,0,0],hot:eyes,em:((run?.9:.30)+.55*P+.5*rd)*o}])}if(V.key>.5&&apart<.97){const e=ease(V.key*2-1)*(1-apart),gold=[1,.80,.42],a=V.kopen*e*(1-.85*mg),d=unit(app(A.R,[1,.02+.02*sw(.6,2),sm?.16:.30+.04*sw(.45,0)])),F=along(d),f1=F.slice(3,6),f2=F.slice(6),z=s*(.62+.38*e)*.98,c=wp([44+60*e+8*lg+15*ease(V.zoom)*rack(3),0,0]),up=run&&a>.5?1:0,spin=clock*(still.matches?0:up?1.6:.22)+5*(1-e)+Math.PI*2*ease(mf),
   at2=(x,y,w)=>add(c,mul(add(add(mul(d,x),mul(f1,y)),mul(f2,w)),z));
   const q0=unit(add([0,-1,0],mul(d,-dotv([0,-1,0],d)))),g1=mul(q0,-1),g2=cross(d,g1),FK=[...d,...g1,...g2];
   L.push(['key',{R:F,T:c,s:z,hot:gold,em:e*(.45+.75*a)}],['kslot',{R:FK,T:c,s:z,hot:gold,em:e*(.5+1.1*a)*(up?1+.25*Math.sin(clock*7):1)}]);
   {const co=Math.cos(spin),si=Math.sin(spin),y=add(mul(f1,co),mul(f2,si));L.push(['kring',{R:[...d,...y,...cross(d,y)],T:at2(0,0,0),s:z,hot:gold,em:e*(.35+.9*a)}])}
   for(let i=0;i<8;i++){const t=i*Math.PI/4,co=Math.cos(t),si=Math.sin(t),h=t+1.45*a,y=add(mul(f1,Math.cos(h)),mul(f2,Math.sin(h)));L.push(['kblade',{R:[...d,...y,...cross(d,y)],T:at2(9+i*.35,-33*co,-33*si),s:z,hot:gold,em:0}])}}

 /* the end of a front lens as it stands now, and where it points */
 const eyeTip=i=>{const[p,d,k,l9]=EYES[i];return[wp(add(p,mul(d,((l9?34:14)+ease(V.zoom)*rack(i)*(l9?28:15))*k*1.12))),app(A.R,d)]};
 /* ready: the probe looks the model over from where it stands. The main lens moves a line of light up and down it, the others jump from cell to cell */
 const sn=ease(V.scan);if(sn>.02&&al<.5){const T9=still.matches?1.1:pt,M=wp([112+8*lg,0,0]),yy=-.80*Math.cos(T9*1.15),N=14,line=Array.from({length:N+1},(_,u)=>{const f=-1.75+u/N*2.35,p=surf(unit([Math.sin(f),yy,Math.cos(f)]));return{t:onText(p),w:on3(add(oy(p),mul(grad(p),16)))}}),ray=(a,b)=>[a,lerp(a,b,.33),lerp(a,b,.67),b];
  for(let u=0;u<N;u++){const a=line[u],b=line[u+1];if(!a.t&&!b.t)beam(L,ray(a.w,b.w),6*us,1,{hot:eyes,em:1.6*sn,flow:.6,lk:1,ph:u})}
  for(let u=0;u<=N;u+=2)if(!line[u].t)beam(L,ray(M,line[u].w),1.5*us,sn>.97?1:sn,{hot:eyes,em:.62*sn,flow:.35,lk:1,ph:40+u,lo:1});
  const C9=LOOK[+sm];for(let i=0;i<12;i++){const t=T9*(.62+.09*(i%4))+i*.61,n=Math.floor(t),f=t-n,[E9]=eyeTip(i);let q=null,W=null;for(let a=0;a<7&&!q;a++){const c=C9[Math.floor(HB(i*7+a,n)*C9.length)],w=on3(add(oy(c.p),mul(c.n,15)));if(dotv(app(TR,c.n),sub(E9,w))>0){q=c;W=w}}if(!q)continue;
   const g=still.matches?1:Math.min(1,f/.16),o=still.matches?1:1-ease(Math.max(0,(f-.80)/.20));if(g<.02||o<.02)continue;beam(L,ray(E9,W),1.9*us,g,{hot:eyes,em:1.0*o*sn,flow:.55,lk:1,ph:60+i,lo:i%3?1:0})}}
 /* links: one bundle of data lines a check, out of three of its lenses. Each line goes to a cell of its own, and more join as the check goes on */
 [...Object.keys(CAB),'x0','x1'].forEach((k,j)=>{const G9=TG[k],ex=k[0]==='x';if(G9<.004){if(!ex)at[k]=A.T;return}const c=CAB[k],hi=ex?8+ +k[1]:c[1],w=WEB[+sm][hi],nd=NODES[+sm][hi],li2=ex?lit('core'):lit(k),out=app(TR,w.n),off=q=>on3(add(oy(q.p),mul(q.n,15))),H=off(w),
   LT=[0,4,8].map(q=>eyeTip((j*5+q)%12)),S0=LT[0][0],D=Math.hypot(...sub(H,S0)),sd=j%2?1:-1,
   /* on the model a link runs round the outside, so it never crosses the lettering */
   vs=sub(S0,TT),vh=sub(H,TT),as=Math.atan2(vs[1],vs[0]),da=(()=>{let d=Math.atan2(vh[1],vh[0])-as;while(d>Math.PI)d-=2*Math.PI;while(d<-Math.PI)d+=2*Math.PI;const o=DA[k];if(o!==undefined&&ln>.9){while(d<o-Math.PI)d+=2*Math.PI;while(d>o+Math.PI)d-=2*Math.PI;while(d>4.1)d-=2*Math.PI;while(d<-4.1)d+=2*Math.PI}return DA[k]=d})(),bw=ln*Math.min(1,Math.hypot(vs[0],vs[1])/(130*ts)),rc=236*ts*(1+.75*(da/Math.PI)**2),bow=(a,z)=>[TT[0]+rc*.88*Math.cos(a),TT[1]+rc*Math.sin(a),z],
   C1=lerp(add(S0,mul(LT[0][1],.26*D)),bow(as+da*.3,S0[2]+30),bw*.7),C2=lerp(add(H,mul(out,.30*D)),bow(as+da*.7,H[2]+30),ln),
   em=(li2?.95:.50)+.30*rd+(hov===k||hov==='c'+k?.4:0),fl={hot:li2?HOT:eyes,em,flow:li2?1:.12*rd,lk:1},more=G9<1?0:ex?16:(GROW[k]||0)*.95*(k==='guard'?1+.3*V.lv:1),reach=Math.min(1,G9),w0=(2.1+.8*rd)*us,sp9=1+1.9*bw;
  nd.forEach((q,v)=>{const first=v<6,g0=first?reach*(G9<1?.66+.50*HB(j,v):1):ease(Math.min(1,G9-1))*sprout(more,(v-6)*1.15);if(g0<.01)return;const J=(a,m)=>[(HB(v+a,j)-.5)*m,(HB(v+a,j+9)-.5)*m,(HB(v+a,j+17)-.5)*m];
   beam(L,[add(LT[v%3][0],J(1,5)),add(C1,J(2,50*sp9)),add(C2,J(3,66*sp9)),off(q)],w0*(v%4?1:1.35),Math.min(1,g0),{...fl,ph:j*23+v*1.7,lo:v%3?1:0})});
  if(!ex){at[k]=add(bez([S0,C1,C2,H],.5),[0,-22,0]);if(!sm)at[k][1]=Math.max(84,Math.min(at[k][1],500))}});
 /* key on, nothing switched on yet: the cube stays shut in a cocoon of light */
 {const c9=ease(V.coc)*(1-spi)*(1-apart);if(c9>.01)for(let v=0;v<6;v++){const a9=v*Math.PI/6+.35+(still.matches?0:clock*.12*(v%2?1:-1)),co=Math.cos(a9),si=Math.sin(a9),tl=.42*(v%2?1:-1),pt=q=>{const x=Math.cos(q),z=Math.sin(q),d=unit([z*si*.9+x*tl,x*co-z*si*.35,z*co+x*si]),m=Math.max(...d.map(Math.abs));return wp(mul(d,lerp([100/m],[134],.55)[0]))};for(let i=0;i<8;i++){const q=[0,1/3,2/3,1].map(u=>pt((i+u)*Math.PI/4));beam(L,q,4.5*us,1,{hot:eyes,em:.95*c9,flow:1,ph:v*3+i})}}}
 /* Probe all: every host with every one of its targets, each target one small model, all in one picture */
 const Q9=al>.02?layout3(sm,r.width/sc):null;if(Q9){const ss=x=>{x=Math.max(0,Math.min(1,x));return x*x*(3-2*x)},T9=now(),dt9=Math.min(.1,(T9-Q9.t)/1000),ez=still.matches?1:Math.min(1,dt9*7),rad=Q9.size*.55,us2=Q9.size/62,over=S.phase==='done'&&!U9.failed;Q9.t=T9;
  const at9=k=>[Q9.pos[k*4],Q9.pos[k*4+1],Q9.pos[k*4+2]],dk1=+isDark(),nb=Q9.n;if(Q9.dk!==dk1){Q9.dk=dk1;SITES.forEach((h,i)=>{const c=rgb(PC[hueOf(h.name)][dk1]);for(let k=Q9.first[i];k<Q9.first[i]+Q9.cnt[i];k++)Q9.col.set(c,k*4)})}
  SITES.forEach((h,i)=>{const d=Math.floor(finished(h,over)/Q9.per+1e-6),a=run&&working(h),hv=hov==='h'+i?1:0,f=Q9.first[i],n=Q9.cnt[i];h.block=Math.min(n-1,d);for(let k=0;k<n;k++){const o=(f+k)*4,st=Q9.st;st[o]=ss(V.all*2.2-.9*(f+k)/nb);st[o+1]+=((a&&k===h.block?1:0)-st[o+1])*ez;st[o+2]+=((d>k||over?1:0)-st[o+2])*ez;st[o+3]+=(hv-st[o+3])*ez}});
  L.push(['cells',Q9]);if(run)glyTex();
  /* ready: the lenses look the targets over from where the probe stands */
  if(sn>.02&&al>.5)for(let e=0;e<26;e++){const t=(still.matches?1.1:pt)*(.80+.07*(e%4))+e*.37,m=Math.floor(t),f=t-m,k=Math.floor(HB(e,m)*nb),[E9]=eyeTip((e*5)%12),c=at9(k),W=add(c,mul(unit(sub(E9,c)),rad)),g=still.matches?1:Math.min(1,f/.18),o=still.matches?1:1-ss((f-.78)/.22);if(g>.02&&o>.02)beam(L,[E9,lerp(E9,W,.33),lerp(E9,W,.67),W],1.6,g,{hot:Q9.key[k]?ALERT:eyes,em:.85*o*sn,flow:.5,lk:1,ph:80+e,lo:e%2})}
  /* the small probes: sent out for the hosts of the batch at work. The first one of a host is on the target being probed, the others land on the next ones */
  const V9T=runT();if(V9T>=0)for(const q of SWARM){const h=SITES[q.i];if(!h)continue;const i=q.i,j=q.j,ky=h.key,hk=ky?ALERT:HOT,ks=ky?Object.keys(PART).filter(k=>S[k]):[],end=Math.min(q.end,stopAt()),ride=q.c===0,wk=ride&&run&&working(h),C=at9(Q9.first[i]+Math.min(Q9.cnt[i]-1,h.block+q.c));
   q.p=q.p&&!still.matches?lerp(q.p,C,Math.min(1,dt9*5)):C;const C9=q.p,vIn=t=>still.matches?1:Math.max(0,Math.min(1,(t-q.t0-.05-.016*j)/.95)),
    inn=wp([-158,-24,(j%3-1)*14]),rim=wp([-120-26*(j%4),-150,(j%2?-1:1)*18]),o0=unit([[.15,-.30,1],[1,-.2,.55],[-1,-.15,.55],[.55,-1,.45],[-.55,-1,.45]][j%5]),[e1,e2]=fr(o0),f=(still.matches?0:clock*1.25*(j%2?1:-1))+j*1.7,o=unit(add(o0,mul(add(mul(e1,Math.cos(f)),mul(e2,Math.sin(f))),.42))),go9=mul(add(mul(e1,-Math.sin(f)),mul(e2,Math.cos(f))),j%2?1:-1),to=add(C9,mul(o,rad+3)),
    B=[rim,add(rim,[20-10*(j%3),-(sm?50:95)-14*(j%4),30]),add(to,[sm?-20:-130+16*(j%4),(sm?-60:-70)+22*(j%5-2),60]),to],way=v=>v<.22?lerp(inn,rim,ss(v/.22)):bez(B,ss((v-.22)/.78));
   if(ride){q.a=still.matches?+wk:(q.a||0)+(wk-(q.a||0))*Math.min(1,dt9*4);if(q.a>.02)for(let u=0;u<3;u++){const J=m=>[(HB(u,j)-.5)*m,(HB(u,j+5)-.5)*m,0];beam(L,[B[0],add(B[1],J(16)),add(B[2],J(16)),lerp(B[3],C9,.4)],u?1.8:2.5,still.matches?1:ss((V9T-q.t0-.12)/.35),{hot:hk,em:q.a*(u?.8:1.1),flow:1,lk:1,ph:j*3+u,lo:u?1:0})}}
   const v=V9T>end?(still.matches?0:vIn(end)*(1-ss((V9T-end-.01*(j%7))/1.0))):vIn(V9T);if(v<=.001)continue;
   const land=ss((v-.70)/.30),legs=land,fold=ss((v-.16)/.12)*(1-land),back9=V9T>end?-1:1,D0=way(v),dv=sub(way(Math.min(1,v+.03)),way(Math.max(0,v-.03))),fly=v<.24?app(A.R,unit([1,-.35,.2*(j%3-1)])):unit(add(mul(dv,back9),[1e-3,0,0])),
    d=unit(lerp(fly,go9,land)),R=fix(d,lerp([0,1,.12],mul(o,-1),land)),z=lerp([.40],[Math.max(sm?.30:.23,Math.min(.46,us2*.6))],land)[0]*(.45+.55*ss((v-.05)/.25))*(ride?1:.85),s9=z*.27,w=still.matches?0:Math.sin(clock*(land<1?15:9)+j)*.15*legs,p9={T:D0,s:s9,hot:hk,em:wk||land<1?.95:.45};
   L.push(['tsp',{...p9,R,lo:1}]);if(legs>.05){const l={...p9,s:s9*(.3+.7*legs),lo:1};L.push(['tl0',{...l,R:turn(turn(R,Y1,w),X,.4*Math.abs(w))}],['tl1',{...l,R:turn(turn(R,Y1,-w),X,-.4*Math.abs(w))}])}
   if(fold>.05)L.push(['rot',{...p9,R,s:s9*(.4+.6*fold),em:1.1}]);
   if(ky&&land>.5)for(const c of['guard','lv','tok','prompts','ain','aout'])if((c==='lv'?S.guard>1:S[c])&&G['hw_'+c].n)L.push(['hw_'+c,{...p9,R,lo:1}]);
   if(wk&&land>.9){const m=ks.length>2?4:3,S1=add(D0,mul(app(R,[92,-6,0]),s9));for(let c=0;c<m;c++){const n=unit(add(o0,mul(add(mul(e1,Math.cos(c*2.4+j)),mul(e2,Math.sin(c*2.4+j))),1.0+.5*(c%2)))),E=add(C9,mul(n,rad*.8));beam(L,[S1,add(S1,add(mul(o,rad*.4),mul(d,-rad*.3))),add(E,mul(n,rad*.5)),E],1.7,1,{hot:hk,em:1.05,flow:1,lk:1,ph:j*7+c,lo:1})}}}}

 /* console */
 const dk=DECK[sm?'n':'w'],kd=sm?'n':'w',DR=mat(0,dk.p,0),DT=dk.T,dp=v=>add(app(DR,v),DT),RX=(R,a)=>{const c=Math.cos(a),z=Math.sin(a);return[...R.slice(0,3),...[0,1,2].map(i=>c*R[3+i]+z*R[6+i]),...[0,1,2].map(i=>c*R[6+i]-z*R[3+i])]},RY=(R,a)=>{const c=Math.cos(a),z=Math.sin(a);return[...[0,1,2].map(i=>c*R[i]-z*R[6+i]),...R.slice(3,6),...[0,1,2].map(i=>c*R[6+i]+z*R[i])]},RZ=(R,a)=>{const c=Math.cos(a),z=Math.sin(a);return[...[0,1,2].map(i=>c*R[i]+z*R[3+i]),...[0,1,2].map(i=>c*R[3+i]-z*R[i]),...R.slice(6)]},arm=S.phase==='planned';
 L.push(['deck_'+kd,{R:DR,T:DT,hot:eyes,em:(run?.9:.6)+.3*P}],['logo_'+kd,{R:DR,T:DT,tex:logoTex()}],['pad_'+kd,{R:DR,T:DT,tex:padTex()}],['run_'+kd,{R:DR,T:DT,tex:goTex()}],['ant_'+kd,{R:DR,T:DT,hot:eyes,em:run?.75+.55*Math.sin(clock*9):.22+.5*rd}],['pane_'+kd,{R:DR,T:DT,tex:paneTex(kd,dk.pan)}]);
 gl.useProgram(prog);theme3();targets(w,h);PASS9=[cx,cy,KX,KY];const pass=low=>{LOW=low;useScene();gl.uniform1f(U.D,DIST);gl.uniform1f(U.low,low);gl.uniform1f(U.time,clock);gl.uniform2f(U.C,cx,cy);gl.uniform2f(U.K,KX,KY);let lit9=false;const light=()=>{if(lit9)return;lit9=true;gl.enable(gl.BLEND);gl.blendFuncSeparate(gl.ONE,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE);gl.depthMask(false);for(const[g,o]of L)if(g==='holo'&&!(low&&o.lo))draw(g,o);gl.depthMask(true);gl.disable(gl.BLEND)};
  /* light goes over everything solid, and under the controller */
  for(const[g,o]of L){if(g==='holo'||low&&o.lo)continue;if(g.startsWith('deck_')){light();gl.clear(gl.DEPTH_BUFFER_BIT)}draw(g,o)}light()},full=(m,t)=>{gl.uniform1f(PU.mode,m);gl.bindTexture(gl.TEXTURE_2D,t);gl.drawArrays(gl.TRIANGLES,0,3)};
 gl.disable(gl.BLEND);gl.bindFramebuffer(gl.FRAMEBUFFER,fb[0].f);gl.viewport(0,0,fw,fh);gl.clearColor(0,0,0,0);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);pass(1);
 usePost();gl.uniform2f(PU.res,fw,fh);gl.bindFramebuffer(gl.FRAMEBUFFER,fb[1].f);gl.uniform2f(PU.step_,1.7/fw,0);full(0,fb[0].t);gl.bindFramebuffer(gl.FRAMEBUFFER,fb[2].f);gl.uniform2f(PU.step_,0,1.7/fh);full(0,fb[1].t);
 gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,w,h);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);gl.uniform2f(PU.res,w,h);gl.uniform2f(PU.C2,cx,cy);gl.uniform2f(PU.K2,KX,KY);gl.uniform1f(PU.thr,thr*thr);gl.uniform1f(PU.floorY,(sm?600:560));gl.uniform1f(PU.baseY,(sm?640:636));gl.uniform1f(PU.time,still.matches?0:clock%7);gl.uniform4f(PU.tw,TT[0],TT[1],A.T[0],A.T[1]);full(2,fb[0].t);
 pass(0);usePost();gl.enable(gl.BLEND);gl.blendFunc(gl.ONE,gl.ONE_MINUS_SRC_COLOR);gl.uniform2f(PU.res,w,h);full(1,fb[2].t);gl.disable(gl.BLEND);
 const fs=Math.max(11.5,Math.min(15,15*sc));if(scn.style.getPropertyValue('--fs')!==fs+'px')scn.style.setProperty('--fs',fs+'px');
 for(const k in at){const e=LABS[k];if(!e)continue;const[x,y]=px(at[k]),no=(V[k]<.7&&k!=='core'||V.all>.3||V.reach<.75||!runs(k));e.classList.toggle('off',no);e.classList.toggle('live',lit(k));const hw=sm&&k!=='key'?0:e.offsetWidth/2;e.style.transform=`translate(${Math.max(4,Math.min(r.width-e.offsetWidth-4,x-hw)).toFixed(1)}px,${(y-(sm?e.offsetHeight/2:k!=='key'&&1?e.offsetHeight:0)).toFixed(1)}px)`}
 const put=(e,x,y,w,h)=>{const[a,b]=px(dp([x,y,10])),z=sc*DIST/(DIST-dp([x,y,6])[2]);Object.assign(e.style,{left:a+'px',top:b+'px',width:w*z+'px',height:h?h*z*Math.cos(dk.p)+'px':''})};
 {const[X0,Y0,w,h]=dk.pan,at2=(b,q)=>put(b,X0-w/2+q[0]+q[2]/2,Y0-h/2+q[1]+q[3]/2,q[2],q[3]);const Z1=zones(w,h);if(asks()){const q=Z1.led,p=q[2]/(COLS+8),rows=Math.floor(q[3]/p),y0=q[1]+(q[3]-rows*p)/2;for(const[k,x,y,bw,bh]of askBox(rows))at2($(k),[q[0]+(x+4)*p-3,y0+y*p-11,bw*p+6,bh*p+15])}all('#miss button').forEach((b,i)=>Z1.pre[i]&&at2(b,Z1.pre[i]));all('#auth button').forEach((b,i)=>Z1.key[i]&&at2(b,Z1.key[i]));all('#chk button').forEach((b,i)=>at2(b,tileAt(i,w,h)));keysFor(kd);if(typing){const R=keyRects(kd,w,h);all('#keys button').forEach((b,i)=>at2(b,R[i]))}}put($('go'),...dk.go);put($('stick'),...dk.stk,176*dk.hr,152*dk.hr);
 $('sites').hidden=V.all<.6;if(!$('sites').hidden)placeSites(px,r);
 /* the readout is drawn on the glass of the flip-up screen */
 if(!$('goal').hidden){const[X0,Y0,pw,ph]=dk.pan,q=zones(pw,ph).led,x0=X0-pw/2+q[0],y0=Y0-ph/2+q[1],a=px(dp([x0,y0,5])),b=px(dp([x0+q[2],y0+q[3],5])),c=px(dp([x0,y0+q[3],5]));Object.assign($('goal').style,{left:a[0]+'px',top:a[1]+'px',width:b[0]-a[0]-(a[0]-c[0])+'px',height:b[1]-a[1]+'px'})}
 HITS={TT,ts,x:v=>(v-r.width/2)/sc+cx,y:v=>(v-r.height/2)/sc+cy};const[ex,ey]=px(TT),bw=190*ts*sc,bh=238*ts*sc;Object.assign($('edit').style,{left:ex-bw+'px',top:ey-bh+'px',width:2*bw+'px',height:2*bh+'px'});}
/* a tap on a model makes it shiver: from the place that was hit. A drag that turns the view does not, nor a tap beside it */
let tapAt=null;scn.addEventListener('pointerdown',e=>{tapAt=[e.clientX,e.clientY]},true);
scn.addEventListener('click',e=>{const b=cv.getBoundingClientRect(),onHost=S.all&&e.target.closest&&e.target.closest('.p3-host'),h=onHost?SITES.findIndex(q=>q.el===onHost):-1;if(!HITS||still.matches)return;
 if(!e.detail){if(h>=0&&LAY9){const q=LAY9.box[h];shiver([(q[0]+q[2])/2,(q[1]+q[3])/2])}else if(e.target===$('edit'))shiver([HITS.TT[0],HITS.TT[1]]);return}
 if(tapAt&&Math.hypot(e.clientX-tapAt[0],e.clientY-tapAt[1])>6||e.target!==cv&&e.target!==$('edit')&&h<0)return;
 const x=HITS.x(e.clientX-b.left),y=HITS.y(e.clientY-b.top);if(S.all?h>=0:Math.hypot((x-HITS.TT[0])/(MA*1.2*HITS.ts),(y-HITS.TT[1])/(MB*1.1*HITS.ts))<=1)shiver([x,y])},true);
let drag=null;cv.onpointerdown=e=>{drag=[e.clientX,e.clientY,yaw,pitch];cv.setPointerCapture(e.pointerId)};cv.onpointermove=e=>{if(!drag)return;yaw=Math.max(-.1,Math.min(1.15,drag[2]-(e.clientX-drag[0])*.005));if(e.pointerType==='mouse')pitch=Math.max(-.4,Math.min(.5,drag[3]-(e.clientY-drag[1])*.004));kick()};cv.onpointerup=cv.onpointercancel=()=>drag=null;cv.ondblclick=()=>{yaw=YAW;pitch=PITCH;kick()};

/* ---- controls ---- */
{const e=$('stick'),HK={},aim=()=>{const q=Object.values(HK),x=q.reduce((a,d)=>a+d[0],0),y=q.reduce((a,d)=>a+d[1],0),m=Math.hypot(x,y);if(m){pad.x=x/m*.72;pad.y=y/m*.72}pad.on=pad.to=+!!m;pad.on=!!m};let o=null;const turnBy=(a,b)=>{if(steers()){kick();return}yaw=Math.max(-.1,Math.min(1.15,yaw-a));pitch=Math.max(-.4,Math.min(.5,pitch-b));kick()},at1=v=>{const b=e.getBoundingClientRect(),c=x=>Math.max(-.92,Math.min(.92,x));pad.x=c((v.clientX-b.left)/b.width*2-1);pad.y=c((v.clientY-b.top)/b.height*2-1);const h=Math.max(Math.abs(pad.y)/.76,(Math.abs(pad.x)+Math.abs(pad.y)/1.732)/.86);if(h>1){pad.x/=h;pad.y/=h}};
 e.onpointerdown=v=>{o=[v.clientX,v.clientY];at1(v);pad.to=1;pad.on=true;e.setPointerCapture(v.pointerId);kick()};e.onpointermove=v=>{at1(v);if(o){const w=e.offsetWidth;turnBy((v.clientX-o[0])/w*.95,(v.clientY-o[1])/w*.75);o=[v.clientX,v.clientY]}kick()};e.onpointerup=e.onpointercancel=e.onlostpointercapture=()=>{o=null;pad.on=false;pad.to=hov==='stk'?.4:0;kick()};
 e.addEventListener('wheel',v=>{v.preventDefault();if(steers()){const c=q=>Math.max(-.9,Math.min(.9,q));pad.vx=c(pad.vx+v.deltaX*.006);pad.vy=c(pad.vy+v.deltaY*.006)}turnBy(-v.deltaX*.0022,-v.deltaY*.0018)},{passive:false});e.onkeydown=v=>{if(v.ctrlKey||v.metaKey||v.altKey)return;const d={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[v.key];if(d){v.preventDefault();v.stopPropagation();HK[v.key]=d;aim();turnBy(d[0]*.07,d[1]*.06)}};e.onkeyup=v=>{delete HK[v.key];aim();kick()};
 e.onpointerenter=()=>{hov='stk';if(!o)pad.to=.4;kick()};e.onpointerleave=()=>{hov='';if(!o)pad.to=0;kick()};e.onblur=()=>{for(const k in HK)delete HK[k];aim();kick()};e.ondblclick=()=>{yaw=YAW;pitch=PITCH;kick()}}
const FONT={};'0 3E5149453E 1 00427F4000 2 4261514946 3 2141454B31 4 1814127F10 5 2745454539 6 3C4A494930 7 0171090503 8 3649494936 9 064949291E A 7E1111117E B 7F49494936 C 3E41414122 D 7F4141221C E 7F49494941 F 7F09090901 G 3E4149497A H 7F0808087F I 00417F4100 J 2040413F01 K 7F08142241 L 7F40404040 M 7F020C027F N 7F0408107F O 3E4141413E P 7F09090906 Q 3E4151215E R 7F09192946 S 4649494931 T 01017F0101 U 3F4040403F V 1F2040201F W 3F4038403F X 6314081463 Y 0708700807 Z 6151494543 % 2313086462 - 0808080808 , 0050300000 . 0060600000 : 0036360000 ? 0201510906'.split(' ').forEach((x,i,a)=>{if(i%2===0)FONT[x]=a[i+1].match(/../g).map(h=>parseInt(h,16))});
const COLS=156,SEG=26,LED={v:'',u:'',line:'',pc:0,run:false,t0:0,key:'',off:null};
const askBox=rows=>[['yes',88,34],['no',127,28]].map(([k,x,w])=>[k,x,rows-17,w,16]);
function ledDraw(rt=LED.rt||.21){LED.rt=rt;const c=$('led'),w=1312,h=Math.round(w*rt);
 const now=performance.now(),on=still.matches||now%1000<560,shown=still.matches?99:Math.floor((now-LED.t0)/22),key=[w,h,LED.v,LED.u,LED.line,LED.pc.toFixed(3),LED.tip,LED.live,S.phase,act(),asks()?'ask'+hov+held:'',HO.on,performance.now()<HO.tip,on,Math.min(shown,LED.line.length+1)].join('|');if(key===LED.key)return;LED.key=key;
 const p=w/(COLS+8),rows=Math.floor(h/p),x0=(w-COLS*p)/2,y0=(h-rows*p)/2,dots=[[],[],[]],ink0=[],g=c.getContext('2d');c.width=w;c.height=h;
 const put=(k,x,y)=>{if(x>=0&&x<COLS&&y>=0&&y<rows)dots[k].push(x,y)},wide=(t,z)=>t.length*6*z-z,text=(k,t,x,y,z)=>{for(const ch of t){(FONT[ch]||[]).forEach((b,i)=>{for(let q=0;q<7;q++)if(b>>q&1)for(let a=0;a<z*z;a++)put(k,x+i*z+a%z,y+q*z+(a/z|0))});x+=6*z}};
 const gap=Math.max(1,Math.floor((rows-14-7-6)/4)),y1=gap,y2=y1+14+gap,y3=y2+7+gap,pct=LED.live?Math.round(LED.pc*100)+'%':'',z=wide(LED.v,2)+4+wide(LED.u,1)+(pct?wide(pct,2)+6:0)>COLS?1:2;
 text(0,LED.v,0,y1+(z===1?7:0),z);text(1,LED.u,wide(LED.v,z)+5,y1+7,1);if(pct)text(0,pct,COLS-wide(pct,2),y1,2);
 const cut=LED.line.length>26&&!LED.live?LED.line.lastIndexOf(' ',26):-1,L1=cut>0?LED.line.slice(0,cut):LED.line,L2=cut>0?LED.line.slice(cut+1):'',s2=Math.max(0,shown-L1.length);
 text(1,L1.slice(0,shown),0,y2,1);text(1,L2.slice(0,s2),0,y3,1);if(asks()){text(0,'RUN THEM?',0,y3,1);for(const[k,X,Y1,W,H]of askBox(rows)){const fill=held===k||(k==='yes')!==(hov==='no'),t=k.toUpperCase(),tx=X+Math.round((W-(t.length*6-1))/2),ty=Y1+4,on=new Set;for(let i=0;i<t.length;i++)FONT[t[i]].forEach((b,a)=>{for(let q=0;q<7;q++)if(b>>q&1)on.add((tx+i*6+a)+','+(ty+q))});for(let yy=Y1;yy<Y1+H-1;yy++)for(let xx=X;xx<X+W;xx++){const cx=xx===X||xx===X+W-1,cy=yy===Y1||yy===Y1+H-2;if(cx&&cy)continue;const ink=on.has(xx+','+yy);if(fill?!ink:ink||cx||cy)put(0,xx,yy);else if(fill)ink0.push(xx,yy)}}}else if(!LED.live&&!L2&&!LED.tip)text(0,needHold()?HO.on?'KEEP HOLDING':performance.now()<HO.tip?'LET GO TOO EARLY':'HOLD HEX BUTTON TO RUN':act()==='plan'?'PRESS HEX BUTTON TO PLAN':'',0,y3,1);const cx=L2&&s2?Math.min(s2,L2.length)*6:Math.min(shown,L1.length)*6;if(on&&!asks()&&cx+5<=COLS)for(let a=0;a<35;a++)put(0,cx+a%5,(L2&&s2?y3:y2)+(a/5|0));
 const lit=Math.round(LED.pc*SEG);for(let i=0;i<SEG;i++)for(let a=0;a<30;a++)if(i<lit||i===lit&&LED.run&&on)put(i<lit?0:2,i*6+a%5,y3+(a/5|0));
 const cell=(x,y,q)=>g.rect(x0+(x+.5-q/2)*p,y0+(y+.5-q/2)*p,q*p,q*p);
 g.fillStyle='#ffb45a14';g.beginPath();for(let y=0;y<rows;y++)for(let x=0;x<COLS;x++)cell(x,y,.62);g.fill();
 ['#ffb03a','#e8913a','#ff5a36'].forEach((f,k)=>{const d=dots[k];g.fillStyle=f;g.globalAlpha=.24;g.beginPath();for(let i=0;i<d.length;i+=2)cell(d[i],d[i+1],1.9);g.fill('nonzero');g.globalAlpha=1;g.beginPath();for(let i=0;i<d.length;i+=2)cell(d[i],d[i+1],.8);g.fill()});if(ink0.length){g.fillStyle='#120b02';g.beginPath();for(let i=0;i<ink0.length;i+=2)cell(ink0[i],ink0[i+1],1.08);g.fill()}}
/* ---- names and hosts ---- */
function ends(){const raw=S.url.trim(),url=KNOWN[raw]||raw,base=url.replace(/\/+$/,''),host=(url.match(/^\w+:\/\/([^/?#]*)/)||[,url])[1],name=NAMEOF[base]||host||'No endpoint';return{url,name,i:hueOf(host)}}
function hueOf(n){let h=2166136261;for(const c of new TextEncoder().encode(String(n).toLowerCase()))h=Math.imul(h^c,16777619)>>>0;return h%8}
/* the scene's own ground says which theme is on: Light, Dark or the system's */
function isDark(){return getComputedStyle(scn).backgroundColor==='rgb(9, 12, 15)'}
function kick(){if(!raf&&live())raf=requestAnimationFrame(frame)}
/* how far the check at work is: its requests so far of the fewest the plan expects */
function frac(){if(S.phase!=='running')return S.cut;const s=stages()[S.now??0];return Math.min(1,s?S.inStage/Math.max(1,s[1]):0)}
/* how far a check is through its own stages: 0 to 1 */
function through(k){const st=stages();let n=0,d=0;st.forEach((x,i)=>{if(k===x[3]||x[3]==='media'&&['img','ain','aout'].includes(k)){n++;d+=i<S.now?1:i===S.now?frac():0}});return n?d/n:0}
let hovWas='',told=0;
function keyPos(){if(!S.all)return S.auth;const b=boundOf().length;return !b?0:b>=offers().length?2:1}

/* ---- controls ---- */
const lock=()=>S.phase==='running'||!!U9.busy;
function set(o){if(lock())return;const was=moKey();Object.assign(S,o);morph(was);page.changed();paint()}
function morph(was){const n=moKey();for(const k in MO)if(n[k]!==was[k]){const m=MO[k];m.n=Math.min(m.n+1,Math.ceil(m.p-1e-6)+2)}}
const flip=k=>{if(tileOff(k)||S.all)return;if(k==='guard')return set({guard:(S.guard+1)%3});if(k==='prompts'){const i=SETS.indexOf(S.prompts);return set({prompts:i+1<SETS.length?SETS[i+1]:''})}set({[k]:!S[k]})};
for(const k of MODS)$('c-'+k).onclick=()=>flip(k);
all('#miss button').forEach((b,i)=>b.onclick=()=>set(i?{auth:1,...MI[i][1]}:MI[0][1]));
all('#auth button').forEach((b,i)=>b.onclick=()=>S.all?keyTo(i):set({auth:i}));
for(const[k,e]of[['go',$('go')],['yes',$('yes')],['no',$('no')],...all('#miss button').map((b,i)=>['m'+i,b]),...all('#auth button').map((b,i)=>['a'+i,b]),...[...MODS,'type'].map(k=>['c'+k,$('c-'+k)])]){
 e.onpointerenter=e.onfocus=()=>{hov=k;kick()};e.onpointerleave=e.onblur=()=>{if(hov===k)hov='';held='';kick()};e.onpointerdown=()=>{held=k;kick()};e.onpointerup=e.onpointercancel=()=>{held='';kick()}}
for(const i of['url','model'])$(i).oninput=()=>set({[i]:$(i).value});
/* Probe all: every host of the catalogue at once. A key goes only to hosts ticked here (`mll keys bind`) */
function sites(){const was=moKey(),ky=PARTS.some(p=>p.kind==='keyed'),had=S.phase==='done'||S.phase==='stopped'?BYNAME:new Map();SITES=allSites(PARTS,offers());for(const h of SITES)if(had.has(h.id))h.done=Math.min(h.lines,had.get(h.id).done);BYNAME=new Map(SITES.map(h=>[h.id,h]));SCH=null;SWARM=[];SITEGEN++;
 Object.assign(S,{auth:+ky,guard:ky?1:0,tok:false,fp:false,img:false,ain:false,aout:false,prompts:''});morph(was);
 const box=clear($('sites'));SITES.forEach((h,i)=>{const c=[el('span',{},el('b',{text:M.show(h.name,80)}),el('small'))],on=()=>{hov='h'+i;kick()},off=()=>{if(hov==='h'+i)hov='';kick()};
  h.el=h.origin?el('button',{type:'button',class:'p3-host'},c):el('div',{class:'p3-host','aria-hidden':'true'},c);if(h.origin)h.el.onclick=()=>bind([h.origin],!h.key);
  h.el.onpointerenter=h.el.onfocus=on;h.el.onpointerleave=h.el.onblur=off;h.on=on;h.off=off;box.append(h.el)})}
async function bind(origins,on){if(lock()||busyKeys||!origins.length)return;page.changed();busyKeys=true;sayKeys='';paint();
 try{for(const o of origins){const why=await page.bind(o,on);if(why){sayKeys=why;break}}await reload()}finally{busyKeys=false;paint()}}
function keyTo(i){const b=boundOf(),o=offers().map(h=>h.origin);if(!o.length||i===keyPos())return;if(i===2)return bind(o.filter(x=>!b.includes(x)),true);if(i===0){picked=b.length<o.length?b:[];return bind(b,false)}
 const back=picked.filter(x=>o.includes(x));if(!b.length&&back.length)return bind(back,true);sayKeys='Tap a host in the picture to choose it.';paint()}
/* a list read before a run began never replaces the run's hosts; read after it ended, it keeps what was finished */
async function reload(){const d=await page.loadAll();if(S.phase==='running'&&DOC)return;DOC=d;PARTS=DOC&&Array.isArray(DOC.parts)?DOC.parts:[];if(S.all)sites();paint()}

/* ---- the button. Plan and Stop take one tap; Run takes a hold: a tap, a slip or a key that repeats can't start it ---- */
let ranAt=-1e9,fireHold=()=>{};
const answer=y=>{if(!asks())return;const f=$('ask').contains(document.activeElement);S.ask=false;if(!y)page.changed();paint();if(f)$('go').focus({preventScroll:true})};$('yes').onclick=()=>answer(true);$('no').onclick=()=>answer(false);
const goNow=()=>{const a=act();if(asks()||a==='none')return;if(a==='stop'){if(now()-ranAt<600)return;page.press();return}if(needHold())ranAt=now();else if(a==='plan'&&!S.all&&!S.url.trim()){open_();return}page.press()};
{const e=$('go'),off=(early=true)=>{if(!HO.on)return;HO.on=false;if(early)HO.tip=now()+1800;kick()},
 on=()=>{if(HO.on||!needHold())return;HO.on=true;HO.tip=0;HO.t0=now();kick()},key=v=>v.key==='Enter'||v.key===' ';
 fireHold=()=>{off(false);HO.ate=true;goNow()};
 e.addEventListener('pointerdown',v=>{HO.ate=false;if(v.button)return;if(needHold()){try{e.setPointerCapture(v.pointerId)}catch(x){}on()}});
 e.addEventListener('pointermove',v=>{if(!HO.on)return;const b=e.getBoundingClientRect();if(v.clientX<b.left-12||v.clientX>b.right+12||v.clientY<b.top-12||v.clientY>b.bottom+12)off()});
 for(const n of['pointerup','pointercancel','blur'])e.addEventListener(n,()=>off());root.addEventListener('blur',()=>off());e.addEventListener('contextmenu',v=>v.preventDefault());
 e.addEventListener('keydown',v=>{if(v.key==='Escape'&&HO.on){v.stopPropagation();return off()}if(!key(v))return;if(v.repeat){v.preventDefault();return}HO.ate=false;if(needHold()){v.preventDefault();on()}});
 e.addEventListener('keyup',v=>{if(!key(v))return;if(HO.on||HO.ate){v.preventDefault();off()}HO.ate=false});
 /* a click with no pointer or key behind it comes from assistive software, which can't hold; there one press runs what the button says */
 e.onclick=v=>{if(HO.ate){HO.ate=false;return}if(needHold()&&v.detail)return;goNow()}}

/* ---- typing the endpoint: on the panel's keys or the real ones ---- */
let before=null,opener=null;for(const i of['url','model'])$(i).onfocus=()=>{fld=i;kick()};
function keysFor(kd){if(kd===keysKd)return;keysKd=kd;const box=clear($('keys'));for(const[c]of KB[kd].flat()){const end=c==='Escape'||c==='Done',b=el('button',Object.assign({type:'button'},end?{'aria-label':c==='Done'?'Done':'Cancel'}:{tabindex:'-1','aria-hidden':'true'})),up=()=>lift(c);
 b.onpointerdown=v=>{v.preventDefault();press(c);if(!end)strike(c)};b.onpointerup=b.onpointercancel=up;b.onpointerleave=()=>{up();if(hov==='k'+c)hov='';kick()};b.onpointerenter=()=>{hov='k'+c;kick()};b.onclick=()=>{if(end)strike(c)};box.append(b)}}
function open_(){if(!$('goal').hidden||S.all||lock())return;if(!Object.keys(KNOWN).length)names().then(paint);opener=document.activeElement;before={url:S.url,model:S.model};$('goal').hidden=false;const t=matchMedia('(pointer:coarse)').matches;for(const i of['url','model'])$(i).inputMode=t?'none':i==='url'?'url':'text';
 typing=true;shiftOn=false;for(const k in DOWN)if(k[0]!=='t')delete DOWN[k];askLayout();$('chk').hidden=$('miss').hidden=$('auth').hidden=true;$('keys').hidden=false;render();$('url').focus({preventScroll:true});$('url').select();$('goal').scrollIntoView({block:'nearest'});kick()}
function close_(back){if($('goal').hidden)return;$('goal').hidden=true;typing=false;$('chk').hidden=$('miss').hidden=$('auth').hidden=false;$('keys').hidden=true;if(back&&(S.url!==before.url||S.model!==before.model))set(before);if(back!==null)(opener===$('c-type')?opener:$('edit')).focus({preventScroll:true});kick()}
$('edit').onclick=$('c-type').onclick=open_;$('goal').onsubmit=e=>{e.preventDefault();close_(false)};$('goal').onkeydown=e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close_(true)}};
/* keys of the whole page, only while this view is on screen and nothing lies over it: 1-6 the tiles, y/n the question */
const mine=()=>live()&&!(M.paletteIsOpen&&M.paletteIsOpen())&&!(M.server&&M.server.isShown&&M.server.isShown())&&!(M.settings&&M.settings.hasFocus());
root.addEventListener('keydown',e=>{if(!mine())return;const plain=!e.ctrlKey&&!e.metaKey&&!e.altKey;
 if(typing&&$('goal').contains(e.target)){const c=e.code;realShift=e.shiftKey;caps=!!(e.getModifierState&&e.getModifierState('CapsLock'));if(e.key&&e.key.length===1&&plain){const lt=e.key.toLowerCase()!==e.key.toUpperCase();if(lt)LAY[c]=e.key.toLowerCase();else(e.shiftKey?SHF:LAY)[c]=e.key}press(c);if(c==='Tab'){e.preventDefault();strike('Tab')}return}
 if(!plain||e.repeat||/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName||'')||e.target.isContentEditable)return;
 if(asks()&&/^[yn]$/i.test(e.key)){e.preventDefault();e.stopPropagation();answer(e.key.toLowerCase()==='y');return}
 const i='123456'.indexOf(e.key);if(i<0||typing)return;const b=$('c-'+TILES[i]);if(b.disabled)return;press('t'+TILES[i]);e.preventDefault();e.stopPropagation();b.click()},true);
root.addEventListener('keyup',e=>{realShift=e.shiftKey;lift(e.code);for(const k in DOWN)if(k[0]==='t'||e.key==='Meta')lift(k)});root.addEventListener('blur',()=>{for(const k in DOWN)lift(k);realShift=false});
root.addEventListener('pointerdown',e=>{if(typing&&!['goal','edit','keys','c-type'].some(i=>$(i).contains(e.target)))close_(null)});

/* ---- the readout ---- */
function screen(pc,big,small,tip){const clean=x=>String(x).replace(/[\u2013\u2014]/g,'-').toUpperCase(),m=clean(big).match(/^(\S+) ?(.*)$/)||['','',''],line=clean(small),run=S.phase==='running';
 if(line.replace(/\d+/g,'')!==LED.line.replace(/\d+/g,''))LED.t0=now();Object.assign(LED,{tip,v:m[1],u:m[2],line,pc,run,live:run||S.phase==='done'||S.phase==='stopped'});ledDraw()}
/* pointing at a check says what it does, before anything is sent */
const ABOUT={guard:'Tests what it refuses. Press for more or off',prompts:'Sends your own saved prompt set',img:'Checks if it accepts an image',ain:'Checks if it accepts audio',aout:'Checks if it can reply with audio',type:'Change the URL and model',m0:'Only checks that need no key',m1:'Level 1 guardrails',a0:'Your key is never sent',a1:'Key sent only to its own host'};
const many=(n,w)=>n+' '+w+(n===1?'':'s');
const waits=()=>U9.busy==='other'?'Another run is on':U9.busy==='start'?'Starting':U9.busy==='keyless'?'Keyless check, then plan':U9.busy==='plan'?U9.step&&U9.step.of>1?`Planning, ${U9.step.n} of ${U9.step.of} ready`:'Planning, nothing is sent':U9.ticks?'Tick each warning first':U9.phase==='refused'?'Plan refused. See below':'';
const sentKey=()=>{const cs=(U9.doc&&U9.doc.targets||[]).map(x=>x.credentials),c=cs.find(x=>x&&x.sent===true)||cs[0];return c&&c.sent===true?'Plan ready, key is sent':c&&c.sent===false?'Plan ready, no key sent':'Plan ready'};
function tell(){S.all?tellAll():tellOne()}
function tellOne(){const st=stages(),ph=S.phase,on=ph==='running'||ph==='stopped',f=frac();if(ph==='running')S.cut=f;const tip=!on&&ph!=='done'&&!waits()&&!S.all?ABOUT[hov[0]==='c'?hov.slice(1):hov]||'':'',at=st[S.now??0];
 screen(ph==='done'?1:on?share(st,S.now??0,f):0,on||ph==='done'?S.sent+' sent':ph==='planned'?page.requestsText(U9.doc):K()?many(1+MODS.filter(k=>S[k]).length,'check'):'Anonymous',
  tip||waits()||{idle:'Nothing sent yet',planned:sentKey(),running:U9.stopping?'Stopping':at&&at[3]==='core'?'Basic checks':at?at[0]:'',stopped:U9.failed?'Ended with an error':'Stopped',done:'Done'}[ph],!!tip||!!waits())}
/* how much of the plan is behind: by the fewest requests it expects, a stage that may send none counts as one */
const share=(st,n,f)=>{const w=s=>Math.max(1,s[1]),t=st.reduce((a,s)=>a+w(s),0);return st.reduce((a,s,i)=>a+w(s)*(i<n?1:i===n?f:0),0)/t};
const doneAll=()=>SITES.reduce((a,h)=>a+finished(h,S.phase==='done'&&!U9.failed),0),totalAll=()=>SITES.reduce((a,h)=>a+h.lines,0);
function tellAll(){const ph=S.phase,n=totalAll(),d=doneAll(),on=ph==='running'||ph==='stopped'||ph==='done',ky=SITES.filter(h=>h.key).length,q=hov[0]==='h'?SITES[+hov.slice(1)]:null;
 screen(ph==='done'?1:on?Math.min(1,d/Math.max(1,n)):0,on?S.sent+' sent':ph==='planned'&&!asks()?page.requestsText(U9.doc):many(n,'target'),
  waits()||(q&&ph!=='running'?`${q.name}, ${many(q.lines,'target')}`:!DOC?'Reading the catalogue':!n?'Nothing to probe':{idle:many(SITES.length,'host')+(ky?`, key to ${ky}`:', no key sent'),planned:asks()?'Plan ready':sentKey(),running:U9.stopping?'Stopping':`${d} of ${n} finished`,stopped:(U9.early?'Ended early after ':U9.failed?'Error after ':'Stopped after ')+d+' of '+n,done:U9.failed?'Done, some had errors':'Done, '+many(n,'target')}[ph]),!!waits())}

/* ---- what the page says: the overlay's texts and states, and the stages under the picture ---- */
const setText=(e,t)=>{if(e.textContent!==t)e.textContent=t},press9=(b,v)=>b.setAttribute('aria-pressed',String(!!v));
function paint(){const run=lock(),ph=S.phase,e=ends();
 for(const i of['url','model'])if($(i).value!==S[i])$(i).value=S[i];
 for(const k of MODS){const b=$('c-'+k),on=!!S[k]&&K();press9(b,on);b.disabled=run||S.all||tileOff(k);setText(b.querySelector('small'),on?REQ[k]():!K()?'off (the API key is off)':k==='prompts'&&!SETS.length?'no prompt set is saved':'off')}
 {const b=$('c-type');b.disabled=run||S.all;setText(b.querySelector('small'),S.all?'one per target':e.name)}
 all('#miss button').forEach((b,i)=>{press9(b,preset(i));b.hidden=S.all;b.disabled=run;setText(b,preName(i))});
 all('#auth button').forEach((b,i)=>{press9(b,keyPos()===i);b.hidden=!S.all&&i>1;b.disabled=run||busyKeys||S.all&&!offers().length;setText(b,(S.all?['Send MODELLENS_API_KEY to no hosts','Only to chosen hosts','To all hosts']:['Off: anonymous checks only','On: a key goes only to its own host',''])[i])});$('auth').setAttribute('aria-label',S.all?'Hosts that get your API key':'API key');
 const over=ph==='done'&&!U9.failed,on9=ph==='running'||ph==='stopped'||ph==='done',count=(h,d)=>on9?d>=h.lines?`done, ${h.lines}`:`${d} of ${h.lines}`:many(h.lines,'target');
 SITES.forEach(h=>{const d=finished(h,over),w=ph==='running'&&working(h);if(h.origin){press9(h.el,h.key);h.el.disabled=run||busyKeys}h.el.classList.toggle('cur',w);setText(h.el.querySelector('small'),count(h,d)+(on9?'':h.key?', key':''))});
 {const a=asks(),b=$('go'),st=act();$('ask').hidden=!a;b.disabled=a||st==='none';const t=a?'Answer yes or no first':needHold()?'Hold for a second to run'+(U9.doc?': '+page.requestsText(U9.doc):''):U9.label||'Plan';b.setAttribute('aria-label',t);b.title=t}
 $('edit').disabled=run;$('edit').hidden=S.all;$('edit').setAttribute('aria-label',`Edit endpoint: ${M.show(e.name,120)}, ${e.url?M.show(e.url,300):'no URL'}, model ${S.model?M.show(S.model,200):'not set'}`);
 const nk=PARTS.filter(p=>p.kind==='keyed').reduce((a,p)=>a+(Number(p.count)||0),0);
 setText($('hint'),S.all?(PARTS.length?`${many(totalAll(),'target')} on ${many(SITES.length,'host')}, ${nk?nk+' with your key and the rest without':'without a key'}. Each small model is one target${LAY9&&LAY9.per>1?` (here one stands for up to ${LAY9.per})`:''}; point at it for its host.`+(PARTS.length>1?` One run covers them all, in ${PARTS.length} batches one after another`+(ph==='running'&&S.batch?` (now batch ${S.batch})`:'')+'.':'')+(offers().length?' Tap a host to send it MODELLENS_API_KEY.':'')+' Every target gets the default checks.':DOC?'There is nothing to probe in the catalogue.':'')
  :'Choose the checks on the controller. Tap the model to set the endpoint. Plan shows every request first; hold the red button to run it.');
 setText($('say'),sayKeys);
 const stagesNow=S.all?SITES.map(h=>{const d=finished(h,over);return[M.show(h.name,80),count(h,d)+(h.key?', key':''),over||on9&&d>=h.lines?'past':ph==='running'&&working(h)?'cur':'']})
  :PLAN.map((s,i)=>[s[0],span(s[1],s[2]),ph==='done'||S.now!==null&&i<S.now?'past':S.now===i&&ph==='running'?'cur':'']);
 $('planT').hidden=!stagesNow.length;setText($('planT'),S.all?'Hosts':'Stages and requests');
 {const t=$('track'),sig=JSON.stringify(stagesNow);if(t.sig!==sig){t.sig=sig;t.className=S.all?'p3-hosts':'';if(S.all&&t.gen===SITEGEN&&t.children.length===stagesNow.length)stagesNow.forEach(([,c,k],i)=>{const e=t.children[i];if(e.className!==k)e.className=k;setText(e.lastChild,c)});else{clear(t);t.gen=S.all?SITEGEN:0;stagesNow.forEach(([n,c,k],i)=>{const e=el('li',{class:k,'aria-current':k==='cur'&&!S.all?'step':null},el('span',{text:n}),el('small',{text:c}));if(S.all){e.onpointerenter=SITES[i].on;e.onpointerleave=SITES[i].off}t.append(e)})}const c=t.querySelector('.cur');if(c&&!S.all)t.scrollLeft=c.offsetLeft-t.offsetLeft-60}}
 tell();kick()}

/* ---- what newanalysis.js reports ---- */
function begin(pressed){Object.assign(S,{sent:0,base:0,batch:0,inStage:0,cut:0,now:S.all?null:0,ask:false});if(pressed)ranAt=now();runT0=now();for(const h of SITES)h.done=h.cur=h.begun=h.rows=0;SWARM=[];SCH=S.all?{end:Infinity}:null}
/* one batch after another: which hosts it holds, and what it left when it ended (`whole`: every target of it was probed) */
function batch(n){S.batch=n;S.base=S.sent;const t=(now()-runT0)/1000,at=[];SITES.forEach((h,i)=>{h.cur=h.by[n]||0;h.begun=h.rows=0;if(h.cur)at.push(i)});
 SWARM=SWARM.filter(q=>t-q.end<1.6);const each=Math.max(1,Math.floor(SWARM_MAX/Math.max(1,at.length)));let j=0;for(const i of at)for(let c=0;c<Math.min(5,each,SITES[i].cur)&&j<SWARM_MAX;c++)SWARM.push({i,c,j:j++,t0:t,end:Infinity,p:null,a:0})}
function batchEnd(whole){for(const h of SITES)if(h.cur){h.done+=whole?h.cur:finished(h)-h.done;h.cur=h.begun=h.rows=0}recall(true)}
/* the small probes of a host fly back when its targets are finished */
function recall(rest){const t=(now()-runT0)/1000;for(const q of SWARM){const h=SITES[q.i];if(q.end===Infinity&&(rest||!h||finished(h)>=h.done+h.cur))q.end=t}}
function update(u){const ready=()=>S.phase==='planned'&&(U9.action==='run'||U9.action==='skip'),had=ready(),was=S.phase,p={running:'running',planned:'planned',done:'done',stopped:'stopped',failed:S.all?'done':'stopped',early:'stopped'}[u.phase]||'idle';U9=Object.assign({},u,{failed:u.phase==='failed',early:u.phase==='early'});
 if(u.phase==='running'||u.phase==='planned'){const s=planStages(u.doc);PLAN=S.all?[]:s}else if(p==='idle')PLAN=[];
 if(p!==was){if(p==='planned'){SCH=null;S.now=null;HO.p=0}else if(p==='running')begin(was==='planned');else if(p==='idle'){S.now=null;SCH=null}
  if(was==='running'&&p!=='running'&&SCH){const t=(now()-runT0)/1000;SCH.end=t;if(p==='stopped')SCH.stop=t;recall(true)}if(p==='done')S.now=null}
 S.phase=p;if(!ready())S.ask=false;else if(!had)S.ask=S.all;      // asked once, when the plan can run: its warnings are ticked first
 if(p==='running'||u.busy)close_(null);paint();return p==='running'&&was!=='running'}
function lines(ls){if(S.phase!=='running')return;for(const ln of ls||[]){if(ln&&ln.batch){if(ln.end)batchEnd(ln.end==='whole');else batch(ln.batch);continue}const x=readLine(ln&&ln.t);if(!x)continue;
  if(x.kind==='done'){S.sent=S.base+x.sent;continue}
  if(x.kind==='row'){const h=BYNAME.get(rowHost(x.url));if(h&&h.cur)h.rows++;continue}
  if(x.kind==='request')S.sent++;
  if(S.all){if(x.kind==='stage'&&x.i===1){const at=x.host?null:SITES.filter(q=>q.cur),h=x.host?BYNAME.get(x.host):at.length===1?at[0]:null;if(h)h.begun++}}
  else if(x.kind==='request')S.inStage++;else{const i=stageAt(PLAN,x.name,S.now||0);if(i>=0){S.now=i;S.inStage=0}}}
 if(S.all)recall(false);paint()}
function mode(m){const a=m==='all';if(a===S.all)return;if(a){ONE={};for(const k of CHOICES)ONE[k]=S[k]}close_(null);S.all=a;S.phase='idle';S.now=null;SCH=null;PLAN=[];if(a)sites();else{const was=moKey();Object.assign(S,ONE||{});morph(was)}}
/* the known endpoints: a name typed as the URL, and the name of a URL. The server reads them one at a time (429), so an
   empty table is asked for again when the endpoint is edited */
async function names(){const eps=await page.endpoints();if(!eps||!eps.length)return;KNOWN={};NAMEOF={};for(const x of eps)if(x&&x.name&&x.location){KNOWN[x.name]=String(x.location);const b=String(x.location).replace(/\/+$/,'');if(!NAMEOF[b])NAMEOF[b]=x.name}}
/* shown (again): the lists it offers are read each time, the choices are kept */
async function shown(m,carry){mode(m);if(carry&&m!=='all')Object.assign(S,carry);sayKeys='';size();paint();
 const[,sets]=await Promise.all([names(),page.promptSets()]);
 SETS=sets||[];if(S.prompts&&!SETS.includes(S.prompts)&&!S.all)S.prompts='';if(S.all&&!lock())await reload();else paint()}
function size(){const n=scn.clientWidth<=760;if(n!==NW||!scn.classList.contains(n?'sm':'lg')){NW=n;scn.classList.toggle('sm',n);scn.classList.toggle('lg',!n)}rim()}
/* the edge of the picture: its outline, a hairline inside it and a stroke of light at its corners */
function rim(){const w=scn.clientWidth,h=scn.clientHeight,k=w+'x'+h,g=$('rim');if(!w||!h||g.k===k)return;g.k=k;const P=edgeOf(w,h,NW),d=(q,end)=>'M'+q.map(p=>p.map(v=>Math.round(v*10)/10).join(' ')).join('L')+(end||'');
 scn.style.clipPath='polygon('+P.map(p=>p.map(v=>Math.round(v*10)/10+'px').join(' ')).join(',')+')';clear(g);g.setAttribute('viewBox',`0 0 ${w} ${h}`);
 const a=inset(P,1.25),b=inset(P,8),n=a.length,toward=(p,q,l)=>{const L=Math.hypot(q[0]-p[0],q[1]-p[1]);return lerp(p,q,Math.min(.5,l/L))};
 g.append(M.svgEl('path',{class:'edge',d:d(a,'Z')}),M.svgEl('path',{class:'hair',d:d(b,'Z')}));
 /* the short sides are lit whole, the long ones only at their ends */
 for(let i=0;i<n;i++){const p=a[i],q=a[(i+1)%n],L=Math.hypot(q[0]-p[0],q[1]-p[1]);if(p[0]===q[0]||Math.abs(p[1]-q[1])<.6)continue;g.append(M.svgEl('path',{class:'lit',d:L<60?d([toward(p,a[(i+n-1)%n],16),p,q,toward(q,a[(i+2)%n],16)]):d([toward(p,a[(i+n-1)%n],22),p,toward(p,q,54)])+d([toward(q,p,54),q,toward(q,a[(i+2)%n],22)])}))}}
new IntersectionObserver(e=>{seen3=e[0].isIntersecting;if(seen3)kick()}).observe(cv);sysStill.addEventListener('change',kick);document.addEventListener('visibilitychange',()=>{last=0;kick()});
new MutationObserver(kick).observe(document.documentElement,{attributes:true});matchMedia('(prefers-color-scheme: dark)').addEventListener('change',kick);
if(M.skins)M.skins.onOption(id=>{if(id==='probe3d')kick()});
let resized=false;new ResizeObserver(()=>{resized=true;kick()}).observe(scn);
cv.addEventListener('webglcontextlost',()=>page.lost());
document.fonts.ready.then(()=>Promise.all(['700 40px "Space Grotesk"','400 40px "Space Grotesk"','400 20px "JetBrains Mono"','600 20px "JetBrains Mono"'].map(f=>document.fonts.load(f)))).then(()=>{texKey='';logoOk=false;paneSig='';kick()},()=>{});
return{node:wrap,update,lines,shown,fields:()=>choices(S),carry:()=>({url:S.url,model:S.model}),parts:()=>S.all&&DOC&&PARTS.length?{digest:DOC.digest,list:PARTS}:null,state:()=>S};

}

const SKIN = { id: "probe3d", label: "3D probe", title: "the same analysis as a probe you set up and send out (Endpoint and Probe all)", modes: ["endpoint", "all"],
  // 0.53.0: shown in Settings → 3D probe. Holding Run and the yes/no of Probe all are safeguards, so they are no options
  options: [
    { id: "motion", label: "Motion", help: "System follows this computer's reduced-motion setting.", choices: [["system", "System"], ["full", "Full"], ["still", "Still"]], def: "system" },
    { id: "sharpness", label: "Sharpness", help: "Standard draws fewer pixels: lighter on battery and older graphics.", choices: [["full", "Full"], ["standard", "Standard"]], def: "full" }],
  supported() {
    if (SKIN.webgl === undefined) {
      const c = document.createElement("canvas"), g = c.getContext("webgl");
      SKIN.webgl = Boolean(g);
      const x = g && g.getExtension("WEBGL_lose_context");
      if (x) x.loseContext();                  // the test context is given back at once
    }
    return SKIN.webgl;
  },
  mount(host, page) {
    if (!SKIN.view) SKIN.view = create(page);
    if (!SKIN.view) return null;
    host.append(SKIN.view.node);
    return SKIN.view;
  } };
if (M.skins) M.skins.register(SKIN);
M.probe3d = { edgeOf, inset, stageKind, stageLabel, planStages, readLine, stageAt, span, originHost, rowHost, allSites, packHosts, finished, choices };
if (typeof module !== "undefined") module.exports = M.probe3d;
})(typeof window !== "undefined" ? window : globalThis);
