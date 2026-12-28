"""Макеты из элементов, у которых есть прямой аналог в Qt: одна спецификация даёт и картинку, и код.

Узел: {"type": ..., "text": ..., "name": ..., "children": [...], "items": [...], "columns": [...], "primary": true, "grow": true}
"""
import html
import json
import keyword
import re

E = html.escape
BOXES = ("column", "row", "group", "tabs")
LEAVES = ("title", "label", "hint", "input", "textarea", "combo", "check", "radio", "button", "table", "list",
          "progress", "slider", "plot", "spacer", "separator")
TOKENS = {"bg": "#f5f6f8", "surface": "#ffffff", "text": "#1c2130", "muted": "#5b6478", "border": "#d5d9e3",
          "accent": "#2f55c8", "accent_text": "#ffffff", "radius": 6, "gap": 8, "font_size": 14}


def validate(spec):
    """Приводит спецификацию в порядок; ValueError с понятным текстом, если она негодная."""
    if not isinstance(spec, dict) or not isinstance(spec.get("variants"), list) or not 1 <= len(spec["variants"]) <= 5:
        raise ValueError('нужно {"variants": [...]} от 1 до 5 вариантов')
    tokens = dict(TOKENS, **(spec.get("tokens") or {}))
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
    for fg, bg in (("text", "surface"), ("text", "bg"), ("muted", "surface"), ("accent_text", "accent")):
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


def to_html(node):
    kind, text = node["type"], E(str(node.get("text", "")))
    grow = " grow" if node.get("grow") else ""
    kids = "".join(to_html(c) for c in node.get("children", []))
    items = [E(str(i)) for i in node.get("items", [])]
    label = "<span class=cap>%s</span>" % text if text else ""
    if kind in ("column", "row"):
        return '<div class="%s%s">%s</div>' % (kind, grow, kids)
    if kind == "group":
        return '<fieldset class="column%s"><legend>%s</legend>%s</fieldset>' % (grow, text, kids)
    if kind == "tabs":
        heads = "".join('<b class="%s">%s</b>' % ("on" if i == 0 else "", h) for i, h in enumerate(items))
        return '<div class="column%s"><div class=tabs>%s</div>%s</div>' % (grow, heads, kids)
    simple = {"title": "<h3>%s</h3>", "label": "<div>%s</div>", "hint": "<div class=hint>%s</div>"}
    if kind in simple:
        return simple[kind] % text
    if kind == "button":
        return '<button class="%s">%s</button>' % ("primary" if node.get("primary") else "", text)
    if kind in ("check", "radio"):
        return '<label><input type="%s"> %s</label>' % ("checkbox" if kind == "check" else "radio", text)
    if kind == "input":
        return '<label class=column>%s<input placeholder="%s"></label>' % (label, E(str(node.get("placeholder", ""))))
    if kind == "textarea":
        return '<label class="column%s">%s<textarea></textarea></label>' % (grow, label)
    if kind == "combo":
        return "<label class=column>%s<select>%s</select></label>" % (label, "".join("<option>%s" % i for i in items))
    if kind == "slider":
        return '<label class=column>%s<input type="range"></label>' % label
    if kind == "progress":
        return '<progress value="40" max="100"></progress>'
    if kind == "table":
        cols = [E(str(c)) for c in node.get("columns", [])] or ["Колонка"]
        rows = "".join("<tr>%s</tr>" % ("<td>&nbsp;</td>" * len(cols)) for _ in range(5))
        return '<div class="box%s"><table><tr>%s</tr>%s</table></div>' % (grow, "".join("<th>%s</th>" % c for c in cols), rows)
    if kind == "list":
        return '<div class="box%s">%s</div>' % (grow, "".join("<div>%s</div>" % i for i in items))
    if kind == "plot":
        return '<div class="box plot%s">%s</div>' % (grow, text or "график")
    return "<hr>" if kind == "separator" else '<div class="grow"></div>'


