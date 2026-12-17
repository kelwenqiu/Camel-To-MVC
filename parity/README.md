# parity/ — Behavior Baseline

This directory answers one question: **after migrating to MVC, has external behavior changed?**

- `cases.json` — case set (the same file runs against both sides)
- `baseline/camel.trace.json` — recorded results from Camel 4.4.1 (baseline, committed)
- `candidate/mvc.trace.json` — replay results from `samples/mvc-parity-slice`
- `entrypoints.json` — entrypoint inventory (`scan` output, used as the coverage denominator)
- `parity-report.html` — comparison report

## How to Reproduce

```bash
# 1) Start the baseline (clean state)
cd samples/camel-omnibus && mvn -q -DskipTests package
java -jar target/camel-omnibus-1.0.0.jar            # :8080, context-path=/api

# 2) Record the baseline
python3 tools/camel_parity.py record --cases parity/cases.json \
  --base http://localhost:8080/api --label "camel 4.4.1" \
  --out parity/baseline/camel.trace.json

# 3) Start the candidate
cd samples/mvc-parity-slice && mvn -q -DskipTests package
java -jar target/mvc-parity-slice-1.0.0.jar         # :8081

# 4) Replay and compare
python3 tools/camel_parity.py record --cases parity/cases.json \
  --base http://localhost:8081/api --label "spring mvc" \
  --out parity/candidate/mvc.trace.json
python3 tools/camel_parity.py diff \
  --baseline parity/baseline/camel.trace.json \
  --candidate parity/candidate/mvc.trace.json \
  --out parity/parity-report.html --fail-on-diff
```

Key point: **both sides start from an empty database**. The in-memory repository's ID sequence starts at 1000 and becomes 1002 on the second run — you must restart the service to reproduce the same baseline.

## Coverage

`scan` result: 62 entrypoints, 10 external, of which 6 are black-box drivable (http 1 / jms 3 / file 2).

| Entrypoint | Type | Covered here? | Notes |
|---|---|---|---|
| `rest:/orders` (5 verbs) | http | ✅ 16 cases | Covers all branches and state transitions: 201/400×3/200/404×3/204 |
| `jms:queue:ORDER_IN` | jms | ❌ | Requires an Artemis client; recommended: drive with `jmsTemplate.convertAndSend` and assert on outbound `ORDER_EVENTS` messages |
| `jms:queue:PAYMENT_DLQ` | jms | ❌ | Logging only, no observable output; would require log assertions |
| `file:target/inbox` | file | ❌ | Directly drivable: drop a file → wait for `target/outbox` → compare content; not done in this slice |
| `timer:heartbeat` / `timer:orderStats` | timer | ❌ | 60s period; alternative: shorten to 1s in a test profile, or extract the Service and call it directly |
| `quartz:nightlySettlement` | quartz | ❌ | Cron-triggered; same as above |
| `kafka:omnibus.orders` | kafka | ❌ | `autoStartup(false)`; the sample project bundles no broker. Production needs Testcontainers |
| 52 `direct:` sub-routes | internal | ❌ (not black-box) | Covered end-to-end indirectly via upstream REST/JMS entrypoints; branch logic is covered by unit tests |

**Report the conclusion honestly**: the 16 cases cover all branches of the HTTP entrypoint, but only 1/6 of drivable entrypoints. That ratio is far more meaningful than "16 cases all green".

## Known Deviations (8 registered, hit by 14 cases)

| Type | Registered field | Verdict | Reason |
|---|---|---|---|
| Camel header leakage | `header:id` · `header:invalid` · `header:ordertotal` · `header:customertier` · `header:reason` · `header:status` | **Accepted** | Camel writes all Exchange headers as HTTP headers; MVC does not expose internal headers, which is a tightening of the external contract. **Prerequisite: confirm no gateway or downstream script reads these headers** (confirmed for this project: the gateway reads only response bodies) |
| String body double-encoding | `body.encoding` | **Accepted and fixed** | Under `bindingMode=json`, Camel REST serializes String bodies once more, requiring callers to `JSON.parse` twice; MVC emits a standard object. **Frontend must be notified to update parsing** |
| 204 carries Content-Type | `header:content-type` (only `rest-delete-204`) | **Accepted** | Spring's `noContent()` omits the header; semantically equivalent |

These 8 entries register their reasons **by individual field name** under `known` in `cases.json`, so the report shows them as `KNOWN` rather than `DIFF`.

> Earlier versions would **automatically** classify a "present on baseline, absent on candidate" header as "Camel leaking internal headers".
> That is removed: `customerTier` is an internal leak while `x-trace-id` is an external contract, and the script cannot tell them apart;
> auto-accepting would hide genuine header loss. Each field must now be registered explicitly.
> Likewise, `known` entries carried by the candidate (MVC) trace are ignored — the reviewed side cannot define what counts as an acceptable difference.

## Current Results

```
Cases 16: pass 2 / known 14 / diff 0 / one-sided 0
By dimension: HTTP status 16/16 · Body semantics 16/16 · Body encoding 9/16 · Header contract 2/16
```

- **HTTP status and body semantics are 100% in parity** — migration did not change business behavior.
- Body encoding differs on 7 cases — all are the double-encoding described above, already registered.
- Headers differ on 14 cases — all are header leakage, already registered.

Strict parity rate is only 12.5%, and that number **should not be hidden**: it accurately reflects the fact that "Camel exposed internal implementation details as external contracts". One of the values of migration is tightening that contract, but the tightening must be visible and confirmed, not quietly smoothed over.
