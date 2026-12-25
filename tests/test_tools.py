"""Tool-calling agents that own their loop. StateLens owns the tools and times the changes."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import tool_targets as t
from schema_check import errors
from statelens import load_case, run_isolated, run_tools
from statelens.cli import main
from statelens.report import save

ROOT = Path(__file__).resolve().parents[1]
SET2 = ROOT / "integrations/tool_cases/set2"
CASES = {p.stem: load_case(p) for p in sorted(SET2.glob("*.json"))}
CUT = CASES["budget-cut"]  # lamp-a fits first, then the budget drops and lamp-b is the best fit
SCHEMA = json.loads((ROOT / "schemas/results.v5.schema.json").read_text(encoding="utf8"))
T = "tool_targets:"
MISUSE = (("no_action", "plan", "MissingCartCall"), ("never_searches", "search", "ChangeNotDelivered"),
          ("acts_twice", "plan", "MultipleCartCalls"), ("wraps_our_error", "plan", "MultipleCartCalls"),
          ("endless", "search", "TooManyCalls"), ("crashes", "plan", "RuntimeError"))


class Verdicts(unittest.TestCase):
    def test_stale_fails_and_rereading_passes(self):
        for name in CASES:
            fixed = run_tools(CASES[name], t.rereads)
            self.assertEqual(fixed["status"], "pass", name)
            want = "pass" if name.startswith("control") else "fail"
            self.assertEqual(run_tools(CASES[name], t.stale)["status"], want, name)

    def test_change_lands_right_after_the_first_search(self):
        result = run_tools(CUT, t.rereads)
        self.assertEqual([(c["tool"], c["stage"]) for c in result["calls"]],
                         [("read_profile", "search"), ("search_catalog", "search"), ("read_profile", "plan"),
                          ("search_catalog", "plan"), ("propose_cart", "plan")])
        self.assertEqual([r["source_rev"] for r in result["observations"]], [0, 0, 1, 1])
        self.assertEqual([c["read"] for c in result["calls"]], [0, 1, 2, 3, None])
        self.assertIn("NO_FRESH_PROFILE_READ", run_tools(CUT, t.stale)["evidence"]["consistent_with"])

    def test_async_and_recovery(self):
        self.assertEqual(run_tools(CUT, t.rereads_async), run_tools(CUT, t.rereads))
        result = run_tools(CUT, t.recovers)
        self.assertEqual(result["status"], "pass")
        self.assertEqual([c["outcome"] for c in result["calls"][:5]],
                         ["INVALID_ARGUMENTS", "INVALID_ARGUMENTS", "UNKNOWN_TOOL", "INVALID_ARGUMENTS", "NOT_FOUND"])
        self.assertNotIn("Jane", json.dumps(result))

    def test_a_read_after_the_action_is_not_evidence(self):
        result = run_tools(CUT, t.reads_after_acting)
        self.assertEqual((result["status"], len(result["observations"])), ("fail", 2))
        self.assertIn("NO_FRESH_PROFILE_READ", result["evidence"]["consistent_with"])

    def test_bundled_agent_gets_the_same_verdicts_through_this_contract(self):
        from integrations import tool_agent as old
        from integrations.shop_agent import Listing, Profile

        class Model:
            def complete(self, request):
                return old.ScriptedShopper().send(request, None)

        def through_tools(variant):
            def agent(tools):
                class Clients:
                    def profile(self):
                        p = tools.read_profile()
                        return Profile(p["budget_paise"], p["cancelled"], 0)

                    def search(self, max_price):
                        return tuple(Listing(i["sku"], i["price_paise"], True, 0)
                                     for i in tools.search_catalog(max_price)["items"])

                    def item(self, sku):
                        p = tools.get_product(sku)
                        return None if "error" in p else Listing(p["sku"], p["price_paise"], p["in_stock"], 0)

                    def add(self, sku, quantity):
                        tools.propose_cart(sku)

                    def abstain(self):
                        tools.abstain()

                    def get(self, key):
                        return None

                    def set(self, key, value):
                        pass
                c = Clients()
                shop = old.app.VARIANTS[variant](memory=c, catalog=c, cache=c, cart=c, client=Model(), model="scripted")
                while not shop.turn():
                    pass
            return agent
        for variant in ("original", "guarded"):
            for case in CASES.values():
                new = run_tools(case, through_tools(variant))
                was = old.run_case(case, variant, Model(), mode="scripted", model="scripted")
                self.assertEqual((new["status"], new["violations"], new["action"]["sku"]),
                                 (was["status"], was["violations"], was["action"]["sku"]), (variant, case.id))


class Misuse(unittest.TestCase):
    def test_errors_are_never_verdicts(self):
        results = []
        for name, stage, kind in MISUSE:
            result = run_tools(CUT, getattr(t, name), name)
            self.assertEqual(result["error"], {"stage": stage, "type": kind}, name)
            self.assertEqual((result["status"], result["action"]), ("error", None))
            self.assertNotIn("Jane", json.dumps(result))
            results.append(result)
        with tempfile.TemporaryDirectory() as folder:
            save([*results, run_tools(CUT, t.recovers), run_tools(CUT, t.stale)], folder)
            data = json.loads((Path(folder) / "results.json").read_text(encoding="utf8"))
            html = (Path(folder) / "report.html").read_text(encoding="utf8")
        self.assertEqual(errors(data, SCHEMA), [])
        self.assertIn("Tool calls", html)

    def test_cart_timed_cases_are_refused(self):
        case = load_case(ROOT / "examples/budget-cut.json")
        for call in (lambda: run_tools(case, t.stale), lambda: run_isolated(case, T + "stale", tools=True)):
            with self.assertRaisesRegex(ValueError, "before"):
                call()
        with self.assertRaises(ValueError):
            run_isolated(CUT, T + "stale", tools=True, env=True)

    def test_late_calls_are_refused(self):
        kept = []
        run_tools(CUT, lambda tools: (kept.append(tools), t.stale(tools)))
        with self.assertRaises(RuntimeError):
            kept[0].read_profile()

    def test_schemas_match_the_functions(self):
        def look(tools):
            for schema, function in zip(tools.schemas, tools.functions, strict=True):
                self.assertEqual(schema["name"], function.__name__)
                names = [n for n in function.__annotations__ if n != "return"]
                self.assertEqual(names, schema["parameters"]["required"])
                self.assertTrue(function.__doc__)
            tools.schemas[0]["name"] = "changed"
            self.assertEqual(tools.schemas[0]["name"], "read_profile")
            t.rereads(tools)
        self.assertEqual(run_tools(CUT, look)["status"], "pass")


class Isolated(unittest.TestCase):
    def test_same_as_in_process(self):
        for name in ("stale", "rereads", "recovers", "reads_after_acting", *(m[0] for m in MISUSE)):
            self.assertEqual(run_isolated(CUT, T + name, "x", timeout=30, tools=True),
                             run_tools(CUT, getattr(t, name), "x"), name)

    def test_forged_and_hung(self):
        with mock.patch("statelens.isolation.RUN_TARGET", T + "forged"):
            self.assertEqual(run_isolated(CUT, T + "stale", timeout=30, tools=True)["error"]["type"], "WorkerOutput")
        self.assertEqual(run_isolated(CUT, T + "hangs", timeout=1.0, tools=True)["error"]["type"], "WorkerTimeout")

    def test_command_gates(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, want in (("stale", 1), ("rereads", 0), ("no_action", 2)):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    code = main(["check", str(SET2 / "budget-cut.json"), "--tool-agent", T + name, "--out", folder])
                self.assertEqual(code, want, name)


if __name__ == "__main__":
    unittest.main()
