---
name: camel-mvc-parity
description: Record behavioral baselines for deterministic functional testing of a Camel to Spring MVC migration. Scans the existing code for every HTTP API and MQ entry point, generates a full-coverage test suite and runs it, launches the application with the Tape Java agent, and records per-request inputs and downstream outputs (HTTP calls, MQ messages, SQL, files) as formatted JSON for before/after comparison. Use when capturing a behavior baseline before a Camel to MVC migration, generating API regression cases, recording request/response I/O, or verifying behavioral parity across a migration.
---

# Deterministic Record-Based Testing for Camel → MVC Migrations

This skill captures "the behavior before the change" in full: **scan the code → generate full-coverage API tests → launch with the Tape agent → run the tests → verify the artifacts**. After the migration, record once more with the same test suite; the two sets of `requests/*.json` are the comparable baseline.

Scope: downstream dependencies are limited to **HTTP** and **MQ**. Tape still records DB events along the way, but this workflow does not rely on a DB stub.

> This repository also ships an OpenCode multi-agent orchestration (`.opencode/agents/`): `camel-mvc-orchestrator` (primary) drives the six-step workflow **generate cases → generate stubs → record before → Camel→MVC conversion → record after → QA comparison** and dispatches the four subagents `camel-mvc-test` / `camel-mvc-stub` / `camel-to-spring-mvc` / `camel-mvc-qa`. Gate definitions and artifact layout are in `references/workflow.md`. The scripts in this skill are the execution layer for that workflow.

## Confirm before starting (ask the user if anything is missing — never guess)

1. **Project root**: the directory containing the application under test
2. **Tape agent jar**: defaults to `tape/tape-agent/target/tape-agent.jar` (the `tape/` module of this repository); if it is missing, run `mvn -q -DskipTests package` in `tape/` first
3. **Launch method**: executable jar path, main port, health-check URL (e.g. `/actuator/health` or any GET returning 200)
4. **Downstream dependencies**: HTTP downstream addresses and how to start their stubs; MQ broker address and how to purge it (see Step 3)
5. **Run name**: `before` before the migration, `after` after it; output directory defaults to `./recordings/<run>`

## Step 1: Scan the code and produce the API inventory

```bash
python3 scripts/scan_routes.py --root <project-root> --out <project-root>/parity-tests/api-inventory.json
```

The script recognizes Spring MVC annotations, Camel Java DSL (`rest().get()`, `from("jetty:...")`, `from("jms:...")`), and Camel XML (`<rest>`, `<get>`, `<from>`), and collects the HTTP/MQ downstream targets found in `<to>`/`.to()`.

**The script is only a starting point — manual completion is mandatory.** Check against `references/camel-inventory.md`:
- Every HTTP entry point has a `METHOD + path` (keep `{id}` placeholders in path variables)
- Every MQ consumer is listed (`jms:queue:orders`, `activemq:...`, `kafka:topic`, etc.)
- Add what regexes cannot see: `restConfiguration().contextPath()`, `server.servlet.context-path`, `{{placeholder}}` values from configuration files, custom Servlets, CXF-RS, Spring WS, and authentication schemes (Basic/Bearer/tenant headers)
- Confirm the inventory's completeness with the user — a missed entry point means an untested API

Artifact: `parity-tests/api-inventory.json` (structure in the template).

## Step 2: Generate the test suite from the code

Two sub-steps: first **auto-generate the case skeleton** from source, then review and complete it by hand. Do not skip the generator and write cases manually — it guarantees every entry point gets at least happy/validation/not-found skeletons, so no endpoint is missed.

### 2.1 Auto-generate the skeleton

```bash
python3 scripts/generate_cases.py \
  --inventory <project-root>/parity-tests/api-inventory.json \
  --root <project-root> \
  --out <project-root>/parity-tests/cases/all.json
```

The generator reads the source locations referenced by `api-inventory.json` and additionally parses:

| Parsed from | Generated cases |
| --- | --- |
| Every HTTP entry point | `<slug>-happy` (method + path parameters substituted with seed values; `expectStatus` inferred from `@ResponseStatus` / `ResponseEntity.status(...)`, defaulting to 200) |
| `@RequestBody` DTOs (record/class fields) | the happy case's `body` is populated with sample values by field name/type (e.g. `sku` → a SKU from the seed, `qty` → 2); also generates `<slug>-validation` (empty body, expecting 400) |
| Paths containing `{var}` | `<slug>-not-found` (substitute `999999` / `NO-SUCH-*`, expecting 404) |
| Authorization annotations (`@PreAuthorize`/`@Secured`/`@RolesAllowed`, etc.) | `<slug>-unauthorized` (expecting 401/403) |
| Every MQ consumer (Camel `jms:`/`kafka:`/`amqp:`, etc.) | 2 `kind: "trigger"` drafts (happy + malformed), `disabled: true` by default, `command` set to a placeholder |

