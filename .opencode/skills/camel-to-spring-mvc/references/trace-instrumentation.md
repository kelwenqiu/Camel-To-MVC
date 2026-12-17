# Capturing Inputs and Outputs: What Each Side Must Change

First, separate "inputs and outputs" by boundary. Each boundary is captured completely differently, and the amount of change differs by an order of magnitude:

| Boundary | Example | Captured by | App changes needed? |
|---|---|---|---|
| **HTTP boundary** | Request line / headers / body ↔ status / headers / body | External client (our `record`) | **No** |
| **Message / file boundary** | JMS payload + headers, files dropped into a directory | External client / filesystem | **No** |
| **In-process boundary** | `direct:` / `seda:` sub-routes, Service calls, DB writes | Only the application knows | **Yes — instrumentation** |

So the answer has two halves:

- **Anything reachable from outside needs zero changes on both sides.** That is the point of black-box testing — the app does not know it is being recorded.
- **Only what cannot be reached from outside (direct sub-routes, async branches) needs additions inside the app**, and the additions on both sides **must be symmetric**.

Below are three paths, from least to most effort.

---

## Path 1 · Zero Changes: Capture External Boundaries Only

`tools/camel_parity.py record` does exactly this: send requests, store responses. No line added on the Camel side, none on the MVC side. The prerequisite is that the business flow has an accessible entry point (REST / JMS / file).

Suited for: REST-centric projects (the majority of Camel projects).

---

## Path 2 · Add a "Test Driver Endpoint": Make direct Routes Reachable from Outside

Common in Camel projects: the real logic lives in `direct:xxx` and only a `timer` or `jms` endpoint sits in front. External requests cannot get in, but **you do not need to change business code** — add a driver endpoint active only in the test profile.

### Camel side (about 15 lines, isolated by `@Profile("parity")`)

```java
@Profile("parity")
@RestController
@RequestMapping("/__drive")
class TestDriverController {

    private final ProducerTemplate template;

    TestDriverController(ProducerTemplate template) { this.template = template; }

    /** POST /__drive/direct:validateOrder  body=raw payload, returns the route output */
    @PostMapping("/{endpoint}")
    ResponseEntity<String> drive(@PathVariable String endpoint,
                                 @RequestHeader Map<String, String> headers,
                                 @RequestBody(required = false) String body) {
        String uri = endpoint.replace("__", ":");
        Object out = template.requestBodyAndHeaders(uri, body, headers);
        return ResponseEntity.ok(out == null ? "" : out.toString());
    }
}
```

Now `direct:validateOrder` has a stable HTTP entry point that goes through the **real route chain**,
not a copy of the logic. Production does not activate the `parity` profile, so this bean does not exist at all.

### MVC side (same 15 lines)

```java
@Profile("parity")
@RestController
@RequestMapping("/__drive")
class TestDriverController {

    private final ApplicationContext ctx;

    /** POST /__drive/orderService.validate */
    @PostMapping("/{bean}/{method}")
    Object drive(@PathVariable String bean, @PathVariable String method,
                 @RequestBody(required = false) String body) throws Exception {
        Object target = ctx.getBean(bean);
        Method m = Arrays.stream(target.getClass().getMethods())
                .filter(x -> x.getName().equals(method) && x.getParameterCount() == 1)
                .findFirst().orElseThrow();
        Object arg = body == null ? null
                : new ObjectMapper().readValue(body, m.getParameterTypes()[0]);
        return m.invoke(target, arg);
    }
}
```

The `__drive` endpoints on both sides are driven by **the same case set**, with `routeId` aligned via the mapping table
(Camel `direct:validateOrder` ↔ MVC `orderService.validate`).

> Note: this endpoint is for recording only and **must never be registered in the production profile**. It effectively exposes an arbitrary method-invocation endpoint to the outside.

---

## Path 3 · In-Application Instrumentation: Record Every exchange / Request

Use this only when "not even a driver endpoint can be added" or when you need to see each intermediate step. High cost, and it **changes behavior** (see §4).

### Camel side: `interceptFrom` / `interceptSendToEndpoint`

Camel has this built in; one `RouteBuilder` suffices:

```java
@Component
@Profile("parity")
public class TraceRoute extends RouteBuilder {

    @Override
    public void configure() {
        // "Inputs" of all direct/seda entry points
        interceptFrom("direct:*", "seda:*")
                .process(e -> TraceRecorder.record("in", e.getFromRouteId(),
                        e.getMessage().getBody(), e.getMessage().getHeaders()));

        // "Outputs" of all direct/seda sends (does not skip the endpoint; continues normally)
        interceptSendToEndpoint("direct:*")
                .process(e -> TraceRecorder.record("out", e.getFromRouteId(),
                        e.getMessage().getBody(), e.getMessage().getHeaders()));
    }
}
```

Simpler and more complete is `EventNotifier` (no route changes; attaches to the CamelContext):

```java
@Component
@Profile("parity")
public class TraceNotifier extends EventNotifierSupport {

    @Override
    public void notify(CamelEvent event) {
        if (event instanceof CamelEvent.ExchangeCompletedEvent e) {
            Exchange ex = e.getExchange();
            Object in  = ex.getIn().getBody();
            Object out = ex.hasOut() ? ex.getOut().getBody() : in;   // without out, in is the output
            TraceRecorder.record(ex.getFromRouteId(), in, out, ex.getException());
        }
    }

    @Override
    public boolean isEnabled(CamelEvent event) {
        return event instanceof CamelEvent.ExchangeCompletedEvent;
    }
}
```

