# Camel 特性覆盖报告

> 由 `tools/camel_inventory.py` 生成，不要手改。工程：`camel-xml-dsl`

扫描 15 个文件（java 9 · xml 5 · yaml 1），识别 route **18** 条，Camel 元素 **24** 种，映射表覆盖率 **100%**。

| 风险 | 数量 | 含义 |
|---|---|---|
| A | 19 | 语义一一对应，可直接生成 |
| B | 5 | 有语义偏移，必须逐条确认 |
| C | 0 | 不建议硬转，进保留清单 |

## 入口清单

| routeId | 入口 | 组件 | 原文件:行 |
|---|---|---|---|
| `list-orders` | `direct:listOrders` | direct | `src/main/resources/camel/orders.xml:9` |
| `get-order` | `direct:getOrder` | direct | `src/main/resources/camel/orders.xml:14` |
| `create-order` | `direct:createOrder` | direct | `src/main/resources/camel/orders.xml:34` |
| `price-order` | `direct:priceOrder` | direct | `src/main/resources/camel/orders.xml:61` |
| `manual-review` | `direct:manualReview` | direct | `src/main/resources/camel/orders.xml:82` |
| `review-sink` | `seda:reviewQueue` | seda | `src/main/resources/camel/orders.xml:88` |
| `audit-order` | `direct:audit` | direct | `src/main/resources/camel/orders.xml:93` |
| `update-status` | `direct:updateStatus` | direct | `src/main/resources/camel/orders.xml:105` |
| `delete-order` | `direct:deleteOrder` | direct | `src/main/resources/camel/orders.xml:122` |
| `export-order` | `direct:exportOrder` | direct | `src/main/resources/camel/orders.xml:149` |
| `rest-order-list` | `GET /orders` | rest | `src/main/resources/camel/rests.xml:5` |
| `rest-order-get` | `GET /orders/{id}` | rest | `src/main/resources/camel/rests.xml:9` |
| `rest-order-create` | `POST /orders` | rest | `src/main/resources/camel/rests.xml:13` |
| `rest-order-update` | `PUT /orders/{id}/status` | rest | `src/main/resources/camel/rests.xml:17` |
| `rest-order-delete` | `DELETE /orders/{id}` | rest | `src/main/resources/camel/rests.xml:21` |
| `rest-order-export` | `GET /orders/{id}/export` | rest | `src/main/resources/camel/rests.xml:25` |
| `ctx-nightly-reprice` | `timer:reprice?period=60000` | timer | `src/main/resources/camel/route-context.xml:9` |
| `ctx-export-feed` | `timer:exportFeed?period=120000` | timer | `src/main/resources/camel/route-context.xml:19` |

## 元素清单

| 类别 | 元素 | 风险 | Spring 落点 | 次数 | 出现文件 |
|---|---|---|---|---|---|
| config | `getBody` | A | 方法入参 | 2 | StatusBinder.java、ValidateProcessor.java |
| config | `getHeader` | A | @RequestHeader / 参数 | 1 | StatusBinder.java |
| config | `placeholder` | A | ${placeholder} | 1 | orders.xml |
| config | `routeContext` | A | @Configuration 内按组注册 RouteBuilder / 分组 Service | 1 | route-context.xml |
| dataformat | `json` | A | Jackson ObjectMapper | 2 | orders.xml、route-context.xml |
| eip | `choice` | A | if / else if / switch | 5 | orders.xml |
| eip | `convertBodyTo` | A | 类型化方法参数 / ObjectMapper.convertValue | 1 | orders.xml |
| eip | `log` | A | log.info("received {}", body) | 6 | orders.xml、route-context.xml |
| eip | `marshal` | A | @ResponseBody + Jackson | 2 | orders.xml、route-context.xml |
| eip | `onException` | A | @ExceptionHandler（@RestControllerAdvice） | 1 | orders.xml |
| eip | `otherwise` | A | else | 3 | orders.xml |
| eip | `setBody` | A | return "ok" / 赋值 | 10 | StatusBinder.java、orders.xml |
| eip | `setHeader` | A | 局部变量 / DTO 字段 | 12 | ValidateProcessor.java、orders.xml |
| eip | `split` | B | for / Stream.flatMap | 2 | orders.xml、route-context.xml |
| eip | `when` | A | if (条件) | 5 | orders.xml |
| endpoint | `bean` | A | 注入后直接调用 | 11 | orders.xml、rests.xml、route-context.xml |
| endpoint | `direct` | A | 同类私有方法 / 注入 Service 直接调用 | 17 | orders.xml、rests.xml |
| endpoint | `file` | B | @Scheduled 轮询 + Files.move | 1 | route-context.xml |
| endpoint | `process` | A | @Service 方法 | 2 | orders.xml |
| endpoint | `rest` | A | @RestController + @RequestMapping("/orders") | 1 | rests.xml |
| endpoint | `restConfiguration` | B | server.* / spring.jackson.* / server.servlet.context-path | 1 | rest-config.xml |
| endpoint | `seda` | B | @Async + ThreadPoolTaskExecutor / ApplicationEventPublisher | 2 | orders.xml |
| endpoint | `timer` | B | @Scheduled(fixedRate=5000) | 2 | route-context.xml |
| expression | `simple` | A | 方法参数 / 局部变量 | 13 | orders.xml、route-context.xml |

## 映射表缺口

无。所有识别到的元素都能在 `references/camel-mvc-mapping.json` 里找到落点。
