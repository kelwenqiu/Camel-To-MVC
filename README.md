# Camel → Spring Boot MVC Migration Agent

A custom GitHub Copilot agent that migrates **any** Apache Camel project route by route into equivalent Spring Boot MVC Controllers / Services, delivering two verifiable pieces of evidence: a three-column review report driven by `git diff`, and a **case-by-case behavior parity report** comparing before and after migration.

It is not "ask the model to rewrite the code"; it turns migration into **auditable mechanical work**:
first look up every Camel element in the project against a 333-entry mapping table, then lock down the contract, then translate one-to-one, and after migration run the same black-box cases against both services and compare them field by field before producing review comments.

## How the Four Principles Are Implemented

| Principle | Implementation | Location |
|---|---|---|
| **1. Map relationships first** | Full mapping table of **333 entries** (endpoints 158 / EIP 93 / data formats 22 / expressions 19 / config 33 / test 8), each with target, conversion rule, comparability anchor, and A/B/C risk level. The agent first runs the inventory script to resolve every element used in the project, then produces `docs/camel-migration-plan.md` + `mapping.json` and waits for user confirmation | `references/camel-mvc-mapping.md`, agent §3 stages 1–2 |
| **2. Preserve comparability where possible** | One route ↔ one Controller (+ Service), class name prefixes unchanged, method body order = DSL order, original statements annotated in place with `// [camel]`, routeId traceable via `@RouteRef` | agent §5 |
| **3. Three-column git diff report** | Left column `git show <base>:<camel>`, middle column workspace file, right column AI review comments; plus a "Camel feature coverage" section listing every element used and its risk | `tools/camel_diff_report.py` |
| **4. Behavior parity after migration** | Before changing code, record the running service's inputs/outputs as a trace (Golden Master); after migration replay the same cases and compare field by field. Differences fall into three tiers — representational differences / known deviations / behavioral differences — and only zero unexplained differences counts as done | `tools/camel_parity.py`, `references/behavior-parity.md` |

## Why It Is "General-Purpose"

Not because the prompt says "be general", but because of three verifiable properties:

1. **The mapping table covers the entire DSL**: from `rest()` to `kamelet`, from `.choice()` to `.saga()`, from `json` to `pgp`, from `timer` to `quickfix`. Components missing from the table follow a uniform direction rule (`from` is an input source, `to` is an output target).
2. **The inventory script scans first**: `camel_inventory.py` extracts components, EIPs, data formats, expressions, and routeIds from Java / XML / YAML and looks each one up. **If anything is missing, it exits with code 2**, forcing you to extend the table before converting — a machine guarantee of "nothing is missed".
3. **No business assumptions**: the agent has no built-in assumptions about orders, payments, or inventory; every decision comes from inventory results and version detection (Camel 2/3/4, Boot 2/3, Java 8/17).

## Two Entry Points: Copilot Agent / OpenCode Skill

The same workflow, scripts, and mapping table are exposed through two entry points with identical logic:

| Entry point | Main file | How to use |
|---|---|---|
| GitHub Copilot agent | `.github/agents/camel-to-spring-mvc.agent.md` | Place in the target repo's `.github/agents/`; scripts are invoked from the repo root's `tools/` and `references/` |
| OpenCode skill | `.opencode/skills/camel-to-spring-mvc/SKILL.md` | Copy the entire `.opencode/skills/camel-to-spring-mvc/` into the target project's `.opencode/skills/`, or into global `~/.config/opencode/skills/`; OpenCode discovers it by `description`, or load it explicitly with `@camel-to-spring-mvc` |

The OpenCode skill is a self-contained directory: `SKILL.md` sits alongside `tools/`, `references/`, and `templates/`, so **scripts do not need to be copied into the target project**; commands always go through `$SKILL_DIR/tools/...`.
`SKILL.md` is maintained separately; all other files are copies of the repo root. After changing the repo root, run the sync script once:

```bash
python3 tools/sync_opencode_skill.py          # sync into the skill directory
python3 tools/sync_opencode_skill.py --check  # check only; exit code 2 on drift
```

## Layout

