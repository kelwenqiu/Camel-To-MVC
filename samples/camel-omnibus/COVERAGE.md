# Camel 特性覆盖报告

> 由 `tools/camel_inventory.py` 生成，不要手改。工程：`camel-omnibus`

扫描 38 个文件（java 35 · xml 2 · yaml 1），识别 route **66** 条，Camel 元素 **85** 种，映射表覆盖率 **100%**。

| 风险 | 数量 | 含义 |
|---|---|---|
| A | 44 | 语义一一对应，可直接生成 |
| B | 38 | 有语义偏移，必须逐条确认 |
| C | 3 | 不建议硬转，进保留清单 |

## 入口清单

| routeId | 入口 | 组件 | 原文件:行 |
|---|---|---|---|
| `trace-log` | `direct:traceLog` | direct | `src/main/java/com/acme/omnibus/route/CrossCuttingRoute.java:18` |
| `order-audit` | `direct:auditOrder` | direct | `src/main/java/com/acme/omnibus/route/CrossCuttingRoute.java:21` |
| `manual-review` | `direct:manualReview` | direct | `src/main/java/com/acme/omnibus/route/CrossCuttingRoute.java:25` |
| `order-dlq` | `jms:queue:ORDER_DLQ` | jms | `src/main/java/com/acme/omnibus/route/CrossCuttingRoute.java:31` |
| `expr-xml-import` | `direct:xmlOrderImport` | direct | `src/main/java/com/acme/omnibus/route/ExpressionRoute.java:25` |
| `expr-json-import` | `direct:jsonOrderImport` | direct | `src/main/java/com/acme/omnibus/route/ExpressionRoute.java:35` |
| `expr-method` | `direct:resolveCustomer` | direct | `src/main/java/com/acme/omnibus/route/ExpressionRoute.java:43` |
| `expr-spel` | `direct:evaluateSpel` | direct | `src/main/java/com/acme/omnibus/route/ExpressionRoute.java:49` |
| `file-ingest` | `file:{{omnibus.ingest.dir}}?move=.done&moveFailed=.error&readLock=changed` | file | `src/main/java/com/acme/omnibus/route/FileIngestRoute.java:23` |
| `line-aggregate` | `direct:lineAggregate` | direct | `src/main/java/com/acme/omnibus/route/FileIngestRoute.java:34` |
| `format-xml-export` | `direct:exportOrderXml` | direct | `src/main/java/com/acme/omnibus/route/FormatRoute.java:21` |
| `format-gzip` | `direct:compressPayload` | direct | `src/main/java/com/acme/omnibus/route/FormatRoute.java:25` |
| `format-archive` | `direct:archivePayload` | direct | `src/main/java/com/acme/omnibus/route/FormatRoute.java:30` |
| `format-read` | `direct:readArchivedOrder` | direct | `src/main/java/com/acme/omnibus/route/FormatRoute.java:35` |
| `format-string` | `direct:toPlainText` | direct | `src/main/java/com/acme/omnibus/route/FormatRoute.java:42` |
| `http-rates` | `direct:fetchRates` | direct | `src/main/java/com/acme/omnibus/route/HttpRoute.java:19` |
| `http-health` | `direct:healthProbe` | direct | `src/main/java/com/acme/omnibus/route/HttpRoute.java:24` |
| `lifecycle-route` | `seda:lifecycle?concurrentConsumers=1` | seda | `src/main/java/com/acme/omnibus/route/LifecycleRoute.java:17` |
| `control-start` | `direct:startLifecycle` | direct | `src/main/java/com/acme/omnibus/route/LifecycleRoute.java:24` |
| `control-stop` | `direct:stopLifecycle` | direct | `src/main/java/com/acme/omnibus/route/LifecycleRoute.java:27` |
| `jms-order-in` | `jms:queue:ORDER_IN?concurrentConsumers=2` | jms | `src/main/java/com/acme/omnibus/route/MessagingRoute.java:23` |
| `order-event-jms` | `direct:emitOrderEvent` | direct | `src/main/java/com/acme/omnibus/route/MessagingRoute.java:27` |
| `jms-dlq-monitor` | `jms:queue:PAYMENT_DLQ` | jms | `src/main/java/com/acme/omnibus/route/MessagingRoute.java:32` |
| `kafka-order-in` | `kafka:{{omnibus.kafka.topic.orders}}?brokers={{omnibus.kafka.brokers}}&groupId=omnibus&autoOffsetReset=earliest` | kafka | `src/main/java/com/acme/omnibus/route/MessagingRoute.java:36` |
| `kafka-order-out` | `direct:publishOrderEvent` | direct | `src/main/java/com/acme/omnibus/route/MessagingRoute.java:42` |
| `seda-line-queue` | `seda:orderLines?concurrentConsumers=2` | seda | `src/main/java/com/acme/omnibus/route/MessagingRoute.java:48` |
| `order-validate` | `direct:validateOrder` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:28` |
| `order-accept` | `direct:acceptOrder` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:39` |
| `order-persist` | `direct:persistOrder` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:50` |
| `order-notify` | `direct:notifyCreated` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:54` |
| `order-completion-log` | `direct:completionLog` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:60` |
| `channel-web` | `direct:channel-WEB` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:65` |
| `channel-app` | `direct:channel-APP` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:67` |
| `channel-vip` | `direct:channel-VIP` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:69` |
| `order-fanout` | `direct:fanout` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:73` |
| `order-reserve` | `direct:reserveStock` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:78` |
| `order-ship` | `direct:createShipment` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:84` |
| `order-reject` | `direct:rejectOrder` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:91` |
| `batch-replay` | `direct:batchReplay` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:99` |
| `order-settle` | `direct:settle` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:110` |
| `order-as-json` | `direct:orderAsJson` | direct | `src/main/java/com/acme/omnibus/route/OrderPipelineRoute.java:115` |
| `payment-sweep` | `direct:paymentSweep` | direct | `src/main/java/com/acme/omnibus/route/ResilienceRoute.java:44` |
| `payment-process` | `direct:processPayment` | direct | `src/main/java/com/acme/omnibus/route/ResilienceRoute.java:49` |
| `payment-fallback` | `direct:paymentFallback` | direct | `src/main/java/com/acme/omnibus/route/ResilienceRoute.java:65` |
| `payment-audit` | `direct:paymentAudit` | direct | `src/main/java/com/acme/omnibus/route/ResilienceRoute.java:75` |
| `capture-balanced` | `direct:captureBalanced` | direct | `src/main/java/com/acme/omnibus/route/ResilienceRoute.java:79` |
| `acquirer-a` | `direct:acquirerA` | direct | `src/main/java/com/acme/omnibus/route/ResilienceRoute.java:85` |
| `acquirer-b` | `direct:acquirerB` | direct | `src/main/java/com/acme/omnibus/route/ResilienceRoute.java:89` |
| `acquirer-sink` | `direct:acquirerSink` | direct | `src/main/java/com/acme/omnibus/route/ResilienceRoute.java:93` |
| `rest-order-get` | `rest:get:/orders/{id}` | rest | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:53` |
| `rest-order-list` | `rest:get:/orders` | rest | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:55` |
| `rest-order-create` | `rest:post:/orders` | rest | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:57` |
| `rest-order-status` | `rest:put:/orders/{id}/status` | rest | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:60` |
| `rest-order-delete` | `rest:delete:/orders/{id}` | rest | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:63` |
| `order-load` | `direct:loadOrder` | direct | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:67` |
| `order-list` | `direct:listOrders` | direct | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:73` |
| `order-status` | `direct:updateStatus` | direct | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:83` |
| `order-delete` | `direct:deleteOrder` | direct | `src/main/java/com/acme/omnibus/route/RestOrderRoute.java:89` |
| `timer-heartbeat` | `timer:heartbeat?period=60000&delay=45000` | timer | `src/main/java/com/acme/omnibus/route/SchedulerRoute.java:19` |
| `quartz-settlement` | `quartz:nightlySettlement?cron=0+0+2+*+*+?` | quartz | `src/main/java/com/acme/omnibus/route/SchedulerRoute.java:22` |
| `rate-reload` | `direct:reloadRates` | direct | `src/main/java/com/acme/omnibus/route/SchedulerRoute.java:26` |
| `rate-apply` | `direct:applyRates` | direct | `src/main/java/com/acme/omnibus/route/SchedulerRoute.java:36` |
| `event-resequence` | `direct:resequenceEvents` | direct | `src/main/java/com/acme/omnibus/route/SchedulerRoute.java:41` |
| `sql-order-stats` | `timer:orderStats?period=60000&delay=40000` | timer | `src/main/java/com/acme/omnibus/route/SqlRoute.java:16` |
| `sql-stat-row` | `direct:statRow` | direct | `src/main/java/com/acme/omnibus/route/SqlRoute.java:23` |
| `xml-legacy-import` | `-` | xml | `src/main/resources/camel/legacy-routes.xml:9` |

