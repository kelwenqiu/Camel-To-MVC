# Behavioral Parity Verification: Record · Replay · Compare

The biggest migration risk is not "it does not compile" — it is **it compiles, the tests pass, and behavior changes in production**.
A status code changing from 204 to 200, one word changed in a 400 message, an ID changing from `ORD-1001` to `1`,
or a list reordering from insertion order to lexicographic order — none of these turns a unit test red, but all of them break downstream consumers.

This document defines an executable approach: **before changing code, record the inputs and outputs of the existing system;
after the change, run the same inputs again and compare field by field**. Industry calls this Golden Master / Approval Testing;
it is the best-value insurance policy in legacy system rewrites.

Companion tool: `tools/camel_parity.py` (three subcommands `scan` / `record` / `diff`, depending only on `requests`).

---

## 1. What "Behavioral Parity" Actually Means

No hand-waving — just four layers, in priority order:

| Layer | Contents | How it is judged | Consequence of mismatch |
|---|---|---|---|
| **Contract layer** | Status code, Content-Type, response body structure | Exact comparison | Callers fail immediately |
| **Semantic layer** | Business field values, error messages, collection order | JSON semantic comparison (ignores whitespace / field order / numeric representation) | Wrong UI, reconciliation errors |
| **Transport layer** | Response headers, charset, chunking | Allowlist comparison | Usually an implementation detail; occasionally relied on by gateways |
| **Side-effect layer** | DB writes, messages, files, audit logs | **Invisible to black-box testing**; requires separate assertions | Most insidious; often discovered days after release |

Black-box testing covers only the first two layers plus part of the transport layer. **Never equate "black-box green" with "migration correct"** —
it only proves "identical from the outside". Side effects need other means (see §6).

---

## 2. Observable Surface: Which Entry Points Can Be Driven Black-Box

Camel entry points fall into three categories; only the first can be driven black-box:

```
Externally drivable   servlet / rest / jms / kafka / file / ftp      → send requests from outside the process, inspect responses
In-process            direct / seda / vm                            → in-process calls only; not black-box
Non-deterministic     timer / quartz / cron                          → clock-dependent; requires time advancement or changes
```

The `scan` subcommand inventories and classifies them automatically:

```bash
python3 tools/camel_parity.py scan --project . --out parity/entrypoints.json
# 62 entry points: 10 external / 52 internal
# Directly drivable black-box: 6 (file=2, http=1, jms=3)
# Not directly drivable: 4 (need clock/external middleware)
```

`drivable` in the output is the **denominator of black-box coverage**. This number belongs in the report —
"16 cases cover 6 of 6 drivable entry points" is meaningful; "16 cases" alone is not.

> `direct:` routes are not untestable — they just cannot be tested **black-box**. They need contract tests
> (calling the Service directly) or indirect coverage through end-to-end cases on upstream entry points.

---

## 3. Five Steps

### Step 1 · Inventory entry points (`scan`)

Know the denominator first. Record a reason for every `notDrivable` entry point and add it to `parity/README.md`.

### Step 2 · Design the case set (`cases.json`)

At least one case per endpoint; **error paths count as much as success paths**. Cases are JSON; field meanings:

| Field | Purpose |
|---|---|
| `request.method/path/body/headers` | The request. `path` may reference previously captured values via `${var}` |
| `capture` | Extract variables from the response for later cases (`$.id`, `header:Location`, `$status`) |
| `routeId` | Which Camel route it corresponds to; the report aggregates by it and it links to mapping.json |
| `description` | What the case verifies. If you cannot state it clearly, do not add the case |

**Order is semantics.** Real calls are stateful: create → query → update → delete → query again.
Order the cases accordingly and chain them with `capture`; do not create fresh data in every case,
or bugs like "state not persisted" or "deleted record still queryable" will never be caught.

Counter-example (common but ineffective):

```json
{ "id": "create", "request": { "method": "POST", "path": "/orders", "body": {...} } },
{ "id": "get",    "request": { "method": "GET",  "path": "/orders/ORD-1001" } }
```

The second case hard-codes `ORD-1001`. If the ID generation rule changes after migration (e.g. database auto-increment),
both fail at once and you cannot tell whether "the ID rule changed" or "the query broke".
The right approach is `capture` + `${orderId}` so an ID rule change affects only the first case.

### Step 3 · Record the baseline (`record`, on **unmodified** code)

