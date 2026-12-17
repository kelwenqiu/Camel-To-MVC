# Tape: A Local Record-Only Behavior Recording Agent

Tape is a Java Agent (`-javaagent`) that launches your application locally (especially Spring Boot) while you run API tests, and **records every API's inputs and all side-effect outputs to disk**:

- Inbound API requests / responses (`http-server`)
- Outbound HTTP calls (`http-client`)
- Database SQL and result sets (`sql`)
- File reads and writes (`file`)
- Messages / events (`message`: Spring events, Kafka, RabbitMQ, and custom integration points)

The agent only **records** — it does not assert, compare, replay, or interfere with business logic. The output is structured JSONL + blob files, easy to inspect manually or consume with other tools.

---

## Layout

```
tape-agent/
├── tape-runtime/    Zero-dependency runtime (bootstrap-loaded): config, event persistence, blobs, trace context
├── tape-agent/      Java Agent entry point, ByteBuddy instrumentation, JDBC proxies, framework adapters
├── examples/
│   └── sample-springboot/   Spring Boot 3.3.5 sample (HTTP + RestTemplate + H2 + files + domain events)
├── scripts/demo.sh   Recording demo script
└── docs/design.md    Implementation design and extension guide
```

## Build

Requires JDK 17+ and Maven 3.9+.

```bash
cd tape-agent
mvn -q package          # produces tape-agent/target/tape-agent.jar
mvn test                # runs runtime unit tests (persistence, redaction, blobs, messages)
```

## Quick Demo

```bash
./scripts/demo.sh          # builds the agent and sample app on first run
./scripts/demo.sh --build  # force a rebuild
```

The script launches the sample application with the agent, runs 7 API requests (get product, create two orders, get order, read confirmation files, RestClient outbound call), then writes the recordings to `recordings/baseline/` (one formatted JSON per request under `requests/*.json`, plus `background.json`, `blobs/`, and `manifest.json`) and prints a summary. A complete sample recording is checked into the repository.

## Usage

### 1. Launch the Application with the Agent

```bash
java -javaagent:/abs/path/tape-agent.jar=@/abs/path/tape.properties \
     -Dtape.dir=/abs/path/runs \
     -Dtape.run=my-run \
     -Dtape.fileRoot=/abs/path/app-files \
     -jar target/app.jar
```

Agent options can be supplied in three ways (later sources override earlier ones; `-Dtape.*` has the highest precedence):

- `key=value,key=value` (e.g. `-javaagent:tape-agent.jar=dir=./runs,run=before,jdbc=true`)
- `@/abs/path/tape.properties` (properties file; keys without the `tape.` prefix)
- `-Dtape.<key>=<value>` system properties

### 2. Configuration

| Key | Default | Description |
| --- | --- | --- |
| `dir` | `./tape-runs` | Output root directory; each launch creates a `<run>` subdirectory |
| `run` | timestamp | Run name; if the directory exists, `-2`, `-3`, etc. are appended |
| `enabled` | `true` | Master switch; when `false`, no instrumentation is installed |
| `httpServer` | `true` | Record inbound HTTP (Spring MVC `DispatcherServlet`) |
| `httpClient` | `true` | Record outbound HTTP (`RestTemplate`) |
| `jdbc` | `true` | Record JDBC SQL, parameters, and result sets |
| `file` | `true` | Record file reads and writes |
| `message` | `true` | Record messages/events (Spring events, Kafka, RabbitMQ) |
| `maxInlineBytes` | `262144` | Bodies/file contents/message payloads above this size go to `blobs/<sha256>.bin`; events keep only `*Ref` and hash |
| `maxSqlRows` | `10000` | Maximum rows recorded per query; beyond this `rowsTruncated=true` |
| `fileRoot` | empty (all) | Record file operations only under this directory, with paths made relative (strongly recommended to avoid JDK/temp-file noise) |
| `redactHeaders` | `authorization,cookie,set-cookie,proxy-authorization` | Headers whose values are replaced with `<redacted>` (case-insensitive; also applies to message headers) |
| `excludePaths` | empty | Comma-separated regexes of inbound request paths to skip (e.g. `^/actuator(/.*)?$`) |
| `debug` | `false` | Print ByteBuddy transformation logs and internal error stack traces |

