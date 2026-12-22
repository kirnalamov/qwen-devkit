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


def tool_list():
    return [{"name": n, "description": t["description"], "inputSchema": t["schema"]} for n, t in kit.TOOLS.items()]


def handle(method, params):
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": "devkit", "version": "1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": tool_list()}
    if method == "tools/call":
        before = set(kit.TOOLS)
        try:
            text, failed = kit.call(params.get("name"), params.get("arguments")), False
        except kit.KitError as e:
            text, failed = "ОШИБКА: %s" % e, True
        except Exception:
            text, failed = "Внутренняя ошибка инструмента:\n" + traceback.format_exc()[-2000:], True
        if set(kit.TOOLS) != before:
            send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        return {"content": [{"type": "text", "text": text}], "isError": failed}
    return None


def refresh():
    try:
        kit.make_brief()        # к первому сообщению нового чата сводка уже свежая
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
