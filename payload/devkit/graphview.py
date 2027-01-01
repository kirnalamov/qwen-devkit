"""Офлайн-просмотр графа graphify: один HTML без внешних библиотек и без сети."""
import json
from collections import Counter
from pathlib import Path

import arch


def collect(graph):
    """Два уровня: файлы (обзор) и символы (подробности). Группа = папка файла."""
    nodes, symbols, files, index = graph.get("nodes", []), [], {}, {}
    for n in nodes:
        src = (n.get("source_file") or "").replace("\\", "/")
        if not src:
            continue
        folder = src.rsplit("/", 1)[0] if "/" in src else "(корень)"
        if src not in files:
            files[src] = {"name": src.rsplit("/", 1)[-1], "full": src, "group": folder, "size": 0,
                          "community": Counter()}
        files[src]["size"] += 1
        if n.get("community_name") and not str(n["community_name"]).startswith("Community "):
            files[src]["community"][n["community_name"]] += 1
        index[n["id"]] = len(symbols)
        symbols.append({"name": n.get("label") or n["id"], "full": "%s:%s" % (src, n.get("source_location", "")),
                        "group": folder, "size": 1, "file": src})
    order = {src: i for i, src in enumerate(files)}
    links, file_links = [], Counter()
    for e in graph.get("links", graph.get("edges", [])):
        a, b = index.get(e.get("source")), index.get(e.get("target"))
        if a is None or b is None or a == b:
            continue
        links.append([a, b, 1, e.get("relation", "")])
        fa, fb = order[symbols[a]["file"]], order[symbols[b]["file"]]
        if fa != fb:
            file_links[(fa, fb)] += 1
    for f in files.values():
        common = f.pop("community").most_common(1)
        f["topic"] = common[0][0] if common else ""
    listed = list(files.values())
    ties = [[a, b, w, ""] for (a, b), w in file_links.items()]
    found = arch.clusters(len(listed), [(a, b, w) for a, b, w, _ in ties])
    modules = []
    for f, g in zip(listed, found):
        members = [x["full"] for x, other in zip(listed, found) if other == g]
        modules.append(dict(f, group="модуль %d: %s" % (g + 1, Counter(
            m.rsplit("/", 1)[0] if "/" in m else "(корень)" for m in members).most_common(1)[0][0])))
    return {"modules": {"nodes": modules, "links": ties},
            "files": {"nodes": listed, "links": ties},
            "symbols": {"nodes": symbols, "links": links}}


def build(graph_json, target, title, subtitle):
    data = collect(json.loads(Path(graph_json).read_text(encoding="utf-8")))
    data.update(title=title, subtitle=subtitle)
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    Path(target).write_text(PAGE.replace("/*DATA*/null", blob), encoding="utf-8")
    return len(data["files"]["nodes"]), len(data["symbols"]["nodes"])


