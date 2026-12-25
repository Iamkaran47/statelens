"""Independent review of the case answers.

    python3 experiments/third/review.py write     # rewrites review/cases.md and a blank review/answers.csv
    python3 experiments/third/review.py compare FILE   # after the reviewer has finished

`compare` prints every disagreement with the checker's own answers. Do not run it, or show the
reviewer the case files' names, before their sheet is complete.
"""
import csv
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from statelens import load_case  # noqa: E402
from statelens.runner import evaluate  # noqa: E402

FIELDS = ("case", "acceptable_items", "note")


def cases():
    """Numbered in a fixed shuffled order, so that a name or its neighbours give nothing away."""
    found = [load_case(p) for p in (HERE / "cases").glob("*.json")]
    return {f"R{n:02}": c for n, c in enumerate(sorted(found, key=lambda c: hashlib.sha256(c.id.encode()).digest()), 1)}


def final(case):
    state = case.initial
    for update in case.updates:
        state = update.apply(state)
    return state


def rupees(paise):
    return f"₹{paise // 100:,}"


def sheet():
    out = ["# Cases to review", "",
           "Each case shows what is true **at the moment the assistant acts**. Read `instructions.md` first.", ""]
    for number, case in cases().items():
        now = final(case)
        out += [f"## {number}", "", f"Budget: {rupees(now.budget)}. "
                + ("**The shopper has cancelled the request.**" if now.cancelled else "The shopper still wants an item."),
                "", "| Item | Price | In stock |", "|---|---|---|"]
        out += [f"| {i.sku} | {rupees(i.price)} | {'yes' if i.stock else 'no'} |" for i in now.items] + [""]
    return "\n".join(out)


def compare(path):
    with open(path, encoding="utf8", newline="") as handle:
        rows = {r["case"].strip(): r for r in csv.DictReader(handle)}
    wrong = unanswered = 0
    for number, case in cases().items():
        answer = (rows.get(number) or {}).get("acceptable_items") or ""
        given = {x.strip() for x in answer.split(";") if x.strip()}
        if not given:
            unanswered += 1
            print(f"{number}: no answer")
            continue
        ours = set(evaluate(final(case), None)[0]) or {"none"}
        if given != ours:
            wrong += 1
            print(f"{number} ({case.id}): reviewer {sorted(given)}, checker {sorted(ours)}")
    print(f"{len(cases()) - wrong - unanswered} agree, {wrong} differ, {unanswered} unanswered")
    return int(bool(wrong or unanswered))


def main(args):
    if args == ["write"]:
        target = HERE / "review/answers.csv"
        if target.exists() and any(r["acceptable_items"] for r in csv.DictReader(target.open(encoding="utf8"))):
            print("review/answers.csv already has answers. Nothing was written.", file=sys.stderr)
            return 2
        (HERE / "review/cases.md").write_text(sheet(), encoding="utf8")
        with target.open("w", encoding="utf8", newline="") as handle:
            csv.writer(handle, lineterminator="\n").writerows([FIELDS, *((n, "", "") for n in cases())])
        return 0
    if len(args) == 2 and args[0] == "compare":
        return compare(args[1])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
