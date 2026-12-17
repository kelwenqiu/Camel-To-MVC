# Tape：本地 record 行为录制 Agent

> 本目录位于 Camel-To-MVC 仓库的 `tape/`，是多 Agent 协作流程的录制运行时；OpenCode 的 agent 与 skill 位于上级目录 `.opencode/`，配套流程见根目录 README 的「OpenCode 多 Agent 协作（Tape 录制验收）」。

Tape 是一个 Java Agent（`-javaagent`），用于在本地启动应用（尤其 Spring Boot）并跑 API 测试时，**把每一次 API 的输入以及所有副作用输出记录到磁盘文件**：

- 入站 API 请求 / 响应（`http-server`）
- 出站 HTTP 调用（`http-client`）
- 数据库 SQL 与结果集（`sql`）
- 文件读写（`file`）
- 消息 / 事件（`message`：Spring 事件、Kafka、RabbitMQ，及自定义接入点）

Agent 只做**记录**，不做断言、不对比、不回放、不阻断业务。产物是结构化的 JSONL + blob 文件，方便人工查看或交给其他工具消费。

---

## 目录结构

```
tape/
├── tape-runtime/    零依赖运行时（bootstrap 加载）：配置、事件落盘、blob、trace 上下文
├── tape-agent/      Java Agent 入口、ByteBuddy 埋点、JDBC 代理、框架适配
├── examples/
│   └── sample-springboot/   Spring Boot 3.3.5 示例（HTTP + RestTemplate + H2 + 文件 + 领域事件）
├── scripts/demo.sh   录制演示脚本
└── docs/design.md    实现设计与扩展说明
```

## 构建

需要 JDK 17+ 与 Maven 3.9+。

```bash
cd tape                  # 在仓库根目录执行
mvn -q package           # 产出 tape/tape-agent/target/tape-agent.jar
mvn test                 # 运行 runtime 单元测试（落盘、脱敏、blob、message）
```

## 快速演示

```bash
./scripts/demo.sh          # 首次会自动构建 agent 与示例应用
./scripts/demo.sh --build  # 强制重新构建
```

脚本用 Agent 启动示例应用，执行 7 个 API 请求（查商品、两次下单、查订单、读确认文件、RestClient 出站调用），然后把录制产物写入 `recordings/baseline/`（每次请求一个格式化 JSON：`requests/*.json`，以及 `background.json`、`blobs/`、`manifest.json`）并打印摘要。仓库中已保留一份完整示例产物。

## 使用方式

### 1. 启动应用并挂载 Agent

```bash
java -javaagent:/abs/path/tape-agent.jar=@/abs/path/tape.properties \
     -Dtape.dir=/abs/path/runs \
     -Dtape.run=my-run \
     -Dtape.fileRoot=/abs/path/app-files \
     -jar target/app.jar
```

Agent 参数有三种写法（后者覆盖前者，`-Dtape.*` 优先级最高）：

- `key=value,key=value`（如 `-javaagent:tape-agent.jar=dir=./runs,run=before,jdbc=true`）
- `@/abs/path/tape.properties`（properties 文件，key 不带 `tape.` 前缀）
- `-Dtape.<key>=<value>` 系统属性

### 2. 配置项

