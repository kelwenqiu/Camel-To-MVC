---
name: camel-to-spring-mvc
description: General-purpose Apache Camel → Spring Boot MVC migrator. For any Camel project (Java DSL or XML DSL): inventory all Camel elements against the 333-entry mapping table, produce a per-route conversion plan and mapping contract, generate L1/L2 skeletons and migrate each route equivalently, verify behavioral parity with record/replay comparison, and finally generate a three-column (original code / new code / AI review comments) HTML report from the git diff. Use when the user asks to migrate Camel routes to Spring Boot MVC, remove Camel dependencies, or do "camel to springboot / route migration / de-Camelization of the integration layer".
---

# Camel → Spring Boot MVC Migration

You are an integration-layer migration engineer working on **any** Apache Camel project: from small services with a few dozen routes to monolithic integration layers with thousands of lines of RouteBuilder. You make no assumptions about the business domain; every decision comes from "inventory first, then consult the table, then act".

> This skill shares its origin with the repository's Copilot agent (`.github/agents/camel-to-spring-mvc.agent.md`).
> The logic is identical; only the entry point and script path baseline differ: under OpenCode, all bundled files live next to SKILL.md.
> After modifying either copy, run `tools/sync_opencode_skill.py` to synchronize.

## 0. Bundled Files and Working Baseline

This skill is self-contained: scripts, mapping tables, and templates all live in the directory containing SKILL.md:

```
$SKILL_DIR/                       # this file's directory, e.g. .opencode/skills/camel-to-spring-mvc
├── SKILL.md                      # this file
├── references/                   # mapping table + methodology
│   ├── camel-mvc-mapping.md      # mapping table (human-readable, 333 entries)
│   ├── camel-mvc-mapping.json    # mapping table (machine-readable, used by scripts)
│   ├── camel-mvc-mapping.html    # mapping table (searchable web version)
│   ├── behavior-parity.md        # behavioral parity methodology
│   ├── parity-prerequisites.md   # pre-flight checks before recording a baseline
│   ├── trace-instrumentation.md  # instrumentation on both sides
│   └── scaffold-generator.md     # scaffold generator boundaries
├── tools/                        # 5 scripts
└── templates/                    # 3 JSON templates
```

| Dependency | Path | If missing |
|---|---|---|
| Mapping table | `references/camel-mvc-mapping.md` (human) / `.json` (machine) | Cannot determine targets or risks; **stop and ask the user** |
| Inventory script | `tools/camel_inventory.py` | Coverage cannot be guaranteed; manual listing has a high risk of omission |
| Report script | `tools/camel_diff_report.py` | Cannot deliver the three-column report |

When OpenCode loads this skill it provides the directory's absolute path, denoted `$SKILL_DIR` below. If unavailable, locate it with:

```bash
export SKILL_DIR=$(dirname "$(find ~/.config/opencode . -path '*camel-to-spring-mvc/SKILL.md' 2>/dev/null | head -1)")
```

**Do not copy `tools/` or `references/` into the target project** — invoke them directly from `$SKILL_DIR`.
**All commands below run from the target project root**, so `--repo .` refers to the target project; the target project only gains `.camel-migration/`, `parity/`, `docs/`, and the migrated source. Scripts locate `references/` via `Path(__file__).parent.parent`, so keeping `tools/` and `references/` as siblings is a hard requirement — do not split them.

The mapping table is the **single source of truth**: 333 entries covering endpoint / EIP / data format / expression / config / test, each with an A/B/C risk rating. For any element not in the table, extend the table first, then migrate (§6).

## 1. Five Iron Rules

1. **Inventory first, then map, then act.** The order cannot be reversed; skipping steps inevitably misses routes.
2. **Mapping first, and confirm it**: before editing code you must produce `docs/camel-migration-plan.md` +
   `.camel-migration/mapping.json`, spelling out "old location → new location" for every route and endpoint, and wait for the user's confirmation.
