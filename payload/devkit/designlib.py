"""Макеты из элементов, у которых есть прямой аналог в Qt: одна спецификация даёт и картинку, и код.

Узел: {"type": ..., "text": ..., "name": ..., "children": [...], "items": [...], "columns": [...], "primary": true, "grow": true}
"""
import html
import json
import keyword
import re

E = html.escape
BOXES = ("column", "row", "group", "card", "tabs", "sidebar", "form", "toolbar")
LEAVES = ("title", "label", "hint", "input", "textarea", "combo", "check", "toggle", "radio", "button", "table", "list",
          "progress", "slider", "plot", "stat", "badge", "empty", "spacer", "separator", "statusbar")
THEMES = {      # нейтральные серые, как в инженерных программах; цвет только у главного действия и данных
    "light": {"bg": "#ececec", "surface": "#fbfbfb", "field": "#ffffff", "text": "#1b1b1b", "muted": "#555555",
              "border": "#c4c4c4", "accent": "#245a8d", "accent2": "#245a8d", "accent_text": "#ffffff",
              "radius": 2, "gap": 6, "font_size": 12},
    "dark": {"bg": "#2b2b2b", "surface": "#323232", "field": "#252525", "text": "#dddddd", "muted": "#a8a8a8",
             "border": "#474747", "accent": "#3a6f9f", "accent2": "#3a6f9f", "accent_text": "#ffffff",
             "radius": 2, "gap": 6, "font_size": 12},
}
TOKENS = THEMES["light"]
TONES = {"ok": "#12875a", "warn": "#a86008", "error": "#c4304a"}
SAMPLE = (12, 19, 15, 27, 24, 33, 30, 42, 39, 51)


def validate(spec):
    """Приводит спецификацию в порядок; ValueError с понятным текстом, если она негодная."""
    if not isinstance(spec, dict) or not isinstance(spec.get("variants"), list) or not 1 <= len(spec["variants"]) <= 5:
        raise ValueError('нужно {"variants": [...]} от 1 до 5 вариантов')
    theme = spec.get("theme") or "light"
    if theme not in THEMES:
        raise ValueError("theme: light или dark")
    tokens = dict(THEMES[theme], **(spec.get("tokens") or {}))
    for key, value in tokens.items():
        if key not in TOKENS:
            raise ValueError("неизвестный токен %r, есть: %s" % (key, ", ".join(TOKENS)))
        if isinstance(TOKENS[key], int):
            tokens[key] = max(0, min(40, int(value)))
        elif not re.match(r"^#[0-9a-fA-F]{6}$", str(value)):
            raise ValueError("%s: цвет вида #rrggbb" % key)
    count = [0]

    def walk(node, depth):
        count[0] += 1
        if count[0] > 600 or depth > 12:
            raise ValueError("слишком большой макет")
        if not isinstance(node, dict) or node.get("type") not in BOXES + LEAVES:
            raise ValueError("узел должен иметь type из: %s" % ", ".join(BOXES + LEAVES))
        for child in node.get("children", []):
            walk(child, depth + 1)

    for v in spec["variants"]:
        if not isinstance(v, dict) or not v.get("name") or not v.get("idea") or "root" not in v:
            raise ValueError("у варианта обязательны name, idea (чем отличается и кому удобен) и root")
        walk(v["root"], 0)
    return {"title": str(spec.get("title") or "Макет"), "tokens": tokens, "variants": spec["variants"]}


def luminance(color):
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def nodes(node):
    yield node
    for child in node.get("children", []):
        yield from nodes(child)


