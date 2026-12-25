"""P05: independently observed reads, results format v2, schema checks and negative tests."""
import json
import unittest
from pathlib import Path

from integrations.shop_agent import CASES, FixedShopAgentAdapter, ShopAgentAdapter
from schema_check import errors
from statelens import Decision, Read, Reference, demo_cases, load_case, parse, run
from statelens.report import render

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_V1 = json.loads((ROOT / "schemas/results.schema.json").read_text())
SCHEMA_V2 = json.loads((ROOT / "schemas/results.v2.schema.json").read_text())
CASE_SCHEMA = json.loads((ROOT / "schemas/case.schema.json").read_text())
BUDGET_CUT = load_case(CASES / "stale-plan.json")


def scripted(sku, reads, revs=(None, None)):
    """An adapter that returns a fixed decision and a fixed read log. Tests evidence handling only."""
    class Scripted:
        def step(self, stage, state):
            return Decision(sku, *revs) if stage == "cart" else Decision(sku)

        def observations(self):
            return reads
    return Scripted


def check(envelope, schema):
    """Validate the serialized form, as written by statelens.report.save."""
    return errors(json.loads(json.dumps(envelope)), schema)


def evidence_of(name, adapter):
    return run(load_case(CASES / f"{name}.json"), adapter, observe=True)["evidence"]


class Observations(unittest.TestCase):
    def test_stale_plan_and_stale_cache_are_separate(self):
        plan = evidence_of("stale-plan", ShopAgentAdapter)
        cache = evidence_of("stale-cache", ShopAgentAdapter)
        self.assertEqual(plan["consistent_with"], ["STALE_PLAN_READ", "NO_FRESH_PROFILE_READ"])
        self.assertEqual(cache["consistent_with"], ["STALE_CACHE_READ", "NO_FRESH_CATALOG_READ"])
        self.assertEqual(plan["changed"], {"profile": 1})
        self.assertEqual(cache["changed"], {"catalog": 1})

    def test_source_and_returned_revision_logged_separately(self):
        result = run(load_case(CASES / "stale-plan.json"), ShopAgentAdapter, observe=True)
        plan_loads = [o for o in result["observations"] if o["source"] == "plan_store"]
        self.assertEqual(plan_loads, [{"stage": "cart", "source": "plan_store", "op": "plan-load",
                                       "source_rev": 1, "returned_rev": 0, "result": "value"}])

    def test_stale_read_on_a_pass_is_not_blamed(self):
        for name in ("stale-plan", "stale-cache"):
            ev = evidence_of(name, FixedShopAgentAdapter)
            self.assertTrue(ev["stale"], name)
            self.assertEqual(ev["consistent_with"], [], name)

    def test_missing_observations_are_unknown(self):
        result = run(BUDGET_CUT, lambda: Reference("reuse"), observe=True)
        self.assertEqual(result["status"], "fail")
        self.assertIsNone(result["observations"])
        self.assertEqual(result["evidence"], {
            "capture": "unknown", "last_direct": {"profile": "unknown", "catalog": "unknown"},
            "changed": {}, "stale": [], "consistent_with": ["unknown"]})

    def test_unread_family_is_unknown(self):
        reads = [Read("search", "catalog", "catalog-search", 0, 0)]
        ev = run(BUDGET_CUT, scripted("A", reads), observe=True)["evidence"]
        self.assertEqual(ev["last_direct"], {"profile": "unknown", "catalog": 0})
        self.assertEqual(ev["consistent_with"], ["NO_FRESH_PROFILE_READ"])

    def test_fresh_reads_with_wrong_choice_stay_unknown(self):
        reads = [Read("cart", "profile", "profile-get", 1, 1), Read("cart", "catalog", "catalog-item", 1, 1)]
        ev = run(BUDGET_CUT, scripted("A", reads, (1, 1)), observe=True)["evidence"]
        self.assertEqual(ev["consistent_with"], ["unknown"])

    def test_irrelevant_staleness_is_not_listed(self):
        # First: the stock of A changed after the plan was written, so the stale plan read is listed.
        # Second: A was sold out from the start and only the budget changed. The plan read is still
        # older than the source, but no field relevant to SOLD_OUT moved, so it is not listed.
        data = json.loads((CASES / "stale-plan.json").read_text())
        data["updates"].append({"before": "cart", "field": "stock", "sku": "A", "value": False})
        data["updates"][0]["value"] = 500000
        reads = [Read("plan", "catalog", "catalog-search", 0, 0),
                 Read("cart", "plan_store", "plan-load", 2, 0), Read("cart", "catalog", "catalog-item", 2, 2)]
        result = run(parse(data), scripted("A", reads), observe=True)
        self.assertEqual(result["violations"], ["SOLD_OUT"])
        self.assertEqual(result["evidence"]["consistent_with"], ["STALE_PLAN_READ"])
        data["updates"] = [data["updates"][0]]
        reads = [Read("cart", "plan_store", "plan-load", 1, 0), Read("cart", "catalog", "catalog-item", 1, 1)]
        data["items"][0]["stock"] = False
        result = run(parse(data), scripted("A", reads), observe=True)
        self.assertEqual(result["violations"], ["SOLD_OUT"])
        self.assertEqual(result["evidence"]["consistent_with"], ["unknown"])

    def test_default_output_is_still_v1(self):
        result = run(BUDGET_CUT, ShopAgentAdapter)
        self.assertEqual(result["version"], 1)
        self.assertNotIn("observations", result)
        self.assertEqual(check({"version": 1, "runs": [result]}, SCHEMA_V1), [])

    def test_error_has_no_observations(self):
        class Crash(ShopAgentAdapter):
            def step(self, stage, state):
                raise RuntimeError("boom")
        result = run(BUDGET_CUT, Crash, observe=True)
        self.assertEqual(result["evidence"]["capture"], "unknown")
        self.assertEqual(result["evidence"]["consistent_with"], [])


