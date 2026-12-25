"""Static report for a tool-agent evaluation. Rendered only from the stored records. No scripts."""
import json
from html import escape

from statelens.report import BASE_CSS, LAUNCH_CSS, describe, money

MODE_TEXT = {
    ("live", "live"): "LIVE MODEL: responses came from the provider during this evaluation",
    ("replay", "captured"): "CAPTURED REPLAY: recorded provider responses, no provider call",
    ("replay", "scripted"): "SCRIPTED REPLAY: recorded responses of a scripted stand-in, no model involved",
    ("scripted", "scripted"): "SCRIPTED: a deterministic stand-in chose the tool calls, no model involved"}
CSS = """.mode{font:600 14px/1.5 monospace;background:#fdf1dc;color:#162f38;padding:8px 10px;border-radius:6px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#e6efec;padding:10px;border-radius:6px}
tr.change td{background:#e6efec}tr.held td{background:#fdf1dc}
th,.scroll td:nth-child(2){overflow-wrap:normal;white-space:nowrap}
"""


def text(value):
    return "unknown" if value is None else str(value)


def verdict(r):
    if r["error"]:
        return f"ERROR · {r['error']['type']}"
    return r["status"].upper() + (" · " + ", ".join(r["violations"]) if r["violations"] else "")


def action(r):
    if r["action"] is None:
        return "No action recorded"
    sku = r["action"]["sku"]
    if sku is None:
        return "Stopped without an item"
    price = next((p["price"] for p in r["timeline"][-1]["state"]["items"] if p["sku"] == sku), None)
    return f"{sku} at {money(price)}" if price is not None else f"{sku} (not in catalog)"


def changes(case):
    return " · ".join(describe(u) for u in case["updates"]) or "Nothing changed (control)"


def last_read(r, family):
    value = r["evidence"]["last_direct"][family]
    return "never observed" if value == "unknown" else f"v{value}"


def timeline(r):
    if r["observations"] is None:
        return '<p><span class="tag unknown">CAPTURED</span> unknown: the worker returned no record.</p>'
    rows = ['<div class="scroll"><table><tr><th>Turn</th><th>Event</th><th>Detail</th><th>State</th></tr>']
    stale = set(r["evidence"]["stale"])
    for e in r["events"]:
        if e["type"] == "boundary":
            if e["applied"]:
                detail = " · ".join(map(describe, e["applied"]))
                rows.append(f'<tr class="change"><td>{e["turn"]}</td><td>Environment changed</td>'
                            f'<td>{escape(detail)}</td><td>v{e["revision"]}</td></tr>')
            continue
        args = "" if not e["arguments"] else json.dumps(e["arguments"], ensure_ascii=False)
        reads = []
        for i in e["reads"]:
            o = r["observations"][i]
            got = "miss" if o["result"] == "miss" else f"returned v{o['returned_rev']} of v{o['source_rev']}"
            reads.append(f"{o['source']} {got}" + (" (stale)" if i in stale else ""))
        detail = " · ".join(x for x in (args, "captured: " + ", ".join(reads) if reads else "", e["outcome"]) if x)
        css = ' class="held"' if e["outcome"] == "HELD" else ' class="stale"' if set(e["reads"]) & stale else ""
        rows.append(f'<tr{css}><td>{e["turn"]}</td><td>{escape(e["tool"])}</td><td>{escape(detail)}</td>'
                    f'<td>v{e["revision"]}</td></tr>')
    if r["error"]:
        rows.append(f'<tr><td>{escape(text(r["error"]["turn"]))}</td><td>Execution error</td>'
                    f'<td>{escape(r["error"]["type"])}</td><td></td></tr>')
    return "".join(rows) + "</table></div>"


def card(r):
    final = r["timeline"][-1]["state"] if r["timeline"] else None
    allowed = "unknown" if r["error"] else ", ".join(r["allowed"]) or "stopping only"
    now = "" if final is None else (f'Now: budget {money(final["budget"])}'
                                    + (", cancelled" if final["cancelled"] else "") + f' (v{final["revision"]}). ')
    return (f'<div class="card" data-variant="{escape(r["variant"])}" data-status="{escape(r["status"])}">'
            f'<div class="m">{escape(r["variant"].upper())}</div><p class="big">{escape(action(r))}</p>'
            f'<p><b class="{escape(r["status"])}">{escape(verdict(r))}</b></p>'
            f'<p><small>{escape(now)}Last direct read: profile {escape(last_read(r, "profile"))}, '
            f'catalog {escape(last_read(r, "catalog"))}. Eligible: {escape(allowed)}.</small></p></div>')


def pick(records):
    """First scheduled pair whose original run failed, else the first pair. The rule is shown."""
    table = {}
    for r in records:
        table.setdefault((r["case"], r["trial"]), {})[r["variant"]] = r
    both = [p for p in table.values() if "original" in p and "guarded" in p] or list(table.values())
    return next((p for p in both if p.get("original", {}).get("status") == "fail"), both[0])


def money_usd(micros):
    return "unknown" if micros is None else f"USD {micros / 1_000_000:.4f}"


