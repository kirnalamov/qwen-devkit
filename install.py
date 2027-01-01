"""Установка devkit в проект. Интернет не нужен, Python 3.8+.

    python install.py                      спросит пути
    python install.py --project C:/work/app --venv C:/venvs/app --packages D:/tmp/pkgs --templates docs/patterns

Повторный запуск обновляет набор и сохраняет пути, память, выученные правила и свои инструменты.
"""
import argparse
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "payload"
BEGIN, END = "<!-- RULES:BEGIN -->", "<!-- RULES:END -->"
OLD_BRIEF = ".opencode/devkit/memory/BRIEF.md"
DEFAULT_CACHE = os.environ.get("SystemDrive", "C:") + "\\tmp_proj_cache" if os.name == "nt" else "~/tmp_proj_cache"


def ask(text, default=""):
    try:
        return input("%s%s: " % (text, " [%s]" % default if default else "")).strip().strip('"') or default
    except EOFError:
        return default


def stop(text):
    sys.exit("Остановлено: " + text)


def is_link(path):
    """Символическая ссылка или junction (в Python до 3.12 is_symlink junction не видит)."""
    here = os.path.join(os.path.realpath(str(path.parent)), path.name)
    return os.path.lexists(str(path)) and os.path.normcase(os.path.realpath(str(path))) != os.path.normcase(here)


def make_link(link, target):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))      # в отличие от symlink не требует прав администратора
    else:
        os.symlink(str(target), str(link), target_is_directory=True)


def venv_exe(path):
    for r in ("Scripts/python.exe", "bin/python"):
        if (Path(path) / r).is_file():
            return Path(path) / r
    return None


