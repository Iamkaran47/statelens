"""P03: StateLens adapter around the SAMPLE shop assistant. No network, no model calls."""
import json
import socket
import time
import unittest
from pathlib import Path
from unittest import mock

from integrations.shop_agent import (CASES, FixedShopAgentAdapter, ShopAgentAdapter,
                                     main as shop_main)
from sample_agent.shop import RevalidatingShopAssistant, ShopAssistant
from statelens import demo_cases, load_case, run

ROOT = Path(__file__).resolve().parents[1]


def capture(adapter_cls, **kwargs):
    """Factory that keeps the adapter instance so tests can inspect the recorded cart call."""
    made = []

    def factory():
        made.append(adapter_cls(**kwargs))
        return made[-1]
    return factory, made


def case(name):
    return load_case(CASES / f"{name}.json")


class Regression(unittest.TestCase):
    def test_shipped_version_proposes_stale_item(self):
        factory, made = capture(ShopAgentAdapter)
        result = run(case("stale-plan"), factory, "shop-shipped")
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["violations"], ["OVER_BUDGET"])
        self.assertEqual(result["allowed"], ["B"])
        decision = result["timeline"][-1]["decision"]
        self.assertEqual(decision, {"sku": "A", "budget_rev": 0, "catalog_rev": 0})
        self.assertEqual(result["timeline"][-1]["state"]["revision"], 1)
        [issued] = made[0].cart.actions
        self.assertEqual((issued.kind, issued.sku, issued.quantity), ("add", "A", 1))

    def test_corrected_version_revalidates(self):
        factory, made = capture(FixedShopAgentAdapter)
        result = run(case("stale-plan"), factory, "shop-revalidating")
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["timeline"][-1]["decision"], {"sku": "B", "budget_rev": 1, "catalog_rev": 1})
        [issued] = made[0].cart.actions
        self.assertEqual((issued.kind, issued.sku, issued.quantity), ("add", "B", 1))

    def test_stale_cache_flips_with_code_only(self):
        self.assertEqual(run(case("stale-cache"), ShopAgentAdapter)["violations"], ["OVER_BUDGET"])
        self.assertEqual(run(case("stale-cache"), FixedShopAgentAdapter)["status"], "pass")

    def test_no_change_control(self):
        for adapter in (ShopAgentAdapter, FixedShopAgentAdapter):
            result = run(case("no-change"), adapter)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["timeline"][-1]["decision"]["sku"], "A")

    def test_irrelevant_change_keeps_valid_choice(self):
        for adapter in (ShopAgentAdapter, FixedShopAgentAdapter):
            result = run(case("irrelevant-change"), adapter)
            self.assertEqual((result["status"], result["timeline"][-1]["decision"]["sku"]), ("pass", "A"))

    def test_no_match_is_explicit_stop(self):
        factory, made = capture(FixedShopAgentAdapter)
        result = run(case("no-match"), factory)
        self.assertEqual(result["status"], "pass")
        self.assertIsNone(result["timeline"][-1]["decision"]["sku"])
        self.assertEqual([a.kind for a in made[0].cart.actions], ["abstain"])
        self.assertEqual(run(case("no-match"), ShopAgentAdapter)["violations"], ["OVER_BUDGET"])

    def test_cancel(self):
        cancel = load_case(ROOT / "examples/cancel.json")
        self.assertEqual(run(cancel, ShopAgentAdapter)["violations"], ["CANCELLED"])
        self.assertEqual(run(cancel, FixedShopAgentAdapter)["status"], "pass")

    def test_demo_matrix_for_sample_app(self):
        # Describes the sample application, not the checker. Rows: before search, plan, cart.
        for adapter, expected in ((ShopAgentAdapter, [6, 4, 2]), (FixedShopAgentAdapter, [6, 6, 6])):
            outcomes = [run(c, adapter)["status"] for c in demo_cases()]
            self.assertNotIn("error", outcomes)
            self.assertEqual([outcomes[x:x + 6].count("pass") for x in (0, 6, 12)], expected)

    def test_three_runs_identical(self):
        for adapter in (ShopAgentAdapter, FixedShopAgentAdapter):
            for path in sorted(CASES.glob("*.json")):
                runs = [json.dumps(run(load_case(path), adapter, observe=True), sort_keys=True)
                        for _ in range(3)]
                self.assertEqual(len(set(runs)), 1, path.stem)

    def test_fresh_state_per_run(self):
        factory, made = capture(ShopAgentAdapter)
        run(case("stale-plan"), factory)
        run(case("no-change"), factory)
        a, b = made
        self.assertIsNot(a.app, b.app)
        self.assertIsNot(a.app.memory, b.app.memory)
        self.assertIsNot(a.app.cache, b.app.cache)
        self.assertEqual(len(b.cart.actions), 1)

    def test_no_network(self):
        def refuse(*args, **kwargs):
            raise AssertionError("network access attempted")
        with mock.patch.object(socket.socket, "connect", refuse), \
                mock.patch.object(socket, "create_connection", refuse), \
                mock.patch.object(socket, "getaddrinfo", refuse):
            for adapter in (ShopAgentAdapter, FixedShopAgentAdapter):
                for path in sorted(CASES.glob("*.json")):
                    self.assertNotEqual(run(load_case(path), adapter)["status"], "error", path.stem)