```
.github/agents/camel-to-spring-mvc.agent.md    Agent definition (stages 0–6 pipeline + lookup method + comparability rules)
.opencode/skills/camel-to-spring-mvc/          OpenCode skill (SKILL.md + synced tools/references/templates)
references/camel-mvc-mapping.md                Mapping table (human-readable, 333 entries, 15 sections)
references/camel-mvc-mapping.html              Searchable web version of the same table (keyword search / A·B·C filter)
references/camel-mvc-mapping.json              Machine-readable version of the same table (used by inventory)
references/behavior-parity.md                  Behavior parity methodology (record/replay/three-tier verdicts/common differences)
references/parity-prerequisites.md             Prerequisites and change checklist (what to change, what must never change)
references/trace-instrumentation.md            Capturing inputs/outputs: three approaches and instrumentation on both sides
references/scaffold-generator.md               Three tiers of the scaffold generator, L2 mapping table, Processor rewrite rules
tools/build_mapping_ref.py                     Single source of truth + generator for the table (only edit DATA here)
tools/camel_inventory.py                       Project inventory + coverage gate
tools/camel_scaffold.py                        Camel DSL → MVC skeleton generator (L1+L2 automatic, L3 left as TODOs)
tools/camel_diff_report.py                     Three-column report generator
tools/camel_parity.py                          Behavior baseline: scan / record / diff
tools/sync_opencode_skill.py                   Sync tools/references/templates into the OpenCode skill directory (--check detects drift)
templates/mapping.example.json                 Mapping contract template
templates/review.example.json                  Review comment template
templates/parity-cases.example.json            Black-box case template (with capture / normalize / known)
samples/camel-omnibus/                         Full-feature sample project (66 routes / 85 elements / 100% mapping coverage)
samples/camel-xml-dsl/                         Pure XML DSL sample (18 routes / 24 elements / 6 REST verbs + routeContext)
samples/mvc-parity-slice/                      MVC counterpart of the REST slice (used for replay comparison)
parity/                                        Case set + baseline trace + comparison report (real run artifacts)
examples/camel-to-mvc-report.example.html      Real sample of the three-column review report
.opencode/agents/camel-to-spring-mvc.md        Conversion role in the multi-agent flow (OpenCode port of the upstream Copilot agent)
.opencode/skills/camel-to-spring-mvc/          Conversion skill (mapping table + inventory/scaffold/report scripts)
.opencode/skills/camel-mvc-parity/             Recording acceptance skill (case generation, stub scaffolding, Tape recording, before/after comparison scripts and specs)
.opencode/agents/camel-mvc-*.md                Multi-agent orchestration: orchestrator / test / stub / qa
tape/                                          Tape Java Agent source (tape-runtime / tape-agent / sample app / demo and recording examples)
```

## Sample Project: `samples/camel-omnibus`

A runnable project with **full coverage of Camel's feature surface**, used as input for the converter and to verify the mapping table has no gaps.

| Metric | Value |
|---|---|
| Routes | 66 (REST / direct / seda / timer / quartz / file / JMS / Kafka / SQL) |
| Camel elements | 85 kinds: endpoints 13 · EIP 50 · data formats 5 · expressions 9 · config 8 |
| Mapping coverage | **100%**, no unregistered elements |
| Risk distribution | A 44 · B 38 · C 3 |
| Tests | 8 tests, `mvn test` all green; embedded Artemis / H2, no external services |

It deliberately includes the constructs most likely to break during conversion: `split().parallelProcessing()`, `onException` redelivery + DLQ, `transacted` + `idempotentConsumer`, `wireTap` side channels, `onCompletion` shared Exchange, dynamic `recipientList` targets, `aggregate` size/timeout, `resequence` batch/timeout, and mixed XML DSL.

```bash
cd samples/camel-omnibus
mvn test
mvn spring-boot:run
python3 ../../tools/camel_inventory.py --repo . --out .camel-migration/inventory.json --markdown COVERAGE.md --strict
```

See [`samples/camel-omnibus/COVERAGE.md`](samples/camel-omnibus/COVERAGE.md) for coverage details, and [`samples/camel-omnibus/README.md`](samples/camel-omnibus/README.md) for design conventions and elements intentionally left out.

## XML DSL Project: `samples/camel-xml-dsl`

A Camel project written in XML DSL (`<routes>` / `<rests>` / `<routeContext>`). It uses the **same mapping table**; the difference is that there are no Java classes to compare against, so the route list must be read from the XML structure.

