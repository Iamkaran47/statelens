"""The real Anthropic SDK against a mock HTTP transport. No network and no real credential.
Skipped unless the optional `live` dependency is installed."""
import json
import unittest

try:
    import anthropic
    import httpx2
except ImportError:
    anthropic = None

from integrations import tool_agent as ta
from integrations.provider_errors import ProviderFailure, TransientProviderFailure

CASE = next(c for c in ta.load_index()[1] if c.id == "tool-budget-cut")


@unittest.skipIf(anthropic is None, "optional live dependency is not installed")
class Provider(unittest.TestCase):
    def transport(self, handler):
        from integrations.providers.anthropic_client import AnthropicTransport
        client = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
        return AnthropicTransport(api_key="test-only", http_client=client)

    def test_full_run_through_the_sdk(self):
        shopper, bodies = ta.ScriptedShopper(), []

        def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            content = [{"type": "thinking", "thinking": "", "signature": "sig"},
                       *shopper.send({"messages": [{**m, "content": [b for b in m["content"] if b["type"] != "thinking"]}
                                                   if isinstance(m["content"], list) else m
                                                   for m in body["messages"]]}, 1)["content"]]
            return httpx2.Response(200, json={
                "id": "msg_1", "type": "message", "role": "assistant", "model": "served-model", "content": content,
                "stop_reason": "tool_use", "stop_sequence": None, "usage": {"input_tokens": 100, "output_tokens": 20}})
        meter = ta.Metered(self.transport(handler), ta.Limits(), "r")
        recorder = ta.TurnRecorder(meter)
        record = ta.run_case(CASE, "guarded", recorder, mode="live", model="requested-model", meter=meter)
        self.assertEqual((record["status"], record["action"]["sku"]), ("pass", "kettle-2"), record["error"])
        self.assertEqual(record["usage"]["provider_calls"], len(bodies))
        self.assertEqual(record["usage"]["input_tokens"], 100 * len(bodies))
        self.assertEqual(record["usage"]["models_served"], ["served-model"])
        # What was recorded is exactly what was sent, and thinking blocks went back unchanged.
        self.assertEqual([t["request"] for t in recorder.turns], bodies)
        self.assertEqual(bodies[1]["messages"][1]["content"][0], {"type": "thinking", "thinking": "", "signature": "sig"})
        replayed = ta.run_case(CASE, "guarded", ta.TurnReplay(recorder.turns), mode="replay", model="requested-model")
        self.assertEqual((replayed["status"], replayed["action"]), (record["status"], record["action"]))
        self.assertNotIn("test-only", json.dumps([record, recorder.turns]))

    def test_error_classes(self):
        for status, kind in ((400, ProviderFailure), (401, ProviderFailure), (404, ProviderFailure),
                             (408, TransientProviderFailure), (429, TransientProviderFailure),
                             (500, TransientProviderFailure), (529, TransientProviderFailure)):
            calls = []

            def handler(request):
                calls.append(1)
                return httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": "secret"}})
            with self.assertRaises(ProviderFailure) as caught:
                self.transport(handler).send({"model": "m", "max_tokens": 1, "messages": []}, 5)
            self.assertIs(type(caught.exception), kind, status)
            self.assertNotIn("secret", str(caught.exception))
            self.assertEqual(len(calls), 1)  # the SDK itself must not retry

    def test_connection_failure(self):
        def handler(request):
            raise httpx2.ConnectError("down")
        with self.assertRaises(TransientProviderFailure):
            self.transport(handler).send({"model": "m", "max_tokens": 1, "messages": []}, 5)


if __name__ == "__main__":
    unittest.main()