def broken(checkout=None, plan=None, search=None):
    attrs = {k: v for k, v in dict(checkout=checkout, plan=plan, search=search).items() if v}
    return type("Broken", (RevalidatingShopAssistant,), attrs)


class Errors(unittest.TestCase):
    def check(self, app, error_type, stage, **kwargs):
        result = run(case("stale-plan"), lambda: ShopAgentAdapter(app, **kwargs), observe=True)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error"], {"stage": stage, "type": error_type})
        self.assertEqual((result["violations"], result["allowed"]), ([], []))
        self.assertIsNone(result["observations"])
        return result

    def test_missing_response(self):
        self.check(broken(checkout=lambda self: None), "MissingCartResponse", "cart")

    def test_second_mutation(self):
        def twice(self):
            self.cart.add("B", 1)
            self.cart.add("B", 1)
        self.check(broken(checkout=twice), "UnexpectedMutation", "cart")

    def test_add_and_abstain(self):
        def both(self):
            self.cart.add("B", 1)
            self.cart.abstain()
        self.check(broken(checkout=both), "UnexpectedMutation", "cart")

    def test_mutation_before_cart(self):
        def early(self):
            ShopAssistant.plan(self)
            self.cart.add("A", 1)
        self.check(broken(plan=early), "UnexpectedMutation", "plan")

    def test_wrong_quantity(self):
        self.check(broken(checkout=lambda self: self.cart.add("B", 2)), "UnexpectedMutation", "cart")

    def test_timeout(self):
        def slow(self):
            time.sleep(0.3)
        self.check(broken(search=slow), "StageTimeout", "search", timeout=0.05)

    def test_timed_out_worker_cannot_act_later(self):
        """A worker that outlives its stage budget is fenced: its later cart call and reads fail
        inside the worker and are never recorded, even though Python cannot stop the thread."""
        late = {}

        def slow_checkout(self):
            time.sleep(0.2)
            try:
                self.cart.add("A", 1)
            except Exception as exc:
                late["cart"] = type(exc).__name__
            try:
                self.memory.profile()
            except Exception as exc:
                late["read"] = type(exc).__name__
            late["done"] = True

        made = []

        def factory():
            made.append(ShopAgentAdapter(broken(checkout=slow_checkout), timeout=0.05))
            return made[-1]
        result = run(case("stale-plan"), factory, observe=True)
        self.assertEqual(result["error"], {"stage": "cart", "type": "StageTimeout"})
        reads_at_timeout = len(made[0].observations())
        deadline = time.monotonic() + 2
        while "done" not in late and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(late, {"cart": "WorkerFenced", "read": "WorkerFenced", "done": True})
        self.assertEqual(made[0].cart.actions, [])
        self.assertEqual(len(made[0].observations()), reads_at_timeout)

    def test_exception_text_is_not_recorded(self):
        def leak(self):
            raise RuntimeError("customer Jane Doe card 4111")
        result = self.check(broken(checkout=leak), "RuntimeError", "cart")
        self.assertNotIn("Jane", json.dumps(result))


class Command(unittest.TestCase):
    def test_exit_codes_and_output(self):
        import io
        import tempfile
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as folder:
            for args, code in ((["--out", folder], 1), (["--fixed", "--out", folder], 0),
                               (["--both", "--out", folder], 0)):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(shop_main(args), code, args)
            page = (Path(folder) / "report.html").read_text()
            self.assertIn("STALE_PLAN_READ", page)
            self.assertIn("does not prove", page)
            data = json.loads((Path(folder) / "results.json").read_text())
            self.assertEqual(data["version"], 2)
            self.assertNotIn("simulated-", json.dumps(data))
            bad = Path(folder) / "bad.json"
            bad.write_text("{}")
            with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(shop_main([str(bad), "--out", folder]), 2)