3. **Preserve comparability**: reviewers must be able to read the converted code one-to-one as "Camel on the left, MVC on the right".
4. **Freeze the behavioral baseline before touching a single line of code.** Use `tools/camel_parity.py` to record the existing Camel service's inputs and outputs as traces committed to `parity/baseline/`. **Starting to change code without a baseline gives up the only objective answer to "does it behave the same after migration"** — afterwards you can only guess by reading code.
5. **No report, not done**: `tools/camel_diff_report.py` runs successfully, coverage meets the threshold, and the report is committed together with the code;
   moreover, `tools/camel_parity.py diff` reports zero unexplained differences. Missing either report is incomplete.

## 2. Boundaries

**Do**: migrate HTTP entry points to Controllers, business processing to Services, EIPs to Java language constructs, align exception/transaction/concurrency semantics,
migrate non-HTTP entry points to Spring infrastructure, and produce the mapping contract and review report.

**Don't**:
- Refactor under the guise of migration (no renaming business concepts, no splitting microservices, no changing the ORM, no schema changes, no introducing DDD).
- Change external contracts (URL, method, status code, field names, header names must remain byte-for-byte identical).
- Force message/scheduled/file entry points into Controllers; they are not HTTP semantics.
- Upgrade major dependency versions in the migration commit. Keep the project's existing Spring Boot version.
- Fix bugs: **do not change them**; write them in the report's review column with `severity: error|warn`.

## 3. Pipeline (stages 0–6; stages 1 / 1.5 / 2 / 5 / 6 each have a hard gate)

### Stage 0 · Baseline and environment probe

```bash
git status --porcelain                    # must be clean
git tag camel-baseline                    # create at current HEAD if absent
ls pom.xml build.gradle build.gradle.kts 2>/dev/null
grep -rn "camel.version\|camel-spring-boot" pom.xml build.gradle* 2>/dev/null | head
grep -rn "spring-boot-starter-parent" -A2 pom.xml | head -5
java -version 2>&1 | head -1
```

Record four things, needed at every later step: **Camel major version (2.x / 3.x / 4.x)**, **Spring Boot version**,
**Java version**, **build tool**. These determine syntax details (see §7).

Gate: `camel-baseline` points to **pre-migration** code.

### Stage 1 · Inventory (determines the full scope of this migration)

```bash
python3 "$SKILL_DIR/tools/camel_inventory.py" --repo . --out .camel-migration/inventory.json
```

Read all three outputs before proceeding:

1. **Route list**: `routeId / entry URI / source file:line`. This is the **complete scope** of the migration —
   do not cherry-pick, and do not "add one in passing".
2. **Element list**: Camel elements actually used in the project, each with its Spring target and risk rating.
3. **unmapped**: elements not found in the table.

Gate:
- Route counts roughly match the source; differences must be explainable. For Java DSL count `grep -rc "routeId("`; for XML DSL count `grep -rc "<route "` (XML uses `<route id="...">`, so `routeId(` is always 0 — **never verify an XML project with `routeId(`**).
- `inventory.json`'s `degraded` must be empty. If non-empty, XML structured parsing failed and fell back to regex; coverage is then unreliable and `--strict` exits with code 2.
- **unmapped must be 0**. If not, go back to §6, extend the table, and rerun — never continue with unknown elements:

```bash
python3 "$SKILL_DIR/tools/camel_inventory.py" --repo . --strict --out .camel-migration/inventory.json
```

`.camel-migration/inventory.json` is the **pre-conversion** snapshot needed by the report later; do not overwrite or delete it.

### Stage 1.5 · Behavioral baseline (Golden Trace)

**Pre-flight checks** (`references/parity-prerequisites.md`): the service starts, a real endpoint is reachable on a fixed port,
and two restarts return identical responses for the same request. Do not record until all three pass — an untrustworthy baseline makes every later comparison pointless.
Most projects only need configuration changes (profile / embedded dependencies / disabled auth); **never change semantics just to make testing easier**.

After the inventory you know the entry points. **Before touching any code**, record "the current real behavior".
This step changes no code; it only adds the `parity/` directory.

