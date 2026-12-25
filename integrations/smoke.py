"""Release smoke check for the v0.1 quickstart. Offline: sockets are blocked for the whole process.

    python3 -m integrations.smoke [--out DIR]     # exit 0 only if every check holds

It runs the documented demo, then checks the written files against outcomes stated here,
independently of the demo's own expectations: the original proposes A and fails OVER_BUDGET,
the corrected version proposes B and passes, the HTML shows those values and the captured reads
from the same runs, and no model provider was called. It also runs a fixture whose outcome must
differ from the incident and requires exit 1, so a broken demo cannot appear green.
"""
import argparse
import contextlib
import io
import json
import re
import socket
import sys
from pathlib import Path

from integrations import shop_agent

WANT = {"shop-model-shipped": ("fail", ["OVER_BUDGET"], "A"),
        "shop-model-revalidating": ("pass", [], "B")}
UNEXPECTED_FIXTURE = shop_agent.CASES / "no-change.json"


def _refuse(*args, **kwargs):
    raise OSError("network blocked by smoke check")


def block_network():
    socket.socket.connect = _refuse
    socket.socket.connect_ex = _refuse
    socket.create_connection = _refuse
    socket.getaddrinfo = _refuse


def _quiet(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = shop_agent.main(argv)
    return code, out.getvalue()


def check(out: Path) -> list[str]:
    problems = []

    def need(ok, message):
        if not ok:
            problems.append(message)

    code, text = _quiet(["--demo", "--out", str(out)])
    need(code == 0, f"demo exit {code}, expected 0")
    for name in shop_agent.DEMO_FILES:
        path = out / name
        need(path.is_file() and path.stat().st_size > 0, f"missing or empty {name}")
    if problems:
        return problems
    runs = json.loads((out / "results.json").read_text(encoding="utf8"))["runs"]
    html = (out / "report.html").read_text(encoding="utf8")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf8"))
    need(sorted(r["adapter"] for r in runs) == sorted(WANT), "unexpected set of runs")
    need(len({json.dumps([r["case"], r["initial"]]) for r in runs}) == 1, "runs used different fixtures")
    for r in runs:
        want = WANT.get(r["adapter"])
        sku = None if r["error"] else r["timeline"][-1]["decision"]["sku"]
        need(want is not None and (r["status"], r["violations"], sku) == want,
             f"{r['adapter']} gave {(r['status'], r['violations'], sku)}")
        need(f'data-adapter="{r["adapter"]}" data-status="{r["status"]}" data-proposed="{sku}"' in html,
             f"report card for {r['adapter']} does not match results.json")
        block = html.split(f'data-evidence="{r["adapter"]}"', 1)[-1].split("</details>", 1)[0]
        ops = re.findall(r'<tr[^>]* data-op="([^"]*)"', block)
        need(ops and ops == [o["op"] for o in r["observations"] or []],
             f"report reads for {r['adapter']} do not match results.json")
        need(f"proposes {sku} at" in text, f"terminal output lacks proposal for {r['adapter']}")
    need(manifest.get("model_provider_calls") == 0, "model provider calls not zero")
    need("Report " in text and "report.html" in text, "terminal output lacks report path")
    bad, _ = _quiet(["--demo", str(UNEXPECTED_FIXTURE), "--out", str(out / "unexpected")])
    need(bad == 1, f"unexpected outcome gave exit {bad}, expected 1")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(prog="integrations.smoke")
    parser.add_argument("--out", default="runs/smoke")
    opts = parser.parse_args(argv)
    block_network()
    problems = check(Path(opts.out))
    for p in problems:
        print("FAIL", p)
    print("Smoke check " + ("failed" if problems else "passed: demo reproduced offline, report matches JSON"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
