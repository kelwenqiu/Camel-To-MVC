# camel-omnibus — Camel 全量特性示例工程

这个工程不是业务系统，而是**转换器的输入样本**：把 Camel 的入口、EIP、数据格式、表达式、
配置、调度、事务、测试手法在一套能编译、能跑测试的代码里铺开，用来验证两件事：

1. 映射表是否覆盖真实工程会遇到的元素；
2. 转换 Agent 在复杂工程上是否还能保持「一个 route ↔ 一个 Controller/Service」的可比性。

## 规模

| 指标 | 数值 |
|---|---|
| Java 文件 | 35（另有 XML 路由 1 个、YAML 配置 1 个） |
| route | 66 |
| 识别到的 Camel 元素 | 85 种 |
| 映射表覆盖率 | **100%**（无未登记元素） |
| 风险分布 | A 44 · B 38 · C 3 |
| 测试 | 8 个，`mvn test` 全绿 |

覆盖率由 `tools/camel_inventory.py` 实测，结果落在 `.camel-migration/inventory.json`，
可读版是 [`COVERAGE.md`](COVERAGE.md)。

## 覆盖了什么

### 入口（from / REST）

| 类型 | 具体用法 |
|---|---|
| REST DSL | `rest("/orders")` + GET / GET{id} / POST / PUT / DELETE，JSON 绑定、路径参数、query 参数、CORS |
| Servlet | `restConfiguration().component("servlet")`，挂载在 `/api/*` |
| 进程内 | `direct:`、`seda:`（并发消费者） |
| 调度 | `timer:`（period + delay）、`quartz:`（cron 表达式） |
| 文件 | `file:`（move / moveFailed / readLock / include / noop） |
| 消息 | `jms:`（Artemis 内嵌 broker，队列消费 + DLQ）、`kafka:`（autoStartup=false，示例不内置 broker） |
| 数据库 | `sql:`（查询 + 命名参数写入） |
| XML DSL | `src/main/resources/camel/legacy-routes.xml`，与 Java DSL 混用 |

### EIP（50 种）

编排：`choice/when/otherwise`、`split`（parallel + streaming）、`aggregate`（completionSize +
completionTimeout）、`multicast`、`recipientList`（ignoreInvalidEndpoints）、`filter`、`loop`、
`resequence`（batch + timeout）、`routingSlip`、`enrich`、`pollEnrich`、`wireTap`。

可靠性：`onException`（handled / 重投 / 指数退避）、`doTry/doCatch/doFinally`、`errorHandler(deadLetterChannel)`、
`transacted`、`idempotentConsumer`（JDBC 仓储）、`loadBalance(roundRobin)`、`throttle`、
`timePeriodMillis`、`delay`、`onCompletion(modeBeforeConsumer)`、`interceptFrom`。

其它：`setHeader`、`setProperty`、`removeHeaders`、`convertBodyTo`、`setExchangePattern(InOnly)`、
`stop`、`threads`、`streamCaching`、`autoStartup`、`startupOrder`、`routeGroup`、`controlbus`。

### 数据格式（5）

`json`（Jackson）、`jaxb`（XML 往返）、`csv`（头行过滤 + 行解析）、`gzipDeflater` + `base64`（压缩归档）。

### 表达式（9）

`simple`、`header`、`body`、`constant`、`exchangeProperty`、`xpath`、`jsonpath`、`spel`、`method`。

### 配置

`application.yml` 里的 `camel.*`、`{{placeholder}}` 属性占位、`routeId`、`startupOrder`、
`autoStartup`、`routeGroup`、`routeDescription`、`streamCaching`。

### 测试

`@SpringBootTest` + `TestRestTemplate`（REST 契约）、`ProducerTemplate`（direct 入口）、
真实 Artemis 内嵌 broker、H2 + `schema.sql`。

## 为什么这样写

这些约定本身就是「可转换性」的设计，转换后能一对一对照：

