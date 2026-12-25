"""OpenAI-compatible transport against a local HTTP server. No provider and no real key."""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from schema_check import errors
from integrations import tool_agent as ta
from integrations.provider_errors import InvalidGeneration, ProviderFailure, TransientProviderFailure
from integrations.providers.openai_compatible import (OpenAICompatibleTransport, check_base_url, from_wire, to_wire)

ROOT = Path(__file__).resolve().parents[1]
KEY = "test-key-never-recorded"
REQUEST = {"model": "m", "max_tokens": 5, "system": "s", "tools": [], "messages": [{"role": "user", "content": "x"}]}


def message(calls=(), finish="tool_calls", **fields):
    return {"model": "served", "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            "choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": None, **fields, "tool_calls": [
                {"id": i, "type": "function", "function": {"name": n, "arguments": a}} for i, n, a in calls]}}]}


def shopper(body):
    """Scripted stand-in speaking the chat completions format."""
    blocks, names = [body["messages"][1]], {}
    for m in body["messages"][2:]:
        if m["role"] == "assistant":
            assert m["reasoning"] == "because"  # returned unchanged
            c = m["tool_calls"][0]
            blocks.append({"content": [{"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                                        "input": json.loads(c["function"]["arguments"])}]})
        else:
            blocks.append({"content": [{"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}]})
    [call] = ta.ScriptedShopper().send({"messages": blocks}, 1)["content"]
    return message([(call["id"], call["name"], json.dumps(call["input"]))], reasoning="because")


class Server(unittest.TestCase):
    def setUp(self):
        self.seen, self.reply = [], lambda body: (200, {}, shopper(body))
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.seen.append((self.path, dict(self.headers), body))
                status, headers, data = test.reply(body)
                raw = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                for k, v in {**headers, "Content-Length": len(raw)}.items():
                    self.send_header(k, str(v))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        env = mock.patch.dict(os.environ, {"STATELENS_TEST_KEY": KEY, "no_proxy": "127.0.0.1"})
        env.start()
        self.addCleanup(env.stop)

    def test_live_command_end_to_end(self):
        schema = {n: json.loads((ROOT / f"schemas/tool-{n}.schema.json").read_text(encoding="utf8"))
                  for n in ("run", "recording", "evaluation")}
        with tempfile.TemporaryDirectory() as tmp:
            live, again = Path(tmp) / "live", Path(tmp) / "again"
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = ta.main(["--live", "--base-url", self.url, "--api-key-env", "STATELENS_TEST_KEY", "--model",
                                "some/model", "--no-cost-limit", "--out", str(live),
                                str(ta.CASES / "budget-cut.json"), str(ta.CASES / "no-change.json")])
                replayed = ta.main(["--replay", str(live), "--out", str(again)])
                verified = ta.main(["--verify", str(live)])
            self.assertEqual((code, replayed, verified), (0, 0, 0), out.getvalue())
            summary = ta.read_json(live / "evaluation.json")
            self.assertEqual(errors(summary, schema["evaluation"]), [])
            self.assertEqual((summary["config"]["endpoint"], summary["config"]["effort"]), (self.url, None))
            self.assertEqual({k: a["pass"] for k, a in summary["aggregate"].items()}, {"original": 1, "guarded": 2})
            self.assertEqual(sum(a["provider_calls"] for a in summary["aggregate"].values()), len(self.seen))
            self.assertIsNone(summary["aggregate"]["original"]["cost_micro_usd"])
            for row in summary["runs"]:
                self.assertEqual(errors(ta.read_json(live / row["file"]), schema["run"]), [])
                self.assertEqual(errors(ta.read_json(live / row["recording"]), schema["recording"]), [])
            for path in Path(tmp).rglob("*.*"):
                if path.is_file():
                    self.assertNotIn(KEY, path.read_text(encoding="utf8"))
            self.assertIn("LIVE MODEL", (live / "report.html").read_text(encoding="utf8"))
            self.assertIn("CAPTURED REPLAY", (again / "report.html").read_text(encoding="utf8"))
        path, headers, body = self.seen[0]
        self.assertEqual((path, headers["Authorization"]), ("/v1/chat/completions", "Bearer " + KEY))
        self.assertEqual((body["model"], body["max_completion_tokens"]), ("some/model", 8000))
        self.assertNotIn("reasoning_effort", body)

    def test_error_classes(self):
        transport = OpenAICompatibleTransport(self.url, "STATELENS_TEST_KEY")
        for status, headers, body, kind, wait in (
                (400, {}, {"error": {"message": KEY}}, ProviderFailure, None),
                (401, {}, {}, ProviderFailure, None),
                (302, {"Location": self.url + "/elsewhere"}, {}, ProviderFailure, None),
                (400, {}, {"error": {"code": "tool_use_failed", "failed_generation": "x"}}, InvalidGeneration, None),
                (429, {"retry-after": "7"}, {}, TransientProviderFailure, 7.0),
                (429, {"retry-after": "soon"}, {}, TransientProviderFailure, None),
                (503, {}, b"down", TransientProviderFailure, None)):
            self.reply = lambda _: (status, headers, body)
            before = len(self.seen)
            with self.assertRaises(ProviderFailure) as caught:
                transport.send(REQUEST, 5)
            self.assertIs(type(caught.exception), kind, status)
            self.assertEqual((getattr(caught.exception, "retry_after", None), str(caught.exception)), (wait, ""))
            self.assertEqual(len(self.seen), before + 1)  # no hidden retry and no followed redirect
        for body in (b"not json", b"[]", b"{}", b'{"choices":[]}'):
            self.reply = lambda _: (200, {}, body)
            self.assertIsNone(transport.send(REQUEST, 5)["content"])
        with self.assertRaises(TransientProviderFailure):
            OpenAICompatibleTransport("http://127.0.0.1:1").send(REQUEST, 5)


class Mapping(unittest.TestCase):
    def test_responses(self):
        got = from_wire(message([("a", "read_profile", ""), ("b", "abstain", "{bad"), ("c", "abstain", '{"x": NaN}'),
                                 ("d", "abstain", "[1]")], finish="stop"))
        self.assertEqual(got["stop_reason"], "tool_use")
        self.assertEqual([b["input"] for b in got["content"]], [{}, "{bad", '{"x": NaN}', "[1]"])
        for bad in got["content"][1:]:
            self.assertEqual(ta.app.argument_error("abstain", bad["input"]), "INVALID_ARGUMENTS")
        for finish, stop in (("stop", "end_turn"), ("length", "max_tokens"), ("content_filter", "refusal"), (None, "unknown")):
            self.assertEqual(from_wire(message(finish=finish))["stop_reason"], stop)
        self.assertEqual(from_wire(message([("a", "abstain", "{}")], finish="length"))["stop_reason"], "max_tokens")
        self.assertIsNone(from_wire({**message(), "usage": None})["usage"])

    def test_invalid_arguments_return_to_the_server_unchanged(self):
        wire = to_wire({**REQUEST, "output_config": {"effort": "low"}, "messages": [
            {"role": "user", "content": "x"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "abstain", "input": "{bad"}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "{}", "is_error": True}]}]},
            "max_tokens")
        self.assertEqual(wire["messages"][2]["tool_calls"][0]["function"]["arguments"], "{bad")
        self.assertEqual(wire["messages"][3], {"role": "tool", "tool_call_id": "a", "content": "{}"})
        self.assertEqual((wire["reasoning_effort"], wire["max_tokens"]), ("low", 5))

    def test_base_url(self):
        self.assertEqual(check_base_url("https://h/v1/"), "https://h/v1")
        for bad in (None, "", "h/v1", "ftp://h", "http://example.com/v1", "https://u:p@h/v1", "https://h/v1?key=1"):
            with self.assertRaises(ValueError):
                check_base_url(bad)


class Pacing(unittest.TestCase):
    def meter(self, *steps, **limits):
        pauses = []

        class Script:
            left = list(steps)

            def send(self, request, timeout):
                step = self.left.pop(0)
                if isinstance(step, Exception):
                    raise step
                return step
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return ta.Metered(Script(), ta.Limits(**limits), "r", ledger=ta.Ledger(Path(tmp.name) / "l"),
                          sleep=pauses.append), pauses

    def test_retry_after_interval_and_total(self):
        ok = from_wire(message([("a", "read_profile", "{}")]))
        meter, pauses = self.meter(TransientProviderFailure(retry_after=20), InvalidGeneration(), ok, ok,
                                   call_interval_s=6, max_total_calls=4)
        meter.complete(REQUEST)
        self.assertEqual((pauses, meter.failed), ([6, 20, 6], 2))
        meter.complete(REQUEST)
        with self.assertRaises(ta.CallLimit):
            meter.complete(REQUEST)
        meter, pauses = self.meter(TransientProviderFailure(retry_after=500))
        with self.assertRaises(ta.DeadlineExceeded):  # waiting would pass the deadline
            meter.complete(REQUEST)
        self.assertEqual(pauses, [])


if __name__ == "__main__":
    unittest.main()