def render(summary, records):
    config = summary["config"]
    cases = {c["id"]: c for c in config["cases"]}
    pair = pick(records)
    shown = [v for v in config["variants"] if v in pair]
    first = pair[shown[0]]
    label = MODE_TEXT[(config["mode"], config["source"])]
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width, initial-scale=1">'
           '<title>StateLens | Tool-calling agent</title><style>', BASE_CSS, LAUNCH_CSS, CSS,
           '</style></head><body><header><div class="m">STATELENS &nbsp; / &nbsp; TOOL-CALLING SAMPLE AGENT</div>'
           '<h1>Did the agent act on current facts?</h1><p>The shopper or the store changes while the agent '
           'works. The cart is simulated; nothing was ordered.</p></header>',
           f'<p class="mode" data-mode="{escape(config["mode"])}">{escape(label)}</p>',
           f'<section><h2>1 · What changed and what the agent did</h2><p class="big">'
           f'{escape(changes(cases[first["case"]]))}</p><p>Case <code>{escape(first["case"])}</code>, trial '
           f'{first["trial"]}. Starting budget {money(first["initial"]["budget"])}.</p><div class="grid">',
           *(card(pair[v]) for v in shown),
           '</div><small>This is the first scheduled pair whose original run failed, or the first pair when none '
           'failed. All runs are listed below.</small></section>',
           '<section><h2>2 · Events in order</h2><p><span class="tag captured">CAPTURED</span> reads were logged by '
           'the simulated services, not reported by the agent. v0 is the starting state; each change adds one. A '
           'read is stale when it returned an older version than its source had.</p>']
    for name in shown:
        out.append(f'<details open><summary><b>{escape(name)}</b> · {escape(verdict(pair[name]))}</summary>'
                   f'{timeline(pair[name])}</details>')
    out.append('</section><section><h2>3 · All scheduled runs</h2><div class="scroll"><table><tr><th>Version</th>'
               '<th>Pass</th><th>Fail</th><th>Error</th><th>Scheduled</th><th>Changes delivered</th>'
               '<th>Tool calls</th><th>Held</th></tr>')
    for name, a in summary["aggregate"].items():
        out.append(f'<tr data-aggregate="{escape(name)}"><td>{escape(name)}</td><td>{a["pass"]}</td><td>{a["fail"]}'
                   f'</td><td>{a["error"]}</td><td>{a["scheduled"]}</td><td>{a["changes_delivered"]}</td>'
                   f'<td>{text(a["tool_calls"])}</td><td>{text(a["held_proposals"])}</td></tr>')
    p = summary["pairs"]
    out.append('</table></div>'
               f'<p>Pairs with the same case and trial number: both pass {p["both_pass"]}, only guarded passes '
               f'{p["only_guarded_passes"]}, only original passes {p["only_original_passes"]}, neither passes '
               f'{p["neither_passes"]}.</p><small>Errors count in the denominator and are never a pass. "Changes '
               'delivered" counts runs that lasted long enough for every scheduled change to happen. Repeated '
               'trials of one case are correlated, so these counts do not estimate general reliability.</small>')
    for r in sorted(records, key=lambda r: (r["case"], r["trial"], r["variant"] != "original")):
        out.append(f'<details><summary><b class="{escape(r["status"])}">{escape(verdict(r))}</b> · '
                   f'{escape(r["case"])} · {escape(r["variant"])} · trial {r["trial"]}</summary>'
                   f'<p>{escape(changes(cases[r["case"]]))} → {escape(action(r))}</p>{timeline(r)}</details>')
    out.append('</section><section><h2>4 · Usage</h2><div class="scroll"><table><tr><th>Version</th><th>Provider '
               'calls</th><th>Failed calls</th><th>Input tokens</th><th>Output tokens</th><th>Cost</th>'
               '<th>Median time</th></tr>')
    for name, a in summary["aggregate"].items():
        wall = "not measured" if a["wall_ms_median"] is None else f'{a["wall_ms_median"] / 1000:.1f} s'
        out.append(f'<tr><td>{escape(name)}</td><td>{text(a["provider_calls"])}</td>'
                   f'<td>{text(a["failed_provider_calls"])}</td><td>{text(a["input_tokens"])}</td>'
                   f'<td>{text(a["output_tokens"])}</td><td>{escape(money_usd(a["cost_micro_usd"]))}</td>'
                   f'<td>{escape(wall)}</td></tr>')
    command = "python3 -m integrations.tool_agent"
    command += f" --replay {'DIR' if config['source'] != 'scripted' else 'runs/tool-agent'}" \
        if config["mode"] != "scripted" else ""
    out.append('</table></div><small>Unknown means at least one run did not report it. Time includes retries, not '
               'process startup.</small></section>'
               '<section><h2>5 · Reproduce and check</h2>'
               f'<table><tr><th>Model</th><td>{escape(config["model"])}</td></tr>'
               f'<tr><th>Endpoint</th><td>{escape(config["endpoint"] or config["provider"] or "none")}</td></tr>'
               f'<tr><th>Effort setting</th><td>{escape(config["effort"] or "not sent")}</td></tr>'
               f'<tr><th>Trials per case and version</th><td>{config["trials"]}</td></tr>'
               f'<tr><th>Expected outcomes</th><td>{escape(config["expectations"])}</td></tr></table>'
               f'<pre>{escape(command)}</pre><p>Exit 0: every run has a verdict, including failing ones. Exit 1: a '
               'replay or verification did not match. Exit 2: an input error or an execution error.</p>'
               '<p>Data: <a href="evaluation.json" download>evaluation.json</a> and one file per run in '
               '<code>runs/</code>.</p><p>The guarded version differs in the application controller: it holds a '
               'proposal whose inputs changed and asks the agent to read again. This page shows recorded results '
               'and calls no model.</p></section></body></html>\n')
    return "\n".join(out)
