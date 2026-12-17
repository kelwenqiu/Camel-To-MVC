# Making an Existing Camel Project Recordable: Prerequisites and Checklist

Bottom line first: **in the vast majority of cases, zero lines of business code need to change.** What changes is the "runtime environment" and "configuration",
not "behavior". Black-box comparison requires the system under test to stay as-is — once you alter semantics to make it easier to test,
the recorded baseline is no longer "the real behavior before migration", and comparison loses its meaning.

Decision order: can it start → can it be called from outside → do two rounds return the same result. Pass all three, zero changes.

---

## 1. Five-Minute Self-Check

```bash
# 1. Builds and starts
mvn -q -DskipTests package && java -jar target/app.jar

# 2. A real endpoint responds on a fixed port
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8080/api/orders

# 3. Two restarts return the same response for the same request (ignoring time/ID)
curl -s http://localhost:8080/api/orders/NOPE > /tmp/a.json
# restart the service
curl -s http://localhost:8080/api/orders/NOPE > /tmp/b.json
diff /tmp/a.json /tmp/b.json && echo "deterministic OK"

# 4. No unreachable external middleware
grep -rn "amqp://\|kafka:\|jdbc:oracle\|jdbc:mysql\|http://" src/main/resources | head
```

All four pass → run `record` directly, change nothing. If one fails, handle it per the three categories below.

---

## 2. Three Categories of Change (increasing invasiveness)

### A. Configuration layer (edit `application-*.yml` / environment variables; leave Java alone)

| Item | How to change | Consequence if not changed |
|---|---|---|
| Port / context-path | Fix `server.port` + `camel.servlet.mapping.context-path` | The `base` in cases changes every time; not reusable |
| Data source | Point at a resettable database (H2 mem / container rebuilt per round) | Second round sees different data; baseline invalid |
| Embedded broker | `spring.artemis.mode: embedded` or Testcontainers | Depends on external MQ; flaky environment |
| MQ routes without a broker | `autoStartup(false)` | Endless reconnect on startup; log spam and slow boot |
| File directories | Point at temp directories under `target/`, cleared each round | Leftover files from the previous round are treated as new input |
| External HTTP dependencies | Point at a local stub (WireMock), matching ports and config | Depends on third-party availability, possibly paid or rate-limited |
| Authentication | Disable or use a fixed token in the test profile | Every request needs a fresh token; cases become unwritable |
| Scheduled jobs | Lengthen `period` so they do not interfere with cases (or disable in the profile) | Data mutated by jobs while cases run |
| Readiness probe | Add `actuator/health` | Only able to sleep and guess whether the service is up |

### B. Test support layer (additions, no change to existing logic)

| Item | Description |
|---|---|
| `application-parity.yml` | Profile dedicated to recording: embedded dependencies, fixed port, auth disabled, scheduling disabled |
| Data initialization script | Each round `TRUNCATE ... RESTART IDENTITY` or rebuild the schema so IDs start from the same value |
| (Optional) `POST /__reset` | Exposed only in the test profile; faster than a restart; **never register it in the production profile** |
| Readiness script | `until curl -f .../actuator/health; do sleep 1; done` instead of a fixed sleep |

### C. Code layer (avoid if possible)

Only two situations justify touching code:

1. **Routes cannot start at all** (a hard dependency's middleware does not exist in the test environment). Extract the dependency behind a replaceable
   implementation, or use `@ConditionalOnProperty` to swap in a no-op / in-memory implementation under the parity profile.
2. **4xx response bodies are empty**, so only status codes can be compared and message differences cannot. If truly needed, add structured error bodies
   in `onException` — but this **changes the external contract**, so it must be registered and only take effect in the parity profile.

Change nothing else. In particular, do not alter route structure "to make testing easier" (e.g. turning a `direct:` sub-route into a REST endpoint) —
that would make the baseline cover a path that does not exist in production.

---

## 3. Never Change These

These are **exactly the subjects of comparison**; changing them means changing the ruler too:

- ID generation rules (`ORD-1001` → `1`, auto-increment stride, prefixes)
- Error messages (`order not found: X` → `Order X not found`)
- Status codes (204 → 200, 400 → 422)
- Collection order (insertion order → lexicographic order)
- Time/amount formats (`39.80` → `39.8` can be normalized, but **do not** change `setScale` in code)
- Field names, whether nulls are emitted

If a value looks "hard to compare", ask first: is it a **representation difference** (solve with normalization) or a **behavioral difference** (preserve it verbatim and let the report expose it)?

---

## 4. Projects That Will Not Start: Build a Minimal Runnable Environment First

This is a hard prerequisite; there is no way around it. Order:

1. Use the `parity` profile to replace all external dependencies with local equivalents (H2 / embedded Artemis / WireMock).
2. If it still will not start, set `autoStartup(false)` one by one to get the service up, then re-enable routes one at a time to see which are truly needed.
3. Record "which routes did not start in the parity environment" in the uncovered list of `parity/README.md` —
   **these are the real blind spots of this migration**, not something to gloss over.

---

## 5. Reference: What `samples/camel-omnibus` Already Has

| Condition | Current state |
|---|---|
| Fixed port + context-path | `server.port: 8080`, `camel.servlet.mapping.context-path: /api/*` |
| Resettable data | H2 in-memory DB + in-memory repository; empty on restart; IDs restart at 1000 |
| Embedded broker | `spring.artemis.mode: embedded`; no external dependency |
| MQ without a broker | Kafka route `autoStartup(false)` |
| File directories | `target/inbox` / `target/outbox`, cleared by `mvn clean` |
| Scheduled jobs | Period 60s + initial delay 40s; short recordings do not trigger them |
| External HTTP | `omnibus.rates.host: localhost:9090`, used only by `direct:fetchRates`; REST cases do not touch it |

That is why it achieves **zero-change recording** — and why it serves as the sample.
Real projects typically get stuck on "authentication", "external dependencies", and "IDs from the database"; handle them with categories A/B in §2.
