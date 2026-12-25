"""Adapters that never receive the facts: StateLens owns the sources, the read log and the cart."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import env_targets as t
from schema_check import errors
from statelens import demo_cases, load_case, run, run_env, run_isolated
from statelens.cli import main
from statelens.env import Environment
from statelens.report import save

ROOT = Path(__file__).resolve().parents[1]
CUT = load_case(ROOT / "examples/budget-cut.json")  # A 4,500 and B 2,500; budget drops to 3,000 at cart
SCHEMA = json.loads((ROOT / "schemas/results.v4.schema.json").read_text(encoding="utf8"))
T = "env_targets:"


def check_schema(test, results):
    with tempfile.TemporaryDirectory() as folder:
        save(results, folder)
        data = json.loads((Path(folder) / "results.json").read_text(encoding="utf8"))
        html = (Path(folder) / "report.html").read_text(encoding="utf8")
    test.assertEqual(data["version"], 4)
    test.assertEqual(errors(data, SCHEMA), [])
    return data, html


class Verdicts(unittest.TestCase):
    def test_sample_app_scores_match_the_old_adapter(self):
        from integrations.shop_agent import FixedShopAgentAdapter, ShopAgentAdapter
        for new, old, want in ((t.Sample, ShopAgentAdapter, 12), (t.FixedSample, FixedShopAgentAdapter, 18)):
            passed = 0
            for case in demo_cases():
                a, b = run_env(case, new), run(case, old, observe=True)
                self.assertEqual((a["status"], a["violations"], a["allowed"]),
                                 (b["status"], b["violations"], b["allowed"]), case.id)
                self.assertEqual(a["action"]["sku"], b["timeline"][-1]["decision"]["sku"], case.id)
                passed += a["status"] == "pass"
            self.assertEqual(passed, want)

    def test_facts_are_only_available_through_logged_reads(self):
        result = run_env(CUT, t.ReadsAtCart)
        self.assertEqual(result["status"], "pass")
        self.assertEqual([(r["stage"], r["source"], r["returned_rev"]) for r in result["observations"]],
                         [("cart", "profile", 1), ("cart", "catalog", 1)])
        blind = run_env(CUT, t.Blind)
        self.assertEqual((blind["status"], blind["violations"]), ("fail", ["OVER_BUDGET"]))
        self.assertEqual(blind["observations"], [])
        self.assertEqual(blind["evidence"]["capture"], "harness")
        self.assertIn("NO_FRESH_PROFILE_READ", blind["evidence"]["consistent_with"])

    def test_no_change_and_no_match_controls(self):
        cases = {c.id: c for c in demo_cases()}
        self.assertEqual(run_env(cases["unchanged-cart"], t.Blind)["status"], "pass")
        stop = run_env(cases["no-match-cart"], t.FixedSample)
        self.assertEqual((stop["status"], stop["action"]), ("pass", {"kind": "stop", "sku": None}))

    def test_unknown_sku_is_a_verdict(self):
        self.assertEqual(run_env(CUT, t.Unknown)["violations"], ["UNKNOWN_SKU"])

    def test_constructor_reads_are_logged_before_any_update(self):
        case = next(c for c in demo_cases() if c.id == "budget-cut-search")
        [read] = run_env(case, t.ReadsInConstructor)["observations"]
        self.assertEqual((read["stage"], read["source_rev"]), ("search", 0))


class Misuse(unittest.TestCase):
    CASES = (("NoCall", "cart", "MissingCartCall"), ("Twice", "cart", "MultipleCartCalls"),
             ("Early", "plan", "EarlyCartCall"), ("Quantity", "cart", "InvalidCartCall"),
             ("BadSku", "cart", "InvalidCartCall"), ("ManyReads", "cart", "TooManyReads"),
             ("Raises", "cart", "RuntimeError"), ("RaisesInConstructor", "init", "KeyError"))

    def test_misuse_is_an_error_and_never_a_verdict(self):
        results = []
        for name, stage, kind in self.CASES:
            result = run_env(CUT, getattr(t, name), name)
            self.assertEqual(result["error"], {"stage": stage, "type": kind}, name)
            self.assertEqual((result["status"], result["action"], result["violations"]), ("error", None, []))
            self.assertNotIn("Jane", json.dumps(result))
            results.append(result)
        check_schema(self, results)

    def test_an_old_adapter_is_an_error_not_a_pass(self):
        from examples.adapter import MyAgent
        self.assertEqual(run_env(CUT, MyAgent)["error"], {"stage": "init", "type": "TypeError"})


class Sources(unittest.TestCase):
    def test_nothing_public_holds_the_facts(self):
        env = Environment(CUT)
        self.assertEqual({n for n in dir(env) if not n.startswith("_")},
                         {"profile", "catalog", "cache", "plan_store", "cart"})
        self.assertFalse([n for n in dir(env.profile.read()) if "rev" in n])

    def test_store_keeps_old_values_and_logs_their_age(self):
        class Caches(t.Base):
            def step(self, stage):
                if stage == "search":
                    self.env.cache.get("k")
                    value = [1]
                    self.env.cache.set("k", value)
                    value.append(2)  # a stored value must not change behind the store's back
                if stage == "cart":
                    got = self.env.cache.get("k")
                    assert got == [1]
                    self.env.cart.stop()
        result = run_env(CUT, Caches)
        self.assertEqual([(r["result"], r["source_rev"], r["returned_rev"]) for r in result["observations"]],
                         [("miss", 0, None), ("value", 1, 0)])
        self.assertEqual(result["evidence"]["stale"], [1])

    def test_sources_refuse_use_after_the_run(self):
        kept = []

        class Keeps(t.Blind):
            def __init__(self, env):
                super().__init__(env)
                kept.append(env)
        result = run_env(CUT, Keeps)
        with self.assertRaises(RuntimeError):
            kept[0].profile.read()
        self.assertEqual(result["observations"], [])


class Isolated(unittest.TestCase):
    def test_same_as_in_process(self):
        for name in ("Sample", "FixedSample", "ReadsInConstructor", *(c[0] for c in Misuse.CASES)):
            isolated = run_isolated(CUT, T + name, "same", timeout=30, env=True)
            self.assertEqual(isolated, run_env(CUT, getattr(t, name), "same"), name)

    def test_worker_cannot_certify_its_own_verdict(self):
        with mock.patch("statelens.isolation.RUN_TARGET", T + "forged"):
            result = run_isolated(CUT, T + "Blind", timeout=30, env=True)
        self.assertEqual(result["error"], {"stage": "worker", "type": "WorkerOutput"})

    def test_timeout_stays_a_v3_result(self):
        result = run_isolated(CUT, T + "Hangs", timeout=1.0, env=True)
        self.assertEqual((result["version"], result["error"]["type"]), (3, "WorkerTimeout"))


class CommandAndReport(unittest.TestCase):
    def test_check(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, want in (("Sample", 1), ("FixedSample", 0), ("NoCall", 2)):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    code = main(["check", str(ROOT / "integrations/cases/stale-plan.json"),
                                 "--env-adapter", T + name, "--out", folder])
                self.assertEqual(code, want, name)

    def test_report_and_mixed_envelope(self):
        from integrations.shop_agent import ShopAgentAdapter
        data, html = check_schema(self, [run_env(CUT, t.Sample, "new"), run(CUT, ShopAgentAdapter, "old", observe=True),
                                         run(CUT, ShopAgentAdapter, "older")])
        self.assertEqual([r["version"] for r in data["runs"]], [4, 2, 1])
        self.assertIn("logged by StateLens", html)
        self.assertIn("logged by the adapter&#x27;s own test doubles", html)

    def test_forged_shapes_are_rejected_by_the_schema(self):
        good = json.loads(json.dumps(run_env(CUT, t.Blind)))
        for change in ({"action": {"kind": "stop", "sku": "A"}}, {"action": {"kind": "add", "sku": None}},
                       {"observations": None}, {"evidence": {**good["evidence"], "capture": "observed"}}):
            self.assertNotEqual(errors({"version": 4, "runs": [{**good, **change}]}, SCHEMA), [], change)


if __name__ == "__main__":
    unittest.main()
