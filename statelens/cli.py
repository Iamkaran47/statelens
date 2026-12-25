import argparse
import os
import sys
from .cases import demo_cases, load_case
from .runner import POLICIES, Reference, run
from .report import save
from .isolation import DEFAULT_TIMEOUT, check_target, check_timeout, run_isolated
from .export import KINDS, proposed_diff, render_test


def main(args=None):
    parser = argparse.ArgumentParser(prog="statelens")
    actions = parser.add_subparsers(dest="action", required=True)
    demo = actions.add_parser("demo", help="compare all four simulated strategies")
    demo.add_argument("--out", default="runs/demo")
    check = actions.add_parser("check", help="gate one or more JSON cases")
    check.add_argument("files", nargs="+")
    subject = check.add_mutually_exclusive_group(required=True)
    subject.add_argument("--policy", choices=POLICIES, help="built-in reference policy")
    subject.add_argument("--adapter", help="your adapter, package.module:name, built with no arguments. "
                         "Each case runs in its own process (POSIX)")
    subject.add_argument("--env-adapter", help="recommended: your adapter, package.module:name, built with sources "
                         "that StateLens owns and logs. Its step receives no facts")
    subject.add_argument("--tool-agent", help="a tool-calling agent that runs its own loop, package.module:function, "
                         "called with the StateLens tools")
    check.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                       help="seconds per case with an adapter, including startup (default %(default)g)")
    check.add_argument("--name", default="custom", help="label for your adapter in reports")
    check.add_argument("--out", default="runs/check")
    export = actions.add_parser("export", help="print a proposed regression test as a diff")
    export.add_argument("fixture", help="reviewed v1 case, relative to the project")
    export.add_argument("--out", required=True, help="proposed test path, tests/**/test_*.py")
    export.add_argument("--adapter", required=True, help="shipped version, package.module:Class")
    export.add_argument("--kind", choices=tuple(KINDS), default="adapter",
                        help="env for an --env-adapter class, tools for a --tool-agent function")
    export.add_argument("--fixed-adapter", help="corrected version, package.module:Class")
    export.add_argument("--expect-violation", action="append", required=True,
                        help="reviewed violation code; repeat for two")
    which = export.add_mutually_exclusive_group(required=True)
    which.add_argument("--expect-sku", help="SKU the shipped version proposes")
    which.add_argument("--expect-stop", action="store_true", help="shipped version stops")
    opts = parser.parse_args(args)
    if opts.action == "export":
        try:
            path, source = render_test(opts.fixture, opts.out, opts.adapter, opts.expect_violation,
                                       None if opts.expect_stop else opts.expect_sku,
                                       opts.fixed_adapter, kind=opts.kind)
        except (OSError, ValueError, RecursionError) as exc:
            print(f"Export refused ({type(exc).__name__}): {exc}", file=sys.stderr)
            return 2
        print(proposed_diff(path, source), end="")
        return 0
    compare = opts.action == "demo"
    try:
        adapter = None if compare else opts.env_adapter or opts.tool_agent or opts.adapter
        if adapter:
            check_target(adapter)
            check_timeout(opts.timeout)
            if os.getcwd() not in map(os.path.abspath, sys.path):
                sys.path.insert(0, os.getcwd())  # so an installed `statelens` finds local adapters
        cases = list(demo_cases()) if compare else [load_case(f) for f in opts.files]
        if len({c.id for c in cases}) != len(cases):
            raise ValueError("duplicate case id")
        results = []
        for policy in POLICIES if compare else [opts.name if adapter else opts.policy]:
            group = [run_isolated(c, adapter, policy, timeout=opts.timeout,
                                  env=bool(opts.env_adapter), tools=bool(opts.tool_agent)) if adapter else
                     run(c, lambda: Reference(policy), policy) for c in cases]
            results.extend(group)
            passed = sum(r["status"] == "pass" for r in group)
            print(f"{policy} {passed}/{len(group)} passed")
            if not compare:
                for r in group:
                    if r["status"] != "pass":
                        print(r["case"], r["status"], r["violations"] or r["error"])
        save(results, opts.out)
        print(f"Reports written to {opts.out}")
        if any(r["status"] == "error" for r in results):
            return 2
        return int(not compare and any(r["status"] == "fail" for r in results))
    except (OSError, ValueError, RecursionError, NotImplementedError) as exc:
        print(f"Input or report error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 2