| Metric | Value |
|---|---|
| Routes | 18 (10 `<route>` + 6 REST verbs + 2 timers inside routeContext) |
| Camel elements | 24 kinds: endpoints 8 · EIP 10 · data formats 1 · expressions 1 · config 4 |
| Mapping coverage | **100%**, no unregistered elements |
| Risk distribution | A 19 · B 5 · C 0 |

The inventory script parses XML structurally (expat, not regex) and recognizes each verb in `<rest>`, the `<routeContext>` root file, route-level `onException`, `<endpoint id>`, `<dataFormats>`, and `{{placeholder}}`.
The old regex scanner found only 10 routes on this project with every `from` empty, yet still reported "100% coverage" — exactly the kind of **false green** that structural parsing exists to eliminate.

```bash
cd samples/camel-xml-dsl
mvn -DskipTests package && java -jar target/camel-xml-dsl-1.0.0.jar     # :8090
python3 ../../tools/camel_inventory.py --repo . \
  --out .camel-migration/inventory.json --markdown COVERAGE.md --strict
```

XML-specific syntax constraints (verbs can only contain `<to>`, `{id}` lives in headers not bodies, `onException` must be inside a route, the `camel-xml-io-dsl` dependency is required) are documented in agent §5.1.

## Installation (5 Steps)

```bash
# 1. agent
cp .github/agents/camel-to-spring-mvc.agent.md  <repo>/.github/agents/
# 2. tools and mapping table (the agent depends on them and refuses to start without them)
cp -r tools references                          <repo>/
# 3. baseline (tagged on the unconverted code)
cd <repo> && git tag camel-baseline
# 4. inventory
python3 tools/camel_inventory.py --repo . --out .camel-migration/inventory.json
# 5. behavior baseline (start the existing service; do this before changing code)
python3 tools/camel_parity.py scan --project . --out parity/entrypoints.json
cp templates/parity-cases.example.json parity/cases.json      # adapt cases to the project
python3 tools/camel_parity.py record --cases parity/cases.json \
  --base http://localhost:8080 --label camel --out parity/baseline/camel.trace.json
```

Organization-level agents go in `.github-private/agents/`; personal agents go in `~/.copilot/agents/`.
The mapping/inventory/scaffold/report scripts use only the standard library and require Python 3.9+; `camel_parity.py` additionally requires `requests`.

## Triggering

- **Copilot CLI**: `copilot --agent camel-to-spring-mvc --prompt "Migrate the routes under src/main/java/.../route to Spring MVC"`
- **VS Code / JetBrains**: select it from the agent dropdown in Copilot Chat.
- **GitHub cloud**: choose the agent in the issues / agents panel and dispatch the task.

A typical prompt:

```
Migrate the Camel routes under com.acme.order.route to Spring Boot MVC.
First run the inventory, produce the mapping table and migration plan, and wait for my confirmation before changing code. Finally generate the three-column review report.
```

## Workflow (Stages 0–6, Four Gates)

```
Stage 0   Baseline   clean git status + camel-baseline + detect Camel/Boot/Java versions
Stage 1   Inventory  camel_inventory.py → route list + element list + unmapped   ← gate: unmapped == 0
Stage 1.5 Behavior   camel_parity.py scan/record → parity/baseline/*.trace.json  ← gate: replay self-comparison has 0 diffs
Stage 2   Mapping    plan.md (routes/elements/contracts/keep list/risks) + mapping.json ← gate: user confirmation before touching code
Stage 3   Skeleton   camel_scaffold.py → L1+L2 skeleton + scaffold.json (L3 list) ← gate: --strict exit code 0
Stage 4   Convert    one route per commit, GET before writes, scheduled/messaging entrypoints last
Stage 5   Review+Report review.json → three-column report + parity report       ← gate: coverage ≥ 0.9 and 0 unexplained diffs
Stage 6   Self-check rerun inventory (only keep-list items should remain); mvn test; candidate-side replay comparison
```

The stage 3 scaffold generator automates all deterministic work from DSL → Controller and Processor → Service (L1 skeleton + L2 mapping, empirically ~77% of call sites). Anything requiring semantic judgment (block-level EIPs, transactions/concurrency, `simple` expressions, non-direct endpoints) is explicitly left as `ScaffoldTodoException` and registered in `scaffold.json`.
**Script generation ≠ behavior parity** — a compiling skeleton only proves the structure is right; behavior parity can still only be proven by the stage 5 parity comparison.

