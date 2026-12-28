"""Открывает окно приложения без показа на экране, выполняет действия и описывает, что получилось."""
import importlib
import json
import os
import sys

spec = json.loads(sys.argv[1])


def files(root):
    found = {}
    for base, _, names in os.walk(root):
        for n in names:
            p = os.path.join(base, n)
            found[os.path.relpath(p, root).replace("\\", "/")] = (os.path.getsize(p), os.stat(p).st_mtime_ns)
    return found


for binding in ("PyQt6", "PySide6", "PyQt5", "PySide2"):
    try:
        widgets = importlib.import_module(binding + ".QtWidgets")
        core = importlib.import_module(binding + ".QtCore")
        break
    except ImportError:
        continue
else:
    sys.exit("в venv нет PyQt/PySide")

app = widgets.QApplication.instance() or widgets.QApplication([])
out_dir = spec.get("watch") or ""
before = files(out_dir) if out_dir else {}
module, _, name = spec["window"].partition(":")
window = getattr(importlib.import_module(module), name)()
window.show()
app.processEvents()


def pause(ms):
    loop = core.QEventLoop()
    core.QTimer.singleShot(ms, loop.quit)
    getattr(loop, "exec", None or getattr(loop, "exec_", None))()


def find(target):
    if window.objectName() == target:
        return window
    w = window.findChild(core.QObject, target)
    if w is None:
        for b in window.findChildren(widgets.QAbstractButton):
            if b.text().replace("&", "") == target:
                return b
        raise SystemExit("нет элемента %r: задай objectName или смотри дерево без действий" % target)
    return w


for step in filter(None, (s.strip() for s in spec.get("actions", "").split(";"))):
    verb, _, rest = step.partition(" ")
    if verb == "wait":
        pause(int(rest))
        continue
    target, _, value = rest.partition("=")
    w = find(target.strip())
    if verb == "click":
        (w.click if hasattr(w, "click") else w.trigger)()
    elif verb == "set":
        for method in ("setPlainText", "setCurrentText", "setValue", "setChecked", "setText"):
            if hasattr(w, method):
                if method == "setValue":
                    value = float(value) if "." in value else int(value)
                elif method == "setChecked":
                    value = value.lower() in ("1", "true", "да")
                getattr(w, method)(value)
                break
    else:
        sys.exit("неизвестное действие %r: click, set, wait" % verb)
    print("выполнено:", step)
    pause(100)


def tree(w, depth):
    text = ""
    for method in ("text", "currentText", "toPlainText", "value", "title", "windowTitle"):
        if callable(getattr(w, method, None)):         # self.title может быть атрибутом приложения
            text = str(getattr(w, method)())
            if text:
                break
    print("%s%s %r %s%s" % ("  " * depth, type(w).__name__, w.objectName(), text[:60].replace("\n", " "),
                            "" if w.isEnabled() else " [выключен]"))
    for child in w.children():
        if isinstance(child, widgets.QWidget) and not child.objectName().startswith("qt_") and depth < 8:
            tree(child, depth + 1)


print("--- окно")
tree(window, 0)
if spec.get("screenshot"):
    window.grab().save(spec["screenshot"])
    print("снимок:", spec["screenshot"])
if out_dir:
    after = files(out_dir)
    print("--- новые или изменённые файлы в", out_dir)
    print("\n".join("%s (%d байт)" % (k, v[0]) for k, v in sorted(after.items()) if before.get(k) != v) or "нет")
sys.stdout.flush()
os._exit(0)
