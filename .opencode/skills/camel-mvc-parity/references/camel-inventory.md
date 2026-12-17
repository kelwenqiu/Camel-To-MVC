# Camel 入口盘点清单

扫描脚本只能做正则匹配。生成测试用例前，按下面的清单对照代码逐项确认，避免漏掉 API 或 MQ 入口。

## 1. HTTP 入口可能出现的位置

| 位置 | 线索 | 备注 |
| --- | --- | --- |
| Camel REST DSL（Java） | `rest("/orders").post("/").to(...)`、`restConfiguration().contextPath("/api")` | contextPath 需要拼到路径前 |
| Camel REST DSL（XML） | `<rest path="/orders"><post path="/">` | `<camelContext>` 里的 `<restConfiguration>` 也要看 |
| Camel servlet 组件 | `from("servlet:///orders")` | 实际 URL = servlet 映射路径 + `server.servlet.context-path` + 该 path |
| Camel jetty 组件 | `from("jetty:http://0.0.0.0:8080/orders")` | 端口可能不是主端口的 8080；注意 `jetty:http://...` 的 host/port |
| Camel platform-http | `from("platform-http:/orders")`（Spring Boot） | 路径同样要加 `context-path` |
| Camel netty-http / undertow | `from("netty-http:http://...")` | 可能是单独的端口 |
| CXF-RS / CXF | `from("cxfrs:bean:...")`，资源类上 `@Path("/orders")`、`@GET/@POST` | 路径在 JAX-RS 注解里而非路由里 |
| Spring MVC（迁移目标侧） | `@RequestMapping("/api")` + `@GetMapping("/x")` | 扫描脚本支持类级前缀，但占位符/常量类需要人工拼 |
| 自定义 Servlet / Filter | `extends HttpServlet`、`@WebServlet` | 脚本扫不到，需人工补充 |

还要检查：
- 配置文件里的占位符：`{{api.base.path}}`、`${api.path}`、`application.properties` 里的 `camel.*` 配置
- `server.servlet.context-path`、`management.server.port`（健康检查端口可能不同）
- 鉴权：Basic、Bearer、`X-Tenant-Id` 等自定义头；未鉴权请求的 401/403 也要作为用例
- Content-Type：同一路径可能同时支持 JSON 与 XML，或上传 multipart
- HTTP 方法：PUT/DELETE/PATCH/HEAD 别漏
- 动态路径：`{id}`、`{sku}` 记为占位符；用例里用真实存在的 seed 值

## 2. MQ 入口/出口可能出现的位置

| 方向 | 线索 | 说明 |
| --- | --- | --- |
| 消费入口 | `from("jms:queue:orders")`、`from("activemq:queue:...")`、`from("sjms:queue:...")`、`from("spring-rabbitmq:...")`、`from("kafka:...")` | 每个都要有测试：向队列发一条消息触发消费，再验证下游行为（HTTP 调用/出站消息/文件） |
| 生产出口 | `.to("jms:queue:...")`、`.to("activemq:...")`、`.to("kafka:...")`、`ProducerTemplate.send...` | 用例断言消息内容与目标，录制里表现为 `message` 事件或 `events` 项 |
| 配置里的队列名 | `orders.queue=...`、`jms.queue.name=...` | 实际队列名常来自配置，别硬编码错 |
| 消息格式 | JSON / 文本 / 对象序列化（JMS `ObjectMessage`） | 触发消息必须与真实生产者格式一致，否则消费端反序列化失败 |

生成 MQ 触发用例时的注意点：
- `command` 用项目实际使用的客户端/脚本发消息；本地 broker 需要提前启动并可连通
- 发完消息要留 `settleMs`（1000–3000ms），确保异步消费在应用停止前完成
- 消息 header 里如果有 `correlationId`/`traceId` 之类字段，按真实值填
- 每次录制前清空队列/topic，防止旧消息被消费造成顺序错乱

## 3. 下游目标（用于固定 stub）

`<to uri>` / `.to()` 中 `http`、`http4`、`http5`、`cxf`、`jms`、`activemq`、`kafka` 等目标要单独列出来，确认：

- HTTP 下游：base URL 可配置，且有固定返回的 stub（WireMock mapping 或本地替身）
- MQ 下游：本地 broker 的 exchange/queue/topic 存在，且每次录制前状态干净
- 同一目标在两次录制里地址、端口完全一致

## 4. 完成标准

- [ ] 所有 HTTP 入口（含非 REST DSL 的 servlet/jetty/CXF 入口）都有 `METHOD + path`
- [ ] 所有 MQ 消费入口都有一条 trigger 用例
- [ ] 下游 HTTP/MQ 目标都有固定的本地地址
- [ ] 鉴权、Content-Type、context path 已经算进路径与请求头
- [ ] 与代码负责人确认过清单，没有遗漏的对外 API