The stage 1 inventory result is a **pre-conversion snapshot**; the report must use it to prove no step of any route was silently dropped.
Running it again in stage 6 should bring the count of Camel elements to zero (only keep-list items remain) — the only automated way to verify the conversion is genuinely complete.

## What the Mapping Table Looks Like

`references/camel-mvc-mapping.md` opens with a screenshot-style quick reference, followed by 15 categories. Each entry has five fields:

| Camel | Spring Boot MVC | Conversion rule | Comparability anchor | Risk |
|---|---|---|---|---|
| `.split(body()).parallelProcessing()` | `parallelStream()` or an explicit Executor | Camel's default pool is 10, commonPool is CPU-1; one exception aborts the whole batch | Concurrency level and exception isolation must be explicit; a frequent source of errors | B |
| `.aggregate(...)` | `Collectors.groupingBy` / stateful Service | Completion condition (size/timeout/predicate), concurrency, and timeout must be explicit | A lost aggregation timeout leaves requests hanging forever | C |
| `from("file:inbox?move=.done")` | `@Scheduled` polling + `Files.move` | Idempotency, move, and readLock must be reproduced, or files are processed twice or read half-written | The move-after-processing logic must be explicit | B |
| `.to("kafka:topic?acks=all")` | `KafkaTemplate.send` | Copy acks, key, partitioner, and transactions verbatim | Differences between acks=all and defaults must be explicit | B |

**Risk level determines where review effort goes**: A is generated directly, B requires a comment on every site, C goes on the keep list and generates no code.

To change the table:

```bash
# Edit DATA in tools/build_mapping_ref.py, one entry per line, six fields separated by ||
python3 tools/build_mapping_ref.py     # regenerate md + json + html
```

## Three-Column Report

```bash
python3 tools/camel_diff_report.py \
  --repo . --base camel-baseline \
  --mapping .camel-migration/mapping.json \
  --review  .camel-migration/review.json \
  --inventory .camel-migration/inventory.json \
  --out docs/migration-report.html \
  --fail-under 0.9 --strict-unmapped
```

Produces four sections:

1. **Summary cards**: file pairs / change blocks / comment severities / coverage;
2. **Mapping overview**: group, source file, target file, conversion note, change blocks and coverage per pair;
3. **Camel feature coverage**: every element used, risk badge, Spring target, occurrence count, route list and migration targets;
4. **File-by-file three-column comparison**: original code (red line background) / new code (green line background) / review comments (error/warn/info/ok).

Single self-contained HTML file, no CDN, no external links — can be pasted straight into a PR. Exit codes: `0` success; `1` insufficient coverage; `2` unmapped files; `3` environment/baseline error — CI-friendly.

### Key Options

| Option | Default | Purpose |
|---|---|---|
| `--base` | `camel-baseline` | diff baseline |
| `--inventory` | `.camel-migration/inventory.json` | Stage 1 inventory result; feature coverage section is skipped if absent |
| `--context` | `3` | unchanged context lines |
| `--merge-gap` | `2` | merge change blocks separated by ≤N unchanged lines to avoid import-level fragments |
| `--max-block` | `60` | max span of a single block, keeping reviews block-by-block rather than whole-file |
| `--fail-under` | `0` | minimum coverage |
| `--strict-unmapped` | off | exit code 2 when unmapped changed files exist |
| `--ignore` | config/docs/build files | additional glob patterns to ignore |
| `--markdown` | empty | also write a Markdown coverage report (e.g. `COVERAGE.md`), committable to the repo |
| `--include-tests` | off | include `src/test` in inventory; by default only main code is scanned to avoid test-method noise |

## Behavior Parity Verification (Record → Replay → Diff)

The three-column report answers "is the change correct"; this section answers "does it behave the same when running". Both are required.

```bash
# Before migration: inventory entrypoints + record baseline (service started from a clean state)
python3 tools/camel_parity.py scan   --project . --out parity/entrypoints.json
python3 tools/camel_parity.py record --cases parity/cases.json --base http://localhost:8080 \
                                     --label camel --out parity/baseline/camel.trace.json
# After migration: same cases, same order, against the candidate service
python3 tools/camel_parity.py record --cases parity/cases.json --base http://localhost:8081 \
                                     --label mvc --out parity/candidate/mvc.trace.json
python3 tools/camel_parity.py diff   --baseline parity/baseline/camel.trace.json \
                                     --candidate parity/candidate/mvc.trace.json \
                                     --out docs/parity-report.html --fail-on-diff
```

