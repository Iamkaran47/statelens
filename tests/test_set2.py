"""Second case set and the prompt-only variant. Expectations are written by hand, not computed."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from integrations import tool_agent as ta
from integrations.providers.openai_compatible import to_wire
from schema_check import errors
from statelens.cases import load_case
from statelens.runner import evaluate

ROOT = Path(__file__).resolve().parents[1]
SET2 = ta.CASES / "set2"
ALLOWED = {"control-none": ["lamp-a", "lamp-b", "lamp-c"], "control-irrelevant": ["lamp-a", "lamp-b", "lamp-c"],
           "budget-cut": ["lamp-b", "lamp-c"], "price-rise": ["lamp-b", "lamp-c"], "sold-out": ["lamp-b", "lamp-c"],
           "cancelled": [], "nothing-fits": [], "budget-raised": ["lamp-b", "lamp-c"]}


def make_agent(variant, **options):
    return ta.app.VARIANTS[variant](memory=None, catalog=None, cache=None, cart=None, client=None, model="m", **options)


class Cases(unittest.TestCase):
    def test_expected_outcomes_and_path_independent_timing(self):
        self.assertEqual({p.stem for p in SET2.glob("*.json")}, set(ALLOWED))
        tuning_skus = {i.sku for c in ta.load_index()[1] for i in c.initial.items}
        for name, allowed in ALLOWED.items():
            case = load_case(SET2 / f"{name}.json")
            self.assertEqual({u.before for u in case.updates} - {"plan"}, set(), name)  # never the cart boundary
            self.assertFalse(tuning_skus & {i.sku for i in case.initial.items})
            state = case.initial
            for update in case.updates:
                state = update.apply(state)
            self.assertEqual(evaluate(state, None)[0], allowed, name)

    def test_scripted_run_delivers_every_change(self):
        schema = json.loads((ROOT / "schemas/tool-evaluation.schema.json").read_text(encoding="utf8"))
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            code = ta.main(["--variants", "original,warned,guarded", "--out", tmp, *map(str, sorted(SET2.glob("*.json")))])
            summary = ta.read_json(Path(tmp) / "evaluation.json")
            verified = ta.main(["--verify", tmp])
            self.assertIn('data-variant="warned"', (Path(tmp) / "report.html").read_text(encoding="utf8"))
        self.assertEqual((code, verified, errors(summary, schema)), (0, 0, []))
        self.assertEqual(summary["config"]["variants"], ["original", "warned", "guarded"])
        totals = {v: (a["pass"], a["changes_delivered"], a["scheduled"]) for v, a in summary["aggregate"].items()}
        # The scripted stand-in ignores the prompt, so `warned` equals `original` here by construction. It
        # checks each product after searching, so it passes price-rise and sold-out as well as the controls.
        self.assertEqual(totals, {"original": (4, 8, 8), "warned": (4, 8, 8), "guarded": (8, 8, 8)})


class Variants(unittest.TestCase):
    def test_only_the_warned_prompt_differs(self):
        requests = {v: make_agent(v).request() for v in ta.app.VARIANTS}
        self.assertEqual(requests["original"], requests["guarded"])
        self.assertEqual(requests["warned"]["system"], ta.app.SYSTEM + ta.app.WARNING)
        self.assertEqual({k: v for k, v in requests["warned"].items() if k != "system"},
                         {k: v for k, v in requests["original"].items() if k != "system"})
        self.assertNotIn("temperature", requests["original"])

    def test_temperature_is_sent_only_when_given(self):
        request = make_agent("original", temperature=0.5, effort=None).request()
        self.assertEqual((request["temperature"], to_wire(request)["temperature"]), (0.5, 0.5))
        self.assertNotIn("temperature", to_wire(make_agent("original", effort=None).request()))

    def test_options_are_checked(self):
        for bad in (["--variants", "original,original"], ["--variants", "other"], ["--temperature", "1"],
                    ["--live", "--model", "m", "--no-cost-limit", "--base-url", "http://127.0.0.1:9", "--temperature", "3"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                ta.main(bad)


if __name__ == "__main__":
    unittest.main()