| key | 默认 | 说明 |
| --- | --- | --- |
| `dir` | `./tape-runs` | 输出根目录，每次启动创建一个 `<run>` 子目录 |
| `run` | 时间戳 | run 名称；目录已存在时追加 `-2`、`-3` 等后缀 |
| `enabled` | `true` | 总开关，`false` 时完全不埋点 |
| `httpServer` | `true` | 录制入站 HTTP（Spring MVC `DispatcherServlet`） |
| `httpClient` | `true` | 录制出站 HTTP（`RestTemplate`） |
| `jdbc` | `true` | 录制 JDBC SQL 与参数 / 结果集 |
| `file` | `true` | 录制文件读写 |
| `message` | `true` | 录制消息 / 事件（Spring 事件、Kafka、RabbitMQ） |
| `maxInlineBytes` | `262144` | 超过此大小的 body / 文件内容 / 消息体写入 `blobs/<sha256>.bin`，事件里只留 `*Ref` 与 hash |
| `maxSqlRows` | `10000` | 单次查询最多记录的行数，超出置 `rowsTruncated=true` |
| `fileRoot` | 空（全部） | 只记录此目录下的文件操作，路径转为相对路径（强烈建议设置，避免 JDK/临时文件噪音） |
| `redactHeaders` | `authorization,cookie,set-cookie,proxy-authorization` | 值替换为 `<redacted>` 的 header（大小写不敏感，同时作用于消息 headers） |
| `excludePaths` | 空 | 入站请求路径正则，逗号分隔，命中的请求不记录（如 `^/actuator(/.*)?$`） |
| `debug` | `false` | 打印 ByteBuddy 转换日志与内部错误堆栈 |

### 3. 录制产物

**按一次请求一个 JSON 文件存放**，并做了缩进格式化（pretty JSON，2 空格），方便直接阅读和 diff：

```
runs/my-run/
├── manifest.json                run 元信息、配置、状态（running / finished）、计数、layout 说明
├── requests/
│   ├── 0022-POST-api-orders.json     每次入站 HTTP 请求一个文件（文件名 = seq-方法-路径 slug）
│   ├── 0025-GET-api-orders-1.json
│   └── ...
├── background.json              没有入站请求归属的事件（启动阶段 SQL、定时任务、无 trace 的文件/消息等）
└── blobs/<sha256>.bin           超过 maxInlineBytes 的 body / 文件内容 / 消息体原文
```

每个 `requests/*.json` 的结构（格式化后）：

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

- `request` / `response` 就是该次 API 的输入与输出；`events` 是该请求内按 `seq` 顺序发生的所有副作用事件（`sql` / `http_client` / `file` / `message`）。
- 每个事件文件在事件发生时即时重写（先写 `.tmp` 再原子替换），进程异常退出也能保留已完成的事件；`background.json` 结构为 `{"runId": "...", "events": [...]}`。
- `manifest.json` 记录 `requestFiles`（请求数）、`backgroundEvents`（后台事件数）、`counts`（各类别事件总数）以及 `layout` 说明。
- 公共 payload 字段：`body*` / `content*` / `payload*` 包含内联内容（文本 UTF-8 或 base64）、`*Encoding`、`*Size`、`*Sha256`、`*Truncated`、`*Ref`。
- headers 统一小写，`redactHeaders` 命中的值替换为 `<redacted>`（HTTP 请求/响应与消息 headers 都适用）。

**Trace 关联**：入站请求读取 `X-Tape-Trace-Id` 头（没有则生成），在该请求线程内通过 ThreadLocal 传递给出站 HTTP、SQL、文件、消息事件；出站 `RestTemplate` 会把 trace 头透传到下游。没有入站 trace 的事件（如启动阶段）进入 `background.json`。每个入站请求缺少 trace 时自动生成，保证一次请求一个文件。

### 4. 记录的消息类型

| channel | 拦截点 | 说明 |
| --- | --- | --- |
| `spring-event` | `AbstractApplicationContext#publishEvent(Object, ResolvableType)` | 进程内 Spring 事件；`target` 为事件类名，`payload` 为事件 `toString()`（示例应用中的 `OrderCreatedEvent` 即通过此方式记录） |
| `kafka` | Spring Kafka `KafkaTemplate#doSend(ProducerRecord)` | 记录 topic、partition、key、headers、value；异步发送失败回调里的异常不在此捕获 |
| `rabbitmq` | Spring AMQP `RabbitTemplate#doSend(String, String, Message, CorrelationData)` | 记录 exchange、routingKey、消息 headers、content-type、body |

其他消息中间件（JMS、MQ、邮件等）可在业务代码或自己的 Agent 中直接调用运行时公开方法接入（见下文"自定义事件"）。

