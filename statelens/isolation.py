"""Run one whole evaluation in a separate process with a hard wall-clock deadline (POSIX only).

The application instance lives in one worker for search, plan and cart, so its caches and saved
plans behave as they do in process. The parent enforces the deadline, including interpreter
startup, then terminates the worker's process group. Results travel through a size-limited file,
so a partial transfer cannot block the parent.

This bounds time and cleans up. It is NOT a security sandbox: the worker has the caller's
filesystem, network and environment. A descendant that starts its own session leaves the process
group and is not stopped.
"""
import json
import keyword
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from . import _worker, evidence
from .cases import Case, identifier, parse
from .env import run_env
from .evidence import Read
from .runner import Decision, run
from .tools import check_case, playback, run_tools

DEFAULT_TIMEOUT = 30.0
MAX_TIMEOUT = 3600.0
TERM_GRACE = 1.0  # seconds between SIGTERM and SIGKILL
CLEANUP_ALLOWANCE = 3.0  # documented upper allowance after the deadline on an unloaded machine
MAX_RESULT_BYTES = 4_000_000
RUN_TARGET = "statelens.isolation:_run_payload"
FAILURES = ("WorkerTimeout", "WorkerExit", "WorkerImport", "WorkerOutput")
TARGET = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*:[A-Za-z_]\w*", re.ASCII)


def check_target(target) -> str:
    """Accept only `package.module:name`."""
    if not isinstance(target, str) or not TARGET.fullmatch(target) \
            or any(keyword.iskeyword(p) for p in re.split(r"[.:]", target)):
        raise ValueError("target must look like package.module:name")
    return target


def check_timeout(seconds) -> float:
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= MAX_TIMEOUT:
        raise ValueError(f"timeout must be a finite number of seconds, above 0 and at most {MAX_TIMEOUT:g}")
    return float(seconds)


def _signal_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):  # already gone (macOS reports EPERM for zombies)
        pass


def _stop(proc):
    """Terminate, wait briefly, then kill whatever is left in the group. Always reaps the worker."""
    if proc.poll() is None:
        _signal_group(proc.pid, signal.SIGTERM)
        try:
            proc.wait(TERM_GRACE)
        except subprocess.TimeoutExpired:
            pass
    _signal_group(proc.pid, signal.SIGKILL)
    proc.wait()


