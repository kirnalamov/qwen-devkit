"""Связность и зацепление (high cohesion, low coupling), группировка по ним и UML-схемы. Только стандартная библиотека."""
import ast
import html
import json
from collections import defaultdict

E = html.escape


def clusters(count, links):
    """Группы с максимальной модульностью (первый шаг Louvain): внутри группы связей много, между группами мало."""
    near = [defaultdict(float) for _ in range(count)]
    for a, b, w in links:
        if a != b:
            near[a][b] += w
            near[b][a] += w
    degree = [sum(n.values()) for n in near]
    total = sum(degree) or 1
    group, size = list(range(count)), degree[:]
    for _ in range(30):
        moved = False
        for i in range(count):
            own = group[i]
            size[own] -= degree[i]
            weight = defaultdict(float)
            for j, w in near[i].items():
                weight[group[j]] += w
            best = max(sorted(set(weight) | {own}), key=lambda g: (weight[g] - degree[i] * size[g] / total, g == own))
            size[best] += degree[i]
            moved |= best != own
            group[i] = best
        if not moved:
            break
    order = {g: n for n, g in enumerate(dict.fromkeys(group))}
    return [order[g] for g in group]


def lcom(node):
    """LCOM4: на сколько не связанных между собой частей распадается класс (1 = цельный). Возвращает списки методов."""
    methods = {m.name: m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
               and not (m.name.startswith("__") and m.name.endswith("__"))}
    uses = {}
    for name, m in methods.items():
        uses[name] = {n.attr for n in ast.walk(m) if isinstance(n, ast.Attribute)
                      and isinstance(n.value, ast.Name) and n.value.id == "self"}
    parts = []
    for name in methods:
        keys = {name} | uses[name]
        joined = [p for p in parts if p[1] & keys]
        for p in joined:
            parts.remove(p)
        parts.append((sum((p[0] for p in joined), [name]), keys.union(*[p[1] for p in joined])))
    return [p[0] for p in parts]


def metrics(files, links):
    """files: пути; links: (откуда, куда). По папкам: связность и зацепление."""
    folder = lambda f: f.rsplit("/", 1)[0] if "/" in f else "(корень)"
    inside, cross = defaultdict(int), defaultdict(int)
    out_deps, in_deps = defaultdict(set), defaultdict(set)
    for a, b in set(links):
        fa, fb = folder(a), folder(b)
        if fa == fb:
            inside[fa] += 1
        else:
            cross[fa] += 1
            cross[fb] += 1
            out_deps[fa].add(fb)
            in_deps[fb].add(fa)
    rows = []
    for f in sorted({folder(x) for x in files}):
        total = inside[f] + cross[f]
        rows.append({"folder": f, "files": sum(folder(x) == f for x in files),
                     "cohesion": round(inside[f] / total, 2) if total else 1.0,
                     "out": len(out_deps[f]), "in": len(in_deps[f]),
                     "cycles": sorted(out_deps[f] & in_deps[f])})
    return rows


def bad(row):
    return row["files"] > 1 and row["cohesion"] < 0.3 and row["out"] + row["in"] >= 3


def layers(names, edges):
    """Слой каждого элемента: кто использует, тот левее. Циклы разрываются, порядок в слое уменьшает пересечения."""
    edges = [e for e in edges if not e[2].startswith("сигнал")]     # сигнал идёт «назад» и расстановку не задаёт
    out = defaultdict(list)
    for a, b, _ in edges:
        out[a].append(b)
    state, forward, order = {}, defaultdict(list), []

    def visit(n):
        state[n] = 1
        for m in out[n]:
            if state.get(m) != 1:          # ребро назад замыкает цикл: в расчёте слоёв его нет
                forward[n].append(m)
                if m not in state:
                    visit(m)
        state[n] = 2
        order.append(n)

    for n in sorted(names, key=lambda n: sum(b == n for _, b, _ in edges)):
        if n not in state:
            visit(n)
    level = {n: 0 for n in names}
    for n in reversed(order):
        for m in forward[n]:
            level[m] = max(level[m], level[n] + 1)
    columns = [[n for n in names if level[n] == i] for i in range(max(level.values(), default=0) + 1)]
    near = defaultdict(set)
    for a, b, _ in edges:
        near[a].add(b)
        near[b].add(a)
    for _ in range(4):
        place = {n: i for column in columns for i, n in enumerate(column)}
        for column in columns:
            column.sort(key=lambda n: sum(place[m] for m in near[n]) / len(near[n]) if near[n] else place[n])
    return columns


