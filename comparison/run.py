"""Run the same agent through three ways of testing it and print what each one reports.

    pip install pytest==9.2.0 pytest-asyncio==1.5.0 langwatch-scenario==2.0.0
    python comparison/run.py

Needs no key. Exits 1 when an outcome differs from EXPECTED and 2 when a tool is not installed.
A test that has not finished after LIMIT seconds is stopped and shown as `hung`.
"""
import importlib.metadata as metadata
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = ("statelens", "pytest", "scenario")
BOTS = ("agent", "fixed_agent", "guesses", "hangs")
CASES = ("budget", "sold", "no")  # first word of each test id
LIMIT = 45  # three 5-second StateLens deadlines plus a cold start need about 20
PACKAGES = {"pytest": "9.2.0", "pytest-asyncio": "1.5.0", "langwatch-scenario": "2.0.0"}
FINDS, OK, HUNG = ("failed", "failed", "passed"), ("passed",) * 3, ("hung",) * 3
EXPECTED = {("statelens", "agent"): FINDS, ("statelens", "fixed_agent"): OK, ("statelens", "guesses"): FINDS,
            ("statelens", "hangs"): ("failed",) * 3,
            **{(t, b): want for t in ("pytest", "scenario")
               for b, want in zip(BOTS, (FINDS, OK, OK, HUNG))}}


def lines(tool):
    """Lines a person writes: not blank and not only a comment."""
    return sum(bool(x.strip()) and not x.strip().startswith("#")
               for p in (HERE / f"with_{tool}").iterdir() if p.suffix in (".py", ".json")
               for x in p.read_text(encoding="utf8").splitlines())


def outcomes(tool, bot):
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    # Each tool loads only its own plugins. Scenario's are slow to import on a cold machine.
    plugins = ["-p", "pytest_asyncio.plugin"] if tool == "scenario" else []
    env |= {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "BOT": bot, "PYTHONPATH": os.pathsep.join((str(HERE), str(HERE.parent)))}
    with tempfile.TemporaryDirectory() as cwd:
        try:
            done = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *plugins, "-rA", "--tb=short",
                                   str(HERE / f"with_{tool}")], cwd=cwd, env=env, capture_output=True, text=True,
                                  timeout=LIMIT)
        except subprocess.TimeoutExpired:
            return ("hung",) * 3
    found = {}
    for verdict, name in re.findall(r"^(PASSED|FAILED|ERROR) .*?\[([a-z]+)", done.stdout, re.M):
        found[name] = verdict.lower()
    return tuple(found.get(c, "missing") for c in CASES)


def installed():
    """False when a package is missing, so an incomplete table is never printed as a result."""
    ready = True
    for name, tested in PACKAGES.items():
        try:
            version = metadata.version(name)
        except metadata.PackageNotFoundError:
            print(f"{name} is not installed", file=sys.stderr)
            ready = False
            continue
        if version != tested:
            print(f"Note: {name} {version}; the documented result used {tested}")
    return ready


def main():
    if not installed():
        return 2
    jobs = [(t, b) for t in TOOLS for b in BOTS]
    with ThreadPoolExecutor(4) as pool:
        results = dict(zip(jobs, pool.map(lambda job: outcomes(*job), jobs)))
    print("Lines written: " + ", ".join(f"{t} {lines(t)}" for t in TOOLS))
    print(f"{'tool':<10} {'agent':<12} budget-cut  sold-out  no-change")
    for (tool, bot), (cut, sold, none) in results.items():
        print(f"{tool:<10} {bot:<12} {cut:<11} {sold:<9} {none}")
    different = [k for k in jobs if results[k] != EXPECTED[k]]
    for tool, bot in different:
        print(f"DIFFERS from the documented result: {tool} {bot}")
    return int(bool(different))


if __name__ == "__main__":
    raise SystemExit(main())
