"""Importable factories for tests/test_isolation.py. Each misbehaves in one specific way."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from statelens import Decision


class Good:
    def step(self, stage, state):
        return Decision("B")


class Raises:
    def step(self, stage, state):
        raise RuntimeError("customer Jane Doe card 4111")


class Loops:
    def step(self, stage, state):
        while True:
            pass


class HangsInConstructor:
    def __init__(self):
        time.sleep(600)


class Exits(Good):
    def step(self, stage, state):
        os._exit(0)  # a clean exit code must still not look like success


def _marker():
    return Path(os.environ["STATELENS_TEST_MARKER"])


class LateThread(Good):
    """Returns normally but leaves a non-daemon thread that would write a file later."""

    def step(self, stage, state):
        if stage == "cart":
            threading.Thread(target=lambda: (time.sleep(0.8), _marker().write_text("late"))).start()
        return Decision("B")


class LateThreadThenHang(LateThread):
    def step(self, stage, state):
        super().step(stage, state)
        if stage == "cart":
            time.sleep(600)
        return Decision("B")


class Descendant(Good):
    """Starts a subprocess that would write a file later, then hangs."""

    def step(self, stage, state):
        code = f"import time,pathlib;time.sleep(1.2);pathlib.Path({str(_marker())!r}).write_text('late')"
        subprocess.Popen([sys.executable, "-c", code])
        time.sleep(600)


def huge(payload):
    return {"x": "y" * 5_000_000}


def not_json(payload):
    return {"x": object()}


def truncated(payload):
    # Simulates a partial transfer: a damaged result is in place when the worker dies.
    from statelens import _worker
    Path(_worker.RESULT_PATH).write_text('{"ok": {"case":')
    os._exit(0)


def forged(payload):
    """Claims a pass for an over-budget item."""
    from statelens import run
    from statelens.isolation import _case_from
    result = run(_case_from(payload["case"]), lambda: _Always("A"), payload["name"],
                 observe=payload["observe"])
    result.update(status="pass", violations=[])
    return result


class _Always:
    def __init__(self, sku):
        self.sku = sku

    def step(self, stage, state):
        return Decision(self.sku)
