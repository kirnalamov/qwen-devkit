"""devkit: офлайн-инструменты агента. Только стандартная библиотека, Python 3.8+.

Используется двумя способами:
  * через MCP-сервер (mcp_server.py), основной путь;
  * из консоли: python kit.py <инструмент> ключ=значение ...
"""
import ast
import datetime
import difflib
import html
import importlib.util
import inspect
import json
import os
import queue
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import tokenize
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent          # C:/tmp_proj_cache/<проект>/devkit
PROJECT = Path(json.loads((HERE / "config.json").read_text(encoding="utf-8"))["project"]).resolve()
AGENTS = PROJECT / ".opencode" / "agents"
SCRATCH = HERE.parent / "tmp"                   # всё временное здесь, а не в проекте
GRAPH = HERE.parent / "graphify-out"
MEMORY = HERE / "memory"
HISTORY = HERE / "history"
CUSTOM = HERE / "tools"
CONFIG = HERE / "config.json"
SKIP_DIRS = {".git", ".hg", ".svn", ".opencode", ".claude", ".idea", ".vscode", ".venv", "venv", "env",
             "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
             "graphify-out", "dist", "build", "site-packages"}
CYR = re.compile("[а-яё]", re.I)
WIN = os.name == "nt"

# ---------------------------------------------------------------- реестр

TOOLS = {}
CORE = set()
PLUGIN_ERRORS = {}
_TYPES = {str: "string", int: "integer", bool: "boolean"}


class KitError(Exception):
    """Понятная агенту ошибка: что не так и что делать."""


def tool(description, **params):
    """Регистрирует функцию как инструмент. params: описание каждого аргумента."""
    def wrap(func):
        name = func.__name__
        if name in CORE:
            raise KitError("имя %r занято встроенным инструментом, выберите другое" % name)
        props, required = {}, []
        for key, par in inspect.signature(func).parameters.items():
            props[key] = {"type": _TYPES.get(par.annotation, "string"), "description": params.get(key, "")}
            if par.default is inspect.Parameter.empty:
                required.append(key)
        TOOLS[name] = {"func": func, "description": description,
                       "schema": {"type": "object", "properties": props, "required": required}}
        return func
    return wrap


def call(name, args=None):
    if name not in TOOLS:
        raise KitError("нет инструмента %r. Есть: %s" % (name, ", ".join(sorted(TOOLS))))
    spec, args = TOOLS[name], dict(args or {})
    props = spec["schema"]["properties"]
    unknown = set(args) - set(props)
    if unknown:
        raise KitError("лишние аргументы: %s. Допустимы: %s" % (", ".join(sorted(unknown)), ", ".join(props) or "нет"))
    missing = [k for k in spec["schema"]["required"] if k not in args]
    if missing:
        raise KitError("не хватает аргументов: " + ", ".join(missing))
    for key, value in args.items():     # модели часто присылают "5" и "true" строками
        kind = props[key]["type"]
        if kind == "integer" and not isinstance(value, int):
            try:
                args[key] = int(value)
            except (TypeError, ValueError):
                raise KitError("%s должно быть целым числом" % key)
        elif kind == "boolean" and isinstance(value, str):
            args[key] = value.strip().lower() in ("1", "true", "yes", "да")
        elif kind == "string" and not isinstance(value, str):
            args[key] = "" if value is None else json.dumps(value, ensure_ascii=False)
    return str(spec["func"](**args))


# ---------------------------------------------------------------- утилиты

def config():
    base = {"python": "", "venv": "", "packages": [], "templates": "", "packages_on_path": False,
            "llm_url": "", "llm_model": "", "tests": "auto", "toolsets": [], "graphify": ""}
    if CONFIG.exists():
        base.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    return base


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("%s.tmp%d-%d" % (path.name, os.getpid(), threading.get_ident()))
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:         # Windows: файл в эту секунду читает OpenCode или антивирус
            if attempt == 19:
                tmp.unlink()
                raise
            time.sleep(0.1)


def backup(path):
    path = Path(path)
    if path.exists():
        HISTORY.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shutil.copy2(path, HISTORY / ("%s.%s" % (stamp, path.name)))


def read(path):
    """Читает исходник с учётом кодировки (в старых проектах бывает cp1251)."""
    try:
        with tokenize.open(str(path)) as f:
            return f.read()
    except (SyntaxError, UnicodeDecodeError):
        data = Path(path).read_bytes()
        try:
            return data.decode("cp1251")
        except UnicodeDecodeError:
            return data.decode("utf-8", "replace")
    except OSError:
        return ""


def clip(text, limit=6000):
    if len(text) <= limit:
        return text
    head = limit // 3
    return text[:head] + "\n... [вырезано %d символов] ...\n" % (len(text) - limit) + text[-(limit - head):]


def run(cmd, timeout=60, cwd=None, env=None):
    """Запуск без оболочки. Возвращает (код, вывод); код None означает таймаут."""
    full = dict(os.environ, PYTHONIOENCODING="utf-8")
    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "DEEPSEEK_API_KEY", "MOONSHOT_API_KEY",
                "AZURE_OPENAI_API_KEY"):
        full.pop(key, None)     # чтобы graphify сам не выбрал облачную модель
    full.update(env or {})
    extra = {} if WIN else {"start_new_session": True}
    try:
        # stdin закрыт обязательно: иначе дочерний процесс съест поток MCP
        p = subprocess.Popen([str(c) for c in cmd], cwd=str(cwd or PROJECT), env=full, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **extra)
    except OSError as e:
        return 127, "не удалось запустить %s: %s" % (cmd[0], e)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out.decode("utf-8", "replace").replace("\r\n", "\n")
    except subprocess.TimeoutExpired:
        if WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(p.pid, signal.SIGKILL)
        try:
            out, _ = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out = b""
        return None, out.decode("utf-8", "replace").replace("\r\n", "\n")


def git(*args):
    code, out = run(["git", "-c", "core.quotepath=off", "-c", "i18n.logOutputEncoding=utf-8"] + list(args), 30)
    return out.strip("\n") if code == 0 else ""


def venv_python(cfg=None):
    cfg = cfg or config()
    for base in (cfg["venv"], PROJECT / ".venv", PROJECT / "venv"):
        if base:
            for rel in ("Scripts/python.exe", "bin/python"):
                if (Path(base) / rel).exists():
                    return str(Path(base) / rel)
    return cfg["python"] or sys.executable


def test_env(root=None):
    cfg = config()
    root = Path(root or PROJECT)
    paths = [str(root)] + ([str(root / "src")] if (root / "src").is_dir() else [])
    if cfg["packages_on_path"]:
        paths += cfg["packages"]
    if os.environ.get("PYTHONPATH"):
        paths.append(os.environ["PYTHONPATH"])
    SCRATCH.mkdir(parents=True, exist_ok=True)
    return {"PYTHONPATH": os.pathsep.join(paths), "QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1",
            "TEMP": str(SCRATCH), "TMP": str(SCRATCH), "TMPDIR": str(SCRATCH)}


def py_files(limit=5000):
    out = []
    for base, dirs, files in os.walk(str(PROJECT)):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (Path(base) / d / "pyvenv.cfg").exists())
        for name in sorted(files):
            if name.endswith((".py", ".pyw")):
                out.append(Path(base) / name)
                if len(out) >= limit:
                    return out
    return out


_CACHE = {}


def parsed(path):
    """(текст, дерево) с кешем по времени изменения; дерево None при синтаксической ошибке."""
    try:
        st = os.stat(str(path))
    except OSError:
        return "", None
    key = (st.st_mtime_ns, st.st_size)
    hit = _CACHE.get(str(path))
    if hit and hit[0] == key:
        return hit[1], hit[2]
    text = read(path)
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        tree = None
    _CACHE[str(path)] = (key, text, tree)
    return text, tree


def rel(path):
    try:
        return Path(path).resolve().relative_to(PROJECT).as_posix()
    except ValueError:
        return str(path)


def inside(path):
    full = (PROJECT / path).resolve()
    if PROJECT not in full.parents:
        raise KitError("путь вне проекта: %s" % path)
    if not full.is_file():
        raise KitError("нет файла %s" % path)
    return full


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def signature(node, text):
    lines = text.splitlines()
    last = max(node.lineno, node.body[0].lineno - 1)
    sig = " ".join(l.strip() for l in lines[node.lineno - 1:last] if not l.strip().startswith("#"))
    return clip(sig, 220)


def first_doc(node):
    doc = ast.get_docstring(node) or ""
    return doc.strip().splitlines()[0][:120] if doc.strip() else ""


def describe(tree, text, private=False):
    out = []
    for node in tree.body:
        if isinstance(node, FUNCS + (ast.ClassDef,)):
            if node.name.startswith("_") and not private:
                continue
            doc = first_doc(node)
            out.append("%d: %s%s" % (node.lineno, signature(node, text), "  # " + doc if doc else ""))
            if isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, FUNCS) and (private or not sub.name.startswith("_") or sub.name == "__init__"):
                        doc = first_doc(sub)
                        out.append("  %d: %s%s" % (sub.lineno, signature(sub, text), "  # " + doc if doc else ""))
                    elif isinstance(sub, ast.Assign) and isinstance(sub.value, ast.Call) \
                            and dotted(sub.value.func).split(".")[-1] in ("pyqtSignal", "Signal"):
                        out.append("  %d: сигнал %s" % (sub.lineno, text.splitlines()[sub.lineno - 1].strip()))
    return out


# ---------------------------------------------------------------- git: стиль

COMMIT_KINDS = [
    ("conventional (feat: / fix(scope):)", re.compile(r"^[a-z]+(\([^)]+\))?!?: ")),
    ("тикет в начале (ABC-123)", re.compile(r"^\[?[A-Z][A-Z0-9]+-\d+\]?")),
    ("тег в скобках ([UI] ...)", re.compile(r"^\[(?![A-Z][A-Z0-9]*-\d)[^\]]+\]")),
    ("номер #123", re.compile(r"#\d+")),
]


