"""The numbers in docs/research.md that can be checked without pytest or Scenario installed."""
import json
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "comparison"))
import bot  # noqa: E402
import run as comparison  # noqa: E402
from statelens import load_case, run_tools  # noqa: E402


class Comparison(unittest.TestCase):
    def test_line_counts(self):
        text = (ROOT / "docs/research.md").read_text(encoding="utf8")
        [row] = re.findall(r"^\| Lines written.*$", text, re.M)
        self.assertEqual([int(n) for n in re.findall(r"\d+", row)], [comparison.lines(t) for t in comparison.TOOLS])

    def test_statelens_column(self):
        for name, want in (("agent", ["fail", "pass", "fail"]), ("fixed_agent", ["pass"] * 3),
                           ("guesses", ["error", "pass", "error"])):
            got = [run_tools(load_case(p), getattr(bot, name))["status"]
                   for p in sorted((ROOT / "comparison/with_statelens").glob("*.json"))]
            self.assertEqual(got, want, name)

    def test_whole_case_counts_in_the_second_experiment(self):
        passed = Counter()
        for path in (ROOT / "sample/tool-agent-set2").glob("*/runs/*.json"):
            run = json.loads(path.read_text(encoding="utf8"))
            if "control" not in run["case"]:
                passed[run["variant"], run["case"]] += run["status"] == "pass"
        whole = {v: sum(n == 3 for (w, _), n in passed.items() if w == v) for v in ("original", "warned", "guarded")}
        self.assertEqual(whole, {"original": 0, "warned": 3, "guarded": 5})


if __name__ == "__main__":
    unittest.main()
