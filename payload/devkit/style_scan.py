"""Изучает оформление приложения по коду: цвета, шрифты, отступы, свои виджеты."""
import re
from collections import Counter

PATTERNS = {
    "цвета": r"#[0-9a-fA-F]{6}\b",
    "шрифты": r"font-family\s*:\s*([^;\"'}\n]+|\"[^\"\n]+\")|QFont\(\s*[\"']([^\"']+)",
    "размер шрифта": r"font-size\s*:\s*(\d+\s*p[xt])|setPointSize\(\s*(\d+)",
    "скругление": r"border-radius\s*:\s*(\d+)",
    "отступы": r"setSpacing\(\s*(\d+)|setContentsMargins\(\s*([\d, ]+)|padding\s*:\s*([\d px]+)",
    "темы и библиотеки": r"\b(qdarkstyle|qt_material|qfluentwidgets|qdarktheme|pyqtgraph|matplotlib|setStyle\(\s*[\"']\w+[\"'])",
}


def scan(files):
    """files: [(путь, текст)] из .py, .qss и .ui."""
    found = {key: Counter() for key in PATTERNS}
    styled, widgets = Counter(), []
    for path, text in files:
        for key, rx in PATTERNS.items():
            for m in re.finditer(rx, text):
                value = next((g for g in m.groups() if g), None) if m.groups() else m.group(0)
                found[key][value.strip().lower() if key == "цвета" else value.strip()] += 1
        n = len(re.findall(r"setStyleSheet\(", text)) + (20 if path.endswith(".qss") else 0)
        if n:
            styled[path] = n
        widgets += ["%s (%s) %s" % (a, b.strip(), path)
                    for a, b in re.findall(r"(?m)^class\s+(\w+)\(([^)]*\bQ[A-Z]\w*[^)]*)\)", text)]
    out = ["%s: %s" % (key, ", ".join("%s ×%d" % x for x in c.most_common(10)) or "не найдено") for key, c in found.items()]
    out.append("где задаётся стиль: " + (", ".join(p for p, _ in styled.most_common(8)) or "нигде, используется системный вид"))
    out.append("свои виджеты (использовать вместо новых):\n" + ("\n".join("  " + w for w in widgets[:30]) or "  нет"))
    return "\n".join(out)