def gallery(spec):
    t = spec["tokens"]
    css = """body{margin:0;padding:24px;background:#2a2f3a;color:#fff;font:%(font_size)dpx Segoe UI,system-ui,sans-serif}
section{margin-bottom:34px}section>p{color:#c6cbda;max-width:760px}
.window{background:%(bg)s;color:%(text)s;border-radius:8px;padding:12px;width:960px;max-width:100%%;min-height:520px;
display:flex;flex-direction:column;box-sizing:border-box;box-shadow:0 8px 30px #0006}
.window>div{flex:1}.column{display:flex;flex-direction:column;gap:%(gap)dpx;min-width:0}.row{display:flex;gap:%(gap)dpx;align-items:flex-start}
.row>.column,.row>fieldset{align-self:stretch}.grow{flex:1;min-height:0}h3{margin:0;font-size:1.3em}
fieldset{border:1px solid %(border)s;border-radius:%(radius)dpx;margin:0}.hint,.cap{color:%(muted)s;font-size:.9em}
input:not([type]),textarea,select,.box{background:%(surface)s;color:%(text)s;border:1px solid %(border)s;border-radius:%(radius)dpx;padding:6px 8px;font:inherit}
textarea{flex:1;min-height:90px}button{background:%(surface)s;color:%(text)s;border:1px solid %(border)s;border-radius:%(radius)dpx;padding:6px 14px;font:inherit}
button.primary{background:%(accent)s;border-color:%(accent)s;color:%(accent_text)s}table{width:100%%;border-collapse:collapse}
th,td{border-bottom:1px solid %(border)s;padding:5px 8px;text-align:left}.plot{display:flex;align-items:center;justify-content:center;color:%(muted)s;min-height:200px}
.tabs{display:flex;gap:4px;border-bottom:1px solid %(border)s}.tabs b{padding:5px 12px;font-weight:400}.tabs b.on{border-bottom:2px solid %(accent)s;font-weight:600}
progress{width:100%%;accent-color:%(accent)s}hr{width:100%%;border:0;border-top:1px solid %(border)s}""" % t
    body = "".join('<section><h2>%s</h2><p>%s</p><div class=window>%s</div></section>'
                   % (E(str(v["name"])), E(str(v["idea"])), to_html(v["root"])) for v in spec["variants"])
    return '<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>%s</title><style>%s</style></head><body><h1>%s</h1>%s</body></html>' % (
        E(spec["title"]), css, E(spec["title"]), body)


def qss(t):
    return """QWidget { color: %(text)s; font-size: %(font_size)dpx; }
QWidget#root { background: %(bg)s; }
QLineEdit, QPlainTextEdit, QComboBox, QTableWidget, QListWidget { background: %(surface)s; border: 1px solid %(border)s; border-radius: %(radius)dpx; padding: 4px; }
QPushButton { background: %(surface)s; border: 1px solid %(border)s; border-radius: %(radius)dpx; padding: 6px 14px; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus { border: 1px solid %(accent)s; }
QPushButton:disabled { color: %(muted)s; }
QLabel#plot { background: %(surface)s; border: 1px solid %(border)s; border-radius: %(radius)dpx; }
QPushButton[primary="true"] { background: %(accent)s; border-color: %(accent)s; color: %(accent_text)s; }
QLabel[role="title"] { font-size: %(title)dpx; font-weight: 600; }
QLabel[role="hint"] { color: %(muted)s; }
""" % dict(t, title=int(t["font_size"] * 1.35))


# имена методов QWidget и локальные имена заготовки: элементы не должны их перекрывать
RESERVED = ("root", "outer", "core", "w", "self", "width", "height", "size", "layout", "update", "show", "hide", "close",
            "style", "font", "pos", "rect", "window", "parent", "event", "move", "lower", "focus", "x", "y", "resize",
            "repaint", "grab", "scroll", "actions", "cursor", "mask", "palette", "children", "find", "metric", "winid")


