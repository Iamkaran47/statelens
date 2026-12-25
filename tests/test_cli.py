import io
import tempfile
import unittest
import json
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr
from statelens.cli import main

CASE = Path(__file__).resolve().parents[1] / "examples/budget-cut.json"


class Cli(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)

    def invoke(self, *args):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return main([*args, "--out", str(self.out)])

    def test_repeatable(self):
        self.assertEqual(self.invoke("demo"), 0)
        path = self.out / "results.json"
        first = path.read_bytes()
        self.assertEqual(len(json.loads(first)["runs"]), 72)
        self.assertEqual(self.invoke("demo"), 0)
        self.assertEqual(first, path.read_bytes())

    def test_exit_codes(self):
        for policy, status in [("reuse",1),("fresh",0)]:
            self.assertEqual(self.invoke("check",str(CASE),"--policy",policy), status)
        self.assertEqual(self.invoke("check",str(CASE),str(CASE),"--policy","fresh"), 2)

    def test_malformed_input(self):
        p = self.out / "case.json"
        for text in ["{}", '{"version":1,"version":2}', "[1,2]", "[", "x"*131073]:
            p.write_text(text)
            self.assertEqual(self.invoke("check",str(p),"--policy","fresh"), 2)

    def test_emit_html(self):
        self.assertEqual(self.invoke("check",str(CASE),"--policy","reuse"), 1)
        page = (self.out / "report.html").read_text()
        for token in ("OVER_BUDGET","₹3,000.00","Proposed SKU A","budget v0","<details open>"):
            self.assertIn(token, page)
