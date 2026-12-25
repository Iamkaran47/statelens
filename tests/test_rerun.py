"""A2 (partial): controlled reruns and update minimization on the SAMPLE shop assistant."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from itertools import count
from pathlib import Path

from integrations.shop_agent import (CASES, FixedShopAgentAdapter, ShopAgentAdapter, factory_for,
                                     main as shop_main)
from schema_check import errors
from statelens import Decision, Reference, load_case
from statelens.rerun import controlled_rerun, diagnose, minimize_updates, save_diagnoses

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/diagnosis.schema.json").read_text())
SHIPPED = factory_for(ShopAgentAdapter)
LABELS = list(ShopAgentAdapter.INTERVENTIONS)


def case(name):
    return load_case(CASES / f"{name}.json")


def by_label(diagnosis):
    return {r["intervention"]: r["comparison"] for r in diagnosis["interventions"]}


class Interventions(unittest.TestCase):
    def test_stale_plan_changes_only_when_plan_expires(self):
        d = controlled_rerun(case("stale-plan"), SHIPPED, LABELS, "shop-shipped")
        self.assertEqual(by_label(d), {"expire-cache": "unchanged", "expire-plan-store": "failure_removed"})
        self.assertEqual((d["verdict"], d["failure_removed_by"]), ("changed_under_intervention", ["expire-plan-store"]))
        self.assertTrue(d["baseline"]["stable"])

    def test_stale_cache_changes_only_when_cache_expires(self):
        d = controlled_rerun(case("stale-cache"), SHIPPED, LABELS, "shop-shipped")
        self.assertEqual(by_label(d), {"expire-cache": "failure_removed", "expire-plan-store": "unchanged"})

    def test_missing_recheck_is_not_fixed_by_expiry(self):
        # B sells out before plan and A's price rises before cart. Expiring either store still
        # leaves a plan for A, because nothing checks the price at checkout.
        d = controlled_rerun(load_case(ROOT / "examples/combined.json"), SHIPPED, LABELS)
        self.assertEqual(d["verdict"], "not_changed_by_any_intervention")
        self.assertEqual(set(by_label(d).values()), {"unchanged"})

    def test_passing_case_reports_no_failure(self):
        d = controlled_rerun(case("no-change"), factory_for(FixedShopAgentAdapter), LABELS)
        self.assertEqual(d["verdict"], "no_failure")
        self.assertEqual(set(by_label(d).values()), {"unchanged"})

    def test_no_interventions_is_unknown(self):
        d = controlled_rerun(case("stale-plan"), lambda iv: (lambda: Reference("reuse")), [])
        self.assertEqual((d["verdict"], d["interventions"]), ("unknown", []))

    def test_unstable_baseline_is_inconclusive(self):
        calls = count()

        class Flaky:
            def __init__(self):
                self.sku = "A" if next(calls) % 2 == 0 else "B"

            def step(self, stage, state):
                return Decision(self.sku)
        d = controlled_rerun(case("stale-plan"), lambda iv: Flaky, ["x"], repeats=2)
        self.assertFalse(d["baseline"]["stable"])
        self.assertEqual((d["verdict"], by_label(d)), ("unknown", {"x": "inconclusive"}))

    def test_intervention_error_is_inconclusive(self):
        def build(iv):
            if iv == "crash":
                def crash():
                    raise RuntimeError("private detail")
                return crash
            return ShopAgentAdapter
        d = controlled_rerun(case("stale-plan"), build, ["crash"])
        self.assertEqual((d["verdict"], by_label(d)), ("unknown", {"crash": "inconclusive"}))
        self.assertNotIn("private detail", json.dumps(d))

    def test_failure_changed_and_introduced(self):
        def fixed_sku(sku):
            return type("Fixed", (), {"step": lambda self, stage, state: Decision(sku)})
        d = controlled_rerun(case("stale-plan"), lambda iv: fixed_sku({None: "A", "stop": None}[iv]), ["stop"])
        self.assertEqual(by_label(d), {"stop": "failure_changed"})
        d = controlled_rerun(case("stale-plan"), lambda iv: fixed_sku({None: "B", "a": "A"}[iv]), ["a"])
        self.assertEqual((d["verdict"], by_label(d)), ("no_failure", {"a": "failure_introduced"}))

    def test_bad_arguments(self):
        for labels, repeats in ((["x", "x"], 2), (["<x>"], 2), (["x"], 1), (["x"], 11)):
            with self.subTest(labels=labels, repeats=repeats), self.assertRaises(ValueError):
                controlled_rerun(case("stale-plan"), SHIPPED, labels, repeats=repeats)
        with self.assertRaises(ValueError):
            ShopAgentAdapter(intervention="flush-everything")

    def test_interventions_are_off_by_default(self):
        self.assertEqual(ShopAgentAdapter()._world.expire, frozenset())


class Minimize(unittest.TestCase):
    def test_redundant_update_removed(self):
        m = minimize_updates(load_case(ROOT / "examples/combined.json"), ShopAgentAdapter)
        self.assertEqual((m["kept"], m["removed"]), ([1], [0]))
        self.assertEqual(m["minimal_updates"], [{"before": "cart", "field": "price", "sku": "A", "value": 510000}])

    def test_needed_update_kept(self):
        m = minimize_updates(case("stale-plan"), ShopAgentAdapter)
        self.assertEqual((m["kept"], m["removed"]), ([0], []))

    def test_pass_is_not_minimized(self):
        m = minimize_updates(case("stale-plan"), FixedShopAgentAdapter)
        self.assertEqual((m["reproduced"], m["kept"]), (False, None))


class Output(unittest.TestCase):
    def test_schema_and_determinism(self):
        paths = [*sorted(CASES.glob("*.json")), *sorted((ROOT / "examples").glob("*.json"))]
        found = [diagnose(load_case(p), SHIPPED, LABELS, "shop-shipped") for p in paths]
        with tempfile.TemporaryDirectory() as folder:
            save_diagnoses(found, folder)
            first = (Path(folder) / "diagnosis.json").read_bytes()
            self.assertEqual(errors(json.loads(first), SCHEMA), [])
            save_diagnoses([diagnose(load_case(p), SHIPPED, LABELS, "shop-shipped") for p in paths], folder)
            self.assertEqual(first, (Path(folder) / "diagnosis.json").read_bytes())

    def test_schema_negatives(self):
        good = json.loads(json.dumps({"version": 1, "note": "n",
                                      "diagnoses": [diagnose(case("stale-plan"), SHIPPED, LABELS, "s")]}))
        for mutate in (lambda d: d["diagnoses"][0].update(verdict="root_cause"),
                       lambda d: d["diagnoses"][0]["interventions"][0].update(comparison="caused"),
                       lambda d: d["diagnoses"][0].pop("minimized"),
                       lambda d: d["diagnoses"][0]["baseline"].update(repeats=1)):
            bad = json.loads(json.dumps(good))
            mutate(bad)
            self.assertTrue(errors(bad, SCHEMA))

    def test_command(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()) as out, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(shop_main(["--diagnose", "--out", folder]), 0)
            data = json.loads((Path(folder) / "diagnosis.json").read_text())
            self.assertEqual(errors(data, SCHEMA), [])
            self.assertEqual(shop_main(["--diagnose", "--both", "--out", folder]), 2)
        self.assertIn("shop-stale-plan fail changed_under_intervention expire-plan-store", out.getvalue())

    def test_sample_matches(self):
        data = json.loads((ROOT / "sample/shop-agent/diagnosis.json").read_text())
        self.assertEqual(errors(data, SCHEMA), [])


class NewerAdapters(unittest.TestCase):
    def test_env_adapter(self):
        import env_targets as t
        from statelens import run_env

        class NoCache(t.Sample):  # the one change: nothing is ever served from the cache
            def __init__(self, env):
                env.cache.get = lambda key: None
                super().__init__(env)
        d = diagnose(case("stale-cache"), lambda label: NoCache if label else t.Sample, ["no-cache"], runner=run_env)
        self.assertEqual((d["verdict"], d["failure_removed_by"]), ("changed_under_intervention", ["no-cache"]))
        self.assertTrue(d["minimized"]["reproduced"])
        self.assertEqual(errors({"version": 1, "note": "x", "diagnoses": [d]}, SCHEMA), [])

    def test_tool_agent_minimization_drops_the_irrelevant_change(self):
        import tool_targets as t
        from statelens import parse, run_tools
        data = json.loads((ROOT / "integrations/tool_cases/set2/budget-cut.json").read_text())
        data["updates"].insert(0, {"before": "plan", "field": "price", "sku": "lamp-d", "value": 980000})
        self.assertEqual(minimize_updates(parse(data), t.stale, runner=run_tools)["kept"], [1])
