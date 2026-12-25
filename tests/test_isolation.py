"""Phase B: process isolation, whole-run deadline, cleanup and result validation."""
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from schema_check import errors
from integrations.shop_agent import CASES, FixedShopAgentAdapter, ShopAgentAdapter
from statelens import load_case, run
from statelens.cli import main
from statelens.isolation import CLEANUP_ALLOWANCE, run_isolated, run_worker
from statelens.report import save

ROOT = Path(__file__).resolve().parents[1]
CASE = load_case(ROOT / "examples/budget-cut.json")
T = "isolation_targets:"
SHOP = "integrations.shop_agent:"


def children():
    out = subprocess.run(["ps", "-o", "pid=,stat=,args=", "--ppid", str(os.getpid())],
                         capture_output=True, text=True).stdout
    return [x for x in out.splitlines() if "statelens._worker" in x]


def workers_for(marker):
    out = subprocess.run(["ps", "-eo", "args="], capture_output=True, text=True).stdout
    return [x for x in out.splitlines() if marker in x and "ps -eo" not in x]


class Lifecycle(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.marker = Path(folder.name) / "late.txt"
        patch = mock.patch.dict(os.environ, {"STATELENS_TEST_MARKER": str(self.marker)})
        patch.start()
        self.addCleanup(patch.stop)

    def failure(self, target, kind, timeout=1.0):
        start = time.monotonic()
        result = run_isolated(CASE, target, "x", timeout=timeout)
        self.assertLess(time.monotonic() - start, timeout + CLEANUP_ALLOWANCE)
        self.assertEqual(result["error"], {"stage": "worker", "type": kind})
        self.assertEqual((result["version"], result["status"], result["timeline"]), (3, "error", []))
        self.assertIsNone(result["observations"])
        self.assertEqual(result["evidence"]["capture"], "unknown")
        self.assertEqual(children(), [])
        return result

    def test_infinite_loop(self):
        self.failure(T + "Loops", "WorkerTimeout")

    def test_constructor_hang(self):
        self.failure(T + "HangsInConstructor", "WorkerTimeout")

    def test_abrupt_exit_is_never_a_pass(self):
        self.failure(T + "Exits", "WorkerExit", timeout=20)

    def test_import_failure(self):
        self.failure("no_such_module:Agent", "WorkerImport", timeout=20)

    def test_no_activity_after_cleanup(self):
        self.failure(T + "LateThreadThenHang", "WorkerTimeout", timeout=0.6)
        self.assertEqual(run_isolated(CASE, T + "LateThread", timeout=20)["status"], "pass")
        time.sleep(1.0)
        self.assertFalse(self.marker.exists())

    def test_descendants_in_the_group_are_stopped(self):
        self.failure(T + "Descendant", "WorkerTimeout", timeout=1.0)
        self.assertEqual(workers_for(str(self.marker)), [])
        time.sleep(1.4)
        self.assertFalse(self.marker.exists())

    def test_repeated_timeouts_leave_nothing(self):
        before = len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else None
        for _ in range(4):
            self.failure(T + "HangsInConstructor", "WorkerTimeout", timeout=0.3)
        if before is not None:
            self.assertEqual(len(os.listdir("/proc/self/fd")), before)

    def test_interrupt_cleans_up(self):
        real = subprocess.Popen.wait
        calls = []

        def interrupted(proc, timeout=None):
            if not calls:
                calls.append(1)
                raise KeyboardInterrupt
            return real(proc, timeout)
        with mock.patch.object(subprocess.Popen, "wait", interrupted):
            with self.assertRaises(KeyboardInterrupt):
                run_isolated(CASE, T + "Loops", timeout=20)
        self.assertEqual(children(), [])


class Transfer(unittest.TestCase):
    def test_bad_results(self):
        for target, kind in (("huge", "WorkerOutput"), ("not_json", "WorkerOutput"),
                             ("truncated", "WorkerOutput")):
            self.assertEqual(run_worker(T + target, {}, timeout=20), (kind, None), target)

    def test_worker_cannot_certify_its_own_verdict(self):
        payload_target = mock.patch("statelens.isolation.RUN_TARGET", T + "forged")
        with payload_target:
            result = run_isolated(CASE, T + "Good", timeout=20)
        self.assertEqual(result["error"], {"stage": "worker", "type": "WorkerOutput"})

    def test_same_as_direct_runner(self):
        for path in sorted(CASES.glob("*.json"))[:3] + [ROOT / "examples/cancel.json"]:
            case = load_case(path)
            for cls in (ShopAgentAdapter, FixedShopAgentAdapter):
                isolated = run_isolated(case, SHOP + cls.__name__, "same", timeout=20)
                self.assertEqual(isolated, run(case, cls, "same", observe=True), path.stem)

    def test_adapter_error_keeps_its_stage_and_hides_text(self):
        result = run_isolated(CASE, T + "Raises", timeout=20)
        self.assertEqual(result["error"], {"stage": "search", "type": "RuntimeError"})
        self.assertEqual(result["version"], 2)
        self.assertNotIn("Jane", json.dumps(result))


class Inputs(unittest.TestCase):
    def test_invalid_timeouts_start_nothing(self):
        with mock.patch("subprocess.Popen", side_effect=AssertionError("started")):
            for bad in (0, -1, math.nan, math.inf, -math.inf, True, None, "5", 1e9):
                with self.assertRaises(ValueError, msg=repr(bad)):
                    run_isolated(CASE, T + "Good", timeout=bad)
            for bad in ("", "x", "a:b:c", "a:", ":b", "../x:y", "a b:c", "class:x", None):
                with self.assertRaises(ValueError, msg=repr(bad)):
                    run_isolated(CASE, bad)


class Command(unittest.TestCase):
    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            return main(list(args)), out.getvalue() + err.getvalue()

    def test_check_with_adapter(self):
        schema = json.loads((ROOT / "schemas/results.v3.schema.json").read_text(encoding="utf8"))
        case = str(CASES / "stale-plan.json")
        with tempfile.TemporaryDirectory() as folder:
            for target, timeout, code, version in ((SHOP + "ShopAgentAdapter", "20", 1, 2),
                                                   (SHOP + "FixedShopAgentAdapter", "20", 0, 2),
                                                   (T + "Loops", "0.5", 2, 3)):
                got, text = self.invoke("check", case, "--adapter", target, "--timeout", timeout,
                                        "--out", folder)
                self.assertEqual(got, code, text)
                data = json.loads((Path(folder) / "results.json").read_text(encoding="utf8"))
                self.assertEqual(data["version"], version)
                if version == 3:
                    self.assertEqual(errors(data, schema), [])
                    self.assertIn("WorkerTimeout", (Path(folder) / "report.html").read_text(encoding="utf8"))
            for bad in ("nan", "inf", "0", "-1", "x"):
                try:
                    got, _ = self.invoke("check", case, "--adapter", T + "Good", "--timeout", bad)
                except SystemExit as exc:
                    got = exc.code
                self.assertEqual(got, 2, bad)

    def test_older_formats_unchanged(self):
        schema = json.loads((ROOT / "schemas/results.v3.schema.json").read_text(encoding="utf8"))
        with tempfile.TemporaryDirectory() as folder:
            save([run(CASE, ShopAgentAdapter, observe=True), run(CASE, ShopAgentAdapter)], folder)
            data = json.loads((Path(folder) / "results.json").read_text(encoding="utf8"))
        self.assertEqual(data["version"], 2)
        self.assertNotEqual(errors(data, schema), [])


if __name__ == "__main__":
    unittest.main()
