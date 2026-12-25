"""Offline check of the installed tool-agent commands with sockets blocked in every process.

    python3 scripts/check_tool_agent.py

Runs in the current directory's import context and writes to a temporary folder only.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BLOCK = '''import socket
def _refuse(*args, **kwargs):
    raise OSError("network blocked by check")
socket.socket.connect = socket.socket.connect_ex = _refuse
socket.create_connection = socket.getaddrinfo = _refuse
'''
PROBE = '''def probe(payload):
    import socket
    try:
        socket.create_connection(("127.0.0.1", 9))
    except OSError as exc:
        return "blocked by check" in str(exc)
    return False
'''


def main():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "sitecustomize.py").write_text(BLOCK)
        (root / "probe_target.py").write_text(PROBE)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            [folder, *filter(None, [os.environ.get("PYTHONPATH")])]))

        def step(code, *args):
            done = subprocess.run([sys.executable, *args], env=env, capture_output=True, text=True, timeout=120)
            if done.returncode != code:
                raise SystemExit(f"{args}: exit {done.returncode}, expected {code}\n{done.stdout}{done.stderr}")
            return done.stdout
        # Workers inherit the import path, so the block must hold inside them too.
        step(0, "-c", "from statelens.isolation import run_worker as r;"
             "assert r('probe_target:probe', {}, timeout=20) == (None, True)")
        first, second = str(root / "scripted"), str(root / "replayed")
        step(0, "-m", "integrations.tool_agent", "--out", first)
        text = step(0, "-m", "integrations.tool_agent", "--replay", first, "--out", second)
        assert "24/24 recorded runs with no provider call" in text, text
        for out in (first, second):
            step(0, "-m", "integrations.tool_agent", "--verify", out)
        recording = root / "scripted/recordings/tool-budget-cut-original-t1.json"
        recording.write_text(recording.read_text().replace("You are a shopping assistant", "You are a clerk"))
        assert "MISMATCH tool-budget-cut-original-t1" in step(
            1, "-m", "integrations.tool_agent", "--replay", first, "--out", second)
    print("Tool agent check passed: scripted run, replay, verification and mismatch, all offline")


if __name__ == "__main__":
    main()
