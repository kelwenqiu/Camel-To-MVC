# QA Review Guidelines (before vs after)

## Inputs

- `recordings/before/`, `recordings/after/`: Tape artifacts recorded with the same `parity-tests/cases/all.json`, the same stubs, and the same reset flow
- `parity-tests/cases/all.json`: the case set (`traceId` is the case id)
- `parity-tests/stubs/README.md`: environment setup, used to judge whether a difference comes from environment inconsistency
- `parity-tests/migration/camel-to-mvc.md`: migration mapping, used to judge which differences are "intentional changes"

## Comparison command

```bash
python3 .opencode/skills/camel-mvc-parity/scripts/compare_runs.py \
  --before recordings/before --after recordings/after \
  --cases parity-tests/cases/all.json \
  --config parity-tests/compare.json \
  --out parity-tests/qa/compare-report.md \
  --json-out parity-tests/qa/compare-report.json
```

Exit codes: 0 = IDENTICAL; 1 = differences found; 2 = argument/IO error.

Initial `compare.json` template (ignore only genuinely dynamic fields, and justify each rule in the file):

```json
{
  "ignoreHeaders": ["date", "content-length", "host", "connection", "keep-alive", "transfer-encoding",
                    "accept-encoding", "user-agent", "x-tape-trace-id", "upgrade", "http2-settings", "te"],
  "ignoreJsonPaths": ["$..createdAt", "$..updatedAt"],
  "ignoreSqlColumns": ["CREATED_AT"],
  "ignoreEventFields": ["seq", "timestamp", "durationMs", "traceId", "runId", "requestId"],
  "ignoreEventTypes": [],
  "normalizeText": [
    { "pattern": "\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?Z", "replacement": "<TIMESTAMP>" }
  ],
  "maxDiffsPerRequest": 50,
  "maxPreviewChars": 300
}
```

Rules:
- Never ignore business fields, an entire event type, a whole SQL statement, or an entire response body to "eliminate" a difference
- For every ignore rule added, state in the report why the value is dynamic and whether it could mask a real regression
- Whenever `compare.json` changes, rerun and save new `compare-report.*` files

## Difference categories for review

| Category | Meaning | Handling |
| --- | --- | --- |
| **Intentional change** | A difference explicitly required by the migration (e.g. a framework default change approved by the user) | List each one in the report with the migration document / requirement as evidence; verbal confirmation is not enough |
| **Regression / defect** | Unexpected change in business response, status code, error body, SQL result, outbound request, file content, or message content/order | Blocking item; send back to `camel-to-spring-mvc` to fix |
| **Environment / test noise** | Dynamic fields (time, UUID, auto-increment), stub mismatch, state not reset, port differences | Fix the environment or add minimal ignore rules and rerun; never use this to mask a regression |
| **Indeterminate** | Insufficient recording coverage (missing events, instrumentation inactive, MQ consumption not recorded) | Mark NEEDS_REVIEW; add instrumentation/cases and re-evaluate |

## Completeness checklist (as important as the diff)

1. `manifest.json`: `status` is `finished` for both before and after; `requestFiles` equals the number of enabled HTTP cases; no `capability` gaps
2. `verify_run.py` reports `verification passed`; `results.json` has no failed cases (skipped should be 0)
3. Cases file: unchanged between before and after (use `git diff -- parity-tests/cases`); no remaining `disabled: true` or `_draft`
4. Counts by event category: if `http-client`, `message`, `sql`, or `file` drops sharply or hits zero in after, the migration likely switched to a client/framework not covered by Tape instrumentation — even if responses match, this is an **unacceptable coverage gap**
5. `background.json`: are `backgroundEvents` counts and major categories similar between before and after? (Startup initialization and MQ consumer events live here; spot-check separately — MQ consumer case validation depends on it)
6. Unpaired requests: those in `ignoredNonCase` are noise such as health checks; those in `unpaired` must be explained (missed case, timeout, process exited early)
7. Stubs and reset: confirm both recordings used the same mappings and the same reset script; ports, profile, and launch parameters match (compare the `config` section of `manifest.json`)

## qa-report.md template

```markdown
# Camel → MVC Migration QA Report

## Verdict

- Verdict: PASS | FAIL | NEEDS_REVIEW
- One-line summary:
- Blocking item count:
- Comparison baseline: `recordings/before` → `recordings/after` (N cases)

## Scope and Evidence

| Item | before | after |
| --- | --- | --- |
| manifest.status | finished | finished |
| requestFiles | N | N |
| counts.http-server | .. | .. |
| counts.http-client | .. | .. |
| counts.sql | .. | .. |
| counts.file | .. | .. |
| counts.message | .. | .. |
| backgroundEvents | .. | .. |

- Case file: `parity-tests/cases/all.json` (sha256 / git diff: unchanged)
- Stubs: `parity-tests/stubs/` (unchanged)
- Comparison report: `parity-tests/qa/compare-report.md`
- Migration mapping: `parity-tests/migration/camel-to-mvc.md`

## Difference Details and Attribution

| # | traceId / case | Field path | before | after | Category | Rationale / Suggestion |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `post-orders-happy` | `http.response.body.status` | `CREATED` | `CONFIRMED` | Regression | Contradicts migration mapping; needs a fix |

## Coverage and Completeness Findings

- Uncovered entry points / MQ consumers:
- Instrumentation gaps (abnormal event category counts):
- Ignored dynamic fields and rationale:
- background.json spot-check results:

## Blocking Items (fix and rerun)

1. `post-orders-happy`: response `status` changed from `CREATED` to `CONFIRMED` — traced to a branch difference in `OrderService`; fix and re-record after

## Residual Risks and Recommendations

- Uncovered error paths / concurrency scenarios:
- Risk of stub drift from the real downstream:
- Items to verify in a deployed environment (real DB/MQ/downstream):

## Reproduction Commands

```bash
./parity-tests/stubs/reset.sh
...
python3 .opencode/skills/camel-mvc-parity/scripts/compare_runs.py --before recordings/before --after recordings/after \
  --cases parity-tests/cases/all.json --config parity-tests/compare.json \
  --out parity-tests/qa/compare-report.md --json-out parity-tests/qa/compare-report.json
```
```

## Verdict criteria

- **PASS**: the comparison is IDENTICAL; or every difference is attributed item by item to an approved intentional change with evidence, all completeness checks pass, and there are no coverage gaps.
- **FAIL**: regression differences exist, cases failed, cases are unpaired, recordings are incomplete, or cases/stubs were modified.
- **NEEDS_REVIEW**: differences cannot be attributed, instrumentation gaps prevent a judgment, or an intentional change needs user confirmation.
- The QA agent writes only under `parity-tests/qa/**`; it does not modify business code, cases, or stubs.
