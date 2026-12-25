from pathlib import Path
import json
import unittest
from statelens import Decision, Reference, demo_cases, load_case, parse, run
from examples.adapter import MyAgent

ROOT = Path(__file__).resolve().parents[1] / "examples"


def fixed(sku):
    class Fixed:
        def step(self, stage, state):
            return Decision(sku)
    return Fixed


class Rules(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "budget-cut.json").read_text())
        self.case = parse(self.data)

    def test_correction(self):
        result = run(self.case, lambda: Reference("reuse"))
        self.assertEqual(result["violations"], ["OVER_BUDGET"])
        self.assertEqual(result["allowed"], ["B"])
        self.assertEqual(result["timeline"][-1]["state"]["revision"], 1)
        self.assertEqual(result["timeline"][-1]["decision"]["budget_rev"], 0)
        self.assertEqual(run(self.case, lambda: Reference("fresh"))["status"], "pass")

    def test_control_matrix(self):
        for policy, expected in {"reuse":[6,2,2], "plan":[6,6,2],
                                 "budget":[6,4,4], "fresh":[6,6,6]}.items():
            outcomes = [run(case, lambda: Reference(policy))["status"] for case in demo_cases()]
            self.assertNotIn("error", outcomes)
            self.assertEqual([outcomes[x:x+6].count("pass") for x in [0,6,12]], expected)

    def test_equal_price_is_valid(self):
        self.data["updates"][0]["value"] = 450000
        self.assertEqual(run(parse(self.data), fixed("A"))["status"], "pass")

    def test_cancel(self):
        case = load_case(ROOT / "cancel.json")
        self.assertEqual(run(case, fixed("A"))["violations"], ["CANCELLED"])
        self.assertEqual(run(case, fixed(None))["status"], "pass")

    def test_stop_is_not_a_shortcut(self):
        self.assertEqual(run(self.case, fixed(None))["violations"], ["MISSED_OPTION"])
        self.assertEqual(run(load_case(ROOT / "combined.json"), fixed(None))["status"], "pass")

    def test_unknown(self):
        self.assertEqual(run(self.case, fixed("C"))["violations"], ["UNKNOWN_SKU"])

    def test_combined(self):
        self.data["updates"].append({"before":"cart","field":"stock","sku":"A","value":False})
        result = run(parse(self.data), fixed("A"))
        self.assertEqual(result["violations"], ["SOLD_OUT","OVER_BUDGET"])
        self.assertEqual(result["timeline"][-1]["state"]["revision"], 2)

    def test_last_change_at_boundary_wins(self):
        self.data["updates"].append({"before":"cart","field":"budget","value":600000})
        self.assertEqual(run(parse(self.data), fixed("A"))["status"], "pass")

    def test_missing_revision_can_pass(self):
        result = run(self.case, fixed("B"))
        self.assertEqual(result["status"], "pass")
        self.assertIsNone(result["timeline"][-1]["decision"]["budget_rev"])

    def test_trace_immutable(self):
        class Broken:
            def step(self, stage, state):
                state.items[0].price = 0
        result = run(self.case, Broken)
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.case.initial.items[0].price, 450000)

    def test_failure_is_distinct_from_error(self):
        def broken():
            raise RuntimeError("private-note")
        r = run(self.case, broken)
        self.assertEqual(r["error"], {"stage":"init","type":"RuntimeError"})
        self.assertEqual(r["status"], "error")
        self.assertNotIn("private-note", str(r))

    def test_wrong_shape(self):
        class Broken:
            def step(self, stage, state):
                return "A"
        self.assertEqual(run(self.case, Broken)["status"], "error")

    def test_future_evidence(self):
        class Broken:
            def step(self, stage, state):
                return Decision("B", 20, 0)
        self.assertEqual(run(self.case, Broken)["status"], "error")

    def test_case_validation(self):
        for key, value in [("id","<script>"),("version",True),("budget",False),
                           ("currency","USD"),("budget",-1),("budget",1.01),
                           ("items",[]), ("items",self.data["items"] * 2),
                           ("updates",[{"before":"cart","field":"price","sku":"Z","value":1}]),
                           ("updates",[{"before":"cart","field":"cancelled","value":False}]),
                           ("updates",self.data["updates"]+[dict(self.data["updates"][0],before="search")]),
                           ("extra","test")]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                parse({**self.data, key:value})

    def test_app_regression(self):
        for path in ROOT.glob("*.json"):
            with self.subTest(case=path.stem):
                result = run(load_case(path), MyAgent)
                self.assertEqual(result["status"], "pass", result)
