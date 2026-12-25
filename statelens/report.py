"""Render offline, timestamp-free reports from trusted local runs."""
from html import escape
import json
from pathlib import Path


def money(n):
    return f"₹{n // 100:,}.{n % 100:02d}"


def rev(n):
    return f"v{n}" if n is not None else "unknown"


def label(sku):
    return "Stop" if sku is None else f"SKU {sku}"


def describe(update):
    field = update["field"]
    v = update["value"]
    value = money(v) if field in ("budget", "price") else str(v)
    return f"{update.get('sku') or 'User'} · {field} → {value}"


def chosen(r):
    """SKU the run ended with, None for a stop. Only for runs with a verdict."""
    return r["action"]["sku"] if r.get("version", 1) >= 4 else r["timeline"][-1]["decision"]["sku"]


def render_calls(r):
    out = ['<p><b>Tool calls</b> in order</p><table><tr><th>Stage</th><th>Tool</th><th>Arguments</th><th>Outcome</th></tr>']
    for c in r["calls"]:
        args = "not usable" if c["arguments"] is None else ", ".join(f"{k}={v}" for k, v in c["arguments"].items())
        out.append(f'<tr><td>{escape(c["stage"])}</td><td>{escape(c["tool"])}</td><td>{escape(args)}</td>'
                   f'<td>{escape(c["outcome"])}</td></tr>')
    return "".join(out) + "</table>"


LOGGED_BY = {"harness": "logged by StateLens", "observed": "logged by the adapter's own test doubles",
             "unknown": "unknown"}


def render_evidence(r):
    ev = r["evidence"]
    last = " · ".join(f"{k} {rev(v) if v != 'unknown' else 'unknown'}" for k, v in ev["last_direct"].items())
    out = [f'<p><b>Observed reads</b> · {escape(LOGGED_BY[ev["capture"]])} · latest direct read: {escape(last)}</p>']
    if r["observations"]:
        out.append('<table><tr><th>Stage</th><th>Source</th><th>Operation</th><th>Source</th><th>Returned</th></tr>')
        for i, o in enumerate(r["observations"]):
            got = "miss" if o["result"] == "miss" else rev(o["returned_rev"])
            flag = " · older than source" if i in ev["stale"] else ""
            out.append(f'<tr><td>{escape(o["stage"])}</td><td>{escape(o["source"])}</td><td>{escape(o["op"])}</td>'
                       f'<td>v{o["source_rev"]}</td><td>{escape(got + flag)}</td></tr>')
        out.append('</table>')
    if ev["consistent_with"]:
        out.append(f'<p><b>Consistent with</b> {escape(", ".join(ev["consistent_with"]))}</p>'
                   '<small>Observed evidence only. A stale read does not prove it caused the failure. '
                   'Confirm with a controlled rerun.</small>')
    return "".join(out)


BASE_CSS = """*{box-sizing:border-box}body{margin:auto;padding:24px;max-width:960px;background:#f4f4f1;
color:#162f38;font:16px/1.55 system-ui,sans-serif}h1{font:normal clamp(32px,6vw,54px) Georgia;margin:.3em 0}
header{background:#10343c;color:#f8fcf5;padding:28px;border-radius:10px}
label,small{color:#44616a}b{font-weight:680}summary{cursor:pointer;overflow-wrap:anywhere}
table{border-collapse:collapse;width:100%;margin:12px 0}td,th{padding:9px 6px;text-align:left;
border-bottom:1px solid #cdd8d6;overflow-wrap:anywhere}details{border:1px solid #ccdad7;background:white;
padding:14px;border-radius:6px;margin:9px 0}article{border-left:3px solid #65ad9d;
padding-left:14px;overflow-wrap:anywhere;margin:14px 0}.pass{color:#066a51}.fail,.error{color:#a5311d}
.m{font:600 13px/1.5 monospace;letter-spacing:.08em}a{color:#0a6254}p{margin:10px 0}
@media(max-width:550px){body{padding:12px;font-size:14px}header{padding:18px}td,th{padding:6px 2px}}
"""