def poetry_venv(project):
    exe = shutil.which("poetry")
    if not exe or not (project / "pyproject.toml").exists():
        return ""
    try:
        r = subprocess.run([exe, "env", "info", "--path"], cwd=str(project), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
        path = r.stdout.decode("utf-8", "replace").strip()
        return path if r.returncode == 0 and path and venv_exe(path) else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def main():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Установка devkit для OpenCode 2.x")
    ap.add_argument("--project", help="корень проекта")
    ap.add_argument("--python", help="python.exe, которым запускать MCP-сервер")
    ap.add_argument("--venv", help="корень виртуального окружения Poetry")
    ap.add_argument("--packages", action="append", help="папка, где могут лежать пакеты (можно несколько раз)")
    ap.add_argument("--templates", help="папка с .md шаблонами")
    ap.add_argument("--cache", help="где хранить всё, что связано с ИИ (по умолчанию %s)" % DEFAULT_CACHE)
    ap.add_argument("--model", help="модель для агентов, провайдер/модель; без ключа берётся выбранная в чате")
    ap.add_argument("--tests", choices=("auto", "manual"), help="manual: тесты запускаете только вы")
    ap.add_argument("--force", action="store_true", help="заменить чужих агентов с именами dev, tester, reviewer (с копией)")
    a = ap.parse_args()
    talk = a.project is None

    project = Path(a.project or ask("Корень проекта", os.getcwd())).expanduser().resolve()
    if not project.is_dir():
        stop("нет папки %s" % project)
    if (project / "payload" / "devkit" / "kit.py").exists():
        stop("это папка самого набора, нужен корень вашего проекта")
    root = project / ".opencode"
    linked = is_link(root)
    if linked and not a.cache:
        base = Path(os.path.realpath(str(root))).parent     # проект уже установлен: берём прежнее место
        if not (base / "devkit" / "config.json").exists():
            stop(".opencode уже ссылка на %s, и это не devkit" % os.path.realpath(str(root)))
    else:
        cache = a.cache or (ask("Папка для всего, что связано с ИИ", DEFAULT_CACHE) if talk else DEFAULT_CACHE)
        tag = hashlib.sha1(os.path.normcase(str(project)).encode("utf-8")).hexdigest()[:6]
        base = Path(cache).expanduser().absolute() / ("%s-%s" % (project.name, tag))
        if project == base or project in base.parents:
            stop("папка кеша не должна быть внутри проекта")
        if linked and os.path.realpath(str(root)) != os.path.realpath(str(base / "opencode")):
            stop("проект уже подключён к %s. Чтобы сменить место, удалите ссылку .opencode" % os.path.realpath(str(root)))
    kit, old_kit = base / "devkit", root / "devkit"
    cfg = {"python": "", "venv": "", "packages": [], "templates": "", "packages_on_path": False}
    for known in (old_kit, kit):
        if (known / "config.json").exists():
            cfg.update(json.loads((known / "config.json").read_text(encoding="utf-8")))
    cfg["project"] = str(project)

    cfg["python"] = a.python or (ask("Путь к python.exe", cfg["python"] or sys.executable) if talk else cfg["python"] or sys.executable)
    guess = cfg["venv"] or poetry_venv(project)
    cfg["venv"] = a.venv or (ask("Папка виртуального окружения Poetry (пусто = нет)", guess) if talk else guess)
    if a.packages:
        cfg["packages"] = a.packages
    elif talk:
        cfg["packages"] = [p.strip() for p in ask("Папки с пакетами через ; (пусто = нет)", ";".join(cfg["packages"])).split(";") if p.strip()]
    cfg["templates"] = a.templates or (ask("Папка с .md шаблонами (пусто = нет)", cfg["templates"]) if talk else cfg["templates"])

    if a.tests:
        cfg["tests"] = a.tests
    elif talk:
        own = ask("Запускать тесты самому агенту? (да/нет)", "да" if cfg.get("tests") == "auto" else "нет")
        cfg["tests"] = "auto" if own.lower().startswith(("д", "y")) else "manual"

    if not Path(cfg["python"]).is_file():
        stop("нет файла %s" % cfg["python"])
    if cfg["venv"] and not venv_exe(cfg["venv"]):
        stop("в %s нет python: нужен корень окружения, внутри которого Scripts или bin" % cfg["venv"])
    for p in cfg["packages"]:
        if not Path(p).is_dir():
            stop("нет папки пакетов %s" % p)
    for key in ("python", "venv"):
        cfg[key] = str(Path(cfg[key]).absolute()) if cfg[key] else ""
    cfg["packages"] = [str(Path(p).absolute()) for p in cfg["packages"]]
    old = subprocess.run([cfg["python"], "-c", "import sys;sys.exit(sys.version_info < (3, 8))"], stdin=subprocess.DEVNULL)
    if old.returncode:
        stop("нужен Python 3.8 или новее: %s" % cfg["python"])

    # всё проверяем до первой записи
    oc, data = root / "opencode.json", {}
    if (root / "opencode.jsonc").exists():
        stop("найден .opencode/opencode.jsonc: переименуйте в opencode.json (без комментариев) или перенесите настройки")
    if oc.exists():
        try:
            data = json.loads(oc.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            stop(".opencode/opencode.json не читается как JSON (%s). Уберите комментарии и повторите" % e)
    made_config = not oc.exists() or (kit / "own_config").exists() or (old_kit / "own_config").exists()
    agents = sorted((SRC / "agents").glob("*.md"))
    foreign = [f.name for f in agents if (root / "agents" / f.name).exists()
               and BEGIN not in (root / "agents" / f.name).read_text(encoding="utf-8", errors="replace")]
    commands = sorted((SRC / "commands").glob("*.md"))
    if not (kit / "kit.py").exists() and not (old_kit / "kit.py").exists():
        foreign += ["commands/" + f.name for f in commands if (root / "commands" / f.name).exists()]
    if foreign and not a.force:
        stop("в проекте уже есть свои %s. Запустите с --force: они будут заменены, копии останутся в %s" % (", ".join(foreign), kit / "history"))

    # с этого места начинаем писать
    try:
        for d in ("tools", "memory", "history"):
            (kit / d).mkdir(parents=True, exist_ok=True)
        (base / "tmp").mkdir(exist_ok=True)
    except OSError as e:
        stop("не могу создать %s (%s). Укажите другое место: --cache D:\\tmp_proj_cache" % (base, e))
    if not linked and old_kit.is_dir():         # прежняя установка хранила всё в проекте: переносим
        for item in old_kit.rglob("*"):
            dest = kit / item.relative_to(old_kit)
            if item.is_file() and "__pycache__" not in item.parts and not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(item), str(dest))
        shutil.rmtree(str(old_kit))
    names = {"agents/" + f.name for f in agents} | {"commands/" + f.name for f in commands} | {"skills/mcp-tool/SKILL.md", "skills/ui-design/SKILL.md",
                                                              "plugins/devkit-check.js"}
    panels = sorted((SRC / "skills" / "ui-design" / "panels").iterdir())
    names |= {"skills/ui-design/panels/" + f.name for f in panels}
    if made_config:
        names.add("opencode.json")
    if not linked:
        store = base / "opencode"
        present = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} if root.is_dir() else set()
        if present <= names:                    # чужого в .opencode нет: убираем папку из проекта, оставляем ссылку
            for name in present:
                (store / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(root / name), str(store / name))
            if root.is_dir():
                shutil.rmtree(str(root))
            store.mkdir(exist_ok=True)
            try:
                make_link(root, store)
                linked = True
            except OSError as e:
                print("Ссылку создать не удалось (%s): агенты и настройки останутся в .opencode проекта." % e)
                shutil.copytree(str(store), str(root))
    place = lambda text: text.replace("{{CACHE}}", base.as_posix())

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")

    def save(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_text(encoding="utf-8", errors="replace") == text:
                return
            (kit / "history").mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(path), str(kit / "history" / ("%s.install.%s" % (stamp, path.name))))
        with open(str(path), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    for f in agents:
        text, dest = place(f.read_text(encoding="utf-8")), root / "agents" / f.name
        if dest.exists():
            prev = dest.read_text(encoding="utf-8", errors="replace")
            if BEGIN in prev and END in prev:       # выученные правила переживают обновление
                learned = prev.split(BEGIN, 1)[1].split(END, 1)[0]
                text = text.split(BEGIN)[0] + BEGIN + learned + END + text.split(END, 1)[1]
        if a.model:
            text = text.replace("\nmode:", "\nmodel: %s\nmode:" % a.model, 1)
        save(dest, text)
    for f in commands:
        save(root / "commands" / f.name, f.read_text(encoding="utf-8"))
    save(root / "skills" / "mcp-tool" / "SKILL.md", place((SRC / "skills" / "mcp-tool" / "SKILL.md").read_text(encoding="utf-8")))
    save(root / "skills" / "ui-design" / "SKILL.md", (SRC / "skills" / "ui-design" / "SKILL.md").read_text(encoding="utf-8"))
    for f in panels:                                          # правила и примеры панелей параметров
        dest = root / "skills" / "ui-design" / "panels" / f.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(f.read_bytes())
    for name in ("vis-network.min.js", "LICENSE-MIT"):        # чтобы граф graphify открывался без интернета
        (kit / name).write_bytes((SRC / "vendor" / name).read_bytes())
    save(root / "plugins" / "devkit-check.js", place((SRC / "plugins" / "devkit-check.js").read_text(encoding="utf-8")))
    for f in ("kit.py", "mcp_server.py", "graphview.py", "probe_qt.py", "probe_h5.py", "probe_trace.py", "webui.py", "designlib.py", "arch.py", "style_scan.py"):
        save(kit / f, (SRC / "devkit" / f).read_text(encoding="utf-8"))
    save(kit / "config.json", json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    if made_config:
        (kit / "own_config").write_text("", encoding="utf-8")

    data.setdefault("$schema", "https://opencode.ai/config.json")
    mcp = data.setdefault("mcp", {})
    mcp.setdefault("servers", {})["devkit"] = {
        "type": "local", "command": [cfg["python"], str(kit / "mcp_server.py")],
        "codemode": False, "timeout": {"startup": 30000, "execution": 600000}}
    brief = (kit / "memory" / "BRIEF.md").as_posix()
    data["instructions"] = [i for i in data.get("instructions", []) if i not in (OLD_BRIEF, brief)] + [brief]
    data.setdefault("default_agent", "dev")
    rules = data.setdefault("permissions", [])
    if isinstance(rules, list):     # агент не ставит программы и не ходит в интернет
        for action in ("webfetch", "websearch"):
            rule = {"action": action, "resource": "*", "effect": "deny"}
            if rule not in rules:
                rules.append(rule)
        for pattern in ("pip install *", "pip3 install *", "* -m pip install *", "* -m pip download *", "uv *", "winget *",
                        "choco *", "scoop *", "conda install *", "conda create *", "poetry add *", "poetry install *",
                        "poetry env use *", "npm install *", "msiexec *", "curl *", "wget *", "Invoke-WebRequest *", "iwr *", "Install-Package *", "Install-Module *"):
            rule = {"action": "shell", "resource": pattern, "effect": "deny"}
            if rule not in rules:
                rules.append(rule)
    save(oc, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    # личный набор не должен попасть в общий репозиторий: исключаем локально, без правки .gitignore
    r = subprocess.run(["git", "rev-parse", "--git-path", "info/exclude"], cwd=str(project), stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) if shutil.which("git") else None
    if r and r.returncode == 0:
        path = project / r.stdout.decode("utf-8").strip()
        lines = ["/.opencode"] if linked else ["/.opencode/" + n for n in sorted(names)]
        prefix = subprocess.run(["git", "rev-parse", "--show-prefix"], cwd=str(project), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE).stdout.decode("utf-8").strip()      # проект может быть подпапкой репозитория
        lines = ["/" + prefix + l[1:] for l in lines]
        text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        new = [l for l in lines if l not in text.splitlines()]
        if new:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(str(path), "a", encoding="utf-8", newline="\n") as f:
                f.write(("" if not text or text.endswith("\n") else "\n") + "\n".join(new) + "\n")

    done = subprocess.run([cfg["python"], str(kit / "kit.py"), "brief"], cwd=str(project), stdin=subprocess.DEVNULL)
    if done.returncode:
        stop("файлы установлены, но сводка не построилась, см. ошибку выше")
    print("\nГотово. Всё, что связано с ИИ, лежит в %s" % base)
    print("В проекте только ссылка .opencode, от git она скрыта." if linked else
          "В проекте уже была своя папка .opencode, поэтому агенты и настройки добавлены в неё, остальное вынесено.")
    if not made_config:
        print("Ваш .opencode/opencode.json дополнен, копия в %s. Если он в git, не коммитьте локальные пути." % (kit / "history"))
    print("\nПроверка настройки:", flush=True)
    subprocess.run([cfg["python"], str(kit / "kit.py"), "doctor"], cwd=str(project), stdin=subprocess.DEVNULL)
    opener = base / ("memory.cmd" if os.name == "nt" else "memory.sh")
    command = '"%s" "%s"' % (cfg["python"], kit / "webui.py")
    lines = ['@echo off', 'chcp 65001 >nul', command] if os.name == "nt" else ['#!/bin/sh', command]
    opener.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\nЧто помнит агент (веб-приложение): запустите %s" % opener)
    print("Откройте проект в OpenCode и напишите /start")


if __name__ == "__main__":
    main()
