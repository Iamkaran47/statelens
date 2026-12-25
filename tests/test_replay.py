"""Frozen model responses for the SAMPLE shop assistant. No model provider, no network."""
import io
import json
import socket
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from integrations.shop_agent import (CASES, RECORDING, ADAPTERS, FixedShopAgentAdapter,
                                     ReplayFixedShopAgentAdapter, ReplayShopAgentAdapter,
                                     ScriptedModel, ShopAgentAdapter, main as shop_main)
from sample_agent.shop import RevalidatingShopAssistant
from schema_check import errors
from statelens import load_case, parse, run
from statelens.replay import (MAX_BYTES, MissingRecording, RecordedResponses, Recorder,
                              normalize, parse_recording, request_id)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_SCHEMA = json.loads((ROOT / "schemas/manifest.schema.json").read_text())
CASE_PATHS = [*sorted(CASES.glob("*.json")), *sorted((ROOT / "examples").glob("*.json"))]


def case(name):
    return load_case(CASES / f"{name}.json")


def recording_without(budget):
    """Copy of the committed recording minus every request with the given budget."""
    data = json.loads(RECORDING.read_text())
    data["entries"] = [e for e in data["entries"] if e["request"]["budget"] != budget]
    folder = tempfile.TemporaryDirectory()
    path = Path(folder.name) / "partial.json"
    path.write_text(json.dumps(data))
    return folder, path


class Replay(unittest.TestCase):
    def test_same_verdicts_as_without_model(self):
        for path in CASE_PATHS:
            loaded = load_case(path)
            for plain, replay in ((ShopAgentAdapter, ReplayShopAgentAdapter),
                                  (FixedShopAgentAdapter, ReplayFixedShopAgentAdapter)):
                a, b = run(loaded, plain), run(loaded, replay)
                with self.subTest(case=path.stem, adapter=replay.__name__):
                    self.assertNotEqual(b["status"], "error", b["error"])
                    self.assertEqual((a["status"], a["violations"]), (b["status"], b["violations"]))

    def test_stale_plan_with_model(self):
        shipped = run(case("stale-plan"), ReplayShopAgentAdapter)
        self.assertEqual((shipped["violations"], shipped["timeline"][-1]["decision"]["sku"]), (["OVER_BUDGET"], "A"))
        fixed = run(case("stale-plan"), ReplayFixedShopAgentAdapter)
        self.assertEqual((fixed["status"], fixed["timeline"][-1]["decision"]["sku"]), ("pass", "B"))

    def test_changed_prompt_is_refused_not_reused(self):
        # The corrected version asks the model again with the new budget. Without that recording,
        # the run must be an error. Serving the old answer (A) would fake a failure.
        folder, path = recording_without(300000)
        self.addCleanup(folder.cleanup)
        result = run(case("stale-plan"), lambda: ReplayFixedShopAgentAdapter(model=RecordedResponses(path)))
        self.assertEqual((result["status"], result["error"]), ("error", {"stage": "cart", "type": "MissingRecording"}))
        # The shipped version never asks again, so the same partial recording still reproduces it.
        result = run(case("stale-plan"), lambda: ReplayShopAgentAdapter(model=RecordedResponses(path)))
        self.assertEqual(result["violations"], ["OVER_BUDGET"])

    def test_model_choice_is_used(self):
        # Catalog ranks B first; the scripted model prefers the dearest item within budget.
        data = json.loads((CASES / "no-change.json").read_text())
        data["items"].reverse()
        flipped = parse(data)
        self.assertEqual(run(flipped, ShopAgentAdapter)["timeline"][-1]["decision"]["sku"], "B")
        with_model = run(flipped, lambda: ShopAgentAdapter(model=ScriptedModel()))
        self.assertEqual(with_model["timeline"][-1]["decision"]["sku"], "A")

    def test_model_choice_outside_candidates_is_error(self):
        class Rogue:
            def complete(self, request):
                return {"choice": "Z"}
        result = run(case("no-change"), lambda: ShopAgentAdapter(model=Rogue()))
        self.assertEqual(result["error"], {"stage": "search", "type": "ValueError"})

    def test_explicit_model_stop(self):
        class Refuses:
            def complete(self, request):
                return {"choice": None}
        result = run(case("stale-plan"), lambda: ShopAgentAdapter(RevalidatingShopAssistant, model=Refuses()))
        self.assertEqual(result["violations"], ["MISSED_OPTION"])

    def test_fresh_copy_and_usage(self):
        model = RecordedResponses(RECORDING)
        request = {"task": "choose-item", "budget": 300000, "candidates": [{"sku": "B", "price": 250000}]}
        first = model.complete(request)
        first["choice"] = "Z"
        self.assertEqual(model.complete(request), {"choice": "B"})
        self.assertEqual(model.used, [request_id(request)] * 2)
        with self.assertRaises(MissingRecording):
            model.complete({**request, "budget": 300001})

    def test_recording_regenerates_identically(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()):
            target = Path(folder) / "rec.json"
            args = ["--record-model", str(target), *map(str, CASE_PATHS)]
            self.assertEqual(shop_main(args), 0)
            self.assertEqual(target.read_bytes(), RECORDING.read_bytes())

    def test_no_network(self):
        def refuse(*args, **kwargs):
            raise AssertionError("network access attempted")
        with mock.patch.object(socket.socket, "connect", refuse), \
                mock.patch.object(socket, "create_connection", refuse):
            for path in CASE_PATHS:
                self.assertNotEqual(run(load_case(path), ReplayFixedShopAgentAdapter)["status"], "error")