class InvalidReads(unittest.TestCase):
    def test_rejected(self):
        bad = {
            "future source": [Read("search", "profile", "p", 1, 1)],
            "returned after source": [Read("cart", "cache", "c", 1, 2)],
            "stale direct source": [Read("cart", "profile", "p", 1, 0)],
            "miss with value": [Read("cart", "cache", "c", 1, 0, "miss")],
            "value without revision": [Read("cart", "cache", "c", 1, None)],
            "unknown source": [Read("cart", "model", "m", 1, 1)],
            "unknown stage": [Read("init", "profile", "p", 0, 0)],
            "bad op": [Read("cart", "profile", "<x>", 1, 1)],
            "bool revision": [Read("cart", "profile", "p", True, True)],
            "out of order": [Read("cart", "profile", "p", 1, 1), Read("search", "profile", "p", 0, 0)],
            "not a Read": [{"stage": "cart"}],
            "too many": [Read("search", "profile", "p", 0, 0)] * 1001,
        }
        for label, reads in bad.items():
            with self.subTest(label):
                result = run(BUDGET_CUT, scripted("B", reads), observe=True)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["error"]["stage"], "observe")
                self.assertEqual((result["violations"], result["observations"]), ([], None))

    def test_observations_method_crash(self):
        class Crash(ShopAgentAdapter):
            def observations(self):
                raise RuntimeError("private")
        result = run(BUDGET_CUT, Crash, observe=True)
        self.assertEqual(result["error"], {"stage": "observe", "type": "RuntimeError"})


class Schemas(unittest.TestCase):
    def all_v2_runs(self):
        runs = []
        for adapter in (ShopAgentAdapter, FixedShopAgentAdapter):
            runs += [run(load_case(p), adapter, "x", observe=True) for p in sorted(CASES.glob("*.json"))]
        runs.append(run(BUDGET_CUT, lambda: Reference("reuse"), observe=True))
        runs.append(run(BUDGET_CUT, scripted("B", [Read("x", "y", "z", 0, 0)]), observe=True))
        return runs

    def test_v2_outputs_match_schema(self):
        runs = self.all_v2_runs()
        self.assertEqual(check({"version": 2, "runs": runs}, SCHEMA_V2), [])
        mixed = runs + [run(BUDGET_CUT, ShopAgentAdapter)]
        self.assertEqual(check({"version": 2, "runs": mixed}, SCHEMA_V2), [])
        self.assertIn("evidence", render(mixed).lower())

    def test_v2_schema_negatives(self):
        good = run(BUDGET_CUT, ShopAgentAdapter, observe=True)
        mutations = [
            lambda r: r.pop("evidence"),
            lambda r: r["observations"][0].update(source="model"),
            lambda r: r["observations"][0].update(extra=1),
            lambda r: r["evidence"].update(consistent_with=["CAUSED_BY_CACHE"]),
            lambda r: r["evidence"]["last_direct"].update(profile="stale"),
            lambda r: r.update(version=3),
        ]
        for i, mutate in enumerate(mutations):
            with self.subTest(i):
                r = json.loads(json.dumps(good))
                mutate(r)
                self.assertTrue(errors({"version": 2, "runs": [r]}, SCHEMA_V2))
        self.assertTrue(check({"version": 1, "runs": [good]}, SCHEMA_V1))

    def test_v1_samples_and_cases_match_schemas(self):
        sample = json.loads((ROOT / "sample/results.json").read_text())
        self.assertEqual(errors(sample, SCHEMA_V1), [])
        demo = [run(c, lambda: Reference("plan")) for c in demo_cases()]
        self.assertEqual(check({"version": 1, "runs": demo}, SCHEMA_V1), [])
        paths = [*ROOT.glob("examples/*.json"), *CASES.glob("*.json"),
                 *ROOT.glob("sample_agent/incidents/*.json")]
        for path in paths:
            with self.subTest(path.name):
                self.assertEqual(errors(json.loads(path.read_text()), CASE_SCHEMA), [])

    def test_shop_samples_match_schema(self):
        data = json.loads((ROOT / "sample/shop-agent/results.json").read_text())
        self.assertEqual(errors(data, SCHEMA_V2), [])