def render(results):
    chunks = ['''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>StateLens | Run report</title>
<style>
''' + BASE_CSS + '''</style></head><body><header><div class="m">STATELENS &nbsp; / &nbsp; LOCAL RUN &nbsp; / &nbsp; v1</div>
<h1>Did the cart respect the update?</h1>
<p>Each run checks a proposed item against the current spending limit, stock and cancellation state. No checkout is performed by StateLens.</p></header>''']
    chunks.append('<table><tr><th>Adapter</th><th>Pass</th><th>Fail</th><th>Error</th></tr>')
    for name in dict.fromkeys(r["adapter"] for r in results):
        states = [r["status"] for r in results if r["adapter"] == name]
        counts = "".join(f'<td class="{k}">{states.count(k)}</td>' for k in ("pass", "fail", "error"))
        chunks.append(f'<tr><td>{escape(name)}</td>{counts}</tr>')
    chunks.append('''</table><p>Expand any run to inspect the inputs. Versions describe snapshots the
adapter reports using. An older snapshot alone cannot establish why a decision failed.</p>
<small>Failures and errors appear first. Stop is correct after cancellation or when no eligible item remains.</small>''')
    ordered = sorted(results, key=lambda r: r["status"] == "pass")
    for i, r in enumerate(ordered):
        status = r["status"]
        reason = ", ".join(r["violations"]) or (r["error"] or {}).get("type", "")
        title = escape(f'{r["case"]} · {r["adapter"]} · {reason}'.rstrip(" ·"))
        opened = " open" if i == 0 else ""
        chunks.append(f'<details{opened}><summary><b class="{status}">{status.upper()}</b> &nbsp; {title}</summary>')
        if r["error"]:
            chunks.append(f'<p>Stopped during {escape(r["error"]["stage"])}. There is no business verdict.</p>')
        else:
            allowed = ", ".join(map(label, r["allowed"])) or "Stop"
            choice = label(chosen(r))
            chunks.append(f'<p><b>Proposed</b> {escape(choice)} &nbsp; / &nbsp; <b>Allowed</b> {escape(allowed)}</p>')
        initial = r["initial"]
        baseline = " · ".join(p["sku"] + " " + money(p["price"]) + (" in stock" if p["stock"] else " sold out")
                              for p in initial["items"])
        chunks.append(f'<small>START / v0 · Budget {money(initial["budget"])} · {escape(baseline)}</small>')
        for row in r["timeline"]:
            state = row["state"]
            change = " · ".join(map(describe, row["applied"])) or "No update"
            items = " · ".join(p["sku"] + " " + money(p["price"]) + (" in stock" if p["stock"] else " sold out")
                               for p in state["items"])
            cancel = " · CANCELLED" if state["cancelled"] else ""
            chunks.append(f'<article><b>{escape(row["stage"].upper())} / v{state["revision"]}</b> · {escape(change)}'
                          f'<br>Budget {money(state["budget"])}{cancel} · {escape(items)}')
            if "decision" in row:
                d = row["decision"]
                chunks.append(f'<br><small>Proposed {escape(label(d["sku"]))} · budget {rev(d["budget_rev"])}'
                              f' · catalog {rev(d["catalog_rev"])}</small>')
            chunks.append('</article>')
        if "calls" in r:
            chunks.append(render_calls(r))
        if r.get("version", 1) >= 2:
            chunks.append(render_evidence(r))
        chunks.append('</details>')
    return "\n".join(chunks) + "</body></html>\n"


def save(results, directory):
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    write_results(results, folder)
    (folder / "report.html").write_text(render(results), encoding="utf8")


# --- Launch report (quickstart) -------------------------------------------------------------
# Rendered only from the runs and controlled reruns passed in. Nothing here knows which item,
# verdict or intervention to expect. Missing evidence is shown as unknown.

LAUNCH_CSS = '''
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px;margin:14px 0}
.card{background:white;border:1px solid #ccdad7;border-radius:8px;padding:16px}
.card h3{margin:.1em 0 .4em;font:normal 24px Georgia}.big{font-size:22px;font-weight:680}
.tag{display:inline-block;font:600 12px/1.6 monospace;padding:0 6px;border-radius:4px;background:#e6efec}
.claimed{background:#fdf1dc}.captured{background:#e1f1ea}.unknown{background:#eee;color:#555}
tr.stale td{background:#fff3e8}section{margin:28px 0}h2{font:normal 28px Georgia;margin:.2em 0}
ol.steps{padding-left:20px}ol.steps li{margin:4px 0}
.scroll{overflow-x:auto}.scroll table{min-width:520px}
summary:focus-visible{outline:3px solid #0a6254;outline-offset:3px}details[open]>summary{margin-bottom:8px}
'''


def _price_of(state, sku):
    found = next((p for p in state["items"] if p["sku"] == sku), None)
    return None if found is None else found["price"]


def _proposal_text(r):
    if r["error"]:
        return "unknown (run stopped with an error)"
    final = r["timeline"][-1]
    sku = final["decision"]["sku"]
    if sku is None:
        return "Stop (no item)"
    price = _price_of(final["state"], sku)
    return f"SKU {sku} at {money(price)}" if price is not None else f"SKU {sku} (not in catalog)"


