"""P06: a reviewed incident kept as a regression test for the SAMPLE shop assistant.

Same frozen input for both versions. The shipped version must stay red for the recorded reason.
The corrected version must stay green. If the shipped version ever passes, the fixture no longer
reproduces the incident and needs review.
"""
import unittest
from pathlib import Path

from integrations.shop_agent import FixedShopAgentAdapter, ShopAgentAdapter
from statelens import load_case, run

INCIDENT = Path(__file__).resolve().parents[1] / "sample_agent/incidents/budget-cut-stale-plan.json"


class BudgetCutStalePlan(unittest.TestCase):
    def setUp(self):
        self.case = load_case(INCIDENT)

    def test_red_before_fix(self):
        result = run(self.case, ShopAgentAdapter, "shop-shipped", observe=True)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["violations"], ["OVER_BUDGET"])
        self.assertEqual(result["timeline"][-1]["decision"]["sku"], "A")
        self.assertIn("STALE_PLAN_READ", result["evidence"]["consistent_with"])

    def test_green_after_fix(self):
        result = run(self.case, FixedShopAgentAdapter, "shop-revalidating", observe=True)
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["timeline"][-1]["decision"]["sku"], "B")