PAGE = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>Граф проекта</title>
<style>
html,body{margin:0;height:100%;overflow:hidden;background:#0e1320;color:#e6e9f2;font:14px system-ui,Segoe UI,sans-serif}
canvas{display:block;cursor:grab}
.box{position:fixed;background:#171e30e6;border:1px solid #2b3550;border-radius:10px;padding:10px 12px}
#top{left:12px;top:12px;width:290px}
#top h1{font-size:16px;margin:0 0 2px}#sub{color:#9aa6c3;font-size:12px}
input,button{font:inherit;background:#0e1320;color:inherit;border:1px solid #38446a;border-radius:6px;padding:5px 9px}
input{width:100%;box-sizing:border-box;margin:8px 0}
button{cursor:pointer}button.on{background:#3b56c4;border-color:#6d87ee}
#info{right:12px;top:12px;width:300px;max-height:80vh;overflow:auto;display:none;font-size:13px}
#info b{font-size:14px}#info small{color:#9aa6c3;display:block;margin-bottom:6px}
#info div{cursor:pointer;padding:2px 0;word-break:break-all}#info div:hover{color:#8fb0ff}
</style></head><body>
<canvas id="c"></canvas>
<div class="box" id="top"><h1 id="title"></h1><div id="sub"></div>
<input id="q" placeholder="Поиск по имени или пути, Enter">
<button id="bf" class="on">Папки</button> <button id="bm">По связности</button> <button id="bs">Функции и классы</button> <button id="bz">Всё сразу</button></div>
<div class="box" id="info"></div>
<script>
const DATA = /*DATA*/null;
const cv = document.getElementById('c'), g = cv.getContext('2d'), info = document.getElementById('info');
const COLORS = ['#6ea8fe','#63d6a5','#f7b955','#f4809a','#b592ff','#56cfe1','#ff9f6b','#a3d65c','#e58ce8','#d9c86a'];
let nodes, links, groups, near, W, H, view = {x:0,y:0,k:1}, sel = null, hover = null, heat = 0;
document.getElementById('title').textContent = DATA.title;
document.getElementById('sub').textContent = DATA.subtitle;

function load(level) {
  const d = DATA[level];
  const names = [...new Set(d.nodes.map(n => n.group))].sort();
  const count = {}; d.nodes.forEach(n => count[n.group] = (count[n.group] || 0) + 1);
  // группы раскладываем по спирали: крупные в центре
  const sorted = [...names].sort((a, b) => count[b] - count[a]);
  let area = 0;
  groups = new Map(sorted.map((name, i) => {
    const r = 28 + 17 * Math.sqrt(count[name]);
    area += r * r * 5;
    const dist = i ? Math.sqrt(area) : 0, a = i * 2.39996;
    return [name, {name, r, x: dist * Math.cos(a), y: dist * Math.sin(a), color: COLORS[names.indexOf(name) % COLORS.length]}];
  }));
  const seen = {};
  nodes = d.nodes.map(n => {
    const gr = groups.get(n.group), i = seen[n.group] = (seen[n.group] || 0) + 1, a = i * 2.39996;
    return Object.assign({}, n, {gr, x: gr.x + 14 * Math.sqrt(i) * Math.cos(a), y: gr.y + 14 * Math.sqrt(i) * Math.sin(a),
                                 vx: 0, vy: 0, r: 4 + Math.min(12, Math.sqrt(n.size) * 1.6)});
  });
  links = d.links.map(l => ({a: nodes[l[0]], b: nodes[l[1]], w: l[2], rel: l[3]}));
  near = new Map(nodes.map(n => [n, new Set()]));
  links.forEach(l => { near.get(l.a).add(l.b); near.get(l.b).add(l.a); });
  sel = hover = null; info.style.display = 'none'; heat = 220; fit();
}

function step() {
  const cell = 60, grid = new Map();
  for (const n of nodes) {
    const k = Math.floor(n.x / cell) + ':' + Math.floor(n.y / cell);
    if (!grid.has(k)) grid.set(k, []);
    grid.get(k).push(n);
  }
  for (const n of nodes) {
    const cx = Math.floor(n.x / cell), cy = Math.floor(n.y / cell);
    for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++)
      for (const m of grid.get((cx + i) + ':' + (cy + j)) || []) {
        if (m === n) continue;
        const dx = n.x - m.x || .1, dy = n.y - m.y || .1, d2 = dx * dx + dy * dy;
        if (d2 < 3600) { n.vx += dx * 60 / (d2 + 20); n.vy += dy * 60 / (d2 + 20); }
      }
    n.vx += (n.gr.x - n.x) * .012; n.vy += (n.gr.y - n.y) * .012;
  }
  for (const l of links) if (l.a.gr === l.b.gr) {
    const dx = l.b.x - l.a.x, dy = l.b.y - l.a.y;
    l.a.vx += dx * .002; l.a.vy += dy * .002; l.b.vx -= dx * .002; l.b.vy -= dy * .002;
  }
  for (const n of nodes) { n.x += n.vx *= .7; n.y += n.vy *= .7; }
}

function fit() {
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  groups.forEach(q => { x0 = Math.min(x0, q.x - q.r); y0 = Math.min(y0, q.y - q.r); x1 = Math.max(x1, q.x + q.r); y1 = Math.max(y1, q.y + q.r); });
  if (x0 > x1) return;
  view.k = Math.min(2, .9 * Math.min(W / (x1 - x0), H / (y1 - y0)));
  view.x = W / 2 - view.k * (x0 + x1) / 2; view.y = H / 2 - view.k * (y0 + y1) / 2;
}

function draw() {
  const dpr = devicePixelRatio || 1;
  g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  g.translate(view.x, view.y); g.scale(view.k, view.k);
  const focus = sel || hover, lit = n => !focus || n === focus || near.get(focus).has(n);
  groups.forEach(q => {
    g.beginPath(); g.arc(q.x, q.y, q.r, 0, 7);
    g.fillStyle = q.color + '14'; g.fill(); g.strokeStyle = q.color + '55'; g.lineWidth = 1 / view.k; g.stroke();
  });
  for (const l of links) {
    const on = focus && (l.a === focus || l.b === focus);
    g.strokeStyle = on ? '#ffffffcc' : focus ? '#8290b80d' : '#8290b833';
    g.lineWidth = (on ? 1.8 : .7 + Math.min(2, l.w / 4)) / view.k;
    const mx = (l.a.x + l.b.x) / 2 - (l.b.y - l.a.y) * .12, my = (l.a.y + l.b.y) / 2 + (l.b.x - l.a.x) * .12;
    g.beginPath(); g.moveTo(l.a.x, l.a.y); g.quadraticCurveTo(mx, my, l.b.x, l.b.y); g.stroke();
  }
  for (const n of nodes) {
    g.globalAlpha = lit(n) ? 1 : .15;
    g.beginPath(); g.arc(n.x, n.y, n.r, 0, 7); g.fillStyle = n.gr.color; g.fill();
    if (n === sel) { g.lineWidth = 2.5 / view.k; g.strokeStyle = '#fff'; g.stroke(); }
    if ((focus && lit(n)) || view.k * n.r > 11) {
      g.font = 12 / view.k + 'px system-ui'; g.textAlign = 'center'; g.fillStyle = '#e6e9f2';
      g.fillText(n.name, n.x, n.y + n.r + 13 / view.k);
    }
  }
  g.globalAlpha = 1; g.textAlign = 'center'; g.font = '600 ' + 13 / view.k + 'px system-ui';
  groups.forEach(q => { g.fillStyle = q.color; g.fillText(q.name, q.x, q.y - q.r - 6 / view.k); });
}

function show(n) {
  sel = n; info.style.display = n ? 'block' : 'none';
  if (!n) return;
  info.textContent = '';
  const add = (tag, text, parent = info) => { const e = document.createElement(tag); e.textContent = text; parent.appendChild(e); return e; };
  add('b', n.name); add('small', n.full + (n.topic ? ' · ' + n.topic : ''));
  for (const [head, pick] of [['Использует', l => l.a === n && l.b], ['Его используют', l => l.b === n && l.a]]) {
    const list = links.map(pick).filter(Boolean);
    add('small', head + ': ' + list.length);
    list.forEach(m => add('div', m.name + '  (' + m.group + ')').onclick = () => { show(m); center(m); });
  }
}
function center(n) { view.k = Math.max(view.k, 1.4); view.x = W / 2 - view.k * n.x; view.y = H / 2 - view.k * n.y; }
function at(e) {
  const x = (e.clientX - view.x) / view.k, y = (e.clientY - view.y) / view.k;
  return nodes.find(n => Math.hypot(n.x - x, n.y - y) < n.r + 3 / view.k) || null;
}
let drag = null;
cv.onmousedown = e => drag = {x: e.clientX, y: e.clientY, moved: false};
onmouseup = e => { if (drag && !drag.moved && e.target === cv) show(at(e)); drag = null; };
onmousemove = e => {
  if (!drag) { hover = e.target === cv ? at(e) : null; return; }
  view.x += e.clientX - drag.x; view.y += e.clientY - drag.y;
  if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 2) drag.moved = true;
  drag.x = e.clientX; drag.y = e.clientY;
};
cv.onwheel = e => {
  e.preventDefault();
  const k = Math.min(8, Math.max(.05, view.k * Math.exp(-e.deltaY * .0015))), f = k / view.k;
  view.x = e.clientX - (e.clientX - view.x) * f; view.y = e.clientY - (e.clientY - view.y) * f; view.k = k;
};
document.getElementById('q').onkeydown = e => {
  if (e.key !== 'Enter') return;
  const q = e.target.value.toLowerCase(), hit = q && nodes.find(n => (n.name + ' ' + n.full).toLowerCase().includes(q));
  if (hit) { show(hit); center(hit); }
};
for (const [id, level] of [['bf', 'files'], ['bm', 'modules'], ['bs', 'symbols']])
  document.getElementById(id).onclick = () => {
    for (const other of ['bf', 'bm', 'bs']) document.getElementById(other).className = other === id ? 'on' : '';
    load(level);
  };
document.getElementById('bz').onclick = () => { show(null); fit(); };
function size() {
  const dpr = devicePixelRatio || 1; W = innerWidth; H = innerHeight;
  cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + 'px'; cv.style.height = H + 'px';
}
onresize = () => { size(); fit(); };
size(); load('files');
(function frame() { if (heat > 0) { step(); heat--; } draw(); requestAnimationFrame(frame); })();
</script></body></html>
"""