def uml(title, classes, edges, rows=()):
    """classes: [{name, file, attrs, methods, focus}], edges: [(a, b, вид)]. Интерактивная страница без внешних библиотек."""
    columns = layers([c["name"] for c in classes], edges)
    signals, drawn = defaultdict(list), []
    for a, b, kind in edges:           # все сигналы одной пары рисуются одной стрелкой
        if kind.startswith("сигнал "):
            signals[(a, b)].append(kind[7:])
        else:
            drawn.append((a, b, kind))
    drawn += [(a, b, "сигнал " + ", ".join(names)) for (a, b), names in signals.items()]
    data = json.dumps({"boxes": classes, "edges": drawn, "columns": columns}, ensure_ascii=False).replace("<", "\\u003c")
    table = ""
    if rows:
        table = ('<h3>Как читать</h3><table><tr><th>Что</th><th>Вид</th><th>Где</th><th>Роль</th><th>Зачем здесь</th></tr>%s</table>'
                 '<h3>Связи словами</h3><ul>%s</ul>') % (
            "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % E(str(c)) for c in r) for r in rows),
            "".join("<li>%s %s %s</li>" % (E(a), E(k), E(b)) for a, b, k in edges) or "<li>прямых связей нет</li>")
    return PAGE.replace("__SHORT__", E(title[:60])).replace("__TITLE__", E(title)).replace("__TABLE__", table).replace("__DATA__", data)


PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>__SHORT__</title><style>
body{margin:16px;font:13px Segoe UI,sans-serif;background:#fff;color:#111}
#view{border:1px solid #ccc;height:70vh;overflow:hidden;cursor:grab;background:#fcfcfc}
svg{width:100%;height:100%;user-select:none}rect.body{fill:#fff;stroke:#666}g.focus rect.body{fill:#fff4d6;stroke:#a86008;stroke-width:2}
line{stroke:#999}path.e{stroke:#666;fill:none;stroke-width:1.2}text{font:12px Consolas,monospace}text.n{font-weight:700;font-size:13px}
text.f{fill:#777;font-size:10px}text.l{fill:#245a8d;font-size:10px}.dim{opacity:.12}g.box{cursor:pointer}
button{font:inherit;padding:3px 10px;margin:0 4px 8px 0}
table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 10px;text-align:left;vertical-align:top}th{background:#f0f0f0}
</style></head><body><h3>__TITLE__</h3>
<p>Щелчок: показать только связи элемента. Двойной щелчок: раскрыть поля и методы. Тащить: двигать блок или всю схему. Колесо: масштаб.<br>
Треугольник: наследует. Ромб: содержит. Пунктир: использует. Синяя подпись: сигнал. Жёлтым: то, что меняется.</p>
<button id="all">Раскрыть всё</button><button id="none">Только названия</button><button id="fit">Вся схема</button>
<div id="view"><svg id="s"><defs>
<marker id="arr" markerWidth="10" markerHeight="10" refX="8" refY="4" orient="auto"><path d="M0 0L8 4L0 8" fill="none" stroke="#666"/></marker>
<marker id="tri" markerWidth="12" markerHeight="12" refX="10" refY="5" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#fff" stroke="#666"/></marker>
<marker id="dia" markerWidth="14" markerHeight="10" refX="0" refY="4" orient="auto"><path d="M0 4L6 0L12 4L6 8Z" fill="#444"/></marker>
</defs><g id="root"></g></svg></div>__TABLE__
<script>
const D = __DATA__, NS = 'http://www.w3.org/2000/svg';
const svg = document.getElementById('s'), root = document.getElementById('root'), view = {x: 10, y: 10, k: 1};
const boxes = new Map(D.boxes.map(b => [b.name, Object.assign({open: D.boxes.length <= 8, x: 0, y: 0, w: 260}, b)]));
let sel = null, drag = null;
const el = (tag, attrs, parent, text) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text !== undefined) e.textContent = text; parent.appendChild(e); return e; };
const lines = b => b.open ? [...b.attrs.slice(0, 14), null, ...b.methods.slice(0, 24)] : [];
const height = b => 40 + 17 * lines(b).length;
function place() { D.columns.forEach((col, i) => { let y = 0; for (const n of col) { const b = boxes.get(n); b.x = i * 370; b.y = y; y += height(b) + 36; } }); }
function draw() {
  root.textContent = '';
  root.setAttribute('transform', `translate(${view.x},${view.y}) scale(${view.k})`);
  const lit = sel && new Set([sel]);
  if (sel) D.edges.forEach(([a, b]) => { if (a === sel) lit.add(b); if (b === sel) lit.add(a); });
  D.edges.forEach(([a, b, kind], i) => {
    const p = boxes.get(a), q = boxes.get(b), right = p.x + p.w <= q.x, left = q.x + q.w <= p.x;
    const x1 = right || !left ? p.x + p.w : p.x, x2 = right ? q.x : q.x + q.w, y1 = p.y + 14 + (i % 3) * 5, y2 = q.y + 14 + (i % 3) * 5;
    const bend = right || left ? (x2 - x1) / 2 : 60;
    const attrs = {class: 'e' + (sel && a !== sel && b !== sel ? ' dim' : ''),
                   d: `M${x1} ${y1} C${x1 + bend} ${y1} ${right || left ? x2 - bend : x2 + bend} ${y2} ${x2} ${y2}`};
    if (kind === 'наследует') attrs['marker-end'] = 'url(#tri)';
    else if (kind === 'содержит') attrs['marker-start'] = 'url(#dia)';
    else { attrs['marker-end'] = 'url(#arr)'; if (!kind.startsWith('сигнал')) attrs['stroke-dasharray'] = '5 4'; }
    el('title', {}, el('path', attrs, root), `${a} ${kind} ${b}`);
    if (kind.startsWith('сигнал') && (!sel || a === sel || b === sel))
      el('text', {class: 'l', x: (x1 + x2) / 2 - 30, y: (y1 + y2) / 2 - 4}, root, kind.slice(7));
  });
  for (const b of boxes.values()) {
    const g = el('g', {class: 'box' + (b.focus ? ' focus' : '') + (lit && !lit.has(b.name) ? ' dim' : '')}, root);
    el('rect', {class: 'body', x: b.x, y: b.y, width: b.w, height: height(b)}, g);
    el('text', {class: 'n', x: b.x + 8, y: b.y + 17}, g, b.name);
    el('text', {class: 'f', x: b.x + 8, y: b.y + 32}, g, b.file.slice(-42));
    let y = b.y + 52;
    for (const line of lines(b)) {
      if (line === null) el('line', {x1: b.x, x2: b.x + b.w, y1: y - 11, y2: y - 11}, g);
      else el('text', {x: b.x + 8, y}, g, line.slice(0, 36));
      y += 17;
    }
    g.onmousedown = e => { e.stopPropagation(); drag = {box: b, x: e.clientX, y: e.clientY, moved: false}; };
    g.ondblclick = () => { b.open = !b.open; place(); draw(); };
  }
}
function fit() {
  const all = [...boxes.values()], w = Math.max(...all.map(b => b.x + b.w)), h = Math.max(...all.map(b => b.y + height(b)));
  view.k = Math.min(1, (svg.clientWidth - 40) / w, (svg.clientHeight - 40) / h); view.x = view.y = 20; draw();
}
svg.onmousedown = e => drag = {x: e.clientX, y: e.clientY, moved: false};
onmousemove = e => {
  if (!drag) return;
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
  if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
  drag.moved = true; drag.x = e.clientX; drag.y = e.clientY;
  if (drag.box) { drag.box.x += dx / view.k; drag.box.y += dy / view.k; } else { view.x += dx; view.y += dy; }
  draw();
};
onmouseup = () => {           // перерисовка только если что-то выбрали: иначе двойной щелчок потерялся бы
  if (drag && !drag.moved) { const next = drag.box ? drag.box.name : null; if (next !== sel) { sel = next; setTimeout(draw, 220); } }
  drag = null;
};
svg.addEventListener('wheel', e => { e.preventDefault(); const r = svg.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
  const k = Math.min(3, Math.max(.15, view.k * Math.exp(-e.deltaY * .0015))), f = k / view.k;
  view.x = x - (x - view.x) * f; view.y = y - (y - view.y) * f; view.k = k; draw(); }, {passive: false});
document.getElementById('all').onclick = () => { boxes.forEach(b => b.open = true); place(); fit(); };
document.getElementById('none').onclick = () => { boxes.forEach(b => b.open = false); place(); fit(); };
document.getElementById('fit').onclick = () => { sel = null; place(); fit(); };
place(); fit();
</script></body></html>
"""
