# camel-omnibus — Full-Feature Camel Sample Project

This is not a business system but a **converter input sample**: it spreads Camel entrypoints, EIPs, data formats, expressions, configuration, scheduling, transactions, and testing techniques across code that compiles and runs, to verify two things:

1. Whether the mapping table covers the elements real projects encounter;
2. Whether the conversion agent can still preserve "one route ↔ one Controller/Service" comparability on a complex project.

## Scale

| Metric | Value |
|---|---|
| Java files | 35 (plus 1 XML route file and 1 YAML config) |
| Routes | 66 |
| Distinct Camel elements detected | 85 |
| Mapping-table coverage | **100%** (no unregistered elements) |
| Risk distribution | A 44 · B 38 · C 3 |
| Tests | 8, `mvn test` all green |

Coverage is measured by `tools/camel_inventory.py` and stored in `.camel-migration/inventory.json`; the readable version is [`COVERAGE.md`](COVERAGE.md).

## What It Covers

### Entrypoints (from / REST)

| Type | Usage |
|---|---|
| REST DSL | `rest("/orders")` + GET / GET{id} / POST / PUT / DELETE, JSON binding, path params, query params, CORS |
| Servlet | `restConfiguration().component("servlet")`, mounted at `/api/*` |
| In-process | `direct:`, `seda:` (concurrent consumers) |
| Scheduling | `timer:` (period + delay), `quartz:` (cron expressions) |
| File | `file:` (move / moveFailed / readLock / include / noop) |
| Messaging | `jms:` (embedded Artemis broker, queue consumption + DLQ), `kafka:` (autoStartup=false, no broker bundled) |
| Database | `sql:` (queries + named-parameter inserts) |
| XML DSL | `src/main/resources/camel/legacy-routes.xml`, mixed with Java DSL |

### EIPs (50 kinds)

Orchestration: `choice/when/otherwise`, `split` (parallel + streaming), `aggregate` (completionSize + completionTimeout), `multicast`, `recipientList` (ignoreInvalidEndpoints), `filter`, `loop`, `resequence` (batch + timeout), `routingSlip`, `enrich`, `pollEnrich`, `wireTap`.

Reliability: `onException` (handled / redelivery / exponential backoff), `doTry/doCatch/doFinally`, `errorHandler(deadLetterChannel)`, `transacted`, `idempotentConsumer` (JDBC repository), `loadBalance(roundRobin)`, `throttle`, `timePeriodMillis`, `delay`, `onCompletion(modeBeforeConsumer)`, `interceptFrom`.

Other: `setHeader`, `setProperty`, `removeHeaders`, `convertBodyTo`, `setExchangePattern(InOnly)`, `stop`, `threads`, `streamCaching`, `autoStartup`, `startupOrder`, `routeGroup`, `controlbus`.

### Data Formats (5)

`json` (Jackson), `jaxb` (XML round-trip), `csv` (header-row filtering + line parsing), `gzipDeflater` + `base64` (compressed archive).

### Expressions (9)

`simple`, `header`, `body`, `constant`, `exchangeProperty`, `xpath`, `jsonpath`, `spel`, `method`.

### Configuration

`camel.*` in `application.yml`, `{{placeholder}}` property placeholders, `routeId`, `startupOrder`, `autoStartup`, `routeGroup`, `routeDescription`, `streamCaching`.

### Testing

`@SpringBootTest` + `TestRestTemplate` (REST contract), `ProducerTemplate` (direct entrypoints), a real embedded Artemis broker, H2 + `schema.sql`.

## Why It Is Written This Way

These conventions are themselves designed for convertibility so the result maps one-to-one:

