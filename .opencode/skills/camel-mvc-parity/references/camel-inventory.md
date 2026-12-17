# Camel Entry-Point Inventory Checklist

The scanner is regex-based only. Before generating test cases, walk through the code against this checklist to avoid missing any API or MQ entry point.

## 1. Where HTTP entry points can appear

| Location | Clue | Note |
| --- | --- | --- |
| Camel REST DSL (Java) | `rest("/orders").post("/").to(...)`, `restConfiguration().contextPath("/api")` | Prepend the contextPath to paths |
| Camel REST DSL (XML) | `<rest path="/orders"><post path="/">` | Also check `<restConfiguration>` inside `<camelContext>` |
| Camel servlet component | `from("servlet:///orders")` | Actual URL = servlet mapping path + `server.servlet.context-path` + the route path |
| Camel jetty component | `from("jetty:http://0.0.0.0:8080/orders")` | The port may differ from the main 8080; check the host/port in `jetty:http://...` |
| Camel platform-http | `from("platform-http:/orders")` (Spring Boot) | The path also needs `context-path` prepended |
| Camel netty-http / undertow | `from("netty-http:http://...")` | May use a separate port |
| CXF-RS / CXF | `from("cxfrs:bean:...")`, `@Path("/orders")` and `@GET/@POST` on resource classes | Paths live in JAX-RS annotations, not in the route |
| Spring MVC (migration target) | `@RequestMapping("/api")` + `@GetMapping("/x")` | The scanner supports class-level prefixes, but placeholders/constant classes must be resolved manually |
| Custom Servlet / Filter | `extends HttpServlet`, `@WebServlet` | Invisible to the scanner; add manually |

Also check:
- Placeholders in configuration: `{{api.base.path}}`, `${api.path}`, `camel.*` properties in `application.properties`
- `server.servlet.context-path`, `management.server.port` (the health-check port may differ)
- Authentication: Basic, Bearer, custom headers such as `X-Tenant-Id`; unauthenticated 401/403 responses also belong in the suite
- Content-Type: the same path may accept both JSON and XML, or multipart uploads
- HTTP methods: don't miss PUT/DELETE/PATCH/HEAD
- Dynamic paths: record `{id}`, `{sku}` as placeholders; use real seed values in cases

## 2. Where MQ entry/exit points can appear

| Direction | Clue | Note |
| --- | --- | --- |
| Consumer | `from("jms:queue:orders")`, `from("activemq:queue:...")`, `from("sjms:queue:...")`, `from("spring-rabbitmq:...")`, `from("kafka:...")` | Each needs a test: send a message to the queue to trigger consumption, then verify downstream behavior (HTTP calls / outbound messages / files) |
| Producer | `.to("jms:queue:...")`, `.to("activemq:...")`, `.to("kafka:...")`, `ProducerTemplate.send...` | Cases assert message content and destination; recordings surface them as `message` events or `events` entries |
| Queue names in config | `orders.queue=...`, `jms.queue.name=...` | Real queue names often come from config — don't hard-code them wrongly |
| Message format | JSON / text / object serialization (JMS `ObjectMessage`) | Trigger messages must match the real producer's format, or consumer deserialization fails |

Notes for generating MQ trigger cases:
- `command` should send messages with the same client/script the project uses; the local broker must be started and reachable beforehand
- After sending, leave `settleMs` (1000–3000 ms) so asynchronous consumption finishes before the app stops
- If message headers include fields like `correlationId`/`traceId`, fill them with realistic values
- Purge queues/topics before each recording to prevent stale messages from being consumed and scrambling order

## 3. Downstream targets (to be pinned by stubs)

List targets separately for `<to uri>` / `.to()` entries using `http`, `http4`, `http5`, `cxf`, `jms`, `activemq`, `kafka`, etc., and confirm:
- HTTP downstream: base URL is configurable and there is a fixed-response stub (WireMock mapping or local test double)
- MQ downstream: the local broker's exchange/queue/topic exists and is clean before each recording
- The same target has identical address and port in both recordings

## 4. Definition of done

- [ ] Every HTTP entry point (including non-REST-DSL servlet/jetty/CXF entry points) has a `METHOD + path`
- [ ] Every MQ consumer has a trigger case
- [ ] Every downstream HTTP/MQ target has a fixed local address
- [ ] Authentication, Content-Type, and context path are reflected in paths and headers
- [ ] The inventory has been confirmed with the code owner; no external API is missing