After running, the script prints the case list and `DRAFT` markers. Cases marked `_draft: true` have inferred values (path variables not found in the seed, non-DTO `@RequestBody String`, etc.) and must be confirmed manually.

### 2.2 Manual review and completion (required)

Check `parity-tests/cases/all.json` item by item against `references/test-design.md`:

- **Replace every `_draft` case** with real seed values (existing primary keys, enums, amounts), then remove the `_draft` flag
- **Add business branches**: state conflicts (409/422), boundary values (qty=0, overlong input, empty lists), Content-Type variants, order-dependent flows (query after create)
- **MQ trigger cases**: replace `command` with the real send command (scripts live under `parity-tests/`), leave enough `settleMs` for consumption (1000–3000 ms), add malformed-message cases, then **remove `disabled`**
- Delete scenarios that do not apply (e.g. an endpoint without validation does not need a validation case); make sure `id`s are meaningful (`id` is automatically used as `X-Tape-Trace-Id` and becomes the `traceId` in the request file — never rename it after recording starts)
- Confirm case order: write operations (create/delete) first, queries after, so repeated runs see predictable state; use `setup` for precondition data when needed
- Confirm no `disabled: true` remains (the runner skips those cases, leaving coverage gaps)

See `references/test-design.md` for the case format and field reference, and `assets/http-cases.example.json` for an example.

## Step 3: Pin the downstream dependencies (HTTP / MQ)

Both recordings (before/after) must see identical downstream behavior; otherwise differences are not caused by the code:

- **HTTP downstream**: start a local stub (WireMock / an existing test double in the project / a fixed-response service like `ExternalPricingServer`). Pin the port, mappings, and response bodies; record the stub version used. If the app currently calls a real third party, capture a stub first and then run.
- **MQ**: a local broker or an embedded broker in the project; purge queues/topics before each recording (or use a unique vhost / rebuild the container) so leftover messages from a previous run are not consumed.
- **Application configuration**: point downstream addresses at localhost via environment variables or a profile — do not change business code; record the configuration used in `parity-tests/README.md` or the run parameters.

## Step 4: Launch with the Tape agent and run the tests

```bash
TAPE_VERIFY_REQUIRE=http-server scripts/run_with_tape.sh \
  --agent <path>/tape-agent.jar \
  --app-jar <path>/app.jar \
  --run-dir ./recordings --run before \
  --port 8080 --health http://127.0.0.1:8080/actuator/health \
  --cases parity-tests/cases/all.json \
  --force \
  -- --spring.profiles.active=local
```

What the script does: delete any existing run with the same name → assemble `-Dtape.dir/run` and `-javaagent` and launch → wait until ready → execute the cases one by one (each carrying `X-Tape-Trace-Id`) → graceful shutdown via SIGTERM (writes `manifest.finished`) → run `verify_run.py`.

- To assert that outbound/MQ instrumentation is active, add environment variables: `TAPE_VERIFY_REQUIRE=http-server,http-client,message` (fails immediately if any of those event types has a count of 0)
- If the app is launched via `mvn spring-boot:run` or a WAR rather than `java -jar`, assemble the command manually: put `-Dtape.dir` and `-Dtape.run` **before** `-javaagent`, then follow the same sequence (start the app, run `python3 scripts/run_cases.py ...`, stop with `kill -TERM`)
- Agent options can be passed via `--config parity-tests/tape.properties`. **The health-check path is recorded like any other request** (with a random traceId) unless excluded, so always exclude it with `excludePaths=^/actuator(/.*)?$`, and never point the health check at a business endpoint. `verify_run.py` emits a warning when request files exist that do not belong to any case; investigate and eliminate that noise before delivery.

Artifacts (`recordings/before/`):

```
manifest.json            status, configuration, per-category counts, requestFiles, backgroundEvents
requests/*.json          one formatted JSON per HTTP request: request / response / events[]
background.json          events without an inbound trace (startup init, MQ consumer threads, etc.)
blobs/<sha256>.bin       raw bodies larger than maxInlineBytes
```