def to_qt(spec, variant, binding):
    lines, used = [], set(RESERVED)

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

    def make(node, layout):
        kind, text, stretch = node["type"], str(node.get("text", "")), 1 if node.get("grow") else 0
        items = [str(i) for i in node.get("items", [])]
        if kind == "spacer":
            return add("%s.addStretch(1)" % layout)
        v = var(node, kind)

        def place(widget):
            add("%s.addWidget(%s, %d)" % (layout, widget, stretch))

        if kind in ("column", "row"):
            add("%s = w.%s()" % (v, "QVBoxLayout" if kind == "column" else "QHBoxLayout"))
            add("%s.addLayout(%s, %d)" % (layout, v, stretch))
            for child in node.get("children", []):
                make(child, v)
            return
        if kind == "group":
            add("self.%s = w.QGroupBox(%r)" % (v, text))
            add("%s_box = w.QVBoxLayout(self.%s)" % (v, v))
            for child in node.get("children", []):
                make(child, v + "_box")
            return place("self." + v)
        if kind == "tabs":
            add("self.%s = w.QTabWidget()" % v)
            for i, head in enumerate(items or ["Вкладка"]):
                page = "%s_%d" % (v, i)
                add("%s = w.QWidget()" % page)
                add("%s_box = w.QVBoxLayout(%s)" % (page, page))
                if i == 0:
                    for child in node.get("children", []):
                        make(child, page + "_box")
                add("self.%s.addTab(%s, %r)" % (v, page, head))
            return place("self." + v)
        if kind in ("input", "textarea", "combo", "slider") and text:
            caption = var({}, v + "_label")
            add("%s = w.QLabel(%r)" % (caption, text))
            add("%s.addWidget(%s)" % (layout, caption))
        create = {
            "title": "w.QLabel(%r)" % text, "label": "w.QLabel(%r)" % text, "hint": "w.QLabel(%r)" % text,
            "input": "w.QLineEdit(placeholderText=%r)" % str(node.get("placeholder", "")), "textarea": "w.QPlainTextEdit()",
            "combo": "w.QComboBox()", "check": "w.QCheckBox(%r)" % text, "radio": "w.QRadioButton(%r)" % text,
            "button": "w.QPushButton(%r)" % text, "table": "w.QTableWidget(5, %d)" % max(1, len(node.get("columns", []))),
            "list": "w.QListWidget()", "progress": "w.QProgressBar()", "slider": "w.QSlider(core.Qt.Orientation.Horizontal)",
            "plot": "w.QLabel(%r)" % (text or "график"), "separator": "w.QFrame(frameShape=w.QFrame.Shape.HLine)"}[kind]
        add("self.%s = %s" % (v, create))
        add("self.%s.setObjectName(%r)" % (v, v))
        if kind in ("title", "hint"):
            add("self.%s.setProperty('role', %r)" % (v, kind))
        if node.get("primary"):
            add("self.%s.setProperty('primary', True)" % v)
        if kind in ("combo", "list") and items:
            add("self.%s.addItems(%r)" % (v, items))
        if kind == "table" and node.get("columns"):
            add("self.%s.setHorizontalHeaderLabels(%r)" % (v, [str(c) for c in node["columns"]]))
        if kind == "plot":
            add("self.%s.setMinimumHeight(200)" % v)
            add("self.%s.setAlignment(core.Qt.AlignmentFlag.AlignCenter)" % v)
        if kind == "table":
            add("self.%s.horizontalHeader().setSectionResizeMode(w.QHeaderView.ResizeMode.Stretch)" % v)
            add("self.%s.verticalHeader().hide()" % v)
        place("self." + v)

    make(variant["root"], "outer")
    return ('"""Заготовка по макету %s. Логику и сигналы добавить отдельно."""\n'
            "from %s import QtCore as core, QtWidgets as w\n\nSTYLE = %r\n\n\n"
            "class Mockup(w.QWidget):\n    def __init__(self, parent=None):\n        super().__init__(parent)\n"
            "        self.setObjectName('root')\n        self.setAttribute(core.Qt.WidgetAttribute.WA_StyledBackground, True)\n"
            "        self.setStyleSheet(STYLE)\n        self.resize(960, 560)\n        outer = w.QVBoxLayout(self)\n%s\n") % (
        re.sub(r'["\\]', "", str(variant["name"])), binding, qss(spec["tokens"]), "\n".join(lines))