### 3. Recorded Artifacts

**One JSON file per request**, pretty-printed (2-space indentation) for easy reading and diffing:

```
runs/my-run/
├── manifest.json                Run metadata, config, status (running / finished), counts, layout notes
├── requests/
│   ├── 0022-POST-api-orders.json     One file per inbound HTTP request (filename = seq-method-path slug)
│   ├── 0025-GET-api-orders-1.json
│   └── ...
├── background.json              Events not attributable to an inbound request (startup SQL, scheduled jobs, traceless file/message events, etc.)
└── blobs/<sha256>.bin           Raw bodies / file contents / message payloads above maxInlineBytes
```

Structure of each `requests/*.json` (formatted):

```json
{
  "runId": "baseline",
  "requestId": "0022-POST-api-orders",
  "traceId": "demo-2",
  "timestamp": "2026-12-16T08:35:18.763233816Z",
  "durationMs": 192,
  "request": {
    "method": "POST",
    "path": "/api/orders",
    "query": null,
    "headers": { "content-type": "application/json" },
    "bodyEncoding": "text",
    "bodySize": 44,
    "bodySha256": "...",
    "body": "{\"customer\":\"alice\",\"sku\":\"SKU-001\",\"qty\":2}",
    "bodyTruncated": false,
    "bodyRef": null
  },
  "response": {
    "status": 201,
    "headers": { "content-type": "application/json" },
    "bodyEncoding": "text",
    "bodySize": 136,
    "bodySha256": "...",
    "body": "{\"id\":1,...}",
    "bodyTruncated": false,
    "bodyRef": null,
    "error": null
  },
  "events": [
    { "seq": 17, "type": "sql", "timestamp": "...", "durationMs": 0, "operation": "query", "sql": "...", "params": ["SKU-001"], "rows": [...] },
    { "seq": 18, "type": "http_client", "timestamp": "...", "request": {...}, "response": {...} },
    { "seq": 19, "type": "sql", "timestamp": "...", "operation": "update", "sql": "...", "params": [...] },
    { "seq": 20, "type": "file", "timestamp": "...", "operation": "write", "path": "out/order-1.txt", "content": "..." },
    { "seq": 21, "type": "message", "timestamp": "...", "channel": "spring-event", "operation": "publish", "target": "io.tape.sample.OrderCreatedEvent", "payload": "..." }
  ]
}
```

- `request` / `response` are the API's input and output; `events` are all side-effect events within that request in `seq` order (`sql` / `http_client` / `file` / `message`).
- Each request file is rewritten immediately when an event occurs (write `.tmp`, then atomic replace), so completed events survive an abnormal process exit; `background.json` has the shape `{"runId": "...", "events": [...]}`.
- `manifest.json` records `requestFiles` (request count), `backgroundEvents` (background event count), `counts` (total events per category), and `layout` notes.
- Common payload fields: `body*` / `content*` / `payload*` hold inline content (UTF-8 text or base64), `*Encoding`, `*Size`, `*Sha256`, `*Truncated`, `*Ref`.
- Header names are lowercased; values matching `redactHeaders` are replaced with `<redacted>` (applies to HTTP request/response and message headers).

**Trace correlation**: an inbound request reads the `X-Tape-Trace-Id` header (generating one if absent) and propagates it via ThreadLocal to outbound HTTP, SQL, file, and message events within that request thread; outbound `RestTemplate` forwards the trace header downstream. Events without an inbound trace (e.g. at startup) go to `background.json`. Every inbound request gets a trace even if the header is missing, guaranteeing one file per request.

### 4. Recorded Message Types

