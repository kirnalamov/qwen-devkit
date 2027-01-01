"""Создаёт учебный проект для контрольных задач: python evals/make_sample.py <пустая папка>"""
import subprocess
import sys
from pathlib import Path

FILES = {
    "stats/__init__.py": "",
    "stats/core.py": "def mean(values):\n    return sum(values) / (len(values) - 1)\n\n\ndef span(values):\n    return max(values) - min(values)\n",
    "report.py": "from stats.core import mean, span\n\n\ndef report(values):\n    return \"mean=%.1f span=%.1f\" % (mean(values), span(values))\n",
}


def main():
    root = Path(sys.argv[1])
    if root.exists() and any(root.iterdir()):
        sys.exit("нужна пустая папка")
    for name, text in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=e", "-c", "user.email=e@e", "commit", "-qm", "Учебный проект"]):
        subprocess.run(["git"] + args, cwd=str(root), check=True)
    print("Готово:", root)


if __name__ == "__main__":
    main()