## 元素清单

| 类别 | 元素 | 风险 | Spring 落点 | 次数 | 出现文件 |
|---|---|---|---|---|---|
| config | `autoStartup` | B | @ConditionalOnProperty | 3 | LifecycleRoute.java、MessagingRoute.java |
| config | `getBody` | A | 方法入参 | 4 | CsvLineProcessor.java、OrderValidator.java、StatusIdBinder.java 等 |
| config | `getHeader` | A | @RequestHeader / 参数 | 3 | CsvLineProcessor.java、MissingOrderProcessor.java、StatusIdBinder.java |
| config | `routeDescription` | A | Javadoc | 1 | LifecycleRoute.java |
| config | `routeGroup` | A | 类级注释 / 包划分 | 1 | LifecycleRoute.java |
| config | `routeId` | A | @RouteRef("order-create") 注解 | 65 | CrossCuttingRoute.java、ExpressionRoute.java、FileIngestRoute.java 等 |
| config | `startupOrder` | B | @DependsOn / @Order | 1 | LifecycleRoute.java |
| config | `streamCaching` | A | 无需（MVC 无流式 body） | 1 | OrderPipelineRoute.java |
| dataformat | `base64` | A | Base64.getEncoder() | 4 | FormatRoute.java |
| dataformat | `csv` | B | OpenCSV / Jackson CSV | 2 | FileIngestRoute.java |
| dataformat | `gzipDeflater` | A | GZIPOutputStream | 4 | FormatRoute.java |
| dataformat | `jaxb` | B | JAXB / Jackson XML | 6 | ExpressionRoute.java、FormatRoute.java |
| dataformat | `json` | A | Jackson ObjectMapper | 18 | ExpressionRoute.java、FileIngestRoute.java、HttpRoute.java 等 |
| eip | `aggregate` | C | Collectors.groupingBy / 有状态 Service | 1 | FileIngestRoute.java |
| eip | `backOffMultiplier` | A | @Backoff(multiplier=2) | 2 | ResilienceRoute.java |
| eip | `batch` | B | 先缓冲再排序（不能流式） | 1 | SchedulerRoute.java |
| eip | `choice` | A | if / else if / switch | 7 | ExpressionRoute.java、OrderPipelineRoute.java、ResilienceRoute.java 等 |
| eip | `completionSize` | A | 分批 10 条 | 1 | FileIngestRoute.java |
| eip | `completionTimeout` | B | 定时 flush / 超时兜底 | 1 | FileIngestRoute.java |
| eip | `convertBodyTo` | A | 类型化方法参数 / ObjectMapper.convertValue | 3 | FormatRoute.java、HttpRoute.java、OrderPipelineRoute.java |
| eip | `delay` | B | ScheduledExecutorService / Thread.sleep（禁止） | 1 | OrderPipelineRoute.java |
| eip | `doCatch` | A | catch (Exception e) | 1 | ResilienceRoute.java |
| eip | `doFinally` | A | finally | 1 | ResilienceRoute.java |
| eip | `doTry` | A | try { | 1 | ResilienceRoute.java |
| eip | `end` | A | } | 19 | ExpressionRoute.java、FileIngestRoute.java、OrderPipelineRoute.java 等 |
| eip | `enrich` | B | Service 组合调用（先取再合并） | 1 | OrderPipelineRoute.java |
| eip | `filter` | A | if (...) { ... } 或提前 return | 5 | ExpressionRoute.java、FileIngestRoute.java、OrderPipelineRoute.java 等 |
| eip | `handled` | A | catch 后不再抛出 | 2 | RestOrderRoute.java |
| eip | `idempotentConsumer` | B | 唯一约束 + 幂等表 / Redis SETNX | 1 | ResilienceRoute.java |
| eip | `ignoreInvalidEndpoints` | B | 未匹配目标忽略并告警 | 1 | OrderPipelineRoute.java |
| eip | `loadBalance` | C | AtomicInteger 轮询 / Spring 的 @LoadBalanced | 1 | ResilienceRoute.java |
| eip | `log` | A | log.info("received {}", body) | 20 | CrossCuttingRoute.java、ExpressionRoute.java、FileIngestRoute.java 等 |
| eip | `loop` | A | for (int i=0;i<3;i++) | 1 | OrderPipelineRoute.java |
| eip | `marshal` | A | @ResponseBody + Jackson | 7 | FileIngestRoute.java、FormatRoute.java、MessagingRoute.java 等 |
| eip | `maxPoolSize` | B | setMaxPoolSize(20) | 1 | OrderPipelineRoute.java |
| eip | `maximumRedeliveries` | B | @Retryable(maxAttempts=4) | 2 | ResilienceRoute.java |
| eip | `modeBeforeConsumer` | B | @AfterReturning（返回前执行） | 1 | OrderPipelineRoute.java |
| eip | `multicast` | B | 遍历 handler 列表（串行/并行） | 1 | OrderPipelineRoute.java |
| eip | `onCompletion` | B | finally / @AfterReturning | 1 | OrderPipelineRoute.java |
| eip | `otherwise` | A | else | 6 | ExpressionRoute.java、OrderPipelineRoute.java、ResilienceRoute.java 等 |
| eip | `parallelProcessing` | B | parallelStream() 或显式 Executor | 2 | OrderPipelineRoute.java |
| eip | `pollEnrich` | B | @Scheduled 拉取 / 一次性查询 | 1 | SchedulerRoute.java |
| eip | `recipientList` | B | Map<String, Handler> 策略分发 | 1 | OrderPipelineRoute.java |
| eip | `redeliveryDelay` | A | @Retryable(backoff=@Backoff(delay=2000)) | 2 | ResilienceRoute.java |
| eip | `removeHeaders` | A | 删除 | 1 | OrderPipelineRoute.java |
| eip | `resequence` | C | DB 排序 / 有状态缓冲区 | 1 | SchedulerRoute.java |
| eip | `roundRobin` | A | AtomicInteger 取模轮询 | 1 | ResilienceRoute.java |
| eip | `setBody` | A | return "ok" / 赋值 | 15 | CsvLineProcessor.java、StatusIdBinder.java、CrossCuttingRoute.java 等 |
| eip | `setExchangePattern` | B | void 方法 / 异步发送 | 1 | MessagingRoute.java |
| eip | `setHeader` | A | 局部变量 / DTO 字段 | 24 | CsvLineProcessor.java、OrderValidator.java、CrossCuttingRoute.java 等 |
| eip | `setProperty` | A | 局部变量 | 2 | OrderPipelineRoute.java、ResilienceRoute.java |
| eip | `split` | B | for / Stream.flatMap | 3 | FileIngestRoute.java、OrderPipelineRoute.java、SqlRoute.java |
| eip | `streaming` | B | Stream / Iterator 惰性遍历 | 3 | FileIngestRoute.java、OrderPipelineRoute.java、SqlRoute.java |
| eip | `threads` | B | ThreadPoolTaskExecutor(core=5) | 1 | OrderPipelineRoute.java |
| eip | `throttle` | B | Resilience4j RateLimiter / Bucket4j | 1 | OrderPipelineRoute.java |
| eip | `throwException` | A | throw new OrderException() | 1 | ResilienceRoute.java |
| eip | `timePeriodMillis` | B | RateLimiter 的刷新周期 | 1 | OrderPipelineRoute.java |
| eip | `timeout` | B | 超时 flush 定时器 | 1 | SchedulerRoute.java |
| eip | `transacted` | B | @Transactional（Service public 方法） | 1 | ResilienceRoute.java |
| eip | `unmarshal` | A | @RequestBody / ObjectMapper.readValue | 11 | ExpressionRoute.java、FileIngestRoute.java、FormatRoute.java 等 |
| eip | `useExponentialBackOff` | A | @Backoff(multiplier=2) | 2 | ResilienceRoute.java |
| eip | `when` | A | if (条件) | 7 | ExpressionRoute.java、OrderPipelineRoute.java、ResilienceRoute.java 等 |
| eip | `wireTap` | B | ApplicationEventPublisher.publishEvent + @Async 监听 | 2 | OrderPipelineRoute.java |
| endpoint | `bean` | A | 注入后直接调用 | 18 | CrossCuttingRoute.java、OrderPipelineRoute.java、ResilienceRoute.java 等 |
| endpoint | `controlbus` | B | Actuator 端点 | 2 | LifecycleRoute.java |
| endpoint | `direct` | A | 同类私有方法 / 注入 Service 直接调用 | 91 | CrossCuttingRoute.java、ExpressionRoute.java、FileIngestRoute.java 等 |
| endpoint | `file` | B | @Scheduled 轮询 + Files.move | 5 | FileIngestRoute.java、FormatRoute.java、SchedulerRoute.java 等 |
| endpoint | `http` | B | RestClient / RestClient.Builder | 2 | HttpRoute.java |
| endpoint | `jms` | A | @JmsListener(destination="orders") | 5 | CrossCuttingRoute.java、MessagingRoute.java、ResilienceRoute.java |
| endpoint | `kafka` | B | @KafkaListener(topics="orders", groupId="g1") | 2 | MessagingRoute.java |
| endpoint | `process` | A | @Service 方法 | 6 | FileIngestRoute.java、OrderPipelineRoute.java、RestOrderRoute.java |
| endpoint | `quartz` | B | @Scheduled(cron="...") 或 Quartz JobDetail | 1 | SchedulerRoute.java |
| endpoint | `seda` | B | @Async + ThreadPoolTaskExecutor / ApplicationEventPublisher | 3 | FileIngestRoute.java、LifecycleRoute.java、MessagingRoute.java |
| endpoint | `sql` | B | @Scheduled + Repository | 2 | SqlRoute.java |
| endpoint | `timer` | B | @Scheduled(fixedRate=5000) | 2 | SchedulerRoute.java、SqlRoute.java |
| endpoint | `toD` | B | RestClient + URI 模板 | 1 | HttpRoute.java |
| expression | `body` | A | 方法入参 | 8 | FileIngestRoute.java、ResilienceRoute.java、RestOrderRoute.java 等 |
| expression | `constant` | A | 字面量 | 14 | CrossCuttingRoute.java、OrderPipelineRoute.java、ResilienceRoute.java 等 |
| expression | `exchangeProperty` | A | 局部变量 | 3 | ResilienceRoute.java |
| expression | `header` | A | @RequestHeader("x") / 方法参数 | 10 | ExpressionRoute.java、FileIngestRoute.java、OrderPipelineRoute.java 等 |
| expression | `jsonpath` | B | Jackson JsonNode / JsonPath | 1 | ExpressionRoute.java |
| expression | `method` | A | 直接调用 Bean 方法 | 1 | ExpressionRoute.java |
| expression | `simple` | A | 方法参数 / 局部变量 | 13 | CrossCuttingRoute.java、FileIngestRoute.java、FormatRoute.java 等 |
| expression | `spel` | A | SpEL 表达式 | 4 | ExpressionRoute.java |
| expression | `xpath` | B | XPath / JAXB 取值 | 1 | ExpressionRoute.java |

## 映射表缺口

无。所有识别到的元素都能在 `references/camel-mvc-mapping.json` 里找到落点。
