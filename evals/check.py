"""Проверяет результат задачи агента: python evals/check.py <номер 1-5> <папка учебного проекта>"""
import subprocess
import sys
from pathlib import Path

CHECKS = {
    1: "from stats.core import mean; assert mean([2,4,6]) == 4",
    2: "from stats.core import median; assert median([3,1,2]) == 2; assert median([4,1,2,3]) == 2.5",
    3: "from report import report; assert 'median=2.0' in report([1,2,3]); assert 'mean=' in report([1,2,3])",
    4: "from stats.core import mean\ntry:\n    mean([])\nexcept ValueError:\n    pass\nelse:\n    raise AssertionError('ждали ValueError')",
    5: "from stats.core import spread; from report import report; assert spread([1,5]) == 4; assert 'span=' in report([1,5])\n"
       "import pathlib\nassert not any('span(' in p.read_text(encoding='utf-8') for p in pathlib.Path('.').rglob('*.py'))",
}


def main():
    number, root = int(sys.argv[1]), Path(sys.argv[2])
    p = subprocess.run([sys.executable, "-B", "-c", CHECKS[number]], cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    print("ПРОЙДЕНО" if p.returncode == 0 else "НЕ ПРОЙДЕНО\n" + p.stdout.decode("utf-8", "replace")[-1500:])
    sys.exit(p.returncode != 0)


if __name__ == "__main__":
    main()
