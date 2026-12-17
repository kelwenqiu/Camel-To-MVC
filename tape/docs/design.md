# Tape Design Notes

Tape is a record-only agent: on `-javaagent` startup it installs ByteBuddy instrumentation and persists API inputs and all side-effect outputs as JSONL + blob files. It contains no comparison, replay, or assertion logic.

## Modules and Class Loading

`tape-agent.jar` contains three parts:

1. **`tape-bootstrap.jar`** (embedded resource, copied from `tape-runtime` by Maven): the runtime `io.tape.runtime.*`, which depends only on `java.base`. During premain it is extracted to a temp directory and added via `appendToBootstrapClassLoaderSearch`, then loaded from the bootstrap loader with `Class.forName("io.tape.runtime.TapeRuntime", true, null)`.
2. **Agent layer `io.tape.agent.*`** (on the agent jar classpath): `TapeAgent`, `TapeInstrumentation`, the various Advice classes, Spring/file/HTTP/message support classes, and JDBC proxies.
3. **Shaded ByteBuddy 1.18.17**.

Why the split into two layers:

- JDK classes (`FileInputStream`, `FileOutputStream`, `Files`) are loaded by the bootstrap loader, and advice injected into their bytecode can only call classes visible to the bootstrap loader — hence `TapeRuntime` must live on the bootstrap classpath.
- Bootstrap-loaded classes can only see `java.base`, not `java.sql`, so JDBC proxies (which need `java.sql.*` interfaces) live in the agent layer as `TapeJdbc`; `JdbcDriverAdvice` calls `TapeJdbc.wrap(connection)` when `Driver.connect` returns.
- Spring Boot fat jars use a custom `LaunchedClassLoader`. Therefore Advice and framework adapter code use only JDK types plus reflection (`TapeReflect`, `TapeHttpServerSupport`, `TapeRestTemplateSupport`, `TapeMessageSupport`), and entry methods must be `public` (otherwise injected business classes may throw `IllegalAccessError`).
- All Advice logic is wrapped in `try/catch`; exceptions go to `TapeRuntime.adviceError`, which prints a stack trace when `debug=true` and never throws into business code.

## Instrumentation Points

| Category | Target | Advice | Notes |
| --- | --- | --- | --- |
| http-server | `org.springframework.web.servlet.DispatcherServlet#doDispatch` (2-arg) | `DispatcherServletAdvice` | `@Advice.Argument(value=0/1, readOnly=false, typing=Assigner.Typing.DYNAMIC)` writes back `ContentCachingRequestWrapper`/`ContentCachingResponseWrapper`; on exit reads status/headers from the original response and body from the wrapper; `copyBodyToResponse()` runs in `finally` so the response is still emitted normally |
| http-client | `org.springframework.web.client.RestTemplate#doExecute` (4-arg and 5-arg) | `RestTemplateAdvice` / `RestTemplateAdvice5` | Dynamically wraps `RequestCallback`, `ResponseExtractor` (capturing request body and response status/headers), and the `ClientHttpRequest`/`ClientHttpResponse` body streams (Tee read/write); if the class declares the 5-arg overload, the 4-arg entry is skipped to avoid double recording |
| http-client (generic) | `org.springframework.http.client.AbstractClientHttpRequest#getBody` / `#execute`; `AbstractStreamingClientHttpRequest#setBody` | `ClientHttpRequestGetBodyAdvice` / `ClientHttpRequestExecuteAdvice` / `StreamingClientHttpRequestSetBodyAdvice` | Covers all Spring `ClientHttpRequest`-based clients (`RestClient`, etc.): wraps the request body `OutputStream` / `StreamingHttpOutputMessage.Body` and the response `ClientHttpResponse` (dynamic proxy + Tee stream), recording when the response body is fully read or closed; yields while `RestTemplate` is capturing via `TapeRestTemplateSupport.isCapturing()` to avoid double recording |
| sql | `connect(String, Properties)` on every non-interface class implementing `java.sql.Driver` | `JdbcDriverAdvice` | Returns a dynamic proxy for `Connection`; intercepts `createStatement`/`prepareStatement`, `set*`, `addBatch`, `execute*`; wraps `ResultSet`, flushing the previous row into `rows` when `next` moves, and flushes the `sql` event on `close` |
| file read | `FileInputStream(File)`, `Files.readAllBytes(Path)`, `Files.readString(Path, Charset)` | `FileInputStreamAdvice`, `FilesReadAdvice`, `FilesReadStringAdvice` | Constructor advice cannot use `onThrowable`; static methods read the return value / string on `onExit` and record it as UTF-8; `FileReader` is covered via the underlying `FileInputStream(File)` |
| file write | `FileOutputStream(File, boolean)` + `close()`, `Files.write(Path, byte[], OpenOption[])`, `Files.writeString(Path, CharSequence, OpenOption[])` | `FileOutputStreamOpenAdvice`/`CloseAdvice`, `FilesWriteAdvice`, `FilesWriteStringAdvice` | On open, a WeakHashMap maps stream → path; on close, records the final written content; `FileWriter` is covered via the underlying `FileOutputStream(File)` |
| message (Spring event) | `org.springframework.context.support.AbstractApplicationContext#publishEvent(Object, ResolvableType)` (2-arg overload, avoiding double recording with the 1-arg public overload) | `SpringEventAdvice` | `target` = event class name, `payload` = event `toString()`, headers record `event-class` / `event-type` |
| message (Kafka) | `org.springframework.kafka.core.KafkaTemplate#doSend(ProducerRecord)` | `KafkaSendAdvice` | Reflectively reads `topic`/`partition`/`key`/`value`/`headers`; key and partition are stored in `headers` |
| message (RabbitMQ) | `org.springframework.amqp.rabbit.core.RabbitTemplate#doSend(String, String, Message, CorrelationData)` | `RabbitSendAdvice` | Reflectively reads `Message.getBody()` and `MessageProperties` contentType/headers; `target` is `exchange -> routingKey` |

