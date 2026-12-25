# Operations, data handling and later deployment

## Local pilot

Run from the extracted root. Python 3.11+ is the target. The default path is standard-library only. A case is data. An adapter is trusted code with your full process permissions. Frozen Python objects reduce accidental mutation and do not sandbox adapters.

1. Use synthetic, anonymous IDs for users, products, stores and proposals. No personal data, raw prompts, private catalog dumps, account tokens or employer logs. Keep all real purchase, payment, email and queue clients disconnected. A local adapter can still initiate network calls. Disable outbound connectivity in the test environment and use fake credentials for fake clients only.
2. Create a new output directory per run. Both report formats contain raw fixture prices and SKUs. Adapter exception types are recorded. Input errors may include paths or invalid values. Treat local logs and reports as private. Ignore `runs/` and `private/` in version control. Review any artifact before sharing.
3. For external code use a disposable isolated environment with resource limits, no host credentials and a process deadline. `check` with `--adapter`, `--env-adapter` or `--tool-agent` enforces a wall-clock deadline and process cleanup. It supplies no sandbox, CPU or memory limit, or blocking of external effects.
4. Keep synthetic fixtures in the repo. Agree on a deletion date before accepting pilot artifacts and delete source, reports, caches and CI copies together. The pilot scorecard should contain no names or identifying traces.

## Live model runs

Live runs send the synthetic case, the prompt and tool results to the provider. The key is read from the environment variable you name, sent only to the base URL you give, and never written by this project. Redirects are not followed. Plain HTTP is accepted only for a server on the same machine. Recordings contain full requests and responses; review them before sharing. Live output goes under `runs/`, which Git ignores, and is never overwritten.

## CI and packaging

The included workflow is a GitHub Actions template. It targets Python 3.11 and 3.12 and runs unit tests, sample checks and a JSON comparison. Before external use, review dependency references, keep actions pinned to reviewed commits (they are now), enable least privilege and avoid running untrusted adapters with secrets. No cloud deployment is part of the workflow.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip wheel --no-deps . --wheel-dir dist
python -m pip install --no-deps dist/*.whl
statelens check examples/*.json --policy fresh
```

Use a clean dist folder. Wheel building may need access to setuptools and build tools. A checkout run avoids that dependency. `python3 scripts/check_package.py` builds both archives, installs each in a clean environment and uses it outside the checkout. The wheel installs top-level packages named `examples`, `integrations` and `sample_agent`, so install it in its own environment. Choose a project name, check the package registry, select a license and review dependencies before release. StateLens and statelens-pilot are working names. No package has been published.

**Rollback.** Retain the previous wheel, schema version and clean synthetic case directory. Restore the prior version in a fresh environment and compare outputs on that version's fixtures. Never silently reinterpret historical results. Treat changes to policy meaning as versioned changes.

## Optional hosted design after validation

Host only reviewed, redacted run results. Start with a read-only static portfolio demo built from synthetic reports. If pilots need collaboration, add a FastAPI result service, PostgreSQL metadata and an authenticated comparison view. Keep test execution in customer-controlled CI.

| Proposed API | Request | Response and failure behavior |
|---|---|---|
| POST /v1/projects/{project}/runs | Result envelope, code revision, fixture revision, idempotency key | 201 and run ID, identical retry 200, changed retry 409, invalid input 422 |
| GET /v1/projects/{project}/runs/{id} | Authenticated project context | 200 with sanitized run, 404 when inaccessible |
| GET /v1/projects/{project}/runs | Cursor, branch, case filter | Paged summaries ordered by creation time and run ID |
| DELETE /v1/projects/{project}/runs/{id} | Owner permission | 202 with deletion receipt. Block reads immediately and verify cleanup |

Proposed storage uses project membership keyed by tenant, project and user. Runs use tenant, project and run ID with a unique scoped idempotency key. Cases use run ID, adapter and case ID within that tenant and project. Evidence records use case identifier and logical sequence. Scope every relation and query by tenant. Authorize the project before storing any artifact. Bound accepted batch sizes and reject raw uploaded HTML. Render only escaped, validated typed fields.

Test cross-tenant denial on reads, writes, retries, deletion and exports. Monitor error count, processing latency, payload bytes, retained storage and deletion backlog without raw content. Set a retention policy, test restoration using synthetic data and confirm deleted runs do not become readable after restore. Require an access review before any hosted pilot.

## Cost controls

Local synthetic tests have no API fees. For optional live evaluations, calculate an upper bound before starting. Multiply cases by trials by calls per trial by the maximum token and tool cost per call. Include retries, compute and storage. Enforce a hard budget and stop when exhausted. No paid stack is needed to prove the developer workflow.
