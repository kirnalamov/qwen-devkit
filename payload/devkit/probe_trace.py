"""Трассировщик вызовов: кто кого вызывал, сколько раз и сколько времени, включая вызовы в C++-расширения."""
import os
import runpy
import sys
import time
from collections import defaultdict

root, script, args = sys.argv[1].replace("\\", "/").lower(), sys.argv[2], sys.argv[3:]
edges = defaultdict(lambda: [0, 0.0])
stack = []
focus, tree, errors = os.environ.get("DEVKIT_FOCUS", ""), [], []


def ours(frame):
    return frame.f_code.co_filename.replace("\\", "/").lower().startswith(root)


def label(frame):
    name = getattr(frame.f_code, "co_qualname", frame.f_code.co_name)
    return "%s:%s" % (frame.f_code.co_filename.replace("\\", "/").rsplit("/", 1)[-1], name)


def profile(frame, event, arg):
    now = time.perf_counter()
    if event == "call" and ours(frame):
        if len(tree) < 200:
            names = [e[1][1] for e in stack] + [label(frame)]
            if not focus or any(focus in n for n in names):
                tree.append("  " * min(len(stack), 20) + label(frame))
        stack.append((frame, (label(frame.f_back) if frame.f_back else "-", label(frame)), now))
    elif event == "c_call" and ours(frame):
        module = getattr(arg, "__module__", None) or type(getattr(arg, "__self__", None)).__module__
        if module not in ("builtins", "sys", "_io", None):
            stack.append((arg, (label(frame), "[C] %s.%s" % (module, getattr(arg, "__qualname__", arg))), now))
    elif event in ("return", "c_return", "c_exception"):
        key = frame if event == "return" else arg
        if stack and stack[-1][0] is key:
            _, edge, began = stack.pop()
            edges[edge][0] += 1
            edges[edge][1] += now - began


sys.argv = [script] + args
sys.path.insert(0, sys.path[0] if not script else __import__("os").path.dirname(script))
sys.setprofile(profile)
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit:
    pass
finally:
    sys.setprofile(None)
    print("\n--- порядок вызовов%s (первые 200)" % (" вокруг " + focus if focus else ""))
    print("\n".join(tree) or "ничего не вызывалось")
    print("\n--- вызовы (суммарное время, число раз): кто -> кого")
    for (a, b), (n, t) in sorted(edges.items(), key=lambda e: -e[1][1])[:60]:
        print("%8.3f с %7d  %s -> %s" % (t, n, a, b))