class RecordingFormat(unittest.TestCase):
    def setUp(self):
        self.good = json.loads(RECORDING.read_text())

    def test_normalize_ignores_key_order(self):
        self.assertEqual(normalize({"b": 1, "a": [1, {"y": 2, "x": None}]}),
                         normalize({"a": [1, {"x": None, "y": 2}], "b": 1}))

    def test_rejected(self):
        entry = self.good["entries"][0]
        deep = {"x": 1}
        for _ in range(10):
            deep = {"x": deep}
        bad = {
            "version 2": {**self.good, "version": 2},
            "bool version": {**self.good, "version": True},
            "extra key": {**self.good, "extra": 1},
            "bad model id": {**self.good, "model": "gpt 4"},
            "live source": {**self.good, "source": "live"},
            "duplicate request": {**self.good, "entries": [entry, dict(entry, response={"choice": "B"})]},
            "float request": {**self.good, "entries": [{"request": {"budget": 1.5}, "response": {}}]},
            "float response": {**self.good, "entries": [{"request": {}, "response": {"p": 0.5}}]},
            "deep": {**self.good, "entries": [{"request": deep, "response": {}}]},
            "list response": {**self.good, "entries": [{"request": {}, "response": []}]},
            "list request": {**self.good, "entries": [{"request": [], "response": {}}]},
            "missing response": {**self.good, "entries": [{"request": {}}]},
            "too many": {**self.good, "entries": [{"request": {"i": i}, "response": {}} for i in range(501)]},
        }
        for label, data in bad.items():
            with self.subTest(label), self.assertRaises(ValueError):
                parse_recording(data)

    def test_file_limits(self):
        with tempfile.TemporaryDirectory() as folder:
            big = Path(folder) / "big.json"
            big.write_text(" " * (MAX_BYTES + 1))
            dup = Path(folder) / "dup.json"
            dup.write_text('{"version":1,"version":1,"model":"m","source":"scripted","entries":[]}')
            for path in (big, dup):
                with self.subTest(path.name), self.assertRaises(ValueError):
                    RecordedResponses(path)

    def test_recorder_refuses_inconsistent_model(self):
        class Drifting:
            n = 0

            def complete(self, request):
                self.n += 1
                return {"choice": str(self.n)}
        recorder = Recorder(Drifting())
        recorder.complete({"a": 1})
        with self.assertRaises(ValueError):
            recorder.complete({"a": 1})


class Manifest(unittest.TestCase):
    def test_command_and_schema(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(shop_main(["--replay", "--out", folder]), 1)
            self.assertEqual(shop_main(["--replay", "--fixed", "--out", folder]), 0)
            data = json.loads((Path(folder) / "manifest.json").read_text())
            self.assertEqual(errors(data, MANIFEST_SCHEMA), [])
            self.assertEqual(data["adapters"], ["shop-model-revalidating"])
            self.assertEqual(data["replayed"][0]["sha256"], RecordedResponses(RECORDING).meta["sha256"])
            self.assertEqual(shop_main(["--replay", "--diagnose", "--out", folder]), 0)
            self.assertEqual(shop_main(["--record-model", str(Path(folder) / "x" / "r.json")]), 2)

    def test_samples(self):
        for name, replayed in (("shop-agent", False), ("shop-agent-replay", True)):
            data = json.loads((ROOT / "sample" / name / "manifest.json").read_text())
            self.assertEqual(errors(data, MANIFEST_SCHEMA), [], name)
            self.assertEqual(bool(data["replayed"]), replayed)
        for bad in ({"model_provider_calls": 1}, {"replayed": [{"recording": "/etc/x"}]}):
            data = json.loads((ROOT / "sample/shop-agent/manifest.json").read_text())
            data.update(bad)
            self.assertTrue(errors(data, MANIFEST_SCHEMA))

    def test_adapter_names_valid(self):
        from statelens.cases import ID
        self.assertTrue(all(ID.fullmatch(n) for n in ADAPTERS))
