"""Regression exporter: proposes a test as a diff, validates every input, never interpolates code."""
import importlib.util
import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from statelens.cli import main
from statelens.export import proposed_diff, render_test

ROOT = Path(__file__).resolve().parents[1]
INCIDENT = "sample_agent/incidents/budget-cut-stale-plan.json"
SHIPPED = "integrations.shop_agent:ShopAgentAdapter"
FIXED = "integrations.shop_agent:FixedShopAgentAdapter"


class Export(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "tests").mkdir()
        target = self.root / INCIDENT
        target.parent.mkdir(parents=True)
        shutil.copy(ROOT / INCIDENT, target)

    def render(self, **overrides):
        args = dict(fixture=INCIDENT, out="tests/test_incident.py", adapter=SHIPPED,
                    expect_violations=["OVER_BUDGET"], expect_sku="A", fixed_adapter=FIXED,
                    root=self.root)
        args.update(overrides)
        return render_test(**args)

    def load_and_run(self, path, source):
        file = self.root / path
        file.write_text(source)
        spec = importlib.util.spec_from_file_location("exported_test", file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        suite = unittest.defaultTestLoader.loadTestsFromModule(module)
        result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        return result

    def test_generated_test_runs_red_then_green(self):
        result = self.load_and_run(*self.render())
        self.assertEqual((result.testsRun, len(result.failures), len(result.errors)), (2, 0, 0))

    def test_newer_kinds_run_red_then_green(self):
        lamp = "sample_agent/incidents/lamp.json"
        shutil.copy(ROOT / "integrations/tool_cases/set2/budget-cut.json", self.root / lamp)
        for kind, change in (("env", dict(adapter="env_targets:Sample", fixed_adapter="env_targets:FixedSample")),
                             ("tools", dict(adapter="tool_targets:stale", fixed_adapter="tool_targets:rereads",
                                            fixture=lamp, expect_sku="lamp-a"))):
            result = self.load_and_run(*self.render(kind=kind, out=f"tests/test_{kind}.py", **change))
            self.assertEqual((result.testsRun, len(result.failures), len(result.errors)), (2, 0, 0), kind)
        with self.assertRaises(ValueError):  # a cart-timed case cannot run with a tool agent
            self.render(kind="tools")

    def test_wrong_expectation_fails(self):
        result = self.load_and_run(*self.render(expect_sku="B"))
        self.assertEqual(len(result.failures), 1)
        result = self.load_and_run(*self.render(out="tests/test_two.py", fixed_adapter=SHIPPED))
        self.assertEqual(len(result.failures), 1)

    def test_generated_source_compiles_without_fixed(self):
        path, source = self.render(fixed_adapter=None)
        compile(source, path, "exec")
        self.assertNotIn("test_green_after_fix", source)

    def test_stop_expectation(self):
        path, source = self.render(expect_sku=None, expect_violations=["MISSED_OPTION"])
        self.assertIn("EXPECTED_SKU = None", source)

    def test_diff_is_new_file(self):
        diff = proposed_diff(*self.render())
        self.assertTrue(diff.startswith("--- /dev/null\n+++ b/tests/test_incident.py\n"))
        self.assertFalse((self.root / "tests/test_incident.py").exists())

    def test_rejected_inputs(self):
        (self.root / "tests/test_exists.py").write_text("")
        (self.root / "bad.json").write_text("{}")
        bad = {
            "traversal": dict(fixture="../x.json"),
            "absolute": dict(fixture=str(ROOT / INCIDENT)),
            "not json": dict(fixture="README.md"),
            "missing": dict(fixture="nope.json"),
            "invalid case": dict(fixture="bad.json"),
            "quote in path": dict(fixture="a'b.json"),
            "out outside tests": dict(out="src/test_x.py"),
            "out name": dict(out="tests/incident.py"),
            "out traversal": dict(out="tests/../test_x.py"),
            "out exists": dict(out="tests/test_exists.py"),
            "code in module": dict(adapter="os;import sys:X"),
            "code in class": dict(adapter="integrations.shop_agent:X()"),
            "no class": dict(adapter="integrations.shop_agent"),
            "keyword": dict(adapter="integrations.shop_agent:class"),
            "unknown violation": dict(expect_violations=["ROOT_CAUSE"]),
            "duplicate violation": dict(expect_violations=["OVER_BUDGET", "OVER_BUDGET"]),
            "no violation": dict(expect_violations=[]),
            "unknown sku": dict(expect_sku="Z"),
            "stop with proposal code": dict(expect_sku=None),
            "proposal with stop code": dict(expect_violations=["MISSED_OPTION"]),
            "bad fixed": dict(fixed_adapter="x:1y"),
        }
        for label, override in bad.items():
            with self.subTest(label), self.assertRaises(ValueError):
                self.render(**override)

    def test_cli(self):
        args = ["export", INCIDENT, "--out", "tests/test_cli_export.py", "--adapter", SHIPPED,
                "--fixed-adapter", FIXED, "--expect-violation", "OVER_BUDGET", "--expect-sku", "A"]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(args), 0)
        self.assertIn("+class Regression_incident_budget_cut_stale_plan", out.getvalue())
        self.assertFalse((ROOT / "tests/test_cli_export.py").exists())
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main([*args[:2], "--out", "../evil.py", *args[4:]]), 2)
        self.assertIn("Export refused", err.getvalue())
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main([*args, "--expect-stop"])
