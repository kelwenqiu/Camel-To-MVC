# Camel → MVC Multi-Agent Workflow

Goal: while **changing only the code under test**, record API inputs and all downstream outputs before and after the change with Tape, compare them, and produce an auditable QA verdict. Scope: downstream dependencies are limited to **HTTP** and **MQ** (DB events are recorded by Tape as a side effect, but this workflow does not rely on a DB stub).

## Roles and artifacts

| Agent | Type | Responsibility | Write scope |
| --- | --- | --- | --- |
| `camel-mvc-orchestrator` | primary | Orchestrates the 6 steps, enforces gates, sends work back on failure | None (reads artifacts, dispatches subagents) |
| `camel-mvc-test` | subagent | Generates the test suite; records before / after with Tape and verifies | `parity-tests/**`, `recordings/**` (via scripts) |
| `camel-mvc-stub` | subagent | Generates HTTP / MQ stubs, compose file, send scripts, reset script | `parity-tests/**` |
| `camel-to-spring-mvc` | subagent | Performs the Camel → Spring MVC conversion using the Camel-To-MVC skill (333-entry mapping table + inventory/scaffold/report scripts) | Business source code, `.camel-migration/**`, `docs/camel-migration-plan.md`, `docs/migration-report.html`, `parity-tests/migration/**` |
| `camel-mvc-qa` | subagent | Compares before/after recordings, reviews each difference, writes the QA report | `parity-tests/qa/**` |

## Artifact layout (in the target project root)

```
parity-tests/
├── api-inventory.json          Scanned HTTP entry points, MQ consumers, and downstream dependencies
├── cases/
│   ├── all.json                Single case set (before and after must use the same file)
│   └── review-notes.md         Coverage matrix and reasons for uncovered items (test agent)
├── stubs/
│   ├── README.md               Startup instructions, application config mapping, mapping inventory
│   ├── docker-compose.yml      WireMock + local brokers
│   ├── reset.sh                Resets all downstream state before each recording
│   ├── http/mappings/*.json    WireMock mappings
│   └── mq/consumers.json + send-*.sh
├── compare.json                Normalization config for before/after comparison (minimal)
├── migration/camel-to-mvc.md   Camel route → MVC mapping table, change list, intentional changes, gaps
└── qa/
    ├── compare-report.md/.json Machine diff from compare_runs.py
    └── qa-report.md            Final QA review report from the QA agent
.camel-migration/               Pre-conversion inventory snapshot, mapping.json, scaffold/, review.json
docs/
├── camel-migration-plan.md     Migration plan (five tables; confirmed at stage 2)
└── migration-report.html       Three-column review report (produced by camel_diff_report.py)
recordings/
├── before/                     Tape baseline recording
├── after/                      Post-migration recording
├── before.results.json / after.results.json
└── before.app.log / after.app.log
```

## The six steps and their gates

```
[1] test agent   Scan code → generate full-coverage test suite all.json
      Gate: every HTTP entry point has happy/validation/not-found (if applicable)/unauthorized (if applicable);
            every MQ consumer has a trigger case (disabled removed, command executable);
            no leftover _draft, seed values actually exist
[2] stub agent   Generate HTTP+MQ stubs, reset.sh, and startup docs from code/inventory/cases
      Gate: every HTTP downstream has a fixed-response mapping; MQ send scripts run;
            compose starts successfully and curl verifies every mapping; reset.sh is idempotent
[3] test agent   Reset environment → launch with Tape → run all.json → stop gracefully → verify_run
      Output: recordings/before
      Gate: manifest.status=finished; verification passed; counts cover expected categories;
            capability preflight shows no "expected non-zero but is 0" gap
[4] camel-to-spring-mvc  Camel → Spring MVC conversion (Camel-To-MVC skill)
      Stages 0-2: baseline tag, camel_inventory --strict (unmapped=0), read recordings/before contract,
                  produce docs/camel-migration-plan.md + .camel-migration/mapping.json and wait for confirmation
      Stages 3-4: camel_scaffold generates L1/L2 skeletons + fill in L3; migrate route by route
                  (keep // [camel] and @RouteRef; downstream HTTP via RestTemplate/RestClient;
                  MQ production via Tape-covered clients; keep stub config keys)
      Stages 5-6: camel_diff_report --fail-under 0.9 --strict-unmapped (exit 0); compile/unit tests;
                  post-conversion inventory contains only retained items; write parity-tests/migration/camel-to-mvc.md
      Gate: plan confirmed; three-column report exits 0; compile/unit tests pass; API contract (method/path/query/status/
            header/body schema/error codes) and MQ/downstream call semantics unchanged or intentional changes documented;
            cases/stubs/recordings unmodified
[5] test agent   Record again with exactly the same cases/stubs/reset → recordings/after
      Gate: same as [3], plus cases file diff is empty and stub mappings unchanged
[6] qa agent     Run compare_runs.py → review each difference → write qa-report.md
      Gate: verdict is PASS (or every difference is attributed with evidence to an approved intentional change and no coverage gaps);
            on FAIL, list blocking items and go back to [4] to fix (at most 2 rounds)
```

## Gate failure routing

| Step | Failure symptom | Return to |
| --- | --- | --- |
| 1 | Cases still `disabled`, missing entry points, `_draft` not cleared | 1 |
| 2 | HTTP downstream not matched (stub 404), MQ send fails, state still inconsistent after reset | 2 |
| 3 | `http-server` count < case count, or `http-client`/`message` is 0 although the code really calls them | 2 (stub URLs not injected) or add instrumentation (see `tape-coverage.md`); never proceed directly to 4 |
| 4 | Compilation fails, test inputs changed, contract changed without documentation | 4 |
| 5 | cases/stub modified, verify fails | 5 (restore the files and rerun with the same set) |
| 6 | Regression differences or unattributable differences | 4 → 5 → 6 |

## Determinism rules (apply throughout)

1. Before and after may differ only in **business code**: cases, stubs, reset flow, ports, and launch profile must be identical.
2. Stub responses are fixed (no randomness, no current time, no auto-increment IDs); ignore dynamic fields minimally in `compare.json` with a written justification.
3. Run `stubs/reset.sh` before every recording; database seed is fixed (in-memory H2 resets naturally, real databases need a reset script).
4. `parity-tests/cases` is not a tunable knob: if tests fail after the migration, do not change cases or assertions — fix the code or declare an intentional difference per the workflow.
5. Use `/actuator/health` for health checks and exclude it via `excludePaths`; never use a business endpoint as the health check (it generates random traceId noise).
