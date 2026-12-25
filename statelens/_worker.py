"""Child side of statelens.isolation. Started with ENTRY; not a public API.

Exit codes: 0 result written, 3 target could not be imported, 4 target raised, 5 result unusable.
No exception text is ever written or printed.
"""
import importlib
import json
import math
import os
import signal

ENTRY = "import os,sys;from statelens._worker import main;os._exit(main(sys.argv[1]))"
RESULT_PATH = None  # Set by main(); where the parent looks for the finished result.
IMPORT_FAILED, RAISED, UNUSABLE = 3, 4, 5


class LoadError(Exception):
    """The target module or name could not be imported."""


def load(target):
    module, name = target.split(":")
    try:
        return getattr(importlib.import_module(module), name)
    except BaseException:
        raise LoadError() from None


def main(folder):
    global RESULT_PATH
    RESULT_PATH = os.path.join(folder, "result.json")
    with open(os.path.join(folder, "job.json"), encoding="utf8") as handle:
        job = json.load(handle)
    if hasattr(signal, "alarm"):
        # Backstop if the parent itself is killed: the kernel ends this process.
        signal.alarm(math.ceil(job["timeout"]) + 10)
    try:
        value = load(job["target"])(job["payload"])
    except LoadError:
        return IMPORT_FAILED
    except BaseException:
        return RAISED
    try:
        raw = json.dumps({"ok": value}, allow_nan=False).encode("utf8")
        if len(raw) > job["max_bytes"]:
            return UNUSABLE
        partial = RESULT_PATH + ".partial"
        with open(partial, "wb") as handle:
            handle.write(raw)
        os.replace(partial, RESULT_PATH)  # the parent never sees a half-written result
    except BaseException:
        return UNUSABLE
    return 0  # ENTRY then calls os._exit, which ends threads the application left running