def _verdict_text(r):
    if r["error"]:
        return f'ERROR during {r["error"]["stage"]} ({r["error"]["type"]})'
    return r["status"].upper() + (" · " + ", ".join(r["violations"]) if r["violations"] else "")


def _check_same_input(runs):
    first = runs[0][1]
    for _, r in runs[1:]:
        if (r["case"], r["initial"]) != (first["case"], first["initial"]) or \
                [(t["stage"], t["applied"], t["state"]) for t in r["timeline"]] != \
                [(t["stage"], t["applied"], t["state"]) for t in first["timeline"]][:len(r["timeline"])]:
            raise ValueError("runs do not share one fixture")
        if r.get("version") != 2:
            raise ValueError("launch report needs results v2")


def _change_steps(r):
    initial = r["initial"]
    items = " · ".join(f'{p["sku"]} {money(p["price"])}' + ("" if p["stock"] else " sold out")
                       for p in initial["items"])
    out = [f'<li><b>Start / v0</b> · budget {money(initial["budget"])} · {escape(items)}</li>']
    for row in r["timeline"]:
        state = row["state"]
        change = " · ".join(map(describe, row["applied"])) or "no update"
        out.append(f'<li><b>Before {escape(row["stage"])} / v{state["revision"]}</b> · {escape(change)}'
                   f' · budget now {money(state["budget"])}</li>')
    return "<ol class=\"steps\">" + "".join(out) + "</ol>"


def _budget_line(r):
    budgets = [r["initial"]["budget"]] + [row["state"]["budget"] for row in r["timeline"]]
    shown = [budgets[0]] + [b for a, b in zip(budgets, budgets[1:]) if a != b]
    return " → ".join(money(b) for b in shown)


def _evidence_block(label_text, r):
    name = r["adapter"]
    reads_n = len(r.get("observations") or [])
    count = f"{reads_n} captured reads" if r.get("observations") else "reads unknown"
    out = [f'<details data-evidence="{escape(name)}"><summary><b>{escape(label_text)}</b> · '
           f'{escape(_verdict_text(r))} · show {escape(count)} and claimed versions</summary>']
    final = r["timeline"][-1] if r["timeline"] else None
    if final is not None and "decision" in final:
        d = final["decision"]
        out.append('<p><span class="tag claimed">CLAIMED BY AGENT</span> Versions the application says its '
                   f'proposal used: budget {rev(d["budget_rev"])} · catalog {rev(d["catalog_rev"])}. '
                   f'State at that stage: v{final["state"]["revision"]}. These are assertions, not observations.</p>')
    else:
        out.append('<p><span class="tag unknown">CLAIMED BY AGENT</span> unknown: no proposal recorded.</p>')
    reads, ev = r.get("observations"), r.get("evidence") or {}
    if not reads:
        out.append('<p><span class="tag unknown">CAPTURED</span> unknown: no reads were captured for this run.</p>')
    else:
        last = ev.get("last_direct") or {}
        latest = " · ".join(f"{k} {rev(v) if v != 'unknown' else 'unknown'}" for k, v in last.items()) or "unknown"
        out.append('<p><span class="tag captured">CAPTURED BY TEST DOUBLES</span> Every read the application '
                   f'made, logged by the fake clients it was given. Latest direct read: {escape(latest)}.</p>')
        out.append('<div class="scroll"><table><tr><th>#</th><th>Stage</th><th>Source</th><th>Operation</th>'
                   '<th>Source at</th><th>Value returned</th><th>Note</th></tr>')
        stale = set(ev.get("stale") or ())
        for i, o in enumerate(reads):
            got = "miss" if o["result"] == "miss" else rev(o["returned_rev"])
            note = "older than source" if i in stale else ""
            cls = ' class="stale"' if i in stale else ""
            out.append(f'<tr{cls} data-read="{i}" data-op="{escape(o["op"])}"><td>{i + 1}</td>'
                       f'<td>{escape(o["stage"])}</td><td>{escape(o["source"])}</td><td>{escape(o["op"])}</td>'
                       f'<td>v{o["source_rev"]}</td><td>{escape(got)}</td><td>{escape(note)}</td></tr>')
        out.append('</table></div>')
    consistent = ev.get("consistent_with") or []
    if consistent:
        out.append(f'<p><b>Consistent with</b> {escape(", ".join(consistent))}. Observed evidence only; '
                   'it does not establish the cause on its own.</p>')
    elif r["status"] == "pass" and ev.get("stale"):
        out.append('<p>A read older than its source was observed, but the proposal passed, so it is not '
                   'flagged against this run.</p>')
    out.append('</details>')
    return "".join(out)


