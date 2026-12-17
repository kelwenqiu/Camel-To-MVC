# Tape Coverage and Camel Support

Know what Tape can and cannot record before generating a baseline. **A count of 0 does not always mean the event did not happen** — it may mean the instrumentation does not cover it.

## 1. Current instrumentation

| Category | Interception point | Output |
| --- | --- | --- |
| `http-server` | `org.springframework.web.servlet.DispatcherServlet#doDispatch` | Request/response (including headers/body); reads `X-Tape-Trace-Id` |
| `http-client` | `RestTemplate#doExecute` (4/5-arg); `AbstractClientHttpRequest#getBody`/`#execute`; `AbstractStreamingClientHttpRequest#setBody` | Outbound request/response; covers `RestTemplate`, `RestClient`, and other Spring clients |
| `sql` | Every `java.sql.Driver#connect` returns a proxied Connection/Statement/ResultSet | SQL statements, parameters, result sets |
| `file` | `FileInputStream`/`FileOutputStream(File)` constructor and close; `Files.readAllBytes`/`write`/`readString`/`writeString` | File paths and contents |
| `message` | Spring `publishEvent`; Spring Kafka `KafkaTemplate#doSend`; Spring AMQP `RabbitTemplate#doSend` | Event/message channel, target, payload |

Configuration options (`-Dtape.*` or properties): `dir`, `run`, `enabled`, `httpServer`, `httpClient`, `jdbc`, `file`, `message`, `fileRoot`, `excludePaths` (comma-separated regexes), `redactHeaders`, `maxInlineBytes`, `debug`.

## 2. Common Camel stacks

| Camel component | Status | Notes |
| --- | --- | --- |
| Inbound: Spring MVC (DispatcherServlet) | Covered | Records normally when the Camel app is fronted by Spring MVC |
| Inbound: `camel-servlet`, `camel-jetty`, `camel-netty-http`, `camel-undertow`, `camel-platform-http` | **Not covered** | Bypasses `DispatcherServlet`; `http-server` count will be 0 or lower than the case count |
| Outbound: `camel-http` / `camel-http4`/`http5` (Apache HttpClient) | **Not covered** | Requests bypass Spring `ClientHttpRequest`; `http-client` count will be 0 |
| Outbound: `RestTemplate` / `RestClient` (Camel calling Spring clients or migrated code) | Covered | — |
| MQ: Camel JMS / ActiveMQ / sjms | **Not covered** | Built-in message instrumentation only covers Spring Kafka / RabbitMQ / Spring events |
| MQ: Spring Kafka / Spring AMQP | Covered | `KafkaTemplate#doSend` / `RabbitTemplate#doSend` in production code |
| MQ consumption (any component) | **Not covered** | Only the producer side is recorded; consumer-side events require custom integration |

## 3. Handling a coverage gap

1. First check `counts` in `manifest.json` and `events` in `requests/*.json`:
   - 7 cases, `http-server` = 0 → inbound traffic was not recorded at all
   - 7 cases, `http-server` = 5 → some entry points went through another servlet/port
   - Downstream calls made but `http-client` = 0 → outbound component not covered
   - MQ triggered but `message` = 0 → producer side not covered
2. Once a gap is confirmed, choose one:
   - **Extend Tape instrumentation** (recommended: one-time effort, pays off long term)
   - **Temporary workaround**: call `TapeRuntime.recordMessage(...)` directly from business/route code, or route the app through Spring's HTTP clients (migrated MVC code is usually covered out of the box)
3. Either way, re-record and assert category counts > 0 with `verify_run.py --require`.

## 4. How to extend instrumentation (in the tape repository)

See `docs/design.md`; the general steps are:

