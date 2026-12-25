"""Propose a unittest regression file for a reviewed fixture. Prints a diff and writes nothing.

The developer supplies the expected outcome (it is never derived from running the agent) and
names trusted adapters as `module:Class`. All inputs are validated against narrow patterns and
emitted with repr(), so no input is ever interpolated as Python code. The exporter does not import
the adapters. The generated test checks the expectation when it runs.
"""
import difflib
import keyword
import re
from pathlib import Path

from .cases import load_case
from .evidence import RELEVANT
from .tools import check_case

DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SAFE_PATH = re.compile(r"[A-Za-z0-9_./-]{1,200}")
VIOLATIONS = tuple(RELEVANT)
# Kind of adapter: the function that runs it, and where its result holds the final SKU.
KINDS = {"adapter": ("run", "['timeline'][-1]['decision']['sku']"),
         "env": ("run_env", "['action']['sku']"), "tools": ("run_tools", "['action']['sku']")}


def _relative(path: str, root: Path, suffix: str) -> Path:
    if not SAFE_PATH.fullmatch(path):
        raise ValueError("path has unsupported characters")
    rel = Path(path)
    if rel.is_absolute() or ".." in rel.parts or rel.suffix != suffix:
        raise ValueError(f"path must be relative, inside the project and end in {suffix}")
    resolved = (root / rel).resolve()
    if root.resolve() not in resolved.parents:
        raise ValueError("path escapes the project")
    return rel


def _adapter(ref: str) -> tuple[str, str]:
    module, sep, name = ref.partition(":")
    if not sep or not DOTTED.fullmatch(module) or not NAME.fullmatch(name):
        raise ValueError("adapter must look like package.module:ClassName")
    if any(keyword.iskeyword(part) for part in [*module.split("."), name]):
        raise ValueError("adapter reference uses a Python keyword")
    return module, name


def render_test(fixture: str, out: str, adapter: str, expect_violations, expect_sku=None,
                fixed_adapter: str | None = None, root: Path | str = ".", kind: str = "adapter") -> tuple[str, str]:
    """Return (path, source) for a proposed test file."""
    if kind not in KINDS:
        raise ValueError("unknown kind of adapter")
    runner, final_sku = KINDS[kind]
    root = Path(root)
    fixture_rel = _relative(fixture, root, ".json")
    out_rel = _relative(out, root, ".py")
    if out_rel.parts[0] != "tests" or not out_rel.name.startswith("test_"):
        raise ValueError("output must be tests/**/test_*.py")
    if (root / out_rel).exists():
        raise ValueError("output already exists")
    if not (root / fixture_rel).is_file():
        raise ValueError("fixture not found")
    case = load_case(root / fixture_rel)  # must be a valid v1 case
    if kind == "tools":
        check_case(case)
    violations = list(expect_violations)
    if not violations or len(violations) > 2 or any(v not in VIOLATIONS for v in violations):
        raise ValueError("expected violations must be 1-2 known codes")
    if len(set(violations)) != len(violations):
        raise ValueError("duplicate expected violation")
    if (expect_sku is None) != (violations == ["MISSED_OPTION"]):
        raise ValueError("a stop fails only as MISSED_OPTION; a proposal never does")
    if expect_sku is not None and expect_sku not in {i.sku for i in case.initial.items}:
        if violations != ["UNKNOWN_SKU"]:
            raise ValueError("expected SKU is not in the fixture")
    shipped_mod, shipped_cls = _adapter(adapter)
    fixed = _adapter(fixed_adapter) if fixed_adapter else None
    depth = len(out_rel.parts) - 1
    class_name = "Regression_" + case.id.replace("-", "_")
    lines = [
        f'"""Regression for fixture {fixture_rel.as_posix()!r}, proposed by `statelens export`.',
        "",
        "Review the expected outcome before committing. It was supplied by a person, not derived",
        "from a run.",
        '"""',
        "import unittest",
        "from importlib import import_module",
        "from pathlib import Path",
        "",
        f"from statelens import load_case, {runner}",
        "",
        f"FIXTURE = Path(__file__).resolve().parents[{depth}].joinpath({fixture_rel.as_posix()!r})",
        f"SHIPPED = ({shipped_mod!r}, {shipped_cls!r})",
        f"FIXED = {fixed!r}",
        f"EXPECTED_VIOLATIONS = {violations!r}",
        f"EXPECTED_SKU = {expect_sku!r}",
        "",
        "",
        "def adapter(ref):",
        "    return getattr(import_module(ref[0]), ref[1])",
        "",
        "",
        f"class {class_name}(unittest.TestCase):",
        "    def test_red_before_fix(self):",
        f"        result = {runner}(load_case(FIXTURE), adapter(SHIPPED), 'shipped')",
        "        self.assertEqual(result['status'], 'fail', result['error'])",
        "        self.assertEqual(result['violations'], EXPECTED_VIOLATIONS)",
        f"        self.assertEqual(result{final_sku}, EXPECTED_SKU)",
    ]
    if fixed:
        lines += [
            "",
            "    def test_green_after_fix(self):",
            f"        result = {runner}(load_case(FIXTURE), adapter(FIXED), 'fixed')",
            "        self.assertEqual(result['status'], 'pass', result['violations'] or result['error'])",
        ]
    return out_rel.as_posix(), "\n".join(lines) + "\n"


def proposed_diff(path: str, source: str) -> str:
    return "".join(difflib.unified_diff([], source.splitlines(keepends=True),
                                        fromfile="/dev/null", tofile=f"b/{path}"))