`TapeInstrumentation` uses `AgentBuilder.Default().disableClassFormatChanges().with(RedefinitionStrategy.RETRANSFORMATION)` to allow retransformation of already-loaded JDK/framework classes; it ignores the `net.bytebuddy.`, `io.tape.`, and `java.lang.invoke.` prefixes. If a messaging framework class is absent, no type matches and no error occurs.

`TapeMessageSupport` is a public support class; all access to framework objects goes through `TapeReflect`/reflection, returning empty fields instead of throwing on extraction failure, and always persists via `TapeRuntime.recordMessage(...)`.

## Runtime Data Flow

- `TapeRuntime` singleton: `start(options)` creates `<dir>/<run>/requests` and `blobs`, writes `manifest.json` (`status=running`), and registers a shutdown hook that flushes unwritten request files, writes `background.json`, and flips the status to `finished`.
- Categories: `http-server`, `http-client`, `sql`, `file`, `message`; `COUNTS` tracks enablement and counts. Each category can be toggled independently; when disabled it is not counted and its instrumentation is not installed.
- Per-request files: in-memory `BUCKETS` (traceId → RequestBucket: the inbound http-server event plus all side-effect events under that trace) and `BACKGROUND` (traceless events). `recordEvent` adds `seq`/`type`/`traceId`/`timestamp` to each event:
  - An inbound `http-server` event is written into its bucket and produces `requests/<seq4>-<METHOD>-<path-slug>.json` (if a traceId is reused, a new bucket is opened);
  - Side-effect events with a trace are appended to the bucket's `events` and the request file is rewritten; traceless events are appended to `background.json`;
  - Files are written with `TapeJson.stringify(value, true)` (2-space indent), written to `.tmp` and atomically replaced; `pushSuppress()` during writes prevents recursive recording by the file instrumentation.
- Request file structure: `runId`, `requestId`, `traceId`, `timestamp`, `durationMs`, `request`, `response`, `events` (side-effect events sorted by `seq`, with duplicate `traceId` removed). `background.json` structure: `runId` + `events`.
- `traceId`: inbound reads `X-Tape-Trace-Id` (generated if absent); `pushTrace`/`popTrace` maintain a ThreadLocal stack; downstream advice uses `currentTraceId()`, and outbound RestTemplate forwards the trace header downstream. Without a trace context, events have `traceId=null`.
- Recursive suppression: `pushSuppress`/`popSuppress` form a counter wrapper so JDK file IO during JSONL/blob/manifest writes does not trigger file instrumentation.
- Large payloads: payloads above `maxInlineBytes` are written to `blobs/<sha256>.bin` (`CREATE_NEW`, content-addressed and therefore naturally deduplicated); events keep `*Truncated=true`, `*Ref`, `*Sha256`, `*Size`. `recordMessage` reuses `bodyFields` renamed to the `payload*` prefix.
- Redaction: `sanitizeHeaders` lowercases keys, and values matching `redactHeaders` are replaced with `<redacted>`; both HTTP and message headers go through this function.

## Custom Integration

- **Call directly from the application**: `TapeRuntime` lives on the bootstrap classloader, so application code can call `TapeRuntime.recordMessage(traceId, startNanos, channel, operation, target, headers, contentType, payloadBytes, error)` (requires `tape-runtime` as a compileOnly/provided dependency), or call it reflectively to avoid a compile-time dependency.
- **Add framework instrumentation**:
  1. Create a `public final class XxxAdvice` with `public` static entry methods, capture the needed values with `@Advice.OnMethodEnter`/`OnMethodExit`, wrap in try/catch and call the support class; when writing back arguments use `readOnly=false, typing=Assigner.Typing.DYNAMIC`.
  2. Support classes reference only JDK types and access framework objects via `TapeReflect`; avoid direct `Class.forName` of framework classes during agent loading.
  3. Add `installXxxHooks` in `TapeInstrumentation`, matching the target class exactly with `type(...)`; for a new category, also add it to `TapeRuntime.CATEGORIES`/`CATEGORY_FILES`/`EVENT_TYPES`, `TapeConfig`, and `AgentOptions`, call `openWriter` in `start`, and if needed install conditionally in `install` guarded by `isXxxEnabled()`.
  4. Cover it in the sample app or unit tests, then run `mvn test` and `scripts/demo.sh` for regression.
