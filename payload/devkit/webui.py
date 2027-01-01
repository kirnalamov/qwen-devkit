"""Локальное веб-приложение: что помнит агент, правка заметок и шаблонов, граф, проверка настройки.

Слушает только 127.0.0.1, доступ по одноразовому ключу в адресе. Без внешних библиотек и без сети.
"""
import html
import secrets
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit  # noqa: E402

TOKEN = secrets.token_urlsafe(16)
E = html.escape

STYLE = """<style>
body{margin:0;font:15px/1.5 system-ui,Segoe UI,sans-serif;background:#f4f5f8;color:#1c2130;display:flex;min-height:100vh}
nav{width:210px;background:#171e30;color:#fff;padding:18px 12px;flex:none}nav b{display:block;margin:0 8px 14px;word-break:break-all}
nav a{display:block;color:#c7d0ea;text-decoration:none;padding:7px 10px;border-radius:6px}nav a.on,nav a:hover{background:#3b56c4;color:#fff}
main{flex:1;max-width:900px;padding:22px 28px}h1{font-size:21px;margin-top:0}
pre,textarea,.card{background:#fff;border:1px solid #dde1ea;border-radius:8px;padding:10px 14px;box-sizing:border-box;width:100%}
pre{white-space:pre-wrap;word-break:break-word}textarea{font:13px/1.45 Consolas,monospace;min-height:260px}
.card{display:flex;gap:12px;align-items:flex-start;margin:6px 0}.card span{flex:1}
button,.btn{font:inherit;background:#3b56c4;color:#fff;border:0;border-radius:6px;padding:7px 14px;cursor:pointer;text-decoration:none}
.msg{background:#e3f5e9;border-radius:8px;padding:9px 14px;color:#16532b;white-space:pre-wrap}
</style>"""

TABS = [("task", "Текущая задача"), ("notes", "Заметки"), ("rules", "Правила"), ("templates", "Шаблоны"),
        ("graph", "Граф"), ("tasks", "Схемы задач"), ("design", "Макеты"), ("build", "Сборка"), ("setup", "Настройка")]


def url(**query):
    return "/?" + urllib.parse.urlencode(dict(query, key=TOKEN))


def form(action, inner, **hidden):
    fields = "".join('<input type="hidden" name="%s" value="%s">' % (E(k), E(str(v)))
                     for k, v in dict(hidden, key=TOKEN, do=action).items())
    return '<form method="post" action="/">%s%s</form>' % (fields, inner)


def templates():
    if not kit.config()["templates"]:
        return None, {}
    base = kit.templates_dir()
    return base, {f.relative_to(base).as_posix(): f for f in sorted(base.glob("**/*.md"))} if base.is_dir() else {}


def editor(text, **hidden):
    return form("save", '<textarea name="text">\n%s</textarea><p><button>Сохранить</button> '
                        'прежняя версия останется в history</p>' % E(text), **hidden)


def body(tab, name):
    if tab == "notes":
        topics = kit.note_files()
        links = "".join('<p><a href="%s">%s</a>: %s</p>' % (E(url(tab=tab, name=n)), E(n),
                        E((kit.read(p).splitlines() or [""])[0].lstrip("# "))) for n, p in topics.items())
        if name in topics:
            return links + "<h3>%s</h3>" % E(name) + editor(kit.read(topics[name]), tab=tab, name=name)
        loose = kit.MEMORY / "NOTES.md"
        return (links or "<p>Тем пока нет: в OpenCode выполните /devkit:notes.</p>") + "<h3>Разрозненные заметки</h3>" + \
            editor(loose.read_text(encoding="utf-8") if loose.exists() else "", tab=tab)
    if tab in ("task", "notes"):
        path = kit.MEMORY / ("TASK.md" if tab == "task" else "NOTES.md")
        return editor(path.read_text(encoding="utf-8") if path.exists() else "", tab=tab)
    if tab == "rules":
        rows = []
        for role in kit.ROLES:
            try:
                items = kit.load_rules(role)[2]
            except kit.KitError:
                continue
            for rule in items:
                number = rule[3:].split(" ", 1)[0]
                rows.append('<div class="card"><span><b>%s</b> %s</span>%s</div>' % (
                    role, E(rule[2:]), form("unrule", "<button>Удалить</button>", tab=tab, role=role, number=number)))
        return "".join(rows) or "<p>Выученных правил пока нет.</p>"
    if tab == "templates":
        base, files = templates()
        if base is None:
            return "<p>Папка шаблонов не задана: скажите агенту путь.</p>"
        links = "".join('<p><a href="%s">%s</a></p>' % (E(url(tab=tab, name=n)), E(n)) for n in files)
        if name in files:
            return links + "<h3>%s</h3>" % E(name) + editor(kit.read(files[name]), tab=tab, name=name)
        return links or "<p>Шаблонов пока нет.</p>"
    if tab == "graph":
        ready = (kit.GRAPH / "viewer.html").exists()
        if kit.native_page():
            ready_native = '<a class="btn" target="_blank" href="/native?key=%s">Граф graphify</a> ' % TOKEN
        else:
            ready_native = ""
        return "<pre>%s</pre><p>%s</p>%s" % (
            E(kit.graph_state()),
            ready_native + ('<a class="btn" target="_blank" href="/graph?key=%s">Обзор по папкам</a>' % TOKEN if ready else ""),
            form("graph", "<button>Обновить граф</button>", tab=tab))
    if tab == "design":
        found = sorted(kit.DESIGN.glob("*.html")) if kit.DESIGN.is_dir() else []
        return "".join('<p><a target="_blank" href="/design?key=%s&name=%s">%s</a></p>' % (TOKEN, E(p.stem), E(p.stem))
                       for p in found) or "<p>Макетов пока нет: в OpenCode выполните /devkit:design.</p>"
    if tab == "tasks":
        found = sorted(kit.DIAGRAMS.glob("*.html")) if kit.DIAGRAMS.is_dir() else []
        return "".join('<p><a target="_blank" href="/task?key=%s&name=%s">%s</a></p>' % (TOKEN, E(p.stem), E(p.stem))
                       for p in found) or "<p>Схем пока нет: опишите задачу в OpenCode.</p>"
    if tab == "build":
        return "<pre>%s</pre>" % E(kit.build_info())
    return "<pre>%s</pre>" % E(kit.doctor())