### 5. 自定义事件

`TapeRuntime.recordMessage` 是公开 API（bootstrap 可见），可直接在应用代码或自定义 Advice 中调用：

```java
TapeRuntime.recordMessage(
    TapeRuntime.currentTraceId(),      // traceId
    System.nanoTime(),                  // 开始时间（用于 durationMs）
    "jms",                              // channel
    "send",                             // operation
    "queue:orders",                     // target
    Map.of("correlation-id", "abc"),    // headers（自动脱敏）
    "application/json",                 // contentType
    payloadBytes,                       // byte[]，可空
    null);                              // error（异常信息，成功传 null）
```

应用若未依赖 `tape-runtime`，也可以只通过反射调用，或直接扩展 `TapeInstrumentation` 添加 Advice（步骤见 `docs/design.md`）。

## 示例应用

`examples/sample-springboot` 是一个最小 Spring Boot 应用，一次下单链路同时覆盖五类录制事件：

- `GET /api/products/{sku}` → H2 查询
- `POST /api/orders` → 校验 → 查产品 → `RestTemplate` 调内部"第三方定价服务"（`/quote`）→ 插入订单 → `Files.writeString` 写确认文件 → 发布 `OrderCreatedEvent`
- `POST /api/echo` → 通过 Spring 6 `RestClient` POST 调用内部"第三方" `/echo`，演示 RestClient 请求体/响应体录制
- `GET /api/orders/{id}`、`GET /api/orders/{id}/confirmation` → 查询数据库 / `Files.readString` 读文件

运行 `scripts/demo.sh` 可看到一次 run 中每类事件的实际 JSON 样例。

## OpenCode skill：Camel → MVC 一致性录制

仓库（上级目录）内置 `.opencode/skills/camel-mvc-parity/`，把"Camel 迁移到 Spring MVC 前后的功能确定性测试"固化成可复用流程：

1. `scripts/scan_routes.py` 扫描代码生成 `<project>/parity-tests/api-inventory.json`
2. `scripts/generate_cases.py` 根据清单与源码（DTO 字段、seed、状态码、鉴权注解）生成 `parity-tests/cases/all.json` 骨架（happy / validation / not-found / unauthorized / MQ trigger 草稿），再按 `references/test-design.md` 审查补齐
3. `scripts/run_with_tape.sh` 挂 Tape agent 启动应用、执行用例、优雅停止并校验
4. `scripts/verify_run.py` 校验录制完整性（manifest 状态、用例覆盖率、类别计数）

把上级目录的 `.opencode/skills/camel-mvc-parity/` 复制到目标项目根目录的 `.opencode/skills/` 或用户级 `~/.config/opencode/skills/` 即可被 OpenCode 发现。流程、参数与注意事项见该目录下的 `SKILL.md`；Camel 栈的埋点覆盖与缺口见 `references/tape-coverage.md`。

### 多 Agent 协作（OpenCode Agents）

上级目录 `.opencode/agents/` 下定义了 5 个 agent，由 `camel-mvc-orchestrator`（primary）统一编排：