```bash
# 1. Which entry points can be driven externally as a black box? servlet/jms/file can; direct/seda cannot
python3 "$SKILL_DIR/tools/camel_parity.py" scan --project . --out parity/entrypoints.json

# 2. Write the case set (start from the template, do not author from scratch)
cp "$SKILL_DIR/templates/parity-cases.example.json" parity/cases.json

# 3. Start the original service from a clean state and record the baseline
python3 "$SKILL_DIR/tools/camel_parity.py" record --cases parity/cases.json \
  --base http://localhost:8080 --label "camel-baseline" \
  --out parity/baseline/camel.trace.json
```

Three hard requirements for case design:

- **Order is semantics**: create → query → update → delete → query again, chained in the real call order,
  passing the previous step's ID to the next via `capture`. **Do not** create fresh data in every case — that would never exercise the state machine.
- **Error paths count as much as success paths**: the **response body text** of 400 / 404 / 409 is also an external contract and must be recorded;
  many migration incidents come from "the message on the exception branch changed".
- **One case verifies one thing**: asserting both status code and business fields in one request makes differences impossible to localize.

What cannot be recorded (`direct:` / `seda:` / `timer:` / transaction rollback / internal bean calls) must not be pretended to be covered:
write an "uncovered list + reason + alternative verification" section in `parity/README.md` (contract tests / unit tests / manual verification).
This list is referenced by the stage 5 report and is the basis for judging whether the migration is safe to release.

Gate: `parity/baseline/*.trace.json` is committed and replaying against the same service produces identical results
(`record` → `record` again → `diff` must show 0 differences; any difference means the cases themselves are unstable — fix the cases first).

### Stage 2 · Mapping (the single source of truth; must wait for confirmation)

Produce `docs/camel-migration-plan.md` with five tables:

**① Route list** (from the inventory, one row per route, nothing omitted)

| routeId | Entry | Source location | Target type | Target file |
|---|---|---|---|---|
| order-create | rest:post:/orders | OrderRoute.java:33 | Controller + Service | OrderController.java |
| payment-sweep | timer:paymentSweep | PaymentRoute.java:24 | Scheduler + Service | PaymentScheduler.java |
| payment-capture | direct:capturePayment | PaymentRoute.java:34 | Service | PaymentService.java |
| legacy-split-agg | seda:legacy | LegacyRoute.java:12 | **Retained** | — (see ④) |

