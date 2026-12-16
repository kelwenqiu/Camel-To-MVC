# 采集输入输出：Camel 与 MVC 各自要改什么

先把「输入输出」拆开。不同边界的采集方式完全不同，改动量差一个数量级：

| 边界 | 例子 | 谁来采 | 应用要改吗 |
|---|---|---|---|
| **HTTP 边界** | 请求行 / 头 / 体 ↔ 状态码 / 头 / 体 | 外部客户端（我们的 `record`） | **不用** |
| **消息 / 文件边界** | JMS payload + headers、丢进目录的文件 | 外部客户端 / 文件系统 | **不用** |
| **进程内边界** | `direct:` / `seda:` 子路由、Service 调用、落库 | 只有应用自己知道 | **要埋点** |

所以答案分两半：

- **能被外部打到的东西，两侧都零改动。** 这正是黑盒的意义 —— 应用不知道自己在被录。
- **打不到的东西（direct 子路由、异步分支），才需要在应用里加东西**，而且两侧加的东西**必须对称**。

下面按「从省事到费事」给三条路。

---

## 路线 1 · 零改动：只采外部边界

`tools/camel_parity.py record` 就是干这个的：发请求、存响应。Camel 侧不加一行代码，
MVC 侧也不加。前提是业务链路有一个可访问的入口（REST / JMS / 文件）。

适合：REST 为主的工程（大多数 Camel 项目都是）。

---

## 路线 2 · 加「测试驱动入口」：让 direct 路由也能从外部打

Camel 项目常见情况：真正的逻辑在 `direct:xxx` 里，外面只挂了一个 `timer` 或 `jms`。
这时外部打不进去，但**不需要改业务代码**，加一个 test profile 才生效的驱动端点即可。

### Camel 侧（约 15 行，`@Profile("parity")` 隔离）

```java
@Profile("parity")
@RestController
@RequestMapping("/__drive")
class TestDriverController {

    private final ProducerTemplate template;

    TestDriverController(ProducerTemplate template) { this.template = template; }

    /** POST /__drive/direct:validateOrder  body=原始 payload，返回 route 的输出 */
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

这样 `direct:validateOrder` 就有了一个稳定的 HTTP 入口，走的是**真实的 route 链路**，
不是复制一份逻辑。生产环境不加 `parity` profile，这个 bean 根本不存在。

### MVC 侧（同样 15 行）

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

两侧的 `__drive` 端点由**同一份 cases** 驱动，`routeId` 用映射表对齐
（Camel `direct:validateOrder` ↔ MVC `orderService.validate`）。

> 注意：这个端点只用于录制，**绝不能进生产 profile**。它等于给外部开了一个任意方法调用口。

---

## 路线 3 · 应用内埋点：记录每一次 exchange / 请求

只有在「连驱动入口都加不了」或「要看清中间每一步流转」时才走这条。成本高，且**会改变行为**（见 §4）。

### Camel 侧：`interceptFrom` / `interceptSendToEndpoint`

Camel 天生有这个能力，一个 `RouteBuilder` 就够：

```java
@Component
@Profile("parity")
public class TraceRoute extends RouteBuilder {

    @Override
    public void configure() {
        // 所有 direct/seda 入口的「输入」
        interceptFrom("direct:*", "seda:*")
                .process(e -> TraceRecorder.record("in", e.getFromRouteId(),
                        e.getMessage().getBody(), e.getMessage().getHeaders()));

        // 所有 direct/seda 出站的「输出」（不跳过原端点，正常继续发送）
        interceptSendToEndpoint("direct:*")
                .process(e -> TraceRecorder.record("out", e.getFromRouteId(),
                        e.getMessage().getBody(), e.getMessage().getHeaders()));
    }
}
```

更省事、覆盖更全的是 `EventNotifier`（不用改 route，挂在 CamelContext 上）：

```java
@Component
@Profile("parity")
public class TraceNotifier extends EventNotifierSupport {

    @Override
    public void notify(CamelEvent event) {
        if (event instanceof CamelEvent.ExchangeCompletedEvent e) {
            Exchange ex = e.getExchange();
            Object in  = ex.getIn().getBody();
            Object out = ex.hasOut() ? ex.getOut().getBody() : in;   // 没有 out 时 in 就是输出
            TraceRecorder.record(ex.getFromRouteId(), in, out, ex.getException());
        }
    }