| Agent | 模式 | 职责 |
| --- | --- | --- |
| `camel-mvc-orchestrator` | primary | 六步流程编排、gate 检查、失败回退、最终汇报（不直接改代码/跑命令） |
| `camel-mvc-test` | subagent | 第 1 步扫描代码并生成全覆盖用例脚本；第 3 步录制 before；第 5 步用同一脚本录制 after |
| `camel-mvc-stub` | subagent | 第 2 步根据代码识别的 HTTP/MQ 下游生成确定性 stub、compose、MQ 发送脚本、reset.sh |
| `camel-to-spring-mvc` | subagent | 第 4 步执行 Camel → Spring MVC 转换。本体来自 [Camel-To-MVC](https://github.com/kelwenqiu/Camel-To-MVC)，配套 skill `camel-to-spring-mvc` 提供 333 条映射表与盘点/骨架/三列报告脚本；行为基线改用 Tape `recordings/before` |
| `camel-mvc-qa` | subagent | 第 6 步运行对比、逐条 review 差异、输出 `parity-tests/qa/qa-report.md`（PASS/FAIL/NEEDS_REVIEW） |

流程：

```
test(生成脚本) → stub(生成 stub) → test(录制 before) → camel-to-spring-mvc(代码转换) → test(录制 after) → qa(对比评审)
```

使用方法：在目标项目根目录保留上级目录 `.opencode/agents/` 与 `.opencode/skills/camel-mvc-parity/`、`.opencode/skills/camel-to-spring-mvc/`，在 OpenCode 中切换到 `camel-mvc-orchestrator`（或直接说"用 camel-mvc-orchestrator 做 Camel→MVC 迁移的录制验收"），提供项目路径、app jar、端口、健康检查、`tape-agent.jar` 与 `tape.properties` 等参数即可。产物目录（`parity-tests/` 与 `recordings/`）及 gate 详见 `.opencode/skills/camel-mvc-parity/references/workflow.md`，stub 与 QA 规范见 `stub-guide.md`、`qa-review.md`。

转换 agent 额外要求（详见上级目录 `.opencode/agents/camel-to-spring-mvc.md`）：阶段 0–2 先盘点（`camel_inventory.py --strict`，unmapped 必须为 0）并产出 `docs/camel-migration-plan.md` + `.camel-migration/mapping.json`；阶段 3 用 `camel_scaffold.py` 生成 L1/L2 骨架再补 L3；阶段 5 用 `camel_diff_report.py --fail-under 0.9 --strict-unmapped` 出三列报告；行为比对仍由 QA 用 `compare_runs.py` 对 Tape 前后录制完成。迁移时下游 HTTP 必须保持 `RestTemplate`/`RestClient`、MQ 生产使用 `KafkaTemplate`/`RabbitTemplate`（JMS 需先补 Tape 埋点），并保留 stub 注入的配置键名。

## 已知限制

- HTTP 入站只覆盖 Spring MVC `DispatcherServlet`（含 Spring Boot 3 fat jar）；WebFlux、Servlet 过滤器中直接返回的响应不在范围内。
- HTTP 出站覆盖 `RestTemplate`（Spring 6.1 的 `execute` 4 参 / 5 参 `doExecute` 路径）与 `RestClient` 等 Spring `ClientHttpRequest` 体系客户端；未覆盖 `WebClient`（Reactive）、JDK `HttpClient` 直接调用、OkHttp、Apache HttpClient 原生调用等。
- JDBC 通过包装 `Driver.connect` 返回代理实现，依赖 `Connection.createStatement`/`prepareStatement`、`ResultSet` 常见 getter；批量 `addBatch` 的 SQL 文本无法被代理拿到时只记录参数与执行结果。
- 文件覆盖 `FileInputStream`/`FileOutputStream(File)`（`FileReader`/`FileWriter` 底层走这两个流）、`Files.readAllBytes`/`Files.write(Path, byte[], OpenOption[])`、`Files.readString`/`Files.writeString`；未覆盖 NIO `FileChannel`、`RandomAccessFile`、`Files.newBufferedReader`/`newBufferedWriter` 等直接通道用法。未设置 `fileRoot` 时会产生较多噪音。
- 消息只内置 Spring 事件、Spring Kafka `KafkaTemplate`、Spring AMQP `RabbitTemplate`；Kafka 异步发送失败回调中的异常不会回填到事件；JMS / 其他 MQ 需自定义接入。
- 多线程/异步请求中下游事件归属依赖线程上下文传递；未显式传递 trace 的异步任务 `traceId` 可能为 `null` 或最近一次入站 trace。
- 仅支持 Java 17+（编译目标 17）；需要 `-javaagent` 权限，不支持 native image。

## 扩展

见 [docs/design.md](docs/design.md)（bootstrap 类加载隔离、埋点位置、运行时数据流、新增埋点类别 / 框架适配的步骤）。