def run_worker(target: str, payload: dict, *, timeout: float = DEFAULT_TIMEOUT,
               max_bytes: int = MAX_RESULT_BYTES) -> tuple[str | None, object]:
    """Call `target(payload)` in a worker. Return (None, value) or (failure, None).

    `payload` and the value must be JSON. The value is untrusted: validate it before use.
    """
    check_target(target)
    timeout = check_timeout(timeout)
    if os.name != "posix":
        raise NotImplementedError("isolated runs need a POSIX system")
    with tempfile.TemporaryDirectory(prefix="statelens-") as folder:
        job = {"target": target, "payload": payload, "timeout": timeout, "max_bytes": max_bytes}
        (Path(folder) / "job.json").write_text(json.dumps(job, allow_nan=False), encoding="utf8")
        # The worker sees the caller's import path. -P keeps the current directory off it unless
        # the caller already had it.
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(os.path.abspath(p or ".") for p in sys.path))
        proc = subprocess.Popen([sys.executable, "-P", "-c", _worker.ENTRY, folder], env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            code = proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return "WorkerTimeout", None
        finally:
            _stop(proc)
        if code == _worker.IMPORT_FAILED:
            return "WorkerImport", None
        if code == _worker.UNUSABLE:
            return "WorkerOutput", None
        path = Path(folder) / "result.json"
        if code != 0 or not path.is_file():
            return "WorkerExit", None
        with path.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
        try:
            data = json.loads(raw.decode("utf8")) if len(raw) <= max_bytes else None
        except (ValueError, RecursionError):
            data = None
        if type(data) is not dict or set(data) != {"ok"}:
            return "WorkerOutput", None
        return None, data["ok"]


def _case_payload(case: Case) -> dict:
    updates = [{k: v for k, v in asdict(u).items() if not (k == "sku" and v is None)} for u in case.updates]
    return {"version": 1, "id": case.id, "currency": "INR", "budget": case.initial.budget,
            "items": [asdict(p) for p in case.initial.items], "updates": updates}


def _case_from(data: dict) -> Case:
    return parse(data)


def _run_payload(payload):
    case, factory = _case_from(payload["case"]), _worker.load(payload["factory"])
    if payload["tools"]:
        return run_tools(case, factory, payload["name"])
    if payload["env"]:
        return run_env(case, factory, payload["name"])
    return run(case, factory, payload["name"],
               observe=payload["observe"])


class _Playback:
    """Replays a worker's reported steps so the parent can recompute the result itself."""

    def __init__(self, data):
        self._data = data
        self._rows = iter(data["timeline"])
        if data["error"] and data["error"]["stage"] == "init":
            self._fail()
        if data.get("observations") is not None or (data["error"] or {}).get("stage") == "observe":
            self.observations = self._observations

    def _fail(self):
        raise type(identifier(self._data["error"]["type"]), (Exception,), {})()

    def step(self, stage, state):
        row = next(self._rows)
        if "decision" not in row:
            self._fail()
        return Decision(**row["decision"])

    def _observations(self):
        if self._data["error"]:
            self._fail()
        return [Read(**r) for r in self._data["observations"]]


class _EnvPlayback:
    """The same for a v4 run: repeats the worker's reads and its cart call on the parent's own cart."""

    def __init__(self, env, data):
        self._env, self._data = env, data
        self._fail_at("init")

    def _fail_at(self, stage):
        error = self._data["error"]
        if error and error["stage"] == stage:
            raise type(identifier(error["type"]), (Exception,), {})()

    def step(self, stage):
        self._env._world.reads += [Read(**r) for r in self._data["observations"] if r["stage"] == stage]
        action = self._data["action"]
        if stage == "cart" and action:
            self._env.cart.add(action["sku"]) if action["kind"] == "add" else self._env.cart.stop()
        self._fail_at(stage)


def _recompute(data, case, name, observe, env=False, tools=False):
    """Rebuild the result from the worker's decisions and reads with this process's rules.
    Return None unless it matches what the worker claimed in every field."""
    try:
        result = run_tools(case, playback(data), name) if tools else \
            run_env(case, lambda e: _EnvPlayback(e, data), name) if env else \
            run(case, lambda: _Playback(data), name, observe=observe)
        same = json.dumps(result, sort_keys=True) == json.dumps(data, sort_keys=True)
    except Exception:  # the data is untrusted: any surprise means it is unusable
        return None
    return result if same else None


def worker_failure(case: Case, name: str, kind: str) -> dict:
    """Results v3: the worker gave no usable result, so nothing about the run is known."""
    result = dict(version=3, case=case.id, adapter=name, currency="INR", initial=asdict(case.initial),
                  timeline=[], status="error", violations=[], allowed=[],
                  error={"stage": "worker", "type": kind}, observations=None)
    result["evidence"] = evidence.summarize(result, None)
    return result


def run_isolated(case: Case, factory: str, name="custom", *, timeout=DEFAULT_TIMEOUT,
                 observe=True, env=False, tools=False) -> dict:
    """Like `run`, but in a worker process that is gone when this returns.

    `factory` is an importable `package.module:name` that builds a fresh adapter with no arguments.
    With env=True it is an adapter for `run_env` instead, built with an Environment.
    With tools=True it is an agent for `run_tools`, called with a ToolBox.
    A completed run gives the same result as `run` (v1/v2), `run_env` (v4) or `run_tools` (v5). A
    worker that times out, dies or returns something unusable gives a v3 error result with unknown evidence, never a business verdict.
    """
    check_target(factory)
    identifier(name)
    if env and tools:
        raise ValueError("choose env or tools, not both")
    if tools:
        check_case(case)
    payload = {"case": _case_payload(case), "factory": factory, "name": name, "observe": bool(observe),
               "env": bool(env), "tools": bool(tools)}
    failure, data = run_worker(RUN_TARGET, payload, timeout=timeout)
    if failure is None:
        result = _recompute(data, case, name, bool(observe), bool(env), bool(tools))
        if result is not None:
            return result
        failure = "WorkerOutput"
    return worker_failure(case, name, failure)