## Step 5: Verify completeness + capability preflight (critical)

`run_with_tape.sh` runs `verify_run.py` automatically; you must see `verification passed`. It checks the manifest status, that every HTTP case has a matching request file, that results contain no failures, and that required categories have counts > 0.

Then run the **capability preflight** by inspecting `manifest.json` and `requests/*.json`:

| Symptom | Meaning | Action |
| --- | --- | --- |
| `counts.http-server` < number of HTTP cases | Some requests were not recorded | The entry point does not go through Spring MVC `DispatcherServlet` (Camel servlet/jetty/netty/platform-http); add instrumentation per `references/tape-coverage.md` |
| `counts.http-client` is 0 although the code calls downstream services | Camel HTTP components (Apache HttpClient) are not covered by existing instrumentation | Add `camel-http` / Apache HttpClient instrumentation, or switch to a client that routes through `ClientHttpRequest` |
| `counts.message` is 0 although cases trigger MQ | Camel JMS / ActiveMQ is not covered by built-in message instrumentation | Add Camel JMS producer instrumentation, or call `TapeRuntime.recordMessage` from the Camel route |
| `background.json` is large | Startup SQL, scheduled jobs, MQ consumer events | Normal; MQ-triggered consumption chains have no inbound trace and can only land in background.json — explain this in the report |
| manifest `status` is still `running` | The process was killed or the shutdown hook did not run | Stop via `run_with_tape.sh`'s SIGTERM; never `kill -9` |

**If any category count looks wrong, do not deliver the baseline.** Fix the instrumentation per `references/tape-coverage.md` or tell the user about the coverage gap; otherwise "identical" before and after may simply mean both sides recorded nothing.

## Step 6: Deliver and reproduce

1. Hand `recordings/before/` and `parity-tests/` (inventory, cases, stub mappings, run instructions) to the user / version control
2. After migrating to MVC, run Steps 3–5 with the **exact same cases, stubs, and initial MQ state**, using run name `after`
3. Compare: `python3 scripts/compare_runs.py --before recordings/before --after recordings/after --cases parity-tests/cases/all.json --config parity-tests/compare.json --out parity-tests/qa/compare-report.md --json-out parity-tests/qa/compare-report.json` (Tape only records; comparison is done by the script, which pairs requests by `traceId`, compares `request`/`response` and `events`, and emits a report plus exit code); check `background.json` separately. Review criteria are in `references/qa-review.md`.

## Script quick reference

| Script | Purpose |
| --- | --- |
| `scripts/scan_routes.py` | Scan Java/XML to produce `api-inventory.json` (best effort; manual completion required) |
| `scripts/generate_cases.py` | Generate the `cases/all.json` skeleton from the inventory + source (DTO fields, seed, status codes, authorization annotations) |
| `scripts/run_cases.py` | Execute cases sequentially; sends the trace header for HTTP; supports `setup`/`settleMs`/`trigger`; skips cases with `disabled: true` and records them as skipped; writes results.json |
| `scripts/run_with_tape.sh` | Launch → wait until ready → run cases → graceful stop → verify, all in one command |
| `scripts/verify_run.py` | Verify run integrity, case coverage, and category counts |
| `scripts/scaffold_stubs.py` | Generate WireMock mapping drafts, docker-compose, reset.sh, and an MQ inventory from the inventory's downstream list |
| `scripts/compare_runs.py` | Compare before/after runs (pair by traceId, normalize dynamic values) and output Markdown/JSON reports; exit codes 0/1/2 |

All scripts depend only on the Python 3 standard library and bash; no third-party packages.

## Troubleshooting

- **Port already in use**: check for stale processes first, switch `--port` to a free port, and update `--base-url` and any path prefixes in cases accordingly (relative `path` values need no change)
- **Startup timeout**: check `recordings/<run>.app.log`; confirm the `--health` URL responds (any 200 works); for Spring Boot apps consider `management.endpoints.web.exposure.include=health`
- **Cases return 401**: add authentication via `--header 'Authorization: Bearer ...'` or the `headers` field in cases; redacted headers appear as `<redacted>` in recordings, which is expected
- **Generated happy cases return 404/400**: the seed data differs from what was inferred at generation time; fix the values in `path`/`body` — never change `id`
- **Cases interfere with each other**: reorder cases or use `setup` to reset state; reset database/files/MQ before re-recording
- **Trace in request files does not match any case**: confirm the application does not override or drop the `X-Tape-Trace-Id` header, and that case `id`s were not modified