| Channel | Interception point | Description |
| --- | --- | --- |
| `spring-event` | `AbstractApplicationContext#publishEvent(Object, ResolvableType)` | In-process Spring events; `target` is the event class name, `payload` is the event's `toString()` (`OrderCreatedEvent` in the sample app is recorded this way) |
| `kafka` | Spring Kafka `KafkaTemplate#doSend(ProducerRecord)` | Records topic, partition, key, headers, value; exceptions in async send failure callbacks are not captured here |
| `rabbitmq` | Spring AMQP `RabbitTemplate#doSend(String, String, Message, CorrelationData)` | Records exchange, routingKey, message headers, content-type, body |

Other messaging middleware (JMS, MQ, mail, etc.) can integrate directly by calling the runtime's public API from business code or your own agent (see "Custom Events" below).

### 5. Custom Events

`TapeRuntime.recordMessage` is a public API (visible to the bootstrap classloader) and can be called directly from application code or custom Advice:

```java
TapeRuntime.recordMessage(
    TapeRuntime.currentTraceId(),      // traceId
    System.nanoTime(),                  // start time (for durationMs)
    "jms",                              // channel
    "send",                             // operation
    "queue:orders",                     // target
    Map.of("correlation-id", "abc"),    // headers (redacted automatically)
    "application/json",                 // contentType
    payloadBytes,                       // byte[], may be null
    null);                              // error (exception message, null on success)
```

If the application does not depend on `tape-runtime`, it can call the method reflectively, or you can extend `TapeInstrumentation` with a new Advice (steps in `docs/design.md`).

## Sample Application

`examples/sample-springboot` is a minimal Spring Boot application whose order flow exercises all five event categories:

- `GET /api/products/{sku}` → H2 query
- `POST /api/orders` → validate → look up product → call internal "third-party pricing service" (`/quote`) via `RestTemplate` → insert order → write confirmation file with `Files.writeString` → publish `OrderCreatedEvent`
- `POST /api/echo` → POST to internal "third-party" `/echo` via Spring 6 `RestClient`, demonstrating RestClient request/response body recording
- `GET /api/orders/{id}`, `GET /api/orders/{id}/confirmation` → database query / file read via `Files.readString`

Run `scripts/demo.sh` to see real JSON examples for every event category in one run.

## OpenCode Skill: Camel → MVC Parity Recording

The repository ships `.opencode/skills/camel-mvc-parity/`, which packages "deterministic functional testing before and after a Camel to Spring MVC migration" into a reusable workflow:

1. `scripts/scan_routes.py` scans the code and produces `<project>/parity-tests/api-inventory.json`
2. `scripts/generate_cases.py` generates the `parity-tests/cases/all.json` skeleton from the inventory and source (DTO fields, seed data, status codes, authorization annotations — happy / validation / not-found / unauthorized / MQ trigger drafts), which is then reviewed and completed per `references/test-design.md`
3. `scripts/run_with_tape.sh` launches the app with the Tape agent, runs the cases, stops gracefully, and verifies
4. `scripts/verify_run.py` verifies recording integrity (manifest status, case coverage, category counts)

Copy `.opencode/skills/camel-mvc-parity/` into the target project's `.opencode/skills/` or the user-level `~/.config/opencode/skills/` to make it discoverable by OpenCode. Workflow, parameters, and caveats are in that directory's `SKILL.md`; Camel stack coverage and gaps are in `references/tape-coverage.md`.

### Multi-Agent Collaboration (OpenCode Agents)

`.opencode/agents/` defines 5 agents orchestrated by `camel-mvc-orchestrator` (primary):

