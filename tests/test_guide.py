"""Follow docs/integrate-your-app.md literally in an empty folder."""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = (ROOT / "docs/integrate-your-app.md").read_text(encoding="utf8")
FILES = dict(re.findall(r"^File: `([^`]+)`\n\n```\w+\n(.*?)^```$", GUIDE, re.M | re.S))
COMMANDS = [line for block in re.findall(r"^```bash\n(.*?)^```$", GUIDE, re.M | re.S) for line in block.splitlines()]


class Guide(unittest.TestCase):
    def test_files_and_commands(self):
        self.assertEqual(len(FILES), 5)
        self.assertEqual([c.split()[0] for c in COMMANDS], ["pip", "statelens", "statelens", "statelens", "python"])
        [expected] = re.findall(r"^```text\n(.*?)^```$", GUIDE, re.M | re.S)
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in {**FILES, "myshop/__init__.py": ""}.items():
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf8")
            env = {**os.environ, "PYTHONPATH": str(ROOT)}
            for command, code in zip(COMMANDS[1:], (0, 1, 0, 0)):
                words = shlex.split(command)
                start = [sys.executable, "-m", "statelens"] if words[0] == "statelens" else [sys.executable]
                done = subprocess.run(start + words[1:], cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, code, (command, done.stdout, done.stderr))
                if code:
                    self.assertEqual(done.stdout, expected)
            self.assertTrue((Path(tmp) / "runs/before/report.html").is_file())
            [before] = json.loads((Path(tmp) / "runs/before/results.json").read_text(encoding="utf8"))["runs"]
            self.assertEqual(before["evidence"]["capture"], "harness")
            self.assertEqual({r["stage"] for r in before["observations"]}, {"search"})  # as the guide says

    def test_listed_updates_are_valid(self):
        from statelens import parse
        updates = [json.loads(u) for u in re.findall(r"^\|[^|]+\| `(\{.*?\})` \|$", GUIDE, re.M)]
        self.assertEqual({u["field"] for u in updates}, {"budget", "price", "stock", "cancelled"})
        parse({**json.loads(FILES["cases/no-change.json"]), "updates": updates})


if __name__ == "__main__":
    unittest.main()