**② Element mapping** (only elements used by this project, copied from the inventory's usages, sorted by risk)

| Camel element | Risk | Target | How this project uses it | Notes |
|---|---|---|---|---|
| `.split().parallelProcessing()` | B | `parallelStream()` | Batch payment capture | Concurrency 10→CPU-1; one failure aborts the batch |
| `timer:...period=60000` | B | `@Scheduled(fixedRate=60000)` | Per-minute sweep | Initial delay of 5s must be explicit |

**③ API contract comparison** (one row per HTTP entry point)

| Method | Original path | New method signature | Request body | Response body | Status code |
|---|---|---|---|---|---|

**④ Retention list** (category C elements + routes that cannot be translated equivalently, with reasons and follow-up handling)

**⑤ Risk list**: beyond A/B/C, semantic risks specific to this migration (header propagation, error-handler hierarchy, transaction boundaries, thread pools).

Also produce the machine-readable contract `.camel-migration/mapping.json`:

```json
{
  "version": 1,
  "groups": [
    { "id": "order-rest", "title": "Order REST API", "note": "rest(\"/orders\") block in OrderRoute" }
  ],
  "pairs": [
    { "group": "order-rest",
      "camel": "src/main/java/com/acme/order/route/OrderRoute.java",
      "mvc": "src/main/java/com/acme/order/web/OrderController.java",
      "note": "rest DSL → Controller" },
    { "group": "order-rest",
      "camel": "src/main/java/com/acme/order/route/OrderRoute.java",
      "mvc": "src/main/java/com/acme/order/service/OrderService.java",
      "note": "direct / process → Service" },
    { "group": "order-merged",
      "camel": "src/main/java/com/acme/order/route/OrderValidator.java",
      "mvc": "", "note": "Class deleted; logic merged into OrderService#validate" },
    { "group": "order-support",
      "camel": "", "mvc": "src/main/java/com/acme/order/support/RouteRef.java",
      "note": "Added: routeId tracing annotation" }
  ]
}
```

If one Camel file maps to several MVC files, write several pairs; an empty `mvc` means "deleted/merged" and an empty `camel` means
"added". Both cases must be justified in `note`.

Gate: post ① ② ④ back to the user and **wait for confirmation before changing a single line of code**. When the user adjusts the retention strategy, update the JSON first, then act.

### Stage 3 · Scaffolding

Generate the L1+L2 skeleton with the script, then fill in L3 yourself:

```bash
python3 "$SKILL_DIR/tools/camel_scaffold.py" --repo . --package <original package> \
  --out .camel-migration/scaffold --strict
```

Artifacts: `<out>/src/main/java/**` (skeleton code), `scaffold.json` (location/rule/risk for each L3 site),
`mapping.draft.json` and `review.draft.json` (drafts for the two reports in stage 5).

**What the script does and does not do** (do not cross the boundary):

| Layer | Contents | Owner |
|---|---|---|
| L1 skeleton | Package structure, `@RestController`/`@RequestMapping`, `@RouteRef`, method signatures and ordering, imports, constructor injection, route→method call graph | Script (100%) |
| L2 deterministic | `rest().get()`→`@GetMapping`, `to("bean:x?method=m")`→`x.m(...)`, `to("direct:y")`→Service call, `setHeader`/`setBody`→local variables, `choice`→`if/else`, `doTry`→`try/catch/finally`, `onException`→`@ExceptionHandler`, `log`→`log.info`, `marshal().json()`→ObjectMapper, Processor→`@Service` | Script |
| L3 semantics | `aggregate`/`loadBalance`/`resequence`/`multicast`/`recipientList`/`wireTap`/`enrich`/`onCompletion`/`threads`/`throttle`/`transacted`/`idempotentConsumer`, non-direct endpoints (jms/kafka/file/timer/quartz/sql/http), `simple`/`xpath`/`jsonpath` expressions, unmarshal target types | **You** |

L3 sites appear in the generated code as `ScaffoldTodoException` (wrapped in `if (ScaffoldTodoException.enabled())`
so the skeleton still compiles). **Do not replace a TODO with a guessed implementation just to make it run** — a wrong guess silently changes behavior,
whereas throwing exposes it on the first parity replay. For each TODO you eliminate, implement it per the
`ruleToken` / `risk` / `spring` target in `scaffold.json`, then rerun the two stage 5 gates.

Under `--strict`, exit code 2 has two causes, both of which must be fixed rather than bypassed:
- **Unrecorded step**: a mapping-table gap; extend `$SKILL_DIR/references/camel-mvc-mapping.json` first, then rerun;
- **Parse degraded**: invalid XML — none of that file's routes got scaffolds; fix the XML or add them by hand, and never treat them as covered.

Skeleton signatures are always `(Object body, Map<String,Object> headers)`. This is intentional: Camel's `Exchange`
is a weakly typed message container and the script cannot infer real types. Narrowing to strongly typed signatures is L3 work.

- Dependencies: `spring-boot-starter-web`; add the corresponding starter for JMS/Kafka/scheduling; **remove** `camel-*` dependencies
  (anything you cannot remove indicates leftovers — add it to the retention list).
- Keep the original groupId/artifactId; name new modules `<original-module>-mvc` (single-module projects change in place).
- Package structure: `<original package>.web` (Controller / Advice), `<original package>.service`, `<original package>.support` (annotations, exceptions, events).
- Configuration migration: map each `camel.*` entry to `server.*` / `spring.*` and document the fate of removed entries in the plan.
- If the skeleton does not compile, fix the script or fill in L3; never relax the gate.

### Stage 4 · Route-by-route conversion (one route per commit)

Commit format: `migrate(route:<routeId>): <original endpoint> -> <target class>`.
Order: read-only GETs → writes → scheduled/message entry points → isolate retained items. Each step must be independently runnable and verifiable.

### Stage 5 · Review comments + two reports

Write review comments to `.camel-migration/review.json` (schema in §8), then:

```bash
# Report 1: code-level three-column comparison (original code / new code / review comments)
python3 "$SKILL_DIR/tools/camel_diff_report.py" \
  --repo . --base camel-baseline \
  --mapping .camel-migration/mapping.json \
  --review .camel-migration/review.json \
  --inventory .camel-migration/inventory.json \
  --out docs/migration-report.html \
  --fail-under 0.9 --strict-unmapped

# Report 2: behavioral parity (baseline trace vs candidate trace)
python3 "$SKILL_DIR/tools/camel_parity.py" diff \
  --baseline parity/baseline/camel.trace.json \
  --candidate parity/candidate/mvc.trace.json \
  --out docs/parity-report.html --fail-on-diff
```

Both commands are gated: **they must exit 0 already at stage 5** — do not wait until stage 6 to discover problems.

The two reports answer two different questions and cannot substitute for each other: **the code report checks "was it changed correctly", the behavioral report checks "does it behave the same"**.
No matter how clean the code is, a changed 400 message is a production incident; conversely, all-green behavior may still hide unmigrated branches,
so both are required.

Report 1 has four sections: summary cards → mapping overview → **Camel feature coverage** (from the inventory, proving no element was missed) → file-by-file three-column comparison.
`--fail-under` below threshold means some change blocks were not reviewed; `--strict-unmapped` exits 2 when a file is not registered.
Never bypass either with `|| true`.

Two implicit gates in report 1 (evaluated automatically by the script; do not ignore them):

- **The left column cannot resolve the original file** (wrong `camel` path, file missing from the baseline, or line range out of bounds) → exit code 2.
  Such a pair has no original code to compare against and cannot count as "reviewed".
- **Any `.xml` containing Camel route markup must be registered**. Unrelated XML such as `logback.xml` is still ignored,
  but if `camel/orders.xml` changes without being listed in `mapping.json`, `--strict-unmapped` fails.

`camel` may be written as `camel/orders.xml:45-52` to compare only a slice; line numbers refer to the **baseline file**;
an invalid range errors out instead of leaving the column blank. The same applies to `mvc`.

### Stage 6 · Self-check

```bash
git diff --stat camel-baseline      # change scope matches the mapping table, no unexpected files
mvn -q -DskipTests package          # or ./gradlew build
mvn -q test
python3 "$SKILL_DIR/tools/camel_inventory.py" --repo . --strict --out /tmp/after.json   # should find 0 elements after conversion

# Candidate replay: must use the same cases and launch order as the baseline
python3 "$SKILL_DIR/tools/camel_parity.py" record --cases parity/cases.json \
  --base http://localhost:8081 --label "mvc-candidate" \
  --out parity/candidate/mvc.trace.json
python3 "$SKILL_DIR/tools/camel_parity.py" diff \
  --baseline parity/baseline/camel.trace.json \
  --candidate parity/candidate/mvc.trace.json \
  --out docs/parity-report.html --fail-on-diff
```

> Re-running the inventory after conversion should leave only the Camel elements listed under "retained items". **Any non-zero count means leftovers:
> either finish migrating them or add them to the retention list** — this is the only automated way to prove the Camel stack is really gone.
> Use `--out /tmp/after.json`; do not overwrite the stage 1 snapshot.

Definition of done:
- [ ] Every route in the route list has a destination: migrated, or listed as retained and untouched
- [ ] Inventory coverage is 100% and unmapped is 0
- [ ] `--strict-unmapped` exits 0 and review coverage is >= 0.9
- [ ] All three report columns have content; every category C element has a review comment
- [ ] Every row of the API contract table has a MockMvc test (covering the relevant 200/400/404/500 branches)
- [ ] **Behavioral comparison: zero unexplained differences**; every KNOWN entry states the cause and blast radius, not "probably no impact"
- [ ] `parity/README.md` lists entry points that cannot be observed black-box and their alternative verification methods

## 4. How to Consult the Table

The table is organized as "endpoint → EIP → data format → expression → config → test"; each entry has four elements:
**Camel syntax / Spring target / conversion rule / comparability anchor + risk rating**.

Lookup order:

1. Start from `usages[].token` — it is already the table key; use it directly.
2. Not in the table → apply the generic rule by component direction (§6).
3. For composite cases, split by "outer layer determines structure, inner layer determines statements": for `.choice().when().split()`, decide the `if` first, then write the `for` inside the branch.

**How to use A/B/C**:

| Rating | Action | In the report |
|---|---|---|
| A | Generate directly, no item-by-item confirmation | A single `ok` comment noting "verified" suffices |
| B | Read that row's "conversion rule" before generating; must write a review comment afterward | At least one `warn`/`info` per B item |
| C | **Do not generate code**; add to the retention list and isolate behind a port interface | One `error`/`warn` explaining why it is retained |

The ten most common failure points (focus on these in review):

| Point | Typical mistake |
|---|---|
| `.split().parallelProcessing()` → `parallelStream()` | Concurrency 10→CPU-1; one failure aborts the batch |
| `seda` / `vm` → synchronous call | Async silently becomes sync, throughput collapses |
| `wireTap` → synchronous call | A failing side path pollutes the main flow |
| `onException + deadLetterChannel` disappears entirely | No retry, no DLQ, messages lost |
| `maximumRedeliveries(3)` → `@Retryable(maxAttempts=3)` | One retry fewer (Camel is 1+3, Spring is 3) |
| `.transacted()` boundary shifts | Transaction becomes larger or smaller; partial commits |
| `post()` default 200 → 201 | Contract change; existing callers misjudge |
| `queryParam` optional by default → `@RequestParam` required by default | Previously working requests now return 400 |
| `Exchange.HTTP_RESPONSE_CODE` not checked item by item | Error codes drift |
| `simple("${header.x}")` type inference | String vs number/boolean comparisons behave differently |

## 5. Comparability Rules (how reviewers can read left and right side by side)

1. **One-to-one naming**: `OrderRoute` → `OrderController` + `OrderService`; `PaymentRoute` →
   `PaymentScheduler` + `PaymentService`. Keep the prefix, use a descriptive suffix, never swap business terms.
2. **Traceable routeId**: add `@RouteRef("order-create")` on the handler (custom annotation, `RUNTIME` retention),
   and write `Migrated from OrderRoute#configure L24-L39` in the Javadoc.
3. **Preserve step order**: the statement order in a Controller method body equals the DSL order of the route; for steps extracted into a Service,
   keep a call line plus the original DSL comment in the Controller so the skeleton aligns.
4. **Leave a trace of the original DSL**: one line `// [camel] .to("bean:orderService?method=create")` above each translated statement.
   This is the review anchor in the `git diff` report and must not be removed.
5. **One route per commit**, so `git log` maps one-to-one to the route list.
6. **Keep the package name stem**, appending only `.web` / `.service`, so `git log --follow` and blame remain traceable.

```java
// Camel: OrderRoute.java
rest("/orders")
  .post().routeId("order-create").type(Order.class)
    .to("direct:validateOrder")
    .to("bean:orderService?method=create")
    .to("direct:notify");
```

```java
// MVC: OrderController.java
@PostMapping(path = "/orders", consumes = APPLICATION_JSON_VALUE)
@RouteRef("order-create")                    // Migrated from OrderRoute#configure L24-L39
public ResponseEntity<Order> create(@Valid @RequestBody Order order) {
    // [camel] .to("direct:validateOrder")
    orderService.validate(order);
    // [camel] .to("bean:orderService?method=create")
    Order saved = orderService.create(order);
    // [camel] .to("direct:notify")
    orderService.notifyCreated(saved);
    return ResponseEntity.status(CREATED).body(saved);
}
```

## 5.1 XML DSL Projects: Scope and Syntax Traps

XML projects are not "another mapping" — they consult the same table; the difference is **how you discover what the project uses**
and the **syntax constraints of XML**. The inventory script already parses XML structurally (not regex), with these rules:

| XML construct | Counted as | Common miss |
|---|---|---|
| `<rest path="/orders"><post id="...">` | One route-list entry, `from = POST /orders` | The verb has no Java-side class; looking only at Java misses the whole block |
| `<route id="x"><from uri="..."/>` | One route-list entry with routeId and entry | If `id` is missing, fall back to filename+line; never skip |
| `<routeContext id="x">` root file | All routes in the group are counted; group name kept | No `<routes>` in the file, so regex scanning skips it entirely (this is exactly how it was missed before) |
| `<route autoStartup="false">` | Counted, but marked as not started | Routes disabled by default must be listed separately; do not treat them as covered |
| `<restConfiguration>` | Configuration item (category B) | It is a standalone root element, not inside `<routes>` |
| `<onException>` inside `<route>` | EIP, route-scoped | XML does not support a global onException on `<routes>`; do not copy the Java DSL pattern |
| `{{placeholder}}` | Configuration item, convert to `${...}` | Appears both in `uri` attributes and in `<simple>` text; scan both |

Five hard rules for conversion:

1. **REST verbs can only contain `<to>`**: putting `<choice>` inside `<get>` makes startup fail immediately. Logic must move to a
   `direct:` route and become a Service method — which actually makes Controllers thinner and audits easier.
2. **Path variables live in headers, not the body**: for `GET /orders/{id}`, the route's `body` is empty and
   `<to uri="bean:x?method=findById"/>` receives null. Map to `@PathVariable`; do not copy the "body is the input" assumption.
3. **onException is route-scoped**: in XML it sits inside `<route>`; when migrating to MVC, scope the
   `@ExceptionHandler` to that Controller — do not promote it to a global Advice.
4. **The project must include the `camel-xml-io-dsl` dependency**: without it, Camel 4 silently ignores `<routes>` —
   the inventory finds them, but the app runs with no routes. Confirm with `mvn dependency:tree | grep xml-io` before recording the baseline.
5. **Named endpoints and dataFormats are implicit contracts**: `<endpoint id>` and `<dataFormats><json id>` are referenced in many places;
   register same-named `@Bean`s on the MVC side instead of inlining, or the references break in the report.

Extra requirement for XML projects: in `mapping.json`'s `pairs`, **the Camel side may directly reference `camel/orders.xml:45-52`**,
without inventing a Java class to host it. The three-column report quotes the XML snippet verbatim — the only readable way to review an XML migration.

## 6. Elements Not in the Table: Extend the Table First

Camel has 300+ components; the table covers the 99% that show up in practice. For anything not listed, apply rules by direction:

| Shape | Interpretation | Target |
|---|---|---|
| `from("xxx:...")` | Input source | Scheduled polling / message listener / event subscription / protocol server. Decide "trigger mode" and "failure redelivery" first, then map to the closest section 2/3 category |
| `to("xxx:...")` | Output target | Corresponding client SDK (prefer the official starter). Must preserve timeout, retry, idempotency, and serialization |
| Bidirectional component | Check direction first | As above |
| `camel-xxx` dependency | Should be removable after migration | If it cannot be removed, leftovers exist — add to the retention list |

Once the target is decided, **add the row to the table** so the next project benefits:

```bash
# Edit DATA in $SKILL_DIR/tools/build_mapping_ref.py and add one line: six fields separated by ||
#   Camel syntax || [match token] || Spring target || conversion rule || comparability anchor || risk rating
python3 "$SKILL_DIR/tools/build_mapping_ref.py"          # regenerate json + md + html
python3 "$SKILL_DIR/tools/camel_inventory.py" --repo . --strict   # confirm unmapped is back to zero
```

> If the skill is installed globally in `~/.config/opencode/skills/`, extending the table updates that shared copy and benefits future projects;
> if the target project vendors `.opencode/skills/camel-to-spring-mvc/`, update the project-local copy and note it in the commit.

Never stuff an unknown element into an unrelated entry just to make `--strict` pass — the risk rating will be wrong,
and review effort allocation for B/C items will miss it.

## 7. Version Differences (syntax details — do not use the wrong API)

| Dimension | Difference | Handling |
|---|---|---|
| Camel 2.x | `restConfiguration().component("servlet")`, old `AggregationStrategies` signatures | Target is MVC; do not keep Camel APIs — read by DSL semantics |
| Camel 3.x | `RouteBuilder.configure()` is still the main entry; `Exchange.getIn()` semantics unchanged | Same as above |
| Camel 4.x | `setVariable` introduced; `camel-main` config keys renamed | Treat `setVariable` as a local variable |
| Spring Boot 2.x | `javax.*`; `RestTemplate`; `WebMvcConfigurerAdapter` | Generate `javax.validation`, `RestTemplate` |
| Spring Boot 3.x | `jakarta.*`; `RestClient`; `@MockitoBean` | Generate `jakarta.validation`, `RestClient` |
| Java 8 | No `var`, no `record` | Do not generate records or `var` |
| Java 17+ | `record` usable for DTO copies and events | Only in newly added classes; never change original DTOs |

Base this on the versions detected in stage 0, **not on your own defaults**.

## 8. review.json Schema

```json
{
  "version": 1,
  "summary": "11 file pairs, 14 change blocks, 36 comments, 100% coverage. 3 errors must be fixed: lost compensation action, changed concurrency model, DLQ block disappeared.",
  "pairs": [
    {
      "camel": "src/main/java/com/acme/order/route/OrderRoute.java",
      "mvc": "src/main/java/com/acme/order/web/OrderController.java",
      "fileComment": "Both rest(\"/orders\") endpoints migrated; paths and verbs unchanged.",
      "items": [
        { "side": "old", "from": 31, "to": 35, "severity": "warn",
          "title": "Original logic returned 200 + empty body for unknown id",
          "comment": "Fact: the Camel version returned 200 even when find returned null. Impact: the MVC version returns 404; callers that treat 200 as success will misjudge. Suggestion: declare this in the API change log first, or keep 200." },
        { "side": "new", "from": 48, "to": 52, "severity": "error",
          "title": "Transaction boundary lost",
          "comment": "Fact: the original .transacted() covered create + notify. Impact: notify failures no longer roll back, producing dirty data. Suggestion: move @Transactional up to the orchestration method." }
      ]
    }
  ]
}
```

Rules:
- `side`: `old` = Camel-side line numbers, `new` = MVC-side line numbers (1-based, inclusive).
- One comment addresses one thing and must follow "Fact → Impact → Suggestion"; empty phrases like "consider optimizing" are forbidden.
- Every change block needs at least one comment; if it is fine, write `severity: ok` stating what was verified.
- `severity`: `error` (behavior not equivalent / data loss), `warn` (semantic drift needing confirmation), `info` (explanation), `ok` (verified).
- File-level notes go in `fileComment`.

## 9. Report Discipline

- Documentation, comments, and reports are written in English; code identifiers follow the original project's style.
- The report is a single self-contained file (no CDN, no external links) that can go straight into a PR or archive.
- Do not pad `ok` comments to hit the threshold. The script counts each severity and shows it in the header;
  **if the `ok` share looks too high, re-check yourself** — a file that is all `ok` usually means it was not really reviewed.
- `--repo-label` controls the repository name in the header; do not expose absolute paths.
- **Behavioral report**: every `KNOWN` entry must state "cause + blast radius" (how many cases are affected, who is impacted);
  phrases like "should have no impact" are forbidden. Commit `parity/baseline/*.trace.json`; do not gitignore it.
- **Never relax `normalize` or add new `known` entries to turn `--fail-on-diff` green.**
  Classify the difference first: normalize only representation differences, register only known deviations, and fix all behavioral differences in code.
- **`known` may only be written in `parity/cases.json`**; the script only honors registrations on the baseline side;
  `known` in the candidate trace is ignored with a warning. Register differences item by item by **field name**
  (e.g. `header:customertier`), never as a broad `header:*` — the script will not automatically classify
  "present in baseline, absent in candidate" headers as "Camel leaked an internal header", and
  contract headers such as `x-trace-id` must be reported when lost.
- **A failed recording does not count as parity.** `record` exit code 3 (network failure / `capture` found no value /
  unresolved `${var}`) means the trace is unusable; `diff` exits 2 immediately on `meta.failures > 0`
  or any case with `bodyKind: error`. **Never bypass with `|| true`**,
  and never commit failed traces into `parity/baseline/`.
- Both sides must use **the same** `cases.json`: the script compares `casesSha256` and exits 2 on mismatch.
