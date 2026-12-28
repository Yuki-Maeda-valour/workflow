"""配るシェルの中の、その場で書いた Python(`-c`・`-`)の起動の形。"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
CALL = re.compile(r'(?:\bpython3|"\$PY_ABS")((?: -[A-Za-z]+)*?) (?:-c|-)(?= )')
TARGETS = ("do-task/scripts/review-agent.sh", "ship-task/scripts/loop.sh")
# `cd /` をしてから起動する所は、この検査の対象にしない
ROOTED = re.compile(r"cd /(?: |;|&)")


class InlinePythonTest(unittest.TestCase):
    def calls(self):
        for name in TARGETS:
            path = ROOT / "plugins/dev-workflow/skills" / name
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if line.lstrip().startswith("#") or ROOTED.search(line):
                    continue
                for match in CALL.finditer(line):
                    yield name, number, match.group(1).split()

    def test_calls_are_isolated(self):
        calls = list(self.calls())
        self.assertGreaterEqual(len(calls), 8)
        self.assertEqual([], [(n, i) for n, i, flags in calls if not {"-I", "-B"} <= set(flags)])

    def test_flags_ignore_modules_in_the_working_directory(self):
        with tempfile.TemporaryDirectory() as cwd:
            for name in ("json", "secrets", "time", "re"):
                Path(cwd, name + ".py").write_text("raise SystemExit(9)\n")
            for flags in {tuple(f) for _, _, f in self.calls()}:
                with self.subTest(flags=flags):
                    run = subprocess.run([sys.executable, *flags, "-c", "import json, secrets, time, re"], cwd=cwd, capture_output=True)
                    self.assertEqual(0, run.returncode)


if __name__ == "__main__":
    unittest.main()