def page(tab, name="", message=""):
    tab = tab if tab in dict(TABS) else "task"
    menu = "".join('<a class="%s" href="%s">%s</a>' % ("on" if t == tab else "", E(url(tab=t)), title) for t, title in TABS)
    return """<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Что помнит агент</title>%s</head><body>
<nav><b>%s</b>%s</nav><main><h1>%s</h1>%s%s</main></body></html>""" % (
        STYLE, E(kit.PROJECT.name), menu, dict(TABS)[tab],
        '<p class="msg">%s</p>' % E(message) if message else "", body(tab, name))


def act(data):
    do, tab = data.get("do"), data.get("tab")
    if do == "save":
        text = data.get("text", "").replace("\r\n", "\n")
        if tab == "templates":
            path = templates()[1].get(data.get("name"))      # только существующие файлы из списка
            if path is None:
                raise kit.KitError("нет такого шаблона")
        elif tab == "notes" and data.get("name"):
            path = kit.note_files().get(data["name"])
            if path is None:
                raise kit.KitError("нет такой темы")
        elif tab in ("task", "notes"):
            path = kit.MEMORY / ("TASK.md" if tab == "task" else "NOTES.md")
        else:
            raise kit.KitError("это нельзя сохранить")
        kit.backup(path)
        kit.write(path, text)
        kit.make_brief()
        return "Сохранено"
    if do == "unrule":
        return kit.rule_remove(data.get("role"), int(data.get("number", "0")))
    if do == "graph":
        return kit.graph("update")
    raise kit.KitError("неизвестное действие")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, text, kind="text/html"):
        data = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, data):
        port = self.server.server_address[1]
        hosts = ("127.0.0.1:%d" % port, "localhost:%d" % port)     # защита от подмены DNS
        return self.headers.get("Host") in hosts and secrets.compare_digest(data.get("key", ""), TOKEN)

    def handle_one(self, data, post):
        if not self.allowed(data):
            return self.reply(403, "Нет доступа: откройте адрес, который напечатала программа.")
        message = ""
        try:
            if post:
                message = act(data)
            if not post and urllib.parse.urlparse(self.path).path == "/graph":
                return self.reply(200, (kit.GRAPH / "viewer.html").read_text(encoding="utf-8"))
            where = urllib.parse.urlparse(self.path).path
            if not post and where == "/native" and kit.native_page():
                text = kit.native_page().read_text(encoding="utf-8")
                return self.reply(200, text.replace('src="vis-network.min.js"', 'src="/vis-network.min.js?key=%s"' % TOKEN))
            if not post and where == "/vis-network.min.js":
                return self.reply(200, (kit.HERE / "vis-network.min.js").read_text(encoding="utf-8"), "text/javascript")
            if not post and urllib.parse.urlparse(self.path).path == "/design":
                return self.reply(200, kit.design_path(data.get("name", ""), ".html").read_text(encoding="utf-8"))
            if not post and urllib.parse.urlparse(self.path).path == "/task":
                wanted = data.get("name", "")
                found = {p.stem: p for p in kit.DIAGRAMS.glob("*.html")} if kit.DIAGRAMS.is_dir() else {}
                if wanted in found:
                    return self.reply(200, found[wanted].read_text(encoding="utf-8"))
            self.reply(200, page(data.get("tab", "task"), data.get("name", ""), message))
        except (kit.KitError, OSError, ValueError) as e:
            self.reply(200, page(data.get("tab", "task"), data.get("name", ""), "Ошибка: %s" % e))

    def do_GET(self):
        self.handle_one(dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query)), False)

    def do_POST(self):
        size = min(int(self.headers.get("Content-Length") or 0), 2000000)
        raw = self.rfile.read(size).decode("utf-8", "replace")
        self.handle_one(dict(urllib.parse.parse_qsl(raw, keep_blank_values=True)), True)


def main():
    server = HTTPServer(("127.0.0.1", 0), Handler)
    address = "http://127.0.0.1:%d%s" % (server.server_address[1], url(tab="task"))
    print("Открыто: %s\nЧтобы выключить, закройте это окно." % address, flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