`ExchangeCompletedEvent` is the only hook that exposes both "in" and "out" at once and is best suited for recording an input/output pair.
**It must be registered before `camelContext` starts** (declaring it as a `@Bean` injected by Spring is enough).

### MVC side: Filter + Interceptor + AOP, each handling one layer

MVC has no exchange; fill in by layer:

**① HTTP layer (raw bytes, aligned with Camel's HTTP boundary)**

```java
@Component
@Profile("parity")
public class TraceFilter extends OncePerRequestFilter {

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        var reqW = new ContentCachingRequestWrapper(req);
        var resW = new ContentCachingResponseWrapper(res);
        try {
            chain.doFilter(reqW, resW);
        } finally {
            TraceRecorder.recordHttp(req.getMethod(), req.getRequestURI(),
                    reqW.getContentAsByteArray(), resW.getStatus(), resW.getContentAsByteArray());
            resW.copyBodyToResponse();      // ← omit this line and the client receives an empty response
        }
    }
}
```

**② Business layer (deserialized objects + routeId)**

```java
@Component
@Profile("parity")
public class TraceInterceptor implements HandlerInterceptor {

    @Override
    public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) {
        if (handler instanceof HandlerMethod hm) {
            RouteRef ref = hm.getMethodAnnotation(RouteRef.class);
            TraceContext.bind(ref == null ? hm.getMethod().getName() : ref.value());
        }
        return true;
    }

    @Override
    public void afterCompletion(HttpServletRequest req, HttpServletResponse res, Object handler, Exception ex) {
        TraceContext.clear();
    }
}
```

`@RouteRef("rest-order-create")` is the annotation from agent rule §5 — the migration already requires it,
and here it links MVC calls back to Camel routeIds. **Without it, the two traces can only be matched by guessing from URLs**.

**③ Service layer (corresponds to `direct:` sub-routes)**

```java
@Aspect
@Component
@Profile("parity")
public class ServiceTraceAspect {

    @Around("@annotation(Trace)")
    public Object around(ProceedingJoinPoint pjp) throws Throwable {
        Object out = pjp.proceed();
        TraceRecorder.recordBean(pjp.getSignature().toShortString(), pjp.getArgs(), out);
        return out;
    }
}
```

Annotating a Service method with `@Trace` is equivalent to Camel's `interceptFrom("direct:xxx")`.

---

## 4. Four Instrumentation Pitfalls (all distort comparison results)

| Pitfall | Symptom | Handling |
|---|---|---|
| **Body can only be read once** | `getContentAsByteArray()` is empty in an MVC Filter | Use `ContentCachingRequestWrapper`; or skip when the controller does not read the body (GET) |
| **Forgot `copyBodyToResponse()`** | Client receives 200 with an empty body | Must call it in `finally`, exactly once |
| **Large responses cause OOM** | Download/export endpoints buffer the whole body in memory | Above a threshold (e.g. 256KB), record only hash + length |
| **Async loses context** | traceId disappears in `@Async` / `seda` / Reactor threads | Propagate with `TaskDecorator`; on the Camel side use `MDC` + `useMDCLogging` |

One more easily overlooked point: **instrumentation itself changes timing**. One extra serialization or IO
can change aggregation order under concurrency. Therefore —

> **Symmetry principle**: if instrumentation is enabled on the Camel side, equivalent instrumentation must be enabled on the MVC side; if it is off on Camel, it must be off on MVC too.
> Otherwise you compare "A with instrumentation" against "B without", and every difference is caused by the instrumentation.

---

## 5. Choosing Among the Three Paths

| Scenario | Choose | Total changes on both sides |
|---|---|---|
| All business is exposed via REST / JMS / files | Path 1 | **0 lines** |
| `direct:` sub-routes exist but the entry point is REST | Path 1 + contract tests for the sub-routes | 0 lines (test code does not count) |
| Entry point is timer/quartz, or logic lives entirely in direct routes | Path 2 (`__drive`, parity profile) | about 30 lines |
| Need to see every intermediate step to find "where the body changed" | Path 3 (instrumentation) | about 80 lines + 4 pitfalls |

My recommendation: **start with Path 1, fill gaps with Path 2, and enable Path 3 only when you truly need to locate a problem**.
Instrumentation is a diagnostic tool, not a default — once enabled, the baseline carries "the smell of instrumentation", and every comparison afterwards lives with that caveat.

---

## 6. Persistence Format: Both Sides Must Match

Whatever path you take, the recorded data must be readable by the same diff. Minimal fields:

```json
{"ts":"2026-12-06T20:00:00+08:00","seq":1,
 "routeId":"rest-order-create","kind":"http|bean|jms|file",
 "direction":"in|out",
 "status":201,"headers":{"content-type":"application/json"},
 "body":"{\"id\":\"ORD-1001\",...}","bodyKind":"json","durationMs":12}
```

`routeId` is the only reliable correlation key across sides (URLs change, class names change). With it, `camel_parity.py diff`
can align by routeId rather than by case order — order-based alignment is brittle under concurrency.

The current tool's `record` only performs external HTTP capture; consuming in-app traces requires adding a `--source jsonl` reader
(converting the JSONL above into the same trace structure). That is a pending tool capability and does not affect Path 1.