def commit_style():
    raw = git("log", "--no-merges", "-n", "300", "--format=%s%x1f%b%x1e")
    items = [r.strip("\n").split("\x1f") for r in raw.split("\x1e") if r.strip()]
    subjects = [i[0].strip() for i in items if i[0].strip()]
    if not subjects:
        return ["Коммитов нет (или это не git-репозиторий): формат спросить у пользователя."], []
    n = len(subjects)
    out = ["Проанализировано коммитов: %d" % n]
    for title, rx in COMMIT_KINDS:
        hits = sum(1 for s in subjects if rx.search(s))
        if hits * 10 >= n:
            out.append("- %s: %d%%" % (title, 100 * hits // n))
    out.append("- язык: русский %d%%" % (100 * sum(1 for s in subjects if CYR.search(s)) // n))
    plain = [re.sub(r"^(\[?[A-Z][A-Z0-9]+-\d+\]?|\[[^\]]+\]|[a-z]+(\([^)]+\))?!?:)[\s:.-]*", "", s) for s in subjects]
    plain = [p for p in plain if p]
    if plain:
        out.append("- описание с заглавной буквы: %d%%" % (100 * sum(1 for p in plain if p[0].isupper()) // len(plain)))
    out.append("- точка в конце: %d%%" % (100 * sum(1 for s in subjects if s.endswith(".")) // n))
    out.append("- длина заголовка, медиана: %d" % statistics.median(len(s) for s in subjects))
    out.append("- с телом сообщения: %d%%" % (100 * sum(1 for i in items if len(i) > 1 and i[1].strip()) // n))
    return out, subjects[:10]


def branches():
    raw = git("for-each-ref", "--sort=-committerdate", "--format=%(refname)", "refs/heads", "refs/remotes")
    names = []
    for ref in raw.splitlines():
        name = ref[11:] if ref.startswith("refs/heads/") else "/".join(ref.split("/")[3:])
        if name and name != "HEAD" and name not in names:
            names.append(name)
    return names


def comment_style():
    docs, comments, funcs, typed = [], [], 0, 0
    files = [f for f in py_files() if not re.match(r"(ui_|.*_ui\.py|.*_rc\.py)", f.name)]
    step = max(1, len(files) // 150)
    for path in files[::step]:
        text, tree = parsed(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, FUNCS):
                funcs += 1
                typed += bool(node.returns or any(a.annotation for a in node.args.args))
                doc = ast.get_docstring(node)
                if doc:
                    docs.append((doc, rel(path), node.lineno))
        for no, line in enumerate(text.splitlines(), 1):
            m = re.match(r"\s*#\s?(\w.{5,})", line)
            if m and not re.match(r"(type:|noqa|pylint|-\*-)", m.group(1)):
                comments.append((m.group(1).strip(), rel(path), no))
    out = []
    if funcs:
        out.append("- функций с docstring: %d%%, с аннотациями типов: %d%%" % (100 * len(docs) // funcs, 100 * typed // funcs))
    if docs:
        kinds = Counter()
        for doc, _, _ in docs:
            kinds["Sphinx (:param x:)" if ":param" in doc or ":return" in doc else
                  "Google (Args:)" if re.search(r"^\s*(Args|Returns|Аргументы):", doc, re.M) else
                  "NumPy" if re.search(r"^\s*-{4,}", doc, re.M) else "простой текст"] += 1
        out.append("- формат docstring: " + ", ".join("%s %d%%" % (k, 100 * v // len(docs)) for k, v in kinds.most_common(3)))
        out.append("- docstring на русском: %d%%" % (100 * sum(1 for d in docs if CYR.search(d[0])) // len(docs)))
    if comments:
        out.append("- комментарии на русском: %d%%" % (100 * sum(1 for c in comments if CYR.search(c[0])) // len(comments)))
        out.append("- примеры комментариев:")
        out += ["    # %s  (%s:%d)" % (clip(c, 100), p, n) for c, p, n in comments[::max(1, len(comments) // 6)][:6]]
    return out or ["- комментариев и docstring почти нет: не добавлять лишних"]


@tool("Как в этом проекте пишут коммиты, ветки, комментарии и docstring. Вызвать ДО написания комментариев и сообщения коммита.")
def git_style():
    stats, examples = commit_style()
    out = ["## Коммиты"] + stats + (["Примеры последних:"] + ["    " + e for e in examples] if examples else [])
    names = branches()
    out += ["", "## Ветки", "Текущая: " + (git("branch", "--show-current") or "неизвестно")]
    out += ["    " + n for n in names[:15]]
    return "\n".join(out + ["", "## Комментарии в коде"] + comment_style())


KINDS = {"feature": ["feature", "feat", "features"], "fix": ["bugfix", "fix", "hotfix", "bug"],
         "refactor": ["refactor", "refactoring", "cleanup"], "perf": ["perf", "optimize", "optimization"],
         "test": ["test", "tests"], "docs": ["docs", "doc"]}
TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                    "a b v g d e e zh z i y k l m n o p r s t u f h ts ch sh sch _ y _ e yu ya".split()))


@tool("Предлагает имена ветки в стиле репозитория. Ветку не создаёт.",
      kind="feature, fix, refactor, perf, test или docs", summary="суть в 2-5 словах, лучше по-английски",
      ticket="номер задачи, если есть, например ABC-123")
def suggest_branch(kind: str, summary: str, ticket: str = ""):
    if kind not in KINDS:
        raise KitError("kind должен быть одним из: " + ", ".join(KINDS))
    names = branches()
    prefixes = Counter(n.split("/")[0] for n in names if "/" in n)
    known = [p for p in KINDS[kind] if p in prefixes]
    prefix = max(known, key=lambda p: prefixes[p]) if known else KINDS[kind][0]
    tails = " ".join(n.split("/")[-1] for n in names)
    sep = "_" if tails.count("_") > tails.count("-") else "-"
    slug = "".join(TRANSLIT.get(c, c).replace("_", "") if c in TRANSLIT else c for c in summary.lower())
    slug = sep.join(re.findall(r"[a-z0-9]+", slug)[:6])
    ticket = re.sub(r"[^\w#-]", "", ticket)
    if not slug and not ticket:
        raise KitError("пустое описание")
    body = sep.join(x for x in (ticket, slug) if x)
    uses_prefix = sum(prefixes.values()) * 2 >= len([n for n in names if n not in ("main", "master", "develop", "dev")])
    options = [prefix + "/" + body, body]
    if not uses_prefix:
        options.reverse()
    options = [o for o in options if o not in names]
    if not options:
        raise KitError("такие ветки уже есть, уточните summary")
    note = "префикс %r встречается в репозитории" % prefix if known else "такого префикса в репозитории нет, взят общепринятый"
    return "Варианты (первый лучше подходит):\n" + "\n".join("- " + o for o in options) + "\n(%s)" % note


# ---------------------------------------------------------------- библиотеки

def lib_roots():
    """[(метка, каталог)], где искать модули."""
    cfg, roots = config(), [("проект", PROJECT)]
    if (PROJECT / "src").is_dir():
        roots.append(("проект", PROJECT / "src"))
    prefix = Path(venv_python(cfg)).parent.parent
    sites = list(prefix.glob("lib/python*/site-packages")) + [prefix / "Lib" / "site-packages",
                                                             prefix.parent / "Lib" / "site-packages"]
    if WIN:     # python.exe вне venv лежит в корне установки
        sites.append(Path(venv_python(cfg)).parent / "Lib" / "site-packages")
    seen = set()
    for site in sites:
        if site.is_dir() and str(site.resolve()).lower() not in seen:
            seen.add(str(site.resolve()).lower())
            roots.append(("venv", site))
            for pth in site.glob("*.pth"):      # editable-установки
                for line in read(pth).splitlines():
                    if line.strip() and not line.startswith(("import ", "#")) and Path(line.strip()).is_dir():
                        roots.append(("editable", Path(line.strip())))
    for base in cfg["packages"]:
        base = Path(base)
        if base.is_dir():
            roots.append(("папка пакетов", base))
            roots += [("папка пакетов", d) for d in sorted(base.iterdir())[:300]
                      if d.is_dir() and not (d / "__init__.py").exists()]
    return roots


def wheels():
    return [w for base in config()["packages"] if Path(base).is_dir() for w in sorted(Path(base).glob("**/*.whl"))[:300]]


def locate(module, roots=None):
    parts = module.split(".")
    for label, root in roots or lib_roots():
        target = root.joinpath(*parts)
        for path in (target / "__init__.py", target.with_name(target.name + ".py")):
            if path.is_file():
                return label, path
        if target.is_dir() and any(target.glob("*.py")):
            return label, target
    return None, None


@tool("Публичное API модуля или библиотеки (классы, методы, сигналы, сигнатуры) без импорта. Ищет в проекте, venv, папке "
      "пакетов и .whl. Использовать для самописных библиотек вместо догадок.",
      module="имя модуля, например mylib или mylib.widgets")
def lib_api(module: str):
    if not re.match(r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)*$", module):
        raise KitError("ожидается имя модуля через точки")
    label, path = locate(module)
    if path is None:
        inner = module.replace(".", "/")
        for whl in wheels():
            try:
                with zipfile.ZipFile(str(whl)) as z:
                    names = z.namelist()
                    for cand in (inner + "/__init__.py", inner + ".py"):
                        if cand in names:
                            text = z.read(cand).decode("utf-8", "replace")
                            subs = [n for n in names if n.startswith(inner + "/") and n.endswith(".py")][:60]
                            return clip("%s: внутри %s (не установлен в venv?)\nМодули: %s\n%s" % (
                                module, whl, ", ".join(subs), "\n".join(describe(ast.parse(text), text))))
            except (zipfile.BadZipFile, SyntaxError, OSError):
                continue
        raise KitError("модуль %s не найден в проекте, venv и папке пакетов. Не выдумывай API: спроси пользователя, "
                       "где он лежит." % module)
    out = ["%s: %s (%s)" % (module, path, label)]
    folder = path if path.is_dir() else path.parent if path.name == "__init__.py" else None
    if path.is_file():
        text, tree = parsed(path)
        out += describe(tree, text) if tree else ["(файл не разбирается)"]
        if tree and folder:
            out += ["реэкспорт: %s из %s" % (", ".join(a.name for a in n.names), "." * n.level + (n.module or ""))
                    for n in tree.body if isinstance(n, ast.ImportFrom)]
    if folder:
        subs = sorted(p.stem if p.is_file() else p.name + "/" for p in folder.iterdir()
                      if (p.suffix == ".py" and p.name != "__init__.py") or (p / "__init__.py").is_file())
        out.append("Подмодули: " + (", ".join(subs) or "нет"))
    return clip("\n".join(out), 9000)


# ---------------------------------------------------------------- код проекта

@tool("Структура файла: классы, методы, сигналы, функции с номерами строк.", path="путь к .py от корня проекта")
def outline(path: str):
    text, tree = parsed(inside(path))
    if tree is None:
        raise KitError("файл не разбирается, запусти check")
    return clip("\n".join(describe(tree, text, private=True)) or "нет классов и функций", 9000)


@tool("Где определён и где используется символ. Вызвать перед изменением любой функции или класса.",
      name="имя функции, класса или метода")
def symbol(name: str):
    name = name.split(".")[-1].strip("() ")
    if not re.match(r"^\w+$", name):
        raise KitError("ожидается одно имя")
    defs, uses, rx = [], [], re.compile(r"\b%s\b" % re.escape(name))
    for path in py_files():
        text, tree = parsed(path)
        if name not in text:
            continue
        own = set()
        for node in ast.walk(tree) if tree else ():
            if isinstance(node, FUNCS + (ast.ClassDef,)) and node.name == name:
                own.add(node.lineno)
                defs.append("%s:%d  %s" % (rel(path), node.lineno, signature(node, text)))
        uses += ["%s:%d  %s" % (rel(path), no, line.strip()[:140]) for no, line in enumerate(text.splitlines(), 1)
                 if no not in own and rx.search(line)]
    for base, dirs, files in _walk():
        for f in files:
            if f.endswith((".cpp", ".cc", ".cxx", ".c", ".h", ".hpp")):
                path = Path(base) / f
                uses += ["%s:%d  %s" % (rel(path), no, line.strip()[:140])
                         for no, line in enumerate(read(path).splitlines(), 1) if rx.search(line)]
    if not defs and not uses:
        return "%s в проекте не найден. Может быть в библиотеке: lib_api." % name
    more = "\n... и ещё %d" % (len(uses) - 50) if len(uses) > 50 else ""
    return "Определения (%d):\n%s\n\nИспользования (%d):\n%s%s" % (
        len(defs), "\n".join(defs) or "нет", len(uses), "\n".join(uses[:50]) or "нет", more)


def graphify_cmd():
    own = config()["graphify"]
    if own and Path(own).is_file():
        return [own]
    folder = Path(venv_python()).parent
    for exe in (folder / "graphify.exe", folder / "graphify"):
        if exe.exists():
            return [str(exe)]
    found = shutil.which("graphify")
    return [found] if found else None


def graph_dir():
    """Свой граф в кеше, а если его нет, то готовый граф команды в проекте (только чтение)."""
    team = PROJECT / "graphify-out"
    return team if not (GRAPH / "graph.json").exists() and (team / "graph.json").exists() else GRAPH


def graph_state():
    graph = graph_dir() / "graph.json"
    cmd = graphify_cmd()
    if not graph.exists():
        return "графа нет, программа graphify %s" % ("установлена (можно построить: graph action=update)" if cmd else
                                                      "не найдена (graph action=update построит простой встроенный граф)")
    built = graph.stat().st_mtime
    stale = sum(1 for p in py_files() if p.stat().st_mtime > built + 1)
    return "граф есть, %s; изменённых после сборки файлов: %d; программа graphify %s" % (
        graph_origin(), stale, "доступна" if cmd else "не найдена (обновление встроенными средствами)")


def graph_commit():
    """Коммит, по которому построен граф: своя отметка, иначе поле самого graphify."""
    folder = graph_dir()
    for name in ("devkit_meta.json", "graph.json"):
        try:
            value = json.loads((folder / name).read_text(encoding="utf-8")).get("built_at_commit")
        except (OSError, ValueError, AttributeError):
            continue
        if value:
            return str(value)
    return ""


VERSION = "2.5"


def graph_outdated():
    """Почему граф пора перестроить; пустая строка, если он свежий."""
    graph_file = graph_dir() / "graph.json"
    if not graph_file.exists():
        return "графа ещё нет"
    try:
        made = json.loads((GRAPH / "devkit_meta.json").read_text(encoding="utf-8")).get("devkit")
    except (OSError, ValueError):
        made = None
    if made != VERSION:
        return "построен прежней версией devkit"
    if graph_commit() != git("rev-parse", "HEAD"):
        return "появились новые коммиты"
    built = graph_file.stat().st_mtime
    return "изменились файлы" if any(p.stat().st_mtime > built + 1 for p in py_files()) else ""


def graph_fresh():
    if graph_outdated():
        graph_update()


def graph_origin():
    built, head = graph_commit(), git("rev-parse", "HEAD")
    if not built:
        return "коммит сборки неизвестен"
    if built == head:
        return "построен по текущему коммиту %s" % built[:8]
    behind = git("rev-list", "--count", "%s..HEAD" % built)
    return "построен по коммиту %s, а HEAD %s%s: нужен graph action=update" % (
        built[:8], head[:8], " (новых коммитов: %s)" % behind if behind not in ("", "0") else "")


_GRAPH_LOCK = threading.Lock()
CPP = (".cpp", ".cc", ".cxx", ".c", ".h", ".hpp")


def builtin_graph():
    """Простой граф без graphify: файлы, классы, функции, импорты, include и вызовы по однозначным именам."""
    nodes, links, modules, defs, pending = [], [], {}, {}, []
    files = py_files()
    cpp = [Path(b) / f for b, _, names in _walk() for f in sorted(names) if f.endswith(CPP)][:3000]

    def node(key, label, path, line=1):
        nodes.append({"id": key, "label": label, "source_file": rel(path), "source_location": "L%d" % line})

    def link(a, b, relation):
        links.append({"source": a, "target": b, "relation": relation})

    for p in files + cpp:
        node(rel(p), p.name, p)
    for p in files:
        parts = rel(p).rsplit(".", 1)[0].split("/")
        parts = parts[:-1] if parts[-1] == "__init__" else parts
        for start in (0, 1) if parts[:1] == ["src"] else (0,):
            modules[".".join(parts[start:])] = rel(p)
    for p in files:
        _, tree = parsed(p)
        if tree is None:
            continue
        name = rel(p)
        package = name.split("/")[:-1]
        for n in ast.walk(tree):
            wanted = []
            if isinstance(n, ast.Import):
                wanted = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                head = package[:len(package) - n.level + 1] if n.level else []
                base = ".".join(head + ([n.module] if n.module else []))
                wanted = [("%s.%s" % (base, a.name)).strip(".") for a in n.names] + [base]
            for target in wanted:
                if target in modules and modules[target] != name:
                    link(name, modules[target], "imports")
                    if isinstance(n, ast.Import):
                        continue
                    break
        for top in tree.body:
            if not isinstance(top, FUNCS + (ast.ClassDef,)):
                continue
            items = [(top, top.name)]
            if isinstance(top, ast.ClassDef):
                items += [(s, "%s.%s" % (top.name, s.name)) for s in top.body if isinstance(s, FUNCS)]
            for item, label in items:
                key = "%s::%s" % (name, label)
                node(key, label, p, item.lineno)
                link(name, key, "contains")
                defs.setdefault(item.name, set()).add(key)
                if not isinstance(item, ast.ClassDef):
                    pending += [(key, dotted(c.func).split(".")[-1]) for c in ast.walk(item)
                                if isinstance(c, ast.Call) and dotted(c.func)]
    links += [{"source": a, "target": next(iter(defs[b])), "relation": "calls"}
              for a, b in dict.fromkeys(pending) if len(defs.get(b, ())) == 1 and a not in defs[b]]
    by_name = {}
    for p in cpp:
        by_name.setdefault(p.name, []).append(rel(p))
    for p in cpp:
        for inc in re.findall(r'(?m)^\s*#\s*include\s*"([^"]+)"', read(p)):
            hit = by_name.get(inc.rsplit("/", 1)[-1], [])
            if len(hit) == 1 and hit[0] != rel(p):
                link(rel(p), hit[0], "imports")
    unique = {(l["source"], l["target"], l["relation"]): l for l in links}
    write(GRAPH / "graph.json", json.dumps({"nodes": nodes, "links": list(unique.values()),
                                            "built_at_commit": git("rev-parse", "HEAD")}, ensure_ascii=False))
    return "Построен встроенный граф (graphify не установлен): узлов %d, связей %d" % (len(nodes), len(unique))


def native_page():
    """Родная страница graphify, переведённая на локальную копию библиотеки; None, если её нет."""
    page, lib = GRAPH / "graph.html", HERE / "vis-network.min.js"
    if not page.exists():
        return None
    text = page.read_text(encoding="utf-8")
    text = re.sub(r'<script\s+src="https?://[^"]*vis-network[^"]*"[^>]*>\s*</script>',
                  '<script src="vis-network.min.js"></script>', text)
    if not lib.exists() or re.search(r'<(script|link)\b[^>]*(src|href)="(https?:)?//', text):
        page.unlink()       # что-то всё ещё грузилось бы из интернета
        return None
    shutil.copy2(str(lib), str(GRAPH / lib.name))
    write(page, text)
    return page


def graph_view():
    source = graph_dir() / "graph.json"
    if not source.exists():
        raise KitError("графа ещё нет, вызови graph action=update")
    import graphview
    target = GRAPH / "viewer.html"
    commit = graph_commit()
    files, symbols = graphview.build(source, target, PROJECT.name,
                                     "коммит %s · файлов %d · символов %d" % (commit[:8] or "?", files_in(source), nodes_in(source)))
    native = native_page()
    first = "Живой граф graphify (интернет не нужен): %s\n" % native if native else \
        "Страницы graphify нет (%s).\n" % ("проект слишком большой для неё" if graphify_cmd() else "graphify не найден: setup key=graphify")
    return "%sОбзор по папкам и связности: %s\nФайлов %d, символов %d" % (first, target, files, symbols)


def nodes_in(source):
    return len(json.loads(source.read_text(encoding="utf-8")).get("nodes", []))


def files_in(source):
    return len({n.get("source_file") for n in json.loads(source.read_text(encoding="utf-8")).get("nodes", [])
                if n.get("source_file")})


def graph_update(force=False):
    cmd = graphify_cmd()
    with _GRAPH_LOCK:
        head = git("rev-parse", "HEAD")
        if not cmd:
            out = builtin_graph()
            write(GRAPH / "devkit_meta.json", json.dumps({"built_at_commit": head, "devkit": VERSION}) + "\n")
            return out + "\n" + graph_view()
        code, out = run(cmd + ["update", "."] + (["--force"] if force else []), 280, env={"GRAPHIFY_OUT": str(GRAPH)})
        if code != 0:
            raise KitError("graphify завершился с кодом %s:\n%s" % (code, clip(out, 2000)))
        # отметку ставим, только если граф действительно переписан или код не терялся
        if "Refusing to overwrite" in out:
            raise KitError("новый граф меньше прежнего (удаляли код?), старый сохранён. Если так и должно быть: "
                           "graph action=update text=force\n" + clip(out, 800))
        # без изменений graphify не переписывает пропавшую страницу: тогда пересобрать принудительно
        if not (GRAPH / "graph.html").exists() and nodes_in(GRAPH / "graph.json") <= 5000:
            run(cmd + ["update", ".", "--force"], 280, env={"GRAPHIFY_OUT": str(GRAPH)})
        write(GRAPH / "devkit_meta.json", json.dumps({"built_at_commit": head, "devkit": VERSION, "built": datetime.datetime.now()
                                                      .isoformat(timespec="seconds")}) + "\n")
        return clip(out, 2000) + "\n" + graph_view()


def graph_refresh():
    """При запуске: если после сборки появились коммиты, обновить граф (локально, без LLM)."""
    if (GRAPH / "graph.json").exists() and graph_outdated():
        graph_update()
        return True
    return False


def private_url(url):
    """True, только если адрес ведёт на этот компьютер или во внутреннюю сеть."""
    import ipaddress
    import socket
    import urllib.parse
    host = urllib.parse.urlparse(url).hostname
    try:
        found = {ipaddress.ip_address(i[4][0].split("%")[0]) for i in socket.getaddrinfo(host, None)}
    except (OSError, ValueError, TypeError, UnicodeError):
        return False
    return bool(found) and all(a.is_private or a.is_loopback for a in found)


def check_private(url):
    if not private_url(url):
        raise KitError("адрес %s ведёт в открытый интернет (или не находится): туда ничего не отправляю. "
                       "Нужен эндпоинт на этом компьютере или во внутренней сети." % url)


def graph_label():
    cfg, cmd = config(), graphify_cmd()
    if not cfg.get("llm_url") or not cfg.get("llm_model"):
        raise KitError("не задан эндпоинт чата. Спроси адрес и модель и вызови setup key=llm_url, затем setup key=llm_model")
    check_private(cfg["llm_url"])
    import urllib.parse
    host = urllib.parse.urlparse(cfg["llm_url"]).hostname
    env = {"NO_PROXY": host, "no_proxy": host, "GRAPHIFY_OUT": str(GRAPH), "OPENAI_BASE_URL": cfg["llm_url"], "OPENAI_MODEL": cfg["llm_model"],
           "GRAPHIFY_OPENAI_MODEL": cfg["llm_model"], "OPENAI_API_KEY": os.environ.get("OPENAI_API_KEY") or "local"}
    with _GRAPH_LOCK:
        code, out = run(cmd + ["label", ".", "--backend=openai", "--max-concurrency=1", "--batch-size=40"], 560, env=env)
    if code != 0:
        raise KitError("graphify label завершился с кодом %s:\n%s" % (code, clip(out, 2000)))
    return clip(out, 3000) + "\n" + graph_view()


@tool("Граф знаний graphify: проверить наличие, спросить, обновить.",
      action="status, query, explain, path, update (строит граф локально, без LLM), view (красивый HTML) или "
             "label (названия групп через эндпоинт чата из настроек)",
      text="вопрос для query, имя узла для explain, первый узел для path", target="второй узел для path")
def graph(action: str = "status", text: str = "", target: str = ""):
    if action == "status":
        return graph_state()
    if action == "view":
        graph_fresh()
        return graph_view()
    if action == "update":
        return graph_update(force=text == "force")
    cmd = graphify_cmd()
    if not cmd:
        raise KitError("graphify не установлен, сам его не ставь. Есть graph action=update и view (встроенный граф), "
                       "для вопросов по коду symbol, outline и lib_api.")
    if action == "label":
        return graph_label()
    elif action in ("query", "explain", "path"):
        graph_fresh()
        if not text or text.startswith("-") or target.startswith("-") or (action == "path" and not target):
            raise KitError("нужен text" + (" и target" if action == "path" else ""))
        code, out = run(cmd + [action, text] + ([target] if action == "path" else []), 60,
                        env={"GRAPHIFY_OUT": str(graph_dir())})
    else:
        raise KitError("action: status, query, explain, path, update, view, label")
    if code != 0:
        raise KitError("graphify завершился с кодом %s:\n%s" % (code, clip(out, 2000)))
    return clip(out, 8000)


# ---------------------------------------------------------------- архитектура, стиль, схемы

DIAGRAMS = HERE.parent / "tmp" / "diagrams"


@tool("Где нарушено high cohesion / low coupling: папки с низкой связностью и высоким зацеплением, циклы, классы, "
      "распадающиеся на части. Вызывать перед добавлением нового класса или модуля.", folder="ограничить папкой")
def arch_metrics(folder: str = ""):
    import arch
    graph_fresh()
    data = json.loads((graph_dir() / "graph.json").read_text(encoding="utf-8"))
    where = {n["id"]: (n.get("source_file") or "").replace("\\", "/") for n in data["nodes"]}
    links = [(where.get(e["source"]), where.get(e["target"])) for e in data.get("links", data.get("edges", []))
             if e.get("relation") != "contains"]
    files = sorted({f for f in where.values() if f})
    rows = arch.metrics(files, [(a, b) for a, b in links if a and b and a != b])
    rows = [r for r in rows if r["folder"].startswith(folder.strip("/"))] if folder else rows
    rows.sort(key=lambda r: (not arch.bad(r), r["cohesion"], -r["out"]))
    out = ["Цель: внутри модуля связи плотные (cohesion ближе к 1), наружу мало (in/out меньше).",
           "папка | файлов | cohesion | зависит от | зависят | циклы"]
    out += ["%s%s | %d | %.2f | %d | %d | %s" % ("!! " if arch.bad(r) else "", r["folder"], r["files"], r["cohesion"],
                                                 r["out"], r["in"], ", ".join(r["cycles"]) or "-") for r in rows[:25]]
    split = []
    for path in py_files():
        _, tree = parsed(path)
        for node in (tree.body if tree else ()):
            if isinstance(node, ast.ClassDef) and rel(path).startswith(folder):
                parts = [p for p in arch.lcom(node) if len(p) > 1]
                if len(parts) > 1:
                    split.append("%s:%d %s: %s" % (rel(path), node.lineno, node.name,
                                                   " / ".join(", ".join(p[:4]) for p in parts[:4])))
    out += ["", "Классы из не связанных частей (кандидаты на разделение):"] + (split[:20] or ["нет"])
    return "\n".join(out)


@tool("Оформление приложения: цвета, шрифты, отступы, свои виджеты. Вызвать ДО макетов и нового интерфейса.")
def app_style():
    import style_scan
    files = [(rel(p), read(p)) for p in py_files()]
    files += [(rel(Path(b) / f), read(Path(b) / f)) for b, _, names in _walk() for f in names if f.endswith((".qss", ".ui"))][:300]
    return clip(style_scan.scan(files), 7000)


def code_items():
    """Классы (и вложенные) и функции верхнего уровня: имя -> [(файл, узел)]."""
    found = {}
    for path in py_files():
        _, tree = parsed(path)
        if tree:
            nested = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n not in tree.body]
            for node in list(tree.body) + nested:
                if isinstance(node, FUNCS + (ast.ClassDef,)):
                    found.setdefault(node.name, []).append((rel(path), node))
    return found


def type_name(node):
    """Имя класса из аннотации или вызова: B, mod.B, "B", Optional[B]."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Subscript):
        node = getattr(node.slice, "value", node.slice)     # .value: Python 3.8
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.split(".")[-1]
    return dotted(node).split(".")[-1] if node is not None else ""


def attr_types(node):
    """self.x -> имя класса: по self.x = B(), аннотации и аннотированному параметру."""
    types = {}
    for fn in [f for f in node.body if isinstance(f, FUNCS)]:
        args = {a.arg: type_name(a.annotation) for a in fn.args.args + fn.args.kwonlyargs if a.annotation}
        for n in ast.walk(fn):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, ast.AnnAssign) else []
            for target in targets:
                name = dotted(target)
                if name.startswith("self.") and name.count(".") == 1:
                    value = n.value
                    kind = type_name(n.annotation) if isinstance(n, ast.AnnAssign) else \
                        args.get(value.id, "") if isinstance(value, ast.Name) else \
                        type_name(value) if isinstance(value, ast.Call) else ""
                    if kind:
                        types[name[5:]] = kind
    return types


def signal_links(node, types):
    """self.x.sig.connect(self.y): сигнал класса x приходит в этот класс."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "connect":
            parts = dotted(n.func.value).split(".")
            if len(parts) == 3 and parts[0] == "self" and parts[1] in types:
                out.append((types[parts[1]], parts[2]))
    return out


def refs(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | \
           {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load)}


@tool("Схема задачи для человека: только важные классы и функции, их связи и пояснения. Вызвать после того, как "
      "пользователь описал задачу: сначала найди отправные имена (graph action=query, symbol), потом вызови.",
      name="имя схемы латиницей", task="задача словами пользователя",
      items="через запятую классы и функции, с которых начинается задача; Класс.метод тоже можно",
      change="что из них будет меняться, через запятую",
      why="пояснения простыми словами, строками вида Имя: зачем участвует и что в нём изменится",
      neighbors="false: не добавлять ближайших соседей")
def uml_task(name: str, task: str, items: str, change: str = "", why: str = "", neighbors: bool = True):
    import arch
    if not re.match(r"^[a-z][a-z0-9_-]{0,40}$", name):
        raise KitError("name: латиница, цифры, - и _")
    short = lambda text: list(dict.fromkeys(c.strip().split(".")[0].strip("() ") for c in text.split(",") if c.strip()))
    wanted, changed = short(items), short(change)
    index = code_items()
    wanted += [c for c in changed if c not in wanted]
    missing = [c for c in wanted if c not in index]
    if missing:
        raise KitError("не нашёл среди классов и функций Python: %s. Проверь через symbol (C++ опиши текстом)." % ", ".join(missing))
    if not 1 <= len(wanted) <= 40:
        raise KitError("от 1 до 40 имён: только важные для задачи, большую задачу раздели на несколько схем")
    seeds, total = list(wanted), 0
    if neighbors:
        unique = {n for n, found in index.items() if len(found) == 1 and n != "main"}
        near = [r for s in seeds for r in sorted(refs(index[s][0][1]) & unique)]      # что используют отправные
        near += [n for n in sorted(unique) if refs(index[n][0][1]) & set(seeds)]      # кто использует их
        near = [n for n in dict.fromkeys(near) if n not in wanted]
        total = len(near)
        wanted += near[:max(0, 25 - len(wanted))]
    notes_ = dict((k.strip(), v.strip()) for k, v in (l.split(":", 1) for l in why.splitlines() if ":" in l))
    boxes, rows = [], []
    for item in wanted:
        path, node = index[item][0]
        if isinstance(node, ast.ClassDef):
            methods = [m.name + "()" for m in node.body if isinstance(m, FUNCS)]
            attrs = sorted({n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
                            and isinstance(n.value, ast.Name) and n.value.id == "self"})
            kind = "класс"
        else:
            methods, attrs, kind = ["(%s)" % ", ".join(a.arg for a in node.args.args)], [], "функция"
        boxes.append({"name": item, "file": path, "attrs": attrs, "methods": methods, "focus": item in changed})
        role = "меняется" if item in changed else "из задачи" if item in seeds else "сосед"
        rows.append((item, kind, "%s:%d" % (path, node.lineno), role, notes_.get(item) or first_doc(node) or "-"))
    edges = []
    for a in wanted:
        node = index[a][0][1]
        used = refs(node)
        bases = {dotted(b).split(".")[-1] for b in getattr(node, "bases", [])}
        types = attr_types(node) if isinstance(node, ast.ClassDef) else {}
        owned = set(types.values())
        for b in wanted:
            if a != b and (b in used or b in bases or b in owned):
                edges.append((a, b, "наследует" if b in bases else "содержит" if b in owned else "использует"))
        for emitter, signal_ in signal_links(node, types):
            if emitter in wanted and emitter != a:
                edges.append((emitter, a, "сигнал " + signal_))
    path = DIAGRAMS / (name + ".html")
    write(path, arch.uml(task.strip() or name, boxes, edges, rows))
    skipped = max(0, total - (len(wanted) - len(seeds)))
    return ("Схема задачи: %s\nДай пользователю этот путь и коротко объясни словами, дождись «понятно» или правок.\n%s%s"
            "Удалять только по просьбе: cleanup confirm=true." % (
                path, "" if why else "Пояснений нет: вызови ещё раз с why, чтобы человек понял схему.\n",
                "Не поместилось соседей: %d.\n" % skipped if skipped else ""))


@tool("Удаляет ТОЛЬКО временное: схемы задач и черновики. База знаний, шаблоны, правила, граф и история не трогаются. "
      "Вызывать лишь когда пользователь проверил работу и сам попросил.", confirm="true после просьбы пользователя")
def cleanup(confirm: bool = False):
    found = [p for p in SCRATCH.rglob("*") if p.is_file()] if SCRATCH.is_dir() else []
    if not confirm:
        return "Будет удалено временных файлов: %d (из %s). Нужна просьба пользователя, затем confirm=true." % (len(found), SCRATCH)
    shutil.rmtree(str(SCRATCH), ignore_errors=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    return "Удалено временных файлов: %d. Знания, шаблоны и правила на месте." % len(found)


# ---------------------------------------------------------------- проверки

def changed_files():
    """Изменённые и новые файлы относительно HEAD, пути от корня проекта."""
    names = git("diff", "--name-only", "--relative", "HEAD").splitlines()
    names += git("ls-files", "--others", "--exclude-standard").splitlines()
    return [n for n in dict.fromkeys(names) if n and (PROJECT / n).is_file() and not n.startswith(".opencode")]


def changed_lines(path):
    lines = set()
    for m in re.finditer(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", git("diff", "-U0", "HEAD", "--", path), re.M):
        lines.update(range(int(m.group(1)), int(m.group(1)) + int(m.group(2) or 1)))
    return lines


BLOCKING = re.compile(r"^(time\.sleep|requests\.\w+|subprocess\.(run|call|check_output|check_call)|urllib\.request\.urlopen)$")


def qt_lint(tree, text):
    """Типичные ошибки PyQt/PySide и Python, которые линтеры обычно не видят."""
    out = []
    qt6 = bool(re.search(r"\b(PyQt6|PySide6)\b", text))
    has_qt = bool(re.search(r"\b(PyQt[456]|PySide[26]?|qtpy)\b", text))
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                out.append((node.lineno, "голый except: перехватывает и KeyboardInterrupt, указать тип"))
            elif len(node.body) == 1 and isinstance(node.body[0], ast.Pass) and dotted(node.type) == "Exception":
                out.append((node.lineno, "except Exception: pass скрывает ошибки"))
        elif isinstance(node, FUNCS):
            for d in node.args.defaults + [d for d in node.args.kw_defaults if d]:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    out.append((node.lineno, "изменяемое значение по умолчанию в %s()" % node.name))
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            loop = {n.id for n in ast.walk(node.target) if isinstance(n, ast.Name)}
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "connect":
                    for arg in sub.args:
                        if isinstance(arg, ast.Lambda):
                            used = {n.id for n in ast.walk(arg.body) if isinstance(n, ast.Name)}
                            bound = {a.arg for a in arg.args.args + arg.args.kwonlyargs}
                            for var in sorted((used & loop) - bound):
                                out.append((sub.lineno, "lambda в цикле захватит последнее значение %s: писать lambda *_, %s=%s: ..." % (var, var, var)))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "connect" and node.args and isinstance(node.args[0], ast.Call) \
                    and dotted(node.args[0].func).startswith("self."):
                out.append((node.lineno, "connect(self.метод()) вызывает метод сразу: убрать скобки"))
            elif qt6 and node.func.attr == "exec_":
                out.append((node.lineno, "exec_() нет в PyQt6: использовать exec()"))
        elif isinstance(node, ast.ClassDef) and has_qt:
            bases = [dotted(b).split(".")[-1] for b in node.bases]
            if not any(re.match(r"Q[A-Z]", b) for b in bases):
                continue
            worker = any(b in ("QThread", "QRunnable") for b in bases)
            for fn in node.body:
                if not isinstance(fn, FUNCS):
                    continue
                calls = [c for c in ast.walk(fn) if isinstance(c, ast.Call)]
                if fn.name == "__init__" and not any(
                        isinstance(c.func, ast.Attribute) and c.func.attr in ("__init__", "setupUi") and
                        (c.func.attr == "__init__") for c in calls):
                    out.append((fn.lineno, "%s.__init__ не вызывает super().__init__(): Qt-объект не создан" % node.name))
                if not worker:
                    out += [(c.lineno, "%s в %s.%s блокирует интерфейс: вынести в поток" % (dotted(c.func), node.name, fn.name))
                            for c in calls if BLOCKING.match(dotted(c.func))]
    return sorted(set(out))


def quick_check(name):
    text = read(PROJECT / name)
    try:
        found = qt_lint(ast.parse(text), text)
    except (SyntaxError, ValueError) as e:
        return "ОШИБКА %s:%s %s" % (name, getattr(e, "lineno", "?"), e)
    if git("ls-files", "--", name):         # старые проблемы файла не приписываем текущей правке
        lines = changed_lines(name)
        found = [f for f in found if f[0] in lines]
    return "\n".join("%s:%d %s" % (name, no, msg) for no, msg in found)


@tool("Статическая проверка: синтаксис, типичные ошибки Qt, плюс ruff/flake8/mypy, если они есть в venv.",
      path="файл от корня проекта; пусто = все изменённые файлы",
      quick="true: только встроенные проверки изменённых строк, без ошибок ответ пустой (для автопроверки)")
def check(path: str = "", quick: bool = False):
    files = [rel(inside(path))] if path else [f for f in changed_files() if f.endswith((".py", ".pyw"))]
    if quick:
        return "\n".join(quick_check(name) for name in files).strip()
    if not files:
        return "Изменённых .py файлов нет (или это не git-репозиторий: передай path)."
    out = ["Файлы: " + ", ".join(files)]
    for name in files:
        text = read(PROJECT / name)
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError) as e:
            out.append("ОШИБКА %s:%s %s" % (name, getattr(e, "lineno", "?"), e))
            continue
        out += ["%s:%d %s" % (name, no, msg) for no, msg in qt_lint(tree, text)]
    py, ran = venv_python(), []
    for module, args in (("ruff", ["check", "--no-cache", "--output-format=concise"]), ("flake8", []),
                         ("mypy", ["--no-error-summary", "--cache-dir", os.devnull])):
        if module == "flake8" and "ruff" in ran:
            continue
        if module == "mypy" and not ((PROJECT / "mypy.ini").exists() or "[tool.mypy]" in read(PROJECT / "pyproject.toml")
                                     or "[mypy" in read(PROJECT / "setup.cfg")):
            continue        # без настроек в проекте mypy даст только шум
        if run([py, "-c", "import importlib.util,sys;sys.exit(importlib.util.find_spec(%r) is None)" % module], 20)[0]:
            continue
        ran.append(module)
        code, text = run([py, "-m", module] + args + files, 120)
        out.append("%s: %s" % (module, "чисто" if code == 0 else "таймаут" if code is None else "\n" + clip(text, 3000)))
    out.append("Внешние линтеры: " + (", ".join(ran) or "в venv не найдены, выполнены только встроенные проверки"))
    return "\n".join(out)


def test_cmd(target="", quick=False):
    py = venv_python()
    if run([py, "-c", "import pytest"], 30)[0] == 0:
        return [py, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"] + (["-x"] if quick else []) + target.split()
    if target:
        name = target.split("::")[0]
        return [py, "-m", "unittest", re.sub(r"\.py$", "", name).replace("\\", "/").replace("/", ".")]
    start = "tests" if (PROJECT / "tests").is_dir() else "."
    return [py, "-m", "unittest", "discover", "-s", start] + (["-t", "."] if (PROJECT / start / "__init__.py").exists() else [])


def manual_guard():
    if config()["tests"] == "manual":
        raise KitError("тесты запускает пользователь сам. Не запускай их в обход и не повторяй вызов; дай ему команду: "
                       "%s. Если он просит запускать тебя: setup key=tests value=auto" % " ".join(test_cmd()))


def bad_target(target):
    return any(t.startswith("-") for t in target.split())


@tool("Запускает тесты в venv проекта (pytest, иначе unittest), окна Qt не показываются.",
      target="файл или файл::тест; пусто = все тесты", timeout="секунд, по умолчанию 300")
def run_tests(target: str = "", timeout: int = 300):
    manual_guard()
    if bad_target(target):
        raise KitError("ключи командной строки в target запрещены, только пути к тестам")
    cmd = test_cmd(target)
    began = time.time()
    code, out = run(cmd, max(5, min(timeout, 580)), env=test_env())
    verdict = "ТАЙМАУТ: тест завис (модальный диалог, exec() или бесконечный цикл?)" if code is None else \
        "ПРОШЛИ" if code == 0 else "ТЕСТЫ НЕ НАЙДЕНЫ" if code == 5 or "Ran 0 tests" in out else "УПАЛИ (код %s)" % code
    hints = []
    for mod in sorted(set(re.findall(r"No module named '([\w.]+)'", out))):
        label, path = locate(mod.split(".")[0], [r for r in lib_roots() if r[0] == "папка пакетов"])
        whl = [w.name for w in wheels() if w.name.lower().startswith(mod.split(".")[0].lower())]
        if path:
            hints.append("%s лежит в папке пакетов (%s): можно включить setup key=packages_on_path value=true" % (mod, path))
        elif whl:
            hints.append("%s есть как wheel: %s. Предложи пользователю поставить его офлайн (pip install --no-index)" % (mod, whl[0]))
        else:
            hints.append("%s не найден ни в venv, ни в папке пакетов: спроси пользователя" % mod)
    return "%s за %.1f с\nКоманда: %s\n%s%s" % (verdict, time.time() - began, " ".join(cmd), clip(out),
                                               "\nПодсказки:\n- " + "\n- ".join(hints) if hints else "")


SWAPS = {ast.Lt: ("<", "<="), ast.LtE: ("<=", "<"), ast.Gt: (">", ">="), ast.GtE: (">=", ">"), ast.Eq: ("==", "!="),
         ast.NotEq: ("!=", "=="), ast.In: ("in", "not in"), ast.Is: ("is", "is not"),
         ast.And: ("and", "or"), ast.Or: ("or", "and"), ast.Add: ("+", "-"), ast.Sub: ("-", "+"), ast.Mult: ("*", "+")}


def mutants(text):
    """[(строка, описание, новый текст)]: по одной маленькой поломке."""
    raw = text.encode("utf-8")
    starts = [0]
    for line in raw.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    begin = lambda n: starts[n.lineno - 1] + n.col_offset
    end = lambda n: starts[n.end_lineno - 1] + n.end_col_offset
    out = []

    def swap(a, b, op, lineno):
        if type(op) not in SWAPS:
            return
        old, new = SWAPS[type(op)]
        gap = raw[a:b]
        word = (rb"\b%s\b" if old.isalpha() else rb"%s") % re.escape(old.encode())
        m = re.search(word, gap)
        if m and b"#" not in gap:
            out.append((lineno, "%s -> %s" % (old, new), raw[:a + m.start()] + new.encode() + raw[a + m.end():]))

    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Compare):
            swap(end(node.left), begin(node.comparators[0]), node.ops[0], node.lineno)
        elif isinstance(node, ast.BoolOp):
            swap(end(node.values[0]), begin(node.values[1]), node.op, node.lineno)
        elif isinstance(node, ast.BinOp) and not isinstance(node.left, (ast.Constant, ast.JoinedStr)):
            swap(end(node.left), begin(node.right), node.op, node.lineno)
        elif isinstance(node, ast.Return) and node.value is not None and not (
                isinstance(node.value, ast.Constant) and node.value.value is None):
            out.append((node.lineno, "return ... -> return None", raw[:begin(node.value)] + b"None" + raw[end(node.value):]))
        elif isinstance(node, ast.If):
            out.append((node.lineno, "условие if -> not (...)", raw[:begin(node.test)] + b"(not (" + raw[begin(node.test):end(node.test)]
                        + b"))" + raw[end(node.test):]))
    good = []
    for no, what, data in sorted(out, key=lambda m: m[0]):
        try:
            ast.parse(data.decode("utf-8"))
            good.append((no, what, data.decode("utf-8")))
        except SyntaxError:
            pass
    return good


@tool("Объективная проверка силы тестов: во временной копии проекта ломает код по одной операции и смотрит, упадут ли тесты. "
      "Выжившие поломки = тесты слабые. Рабочие файлы не трогает.",
      path="проверяемый файл с кодом", tests="файл тестов; пусто = все тесты",
      limit="сколько поломок, по умолчанию 10", budget="общий лимит секунд, по умолчанию 90")
def test_strength(path: str, tests: str = "", limit: int = 10, budget: int = 90):
    manual_guard()
    if bad_target(tests):
        raise KitError("ключи командной строки в tests запрещены")
    source = inside(path)
    name, text = rel(source), read(source)
    try:
        pool = mutants(text)
    except SyntaxError as e:
        raise KitError("синтаксическая ошибка: %s" % e)
    lines = changed_lines(name)
    focus = [m for m in pool if m[0] in lines]
    pool = focus or pool
    if not pool:
        return "В файле нет логики, которую можно проверить поломками."
    limit = max(1, min(limit, 40))
    picked = pool if len(pool) <= limit else [pool[i * len(pool) // limit] for i in range(limit)]
    deadline = time.time() + max(20, min(budget, 500))
    SCRATCH.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="devkit-", dir=str(SCRATCH)))
    try:
        first, size = tmp / "0" / "p", 0
        for base, dirs, files in os.walk(str(PROJECT)):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (Path(base) / d / "pyvenv.cfg").exists()]
            dest = first / Path(base).relative_to(PROJECT)
            dest.mkdir(parents=True, exist_ok=True)
            for f in files:
                src = Path(base) / f
                size += src.stat().st_size
                if size > 500 * 1024 * 1024:
                    raise KitError("проект больше 500 МБ, проверка поломками не запускалась")
                shutil.copy2(str(src), str(dest / f))
        cmd = test_cmd(tests, quick=True)

        def attempt(copy, code_text):
            (copy / name).write_bytes(code_text.encode("utf-8"))
            own = str(copy.parent / "t")        # свой TEMP, чтобы параллельные копии не делили файлы
            os.makedirs(own, exist_ok=True)
            env = dict(test_env(copy), TEMP=own, TMP=own, TMPDIR=own)
            return run(cmd, max(5, min(60, deadline - time.time())), cwd=copy, env=env)

        # файл в cp1251 станет utf-8, поэтому объявление кодировки меняем
        fix = lambda t: re.sub(r"\A((?:.*\n)?.*coding[:=]\s*)[-\w.]+", r"\1utf-8", t)
        code, out = attempt(first, fix(text))
        if code != 0:
            return "Оценить нельзя: в копии проекта тесты не проходят и без поломок (сначала добейся зелёных run_tests).\n" + clip(out, 2500)
        future = max([n.end_lineno for n in ast.parse(text).body if isinstance(n, ast.ImportFrom) and n.module == "__future__"] or [0])
        code, _ = attempt(first, "raise RuntimeError('devkit canary')\n" + text if not future else
                          "\n".join(text.split("\n")[:future] + ["raise RuntimeError('devkit canary')"]))
        if code == 0:
            return "СЛАБО: тесты вообще не импортируют %s. Нужны тесты, которые вызывают этот код." % name
        (first / name).write_bytes(fix(text).encode("utf-8"))
        copies = [first]
        if size < 50 * 1024 * 1024:
            for i in range(1, min(4, (os.cpu_count() or 2) // 2, len(picked))):
                shutil.copytree(str(first), str(tmp / str(i) / "p"))
                copies.append(tmp / str(i) / "p")
        with ThreadPoolExecutor(len(copies)) as pool_:
            # тесты могут делить порт или базу: тогда параллельный прогон врёт, и мы идём по одному
            if len(copies) > 1 and any(c != 0 for c, _ in pool_.map(lambda c: attempt(c, fix(text)), copies)):
                copies = [first]
            free = queue.Queue()
            for c in copies:
                free.put(c)

            def judge(item):
                copy = free.get()
                try:
                    return None if deadline - time.time() < 3 else attempt(copy, fix(item[2]))[0] == 0
                finally:
                    free.put(copy)
            verdicts = list(pool_.map(judge, picked))
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)
    done = sum(v is not None for v in verdicts)
    killed = sum(v is False for v in verdicts)
    alive = ["%s:%d  %s   | %s" % (name, m[0], m[1], text.splitlines()[m[0] - 1].strip()[:90])
             for m, v in zip(picked, verdicts) if v]
    if not done:
        return "Не хватило времени: увеличь budget или укажи конкретный файл tests."
    score = 100 * killed // done
    verdict = "ХОРОШО" if score >= 80 else "СРЕДНЕ" if score >= 60 else "СЛАБО"
    text = "%s: поймано %d из %d поломок (%d%%), область: %s" % (
        verdict, killed, done, score, "изменённые строки" if focus else "весь файл")
    if done < len(picked):
        text += "\nПроверено не всё: кончилось время (%d из %d)" % (done, len(picked))
    if alive:
        text += "\nТесты НЕ заметили:\n" + "\n".join(alive) + "\nДобавь тесты на эти строки. Поломка, не меняющая поведение, допустима: объясни почему."
    return text


# ---------------------------------------------------------------- устройство сборки

BUILD_RULES = {
    "CMakeLists.txt": (r"(?im)^\s*(project|add_library|add_executable|find_package|add_subdirectory|option|pybind11_add_module)\s*\(([^)]*)\)", None),
    ".cmake": (r"(?im)^\s*(find_package|option)\s*\(([^)]*)\)", None),
    ".vcxproj": (r"<(ConfigurationType|PlatformToolset|LanguageStandard)>([^<]+)<|<ProjectConfiguration Include=\"([^\"]+)\"", None),
    ".sln": (r'(?m)^Project\("[^"]+"\) = "([^"]+)", "([^"]+)"', None),
    "setup.py": (r"(Extension|Pybind11Extension|setup)\(\s*([\"'][^\"']+[\"'])?", None),
    "pyproject.toml": (r"(?m)^\s*(build-backend|requires)\s*=\s*(.+)$", None),
    ".spec": (r"(?m)\b(Analysis|EXE|COLLECT|BUNDLE)\(([^\n]*)", None),
}
BUILD_OTHER = ("CMakePresets.json", "build.bat", "build.cmd", "build.ps1", "build.sh", "Makefile", "Dockerfile",
               ".gitlab-ci.yml", "Jenkinsfile", "conanfile.txt", "conanfile.py", "vcpkg.json")


def build_lines():
    out = []
    for base, _, files in _walk():
        for f in sorted(files):
            key = f if f in BUILD_RULES else Path(f).suffix
            path = Path(base) / f
            if key in BUILD_RULES:
                found = []
                for m in re.finditer(BUILD_RULES[key][0], read(path)):
                    found.append(" ".join(" ".join(g.split()) for g in m.groups() if g)[:120])
                out.append("- %s: %s" % (rel(path), "; ".join(dict.fromkeys(found)) or "без распознанных целей"))
            elif f in BUILD_OTHER or (f.endswith((".yml", ".yaml")) and "workflows" in base):
                out.append("- %s (прочитать целиком)" % rel(path))
    return out[:60]


@tool("Как устроена сборка, по файлам проекта: CMake, sln/vcxproj, setup.py, pyproject, PyInstaller, скрипты и CI. "
      "Вызвать ДО сборки и изменения сборочных файлов; названные файлы затем прочитать.")
def build_info():
    lines = build_lines()
    if not lines:
        return "Сборочных файлов не найдено."
    return "\n".join(["Найдено по коду (это разбор текста, условия и переменные не вычисляются):"] + lines)


# ---------------------------------------------------------------- первая настройка и отчёт

def has_module(name):
    return run([venv_python(), "-c", "import importlib.util,sys;sys.exit(importlib.util.find_spec(%r) is None)" % name], 20)[0] == 0


@tool("Проверка настройки: что готово, чего не хватает и что сделать. Вызывать при первом знакомстве и при странных ошибках.")
def doctor():
    cfg, rows = config(), []

    def row(ok, what, fix=""):
        rows.append("%s %s%s" % ("[есть]" if ok else "[нет] ", what, "" if ok or not fix else " -> " + fix))

    row(bool(shutil.which("git")) and bool(git("rev-parse", "--git-dir")), "git-репозиторий", "без него нет истории и отметки коммита")
    row(Path(venv_python(cfg)).exists(), "python проекта: " + venv_python(cfg), "setup key=venv")
    row(has_module("pytest"), "pytest", "иначе unittest")
    row(any(has_module(m) for m in ("PyQt6", "PySide6", "PyQt5", "PySide2")), "PyQt или PySide (для app_probe)")
    row(has_module("h5py"), "h5py (для h5_tree)", "ставит только пользователь из разрешённого ПО")
    row(bool(graphify_cmd()), "graphify", "не обязателен: есть встроенный граф")
    row(bool(find_cmake()), "cmake (для C++)", "компонент CMake в установщике Visual Studio")
    if cfg.get("llm_url"):
        import urllib.request
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(cfg["llm_url"].rstrip("/") + "/models", timeout=5)
            row(True, "эндпоинт чата отвечает: " + cfg["llm_url"])
        except Exception as e:
            row(False, "эндпоинт чата %s (%s)" % (cfg["llm_url"], e), "проверь адрес и что сервер запущен")
    else:
        row(False, "эндпоинт чата для названий групп", "setup key=llm_url и key=llm_model")
    row(bool(cfg["templates"]) and templates_dir().is_dir(), "папка шаблонов", "setup key=templates")
    return "\n".join(rows)


def report_sections():
    cfg = config()

    def text_of(path):
        return path.read_text(encoding="utf-8", errors="replace").strip() if path.exists() else ""

    learned = []
    for role in ROLES:
        try:
            learned += ["%s: %s" % (role, r[2:]) for r in load_rules(role)[2]]
        except KitError:
            pass
    templates = []
    if cfg["templates"] and templates_dir().is_dir():
        templates = [(f.relative_to(templates_dir()).as_posix(), read(f)) for f in sorted(templates_dir().glob("**/*.md"))]
    changes = sorted((f.name for f in HISTORY.glob("*") if f.is_file()), reverse=True)[:30] if HISTORY.is_dir() else []
    return [("Текущая задача", text_of(MEMORY / "TASK.md")),
            ("Оглавление и темы", [(n + ".md", read(p)) for n, p in note_files().items()]),
            ("Разрозненные заметки", text_of(MEMORY / "NOTES.md")),
            ("Выученные правила", "\n".join(learned)),
            ("Шаблоны", templates),
            ("Граф", graph_state()),
            ("Сборка", "\n".join(build_lines())),
            ("Настройки", "\n".join("%s: %s" % (k, v) for k, v in cfg.items())),
            ("Свои инструменты", "\n".join(sorted(f.name for f in CUSTOM.glob("*.py"))) if CUSTOM.is_dir() else ""),
            ("Последние копии перед изменениями", "\n".join(changes))]


@tool("Страница для человека: что агент помнит (задача, заметки, правила, шаблоны, граф, сборка, настройки). "
      "Вызывать, когда пользователь просит показать память.")
def memory_report():
    md, parts = ["# Что помнит агент: %s" % PROJECT.name], []
    for title, body in report_sections():
        md += ["", "## " + title, ""]
        if isinstance(body, list):
            md += ["### %s\n\n%s\n" % (n, t.strip()) for n, t in body] or ["пусто"]
            inner = "".join("<details><summary>%s</summary><pre>%s</pre></details>" % (html.escape(n), html.escape(t))
                            for n, t in body) or "<p class=e>пусто</p>"
        else:
            md.append(body or "пусто")
            inner = "<pre>%s</pre>" % html.escape(body) if body else "<p class=e>пусто</p>"
        parts.append("<h2>%s</h2>%s" % (html.escape(title), inner))
    write(MEMORY / "MEMORY.md", "\n".join(md) + "\n")
    page = MEMORY / "memory.html"
    write(page, """<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Что помнит агент</title><style>
body{max-width:900px;margin:30px auto;padding:0 16px;font:15px/1.5 system-ui,Segoe UI,sans-serif;background:#f6f7f9;color:#1c2130}
h1{font-size:24px}h2{font-size:17px;margin-top:28px}pre,details{background:#fff;border:1px solid #dde1ea;border-radius:8px;padding:10px 14px}
pre{white-space:pre-wrap;word-break:break-word}details{margin:6px 0}summary{cursor:pointer}.e{color:#8a91a3}
@media(prefers-color-scheme:dark){body{background:#12151d;color:#e4e7ef}pre,details{background:#1a1f2b;border-color:#2c3446}}
</style></head><body><h1>Что помнит агент: %s</h1><p class=e>Обновлено %s. Править: %s</p>%s</body></html>""" % (
        html.escape(PROJECT.name), datetime.datetime.now().strftime("%d.%m.%Y %H:%M"), html.escape(str(MEMORY)), "".join(parts)))
    return "Открой в браузере: %s\nТо же текстом: %s" % (page, MEMORY / "MEMORY.md")


# ---------------------------------------------------------------- проверка приложения

def probe(script, args, timeout, env=None):
    code, out = run([venv_python(), str(HERE / script)] + args, timeout, env=env or test_env())
    if code is None:
        raise KitError("не уложилось в %d с (модальное окно или бесконечный цикл?)\n%s" % (timeout, clip(out, 2000)))
    if code != 0:
        raise KitError("проба завершилась с кодом %s:\n%s" % (code, clip(out, 4000)))
    return clip(out, 9000)


@tool("Проверка Qt-приложения без показа окна: открывает окно, выполняет действия, показывает дерево элементов и какие "
      "файлы появились в нужной папке. Выполняет код проекта.",
      window="модуль:класс или функция, возвращающая окно без аргументов, например app.ui.main:MainWindow",
      actions="через ;  click имя | set имя=значение | wait миллисекунды. имя это objectName или текст кнопки",
      watch="папка, где приложение должно создать файлы", screenshot="true: сохранить снимок окна")
def app_probe(window: str, actions: str = "", watch: str = "", screenshot: bool = False):
    if not re.match(r"^[\w.]+:\w+$", window):
        raise KitError("window: модуль:имя")
    SCRATCH.mkdir(parents=True, exist_ok=True)
    spec = {"window": window, "actions": actions, "watch": str((PROJECT / watch).resolve()) if watch else "",
            "screenshot": str(SCRATCH / "window.png") if screenshot else ""}
    return probe("probe_qt.py", [json.dumps(spec)], 120)


@tool("Что лежит в HDF5-файле: группы, датасеты, формы, типы, атрибуты. Нужен h5py в venv.",
      path="файл .h5, полный путь или от корня проекта", start="с какой группы начать, по умолчанию /")
def h5_tree(path: str, start: str = "/"):
    full = (PROJECT / path).resolve()
    if not full.is_file():
        raise KitError("нет файла %s" % full)
    return probe("probe_h5.py", [str(full), start], 60)


@tool("Трассировщик: запускает скрипт проекта и показывает, кто кого вызывал, сколько раз и сколько времени, включая "
      "вызовы в C++-модули (внутрь C++ не заглядывает). Выполняет код проекта.",
      script="путь к .py от корня проекта", args="аргументы через пробел", timeout="секунд, по умолчанию 120",
      focus="имя функции или класса: показать дерево вызовов только вокруг него")
def trace_calls(script: str, args: str = "", timeout: int = 120, focus: str = ""):
    env = dict(test_env(), DEVKIT_FOCUS=focus)
    return probe("probe_trace.py", [str(PROJECT), str(inside(script))] + args.split(), max(5, min(timeout, 580)), env=env)


# ---------------------------------------------------------------- C++

def find_cmake():
    found = shutil.which("cmake")
    if found or not WIN:
        return found
    vswhere = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Microsoft Visual Studio/Installer/vswhere.exe"
    if vswhere.exists():
        code, out = run([vswhere, "-latest", "-products", "*", "-find",
                         "Common7\\IDE\\CommonExtensions\\Microsoft\\CMake\\CMake\\bin\\cmake.exe"], 30)
        if code == 0 and out.strip():
            return out.strip().splitlines()[0]
    return None


@tool("Сборка C++-библиотеки через CMake (на Windows компилятор из Visual Studio). Папка сборки в кеше, не в проекте. "
      "CMake выполняет код из CMakeLists: вызывать по просьбе пользователя.",
      source="папка с CMakeLists.txt от корня проекта", arch="x64, Win32 или ARM64 (только Visual Studio)",
      config_name="Release или Debug")
def cpp_build(source: str = ".", arch: str = "x64", config_name: str = "Release"):
    src = (PROJECT / source).resolve()
    if src != PROJECT and PROJECT not in src.parents:
        raise KitError("путь вне проекта")
    if not (src / "CMakeLists.txt").is_file():
        raise KitError("в %s нет CMakeLists.txt. Если есть только .sln/.vcxproj, скажи пользователю" % source)
    if arch not in ("x64", "Win32", "ARM64") or config_name not in ("Release", "Debug"):
        raise KitError("arch: x64, Win32, ARM64; config_name: Release, Debug")
    cmake = find_cmake()
    if not cmake:
        raise KitError("cmake не найден: в установщике Visual Studio добавь компонент CMake")
    build = SCRATCH / "build" / ("%s-%s-%s" % (src.name, arch, config_name))
    cmd = [cmake, "-S", src, "-B", build] + (["-A", arch] if WIN else ["-DCMAKE_BUILD_TYPE=" + config_name])
    code, out = run(cmd, 200)
    if code == 0:
        code, more = run([cmake, "--build", build, "--config", config_name, "--parallel"], 360)
        out += more
    errors = [l for l in out.splitlines() if re.search(r"\b(error|fatal error)\b|CMake Error", l, re.I)][:30]
    if code != 0:
        raise KitError("сборка не прошла (код %s)\n%s" % (code, "\n".join(errors) or clip(out, 4000)))
    return "СОБРАНО %s %s в %s\n%s" % (arch, config_name, build, clip(out, 1500))


# ---------------------------------------------------------------- дизайн

DESIGN = HERE.parent / "design"


def design_path(name, ext):
    if not re.match(r"^[a-z][a-z0-9_-]{0,40}$", name):
        raise KitError("name: латиница, цифры, - и _")
    return DESIGN / (name + ext)


@tool("Макеты окна для выбора пользователем: страница с вариантами рядом. Сначала прочитать навык ui-design, там формат. "
      "Код проекта не трогает.", name="имя макета латиницей", spec="JSON: title, tokens, variants")
def design_variants(name: str, spec: str):
    import designlib
    path = design_path(name, ".html")
    try:
        data = designlib.validate(json.loads(spec))
        page = designlib.gallery(data)
    except (ValueError, TypeError, AttributeError) as e:
        raise KitError("спецификация не годится: %s" % e)
    for target, text in ((path, page), (design_path(name, ".json"), json.dumps(data, ensure_ascii=False, indent=1))):
        backup(target)
        write(target, text)
    notes_ = designlib.review(data)
    return "Открой и выбери вариант: %s\n%s" % (path, "Замечания (исправь и вызови снова):\n- " + "\n- ".join(notes_)
                                                 if notes_ else "Механических замечаний нет.")


@tool("Заготовка Qt-кода и QSS по выбранному макету. Кладёт в кеш, в проект переносить отдельно.",
      name="имя макета", variant="name выбранного варианта",
      app="true: без своих стилей, окно берёт стиль приложения (для уже оформленного приложения)")
def design_export(name: str, variant: str, app: bool = False):
    import designlib
    source = design_path(name, ".json")
    if not source.exists():
        raise KitError("нет макета %s, сначала design_variants" % name)
    data = json.loads(source.read_text(encoding="utf-8"))
    chosen = [v for v in data["variants"] if str(v["name"]) == variant]
    if not chosen:
        raise KitError("нет варианта %r, есть: %s" % (variant, ", ".join(str(v["name"]) for v in data["variants"])))
    used = " ".join(read(p) for p in py_files()[:400])
    binding = next((b for b in ("PyQt6", "PySide6") if b in used), "PySide6")
    target = DESIGN / (name.replace("-", "_") + "_ui_mockup.py")
    code_ = designlib.to_qt(data, chosen[0], binding)
    if app:
        code_ = code_.replace("        self.setStyleSheet(STYLE)\n", "")
    write(target, code_)
    hint = ""
    if re.search(r"\bPyQt5\b|\bPySide2\b", used):
        hint = "\nПроект на Qt 5: поменяй импорт и перечисления вручную."
    return "Заготовка: %s (%s). Открыть без проекта: перенеси в проект и вызови app_probe window=модуль:Mockup.%s" % (
        target, binding, hint)


# ---------------------------------------------------------------- шаблоны

def templates_dir():
    value = config()["templates"]
    if not value:
        raise KitError("папка с шаблонами не задана. Спроси путь и вызови setup key=templates value=<путь>")
    path = Path(value)
    return (path if path.is_absolute() else PROJECT / path).resolve()


@tool("Шаблоны функций и операций проекта. Без аргумента список, с аргументом текст шаблона. Смотреть ДО написания нового кода.",
      name="имя файла шаблона")
def patterns(name: str = ""):
    base = templates_dir()
    files = sorted(base.glob("**/*.md")) if base.is_dir() else []
    if not name:
        rows = []
        for f in files[:100]:
            title = next((l.lstrip("# ").strip() for l in read(f).splitlines() if l.startswith("#")), "")
            rows.append("- %s: %s" % (f.relative_to(base).as_posix(), title))
        return "\n".join(rows) or "Шаблонов пока нет в %s" % base
    hit = [f for f in files if name in (f.relative_to(base).as_posix(), f.name, f.stem)]
    if not hit:
        raise KitError("нет шаблона %r, вызови patterns без аргументов" % name)
    return clip(read(hit[0]), 12000)


def snapshot_templates():
    """Копия изменившихся шаблонов в history: спасает, если файл переписали в обход pattern_save."""
    value = config()["templates"]
    base = templates_dir() if value else None
    if not base or not base.is_dir():
        return
    for f in base.glob("**/*.md"):
        key = f.relative_to(base).as_posix().replace("/", "__")
        store = HISTORY / "templates" / key
        data = f.read_bytes()
        old = sorted(store.glob("*.md")) if store.is_dir() else []
        if not old or old[-1].read_bytes() != data:
            store.mkdir(parents=True, exist_ok=True)
            (store / (datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".md")).write_bytes(data)


def project_names():
    """Имена, привязанные к конкретике проекта. Базовые классы и повторяющиеся методы сюда не входят."""
    defs, bases, methods = Counter(), Counter(), Counter()
    for path in py_files():
        _, tree = parsed(path)
        for node in ast.walk(tree) if tree else ():
            if isinstance(node, ast.ClassDef):
                defs[node.name] += 1
                bases.update(dotted(b).split(".")[-1] for b in node.bases)
                methods.update(n.name for n in node.body if isinstance(n, FUNCS))
        for node in tree.body if tree else ():
            if isinstance(node, FUNCS):
                defs[node.name] += 1
            elif isinstance(node, ast.Assign):
                defs.update(t.id for t in node.targets if isinstance(t, ast.Name) and t.id.isupper())
    once = {n for n, c in methods.items() if c == 1 and "_" in n.strip("_") and not n.startswith("__")}
    return {n for n, c in defs.items() if len(n) > 3 and bases[n] < 2 and n != "main"} | once


LEAKS = [("адрес почты", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")), ("URL", re.compile(r"https?://[^\s)>\"']+")),
         ("IP-адрес", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")), ("путь Windows", re.compile(r"\b[A-Za-z]:\\+\w[^\s\"']*")),
         ("домашний путь", re.compile(r"/(?:home|Users)/\w+")), ("номер задачи", re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")),
         ("секрет", re.compile(r"(?i)\b(?:password|passwd|token|secret|api_?key)\s*[=:]\s*[\"'][^\"'<{]+[\"']"))]


@tool("Сохраняет ОБЕЗЛИЧЕННЫЙ шаблон в папку шаблонов. Отклоняет текст с именами из проекта, путями, адресами. "
      "Существующий файл не перезаписывает: только дополняет.",
      file="имя файла, например operation_with_progress.md", content="markdown в том же стиле, что и существующие шаблоны",
      allow="через запятую: общие имена, которые можно оставить (например базовый класс библиотеки)")
def pattern_save(file: str, content: str, allow: str = ""):
    base = templates_dir()
    path = (base / file).resolve()
    if path.suffix != ".md" or base not in path.parents:
        raise KitError("нужен .md файл внутри папки шаблонов")
    if len(content.strip()) < 40:
        raise KitError("слишком короткий шаблон")
    allowed = {a.strip() for a in allow.split(",") if a.strip()}
    found = sorted((set(re.findall(r"[^\W\d]\w+", content)) & project_names()) - allowed)
    problems = ["имя из проекта: %s" % n for n in found[:20]]
    for title, rx in LEAKS:
        problems += ["%s: %s" % (title, m) for m in dict.fromkeys(rx.findall(content)) if m not in allowed][:5]
    if problems:
        raise KitError("шаблон привязан к конкретике, НЕ сохранён:\n- " + "\n- ".join(problems) +
                       "\nЗамени на заглушки вида <ИмяОперации>, <параметр>. Если имя действительно общее, передай его в allow.")
    if path.exists():
        old = read(path)
        if content.strip() in old:
            return "Такой текст в шаблоне уже есть, ничего не изменено."
        backup(path)
        write(path, old.rstrip() + "\n\n" + content.strip() + "\n")
        return "Дополнен %s (прежняя версия в %s)" % (path, HISTORY)
    write(path, content.strip() + "\n")
    return "Создан %s" % path


# ---------------------------------------------------------------- самообучение

ROLES = ("dev", "tester", "reviewer")
R_BEGIN, R_END = "<!-- RULES:BEGIN -->", "<!-- RULES:END -->"
MAX_RULES = 30


def load_rules(role):
    path = AGENTS / (role + ".md")
    if role not in ROLES or not path.exists():
        raise KitError("role: " + ", ".join(ROLES))
    text = path.read_text(encoding="utf-8")
    if R_BEGIN not in text or R_END not in text:
        raise KitError("в %s пропали метки RULES, переустанови набор" % path)
    head, rest = text.split(R_BEGIN, 1)
    body, tail = rest.split(R_END, 1)
    return path, head, [l for l in body.splitlines() if l.startswith("- R")], tail


def save_rules(path, head, rules, tail):
    backup(path)
    write(path, head + R_BEGIN + "\n" + "".join(r + "\n" for r in rules) + R_END + tail)


@tool("Дописывает правило прямо в инструкцию агента, чтобы ошибка не повторилась. Вызывать, когда роль что-то пропустила.",
      role="tester, reviewer, dev или both (tester и reviewer)", rule="проверяемое правило: что делать и когда, без имён из задачи",
      why="какой промах его вызвал, одной фразой")
def rule_add(role: str, rule: str, why: str):
    rule, why = " ".join(rule.split()), " ".join(why.split())
    if not 20 <= len(rule) <= 400 or not 5 <= len(why) <= 300:
        raise KitError("rule: 20-400 символов, why: 5-300")
    if "<!--" in rule + why:
        raise KitError("метки <!-- недопустимы")
    out = []
    for one in ("tester", "reviewer") if role == "both" else (role,):
        path, head, rules, tail = load_rules(one)
        same = [r for r in rules if difflib.SequenceMatcher(None, r.split("): ", 1)[-1].split(" Почему: ")[0].lower(), rule.lower()).ratio() > 0.8]
        if same:
            out.append("%s: похожее правило уже есть, его не соблюдают. Сделай формулировку конкретнее (rule_remove + rule_add): %s" % (one, same[0]))
            continue
        if len(rules) >= MAX_RULES:
            out.append("%s: уже %d правил, модель начнёт их терять. Объедини похожие: rules, rule_remove, rule_add." % (one, MAX_RULES))
            continue
        num = max([int(re.match(r"- R(\d+)", r).group(1)) for r in rules] or [0]) + 1
        rules.append("- R%d (%s): %s Почему: %s" % (num, datetime.date.today(), rule, why))
        save_rules(path, head, rules, tail)
        out.append("%s: добавлено R%d. Подействует в новых поручениях." % (one, num))
    return "\n".join(out)


@tool("Показывает выученные правила роли.", role="tester, reviewer или dev")
def rules(role: str):
    return "\n".join(load_rules(role)[2]) or "выученных правил пока нет"


@tool("Удаляет выученное правило (дубль, устарело, мешает). Прежняя версия остаётся в history.",
      role="tester, reviewer или dev", number="номер: 3 для R3")
def rule_remove(role: str, number: int):
    path, head, items, tail = load_rules(role)
    left = [r for r in items if not r.startswith("- R%d " % number)]
    if len(left) == len(items):
        raise KitError("нет правила R%d" % number)
    save_rules(path, head, left, tail)
    return "R%d удалено у %s" % (number, role)


# ---------------------------------------------------------------- память

@tool("Память между чатами. kind=task: текущая задача целиком (заменяет прошлую). kind=fact: короткий факт о проекте или решение.",
      kind="task или fact", text="для task: цель, критерии, сделано, осталось. Для fact: одна фраза")
def remember(kind: str, text: str):
    text = text.strip()
    if not text:
        raise KitError("пустой текст")
    if kind == "task":
        backup(MEMORY / "TASK.md")
        write(MEMORY / "TASK.md", text + "\n")
    elif kind == "fact":
        path = MEMORY / "NOTES.md"
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        line = " ".join(text.split())[:400]
        if line in old:
            return "уже записано"
        write(path, old + "- %s: %s\n" % (datetime.date.today(), line))
    else:
        raise KitError("kind: task или fact")
    make_brief()
    return "записано, попадёт в сводку следующего чата"


TOPICS = ("architecture (устройство и связи модулей), build (сборка и платформы), testing (как проверять), "
          "libraries (свои библиотеки), operations (типовые операции), conventions (правила и стиль)")


def note_files():
    folder = MEMORY / "notes"
    return {p.stem: p for p in sorted(folder.glob("*.md"))} if folder.is_dir() else {}


WHERE = """- что делаем сейчас: brief, раздел «Текущая задача»
- как устроен проект, сборка, библиотеки, правила: notes topic=...
- готовые шаблоны кода: patterns
- где функция или класс: symbol, outline; чужая библиотека: lib_api
- связи и качество модулей: graph, arch_metrics; схема под задачу: uml_task
- что происходит при запуске: trace_calls
- как выглядит приложение: app_style, app_probe"""


RULES = """## ЖЁСТКИЕ ПРАВИЛА
1. Начало задачи: прочитай эту сводку, нужные notes и patterns. Затем найди по graph и symbol, что затрагивает задача, покажи схему uml_task с пояснениями и дождись согласия. Перед первой правкой вызови checkpoint.
2. Граф вручную не пересказывай по памяти: graph и arch_metrics сами перестраивают его, если что-то изменилось.
3. Новый код: high cohesion, low coupling. Кладётся рядом с логически близким, без новых циклов между папками.
4. Интерфейс: сначала app_style; новый блок рядом с родственными и в стиле приложения.
5. Знания, шаблоны, правила и историю не удалять. Временное удаляет только cleanup и только по просьбе пользователя.
6. Часть инструментов скрыта в наборах: toolset group=design|check|cpp|analyze. Включи набор, когда он нужен, потом выключи.
7. Откат (rollback) только по просьбе пользователя.
8. Наружу ничего не отправлять и не скачивать: никаких веб-запросов, установок, внешних сервисов.
9. Если пользователь дал архив или папку с новым devkit: прочитай в нём UPDATE.md и выполни его по шагам."""


def make_index():
    """Главный файл: оглавление, собирается из первых строк файлов тем."""
    rows = ["- [%s](notes/%s.md): %s" % (name, name, (read(path).splitlines() or [""])[0].lstrip("# "))
            for name, path in note_files().items()]
    if rows:
        write(MEMORY / "INDEX.md", "# Где что искать\n\n" + WHERE + "\n\n## Темы\n\n" + "\n".join(rows) + "\n")
    return "\n".join(rows)


@tool("Заметки по темам. Без аргумента оглавление, с темой её текст. Читать нужную тему ДО работы в этой области.",
      topic="имя темы из оглавления")
def notes(topic: str = ""):
    if not topic:
        return make_index() or "Тем ещё нет. Изучи проект и заведи их через note_save: %s." % TOPICS
    path = note_files().get(topic)
    if not path:
        raise KitError("нет темы %r, вызови notes без аргументов" % topic)
    return clip(read(path), 12000)


@tool("Записывает в файл темы то, что узнал о проекте: проверенное по коду, с путями к файлам. Оглавление обновляется само. "
      "По умолчанию дополняет.",
      topic="латиницей, например build или libraries", summary="одна строка для оглавления: что внутри и когда читать",
      text="markdown с заголовками по смыслу", replace="true: переписать тему целиком (копия прежней остаётся)")
def note_save(topic: str, summary: str, text: str, replace: bool = False):
    if not re.match(r"^[a-z][a-z0-9_-]{0,40}$", topic):
        raise KitError("topic: латиница, цифры, - и _")
    summary, text = " ".join(summary.split()), text.strip()
    if not summary or not text:
        raise KitError("нужны summary и text")
    path = MEMORY / "notes" / (topic + ".md")
    old = read(path) if path.exists() else ""
    body = old.split("\n", 1)[-1].strip() if old and not replace else ""
    if body and text in body:
        return "это уже записано"
    result = "# %s\n\n%s\n" % (summary, (body + "\n\n" + text).strip())
    if len(result) > 12000:
        raise KitError("тема стала слишком большой: раздели по смыслу на несколько (replace=true)")
    backup(path)
    write(path, result)
    make_index()
    make_brief()
    return "записано в %s" % path


def imports_summary(files):
    own = {p.stem for p in files} | {p.parent.name for p in files}
    std = set(getattr(sys, "stdlib_module_names", ())) | set(sys.builtin_module_names)
    found = Counter()
    for path in files:
        _, tree = parsed(path)
        mods = set()
        for node in ast.walk(tree) if tree else ():
            if isinstance(node, ast.Import):
                mods.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                mods.add(node.module.split(".")[0])
        found.update(m for m in mods if m not in own and m not in std)
    roots = lib_roots()
    return [(m, c, locate(m, roots)[0] or "НЕ НАЙДЕН") for m, c in found.most_common(15)]


_BRIEF_LOCK = threading.Lock()


def make_brief():
    with _BRIEF_LOCK:       # фоновое обновление при запуске и вызов инструмента могут совпасть
        return _make_brief()


def saved_state():
    """Короткая сводка о том, что уже сохранено по проекту."""
    task_path = MEMORY / "TASK.md"
    task_line = ""
    if task_path.exists():
        for ln in read(task_path).splitlines():
            if ln.strip():
                task_line = ln.strip()[:80]
                break
    topics = sorted(note_files().keys())
    notes_path = MEMORY / "NOTES.md"
    fact_count = sum(1 for ln in read(notes_path).splitlines() if ln.lstrip().startswith("- ")) if notes_path.exists() else 0
    rule_counts = {}
    for role in ROLES:
        try:
            rule_counts[role] = len(load_rules(role)[2])
        except KitError:
            rule_counts[role] = 0
    has_saved = bool(task_line or topics or fact_count or any(rule_counts.values()))
    return [
        "- Статус: %s" % (
            "по проекту уже есть сохранённые данные (для продолжения хватит /start)"
            if has_saved else
            "похоже на первый запуск: задача, заметки и правила ещё не сохранены (запустите /init)"
        ),
        "- Текущая задача (TASK.md): %s" % (task_line if task_line else "нет"),
        "- Темы заметок (notes/): %s" % ("%d (%s)" % (len(topics), ", ".join(topics)) if topics else "нет"),
        "- Разрозненные заметки (NOTES.md): %s" % ("%d" % fact_count if fact_count else "нет"),
        "- Выученные правила: dev=%d, tester=%d, reviewer=%d" % (
            rule_counts["dev"], rule_counts["tester"], rule_counts["reviewer"]
        ),
    ]


def _make_brief():
    cfg, files = config(), py_files()
    texts = [(p, parsed(p)[0]) for p in files]
    qt = Counter(q for _, t in texts for q in set(re.findall(r"\b(PyQt[456]|PySide[26]|qtpy)\b", t)))
    tree = Counter()
    for p in files:
        parts = rel(p).split("/")[:-1]
        tree["/".join(parts[:2]) or "."] += 1
    entries = [rel(p) for p, t in texts if "QApplication(" in t or re.search(r"__name__\s*==\s*[\"']__main__", t)]
    toml = read(PROJECT / "pyproject.toml")
    private = re.findall(r"^\s*([\w.-]+)\s*=\s*\{[^}\n]*\b(?:path|git|source|url)\s*=", toml, re.M)
    tests = [rel(p) for p in files if p.name.startswith("test_") or p.name.endswith("_test.py")]
    out = ["# Сводка проекта (создана devkit %s)" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "",
           RULES, "", "## Где что искать", WHERE, "",
           "- devkit версии %s" % VERSION,
           "- Корень: %s" % PROJECT,
           "- Папка для временных файлов: %s" % SCRATCH,
           "- Python для запуска: %s" % venv_python(cfg),
           "- Папки пакетов: %s" % (", ".join(cfg["packages"]) or "не заданы"),
           "- Файлов .py: %d, тестовых: %d" % (len(files), len(tests)),
           "- Qt: %s" % (", ".join("%s (%d файлов)" % x for x in qt.most_common()) or "не найден"),
           "- Файлов .ui: %d" % sum(1 for b, d, f in _walk() for n in f if n.endswith(".ui")),
           "- graphify: " + graph_state(),
           "- ЗАПРЕЩЕНО устанавливать и скачивать программы, Python и пакеты (pip, uv, winget, choco, conda, poetry add). "
           "Если чего-то не хватает, назови это пользователю: он ставит сам из разрешённого ПО.",
           "- Тесты: " + ("запускает только пользователь, самому не запускать" if cfg["tests"] == "manual" else "можно запускать"),
           "- Подключённые MCP-серверы: " + (", ".join(mcp_servers()) or "нет") +
           ". Если для проверки подходящего инструмента нет (app_probe, h5_tree, trace_calls, cpp_build не хватает), "
           "напиши свой через tool_new под это приложение.",
           "- Точки входа: " + (", ".join(entries[:8]) or "не найдены"),
           "- Настройки: " + (", ".join(n for n in ("pyproject.toml", "poetry.lock", "setup.cfg", "pytest.ini", "tox.ini",
                                                    "mypy.ini", "ruff.toml", ".pre-commit-config.yaml", "README.md",
                                                    "CONTRIBUTING.md") if (PROJECT / n).exists()) or "нет"),
           "", "## Что уже сохранено", *saved_state(),
           "", "## Где код", *["- %s: %d" % x for x in tree.most_common(14)],
           "", "## Внешние модули (файлов, где найден)", *["- %s: %d, %s" % x for x in imports_summary(files)]]
    if private:
        out.append("Из внутренних источников в pyproject (вероятно, самописные): " + ", ".join(private[:20]))
    branch = git("branch", "--show-current")
    if branch or git("rev-parse", "--git-dir"):
        dirty = changed_files()
        stats, examples = commit_style()
        out += ["", "## Git", "- Ветка: %s, незакоммиченных файлов: %d" % (branch or "(без ветки)", len(dirty))]
        out += ["- изменён: " + d for d in dirty[:8]] + stats[1:] + ["- пример: " + e for e in examples[:4]]
    if cfg["templates"]:
        listing = patterns()
        out += ["", "## Шаблоны (инструмент patterns)",
                "Уже накоплены: сначала читать, только дополнять через pattern_save, файлы напрямую не переписывать.",
                clip(listing, 4000)]
    if PLUGIN_ERRORS:
        out += ["", "## Сломанные свои инструменты", *["- %s: %s" % x for x in PLUGIN_ERRORS.items()]]
    out += ["", "## Заметки по темам (инструмент notes)",
            make_index() or "Ещё не разложены. Когда разберёшься в части проекта, запиши через note_save: %s." % TOPICS]
    for title, name, limit in (("Текущая задача", "TASK.md", 2000), ("Заметки", "NOTES.md", 2500)):
        path = MEMORY / name
        if path.exists():
            full = path.read_text(encoding="utf-8")
            out += ["", "## " + title, full[-limit:].strip()]
            if len(full) > limit:
                out.append("(показан только конец, полностью: %s)" % path)
    text = "\n".join(out) + "\n"
    path = MEMORY / "BRIEF.md"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old.split("\n", 1)[-1] != text.split("\n", 1)[-1]:      # OpenCode заново шлёт изменённый файл модели
        write(path, text)
    return text


def mcp_servers():
    names = []
    for path in (Path.home() / ".config/opencode/opencode.json", PROJECT / ".opencode/opencode.json", PROJECT / "opencode.json"):
        try:
            mcp = json.loads(path.read_text(encoding="utf-8-sig")).get("mcp", {})
            names += [n for n in mcp.get("servers", mcp) if n not in names]
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return names


def _walk():
    for base, dirs, files in os.walk(str(PROJECT)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        yield base, dirs, files


@tool("Свежая сводка: где находимся, устройство проекта, библиотеки, git, шаблоны, текущая задача.")
def brief():
    return make_brief()


@tool("Меняет настройку путей. Вызывать только по словам пользователя.",
      key="python, venv, packages (несколько через ;), templates, packages_on_path, llm_url, llm_model, tests (auto/manual) или graphify (путь к graphify.exe)", value="путь или true/false")
def setup(key: str, value: str):
    cfg, value = config(), value.strip().strip('"')
    if key == "packages_on_path":
        cfg[key] = value.lower() in ("1", "true", "yes", "да")
    elif key == "packages":
        cfg[key] = [v.strip() for v in value.split(";") if v.strip()]
        bad = [v for v in cfg[key] if not Path(v).is_dir()]
        if bad:
            raise KitError("нет папки: " + ", ".join(bad))
    elif key in ("python", "venv", "templates"):
        path = Path(value)
        if key == "python" and not path.is_file():
            raise KitError("нет файла " + value)
        if key == "venv" and not any((path / r).exists() for r in ("Scripts/python.exe", "bin/python")):
            raise KitError("в %s нет Scripts/python.exe или bin/python: нужен корень виртуального окружения" % value)
        if key == "templates" and path.is_file():
            raise KitError("templates должно быть папкой")
        cfg[key] = value
    elif key == "graphify":
        if not Path(value).is_file():
            raise KitError("нет файла %s" % value)
        cfg[key] = value
    elif key == "tests":
        if value not in ("auto", "manual"):
            raise KitError("tests: auto или manual")
        cfg[key] = value
    elif key in ("llm_url", "llm_model"):
        if key == "llm_url" and not re.match(r"^https?://\S+$", value):
            raise KitError("llm_url должен начинаться с http:// или https://, обычно заканчивается на /v1")
        if key == "llm_url":
            check_private(value)
        cfg[key] = value
    else:
        raise KitError("key: python, venv, packages, templates, packages_on_path, llm_url, llm_model, tests, graphify")
    write(CONFIG, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    make_brief()
    return "%s = %s" % (key, cfg[key])


# ---------------------------------------------------------------- откат

def git_bytes(args, env=None):
    p = subprocess.run(["git", "-c", "core.quotepath=off"] + args, cwd=str(PROJECT), env=dict(os.environ, **(env or {})),
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if p.returncode:
        raise KitError("git %s: %s" % (args[0], p.stderr.decode("utf-8", "replace").strip()[:800]))
    return p.stdout.decode("utf-8", "replace")


def snapshot(label):
    """Снимок файлов проекта в refs/devkit: ветки, индекс и рабочие файлы не меняются."""
    if not git("rev-parse", "--git-dir"):
        raise KitError("откат работает только в git-репозитории")
    SCRATCH.mkdir(parents=True, exist_ok=True)
    index = SCRATCH / ("index-%d" % os.getpid())
    env = {"GIT_INDEX_FILE": str(index), "GIT_AUTHOR_NAME": "devkit", "GIT_AUTHOR_EMAIL": "devkit@local",
           "GIT_COMMITTER_NAME": "devkit", "GIT_COMMITTER_EMAIL": "devkit@local"}
    try:
        head = git("rev-parse", "-q", "--verify", "HEAD")
        if head:
            git_bytes(["read-tree", "HEAD"], env)
        git_bytes(["add", "-A", "--", "."], env)
        tree = git_bytes(["write-tree"], env).strip()
        commit = git_bytes(["commit-tree", tree, "-m", label] + (["-p", head] if head else []), env).strip()
    finally:
        if index.exists():
            index.unlink()
    name = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    git_bytes(["update-ref", "refs/devkit/" + name, commit])
    return name


def snapshots():
    raw = git("for-each-ref", "--sort=-refname", "--format=%(refname:lstrip=2)%09%(subject)", "refs/devkit")
    return [line.split("\t", 1) for line in raw.splitlines() if line]


@tool("Точка отката: запоминает текущее состояние файлов, включая незакоммиченное. Вызывать ПЕРЕД первой правкой задачи.",
      label="что собираемся делать")
def checkpoint(label: str):
    return "Точка отката %s: %s" % (snapshot(" ".join(label.split())[:200] or "без названия"), label)


@tool("Откат файлов к точке. Только по просьбе пользователя. Без confirm показывает, что изменится. Перед откатом "
      "сам сохраняет текущее состояние.", point="имя точки; пусто = список точек", confirm="true после согласия пользователя")
def rollback(point: str = "", confirm: bool = False):
    points = snapshots()
    if not point:
        return "\n".join("%s  %s" % tuple(p) for p in points[:20]) or "точек отката нет"
    if point not in [p[0] for p in points]:
        raise KitError("нет точки %r, вызови rollback без аргументов" % point)
    safety = snapshot("перед откатом к " + point)
    raw = git_bytes(["diff", "--name-status", "--no-renames", "--relative", "-z",
                     "refs/devkit/" + point, "refs/devkit/" + safety, "--", "."]).split("\0")
    changes = [(raw[i], raw[i + 1]) for i in range(0, len(raw) - 1, 2)]
    created = [n for s, n in changes if s == "A"]
    restore = [n for s, n in changes if s != "A"]
    if not changes:
        return "Файлы уже совпадают с точкой " + point
    listing = "\n".join(["вернуть: " + n for n in restore[:40]] + ["удалить (созданы позже): " + n for n in created[:40]])
    if not confirm:
        return "Изменится файлов: %d\n%s\nНужно согласие пользователя, затем confirm=true." % (len(changes), listing)
    for i in range(0, len(restore), 50):
        git_bytes(["--literal-pathspecs", "restore", "--source=refs/devkit/" + point, "--worktree", "--"] + restore[i:i + 50])
    for n in created:
        path = PROJECT / n
        if path.is_file() or path.is_symlink():
            path.unlink()
    return "Откат сделан, файлов: %d\n%s\nВернуть как было: rollback point=%s" % (len(changes), listing, safety)


# ---------------------------------------------------------------- наборы инструментов

TOOLSETS = {"design": ("макеты и стиль интерфейса", ("app_style", "design_variants", "design_export")),
            "check": ("проверка приложения и трассировка", ("app_probe", "h5_tree", "trace_calls")),
            "cpp": ("сборка C++", ("build_info", "cpp_build")),
            "analyze": ("связность и поломки тестов", ("arch_metrics", "test_strength"))}


def visible_tools():
    """Что показывать модели: основное плюс включённые наборы. Свои инструменты видны всегда."""
    on = set(config()["toolsets"])
    hidden = {name for group, (_, names) in TOOLSETS.items() if group not in on for name in names}
    return [n for n in TOOLS if n not in hidden]


@tool("Включает и выключает наборы инструментов: design, check, cpp, analyze. Включи нужный ДО работы с ним.",
      group="имя набора; пусто = список", on="false, чтобы выключить")
def toolset(group: str = "", on: bool = True):
    cfg = config()
    if not group:
        return "\n".join("%s (%s): %s%s" % (g, d, ", ".join(n), " [включён]" if g in cfg["toolsets"] else "")
                         for g, (d, n) in TOOLSETS.items())
    if group not in TOOLSETS:
        raise KitError("наборы: " + ", ".join(TOOLSETS))
    active = [g for g in cfg["toolsets"] if g != group and g in TOOLSETS] + ([group] if on else [])
    cfg["toolsets"] = active
    write(CONFIG, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    names = ", ".join(TOOLSETS[group][1])
    return "%s %s: %s. Если их нет в списке, вызови из консоли через kit.py или перезапусти OpenCode." % (
        group, "включён" if on else "выключен", names)


# ---------------------------------------------------------------- свои инструменты

def load_plugins():
    """Подключает tools/*.py. Сломанный файл не роняет сервер и не портит остальные."""
    for name in [n for n in TOOLS if n not in CORE]:
        del TOOLS[name]
    PLUGIN_ERRORS.clear()
    for path in sorted(CUSTOM.glob("*.py")) if CUSTOM.is_dir() else []:
        before = dict(TOOLS)
        try:
            spec = importlib.util.spec_from_file_location("devkit_tool_" + path.stem, str(path))
            spec.loader.exec_module(importlib.util.module_from_spec(spec))
            clash = [n for n in before if TOOLS.get(n) is not before[n]]
            if clash:
                raise KitError("имя уже занято: " + ", ".join(clash))
        except BaseException as e:      # даже SystemExit из чужого файла не должен убить сервер
            if isinstance(e, KeyboardInterrupt):
                raise
            TOOLS.clear()
            TOOLS.update(before)
            PLUGIN_ERRORS[path.name] = "%s: %s" % (type(e).__name__, e)


@tool("Добавляет новый инструмент в этот MCP-сервер, не меняя ядро. Код сначала проверяется в отдельном процессе; "
      "если он сломан, ничего не сохраняется. Формат в навыке mcp-tool.",
      name="имя файла латиницей без .py", code="полный код модуля с @tool")
def tool_new(name: str, code: str):
    if not re.match(r"^[a-z][a-z0-9_]{2,40}$", name):
        raise KitError("name: латиница, цифры и _, от 3 символов")
    try:
        ast.parse(code)
    except SyntaxError as e:
        raise KitError("синтаксическая ошибка: %s" % e)
    path = CUSTOM / (name + ".py")
    probe = ("import sys;sys.path.insert(0,%r);import kit;kit.load_plugins();n=set(kit.TOOLS)-kit.CORE;"
             "e=kit.PLUGIN_ERRORS;print(e or sorted(n));sys.exit(bool(e) or not n)") % str(HERE)
    old = path.read_text(encoding="utf-8") if path.exists() else None
    backup(path)
    write(path, code.rstrip() + "\n")
    before = set(TOOLS)
    status, out = run([sys.executable, "-c", probe], 30)
    if status == 0:
        load_plugins()
        mine = [n for n, t in TOOLS.items() if t["func"].__module__ == "devkit_tool_" + name]
        if mine:
            fresh = sorted(set(TOOLS) - before)
            return "Готово: %s. %sЕсли инструмент не появился в списке, перезапусти OpenCode." % (
                ", ".join(mine), "Новые: %s. " % ", ".join(fresh) if fresh else "")
        out = "в файле нет ни одной функции с @tool"
    if old is None:
        path.unlink()
    else:
        write(path, old)
    load_plugins()
    raise KitError("не сохранено, прежнее состояние восстановлено: %s" % (out or "таймаут").strip())


CORE = set(TOOLS)


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    load_plugins()
    if not argv or argv[0] in ("-h", "--help", "help"):
        print("python kit.py <инструмент> ключ=значение ...\n")
        for name, spec in TOOLS.items():
            print("%s(%s)\n    %s" % (name, ", ".join(spec["schema"]["properties"]), spec["description"]))
        return 0
    bad = [a for a in argv[1:] if "=" not in a]
    if bad:
        print("аргументы пишутся как ключ=значение: %s" % bad[0])
        return 2
    try:
        print(call(argv[0], dict(a.split("=", 1) for a in argv[1:])))
        return 0
    except KitError as e:
        print("ОШИБКА: %s" % e)
        return 1


if __name__ == "__main__":
    # свои инструменты делают "from kit import tool": реестр должен быть один
    sys.path.insert(0, str(HERE))
    import kit
    sys.exit(kit.main(sys.argv[1:]))
