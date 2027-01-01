"""MCP-сервер devkit (stdio, JSON-RPC построчно). Без зависимостей и без сети.

Инструменты описаны в kit.py и tools/*.py, здесь только протокол.
"""
import json
import sys
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit  # noqa: E402

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
OUT = sys.stdout.buffer
sys.stdout = sys.stderr         # случайный print() не должен ломать протокол


def send(message):
    OUT.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
    OUT.flush()


READONLY = {"git_style", "lib_api", "outline", "symbol", "check", "patterns", "rules", "build_info", "doctor", "h5_tree", "notes", "app_style", "arch_metrics"}

# в OpenCode это команды /devkit:имя
PROMPTS = {
    "continue": ("Продолжить работу с накопленным", "Вызови brief, затем patterns. Прочитай текущую задачу и заметки и коротко "
                 "перескажи, на чём остановились. Накопленные шаблоны и заметки только дополняй."),
    "setup": ("Первая настройка", "Вызови doctor и build_info. Объясни простыми словами, чего не хватает, и спрашивай "
              "недостающие пути и адрес модели по одному. Настройки меняй только по моим ответам."),
    "memory": ("Показать, что помнит агент", "Вызови memory_report и дай мне путь к странице."),
    "notes": ("Разложить знания о проекте по темам", "Вызови notes и brief. Если тем нет или они неполные, изучи проект "
              "(README и документацию, build_info, outline, lib_api; широкий поиск отдай explore) и заведи темы по смыслу "
              "через note_save: architecture, build, testing, libraries, operations, conventions и другие, если нужны. "
              "Пиши только проверенное по коду, с путями; чего не знаешь, спроси. Разрозненные заметки NOTES.md разнеси "
              "по темам. Пустые темы не создавай."),
    "design": ("Дизайн или редизайн окна", "Вызови toolset group=design и toolset group=check. Загрузи навык ui-design и действуй по нему: спроси, какое окно и для какой задачи "
               "человека, сделай 3 разных варианта через design_variants и жди моего выбора. Код не меняй, пока я не выбрал."),
    "task": ("Разобрать задачу и показать её схему", "Спроси задачу, если я её ещё не описал. Найди по graph и symbol "
             "затронутые классы и функции, вызови uml_task с why простыми словами для каждого и объясни схему в 3-5 "
             "предложениях. Код не меняй, пока я не соглашусь."),
    "graph": ("Обновить и показать граф", "Вызови graph action=update и дай мне путь к viewer.html."),
}


def tool_list():
    return [{"name": n, "description": t["description"], "inputSchema": t["schema"],
             "annotations": {"readOnlyHint": n in READONLY, "openWorldHint": False}} for n, t in ((n, kit.TOOLS[n]) for n in kit.visible_tools())]


def handle(method, params):
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                "capabilities": {"tools": {"listChanged": True}, "prompts": {}},
                "serverInfo": {"name": "devkit", "version": "1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": tool_list()}
    if method == "prompts/list":
        return {"prompts": [{"name": n, "description": d} for n, (d, _) in PROMPTS.items()]}
    if method == "prompts/get" and params.get("name") in PROMPTS:
        description, text = PROMPTS[params["name"]]
        return {"description": description, "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
    if method == "tools/call":
        before = set(kit.visible_tools())
        try:
            text, failed = kit.call(params.get("name"), params.get("arguments")), False
        except kit.KitError as e:
            text, failed = "ОШИБКА: %s" % e, True
        except Exception:
            text, failed = "Внутренняя ошибка инструмента:\n" + traceback.format_exc()[-2000:], True
        if set(kit.visible_tools()) != before:
            send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        return {"content": [{"type": "text", "text": text}], "isError": failed}
    return None


def refresh():
    for job in (kit.snapshot_templates, kit.make_brief, kit.memory_report):    # к первому сообщению нового чата сводка уже свежая
        try:
            job()
        except Exception:
            traceback.print_exc()
    try:
        if kit.graph_refresh():
            kit.make_brief()
    except Exception:
        traceback.print_exc()


def main():
    kit.load_plugins()
    threading.Thread(target=refresh, daemon=True).start()
    for raw in sys.stdin.buffer:
        if not raw.strip():
            continue
        try:
            msg = json.loads(raw.decode("utf-8"))
        except ValueError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        if not isinstance(msg, dict) or "id" not in msg or "method" not in msg:
            continue            # уведомления ответа не требуют
        try:
            result = handle(msg["method"], msg.get("params") or {})
            reply = {"result": result} if result is not None else {"error": {"code": -32601, "message": "Method not found"}}
        except Exception as e:
            reply = {"error": {"code": -32603, "message": str(e)}}
        send(dict({"jsonrpc": "2.0", "id": msg["id"]}, **reply))


if __name__ == "__main__":
    main()