1. Add an Advice class under `tape-agent/src/main/java/io/tape/agent/` (public final, static enter/exit methods; wrap in try/catch and report via `TapeRuntime.adviceError`)
2. When framework types must be read reflectively, add a public Support class that uses `TapeReflect.call(...)`; never reference framework classes directly (the agent must not depend on the application classpath)
3. Register `base().type(named("...")).transform(... Advice.to(X.class).on(...)).installOn(instrumentation)` in one of `TapeInstrumentation`'s `install*Hooks` methods
4. Guard against double recording (parent and child classes both matching) and recursive suppression (wrap IO performed by the recorder itself with `TapeRuntime.pushSuppress()`/`popSuppress()`)
5. Run `mvn -q package`, rerun `run_with_tape.sh` against the app, and verify with the counts

### Candidate interception points

- **Camel HTTP outbound** (prefer the Exchange level so you are not tied to an HttpClient version):
  - `org.apache.camel.http.common.HttpProducer#process(Exchange)` — on enter, read URL/method/headers/body from the Exchange and endpoint; on exit, read status/headers/body from the out message; call `TapeRuntime.recordHttpClient(...)`. Read all Camel types reflectively.
  - Or Apache HttpClient: HttpClient 4 `org.apache.http.impl.client.InternalHttpClient#doExecute(HttpHost, HttpRequest, HttpContext)`; HttpClient 5 `org.apache.hc.client5.http.impl.classic.CloseableHttpClient#doExecute`. When capturing the request body, do not consume the original entity (wrap it in a `BufferedHttpEntity`).
- **Camel HTTP inbound**:
  - `camel-servlet`: `org.apache.camel.component.servlet.CamelHttpTransportServlet#service(ServletRequest, ServletResponse)` — wrap the input stream with an `HttpServletRequestWrapper` and the output stream with an `HttpServletResponseWrapper`, and record on exit.
  - `jetty`/`netty-http`: intercept at the corresponding consumer/producer entry point, or uniformly at the exchange level in `org.apache.camel.component.http.HttpConsumer` (older versions) / `HttpProducer`.
  - If the entry point is Spring Boot `platform-http-starter`, first confirm whether requests ultimately pass through `DispatcherServlet`; verify with the `http-server` count.
- **Camel JMS production**:
  - `org.apache.camel.component.jms.JmsProducer#process(Exchange)` (`ActiveMQProducer` in `camel-activemq` extends it); read `CamelJmsDestinationName`, the message body, and headers from the exchange and call `TapeRuntime.recordMessage(...)`.
  - Consumption: `org.apache.camel.component.jms.JmsConsumer` or a Spring `MessageListener` callback; you must set the trace on enter yourself (or accept that events land in `background.json`).
- **Camel generic interceptor alternative** (no agent change): add `interceptFrom("jms:*").to("bean:tapeRecorder")` to the route and have a custom Processor call `TapeRuntime.recordMessage` reflectively; suitable as a stopgap for a few critical routes.

## 5. Trace and background.json

- The trace for an HTTP request comes from `X-Tape-Trace-Id` and is propagated within the thread to SQL/file/outbound HTTP/message events, which end up in that request's `requests/*.json`.
- MQ consumption, scheduled jobs, and startup initialization have no inbound HTTP request, so the thread has no trace (or inherits a stale value from a previous thread); their events go to `background.json`.
- Therefore MQ-triggered scenarios **cannot be expected to appear in any case's `events`**; compare `background.json` event order and content instead.
- To attribute MQ consumption to a specific case, extend the agent: carry `X-Tape-Trace-Id` in message headers and call `pushTrace`/`popTrace` at the consumer entry point. This is not built in today.

## 6. Other notes

- The recorder suppresses its own file writes (`pushSuppress`), so there are no recursive "recording the recorder" events.
- `excludePaths` filters noise such as health checks, e.g. `excludePaths=^/actuator(/.*)?$`.
- Bodies larger than `maxInlineBytes` are written to `blobs/<sha256>.bin`, and events keep `bodyRef/bodySha256/bodySize`; comparison uses the hash.
- Sensitive headers (`authorization`, `cookie`, etc.) become `<redacted>`; cases still send real values, only the recorded artifacts are redacted.