def review(spec):
    """Механические замечания; остальное агент проверяет по навыку ui-design."""
    t, out = spec["tokens"], []
    for fg, bg in (("text", "surface"), ("text", "bg"), ("muted", "surface"), ("accent_text", "accent"), ("accent_text", "accent2")):
        ratio = contrast(t[fg], t[bg])
        if ratio < 4.5:
            out.append("контраст %s на %s всего %.1f:1, нужно от 4.5:1" % (fg, bg, ratio))
    if t["font_size"] < 12:
        out.append("шрифт меньше 12 px")
    for v in spec["variants"]:
        items, name = list(nodes(v["root"])), v["name"]
        primary = sum(1 for n in items if n.get("primary"))
        if primary > 1:
            out.append("%s: главных кнопок %d, должна быть одна" % (name, primary))
        if any(n["type"] == "button" and not str(n.get("text", "")).strip() for n in items):
            out.append("%s: кнопка без подписи" % name)
        if any(n["type"] in ("input", "textarea", "combo", "slider") and not n.get("text") for n in items):
            out.append("%s: поле без подписи (text)" % name)
        if sum(1 for n in items if n["type"] == "button") > 8:
            out.append("%s: больше 8 кнопок на экране, убрать редкие в меню или группу" % name)
    if len(spec["variants"]) > 1:
        shapes = {json.dumps([n["type"] for n in nodes(v["root"])]) for v in spec["variants"]}
        if len(shapes) < len(spec["variants"]):
            out.append("варианты совпадают по структуре: меняй расположение и порядок действий, а не только цвета")
    return out


def rows_of(node, columns):
    rows = node.get("rows") or [["—"] * columns for _ in range(4)]
    return [[str(c) for c in list(r)[:columns]] + [""] * (columns - len(r)) for r in rows[:30]]


def chart_svg(t):
    top = 60
    pts = " ".join("%.0f,%.0f" % (i * 600 / (len(SAMPLE) - 1), 200 - v * 200 / top) for i, v in enumerate(SAMPLE))
    grid = "".join('<line x1="0" x2="600" y1="{y}" y2="{y}" stroke="{c}" vector-effect="non-scaling-stroke"/>'.format(
        y=y, c=t["border"]) for y in (0, 50, 100, 150, 200))
    return ('<div class=chart><div class=ticks>%s</div><svg viewBox="0 0 600 200" preserveAspectRatio="none">%s'
            '<polyline points="%s" fill="none" stroke="%s" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg></div>'
            % ("".join("<span>%d</span>" % v for v in (60, 45, 30, 15, 0)), grid, pts, t["accent"]))


def to_html(node, t):
    kind, text = node["type"], E(str(node.get("text", "")))
    grow = " grow" if node.get("grow") else ""
    kids = "".join(to_html(c, t) for c in node.get("children", []))
    items = [E(str(i)) for i in node.get("items", [])]
    label = "<span class=cap>%s</span>" % text if text else ""
    if kind in ("column", "row"):
        return '<div class="%s%s">%s</div>' % (kind, grow, kids)
    if kind in ("group", "card"):
        return '<div class="card column%s">%s%s</div>' % (grow, "<h4>%s</h4>" % text if text else "", kids)
    if kind == "sidebar":
        menu = "".join('<span class="%s">%s</span>' % ("on" if i == 0 else "", h) for i, h in enumerate(items))
        return '<div class="side column"><h4>%s</h4>%s<div class=grow></div>%s</div>' % (text, menu, kids)
    if kind == "form":
        return '<div class="form%s">%s</div>' % (grow, kids)
    if kind == "toolbar":
        return '<div class=toolbar>%s</div>' % kids
    if kind == "statusbar":
        return '<div class=status><span>%s</span><span>%s</span></div>' % (text, E(str(node.get("value", ""))))
    if kind == "tabs":
        heads = "".join('<b class="%s">%s</b>' % ("on" if i == 0 else "", h) for i, h in enumerate(items))
        return '<div class="column%s"><div class=tabs>%s</div>%s</div>' % (grow, heads, kids)
    simple = {"title": "<h3>%s</h3>", "label": "<div>%s</div>", "hint": "<div class=hint>%s</div>"}
    if kind in simple:
        return simple[kind] % text
    if kind == "button":
        return '<button class="%s">%s</button>' % ("primary" if node.get("primary") else "", text)
    if kind in ("check", "toggle"):
        return '<label class=switch><input type="checkbox"> %s</label>' % text
    if kind == "radio":
        return '<label><input type="radio"> %s</label>' % text
    if kind == "input":
        return '<label class=field>%s<input placeholder="%s"></label>' % (label, E(str(node.get("placeholder", ""))))
    if kind == "textarea":
        return '<label class="field%s">%s<textarea></textarea></label>' % (grow, label)
    if kind == "combo":
        return "<label class=field>%s<select>%s</select></label>" % (label, "".join("<option>%s" % i for i in items))
    if kind == "slider":
        return '<label class=field>%s<input type="range"></label>' % label
    if kind == "progress":
        return '<progress value="40" max="100"></progress>'
    if kind == "stat":
        return '<div class="card stat%s"><span class=cap>%s</span><strong>%s</strong><span class=hint>%s</span></div>' % (
            grow, text, E(str(node.get("value", "—"))), E(str(node.get("hint", ""))))
    if kind == "badge":
        color = TONES.get(node.get("tone"), TONES["ok"])
        return '<span class=badge style="background:%s">%s</span>' % (color, text)
    if kind == "empty":
        return '<div class="empty%s"><b>%s</b><span class=hint>%s</span></div>' % (grow, text, E(str(node.get("hint", ""))))
    if kind == "table":
        cols = [str(c) for c in node.get("columns", [])] or ["Колонка"]
        body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % E(c) for c in r) for r in rows_of(node, len(cols)))
        return '<div class="card flush%s"><table><tr>%s</tr>%s</table></div>' % (grow, "".join("<th>%s</th>" % E(c) for c in cols), body)
    if kind == "list":
        return '<div class="card column%s">%s</div>' % (grow, "".join("<div>%s</div>" % i for i in items))
    if kind == "plot":
        return '<div class="card plot column%s"><h4>%s</h4>%s</div>' % (grow, text or "График", chart_svg(t))
    return "<hr>" if kind == "separator" else '<div class="grow"></div>'