```bash
python3 tools/camel_parity.py record --cases parity/cases.json \
  --base http://localhost:8080 --label "camel-baseline" \
  --out parity/baseline/camel.trace.json
```

Three rules:

1. **Start from a clean state.** In-memory databases, auto-increment sequences, and caches must be at their initial values.
   Run the same service twice in a row and the second round starts IDs at 1002 — the baseline is immediately invalid.
2. **Commit the baseline with the code.** `parity/baseline/*.trace.json` goes into git, not a temp directory.
   When someone asks six months later "what did this 400 return back then", the answer is in the repository.
3. **Verify the cases are stable first**: `record` twice → `diff` against itself → must be 0 differences.
   Any difference means the cases depend on time/randomness/concurrency order; stabilize the cases before migrating.

### Step 4 · Change the code, then replay (`record`, candidate side)

**Same `cases.json`, same order, same clean-state startup**.
Any difference makes the comparison untrustworthy.

### Step 5 · Compare (`diff`)

```bash
python3 tools/camel_parity.py diff \
  --baseline parity/baseline/camel.trace.json \
  --candidate parity/candidate/mvc.trace.json \
  --out docs/parity-report.html --fail-on-diff
```

Three outputs: console summary, `parity-report.html` (expandable side-by-side full text with line-level diff),
and `parity-report.json` (for CI or further analysis).

---

## 4. Three-Tier Verdicts: Only Three Kinds of Differences, Each Handled Differently

A binary "pass/fail" comparison either produces constant false alarms or invites relaxing rules to turn green.
The tool classifies differences by nature into three tiers:

### A. Representation differences → absorbed by **normalization rules**

Different spellings of the same semantics: `39.80` vs `39.8`, `[ ]` vs `[]`, field order, time format, UUIDs.
Handling: write them into `cases.json`'s `normalize`; **keep rules narrow**.

```json
"normalize": { "body": [["ORD-\\d+", "ORD-{seq}"]] }
```

Narrow means replacing only parts known to be meaningless. `ORD-\d+ → ORD-{seq}` is reasonable;
`\d+ → {n}` would swallow "the amount was miscalculated" as well.

### B. Known deviations → **register the reason per field name**, not by relaxing rules

Real migrations always contain differences you **decide to accept**. The typical one (measured in this repository):

```json
"known": [
  { "case": "*", "field": "header:ordertotal",
    "reason": "Camel wrote exchange headers into the HTTP response; MVC does not leak internal headers. Confirmed the gateway and frontend read only the response body; nothing depends on this header. Affects 3 cases." }
]
```

Three hard rules:

1. **They may only be registered in `parity/cases.json`**. The script only reads `known` on the baseline side;
   `known` in the candidate (MVC) trace is ignored with a warning — the party under review cannot define
   what counts as an "acceptable difference".
2. **Register by field name**, never with wildcards like `header:*`.
   The script does **not** automatically classify "present in baseline, absent in candidate" headers as "Camel leaked an internal header":
   `customerTier` is an internal leak, while `x-trace-id` / `x-rate-limit-remaining` are external contracts.
   The script cannot tell them apart, so you must take a position on each one.
3. **State "why it is acceptable" and "who might be affected"**. "Should have no impact" is not a reason.
   Such differences get their own `KNOWN` tier in the report; they do not fail the run, but the blast radius is shown (14/16 cases)
   so reviewers can judge whether that scope is acceptable.

`case` supports `fnmatch` wildcards (`*` means all cases) and `field` does too,
but **use wildcards sparingly**: they can mask a real difference on a specific case across a whole category.

### C. Behavioral differences → must be fixed in code

Different status code, different business field value, different error message, a field that should exist is gone.
**Never** eliminate these by adding normalization rules or `known` entries.
They appear as `DIFF` in the report, and `--fail-on-diff` turns CI red.

> The test is simple: **would a business stakeholder who does not read code say "that is not acceptable"?**
> If yes, it is category C.

---

## 5. High-Frequency Camel → MVC Differences (measured list)

These come from running the tool on real samples, ordered by frequency:

