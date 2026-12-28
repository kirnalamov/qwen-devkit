"""Самопроверка набора на временном проекте: python selftest.py
Интернет, PyQt и OpenCode не нужны. Ваши проекты не затрагиваются.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"      # чужие плагины pytest стартуют долго, здесь они не нужны
CALC = '''"""Расчёты."""


def discount_total(price, count):
    """Считает сумму со скидкой."""
    # скидка только для крупных заказов
    if count >= 10:
        return price * count * 0.9
    return price * count
'''
WINDOW = '''import time
from PyQt5.QtWidgets import QWidget
from innerlib import BaseOperation


class OrderWindow(QWidget):
    def __init__(self):
        self.ok = None

    def load_orders(self):
        time.sleep(5)
        for i in range(3):
            self.b.clicked.connect(lambda: print(i))
        self.b.clicked.connect(self.load_orders())
'''
WEAK = '''import unittest
from calc import discount_total


class T(unittest.TestCase):
    def test_small(self):
        self.assertIsNotNone(discount_total(2, 3))
'''
STRONG = '''import unittest
from calc import discount_total


class T(unittest.TestCase):
    def test_all(self):
        self.assertEqual(discount_total(2, 3), 6)
        self.assertEqual(discount_total(2, 10), 18)
        self.assertEqual(discount_total(3, 11), 29.7)
'''
PLUGIN = '''from kit import tool


@tool("Приветствие", name="имя")
def hello_tool(name: str = "мир"):
    print("мусор в stdout")
    return "привет, " + name
'''


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class Client:
    def __init__(self, command, cwd):
        self.p = subprocess.Popen(command, cwd=str(cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.n, self.notes = 0, []

    def ask(self, method, **params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}).encode() + b"\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise AssertionError("сервер закрылся")
            msg = json.loads(line.decode("utf-8"))
            if msg.get("id") == self.n:
                return msg.get("result", msg.get("error"))
            self.notes.append(msg)

    def tool(self, tool_, args):
        r = self.ask("tools/call", name=tool_, arguments=args)
        return r["isError"], r["content"][0]["text"]

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)
        self.p.stdout.close()


class KitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="devkit self тест "))     # пробел и кириллица намеренно
        cls.app, cls.pk = cls.tmp / "app", cls.tmp / "пакеты"
        put(cls.app / "calc.py", CALC)
        put(cls.app / "window.py", WINDOW)
        put(cls.app / "test_calc.py", WEAK)
        put(cls.app / "other.py", "def twice(x):\n    return x + x\n")
        put(cls.app / "docs/patterns/base.md", "# Базовая операция\n\nСкелет операции.\n")
        put(cls.pk / "innerlib/__init__.py", 'class BaseOperation:\n    """База."""\n    def run_step(self, a,\n                 b=1):\n        pass\n')
        put(cls.app / ".opencode/opencode.json", '{"mcp": {"servers": {"mine": {"type": "local", "command": ["x"]}}}}')
        cls.git("init", "-q", "-b", "main")
        for i, s in enumerate(["ABC-1 Добавил окно заказов", "ABC-2 Исправил расчёт скидки", "ABC-3 Обновил таблицу"]):
            put(cls.app / "log.txt", str(i))
            cls.git("add", "calc.py", "window.py", "log.txt", "docs")
            cls.git("commit", "-q", "-m", s)
        cls.git("branch", "bugfix/ABC-2_discount_fix")
        cls.git("branch", "bugfix/ABC-9_other_fix")
        cls.install()
        conf = json.loads((cls.app / ".opencode/opencode.json").read_text(encoding="utf-8"))
        cls.conf = conf
        cls.c = Client(conf["mcp"]["servers"]["devkit"]["command"], cls.app)
        cls.hello = cls.c.ask("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={})

    @classmethod
    def git(cls, *a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"] + list(a),
                       cwd=str(cls.app), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    @classmethod
    def install(cls):
        r = subprocess.run([sys.executable, str(HERE / "install.py"), "--project", str(cls.app), "--python", sys.executable,
                            "--packages", str(cls.pk), "--templates", "docs/patterns", "--cache", str(cls.tmp / "cache")], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert r.returncode == 0, r.stdout.decode("utf-8", "replace")

    @classmethod
    def tearDownClass(cls):
        cls.c.close()
        shutil.rmtree(str(cls.tmp), ignore_errors=True)

    def good(self, tool_, **a):
        bad, text = self.c.tool(tool_, a)
        self.assertFalse(bad, text)
        return text

    def fail_(self, tool_, **a):
        bad, text = self.c.tool(tool_, a)
        self.assertTrue(bad, text)
        return text

    def test_install_keeps_config_and_git_clean(self):
        self.assertEqual(self.conf["mcp"]["servers"]["mine"]["command"], ["x"])
        self.assertTrue(self.conf["instructions"][0].endswith("/devkit/memory/BRIEF.md"))
        self.assertFalse((self.app / ".opencode/devkit").exists())
        out = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=str(self.app), stdout=subprocess.PIPE).stdout.decode()
        self.assertNotIn("devkit", out)
        self.assertNotIn("agents", out)

    def test_clean_project_gets_only_a_link(self):
        app = self.tmp / "clean"
        put(app / "a.py", "x = 1\n")
        put(app / ".opencode/devkit/memory/NOTES.md", "- старая заметка\n")        # прежняя установка внутри проекта
        put(app / ".opencode/devkit/kit.py", "")
        put(app / ".opencode/devkit/own_config", "")
        put(app / ".opencode/opencode.json", '{"instructions": [".opencode/devkit/memory/BRIEF.md"]}')
        subprocess.run(["git", "init", "-q"], cwd=str(app), check=True)
        for _ in range(2):      # второй запуск: обновление через готовую ссылку, без --cache
            cmd = [sys.executable, str(HERE / "install.py"), "--project", str(app), "--python", sys.executable]
            r = subprocess.run(cmd + (["--cache", str(self.tmp / "cache2")] if _ == 0 else []), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(r.returncode, 0, r.stdout.decode("utf-8", "replace"))
        base = next((self.tmp / "cache2").iterdir())
        self.assertEqual(os.path.realpath(str(app / ".opencode")), os.path.realpath(str(base / "opencode")))
        self.assertIn("старая заметка", (base / "devkit/memory/BRIEF.md").read_text(encoding="utf-8"))
        conf = json.loads((app / ".opencode/opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(len(conf["instructions"]), 1)
        self.assertNotIn("{{", (app / ".opencode/agents/dev.md").read_text(encoding="utf-8"))
        self.assertEqual(sorted(p.name for p in app.iterdir()), [".git", ".opencode", "a.py"])
        out = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=str(app), stdout=subprocess.PIPE).stdout.decode()
        self.assertEqual(out.strip(), "?? a.py")

    def test_existing_graph_is_found(self):
        self.assertIn("графа нет", self.good("graph"))
        put(self.app / "graphify-out/graph.json", "{}")
        try:
            self.assertIn("граф есть", self.good("graph"))
        finally:
            shutil.rmtree(str(self.app / "graphify-out"))

    def test_protocol(self):
        self.assertEqual(self.hello["protocolVersion"], "2025-06-18")
        names = [t["name"] for t in self.c.ask("tools/list")["tools"]]
        self.assertIn("brief", names)
        self.assertEqual(self.c.ask("no/such")["code"], -32601)
        self.assertIn("не хватает", self.fail_("outline"))
        self.assertIn("лишние", self.fail_("brief", x="1"))

    def test_brief(self):
        text = self.good("brief")
        for part in ("PyQt5", "innerlib: 1, папка пакетов", "Базовая операция", "ABC-3"):
            self.assertIn(part, text)

    def test_parallel_writes(self):
        code = ("import sys,threading;sys.path.insert(0,sys.argv[1]);import kit;bad=[];"
                "p=kit.SCRATCH/'race.txt'\n"
                "def w(i):\n"
                "    try:\n"
                "        for n in range(15):\n"
                "            kit.write(p, str(i)*2000)\n"
                "            try: open(str(p)).read()\n"
                "            except PermissionError: pass\n"      # важна запись, а не отказ самого читателя
                "    except Exception as e: bad.append(repr(e))\n"
                "t=[threading.Thread(target=w,args=(i,)) for i in range(4)]\n"
                "[x.start() for x in t];[x.join() for x in t];n=len(p.read_text());bad+=[n] if n!=2000 else [];print(bad);sys.exit(bool(bad))")
        kit = Path(self.conf["mcp"]["servers"]["devkit"]["command"][1]).parent
        r = subprocess.run([sys.executable, "-c", code, str(kit)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 0, r.stdout.decode("utf-8", "replace"))

    def test_style_and_branch(self):
        text = self.good("git_style")
        self.assertIn("тикет в начале (ABC-123): 100%", text)
        self.assertIn("язык: русский 100%", text)
        self.assertIn("скидка только для крупных", text)
        self.assertIn("- bugfix/ABC-7_empty_table", self.good("suggest_branch", kind="fix", summary="empty table", ticket="ABC-7"))
        self.assertIn("pustaya_tablitsa", self.good("suggest_branch", kind="fix", summary="пустая таблица"))

    def test_code_navigation(self):
        self.assertIn("calc.py:4", self.good("symbol", name="discount_total"))
        self.assertIn("load_orders", self.good("outline", path="window.py"))
        self.assertIn("run_step(self, a, b=1)", self.good("lib_api", module="innerlib"))
        self.assertIn("не найден", self.fail_("lib_api", module="nolib"))
        self.assertIn("вне проекта", self.fail_("outline", path="../x.py"))

    def test_check_qt(self):
        text = self.good("check", path="window.py")
        for part in ("super().__init__", "блокирует интерфейс", "lambda в цикле", "вызывает метод сразу"):
            self.assertIn(part, text)

    def test_quick_check_reports_only_new_problems(self):
        self.assertEqual(self.good("check", path="window.py", quick=True), "")      # старые ошибки не навязываем
        put(self.app / "window.py", WINDOW + "        time.sleep(1)\n")
        try:
            text = self.good("check", path="window.py", quick=True)
            self.assertEqual(len(text.splitlines()), 1, text)
            self.assertIn("блокирует интерфейс", text)
            put(self.app / "window.py", "def broken(:\n")
            self.assertIn("ОШИБКА window.py:1", self.good("check", path="window.py", quick=True))
        finally:
            put(self.app / "window.py", WINDOW)

    def test_strength_separates_weak_and_strong(self):
        before = (self.app / "calc.py").read_bytes()
        try:
            self.assertIn("ПРОШЛИ", self.good("run_tests", target="test_calc.py"))
            self.assertIn("СЛАБО", self.good("test_strength", path="calc.py", tests="test_calc.py"))
            put(self.app / "test_calc.py", STRONG)
            self.assertIn("ХОРОШО", self.good("test_strength", path="calc.py", tests="test_calc.py"))
            self.assertIn("не импортируют", self.good("test_strength", path="other.py", tests="test_calc.py"))
        finally:
            put(self.app / "test_calc.py", WEAK)
        self.assertEqual(before, (self.app / "calc.py").read_bytes())
        self.assertIn("запрещены", self.fail_("run_tests", target="--pdb"))

    def test_patterns_are_depersonalized(self):
        text = self.fail_("pattern_save", file="x.md", content="# Шаблон\n\ndiscount_total() и C:\\work\\secret, см. ABC-12, http://corp.local/x")
        for part in ("discount_total", "путь Windows", "ABC-12", "URL"):
            self.assertIn(part, text)
        self.good("pattern_save", file="base.md", content="## Отмена\n\nКласс <ИмяОперации> наследует BaseOperation и проверяет флаг.")
        saved = (self.app / "docs/patterns/base.md").read_text(encoding="utf-8")
        self.assertIn("Скелет операции", saved)
        self.assertIn("## Отмена", saved)
        self.fail_("pattern_save", file="../../calc.md", content="x" * 60)

    def test_rules_survive_update(self):
        rule = "Для каждого обработчика кнопки проверять повторный клик до завершения операции"
        self.assertIn("добавлено R1", self.good("rule_add", role="both", rule=rule, why="пропущен двойной запуск"))
        self.assertIn("похожее", self.good("rule_add", role="tester", rule=rule + ".", why="повторный промах"))
        self.good("remember", kind="fact", text="Настройки хранятся в ini")
        self.install()
        for role in ("tester", "reviewer"):
            text = (self.app / ".opencode/agents" / (role + ".md")).read_text(encoding="utf-8")
            self.assertEqual(text.count(rule), 1)
        self.assertIn("Настройки хранятся в ini", self.good("brief"))
        self.good("rule_remove", role="tester", number=1)
        self.assertIn("пока нет", self.good("rules", role="tester"))

    def test_init_command_and_saved_state(self):
        self.assertTrue((self.app / ".opencode/commands/init.md").is_file())
        self.assertTrue((self.app / ".opencode/commands/start.md").is_file())
        self.good("note_save", topic="build", summary="Сборка проекта", text="Запуск через pytest.")
        b = self.good("brief")
        self.assertIn("## Что уже сохранено", b)
        self.assertIn("1 (build)", b)
        self.assertIn("уже есть сохранённые данные", b)

    def test_new_tool_without_breaking_old(self):
        self.good("tool_new", name="hello", code=PLUGIN)
        self.assertIn("notifications/tools/list_changed", [n.get("method") for n in self.c.notes])
        self.assertEqual(self.good("hello_tool", name="Qt"), "привет, Qt")
        self.assertIn("восстановлено", self.fail_("tool_new", name="hello", code="import nosuchmodule_x\n"))
        self.assertIn("занято", self.fail_("tool_new", name="clash", code=PLUGIN.replace("hello_tool", "brief")))
        self.assertEqual(self.good("hello_tool"), "привет, мир")
        self.good("brief")


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace")
    unittest.main(verbosity=2)