| Agent | Mode | Responsibility |
| --- | --- | --- |
| `camel-mvc-orchestrator` | primary | Six-step orchestration, gate checks, failure routing, final report (does not edit code or run commands directly) |
| `camel-mvc-test` | subagent | Step 1: scan code and generate the full-coverage test suite; Step 3: record before; Step 5: record after with the same suite |
| `camel-mvc-stub` | subagent | Step 2: generate deterministic stubs for HTTP/MQ downstreams identified in the code, plus compose, MQ send scripts, and reset.sh |
| `camel-to-spring-mvc` | subagent | Step 4: perform the Camel → Spring MVC conversion. Based on [Camel-To-MVC](https://github.com/kelwenqiu/Camel-To-MVC); its companion skill `camel-to-spring-mvc` provides the 333-entry mapping table plus inventory/scaffold/three-column-report scripts; the behavioral baseline is Tape's `recordings/before` |
| `camel-mvc-qa` | subagent | Step 6: run the comparison, review each difference, and produce `parity-tests/qa/qa-report.md` (PASS/FAIL/NEEDS_REVIEW) |

Flow:

```
test (generate cases) → stub (generate stubs) → test (record before) → camel-to-spring-mvc (convert code) → test (record after) → qa (compare and review)
```

Usage: keep `.opencode/agents/`, `.opencode/skills/camel-mvc-parity/`, and `.opencode/skills/camel-to-spring-mvc/` in the target project root, switch to `camel-mvc-orchestrator` in OpenCode (or simply say "use camel-mvc-orchestrator to run the recorded acceptance for the Camel→MVC migration"), and provide the project path, app jar, port, health check, `tape-agent.jar`, and `tape.properties`. Artifact layout (`parity-tests/` and `recordings/`) and gates are documented in `.opencode/skills/camel-mvc-parity/references/workflow.md`; stub and QA guidelines are in `stub-guide.md` and `qa-review.md`.

Additional requirements for the conversion agent (see `.opencode/agents/camel-to-spring-mvc.md`): stages 0–2 run the inventory first (`camel_inventory.py --strict`, `unmapped` must be 0) and produce `docs/camel-migration-plan.md` + `.camel-migration/mapping.json`; stage 3 uses `camel_scaffold.py` to generate L1/L2 skeletons before filling in L3; stage 5 uses `camel_diff_report.py --fail-under 0.9 --strict-unmapped` to produce the three-column report; behavioral comparison is still performed by QA with `compare_runs.py` over the Tape before/after recordings. During migration, downstream HTTP must keep using `RestTemplate`/`RestClient`, MQ production must use `KafkaTemplate`/`RabbitTemplate` (JMS requires adding Tape instrumentation first), and configuration keys injected by the stubs must be preserved.

## Known Limitations

- Inbound HTTP covers only Spring MVC `DispatcherServlet` (including Spring Boot 3 fat jars); WebFlux and responses written directly from Servlet filters are out of scope.
- Outbound HTTP covers `RestTemplate` (the 4-arg / 5-arg `doExecute` paths in Spring 6.1) and Spring `ClientHttpRequest`-based clients such as `RestClient`; `WebClient` (reactive), direct JDK `HttpClient` calls, OkHttp, and native Apache HttpClient calls are not covered.
- JDBC works by wrapping `Driver.connect` and returning a proxy, relying on `Connection.createStatement`/`prepareStatement` and common `ResultSet` getters; for batched `addBatch` statements where the proxy cannot obtain the SQL text, only parameters and execution results are recorded.
- Files cover `FileInputStream`/`FileOutputStream(File)` (`FileReader`/`FileWriter` go through these streams), `Files.readAllBytes`/`Files.write(Path, byte[], OpenOption[])`, and `Files.readString`/`Files.writeString`; NIO `FileChannel`, `RandomAccessFile`, and `Files.newBufferedReader`/`newBufferedWriter` are not covered. Without `fileRoot` set, expect considerable noise.
- Messages cover only Spring events, Spring Kafka `KafkaTemplate`, and Spring AMQP `RabbitTemplate`; exceptions in Kafka async send failure callbacks are not recorded on the event; JMS and other MQ systems require custom integration.
- In multi-threaded or asynchronous flows, event attribution depends on thread context propagation; async tasks that do not explicitly propagate the trace may have a `null` `traceId` or inherit the most recent inbound trace.
- Java 17+ only (compiled for 17); requires `-javaagent` permission and does not support native images.

## Extending

See [docs/design.md](docs/design.md) (bootstrap classloader isolation, instrumentation points, runtime data flow, and steps for adding new event categories or framework adapters).
