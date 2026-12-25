"""v0.1 quickstart: `python3 -m integrations.shop_agent --demo`. Offline, no model calls."""
import contextlib
import io
import json
import os
import re
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import integrations.shop_agent as shop
from statelens import load_case, run
from statelens.report import render_launch
from schema_check import errors

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = Path("runs") / "quickstart"


def refuse(*args, **kwargs):
    raise AssertionError("network access attempted")


def offline():
    stack = contextlib.ExitStack()
    for target, name in ((socket.socket, "connect"), (socket, "create_connection"),
                         (socket, "getaddrinfo")):
        stack.enter_context(mock.patch.object(target, name, refuse))
    return stack


def demo(*argv):
    """Run the CLI offline, return (exit code, stdout)."""
    out = io.StringIO()
    with offline(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = shop.main(["--demo", *argv])
    return code, out.getvalue()


def load(folder, name):
    return json.loads((Path(folder) / name).read_text(encoding="utf8"))


def sections(html, attr):
    """Split the report into blocks keyed by a data attribute value."""
    parts = re.split(rf'(?=<[a-z]+[^>]* {attr}=")', html)
    found = {}
    for part in parts[1:]:
        key = re.match(rf'<[a-z]+[^>]* {attr}="([^"]*)"', part).group(1)
        found[key] = part
    return found


class Quickstart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "q"

    def tearDown(self):
        self.tmp.cleanup()

    def test_reproduces_failure_and_fix(self):
        code, text = demo("--out", str(self.out))
        self.assertEqual(code, 0, text)
        self.assertIn("proposes A at INR 4,500.00", text)
        self.assertIn("FAIL OVER_BUDGET", text)
        self.assertIn("proposes B at INR 2,500.00", text)
        self.assertIn("Budget INR 5,000.00 -> INR 3,000.00", text)
        self.assertIn(f"Report {(self.out / 'report.html').as_posix()}", text)
        runs = load(self.out, "results.json")["runs"]
        original, corrected = runs
        self.assertEqual((original["status"], original["violations"]), ("fail", ["OVER_BUDGET"]))
        self.assertEqual(original["timeline"][-1]["decision"]["sku"], "A")
        self.assertEqual((corrected["status"], corrected["violations"]), ("pass", []))
        self.assertEqual(corrected["timeline"][-1]["decision"]["sku"], "B")
        self.assertNotIn("UNEXPECTED", text)

    def test_both_versions_use_one_fixture(self):
        seen = []

        def spy(case, factory, name="custom", **kw):
            seen.append(case)
            return run(case, factory, name, **kw)
        with mock.patch.object(shop, "run", spy):
            code, _ = demo("--out", str(self.out))
        self.assertEqual(code, 0)
        self.assertIs(seen[0], seen[1])
        self.assertEqual(seen[0], load_case(shop.DEMO_FIXTURE))
        original, corrected = load(self.out, "results.json")["runs"]
        self.assertEqual(original["case"], corrected["case"])
        self.assertEqual(original["initial"], corrected["initial"])
        self.assertEqual([t["state"] for t in original["timeline"]],
                         [t["state"] for t in corrected["timeline"]])

    def test_unexpected_outcome_exits_nonzero(self):
        code, text = demo(str(ROOT / "integrations/cases/no-change.json"), "--out", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("UNEXPECTED", text)
        swapped = {"shop-model-shipped": shop.DEMO_EXPECTED["shop-model-revalidating"],
                   "shop-model-revalidating": shop.DEMO_EXPECTED["shop-model-shipped"]}
        with offline(), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(shop.run_demo(out=self.out, expected=swapped), 1)

    def test_adapter_error_exits_nonzero(self):
        class Broken(shop.ReplayFixedShopAgentAdapter):
            def step(self, stage, state):
                raise RuntimeError("secret detail")
        adapters = {**shop.ADAPTERS, "shop-model-revalidating": Broken}
        with mock.patch.object(shop, "ADAPTERS", adapters):
            code, text = demo("--out", str(self.out))
        self.assertEqual(code, 2)
        self.assertNotIn("secret detail", text)
        self.assertNotIn("secret detail", (self.out / "results.json").read_text(encoding="utf8"))

    def test_report_failure_exits_nonzero_and_leaves_no_report(self):
        demo("--out", str(self.out))
        self.assertTrue((self.out / "report.html").exists())
        with mock.patch.object(shop, "render_launch", side_effect=KeyError("x")):
            code, _ = demo("--out", str(self.out))
        self.assertEqual(code, 2)
        for name in shop.DEMO_FILES:
            self.assertFalse((self.out / name).exists(), name)

    def test_bad_arguments(self):
        for argv in (["--fixed"], ["--diagnose"], ["a.json", "b.json"]):
            with self.assertRaises(SystemExit) as raised, \
                    contextlib.redirect_stderr(io.StringIO()):
                shop.main(["--demo", *argv])
            self.assertEqual(raised.exception.code, 2)
        code, _ = demo(str(Path(self.tmp.name) / "missing.json"), "--out", str(self.out))
        self.assertEqual(code, 2)

    def test_documented_paths_and_reference_output(self):
        cwd = os.getcwd()
        try:
            os.chdir(self.tmp.name)
            code, text = demo()
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0, text)
        folder = Path(self.tmp.name) / DOC_PATH
        for name in shop.DEMO_FILES:
            self.assertTrue((folder / name).stat().st_size > 0, name)
            self.assertEqual((folder / name).read_bytes(),
                             (ROOT / "sample" / "quickstart" / name).read_bytes(), name)
        self.assertIn(f"Report {(DOC_PATH / 'report.html').as_posix()}", text)

    def test_outputs_match_schemas(self):
        demo("--out", str(self.out))
        for name, schema in (("results.json", "results.v2.schema.json"),
                             ("diagnosis.json", "diagnosis.schema.json"),
                             ("manifest.json", "manifest.schema.json")):
            spec = json.loads((ROOT / "schemas" / schema).read_text(encoding="utf8"))
            self.assertEqual(errors(load(self.out, name), spec), [], name)
        self.assertEqual(load(self.out, "manifest.json")["model_provider_calls"], 0)

    def test_readme_documents_the_command(self):
        readme = (ROOT / "README.md").read_text(encoding="utf8")
        self.assertIn("python3 -m integrations.shop_agent --demo", readme)
        self.assertIn("runs/quickstart/report.html", readme)


class Report(unittest.TestCase):
    """The report is rendered from the runs it is given, not from expectations."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name)
        with offline(), contextlib.redirect_stdout(io.StringIO()):
            assert shop.run_demo(out=out) == 0
        cls.html = (out / "report.html").read_text(encoding="utf8")
        cls.runs = load(out, "results.json")["runs"]
        cls.diagnoses = load(out, "diagnosis.json")["diagnoses"]
        cls.manifest = load(out, "manifest.json")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def render(self, runs, diagnoses=None):
        labels = [("Original", runs[0]), ("Corrected", runs[1])]
        return render_launch(labels, self.diagnoses if diagnoses is None else diagnoses,
                             self.manifest, shop.INTERVENTION_TEXT, "fixture.json")

    def test_cards_match_results(self):
        cards = sections(self.html, "data-adapter")
        self.assertEqual(set(cards), {r["adapter"] for r in self.runs})
        for r in self.runs:
            card = cards[r["adapter"]]
            sku = r["timeline"][-1]["decision"]["sku"]
            self.assertIn(f'data-status="{r["status"]}"', card)
            self.assertIn(f'data-proposed="{sku}"', card)
            self.assertIn(f"SKU {sku} at", card)
            self.assertIn(r["status"].upper(), card)

    def test_reads_match_captured_observations(self):
        blocks = sections(self.html, "data-evidence")
        for r in self.runs:
            ops = re.findall(r'<tr[^>]* data-op="([^"]*)"', blocks[r["adapter"]])
            self.assertEqual(ops, [o["op"] for o in r["observations"]])
            self.assertIn("CAPTURED BY TEST DOUBLES", blocks[r["adapter"]])
            self.assertIn("CLAIMED BY AGENT", blocks[r["adapter"]])
        self.assertIn("₹5,000.00 → ₹3,000.00", self.html)

    def test_reruns_show_which_intervention_changed_each_outcome(self):
        blocks = sections(self.html, "data-diagnosis")
        self.assertEqual(set(blocks), {"incident-budget-cut-stale-plan", "shop-stale-cache",
                                       "sold-out-and-price-rise"})
        for d in self.diagnoses:
            for i in d["interventions"]:
                self.assertIn(f'data-intervention="{i["intervention"]}" '
                              f'data-comparison="{i["comparison"]}"', blocks[d["case"]])
        self.assertIn('data-intervention="expire-plan-store" data-comparison="failure_removed"',
                      blocks["incident-budget-cut-stale-plan"])
        self.assertIn('data-intervention="expire-cache" data-comparison="failure_removed"',
                      blocks["shop-stale-cache"])
        neither = blocks["sold-out-and-price-rise"]
        self.assertEqual(neither.count('data-comparison="unchanged"'), 2)
        self.assertIn("The cause remains open", neither)
        self.assertNotIn("caused by", self.html.lower())

    def test_before_and_after_comes_first(self):
        first = self.html.index("<section>")
        self.assertLess(self.html.index("Before and after"), self.html.index("What changed, step by step"))
        self.assertLess(self.html.index('data-adapter="'), self.html.index('data-evidence="'))
        self.assertLess(first, self.html.index('data-adapter="'))
        # Evidence is collapsed behind a native, keyboard-operable summary element.
        self.assertRegex(self.html, r'<details data-evidence="[^"]+"><summary>')
        self.assertIn("summary:focus-visible", self.html)

    def test_benchmark_section_matches_its_results(self):
        bench = load(Path(self.tmp.name) / "benchmark", "results.json")
        self.assertEqual(bench["version"], 1)
        for adapter in ("shop-shipped", "shop-revalidating"):
            mine = [r for r in bench["runs"] if r["adapter"] == adapter]
            passed = sum(r["status"] == "pass" for r in mine)
            self.assertEqual(len(mine), 18)
            self.assertIn(f'<tr data-bench="{adapter}"><td>', self.html)
            row = self.html.split(f'<tr data-bench="{adapter}">', 1)[1].split("</tr>", 1)[0]
            self.assertIn(f"<td>{passed}/18</td>", row)
        self.assertIn("scripted", self.html.split("Sample-app performance", 1)[1].split("</section>", 1)[0])
        cases = {a: [r["case"] for r in bench["runs"] if r["adapter"] == a]
                 for a in ("shop-shipped", "shop-revalidating")}
        self.assertEqual(cases["shop-shipped"], cases["shop-revalidating"])

    def test_changed_input_changes_report(self):
        runs = json.loads(json.dumps(self.runs))
        runs[0]["timeline"][-1]["decision"]["sku"] = "B"
        runs[0].update(status="pass", violations=[], observations=None,
                       evidence={**runs[0]["evidence"], "capture": "unknown", "stale": [],
                                 "consistent_with": []})
        html = self.render(runs)
        card = sections(html, "data-adapter")["shop-model-shipped"]
        self.assertIn('data-proposed="B"', card)
        self.assertIn('data-status="pass"', card)
        self.assertIn("unknown: no reads were captured", sections(html, "data-evidence")["shop-model-shipped"])
        self.assertIn("unknown: no controlled reruns", self.render(self.runs, diagnoses=[]))

    def test_benchmark_on_different_cases_refused(self):
        bench = load(Path(self.tmp.name) / "benchmark", "results.json")["runs"]
        a, b = bench[:18], json.loads(json.dumps(bench[18:]))
        b[0]["case"] = "other"
        with self.assertRaises(ValueError):
            render_launch([("Original", self.runs[0]), ("Corrected", self.runs[1])], self.diagnoses,
                          self.manifest, shop.INTERVENTION_TEXT, "f.json",
                          {"note": "n", "path": "p", "versions": [("O", a), ("C", b)]})

    def test_unknown_claimed_versions(self):
        runs = json.loads(json.dumps(self.runs))
        runs[0]["timeline"][-1]["decision"].update(budget_rev=None, catalog_rev=None)
        block = sections(self.render(runs), "data-evidence")["shop-model-shipped"]
        self.assertIn("budget unknown · catalog unknown", block)

    def test_different_fixtures_refused(self):
        runs = json.loads(json.dumps(self.runs))
        runs[1]["case"] = "other-case"
        with self.assertRaises(ValueError):
            self.render(runs)
        runs = json.loads(json.dumps(self.runs))
        runs[1]["timeline"][-1]["state"]["budget"] = 1
        with self.assertRaises(ValueError):
            self.render(runs)

    def test_text_is_escaped(self):
        runs = json.loads(json.dumps(self.runs))
        runs[0]["adapter"] = "<script>x</script>"
        html = self.render(runs)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script", self.html)

    def test_standalone_file(self):
        for marker in ("http://", "https://", "src=", "<link", "<script", "@import"):
            self.assertNotIn(marker, self.html)



class Smoke(unittest.TestCase):
    """integrations.smoke must pass on the real demo and fail when the demo is broken."""

    def test_passes_offline(self):
        from integrations import smoke
        with tempfile.TemporaryDirectory() as folder, offline():
            self.assertEqual(smoke.check(Path(folder)), [])

    def test_broken_corrected_version_fails(self):
        from integrations import smoke
        adapters = {**shop.ADAPTERS, "shop-model-revalidating": shop.ReplayShopAgentAdapter}
        with tempfile.TemporaryDirectory() as folder, offline(), \
                mock.patch.object(shop, "ADAPTERS", adapters):
            problems = smoke.check(Path(folder))
        self.assertTrue(problems)
        self.assertTrue(any("demo exit 1" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
