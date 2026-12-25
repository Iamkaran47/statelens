# Architecture and implementation decisions

## Current local execution

```mermaid
flowchart TD
    A["JSON case or fixture"] --> B["Validate"]
    B --> C["Apply scheduled changes"]
    C --> D["Immutable state"]
    D --> E["Agent callback"]
    E --> F["Record proposal"]
    F --> G{"Cart stage?"}
    G -->|No| C
    G -->|Yes| H["Check final decision"]
    D --> H
    H --> I["JSON and HTML"]
    E -->|Exception| J["Integration error"]
    J --> I
```

The loop advances exactly three times in search, plan, cart order. Updates happen before the named callback. Each update produces a new state object and increments a global revision. Earlier snapshots remain available. At cart, the runner compares the returned proposal with the current state. Search and planning proposals are explanatory.

| Module | Owns | Change when |
|---|---|---|
| `statelens/cases.py` | Parsing, immutability, event ordering and generated fixtures | Adding a field or timing boundary |
| `statelens/runner.py` | Agent protocol, reference policies, business rules and error separation | Changing the evaluation contract |
| `statelens/report.py` | Presentation and export, including the quickstart report (`render_launch`) | Changing the timeline or reviewer workflow |
| `statelens/cli.py` | Arguments, policy selection, output folders and exit status | Adding a command |
| `statelens/evidence.py` | Read records, validation and the v2 evidence summary | Changing observation semantics |
| `statelens/rerun.py` | Controlled reruns, update minimization, diagnosis output | Changing diagnosis semantics |
| `statelens/replay.py` | Recording format, normalized request matching, recorder | Changing replay semantics |
| `statelens/export.py` | Proposed regression test as a diff, input validation | Changing the exported template |
| `statelens/env.py` | Fake services and cart owned by StateLens, the read log, runs of adapters that receive no facts | Changing what an application can read, or the one-cart-call rule |
| `statelens/tools.py` | The five tools given to an agent that runs its own loop, and when changes apply | Changing a tool, its answers or the timing |
| `statelens/isolation.py`, `statelens/_worker.py` | One worker process per run, deadline, cleanup, recomputing worker results | Changing process handling |
| `examples/adapter.py` | Independent example callable | Prototyping a new application integration |
| `sample_agent/` | Sample shop assistant (shipped and corrected) and reviewed incidents | Changing the sample application |
| `integrations/shop_agent.py` | Test doubles, cart recorder, timeouts, the adapter for the sample and the `--demo` quickstart | Changing the integration boundary |
| `sample_agent/tool_agent.py` | Tool-calling sample: tools, argument checks, model loop, original and guarded controllers | Changing the tool-calling application |
| `integrations/tool_agent.py` | Its boundaries, limits, cost ledger, recording, replay and evaluation files | Changing the tool-agent evaluation |
| `integrations/tool_report.py` | Static report for that evaluation | Changing its presentation |
| `integrations/providers/` | Optional live model client | Changing the provider call |
| `scripts/` | Package and offline checks | Changing release checks |
| `tests/` | Rule, integration and fixture regression tests | Every behavioral change |

### Why one process

The first bottleneck is getting a reliable reproduction. Keeping snapshots local removes network timing and the need for queues, databases and accounts. Each run walks all items and updates at each of three boundaries. A report retains the three snapshots plus initial state. The parser currently bounds individual files, item count and update count. For large runs, stream one result per line and retain only necessary evidence.

**Isolated runs.** `run_isolated` starts one process per case. The parent waits with a deadline, terminates the process group, then reads a size-limited result file that the worker renamed into place. It replays the reported decisions and reads through its own copy of the rules and accepts the result only if every field matches.

```mermaid
flowchart LR
    P["Parent: case and deadline"] --> W["Worker: application, fakes, rules"]
    W -->|"result file"| R["Parent: recompute and compare"]
    P -->|"deadline"| K["Terminate process group"]
    K --> E["Error, evidence unknown"]
    R -->|"differs"| E
    R -->|"same"| V["Pass or fail"]
```

### Pilot integration boundary

```mermaid
sequenceDiagram
    participant R as Runner
    participant S as Fake sources
    participant A as Agent
    participant C as Fake cart
    R->>S: Load catalog and budget v0
    A->>S: Read options and constraints
    S-->>A: A and B fit
    R->>S: Lower budget to v1
    opt Agent chooses to check
        A->>S: Read budget
        S-->>A: Only B fits
    end
    A->>C: Propose variant
    C-->>R: Observed arguments
    R->>R: Compare with source v1
```

The checker must be independent of the application's cached copy. The fake source advances even if the agent ignores it. The recorder captures an attempted action before dispatch. A real purchasing flow must perform its own server-side check at commit time. The harness does not guarantee behavior after the observation boundary.

### A richer evidence model, not built

Results v2, which is implemented, records each read with its source revision and returned revision ([contracts](contracts.md#results-v2-observed-reads)). The design below goes further and has not been built. It will stay a design until a real application shows a failure that the current read log cannot explain.

Keep facts in an append-only case log. Add stable case, event and observation IDs. Each source revision belongs to a field scope such as `shop/market/variant/price`. Record both effective time and logical arrival order. An event affects an action only if it has arrived and is effective by that action's boundary. Distinct equal-time conflicts require explicit resolution or an unknown verdict. Ambiguous precedence cannot be settled by an LLM guess.

For each read collect step ID, read ID, source, scoped field, expected revision, returned revision, normalized value, logical arrival sequence, upstream read IDs and test clock. For each proposal collect action ID, sanitized arguments and referenced read IDs. Preserve a separate run identity, code version, fixture version, decision policy, provider mode and model settings.

| Evidence | Candidate explanation | Required check |
|---|---|---|
| Catalog v2, index returns v1 | Synchronization delay | Substitute a current result at the retrieval boundary |
| Index returns v2, cache serves v1 | Reused cache entry | Bypass just that key |
| App read v2, proposal still follows v1 | Stale plan or ignored update | Recompute the plan with the same retrieved evidence |
| Any necessary link missing | Unknown | Ask for the missing read or action hook |

Run a control and one intervention with equivalent inputs. Report a changed outcome under that intervention. If model behavior varies independently or evidence is missing, retain uncertainty. Successful reruns do not prove a unique root cause.

### Future scaling

Process separate runs concurrently only after test doubles, clocks and namespaces are isolated. Store immutable results keyed by project, run and case. Use bounded workers and per-run deadlines for model calls. Persist a completed result once. A timeout never becomes a silent retry with a better score. Keep untrusted code off the hosted path. See [operations](operations.md).