| # | Symptom | Cause | Category |
|---|---|---|---|
| 1 | Extra response headers `invalid` / `orderTotal` / `customerTier` / `id` | Camel writes all Exchange headers as HTTP headers | B (contract tightening) |
| 2 | Error body is `"{\"error\":\"...\"}"` (a quoted string) | Under `bindingMode=json` the String body gets serialized twice | B (fix) or A (if compatibility is mandatory) |
| 3 | `204` still carries `Content-Type: application/json` | Camel does not clean headers on empty responses | B |
| 4 | BigDecimal `39.80` vs `39.8` | Different scale handling during serialization | A |
| 5 | `[ ]` vs `[]` | Different prettyPrint setting | A |
| 6 | 404 message `order not found: X` vs `Order X not found` | Message "improved" in passing during migration | **C** |
| 7 | ID changes from `ORD-1001` to `1` | Switched ID generation strategy (database auto-increment) | **C** (downstream may route by prefix) |
| 8 | List order changed | Camel used HashMap; MVC sorted | **C** (if callers depend on order) |

The first 5 can be handled with normalization or `known`; **the last 3 must be fixed in code**.
Copy this list into the project's `parity/README.md` and annotate each item for the project.

---

## 6. Closing the Gaps Black-Box Testing Cannot See

| Scenario | Visible black-box? | Alternative |
|---|---|---|
| `direct:` sub-routes | No | Contract tests against the Service; or end-to-end coverage via upstream entry points only |
| Message production (`to("jms:...")`) | Indirectly (via consumer) | Consumer-side assertions + message header assertions; Testcontainers |
| Database writes | No | Read back through query APIs (this repository reads back via GET to verify PUT took effect) |
| Transaction rollback | No | Force a failure, then read back to confirm nothing was written |
| Scheduled jobs | No (unless you wait) | Extract a Service and call it directly; or shorten the period to 1s |
| Audit logs / metrics | No | Log assertions, Micrometer assertions |

Principle: **every "invisible black-box" item needs an explicit alternative assertion** written into `parity/README.md`.
If you cannot name an alternative, that is a real migration risk — call it out in the report; do not hide it.

---

## 7. CI Integration: Two Phases

```yaml
# 1) Before conversion (run once on the baseline branch; commit the artifacts)
- run: mvn -q -DskipTests package && java -jar target/app.jar &
- run: python3 tools/camel_parity.py record --cases parity/cases.json \
         --base http://localhost:8080 --label camel --out parity/baseline/camel.trace.json

# 2) On every PR (candidate replay + comparison; unexplained differences fail)
- run: mvn -q -DskipTests package && java -jar target/app-mvc.jar &
- run: python3 tools/camel_parity.py record --cases parity/cases.json \
         --base http://localhost:8081 --label mvc --out parity/candidate/mvc.trace.json
- run: python3 tools/camel_parity.py diff \
         --baseline parity/baseline/camel.trace.json \
         --candidate parity/candidate/mvc.trace.json \
         --out docs/parity-report.html --fail-on-diff
- uses: actions/upload-artifact@v4
  with: { name: parity-report, path: docs/parity-report.html }
```

Note: `diff`'s exit code considers only "unexplained differences + missing on one side"; `KNOWN` does not fail the run.

But the following conditions are **rejected before comparison** (exit code 2), because their conclusions would be meaningless:

| Condition | Why it cannot be compared |
|---|---|
| `casesSha256` differs between sides | Not the same case set; not the same batch of requests |
| `meta.failures > 0` on either side | Network failures or unresolved `capture` during recording |
| Any case has `bodyKind: error` | Neither side got a response; "both failed the same way" would be judged identical |
| The candidate side carries its own `known` | Ignored with a warning; does not participate in the verdict |

`record` exit code 3 means the recording itself is dirty (network failure / `capture` found no value /
unresolved `${var}`). **Do not commit such traces into `parity/baseline/`**, and do not bypass with `|| true`.
That is what keeps CI sustainable — otherwise the team sets the whole job to `continue-on-error` in week one.

---

## 8. Common Misconceptions

1. **"We have unit tests; no need for a recorded baseline."** Unit tests assert the behavior you think you have; the baseline records actual behavior.
   Where the two disagree is usually where the bugs hide.
2. **Different environments on the two sides** (different database contents, time zones, Camel versions).
   Environment differences get misread as behavioral differences and everything becomes noise.
3. **Relaxing `normalize` to turn the report green.** This is the most dangerous move: it disables the very ability to detect differences.
   Once rules are relaxed, you can no longer tell whether things are truly identical or simply swallowed.
4. **Testing only the happy path.** 80% of migration incidents live on error branches: 404 messages, 400 fields, 409 retry semantics.
5. **Changing code before recording a baseline.** Afterwards, reconstructing "what the old behavior was" means guessing from git history — far too late.