def gallery(spec):
    t = spec["tokens"]
    css = """body{margin:0;padding:28px;background:#1e1e1e;color:#fff;font:%(font_size)dpx/1.35 "Segoe UI",system-ui,sans-serif}
section{margin-bottom:36px}section>p{color:#bbb;max-width:760px}*{box-sizing:border-box}
.window{background:%(bg)s;color:%(text)s;border:1px solid %(border)s;padding:6px;width:1040px;max-width:100%%;min-height:600px;display:flex;flex-direction:column}
.window>div{flex:1}.column{display:flex;flex-direction:column;gap:%(gap)dpx;min-width:0}.row{display:flex;gap:%(gap)dpx}
.grow{flex:1;min-height:0}h3{margin:2px 0;font-size:1.15em}h4{margin:0;font-size:1em}
.card{background:%(surface)s;border:1px solid %(border)s;border-radius:%(radius)dpx;padding:8px}.flush{padding:0}
.side{width:170px;flex:none;background:%(surface)s;border:1px solid %(border)s;padding:6px}.side span{padding:3px 6px}.side span.on{background:%(accent)s;color:%(accent_text)s}
.hint,.cap{color:%(muted)s}.field{display:flex;flex-direction:column;gap:2px}
.form{display:grid;grid-template-columns:max-content 1fr;gap:%(gap)dpx 10px;align-items:center;align-content:start}
.form>.field{display:contents}.form>.switch{grid-column:2}
input:not([type]),textarea,select{background:%(field)s;color:%(text)s;border:1px solid %(border)s;border-radius:%(radius)dpx;padding:3px 6px;font:inherit;width:100%%}
textarea{flex:1;min-height:80px}button{background:%(surface)s;color:%(text)s;border:1px solid %(border)s;border-radius:%(radius)dpx;padding:4px 14px;font:inherit}
button.primary{background:%(accent)s;border-color:%(accent)s;color:%(accent_text)s}.switch{display:flex;gap:6px;align-items:center}
.toolbar{display:flex;flex:none!important;gap:4px;padding-bottom:6px;border-bottom:1px solid %(border)s;align-items:center}
.status{display:flex;flex:none!important;justify-content:space-between;color:%(muted)s;border-top:1px solid %(border)s;padding:3px 2px 0}
.stat{display:flex;gap:8px;align-items:baseline}.badge{color:#fff;border-radius:%(radius)dpx;padding:0 6px;align-self:flex-start}
.empty{display:flex;flex-direction:column;align-items:center;justify-content:center;border:1px solid %(border)s;padding:20px}
table{width:100%%;border-collapse:collapse}th,td{border:1px solid %(border)s;border-width:0 1px 1px 0;padding:3px 8px;text-align:left}th{background:%(bg)s;font-weight:600}
.chart{display:flex;gap:6px;flex:1;min-height:200px}.chart svg{flex:1;width:100%%;background:%(field)s;border-left:1px solid %(muted)s;border-bottom:1px solid %(muted)s}
.ticks{display:flex;flex-direction:column;justify-content:space-between;text-align:right;color:%(muted)s;font-size:.9em}
.tabs{display:flex;border-bottom:1px solid %(border)s}.tabs b{padding:3px 12px;font-weight:400}.tabs b.on{background:%(surface)s;border:1px solid %(border)s;border-bottom:0}
progress{width:100%%;accent-color:%(accent)s}hr{width:100%%;border:0;border-top:1px solid %(border)s}""" % t
    body = "".join('<section><h2>%s</h2><p>%s</p><div class=window>%s</div></section>'
                   % (E(str(v["name"])), E(str(v["idea"])), to_html(v["root"], t)) for v in spec["variants"])
    return '<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>%s</title><style>%s</style></head><body><h1>%s</h1>%s</body></html>' % (
        E(spec["title"]), css, E(spec["title"]), body)