| 约定 | 原因 |
|---|---|
| 每个 route 都有稳定 `routeId` | 转换后 `@RouteRef("...")` 可追溯，报告按 routeId 对齐 |
| 业务逻辑放 bean，route 只做编排 | 对应 Controller（编排）与 Service（业务）的天然边界 |
| 校验失败走 `choice` 返回 400，不抛异常 | 预期内分支抛异常会被消息入口当成系统故障重投；MVC 里对应 `ResponseEntity.badRequest()` |
| 系统故障才用 `onException` / DLQ | 与 Spring 的 `@ExceptionHandler` / 重试队列语义对齐 |
| `wireTap` 目标只读不写 body | 旁路不能影响主链路；`onCompletion` 同理会污染响应体，已在代码里标注 |
| 外部依赖可内嵌（Artemis / H2），Kafka 显式关闭 | `mvn test` 不依赖任何外部服务 |

## 跑起来

```bash
cd samples/camel-omnibus
mvn test                 # 8 个测试，含 REST 契约与主链路
mvn spring-boot:run      # 端口 8080
```

```bash
# 下单
curl -s -X POST http://localhost:8080/api/orders \
  -H 'Content-Type: application/json' \
  -d '{"customerId":"C-1","channel":"WEB","lines":[{"sku":"SKU-1","qty":2,"unitPrice":19.9}]}'

# 查询 / 改状态 / 删除
curl -s http://localhost:8080/api/orders/ORD-1001
curl -s -X PUT http://localhost:8080/api/orders/ORD-1001/status \
  -H 'Content-Type: application/json' -d '{"status":"PAID"}'
curl -s -X DELETE http://localhost:8080/api/orders/ORD-1001
```

文件入口：把 CSV 丢进 `target/inbox/`，聚合结果写到 `target/outbox/`：

```csv
sku,qty,unitPrice
SKU-1,2,19.90
SKU-2,1,5.00
```

## 目录

```
src/main/java/com/acme/omnibus/
  route/
    RestOrderRoute.java        REST DSL + 全局异常映射（→ Controller）
    OrderPipelineRoute.java    校验 / 分支 / 并行 / 审计 / 通知（→ Service 编排）
    ResilienceRoute.java       事务 / 幂等 / 重试 / 死信 / 负载均衡
    MessagingRoute.java        JMS + Kafka + SEDA
    FileIngestRoute.java       CSV 接入 + 聚合 + 落盘
    SchedulerRoute.java        timer / quartz / pollEnrich / resequence
    SqlRoute.java              SQL 查询与写入
    HttpRoute.java             http / toD 出站
    FormatRoute.java           jaxb / gzip / base64 / string
    ExpressionRoute.java       xpath / jsonpath / spel / method
    CrossCuttingRoute.java     wireTap 目标 / 审计 / DLQ 兜底
    LifecycleRoute.java        autoStartup / startupOrder / controlbus
  processor/                   OrderValidator、CsvLineProcessor 等纯计算 Processor
  strategy/                    enrich / multicast 聚合策略
  service/                     定价、库存、通知、审计、支付网关、运单
src/main/resources/
  application.yml              camel.* 与业务配置
  camel/legacy-routes.xml      XML DSL 路由
  schema.sql                   H2 表结构
```

## 故意没放进来的

「全量」指覆盖**功能类别**，不是把 300+ component 全部拉进来。以下元素属于转换时的 C 类
（不建议硬转）或需要外部中间件，放在这里会让示例失去可运行性：

| 元素 | 原因 |
|---|---|
| `sftp` / `ftp` / `smb` | 需要真实文件服务器；`file` 已覆盖同类语义 |
| `jpa` / `mybatis` | 需要实体映射与事务边界，`sql` 已覆盖数据访问类 EIP |
| `cxf` / `spring-ws` / `grpc` / `netty` | 协议不同，属保留清单（见映射表 §6） |
| `saga` / `claimCheck` / `dynamicRouter` | C 类，建议用端口接口隔离后绞杀 |
| `circuitBreaker` | 需要 resilience4j 配置，示例里用 `doTry/doCatch` + DLQ 表达同一意图 |

这些在映射表里都有条目，转换时按「保留清单」处理，不生成 MVC 代码。

## 用它验证转换器

```bash
git tag camel-baseline          # 在转换前打基线
python3 tools/camel_inventory.py --repo . --out .camel-migration/inventory.json --strict
# 然后让 camel-to-spring-mvc agent 按 route 清单逐个转换
```

转换完成后重跑 inventory，Camel 元素应只剩「故意没放进来」清单里的那些；不为 0 说明有残留。
