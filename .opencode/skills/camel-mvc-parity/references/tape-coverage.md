# Tape 覆盖能力与 Camel 适配

生成基线前先知道 Tape 能录什么、不能录什么。**计数为 0 不一定是没发生**，也可能是埋点没覆盖。

## 1. 现有埋点一览

| 类别 | 拦截点 | 输出 |
| --- | --- | --- |
| `http-server` | `org.springframework.web.servlet.DispatcherServlet#doDispatch` | 请求/响应（含 headers/body）；读取 `X-Tape-Trace-Id` |
| `http-client` | `RestTemplate#doExecute`（4/5 参）；`AbstractClientHttpRequest#getBody`/`#execute`；`AbstractStreamingClientHttpRequest#setBody` | 出站请求/响应，覆盖 `RestTemplate`、`RestClient` 等 Spring 客户端 |
| `sql` | 所有 `java.sql.Driver#connect` 返回代理 Connection/Statement/ResultSet | SQL 语句、参数、结果集 |
| `file` | `FileInputStream`/`FileOutputStream(File)` 构造与 close；`Files.readAllBytes`/`write`/`readString`/`writeString` | 文件路径与内容 |
| `message` | Spring `publishEvent`；Spring Kafka `KafkaTemplate#doSend`；Spring AMQP `RabbitTemplate#doSend` | 事件/消息 channel、target、payload |

配置项（`-Dtape.*` 或 properties）：`dir`、`run`、`enabled`、`httpServer`、`httpClient`、`jdbc`、`file`、`message`、`fileRoot`、`excludePaths`（正则，逗号分隔）、`redactHeaders`、`maxInlineBytes`、`debug`。

## 2. Camel 常见栈对照

| Camel 组件 | 现状 | 说明 |
| --- | --- | --- |
| 入站：Spring MVC（DispatcherServlet） | 已覆盖 | 若 Camel 应用实际由 Spring MVC 接入则正常录制 |
| 入站：`camel-servlet`、`camel-jetty`、`camel-netty-http`、`camel-undertow`、`camel-platform-http` | **未覆盖** | 不经过 `DispatcherServlet`，`http-server` 计数会是 0 或少于用例数 |
| 出站：`camel-http` / `camel-http4`/`http5`（Apache HttpClient） | **未覆盖** | 请求不经过 Spring `ClientHttpRequest`，`http-client` 计数会是 0 |
| 出站：`RestTemplate` / `RestClient`（Camel 调 Spring 客户端或迁移后的代码） | 已覆盖 | — |
| MQ：Camel JMS / ActiveMQ / sjms | **未覆盖** | 内置 message 只覆盖 Spring Kafka / RabbitMQ / Spring 事件 |
| MQ：Spring Kafka / Spring AMQP | 已覆盖 | 生产中 `KafkaTemplate#doSend` / `RabbitTemplate#doSend` |
| MQ 消费（任何组件） | **未覆盖** | 仅录生产侧；消费侧事件只能通过自定义接入记录 |

## 3. 发现缺口的处理顺序

1. 先看 `manifest.json` 的 `counts` 与 `requests/*.json` 的 `events`：
   - 用例数是 7、`http-server` 是 0 → 入站完全没录到
   - 用例数是 7、`http-server` 是 5 → 部分入口走了别的 Servlet/端口
   - 调了下游但 `http-client` 为 0 → 出站组件未覆盖
   - 触发了 MQ 但 `message` 为 0 → 生产侧未覆盖
2. 缺口确认后，二选一：
   - **扩展 Tape 埋点**（推荐，一次投入长期可用）
   - **临时绕行**：在业务/路由代码里直接调用 `TapeRuntime.recordMessage(...)` / 或让应用走 Spring 的 HTTP 客户端（迁移后 MVC 侧通常天然已覆盖）
3. 无论哪种，修完后重新录制并用 `verify_run.py --require` 断言类别计数 > 0。

## 4. 扩展埋点的步骤（在 tape 仓库）

参考 `docs/design.md`，基本流程：