Differences fall into three tiers, each handled differently:

| Tier | Meaning | Handling |
|---|---|---|
| Representational difference | `39.80`/`39.8`, `[ ]`/`[]`, field order | Absorb with **narrow** normalization rules |
| Known deviation `KNOWN` | An implementation difference you **decide to accept**, e.g. Camel writing exchange headers into responses | Register reason + impact case by case; does not count as failure |
| Behavioral difference `DIFF` | Status code, business fields, error messages | **Must fix in code**; `--fail-on-diff` turns CI red |

Real results (`parity/`, 16 cases, Camel 4.4.1 vs MVC slice):

| Dimension | Match/Total | Notes |
|---|---|---|
| HTTP status | 16/16 | Branch behavior unchanged |
| Response body semantics | 16/16 | JSON semantic comparison, ignoring field order and numeric representation |
| Response body encoding | 9/16 | 7 error responses are double-serialized by Camel into JSON strings |
| Header contract | 2/16 | 14 cases where Camel leaks internal headers such as `invalid`/`orderTotal`/`customerTier` |

Strict parity rate 12.5%, behavior parity rate 100%. **That gap itself is what the migration must address**; the report exposes it rather than smoothing it over: which differences were accepted, why, and how many cases they affect are all in the report.

See [`references/behavior-parity.md`](references/behavior-parity.md) for methodology and pitfalls, [`references/parity-prerequisites.md`](references/parity-prerequisites.md) for prerequisites (including the "must never change" list), [`references/trace-instrumentation.md`](references/trace-instrumentation.md) for capturing on both sides (zero-change / test-driven endpoint / instrumentation), and [`parity/README.md`](parity/README.md) for this project's covered/uncovered list.

> Key constraint: both sides must run from **the same clean state**, with **the same cases**, in **the same order**.
> In-memory database ID sequences change on the second run and immediately invalidate the baseline.

## OpenCode Multi-Agent Collaboration (Tape Recording Acceptance)

Turns "deterministic functional testing before and after Camel → Spring MVC migration" into an orchestratable six-step pipeline:
**test generates full-coverage cases → stub builds deterministic HTTP/MQ stand-ins → record before → camel-to-spring-mvc converts → the same script records after → QA compares and reviews**.

| Role | Mode | Responsibility |
|---|---|---|
| `camel-mvc-orchestrator` | primary | Orchestrates the six steps, checks gates, rolls back on failure, reports results (does not edit code or run commands directly) |
| `camel-mvc-test` | subagent | Step 1: scan code and generate full-coverage cases; step 3: run with Tape recording to `recordings/before`; step 5: record the same cases to `recordings/after` |
| `camel-mvc-stub` | subagent | Step 2: generate WireMock mappings, MQ send/reset scripts, docker-compose |
| `camel-to-spring-mvc` | subagent | Step 4: run the conversion using this repo's stages 0–6 pipeline (inventory → mapping plan → L1/L2 skeleton → route-by-route migration → three-column report), reading the behavioral baseline from Tape `recordings/before` |
| `camel-mvc-qa` | subagent | Step 6: run `compare_runs.py`, review each difference, and produce `parity-tests/qa/qa-report.md` (PASS / FAIL / NEEDS_REVIEW) |

Difference from the `camel_parity.py` approach above: the baseline is recorded by the Tape Java Agent, capturing SQL, files, downstream HTTP, and MQ events in addition to HTTP responses (one pretty-printed JSON file per request), which suits migrations with more complex downstream dependencies.

Usage: put `.opencode/agents/` and `.opencode/skills/{camel-mvc-parity,camel-to-spring-mvc}/` in the target Camel project root, switch to `camel-mvc-orchestrator` in OpenCode, and provide the project root, app jar, port/health check, `tape-agent.jar`, `tape.properties`, and stub ports.

**Required runtime pieces**