def qss(t):
    return """QWidget { color: %(text)s; font-family: "Segoe UI"; font-size: %(font_size)dpx; }
QWidget#root { background: %(bg)s; }
QLabel { background: transparent; }
QFrame[role="card"], QFrame[role="side"] { background: %(surface)s; border: 1px solid %(border)s; border-radius: %(radius)dpx; }
QFrame[role="empty"] { border: 1px solid %(border)s; }
QFrame[role="line"] { border: 0; background: %(border)s; max-height: 1px; min-height: 1px; }
QLabel[role="title"] { font-size: %(title)dpx; font-weight: 600; }
QLabel[role="head"], QLabel[role="value"] { font-weight: 600; }
QLabel[role="hint"], QLabel[role="cap"], QLabel[role="status"] { color: %(muted)s; }
QLineEdit, QPlainTextEdit, QComboBox { background: %(field)s; border: 1px solid %(border)s; border-radius: %(radius)dpx; padding: 3px 6px; selection-background-color: %(accent)s; }
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus { border: 1px solid %(accent)s; }
QComboBox::drop-down { border: 0; width: 22px; }
QComboBox::down-arrow { image: none; }
QPushButton { background: %(surface)s; border: 1px solid %(border)s; border-radius: %(radius)dpx; padding: 4px 14px; }
QPushButton:hover { border-color: %(muted)s; }
QPushButton:pressed { background: %(bg)s; }
QPushButton:focus { border-color: %(accent)s; }
QPushButton:disabled { color: %(muted)s; }
QPushButton[primary="true"] { background: %(accent)s; border-color: %(accent)s; color: %(accent_text)s; }
QListWidget { background: transparent; border: 0; outline: 0; }
QListWidget::item { padding: 3px 6px; }
QListWidget::item:selected { background: %(accent)s; color: %(accent_text)s; }
QTableWidget { background: %(field)s; border: 1px solid %(border)s; gridline-color: %(border)s; selection-background-color: %(accent)s; }
QHeaderView { background: %(bg)s; border: 0; }
QHeaderView::section { background: %(bg)s; border: 0; border-right: 1px solid %(border)s; border-bottom: 1px solid %(border)s; font-weight: 600; padding: 3px 8px; }
QTabWidget::pane { border: 1px solid %(border)s; top: -1px; }
QTabBar::tab { background: %(bg)s; border: 1px solid %(border)s; padding: 3px 12px; }
QTabBar::tab:selected { background: %(surface)s; border-bottom-color: %(surface)s; }
QSplitter::handle { background: %(bg)s; }
QProgressBar { background: %(field)s; border: 1px solid %(border)s; max-height: 10px; }
QProgressBar::chunk { background: %(accent)s; }
""" % dict(t, title=int(t["font_size"] * 1.15))