def _rerun_summary(d, descriptions):
    base = d["baseline"]
    if d["verdict"] == "no_failure":
        return "The unmodified run passed, so there was no failure to change."
    if d["verdict"] == "unknown" or not base.get("stable", True) or base["status"] == "error":
        return "Inconclusive: the unmodified run was unstable or stopped with an error. The cause remains open."
    if d["failure_removed_by"]:
        removed = ", ".join(d["failure_removed_by"])
        kept = [i["intervention"] for i in d["interventions"] if i["intervention"] not in d["failure_removed_by"]]
        text = f"Observed: the failure went away under {removed}"
        if kept:
            text += f" and did not go away under {', '.join(kept)}"
        what = "; ".join(descriptions.get(x, x) for x in d["failure_removed_by"])
        return (text + f". Each intervention changes one thing ({what}). This shows the outcome depends on that "
                "state in this run. It does not rule out other contributing causes.")
    changed = [i["intervention"] for i in d["interventions"] if i["comparison"] not in ("unchanged",)]
    if changed:
        return (f"Observed: the outcome changed under {', '.join(changed)} but the failure did not go away. "
                "The cause remains open.")
    return "No single intervention changed the outcome. The cause remains open."


def _rerun_block(d, descriptions):
    base = d["baseline"]
    out = [f'<div class="card" data-diagnosis="{escape(d["case"])}"><h3>{escape(d["case"])}</h3>'
           f'<p>{escape(d["adapter"])} · unmodified run: <b>{escape(base["status"].upper())}</b> '
           f'{escape(", ".join(base["violations"]))} · proposed {escape(label(base["proposed"]))} · '
           f'{"stable" if base.get("stable") else "unstable"} over {base.get("repeats", "unknown")} repeats</p>',
           '<div class="scroll"><table><tr><th>Intervention</th><th>What it changes</th><th>Outcome</th><th>Effect</th></tr>']
    for i in d["interventions"]:
        outcome = "ERROR" if i["error"] else f'{i["status"].upper()} · {label(i["proposed"])}'
        out.append(f'<tr data-intervention="{escape(i["intervention"])}" data-comparison="{escape(i["comparison"])}">'
                   f'<td>{escape(i["intervention"])}</td><td>{escape(descriptions.get(i["intervention"], "unknown"))}</td>'
                   f'<td>{escape(outcome)}</td><td>{escape(i["comparison"].replace("_", " "))}</td></tr>')
    out.append(f'</table></div><p>{escape(_rerun_summary(d, descriptions))}</p>')
    m = d.get("minimized") or {}
    if m.get("reproduced"):
        out.append(f'<small>Updates needed to reproduce: {len(m["kept"])} kept, {len(m["removed"])} removed.</small>')
    out.append('</div>')
    return "".join(out)


def _benchmark_block(bench):
    rows, case_sets = [], []
    for label_text, results in bench["versions"]:
        states = [r["status"] for r in results]
        case_sets.append([r["case"] for r in results])
        adapter = results[0]["adapter"] if results else "unknown"
        rows.append(f'<tr data-bench="{escape(adapter)}"><td>{escape(label_text)}</td><td>{escape(adapter)}</td>'
                    f'<td>{states.count("pass")}/{len(states)}</td><td>{states.count("fail")}</td>'
                    f'<td>{states.count("error")}</td></tr>')
    if any(c != case_sets[0] for c in case_sets):
        raise ValueError("benchmark versions do not share cases")
    return ('<section><h2>5 · Sample-app performance on scripted scenarios</h2>'
            f'<p>{escape(bench["note"])}</p><div class="scroll"><table><tr><th>Version</th><th>Adapter</th>'
            '<th>Passed</th><th>Failed</th><th>Error</th></tr>' + "".join(rows) + '</table></div>'
            f'<small>Per-case results: <code>{escape(bench["path"])}</code>. This measures the sample fix on '
            'scripted cases, not any real agent.</small></section>')


