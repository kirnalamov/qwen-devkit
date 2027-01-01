"""Проверки devkit на временном проекте. Запуск: python -m unittest discover -s tests"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sh(cwd, *cmd):
    p = subprocess.run([str(c) for c in cmd], cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=300)
    return p.returncode, p.stdout.decode("utf-8", "replace")


class Devkit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="devkit-test-"))
        cls.project = cls.tmp / "proj"
        (cls.project / "core").mkdir(parents=True)
        (cls.project / "core" / "__init__.py").write_text("", encoding="utf-8")
        (cls.project / "core" / "store.py").write_text("class Store:\n    def save(self):\n        return 1\n", encoding="utf-8")
        (cls.project / "main.py").write_text("from core.store import Store\nStore().save()\n", encoding="utf-8")
        git = ("git", "-c", "user.name=t", "-c", "user.email=t@t")
        for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "one")):
            sh(cls.project, *git, *args)
        code, out = sh(cls.project, sys.executable, "-X", "utf8", ROOT / "install.py", "--project", cls.project,
                       "--cache", cls.tmp / "cache", "--tests", "manual")
        if code:
            raise RuntimeError(out)
        cls.base = next((cls.tmp / "cache").iterdir())

    @classmethod
    def tearDownClass(cls):
        link = cls.project / ".opencode"
        try:            # сначала только ссылку, чтобы не удалить то, на что она смотрит
            link.unlink()
        except OSError:
            try:
                link.rmdir()
            except OSError:
                pass
        shutil.rmtree(str(cls.tmp), ignore_errors=True)

    def kit(self, *args, ok=True):
        code, out = sh(self.project, sys.executable, "-X", "utf8", self.base / "devkit" / "kit.py", *args)
        self.assertEqual(code == 0, ok, out)
        return out

    def test_install_restricts_network(self):
        data = json.loads((self.project / ".opencode" / "opencode.json").read_text(encoding="utf-8"))
        denied = {(r["action"], r["resource"]) for r in data["permissions"] if r["effect"] == "deny"}
        self.assertIn(("webfetch", "*"), denied)
        self.assertIn(("shell", "pip install *"), denied)

    def test_graph_is_built_and_offline(self):
        self.kit("graph", "action=update")
        self.assertIn("core/store.py", (self.base / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
        page = (self.base / "graphify-out" / "viewer.html").read_text(encoding="utf-8")
        self.assertNotIn('src="http', page)
        self.assertFalse((self.base / "graphify-out" / "graph.html").exists())

    def test_native_page_works_offline(self):
        self.kit("graph", "action=update")
        page = self.base / "graphify-out" / "graph.html"
        page.write_text('<script src="https://unpkg.com/vis-network@9.1.6/standalone/umd/vis-network.min.js"\n'
                        '        integrity="sha384-x"\n        crossorigin="anonymous"></script>', encoding="utf-8")
        self.assertIn("Живой граф", self.kit("graph", "action=view"))
        self.assertEqual(page.read_text(encoding="utf-8").strip(), '<script src="vis-network.min.js"></script>')
        self.assertTrue((page.parent / "vis-network.min.js").exists())

    def test_public_endpoint_refused(self):
        self.kit("setup", "key=llm_url", "value=https://8.8.8.8/v1", ok=False)

    def test_manual_tests(self):
        self.assertIn("пользователь", self.kit("run_tests", ok=False))

    def test_notes_keep_text(self):
        self.kit("note_save", "topic=build", "summary=сборка", "text=первое")
        self.kit("note_save", "topic=build", "summary=сборка", "text=второе")
        text = self.kit("notes", "topic=build")
        self.assertIn("первое", text)
        self.assertIn("второе", text)

    def test_cleanup_keeps_knowledge(self):
        self.kit("remember", "kind=fact", "text=важный факт")
        (self.base / "tmp" / "draft.txt").write_text("x", encoding="utf-8")
        self.kit("cleanup", "confirm=true")
        self.assertFalse((self.base / "tmp" / "draft.txt").exists())
        self.assertIn("важный факт", (self.base / "devkit" / "memory" / "NOTES.md").read_text(encoding="utf-8"))

    def test_rollback(self):
        main, extra, fresh = self.project / "main.py", self.project / "mine.txt", self.project / "новый файл.py"
        main.write_text("# моя незакоммиченная правка\n", encoding="utf-8")
        extra.write_text("моё\n", encoding="utf-8")
        point = self.kit("checkpoint", "label=test").split()[2].rstrip(":")
        status = sh(self.project, "git", "status", "--porcelain")[1]
        main.write_text("сломано\n", encoding="utf-8")
        extra.unlink()
        fresh.write_text("x = 1\n", encoding="utf-8")
        self.kit("rollback", "point=" + point)
        self.assertTrue(fresh.exists(), "без confirm ничего не меняется")
        self.kit("rollback", "point=" + point, "confirm=true")
        self.assertEqual(main.read_text(encoding="utf-8"), "# моя незакоммиченная правка\n")
        self.assertEqual(extra.read_text(encoding="utf-8"), "моё\n")
        self.assertFalse(fresh.exists())
        self.assertEqual(sh(self.project, "git", "status", "--porcelain")[1], status)

    def test_toolsets(self):
        def listed():
            code = ("import sys;sys.path.insert(0,sys.argv[1]);import kit;kit.load_plugins();print(' '.join(kit.visible_tools()))")
            return sh(self.project, sys.executable, "-c", code, self.base / "devkit")[1].split()
        self.assertNotIn("design_variants", listed())
        self.kit("toolset", "group=design")
        self.assertIn("design_variants", listed())
        self.kit("toolset", "group=design", "on=false")

    def test_task_diagram(self):
        self.kit("uml_task", "name=save", "task=сохранение", "items=Store.save", "change=Store", "why=Store: пишет данные")
        page = (self.base / "tmp" / "diagrams" / "save.html").read_text(encoding="utf-8")
        for part in ("сохранение", "Как читать", "пишет данные", "меняется"):
            self.assertIn(part, page)

    def test_complex_diagram(self):
        code = ("class Worker:\n    done = object()\n\n\nclass Panel:\n    def __init__(self, worker: Worker):\n"
                "        self.worker = worker\n        self.worker.done.connect(self.show)\n\n    def show(self):\n        pass\n")
        (self.project / "panel.py").write_text(code, encoding="utf-8")
        try:
            self.kit("uml_task", "name=sig", "task=сигналы", "items=Panel", "change=Panel")
            page = (self.base / "tmp" / "diagrams" / "sig.html").read_text(encoding="utf-8")
        finally:
            (self.project / "panel.py").unlink()
        self.assertIn('["Panel", "Worker", "содержит"]', page)
        self.assertIn('["Worker", "Panel", "сигнал done"]', page)

    def test_design_spec(self):
        spec = {"variants": [{"name": "A", "idea": "x", "root": {"type": "column", "children": [
            {"type": "button", "text": "Пуск", "name": "width"}]}}]}
        self.kit("design_variants", "name=win", "spec=" + json.dumps(spec))
        self.kit("design_export", "name=win", "variant=A")
        code = (self.base / "design" / "win_ui_mockup.py").read_text(encoding="utf-8")
        compile(code, "mockup", "exec")
        self.assertNotIn("self.width =", code)


if __name__ == "__main__":
    unittest.main()
