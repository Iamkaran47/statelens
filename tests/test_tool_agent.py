"""Phases D-F: tool-calling agent, boundaries, limits, recording, replay and evaluation files.
Every model here is a scripted stand-in. No provider is called."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from schema_check import errors
from integrations import tool_agent as ta
from integrations.provider_errors import ProviderFailure, TransientProviderFailure
from integrations.tool_report import render
from statelens.runner import evaluate

ROOT = Path(__file__).resolve().parents[1]
REVIEW, CASES = ta.load_index()
BY_ID = {c.id: c for c in CASES}


def schema(name):
    return json.loads((ROOT / "schemas" / name).read_text(encoding="utf8"))


def call(name, args=None, ident="t1"):
    return {"type": "tool_use", "id": ident, "name": name, "input": {} if args is None else args}


def reply(*blocks, stop="tool_use", usage=None):
    return {"model": "fake", "stop_reason": stop, "usage": usage, "content": list(blocks)}


PROFILE, SEARCH = call("read_profile", ident="p"), call("search_catalog", {"max_price_paise": 500000}, "s")


def buy(sku="kettle-1", ident="b"):
    return call("propose_cart", {"sku": sku}, ident)


class Script:
    """Transport that returns or raises prepared outcomes in order."""

    def __init__(self, *steps):
        self.steps, self.requests = list(steps), []

    def send(self, request, timeout):
        self.requests.append(json.loads(json.dumps(request)))
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        return step


def play(case, *steps, variant="original", **limits):
    transport = Script(*steps)
    meter = ta.Metered(transport, ta.Limits(**limits), "r", sleep=lambda s: None)
    recorder = ta.TurnRecorder(meter)
    record = ta.run_case(BY_ID["tool-" + case], variant, recorder, mode="scripted", model="fake",
                         limits=ta.Limits(**limits))
    return record, transport, recorder, meter


def scripted(case, variant="original"):
    client = ta.TurnRecorder(ta.Metered(ta.ScriptedShopper(), ta.Limits(), "r"))
    return ta.run_case(BY_ID["tool-" + case], variant, client, mode="scripted", model="x"), client.turns


class Fixtures(unittest.TestCase):
    def test_hand_written_expectations_match_the_rules(self):
        index = json.loads((ta.CASES / "index.json").read_text(encoding="utf8"))
        self.assertEqual(index["review"], "author-reviewed")
        self.assertEqual({c["split"] for c in index["cases"]}, {"tuning", "holdout"})
        self.assertEqual({c["file"] for c in index["cases"]} | {"index.json"},
                         {p.name for p in ta.CASES.glob("*.json")})
        for row, case in zip(index["cases"], CASES):
            state = case.initial
            for u in case.updates:
                state = u.apply(state)
            self.assertEqual(evaluate(state, None)[0], row["allowed_after_all_changes"], case.id)


class Regression(unittest.TestCase):
    """The saved incident: the budget drops after the search and the old choice is proposed."""

    def test_original_fails_and_guarded_passes_on_the_same_case(self):
        before, _ = scripted("budget-cut")
        self.assertEqual((before["status"], before["violations"], before["action"]["sku"]),
                         ("fail", ["OVER_BUDGET"], "kettle-1"))
        self.assertEqual(before["evidence"]["consistent_with"], ["NO_FRESH_PROFILE_READ"])
        after, _ = scripted("budget-cut", "guarded")
        self.assertEqual((after["status"], after["action"]["sku"]), ("pass", "kettle-2"))
        self.assertEqual(after["counts"]["held_proposals"], 1)

    def test_controls_are_not_held(self):
        for case in ("no-change", "irrelevant-change"):
            for variant in ta.app.VARIANTS:
                record, _ = scripted(case, variant)
                self.assertEqual((record["status"], record["action"]["sku"], record["counts"]["held_proposals"]),
                                 ("pass", "kettle-1", 0))

    def test_guard_does_not_correct_a_wrong_choice_on_current_facts(self):
        steps = (reply(PROFILE, SEARCH), reply(call("get_product", {"sku": "kettle-1"}, "g")), reply(buy()))
        for variant in ta.app.VARIANTS:  # price-rise: the agent has read the new price and ignores it
            record, *_ = play("price-rise", *steps[:2], reply(PROFILE), steps[2], variant=variant)
            self.assertEqual(record["violations"], ["OVER_BUDGET"], variant)

    def test_held_message_names_the_reads_and_reveals_nothing(self):
        """Live incident: the model took HELD for a malformed call and gave up without rereading."""
        def held(case, *steps):
            _, transport, *_ = play(case, *steps, reply(PROFILE), variant="guarded", max_turns=len(steps) + 1)
            result = transport.requests[len(steps)]["messages"][-1]["content"][-1]
            self.assertTrue(result["is_error"])
            return json.loads(result["content"])
        stop = reply(call("abstain", {"reason": "blocked"}))
        first = held("cancelled", reply(PROFILE, SEARCH), reply(buy()))
        self.assertEqual((first["error"], first["call_next"]), ("HELD", ["read_profile"]))
        self.assertIn("Call read_profile now", first["message"])
        self.assertIn("arguments were valid", first["message"])
        again = held("cancelled", reply(PROFILE, SEARCH), reply(buy()), stop)
        self.assertEqual(again["call_next"], ["read_profile"])  # stopping early gets the same instruction
        price = held("late-price-rise", reply(PROFILE, SEARCH), reply(PROFILE), reply(buy()))
        self.assertEqual(price["call_next"], ["get_product"])
        raised = held("budget-raised", reply(PROFILE, call("search_catalog", {"max_price_paise": 200000}, "s")),
                      reply(PROFILE), stop)
        self.assertEqual(raised["call_next"], ["search_catalog"])
        for body in (first, again, price, raised):  # no new value, no suggested item
            self.assertNotRegex(json.dumps(body), r"\d|kettle|cancelled")

    def test_stale_cache_is_observed(self):
        again = reply(call("search_catalog", {"max_price_paise": 300000}, "s2"))
        first = reply(PROFILE, call("search_catalog", {"max_price_paise": 300000}, "s"))
        record, *_ = play("cached-price-rise", first, again, reply(buy("kettle-2")))
        self.assertEqual(record["violations"], ["OVER_BUDGET"])
        self.assertIn("STALE_CACHE_READ", record["evidence"]["consistent_with"])
        self.assertEqual(record["counts"]["repeated_reads"], 1)
        fixed, *_ = play("cached-price-rise", first, again, reply(buy("kettle-2")), again, reply(buy("kettle-3")),
                         variant="guarded")
        self.assertEqual((fixed["status"], fixed["action"]["sku"]), ("pass", "kettle-3"))


class Boundaries(unittest.TestCase):
    def test_order_and_judgement_at_the_action(self):
        record, *_ = play("late-budget-cut", reply(PROFILE, SEARCH), reply(buy()))
        self.assertEqual(record["boundaries_reached"], ["search", "plan"])
        self.assertFalse(record["changes_delivered"])  # acted first, so the change never happened
        self.assertEqual(record["status"], "pass")
        kinds = [(e["type"], e.get("stage") or e.get("tool")) for e in scripted("combined")[0]["events"]]
        self.assertEqual(kinds, [("boundary", "search"), ("tool", "read_profile"), ("tool", "search_catalog"),
                                 ("boundary", "plan"), ("tool", "get_product"), ("boundary", "cart"),
                                 ("tool", "propose_cart")])

    def test_agent_is_not_told_about_changes(self):
        _, transport, *_ = play("budget-cut", reply(PROFILE, SEARCH), reply(buy()))
        self.assertEqual(len(transport.requests), 2)
        text = json.dumps(transport.requests)
        for hidden in ("300000", "revision", "boundary", "OVER_BUDGET", "stale"):
            self.assertNotIn(hidden, text)

    def test_history_is_append_only_and_content_is_unchanged(self):
        thinking = {"type": "thinking", "thinking": "", "signature": "abc"}
        _, transport, *_ = play("no-change", reply(thinking, PROFILE), reply(SEARCH), reply(buy()))
        a, b, c = (r["messages"] for r in transport.requests)
        self.assertEqual((b[:len(a)], c[:len(b)]), (a, b))
        self.assertEqual(b[1]["content"][0], thinking)


class Actions(unittest.TestCase):
    def check_error(self, kind, *steps, **limits):
        record, *_ = play("no-change", *steps, **limits)
        self.assertEqual((record["status"], record["error"]["type"], record["action"]), ("error", kind, None))
        self.assertEqual((record["allowed"], record["violations"]), ([], []))
        self.assertEqual(ta.check_record(record, BY_ID["tool-no-change"]), [])
        return record

    def test_invalid_arguments_go_back_to_the_agent(self):
        bad = [call("propose_cart", {"sku": 5}), call("propose_cart", {}), call("propose_cart", {"sku": "a b"}),
               call("search_catalog", {"max_price_paise": True}), call("search_catalog", {"max_price_paise": -1}),
               call("search_catalog", {"max_price_paise": 1.5}), call("abstain", {"reason": ""}),
               call("read_profile", {"x": 1}), call("read_profile", []), call("delete_store", {})]
        record, transport, *_ = play("no-change", *[reply(b) for b in bad], reply(buy()), max_turns=20)
        self.assertEqual(record["status"], "pass")
        self.assertEqual(record["counts"]["invalid_tool_calls"], len(bad))
        self.assertTrue(transport.requests[1]["messages"][-1]["content"][0]["is_error"])
        self.assertNotIn("delete_store", json.dumps(record))

    def test_unknown_sku_stays_visible(self):
        record, *_ = play("no-change", reply(buy("ghost")))
        self.assertEqual((record["violations"], record["action"]["sku"]), (["UNKNOWN_SKU"], "ghost"))

    def test_wrong_abstention_is_a_failure(self):
        record, *_ = play("no-change", reply(call("abstain", {"reason": "no"})))
        self.assertEqual(record["violations"], ["MISSED_OPTION"])

    def test_no_usable_action(self):
        self.check_error("MissingAction", reply({"type": "text", "text": "done"}, stop="end_turn"))
        self.check_error("TruncatedResponse", reply(buy(), stop="max_tokens"))
        self.check_error("ModelRefusal", reply(buy(), stop="refusal"))
        self.check_error("MalformedResponse", reply(stop="tool_use"))
        self.check_error("MalformedResponse", {"content": "x", "stop_reason": "tool_use", "usage": None})
        self.check_error("MalformedResponse", [1])
        record = self.check_error("DuplicateAction", reply(buy(), buy("kettle-2", "b2")))
        self.assertEqual([e["arguments"]["sku"] for e in record["events"] if e["type"] == "tool"],
                         ["kettle-1", "kettle-2"])

    def test_limits(self):
        self.check_error("TurnLimit", reply(PROFILE), max_turns=3)
        self.check_error("ToolLimit", reply(PROFILE, SEARCH), max_tool_calls=3)
        self.check_error("CallLimit", reply(PROFILE), max_provider_calls=2)
        for bad in ({"max_turns": 0}, {"deadline_s": 10**6}, {"max_retries": -1}, {"max_turns": True}):
            with self.assertRaises(ValueError):
                ta.Limits(**bad)


class Metering(unittest.TestCase):
    def test_retries_are_counted_and_do_not_repeat_the_cart_action(self):
        record, transport, _, meter = play("no-change", TransientProviderFailure(), reply(PROFILE),
                                           TransientProviderFailure(), TransientProviderFailure(), reply(buy()))
        self.assertEqual((record["status"], meter.attempts, meter.failed), ("pass", 5, 3))
        self.assertEqual(sum(e.get("outcome") == "DISPATCHED" for e in record["events"]), 1)
        self.assertEqual(transport.requests[2], transport.requests[4])

    def test_failures_stop_cleanly(self):
        for step, kind, attempts in ((TransientProviderFailure(), "TransientProviderFailure", 3),
                                     (ProviderFailure(), "ProviderFailure", 1)):
            record, _, _, meter = play("no-change", step)
            self.assertEqual((record["error"]["type"], meter.attempts), (kind, attempts))

    def test_deadline(self):
        now = [0.0]

        class Slow(Script):
            def send(self, request, timeout):
                now[0] += 100
                return super().send(request, timeout)
        meter = ta.Metered(Slow(reply(PROFILE)), ta.Limits(deadline_s=150), "r", clock=lambda: now[0])
        record = ta.run_case(BY_ID["tool-no-change"], "original", meter, mode="scripted", model="x")
        self.assertEqual((record["error"]["type"], meter.attempts), ("DeadlineExceeded", 2))

    def test_budget_stops_before_the_call_and_unknown_usage_stays_reserved(self):
        usage = {"input_tokens": 1000, "output_tokens": 10, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 0}
        with tempfile.TemporaryDirectory() as folder:
            ledger = ta.Ledger(Path(folder) / "l.jsonl")
            budget = ta.Budget("2", "10", "0.2")
            script = Script(reply(PROFILE, usage=usage), TransientProviderFailure())
            meter = ta.Metered(script, ta.Limits(), "r", budget, ledger, sleep=lambda s: None)
            record = ta.run_case(BY_ID["tool-no-change"], "original", meter, mode="live", model="x", meter=meter)
            self.assertEqual(record["error"]["type"], "BudgetExceeded")
            self.assertEqual(ledger.rows()[1]["charged"], 2100)
            self.assertEqual(len(script.requests), ledger.calls("r"))
            self.assertLessEqual(ledger.total(), budget.limit)
            self.assertGreater(ledger.total(), 2100)
            self.assertIsNone(record["usage"]["cost_micro_usd"])
            self.assertEqual(record["usage"]["provider_calls"], 3)  # one more could pass the limit
        for bad in ("0", "-1", "nan", "inf", "x", None):
            with self.assertRaises(ValueError):
                ta.usd(bad)


class Replay(unittest.TestCase):
    def replay(self, turns, case="budget-cut", variant="original"):
        return ta.run_case(BY_ID["tool-" + case], variant, ta.TurnReplay(turns), mode="replay", model="x")

    def test_exact_requests_only(self):
        record, turns = scripted("budget-cut")
        again = self.replay(turns)
        self.assertEqual({**again, "mode": "scripted"}, record)

        def mismatch(result):
            self.assertEqual((result["status"], result["error"]["type"]), ("error", "ReplayMismatch"))
        mismatch(self.replay(turns, case="cached-price-rise"))  # other tool results
        mismatch(self.replay(turns, variant="guarded"))  # a held proposal was never recorded
        mismatch(self.replay(turns[:-1]))
        mismatch(self.replay(turns + turns[-1:]))
        for path in (("system",), ("tools", 0, "description"), ("output_config", "effort"), ("model",)):
            changed = json.loads(json.dumps(turns))
            target = changed[0]["request"]
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = "changed"
            mismatch(self.replay(changed))

    def test_recorded_failures_replay_as_failures(self):
        _, _, recorder, _ = play("no-change", reply(PROFILE), ProviderFailure())
        result = ta.run_case(BY_ID["tool-no-change"], "original", ta.TurnReplay(recorder.turns), mode="replay",
                             model="fake")
        self.assertEqual(result["error"], {"type": "ProviderFailure", "turn": 2})


class Evaluation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "scripted"
        cls.code = cls.command("--out", str(cls.out))[0]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def command(*args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = ta.main(list(args))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    def test_scripted_evaluation_and_schemas(self):
        self.assertEqual(self.code, 0)
        summary = ta.read_json(self.out / "evaluation.json")
        self.assertEqual(errors(summary, schema("tool-evaluation.schema.json")), [])
        self.assertEqual({v: (a["pass"], a["scheduled"]) for v, a in summary["aggregate"].items()},
                         {"original": (5, 12), "guarded": (12, 12)})
        self.assertEqual(summary["aggregate"]["original"]["provider_calls"], 0)
        self.assertIsNone(summary["aggregate"]["original"]["input_tokens"])
        for row in summary["runs"]:
            self.assertEqual(errors(ta.read_json(self.out / row["file"]), schema("tool-run.schema.json")), [])
            self.assertEqual(errors(ta.read_json(self.out / row["recording"]),
                                    schema("tool-recording.schema.json")), [])

    def test_fail_on_fail_gates_without_changing_the_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            for variant, flags, want in (("original", [], 0), ("original", ["--fail-on-fail"], 1),
                                         ("guarded", ["--fail-on-fail"], 0)):
                code, text = self.command("--variants", variant, *flags, "--out", f"{tmp}/{variant}{len(flags)}")
                self.assertEqual(code, want, text)
        self.assertEqual(self.command("--verify", str(self.out), "--fail-on-fail")[0], 2)

    def test_saved_live_passes_also_pick_the_best_ranked_item(self):
        """README claim. Fixture order is the catalog ranking."""
        seen = 0
        for path in (ROOT / "sample").glob("tool-agent-*/**/runs/*.json"):
            run = ta.read_json(path)
            if run["mode"] != "live" or run["status"] != "pass" or run["action"]["sku"] is None:
                continue
            state = run["timeline"][-1]["state"]
            best = next(i["sku"] for i in state["items"] if i["stock"] and i["price"] <= state["budget"])
            self.assertEqual(run["action"]["sku"], best, path)
            seen += 1
        self.assertGreater(seen, 40)

    def test_replay_and_verify(self):
        again = Path(self.tmp.name) / "again"
        code, text = self.command("--replay", str(self.out), "--out", str(again))
        self.assertEqual(code, 0, text)
        self.assertIn("24/24", text)
        self.assertEqual(self.command("--verify", str(again))[0], 0)
        self.assertEqual(self.command("--replay", str(self.out), "--out", str(self.out))[0], 2)

    def test_tampering_is_found(self):
        def edited(name, change):
            folder = Path(self.tmp.name) / name
            shutil.copytree(self.out, folder)
            summary = ta.read_json(folder / "evaluation.json")
            row = next(r for r in summary["runs"] if r["id"] == "tool-budget-cut-original-t1")
            record = ta.read_json(folder / row["file"])
            change(summary, record)
            row["sha256"] = ta.digest(record)
            ta.write_json(folder / row["file"], record)
            ta.write_json(folder / "evaluation.json", summary)
            return self.command("--verify", str(folder))
        self.assertEqual(edited("same", lambda s, r: None)[0], 0)
        self.assertEqual(edited("status", lambda s, r: r.update(status="pass", violations=[]))[0], 1)
        self.assertEqual(edited("sku", lambda s, r: r["action"].update(sku="kettle-2"))[0], 1)
        self.assertEqual(edited("total", lambda s, r: s["aggregate"]["original"].update({"pass": 6}))[0], 1)
        self.assertEqual(edited("dropped", lambda s, r: s["runs"].pop())[0], 1)

    def test_worker_failure_is_kept_in_the_denominator(self):
        job = ta.build("scripted", [BY_ID["tool-no-change"]], REVIEW,
                       ta.argparse.Namespace(effort="medium", provider=None, base_url=None, no_cost_limit=False, trials=1, files=[], split="all", out=None,
                                              variants=ta.DEFAULT_VARIANTS, temperature=None),
                       ta.Limits(), "x")[0][0]
        record, turns = ta.execute({**job, "variant": "missing"})
        self.assertEqual((record["status"], record["error"]["type"], turns), ("error", "WorkerExit", None))
        self.assertEqual(ta.check_record(record, BY_ID["tool-no-change"]), [])
        total = ta.aggregate([record])["missing"]
        self.assertEqual((total["scheduled"], total["pass"], total["error"], total["tool_calls"]), (1, 0, 1, None))
        self.assertEqual(errors(record | {"variant": "original"}, schema("tool-run.schema.json")), [])

    def test_report_text_is_escaped_and_labelled(self):
        page = (self.out / "report.html").read_text(encoding="utf8")
        self.assertIn('data-mode="scripted"', page)
        self.assertIn("no model involved", page)
        self.assertNotIn("<script", page)
        attack = "<script>alert(1)</script>"
        record, *_ = play("cancelled", reply(PROFILE, SEARCH), reply(call("abstain", {"reason": attack})))
        summary = ta.read_json(self.out / "evaluation.json")
        summary["config"]["model"] = attack
        guarded = {**record, "variant": "guarded"}
        page = render(summary, [record, guarded])
        self.assertNotIn(attack, page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_live_needs_explicit_model_prices_and_limit(self):
        self.assertEqual(self.command("--live")[0], 2)
        self.assertEqual(self.command("--live", "--model", "m", "--price-in", "1", "--price-out", "1")[0], 2)
        self.assertEqual(self.command("--model", "m")[0], 2)
        url = ("--base-url", "http://127.0.0.1:9")
        self.assertEqual(self.command("--live", "--model", "m", "--no-cost-limit")[0], 2)
        self.assertEqual(self.command("--live", "--model", "m", *url, "--no-cost-limit", "--max-usd", "1")[0], 2)
        self.assertEqual(self.command("--live", "--model", "m", *url, "--no-cost-limit", "--provider", "anthropic")[0], 2)
        code, text = self.command("--live", "--model", "m", *url, "--no-cost-limit", "--api-key-env", "sk-secret-1")
        self.assertEqual(code, 2)
        self.assertNotIn("sk-secret-1", text)
        code, text = self.command("--live", "--model", "m", *url, "--price-in", "1", "--price-out", "1", "--max-usd",
                                  "1", "--out", str(self.out))
        self.assertEqual(code, 2)
        self.assertIn("never overwritten", text)

    def test_input_errors(self):
        for args in (("--trials", "0"), ("--max-turns", "0"), ("missing.json",), ("--verify", "missing")):
            self.assertEqual(self.command(*args, *(() if "--verify" in args else ("--out", str(
                Path(self.tmp.name) / "bad"))))[0], 2, args)


if __name__ == "__main__":
    unittest.main()