# имена методов QWidget и локальные имена заготовки: элементы не должны их перекрывать
RESERVED = ("root", "outer", "core", "gui", "w", "self", "width", "height", "size", "layout", "update", "show", "hide",
            "close", "style", "font", "pos", "rect", "window", "parent", "event", "move", "lower", "focus", "x", "y",
            "resize", "repaint", "grab", "scroll", "actions", "cursor", "mask", "palette", "children", "find", "metric")

# свои виджеты: то, чего QSS не умеет
WIDGETS = """class Combo(w.QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        p = gui.QPainter(self)
        p.setRenderHint(gui.QPainter.RenderHint.Antialiasing)
        p.setPen(gui.QPen(gui.QColor(MUTED), 1.8))
        x, y = self.width() - 18, self.height() / 2
        p.drawPolyline(gui.QPolygonF([core.QPointF(x - 4, y - 2), core.QPointF(x, y + 2), core.QPointF(x + 4, y - 2)]))


class Chart(w.QWidget):
    # пример графика: заменить на данные приложения

    def __init__(self, values=SAMPLE):
        super().__init__()
        self.values = list(values)
        self.setMinimumHeight(170)

    def paintEvent(self, event):
        if len(self.values) < 2:
            return
        p = gui.QPainter(self)
        left, top, bottom = 30, 6, self.height() - 8
        right, limit = self.width() - 4, (int(max(self.values) // 20) + 1) * 20
        p.fillRect(core.QRectF(left, top, right - left, bottom - top), gui.QColor(FIELD))
        for i in range(5):
            y = bottom - (bottom - top) * i / 4
            p.setPen(gui.QPen(gui.QColor(MUTED if i == 0 else BORDER), 1))
            p.drawLine(core.QPointF(left, y), core.QPointF(right, y))
            p.setPen(gui.QColor(MUTED))
            p.drawText(core.QRectF(0, y - 8, left - 5, 16), core.Qt.AlignmentFlag.AlignRight, "%g" % (limit * i / 4))
        p.setPen(gui.QPen(gui.QColor(MUTED), 1))
        p.drawLine(core.QPointF(left, top), core.QPointF(left, bottom))
        p.setRenderHint(gui.QPainter.RenderHint.Antialiasing)
        step = (right - left) / (len(self.values) - 1)
        p.setPen(gui.QPen(gui.QColor(ACCENT), 1.6))
        p.drawPolyline(gui.QPolygonF([core.QPointF(left + i * step, bottom - v / limit * (bottom - top))
                                      for i, v in enumerate(self.values)]))
"""