| Convention | Reason |
|---|---|
| Every route has a stable `routeId` | Traceable after conversion via `@RouteRef("...")`; the report aligns by routeId |
| Business logic lives in beans; routes only orchestrate | Matches the natural Controller (orchestration) / Service (business) boundary |
| Validation failures use `choice` to return 400 rather than throwing | Throwing on an expected branch makes messaging entrypoints treat it as a system failure and redeliver; MVC equivalent is `ResponseEntity.badRequest()` |
| Only system failures use `onException` / DLQ | Aligns with Spring's `@ExceptionHandler` and retry-queue semantics |
| `wireTap` targets are read-only and do not modify body | Side channels must not affect the main path; `onCompletion` would similarly pollute response bodies and is flagged in code |
| External dependencies are embeddable (Artemis / H2); Kafka is explicitly disabled | `mvn test` depends on no external services |

## Running It

```bash
cd samples/camel-omnibus
mvn test                 # 8 tests, including REST contract and main pipeline
mvn spring-boot:run      # port 8080
```

```bash
# Create an order
curl -s -X POST http://localhost:8080/api/orders \
  -H 'Content-Type: application/json' \
  -d '{"customerId":"C-1","channel":"WEB","lines":[{"sku":"SKU-1","qty":2,"unitPrice":19.9}]}'

# Query / update status / delete
curl -s http://localhost:8080/api/orders/ORD-1001
curl -s -X PUT http://localhost:8080/api/orders/ORD-1001/status \
  -H 'Content-Type: application/json' -d '{"status":"PAID"}'
curl -s -X DELETE http://localhost:8080/api/orders/ORD-1001
```

File entrypoint: drop a CSV into `target/inbox/`; aggregation results are written to `target/outbox/`:

```csv
sku,qty,unitPrice
SKU-1,2,19.90
SKU-2,1,5.00
```

## Layout

```
src/main/java/com/acme/omnibus/
  route/
    RestOrderRoute.java        REST DSL + global exception mapping (→ Controller)
    OrderPipelineRoute.java    Validation / branching / parallelism / audit / notification (→ Service orchestration)
    ResilienceRoute.java       Transactions / idempotency / retries / dead letter / load balancing
    MessagingRoute.java        JMS + Kafka + SEDA
    FileIngestRoute.java       CSV ingestion + aggregation + disk output
    SchedulerRoute.java        timer / quartz / pollEnrich / resequence
    SqlRoute.java              SQL queries and writes
    HttpRoute.java             http / toD outbound calls
    FormatRoute.java           jaxb / gzip / base64 / string
    ExpressionRoute.java       xpath / jsonpath / spel / method
    CrossCuttingRoute.java     wireTap targets / audit / DLQ fallback
    LifecycleRoute.java        autoStartup / startupOrder / controlbus
  processor/                   Pure-compute Processors such as OrderValidator, CsvLineProcessor
  strategy/                    enrich / multicast aggregation strategies
  service/                     Pricing, inventory, notification, audit, payment gateway, shipments
src/main/resources/
  application.yml              camel.* and business configuration
  camel/legacy-routes.xml      XML DSL routes
  schema.sql                   H2 schema
```

## Intentionally Left Out

"Full" means covering **feature categories**, not pulling in all 300+ components. The following are class C during conversion (do not force-convert) or require external middleware, which would make the sample unrunnable:

| Element | Reason |
|---|---|
| `sftp` / `ftp` / `smb` | Requires a real file server; `file` already covers the same semantics |
| `jpa` / `mybatis` | Requires entity mapping and transaction boundaries; `sql` already covers data-access EIPs |
| `cxf` / `spring-ws` / `grpc` / `netty` | Different protocols; on the keep list (see mapping table §6) |
| `saga` / `claimCheck` / `dynamicRouter` | Class C; isolate behind port interfaces and strangle later |
| `circuitBreaker` | Requires resilience4j configuration; the sample expresses the same intent with `doTry/doCatch` + DLQ |

All of these have entries in the mapping table and are handled as "keep list" during conversion — no MVC code is generated.

## Using It to Validate the Converter

```bash
git tag camel-baseline          # tag the baseline before conversion
python3 tools/camel_inventory.py --repo . --out .camel-migration/inventory.json --strict
# Then let the camel-to-spring-mvc agent convert route by route following the route list
```

After conversion, rerun inventory: only the elements in the "intentionally left out" list should remain; anything else means leftovers.