def render_launch(runs, diagnoses, manifest, descriptions, fixture, benchmark=None):
    """Quickstart report. runs: [(label, v2 result), ...] on one fixture; diagnoses: rerun.diagnose
    outputs; manifest: what was executed, scripted and replayed; descriptions: intervention -> text;
    benchmark: optional {"note", "path", "versions": [(label, [v1 results])]} on shared cases."""
    if len(runs) < 2:
        raise ValueError("need at least two runs")
    _check_same_input(runs)
    first = runs[0][1]
    chunks = ['<!doctype html><html lang="en"><head><meta charset="utf-8">'
              '<meta name="viewport" content="width=device-width, initial-scale=1">'
              '<title>StateLens | Quickstart report</title><style>',
              BASE_CSS, LAUNCH_CSS,
              '</style></head><body><header><div class="m">STATELENS &nbsp; / &nbsp; QUICKSTART '
              '&nbsp; / &nbsp; SAMPLE APP</div><h1>Did the cart respect the budget change?</h1>'
              '<p>Two versions of a bundled sample shopping assistant ran on the same saved fixture. '
              'Clients are in-memory fakes, model answers come from a scripted recording and the cart '
              'call is only recorded. Nothing was ordered.</p></header>']
    chunks.append(f'<section><h2>1 · Before and after</h2><p class="big" data-budget>Budget '
                  f'{escape(_budget_line(first))}</p><p>Both versions ran on one fixture. Each card shows the '
                  'item the cart actually received and the evaluator verdict.</p><div class="grid">')
    for label_text, r in runs:
        status = r["status"]
        allowed = "unknown" if r["error"] else (", ".join(
            f'{s} {money(_price_of(r["timeline"][-1]["state"], s))}' for s in r["allowed"]) or "Stop")
        chunks.append(f'<div class="card" data-adapter="{escape(r["adapter"])}" data-status="{escape(status)}" '
                      f'data-proposed="{escape(str((r["timeline"][-1].get("decision") or {}).get("sku")) if r["timeline"] else "unknown")}">'
                      f'<div class="m">{escape(r["adapter"])}</div><h3>{escape(label_text)}</h3>'
                      f'<p class="big">{escape(_proposal_text(r))}</p>'
                      f'<p><b class="{escape(status)}">{escape(_verdict_text(r))}</b></p>'
                      f'<p><small>Eligible at checkout: {escape(allowed)}</small></p></div>')
    chunks.append('</div></section>')
    chunks.append(f'<section><h2>2 · What changed, step by step</h2>'
                  f'<p>Fixture <code>{escape(fixture)}</code> · case <code>{escape(first["case"])}</code></p>'
                  f'{_change_steps(first)}</section>')
    chunks.append('<section><h2>3 · Evidence: reads and versions</h2><p>'
                  '<span class="tag captured">CAPTURED</span> rows were logged by the fake clients, independent '
                  'of the application. <span class="tag claimed">CLAIMED</span> versions are what the '
                  'application reports about its own proposal. <span class="tag unknown">UNKNOWN</span> marks '
                  'evidence that was not captured. Shaded rows returned a value older than the source. '
                  'Expand a version to see its reads in order.</p>')
    chunks.extend(_evidence_block(label_text, r) for label_text, r in runs)
    chunks.append('</section>')
    chunks.append('<section><h2>4 · Controlled reruns</h2><p>Each rerun repeats the unmodified case, then '
                  'changes exactly one thing in the environment. An outcome that changes shows what the run '
                  'depends on. It does not prove a single cause.</p><div class="grid">')
    chunks.extend(_rerun_block(d, descriptions) for d in diagnoses)
    if not diagnoses:
        chunks.append('<p>unknown: no controlled reruns were provided.</p>')
    chunks.append('</div></section>')
    if benchmark:
        chunks.append(_benchmark_block(benchmark))
    replayed = manifest.get("replayed") or []
    rec = "; ".join(f'{x["recording"]} ({x.get("source", "unknown")}, sha256 {x.get("sha256", "unknown")[:12]}…)'
                    for x in replayed) or "none"
    chunks.append(f'<section><h2>{6 if benchmark else 5} · What ran</h2><table>'
                  f'<tr><th>Application</th><td>{escape(manifest.get("application", "unknown"))}</td></tr>'
                  f'<tr><th>Executed</th><td>{escape("; ".join(manifest.get("executed", [])) or "unknown")}</td></tr>'
                  f'<tr><th>Scripted</th><td>{escape("; ".join(manifest.get("scripted", [])) or "unknown")}</td></tr>'
                  f'<tr><th>Replayed</th><td>{escape(rec)}</td></tr>'
                  f'<tr><th>Model provider calls</th><td>{escape(str(manifest.get("model_provider_calls", "unknown")))}</td></tr>'
                  '</table><small>Rendered from the same data written to results.json, diagnosis.json and manifest.json. '
                  'No timestamps, so identical runs give identical files.</small></section>')
    return "\n".join(chunks) + "</body></html>\n"


def write_results(results, directory):
    """Write results.json with the same envelope as save()."""
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    data = {"version": max((r.get("version", 1) for r in results), default=1), "runs": results}
    (folder / "results.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf8")
