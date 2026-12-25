"""The drafted cases do what experiments/third/README.md says, and the reviewer's files match them."""
import contextlib
import csv
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path

import tool_targets as t
from statelens import load_case, run_tools
from statelens.runner import evaluate

HERE = Path(__file__).resolve().parents[1] / "experiments/third"
spec = importlib.util.spec_from_file_location("third_review", HERE / "review.py")
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)
CASES = {p.stem: load_case(p) for p in sorted((HERE / "cases").glob("*.json"))}


class Cases(unittest.TestCase):
    def test_changes_matter_and_controls_do_not(self):
        controls = [n for n in CASES if "control" in n]
        self.assertEqual((len(CASES), len(controls)), (24, 6))
        self.assertEqual(sum(len(c.updates) == 2 for n, c in CASES.items() if n not in controls), 4)
        for name, case in CASES.items():
            self.assertEqual(run_tools(case, t.stale)["status"], "pass" if name in controls else "fail", name)
            self.assertEqual(run_tools(case, t.rereads)["status"], "pass", name)


class Review(unittest.TestCase):
    def compare(self, rows):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "answers.csv"
            with path.open("w", encoding="utf8", newline="") as handle:
                csv.writer(handle).writerows([review.FIELDS, *rows])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                return review.main(["compare", str(path)]), out.getvalue()

    def test_sheet_is_current_and_reveals_no_names_or_answers(self):
        text = (HERE / "review/cases.md").read_text(encoding="utf8")
        self.assertEqual(text, review.sheet())
        for name in CASES:
            self.assertNotIn(name, text)

    def test_compare_finds_a_disagreement_and_a_gap(self):
        right = {n: ";".join(evaluate(review.final(c), None)[0]) or "none" for n, c in review.cases().items()}
        self.assertEqual(self.compare([(n, a, "") for n, a in right.items()])[0], 0)
        code, text = self.compare([(n, "nothing-like-it" if n == "R01" else a, "")
                                   for n, a in right.items() if n != "R02"])
        self.assertEqual(code, 1)
        self.assertIn("22 agree, 1 differ, 1 unanswered", text)


if __name__ == "__main__":
    unittest.main()