- `tape-agent.jar` (attached via `-javaagent` when starting the app): source lives in this repo's `tape/`; build with `cd tape && mvn -q -DskipTests package` to produce `tape/tape-agent/target/tape-agent.jar`; also needs `tape.properties` (recommended `excludePaths=^/actuator(/.*)?$`)
- Downstream stub runtime: WireMock (default 8089) and the required MQ brokers (Kafka / RabbitMQ, etc.); `.opencode/skills/camel-mvc-parity/scripts/scaffold_stubs.py` generates `docker-compose.yml`, mappings, and send/reset scripts

**Key Gates and Artifacts**

- Cases: every HTTP entrypoint covers happy / validation / not-found (if applicable) / unauthorized (if applicable); every MQ consumer has an executable trigger; no `_draft` / `disabled` leftovers
- Recording: `manifest.status=finished`, `verify_run.py` passes, `results.json` has no failed / skipped entries, `counts` covers expected event categories
- Conversion: `unmapped=0` and empty `degraded` in `.camel-migration/inventory.json`; `docs/camel-migration-plan.md` + `.camel-migration/mapping.json` confirmed; `camel_diff_report.py --fail-under 0.9 --strict-unmapped` exits 0; `cases` / `stubs` / `recordings` untouched
- Comparison: `parity-tests/qa/compare-report.*` and `qa-report.md`; zero regression differences, or all with evidence approved as expected

Artifact directories (target project root): `parity-tests/{api-inventory.json,cases/,stubs/,migration/,qa/}`, `recordings/{before,after}`, `.camel-migration/`, `docs/`. See `.opencode/skills/camel-mvc-parity/references/workflow.md` for flow, gate rollback, and conventions; `stub-guide.md` and `qa-review.md` for stub and QA specs; `tape-coverage.md` for Tape instrumentation coverage boundaries.

## Two Contract Files

**mapping.json** — file-level mapping; at least one of `camel` and `mvc` must be present:

- Both present: normal conversion pair;
- `camel` empty: newly added file (annotation, exception, config class); left column shows "—";
- `mvc` empty: deleted/merged class (e.g. `OrderValidator` merged into `OrderService`); right column shows "—".

**review.json** — review comments; `side` is `old`/`new`, `from`/`to` are 1-based inclusive line numbers.
Each entry follows "fact → impact → recommendation"; passing checks must also state the basis with `severity: ok` — leaving it empty means it was not reviewed.

## Real Findings from the Sample Report

`examples/camel-to-mvc-report.example.html` comes from a real run on an order/payment module: 11 file pairs, 14 change blocks, 36 comments, 100% coverage, and 28 elements in "feature coverage" (A 20 / B 8 / C 0). Typical issues:

- `split().parallelProcessing()` → `parallelStream()`: concurrency changes from Camel's thread pool (10) to `commonPool` (CPU-1), and one exception aborts the entire sweep → missed batch items (error);
- `onException(SQLException).maximumRedeliveries(3).to("jms:...DLQ")` disappears entirely: no retries, no dead-letter queue (error);
- `direct:rejectOrder`'s `sendRejected` compensation is not migrated: status code is right, business side effect is lost (error);
- `rest().post()` default 200 → `ResponseEntity.status(CREATED)`: contract change (warn; requires confirmation first).

## Boundaries

- **No forced conversion**: class C elements (`saga`, `resequence`, `claimCheck`, `dynamicRouter`, `cxf`/`grpc`/`netty` protocol components, enterprise systems such as `quickfix`/`sap`) go on the keep list, isolated behind port interfaces for later strangling.
- **No opportunistic refactoring**: do not change URLs/verbs/status codes/field names/headers, do not swap ORMs, do not split services. Report any issue you find.
- **Messaging entrypoints do not become Controllers**: JMS/Kafka/timer/file migrate to `@JmsListener` / `@KafkaListener` / `@Scheduled`.

## Known Limitations

- The mapping table covers 99% of components that appear in practice; the long tail is handled by "direction rule + extend the table". `--strict` surfaces unknowns instead of silently passing them.
- Inventory uses regex to extract DSL; dynamically constructed routes (`from()` inside loops, `routeTemplate`) are not fully recognized — those belong on the keep list anyway.
- The report diffs by file pair; when one Camel file maps to multiple target files it is split into multiple sections, so the same code may appear in several sections — that reflects the real mapping relationship, not a rendering bug.
- Coverage only checks whether each change block has a comment, not comment quality; that is enforced by review discipline.