def to_qt(spec, variant, binding):
    lines, used, t = [], set(RESERVED), spec["tokens"]

    def var(node, kind):
        base = re.sub(r"\W+", "_", str(node.get("name") or kind).lower(), flags=re.A).strip("_") or kind
        if base[0].isdigit() or keyword.iskeyword(base):
            base = kind + "_" + base
        name, i = base, 2
        while name in used:
            name, i = "%s_%d" % (base, i), i + 1
        used.add(name)
        return name

    def add(line):
        lines.append("        " + line)

    def text_label(layout, text, role):
        v = var({}, role)
        add("%s = w.QLabel(%r)" % (v, text))
        add("%s.setProperty('role', %r)" % (v, role))
        add("%s.addWidget(%s)" % (layout, v))

    def card(v, layout, stretch, role="card", margins=8):
        add("self.%s = w.QFrame()" % v)
        add("self.%s.setProperty('role', %r)" % (v, role))
        add("%s_box = w.QVBoxLayout(self.%s)" % (v, v))
        add("%s_box.setContentsMargins(%d, %d, %d, %d)" % ((v,) + (margins,) * 4))
        add("%s_box.setSpacing(%d)" % (v, t["gap"]))
        add("%s.addWidget(self.%s, %d)" % (layout, v, stretch))
        return v + "_box"

    def make(node, layout):
        kind, text, stretch = node["type"], str(node.get("text", "")), 1 if node.get("grow") else 0
        items = [str(i) for i in node.get("items", [])]
        children = node.get("children", [])
        if kind == "spacer":
            return add("%s.addStretch(1)" % layout)
        v = var(node, kind)
        if kind in ("column", "row"):
            add("%s = w.%s()" % (v, "QVBoxLayout" if kind == "column" else "QHBoxLayout"))
            add("%s.setSpacing(%d)" % (v, t["gap"]))
            add("%s.addLayout(%s, %d)" % (layout, v, stretch))
            for child in children:
                make(child, v)
            return
        if kind == "form":
            add("%s = w.QFormLayout()" % v)
            add("%s.setSpacing(%d)" % (v, t["gap"]))
            add("%s.setFieldGrowthPolicy(w.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)" % v)
            add("%s.addLayout(%s, %d)" % (layout, v, stretch))
            for child in children:
                holder = var({}, v + "_row")
                add("%s = w.QVBoxLayout()" % holder)
                caption = str(child.get("text", "")) if child.get("type") in ("input", "textarea", "combo", "slider") else ""
                make(dict(child, text="") if caption else child, holder)
                add("%s.addRow(%r, %s)" % (v, caption, holder))
            return
        if kind == "toolbar":
            add("%s = w.QHBoxLayout()" % v)
            add("%s.setSpacing(4)" % v)
            add("%s.addLayout(%s)" % (layout, v))
            for child in children:
                make(child, v)
            line = var({}, "line")
            add("self.%s = w.QFrame()" % line)
            add("self.%s.setProperty('role', 'line')" % line)
            return add("%s.addWidget(self.%s)" % (layout, line))
        if kind == "statusbar":
            line = var({}, "line")
            add("self.%s = w.QFrame()" % line)
            add("self.%s.setProperty('role', 'line')" % line)
            add("%s.addWidget(self.%s)" % (layout, line))
            bar = var({}, v + "_bar")
            add("%s = w.QHBoxLayout()" % bar)
            add("%s.addLayout(%s)" % (layout, bar))
            text_label(bar, text, "status")
            add("%s.addStretch(1)" % bar)
            return text_label(bar, str(node.get("value", "")), "status")
        if kind in ("group", "card"):
            box = card(v, layout, stretch)
            if text:
                text_label(box, text, "head")
            for child in children:
                make(child, box)
            return
        if kind == "sidebar":
            box = card(v, layout, 0, "side", 8)
            add("self.%s.setFixedWidth(200)" % v)
            if text:
                text_label(box, text, "head")
            menu = var({}, "menu")
            add("self.%s = w.QListWidget()" % menu)
            add("self.%s.addItems(%r)" % (menu, items))
            add("self.%s.setCurrentRow(0)" % menu)
            add("%s.addWidget(self.%s, 1)" % (box, menu))
            for child in children:
                make(child, box)
            return
        if kind == "tabs":
            add("self.%s = w.QTabWidget()" % v)
            add("self.%s.setDocumentMode(True)" % v)
            add("self.%s.tabBar().setDrawBase(False)" % v)
            for i, head in enumerate(items or ["Вкладка"]):
                page = "%s_%d" % (v, i)
                add("%s = w.QWidget()" % page)
                add("%s_box = w.QVBoxLayout(%s)" % (page, page))
                if i == 0:
                    for child in children:
                        make(child, page + "_box")
                add("self.%s.addTab(%s, %r)" % (v, page, head))
            return add("%s.addWidget(self.%s, %d)" % (layout, v, stretch))
        if kind == "stat":
            box = card(v, layout, 1)
            text_label(box, text, "cap")
            text_label(box, str(node.get("value", "—")), "value")
            return text_label(box, str(node.get("hint", "")), "hint")
        if kind == "empty":
            box = card(v, layout, stretch, "empty", 28)
            for value, role in ((text, "head"), (str(node.get("hint", "")), "hint")):
                text_label(box, value, role)
            return add("%s.setAlignment(core.Qt.AlignmentFlag.AlignCenter)" % box)
        if kind == "plot":
            box = card(v, layout, 1)
            text_label(box, text or "График", "head")
            chart = var({}, v + "_chart")
            add("self.%s = Chart()" % chart)
            return add("%s.addWidget(self.%s, 1)" % (box, chart))
        if kind in ("input", "textarea", "combo", "slider") and text:
            text_label(layout, text, "cap")
        columns = [str(c) for c in node.get("columns", [])] or ["Колонка"]
        create = {
            "title": "w.QLabel(%r)" % text, "label": "w.QLabel(%r)" % text, "hint": "w.QLabel(%r)" % text,
            "badge": "w.QLabel(%r)" % text,
            "input": "w.QLineEdit(placeholderText=%r)" % str(node.get("placeholder", "")), "textarea": "w.QPlainTextEdit()",
            "combo": "Combo()", "check": "w.QCheckBox(%r)" % text, "toggle": "w.QCheckBox(%r)" % text, "radio": "w.QRadioButton(%r)" % text,
            "button": "w.QPushButton(%r)" % text, "table": "w.QTableWidget(%d, %d)" % (len(rows_of(node, len(columns))), len(columns)),
            "list": "w.QListWidget()", "progress": "w.QProgressBar(value=40, textVisible=False)",
            "slider": "w.QSlider(core.Qt.Orientation.Horizontal)",
            "separator": "w.QFrame(frameShape=w.QFrame.Shape.HLine)"}[kind]
        add("self.%s = %s" % (v, create))
        add("self.%s.setObjectName(%r)" % (v, v))
        if kind in ("title", "hint"):
            add("self.%s.setProperty('role', %r)" % (v, kind))
        if kind == "badge":
            color = TONES.get(node.get("tone"), TONES["ok"])
            add("self.%s.setStyleSheet('background:%s; color:#ffffff; border-radius:2px; padding:1px 6px')" % (v, color))
            add("self.%s.setFixedHeight(18)" % v)
            return add("%s.addWidget(self.%s, 0, core.Qt.AlignmentFlag.AlignLeft)" % (layout, v))
        if node.get("primary"):
            add("self.%s.setProperty('primary', True)" % v)
        if kind in ("button", "toggle", "check"):
            add("self.%s.setCursor(core.Qt.CursorShape.PointingHandCursor)" % v)
        if kind in ("combo", "list") and items:
            add("self.%s.addItems(%r)" % (v, items))
        if kind != "table":
            return add("%s.addWidget(self.%s, %d)" % (layout, v, stretch))
        add("self.%s.setHorizontalHeaderLabels(%r)" % (v, columns))
        add("self.%s.horizontalHeader().setSectionResizeMode(w.QHeaderView.ResizeMode.Stretch)" % v)
        add("self.%s.horizontalHeader().setDefaultAlignment(core.Qt.AlignmentFlag.AlignLeft)" % v)
        add("self.%s.verticalHeader().hide()" % v)
        add("self.%s.verticalHeader().setDefaultSectionSize(24)" % v)
        add("for r, row in enumerate(%r):" % rows_of(node, len(columns)))
        add("    for c, value in enumerate(row):")
        add("        self.%s.setItem(r, c, w.QTableWidgetItem(value))" % v)
        add("%s.addWidget(self.%s, %d)" % (layout, v, stretch))

    make(variant["root"], "outer")
    colors = "".join("%s = %r\n" % (key.upper(), t[key]) for key in ("accent", "border", "muted", "field"))
    return ('"""Заготовка по макету %s. Логику и сигналы добавить отдельно."""\n'
            "from %s import QtCore as core, QtGui as gui, QtWidgets as w\n\n%sSAMPLE = %r\nSTYLE = %r\n\n\n%s\n\n"
            "class Mockup(w.QWidget):\n    def __init__(self, parent=None):\n        super().__init__(parent)\n"
            "        self.setObjectName('root')\n        self.setAttribute(core.Qt.WidgetAttribute.WA_StyledBackground, True)\n"
            "        self.setStyleSheet(STYLE)\n        self.resize(1040, 640)\n        outer = w.QVBoxLayout(self)\n"
            "        outer.setContentsMargins(6, 6, 6, 6)\n        outer.setSpacing(6)\n%s\n") % (
        re.sub(r'["\\]', "", str(variant["name"])), binding, colors, SAMPLE, qss(t), WIDGETS, "\n".join(lines))