    @Override
    public boolean isEnabled(CamelEvent event) {
        return event instanceof CamelEvent.ExchangeCompletedEvent;
    }
}
```

`ExchangeCompletedEvent` 是唯一能同时拿到「进」和「出」两侧的钩子，最适合录一对输入输出。
**必须在 `camelContext` 启动前注册**（做成 `@Bean` 由 Spring 注入即可）。

### MVC 侧：Filter + Interceptor + AOP，三层各管一段

MVC 没有 exchange，要按层补：

**① HTTP 层（拿到原始字节，和 Camel 的 HTTP 边界对齐）**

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
            resW.copyBodyToResponse();      // ← 少了这行，客户端收到空响应
        }
    }
}
```

**② 业务层（拿到反序列化后的对象 + routeId）**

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

`@RouteRef("rest-order-create")` 就是 agent 规约 §5 里那个注解 —— 迁移时已经要求标了，
这里正好用来把 MVC 的调用关联回 Camel 的 routeId。**没有它，两侧 trace 只能靠 URL 猜**。

**③ Service 层（对应 `direct:` 子路由）**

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

在 Service 方法上标 `@Trace`，就等价于 Camel 的 `interceptFrom("direct:xxx")`。

---

## 4. 埋点的四个坑（都会让比对结果失真）

| 坑 | 表现 | 处理 |
|---|---|---|
| **body 只能读一次** | MVC Filter 里 `getContentAsByteArray()` 为空 | 用 `ContentCachingRequestWrapper`；或 controller 没读 body 时（GET）直接跳过 |
| **忘了 `copyBodyToResponse()`** | 客户端收到 200 但 body 为空 | 必须在 finally 里调，且只调一次 |
| **大响应 OOM** | 下载/导出接口把整个 body 缓冲进内存 | 超过阈值（如 256KB）只记 hash + 长度 |
| **异步丢上下文** | `@Async` / `seda` / Reactor 线程里 traceId 没了 | 用 `TaskDecorator` 传递；Camel 侧用 `MDC` + `useMDCLogging` |

还有一条最容易被忽略：**埋点本身会改变时序**。多一次序列化、多一次 IO，
在并发场景下足以改变聚合顺序。所以——

> **对称性原则**：Camel 侧开埋点，MVC 侧必须开等价埋点；Camel 侧不开，MVC 侧也不许开。
> 否则比的是「有埋点的 A」和「没埋点的 B」，差异全是埋点造成的。

---

## 5. 三条路怎么选

| 场景 | 选哪条 | 两侧改动合计 |
|---|---|---|
| 业务都挂在 REST / JMS / 文件上 | 路线 1 | **0 行** |
| 有 `direct:` 子路由，但入口是 REST | 路线 1 + 针对子路由的契约测试 | 0 行（测试代码不算改动） |
| 入口是 timer/quartz，或逻辑全在 direct 里 | 路线 2（`__drive`，parity profile） | 约 30 行 |
| 要看清每一步流转、排查「哪个环节改了 body」 | 路线 3（埋点） | 约 80 行 + 4 个坑 |

我的建议：**先按路线 1 跑，覆盖率不够再用路线 2 补，路线 3 只在真正需要定位问题时开**。
埋点是诊断工具，不是默认配置 —— 它一开，基线就带上了「埋点的味道」，以后每次比对都要带着这个前提。

---

## 6. 落盘格式：两侧必须一样

不管走哪条路，记下来的东西要能被同一个 diff 读。最小字段：

```json
{"ts":"2026-12-06T20:00:00+08:00","seq":1,
 "routeId":"rest-order-create","kind":"http|bean|jms|file",
 "direction":"in|out",
 "status":201,"headers":{"content-type":"application/json"},
 "body":"{\"id\":\"ORD-1001\",...}","bodyKind":"json","durationMs":12}
```

`routeId` 是两侧唯一可靠的关联键（URL 会变、类名会变）。有了它，`camel_parity.py diff`
可以直接按 routeId 对齐，而不是按用例顺序 —— 顺序对齐在并发场景下很脆。

当前工具的 `record` 只走 HTTP 外部采集；接应用内 trace 需要加一个 `--source jsonl` 读取器
（把上面的 JSONL 转成同样的 trace 结构）。这是工具侧待补的能力，不影响路线 1 使用。