1. 在 `tape-agent/src/main/java/io/tape/agent/` 新增 Advice 类（public final，static enter/exit，try/catch 后调用 `TapeRuntime.adviceError`）
2. 需要反射读框架类型时，新增 public 的 Support 类，用 `TapeReflect.call(...)`；不要直接引用框架类（agent 不能依赖业务应用 classpath）
3. 在 `TapeInstrumentation` 的 `install*Hooks` 注册 `base().type(named("...")).transform(... Advice.to(X.class).on(...)).installOn(instrumentation)`
4. 注意防双录（父类/子类都命中）与递归抑制（记录动作本身调用的 IO 用 `TapeRuntime.pushSuppress()`/`popSuppress()`）
5. `mvn -q package` 后对应用重跑 `run_with_tape.sh`，用计数验证

### 具体可用的拦截点参考

- **Camel HTTP 出站**（优先选 Exchange 级，避免绑死 HttpClient 版本）：
  - `org.apache.camel.http.common.HttpProducer#process(Exchange)` — 进入前从 Exchange 与 endpoint 取 URL/method/headers/body，退出后从 out message 取 status/headers/body，统一调 `TapeRuntime.recordHttpClient(...)`；Camel 类型全部反射读取。
  - 或 Apache HttpClient：HttpClient 4 `org.apache.http.impl.client.InternalHttpClient#doExecute(HttpHost, HttpRequest, HttpContext)`；HttpClient 5 `org.apache.hc.client5.http.impl.classic.CloseableHttpClient` 的 `doExecute`。注意拦截请求体时不要消耗原实体（用 BufferedHttpEntity 包装）。
- **Camel HTTP 入站**：
  - `camel-servlet`：`org.apache.camel.component.servlet.CamelHttpTransportServlet#service(ServletRequest, ServletResponse)`，用 `HttpServletRequestWrapper` 缓存输入流、`HttpServletResponseWrapper` 缓存输出流，退出时记录。
  - `jetty`/`netty-http`：在对应 consumer/producer 处理入口拦，或统一在 `org.apache.camel.component.http.HttpConsumer`（旧版）/ `HttpProducer` 的 exchange 上处理。
  - 若入口是 Spring Boot `platform-http-starter`，先确认请求是否最终经过 `DispatcherServlet`；用 `http-server` 计数验证。
- **Camel JMS 生产**：
  - `org.apache.camel.component.jms.JmsProducer#process(Exchange)`（`camel-activemq` 的 `ActiveMQProducer` 继承它）；从 exchange 取 `CamelJmsDestinationName`、消息体、headers 调 `TapeRuntime.recordMessage(...)`。
  - 消费：`org.apache.camel.component.jms.JmsConsumer` 或 Spring `MessageListener` 回调，需要自己在 enter 时设置 trace（或接受事件落入 `background.json`）。
- **Camel 通用拦截器替代方案**（不改 agent）：在路由里加 `interceptFrom("jms:*").to("bean:tapeRecorder")`，由自定义 Processor 通过反射调用 `TapeRuntime.recordMessage`；适合少量关键路由的过渡方案。

## 5. 关于 trace 与 background.json

- HTTP 请求的 trace 通过 `X-Tape-Trace-Id` 而来，并在线程内传递给 SQL/文件/出站 HTTP/消息事件，最终写进该请求的 `requests/*.json`。
- MQ 消费、定时任务、启动初始化没有入站 HTTP，线程里没有 trace（或沿用上一个线程的值），事件会进入 `background.json`。
- 因此 MQ 触发的场景**不能指望出现在某个用例的 `events` 里**；对比时按 `background.json` 的事件顺序与内容核对。
- 如果要把 MQ 消费归属到具体用例，需要扩展 agent：在消息 header 中带 `X-Tape-Trace-Id`，消费入口读取后 `pushTrace`/`popTrace`。当前版本未内置。

## 6. 其他注意事项

- 记录器自己写文件时已经抑制（`pushSuppress`），不会出现"录录制器"的递归事件。
- `excludePaths` 用来排除健康检查等噪音，例：`excludePaths=^/actuator(/.*)?$`。
- 大 body 超过 `maxInlineBytes` 会写入 `blobs/<sha256>.bin`，事件里保留 `bodyRef/bodySha256/bodySize`；对比时用 hash 比较。
- 敏感 header（`authorization`、`cookie` 等）会变成 `<redacted>`；用例里仍需要带真实值发请求，只是录制产物里被脱敏。
