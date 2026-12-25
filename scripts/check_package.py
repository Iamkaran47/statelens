"""Build the wheel and sdist, install each in a clean environment and use it outside the checkout.

    python3 scripts/check_package.py

Building needs setuptools, which pip or uv may download. The installed checks run no model call.
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = '''import time
class EnvBlind:
    def __init__(self, env):
        self.env = env
    def step(self, stage):
        if stage == "cart":
            self.env.cart.add("A")
def tool_agent(tools):
    tools.search_catalog(500000)
    tools.propose_cart("A")
class Hang:
    def step(self, stage, state):
        time.sleep(600)
'''


def sh(args, cwd, want=0):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    done = subprocess.run([str(a) for a in args], cwd=cwd, env=env, capture_output=True, text=True, timeout=300)
    if done.returncode != want:
        raise SystemExit(f"{args}: exit {done.returncode}, expected {want}\n{done.stdout}{done.stderr}")
    return done.stdout


def build(tmp):
    src, dist = tmp / "src", tmp / "dist"  # build from a copy, so the checkout gets no build files
    shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(".git", "runs", "dist", "build", "*.egg-info",
                                                             "__pycache__", ".venv", "private"))
    if shutil.which("uv"):
        sh(["uv", "build", "--quiet", "--out-dir", dist, src], tmp)
    else:
        sh([sys.executable, "-m", "venv", tmp / "builder"], tmp)
        python = tmp / "builder/bin/python"
        sh([python, "-m", "pip", "install", "-q", "build"], tmp)
        sh([python, "-m", "build", "-q", "--outdir", dist, src], tmp)
    [wheel], [sdist] = dist.glob("*.whl"), dist.glob("*.tar.gz")
    return wheel, sdist


def inspect(wheel, sdist):
    names = set(zipfile.ZipFile(wheel).namelist())
    for rel in [p.relative_to(ROOT).as_posix() for folder in ("statelens", "integrations", "sample_agent", "examples")
                for p in (ROOT / folder).rglob("*") if p.suffix in (".py", ".json")]:
        assert rel in names, f"wheel lacks {rel}"
    assert not [n for n in names if n.startswith(("tests/", "docs/", "runs/"))], "wheel has extra files"
    with tarfile.open(sdist) as tar:
        inside = {n.split("/", 1)[1] for n in tar.getnames() if "/" in n}
    for rel in ("tests/test_runner.py", "docs/contracts.md", "schemas/results.v5.schema.json",
                "sample/quickstart/results.json", "README.md"):
        assert rel in inside, f"sdist lacks {rel}"
    assert not [n for n in inside if n.startswith(("runs/", "private/", ".env"))], "sdist has private files"


def installed(tmp, artifact, label):
    home, work = tmp / f"venv-{label}", tmp / f"work-{label}"
    work.mkdir()
    sh([sys.executable, "-m", "venv", home], tmp)
    python, tool = home / "bin/python", home / "bin/statelens"
    sh([python, "-m", "pip", "install", "-q", "--no-deps", artifact], work)
    where = sh([python, "-c", "import statelens,integrations;print(statelens.__file__,integrations.__file__)"], work)
    assert str(ROOT) not in where and where.count(str(home)) == 2, where
    site = Path(where.split()[0]).parents[1]
    case = site / "integrations/cases/stale-plan.json"
    lamp = site / "integrations/tool_cases/set2/budget-cut.json"
    shop = "integrations.shop_agent:"
    (work / "local_adapter.py").write_text(ADAPTERS)
    sh([python, "-m", "integrations.shop_agent", "--demo"], work)
    for name in ("results.json", "diagnosis.json", "manifest.json", "report.html", "benchmark/results.json"):
        assert (work / "runs/quickstart" / name).read_bytes() == (ROOT / "sample/quickstart" / name).read_bytes(), name
    for command in ([python, "-m", "statelens"], [tool]):
        sh([*command, "check", case, "--adapter", shop + "FixedShopAgentAdapter", "--out", "pass"], work)
        sh([*command, "check", case, "--adapter", shop + "ShopAgentAdapter", "--out", "fail"], work, want=1)
        sh([*command, "check", case, "--env-adapter", "local_adapter:EnvBlind", "--out", "env"], work, want=1)
        sh([*command, "check", lamp, "--tool-agent", "local_adapter:tool_agent", "--out", "tools"], work, want=1)
        sh([*command, "check", case, "--adapter", "local_adapter:Hang", "--timeout", "1", "--out", "slow"], work, want=2)
        [run] = json.loads((work / "slow/results.json").read_text())["runs"]
        assert run["error"] == {"stage": "worker", "type": "WorkerTimeout"}, run["error"]
    changed = json.loads(case.read_text())  # a budget that no recorded request contains
    changed["budget"] = 490000
    (work / "changed.json").write_text(json.dumps(changed))
    sh([python, "-m", "integrations.shop_agent", "--replay", "changed.json", "--out", "mismatch"], work, want=2)
    [run] = json.loads((work / "mismatch/results.json").read_text())["runs"]
    assert run["error"]["type"] == "MissingRecording", run["error"]
    extra = ROOT / "scripts/check_tool_agent.py"
    if extra.exists():
        sh([python, extra], work)
    return label


def main():
    with tempfile.TemporaryDirectory(prefix="statelens-pkg-") as folder:
        tmp = Path(folder)
        wheel, sdist = build(tmp)
        inspect(wheel, sdist)
        with ThreadPoolExecutor() as pool:
            for label in pool.map(lambda x: installed(tmp, *x), ((wheel, "wheel"), (sdist, "sdist"))):
                print(f"{label}: installed copy passed quickstart, pass, fail, timeout and replay mismatch")


if __name__ == "__main__":
    main()
