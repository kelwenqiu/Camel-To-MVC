# Camel → Spring Boot MVC 映射表（全量）

> 本文件由 `tools/build_mapping_ref.py` 生成，不要手改；改表请改脚本里的 `DATA`。

共 **333** 条映射：端点 158 · EIP 93 · 数据格式 22 · 表达式 19 · 配置 33 · 测试 8。

**风险等级**（决定这条映射怎么用）：

| 等级 | 含义 | 处理方式 |
|---|---|---|
| **A** | 语义一一对应，机械可转 | 直接生成，报告里标 `ok` 即可 |
| **B** | 可转，但有语义偏移（配置/并发/事务/契约） | 必须写审查意见，逐项确认 |
| **C** | 不建议硬转，翻译后「看着对、跑着不对」 | 进保留清单，用适配器隔离 |

## 速查卡

| Camel | Spring Boot MVC |
|---|---|
| `from("http://…") / rest("/x")` | @RestController + @GetMapping/@PostMapping |
| `.process(...) / .bean(xxx)` | @Service 方法 |
| `.marshal() / .unmarshal()` | Jackson / Gson / 手动 DTO 转换 |
| `.choice().when()` | if / switch / 策略模式 |
| `.split()` | 循环遍历 List |
| `.aggregate()` | Collectors.groupingBy / 聚合方法 |
| `.to("kafka:xxx")` | KafkaTemplate |
| `.to("jms:queue:xxx")` | JmsTemplate |
| `.to("http://…")` | RestClient |
| `.wireTap(...)` | ApplicationEventPublisher + @Async |
| `.transacted()` | @Transactional |
| `onException(...)` | @ExceptionHandler / @RestControllerAdvice |
| `from("jms:…")` | @JmsListener |
| `from("kafka:…")` | @KafkaListener |
| `from("timer:…")` | @Scheduled(fixedRate/delay) |
| `from("quartz:…") / cron:` | @Scheduled(cron) |
| `from("file:…")` | @Scheduled 轮询 + WatchService |
| `from("direct:…")` | 同类方法调用 |
| `from("seda:…") / vm:` | @Async + ThreadPoolTaskExecutor |
| `Exchange.HTTP_RESPONSE_CODE` | ResponseEntity.status(...) |
| `{{placeholder}}` | ${placeholder} |
| `ProducerTemplate.requestBody(…)` | 注入 Service 直接调用 |

## 按类别查看

- **端点（Endpoint / Component）**：一、HTTP 入口 · 二、消息与事件入口 · 三、文件与批处理入口 · 四、进程内通道 · 五、调用外部系统的出站端点 · 六、协议与 SaaS 接入（长尾 component）
- **EIP（企业集成模式）**：七、路由与分发（EIP） · 八、异常与可靠性 · 九、并发与线程 · 十、拦截与横切
- **数据格式（Data Format）**：十一、数据格式
- **表达式（Expression）**：十二、表达式语言
- **配置与生命周期**：十三、配置与生命周期 · 十五、XML DSL 结构
- **测试**：十四、测试

## 一、HTTP 入口

*端点（Endpoint / Component） · 24 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `rest("/orders")` | @RestController + @RequestMapping("/orders") | 一个 rest() 配置段 → 一个 Controller；子资源用嵌套 @RequestMapping | 类名前缀不变（OrderRoute → OrderController），方法顺序 = DSL 顺序 | A |
| `restConfiguration()` | server.* / spring.jackson.* / server.servlet.context-path | port→server.port；bindingMode(json)→Jackson；component(servlet\|jetty\|undertow\|netty-http)→对应 starter；contextPath→context-path | 配置项逐条对照进迁移计划，删除项要写明去向 | B |
| `.get()` | @GetMapping | HTTP 方法、路径逐字一致，不做动词"优化" | 方法名 = routeId 的驼峰形式，如 order-get → getOrder | A |
| `.post()` | @PostMapping | 同上；注意原 DSL 默认 200，MVC 常写 201，属契约变更 | 返回码必须显式声明，不给默认值 | B |
| `.put()` | @PutMapping | 同上 | 同上 | A |
| `.delete()` | @DeleteMapping | 同上 | 同上 | A |
| `.patch()` | @PatchMapping | 同上 | 同上 | A |
| `.path("/{id}")` | @GetMapping("/{id}") + @PathVariable("id") | 变量名逐字一致，含大小写 | 参数名写在注解里，别依赖 -parameters 编译参数 | A |
| `.queryParam("status")` | @RequestParam(name="status", required=false) | Camel 的 queryParam 默认可选，MVC 默认必填，必须显式 required=false | 必填项还原 required=true，并在测试里覆盖缺失场景 | B |
| `.consumes(APPLICATION_JSON_VALUE)` | @PostMapping(consumes=...) | content-type 集合不变 | 请求体解析失败的行为要对照（Camel 415 vs MVC 415） | A |
| `.produces(APPLICATION_JSON_VALUE)` | @PostMapping(produces=...) | 同上 | 同上 | A |
| `.type(Order.class)` | @RequestBody Order | 保留原 DTO，不合并、不裁剪字段 | DTO 类名与字段名不变，保证左右对照可读 | A |
| `.outType(Order.class)` | 方法返回类型 | 泛型要还原，List<Order> 不能退化成 Object | 同上 | A |
| `.responseMessage()` | @ApiResponse / 方法 Javadoc | 仅文档用途，迁移时可以保留描述 | 不参与运行时逻辑 | A |
| `.bindingMode(RestBindingMode.json)` | Jackson 自动绑定 | json→Jackson；xml→Jackson XML；off→手动 DTO 转换 | 绑定失败的错误体要与原实现一致 | B |
| `.to("rest:get:/x")` | @GetMapping | 这是 rest 组件的 consumer 写法，等同 rest DSL | 同上 | A |
| `from("servlet:/x")` | @RestController 方法 | Camel servlet 组件的 contextPath/mapping 迁到 server.servlet.context-path | 原 URL 前缀（如 /camel/*）要还原成 @RequestMapping 前缀，否则调用方 404 | B |
| `from("jetty:http://0.0.0.0:8080/x")` | @RestController + server.port | jetty 的线程池、maxThreads 不再需要，MVC 用 Tomcat 默认值 | 端口/路径必须一致 | B |
| `from("undertow:http://0.0.0.0:8080/x")` | @RestController | 同上 | 同上 | B |
| `from("netty-http:http://0.0.0.0:8080/x")` | @RestController | Camel 的 netty-http 常带自定义 codec，迁 MVC 后由 Jackson 接管 | codec 行为差异要写进审查意见 | B |
| `from("netty4-http:http://...")` | @RestController | 同上 | 同上 | B |
| `from("platform-http:/x")` | @RestController | Spring Boot 下 platform-http 本就落在 DispatcherServlet，迁移风险最低 | 路径原样搬 | A |
| `from("cxfrs:bean:...")` | @RestController（JAX-RS 风格） | @Path/@GET 迁 @RequestMapping；JAX-RS 的 @QueryParam 迁 @RequestParam | 资源类名前缀不变 | B |
| `from("coap:...")` | CoAP 控制器（非 MVC） | CoAP 不是 HTTP 语义，迁 MVC 会丢协议特性 | 建议保留，见 C 档 | C |

## 二、消息与事件入口

*端点（Endpoint / Component） · 21 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `from("jms:queue:orders")` | @JmsListener(destination="orders") | 保持在消息层，独立 Listener 类，不进 Controller；concurrentConsumers→concurrency | 类名 OrderRoute → OrderListener，方法名保留 routeId | A |
| `from("activemq:queue:orders")` | @JmsListener | 同上；brokerURL 迁 spring.activemq.broker-url | 同上 | A |
| `from("sjms2:queue:orders")` | @JmsListener | 同上，JMS 1.1/2.0 差异由 starter 决定 | 同上 | A |
| `from("amqp:queue:orders")` | @RabbitListener(queues="orders") | exchange/routingKey 语义要还原成 @RabbitListener 的 bindings | 队列声明（Durable/autoDelete）不能丢 | B |
| `from("rabbitmq:exchange?routingKey=x")` | @RabbitListener + @QueueBinding | exchange 类型（direct/topic/fanout）必须显式声明 | 同上 | B |
| `from("kafka:orders?groupId=g1")` | @KafkaListener(topics="orders", groupId="g1") | 消费组、offset 提交方式（autoCommit→AckMode）、分区策略照抄 | 并发度 concurrency 要还原，否则吞吐骤降 | B |
| `from("pulsar:persistent://tenant/ns/topic")` | @PulsarListener（Spring for Apache Pulsar） | subscription 类型（Exclusive/Shared/Failover）必须显式 | 同上 | B |
| `from("aws2-sqs:queue")` | @SqsListener | visibilityTimeout、waitTime、批量大小照抄 | 消息删除策略（成功即删 vs 手动）要对齐 | B |
| `from("aws2-sns:topic")` | @SqsListener（SNS→SQS 订阅）或 HTTP endpoint | SNS 无原生 listener，通常经 SQS 或 webhook | 订阅过滤策略要还原 | B |
| `from("aws2-kinesis:stream")` | KinesisMessageDrivenChannelAdapter / @Scheduled 轮询 | 分片迭代器类型（LATEST/TRIM_HORIZON）必须显式 | 检查点语义要对齐 | B |
| `from("azure-servicebus:queue")` | @ServiceBusQueueTrigger（Spring Cloud Azure） | peekLock、maxConcurrentCalls 照抄 | 同上 | B |
| `from("google-pubsub:project:topic")` | PubSubSubscriberTemplate | ack deadline、并发订阅数照抄 | 同上 | B |
| `from("mqtt:topic")` | MqttClient 回调 / Integration MqttPahoMessageDrivenChannelAdapter | QoS 等级必须一致 | QoS 0/1/2 语义差异写进审查 | B |
| `from("nats:subject")` | NATS Dispatcher | queue group 语义要还原 | 同上 | B |
| `from("redis:channel")` | RedisMessageListenerContainer | pub/sub 无持久化，迁移后仍无 | 断线重连行为要确认 | B |
| `from("timer:foo?period=5000")` | @Scheduled(fixedRate=5000) | period→fixedRate；delay→initialDelay；fixedRate 与 fixedDelay 语义不同，按原意选 | 方法名保留 timer 名，如 sweep | B |
| `from("timer:foo?cron=...")` | @Scheduled(cron="...") | cron 表达式原样搬，注意 Camel 6 段 vs Spring 6 段一致 | 同上 | A |
| `from("quartz:group/job?cron=...")` | @Scheduled(cron="...") 或 Quartz JobDetail | 有状态 job、集群、misfire 策略时不要退化成 @Scheduled | misfire 策略丢失是常见事故点 | B |
| `from("quartz2:...")` | 同上 | 同上 | 同上 | B |
| `from("cron:tab?schedule=...")` | @Scheduled(cron="...") | Camel cron 组件语法（tab/空格分隔）要转成 Spring 6 段 | 转换后必须人工核对触发时间 | B |
| `from("scheduler:foo?delay=1000")` | @Scheduled(fixedDelay=1000) | scheduler 是 fixedDelay 语义，不要写成 fixedRate | 同上 | B |

## 三、文件与批处理入口

*端点（Endpoint / Component） · 14 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `from("file:inbox?move=.done")` | @Scheduled 轮询 + Files.move | 幂等（idempotentRepository）、move/预移动、readLock 必须还原；否则会重复处理或读到半截文件 | 处理完移走的逻辑要显式，不能省 | B |
| `from("ftp://host/dir")` | @Scheduled + SftpRemoteFileTemplate / Integration FTP | 被动模式、二进制模式、文件名编码照抄 | 同上 | B |
| `from("sftp://host/dir")` | @Scheduled + SftpRemoteFileTemplate | knownHosts、私钥认证配置迁 application.yml | 同上 | B |
| `from("ftps://host/dir")` | 同上 | TLS 版本、证书校验不能放宽 | 同上 | B |
| `from("smb://host/share")` | jcifs-ng + 轮询 | 域认证配置照抄 | 同上 | B |
| `from("aws2-s3:bucket?prefix=x")` | @Scheduled + S3Client listObjects | deleteAfterRead、moveAfterRead 语义要还原 | 对象删除时机是资金类系统的常见事故点 | B |
| `from("azure-blob:container")` | @Scheduled + BlobContainerClient | 同上 | 同上 | B |
| `from("google-storage:bucket")` | @Scheduled + Storage | 同上 | 同上 | B |
| `from("sql:select * from t where status='NEW'")` | @Scheduled + Repository | onConsume（消费后更新状态）、useIterator、outputType 必须还原 | onConsume 丢失会导致重复消费，属 error 级 | B |
| `from("jdbc:...")` | @Scheduled + JdbcTemplate | 同上 | 同上 | B |
| `from("jpa:com.x.Entity?query=...")` | @Scheduled + Repository | consumeDelete=false 时要显式保留不删除语义 | 同上 | B |
| `from("mybatis:selectNodes")` | @Scheduled + Mapper | statement id 要能在 Mapper XML 找到对应 | 同上 | B |
| `from("mongodb:db?collection=x")` | @Scheduled + MongoTemplate（tailable cursor 除外） | tailable/change stream 不要退化成轮询 | 变更流的实时性会丢 | C |
| `from("elasticsearch:...")` | @Scheduled + ElasticsearchClient | scroll 语义要还原 | 同上 | C |

## 四、进程内通道

*端点（Endpoint / Component） · 15 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `.to("direct:validate")` | 同类私有方法 / 注入 Service 直接调用 | direct 是同步进程内调用，语义等价于方法调用 | 被调方方法名保留 direct 名，如 validateOrder | A |
| `from("direct:validate")` | Service public 方法 | 同上；一个 direct 端点 = 一个可被多处调用的方法 | Javadoc 标 Migrated from direct:validate | A |
| `.to("direct-vm:x")` | 跨 context 调用改为注入 Bean | direct-vm 跨 CamelContext，迁 MVC 后就是普通 Bean 调用 | 确认两侧生命周期一致 | A |
| `.to("seda:x")` | @Async + ThreadPoolTaskExecutor / ApplicationEventPublisher | seda 是异步队列：线程、队列容量、拒绝策略必须显式声明 | 静默变同步是 error 级缺陷 | B |
| `from("seda:x?concurrentConsumers=5")` | @Async("xExecutor") + 自定义线程池 | concurrentConsumers→corePoolSize | 线程池参数不能默认 | B |
| `.to("vm:x")` | @Async + Executor | 同 seda | 同上 | B |
| `from("vm:x")` | @Async 方法 | 同上 | 同上 | B |
| `from("disruptor:queue")` | @Async + LMAX Disruptor / 有界队列 | ring buffer 大小、等待策略（BlockingWaitStrategy）必须显式 | 丢弃策略丢失会导致背压失控 | C |
| `.to("disruptor:queue")` | 同上 | 同上 | 同上 | C |
| `from("mock:result")` | Mockito verify / MockMvc 断言 | 测试专用，不进生产代码 | 断言条数要与原 expectedMessageCount 一致 | A |
| `from("mock:result").expectedMessageCount(1)` | MockMvc + jsonPath | 原断言逐条翻译，不要合并 | 断言数量一致 | A |
| `from("dataset:...")` | @ParameterizedTest + 数据源 | 测试专用 | 同上 | A |
| `from("browse:...")` | 删除（调试用） | 生产代码里的 browse 是调试残留 | 删除要在报告里标注"有意删除" | A |
| `from("controlbus:...")` | Actuator 端点 | start/stop route → /actuator 或 @ConditionalOnProperty | 运行时控制语义要保留 | B |
| `from("ref:...")` | 注入 Bean | ref 指向容器内 Bean，直接 @Autowired | Bean 名要能对应上 | A |

## 五、调用外部系统的出站端点

*端点（Endpoint / Component） · 31 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `.to("http://host/path")` | RestClient / RestClient.Builder | 超时、重试、连接池必须显式配置；Camel http 默认无超时 | 超时缺失会导致线程耗尽，属 error 级 | B |
| `.to("https://host/path")` | RestClient + TLS 配置 | 证书校验不能放宽，信任库配置迁 application.yml | 同上 | B |
| `.to("http4://host/path")` | RestClient | 同上；bridgeEndpoint 语义消失，注意 URL 重写差异 | 同上 | B |
| `.toD("http://host/${header.id}")` | RestClient + URI 模板 | 动态 URL → UriComponentsBuilder，注意编码差异 | 路径变量编码行为要核对 | B |
| `.to("https://host/x?bridgeEndpoint=true")` | RestClient | bridgeEndpoint 是 Camel 特有，MVC 无对应，易造成 URL 双斜杠 | 迁移后 URL 拼接要单测 | B |
| `.to("bean:orderService?method=create")` | 注入后直接调用 | method 名保持，参数按类型匹配 | 保留原方法名，便于 grep 对照 | A |
| `.process(new OrderProcessor())` | @Service 方法 | 无状态 Processor → Service 方法；有成员变量 → 独立 Bean，状态改显式参数 | Exchange 不许传进 Service | A |
| `.process(exchange -> {...})` | Service 私有方法 | lambda 内对 Exchange 的读写要拆成入参/返回值 | 拆解后方法体顺序 = 原 lambda 语句顺序 | A |
| `.to("class:com.x.Foo?method=bar")` | new Foo().bar() / 注入 | class 端点绕过容器，迁 MVC 后应改为 Bean | 确认原类是否依赖注入 | B |
| `.to("ref:foo")` | @Autowired Foo | 同上 | Bean 名对应 | A |
| `.to("language:simple:...")` | 表达式求值（见表达式章节） | 建议直接把表达式翻译成 Java | 复杂表达式见 C 档 | B |
| `.to("dataformat:json:unmarshal")` | ObjectMapper.readValue | 同上 | 同上 | B |
| `.to("jms:queue:audit")` | JmsTemplate.convertAndSend("audit", payload) | 持久化模式（persistent）、优先级、TTL 照抄 | 默认持久化不能悄悄变非持久 | B |
| `.to("activemq:queue:audit")` | JmsTemplate | 同上 | 同上 | B |
| `.to("kafka:topic?acks=all")` | KafkaTemplate.send | acks、key、分区器、事务照抄 | acks=all→默认值差异要显式 | B |
| `.to("rabbitmq:exchange?routingKey=k")` | RabbitTemplate.convertAndSend | mandatory、confirm 模式照抄 | 同上 | B |
| `.to("aws2-s3:bucket?key=x")` | S3Client.putObject | content-type、加密、存储类照抄 | 同上 | B |
| `.to("aws2-sqs:queue")` | SqsClient.sendMessage | 同上 | 同上 | B |
| `.to("redis:key")` | RedisTemplate | 序列化器必须显式（StringRedisSerializer vs JDK） | 序列化不一致会导致读不出来 | B |
| `.to("mongodb:db?collection=x")` | MongoTemplate.save | 同上 | 同上 | B |
| `.to("jdbc:insert...")` | JdbcTemplate.update | SQL 原样搬，参数绑定顺序一致 | SQL 文本保持可 grep | A |
| `.to("sql:insert...")` | JdbcTemplate.update | 同上 | 同上 | A |
| `.to("file:outbox")` | Files.write / FileChannel | 字符集、换行、临时文件+rename 原子性 | 半截文件问题 | B |
| `.to("ftp://host/dir")` | SftpRemoteFileTemplate.put | 同上 | 同上 | B |
| `.to("mail:smtp://host")` | JavaMailSender.send | 主题/正文编码、附件 MIME 类型照抄 | 同上 | B |
| `.to("smtp://host")` | JavaMailSender | 同上 | 同上 | B |
| `.to("log:foo?level=INFO")` | log.info(...) | 保留原消息措辞与关键字段，level 映射到对应日志级别 | 日志文本保持可比，便于线上对照 | A |
| `.to("exec:cmd")` | ProcessBuilder | 工作目录、环境变量、超时照抄 | 无超时会导致线程挂死 | C |
| `.to("caffeine:cache")` | @Cacheable / Caffeine Cache | key 生成规则要一致 | 同上 | B |
| `.to("micrometer:counter:x")` | MeterRegistry.counter("x").increment() | 指标名、标签照抄，否则看板断档 | 指标名是外部契约，不能改 | A |
| `.to("spring-redis:...")` | RedisTemplate | 同上 | 同上 | B |

## 六、协议与 SaaS 接入（长尾 component）

*端点（Endpoint / Component） · 53 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `from("cxf:bean:orderService")` | JAX-WS 客户端（cxf-spring-boot-starter-jaxws） | SOAP 不是 MVC 语义；consumer 侧建议保留，producer 侧换 WebServiceTemplate | 保留原 WSDL 契约 | C |
| `from("spring-ws:...")` | @Endpoint + @PayloadRoot（Spring Web Services） | SOAP 端点用 Spring WS 注解，不要混进 @RestController | XML 契约（XSD）不变 | C |
| `from("grpc:...")` | gRPC Service（grpc-spring-boot-starter） | HTTP/2 + protobuf，与 MVC 协议不同 | proto 文件不动 | C |
| `from("thrift:...")` | TServlet / Thrift 处理器 | 同上 | 同上 | C |
| `from("netty:tcp://...")` | TCP 服务器（Netty / Spring Integration） | 裸 TCP 不是 HTTP，MVC 接不了 | 同上 | C |
| `from("netty4:tcp://...")` | 同上 | 同上 | 同上 | C |
| `from("mina:tcp://...")` | 同上 | 同上 | 同上 | C |
| `from("mllp:...")` | HL7 MLLP 服务器 | 医疗协议，建议保留 | 同上 | C |
| `from("fhir:...")` | HAPI FHIR 服务器 | 同上 | 同上 | C |
| `from("websocket:...")` | @ServerEndpoint / WebSocketHandler | WS 不是 MVC，但可与 MVC 共存 | 路径与原一致 | B |
| `from("stomp:...")` | STOMP over WebSocket | 同上 | 同上 | B |
| `from("jira:...")` | @Scheduled + Jira REST Client，或 @RestController 接 webhook | 轮询 vs webhook 二选一，与原实现一致 | 触发方式不能变 | B |
| `from("github:...")` | @RestController（webhook）+ 签名校验 | webhook 必须验签，不能裸奔 | 验签属安全边界，缺失是 error | B |
| `from("slack:...")` | @RestController（Events API）+ 签名校验 | 同上 | 同上 | B |
| `from("telegram:...")` | @Scheduled 长轮询 / @RestController（webhook） | token 走配置，不进代码 | 同上 | B |
| `from("salesforce:...")` | @Scheduled + Salesforce REST Client | 认证用 OAuth2，凭据外置 | 同上 | B |
| `from("google-mail:...")` | @Scheduled + Gmail API | 同上 | 同上 | B |
| `from("google-calendar:...")` | @Scheduled + Calendar API | 同上 | 同上 | B |
| `from("google-drive:...")` | @Scheduled + Drive API | 同上 | 同上 | B |
| `from("aws2-ddb:...")` | DynamoDB Streams（Kinesis Adapter） | 流式语义不能退化成轮询 | 同上 | B |
| `from("aws2-lambda:...")` | Lambda Handler / @Scheduled 调用 | 同上 | 同上 | B |
| `from("aws2-kinesis:...")` | KinesisMessageDrivenChannelAdapter | 迭代器位置语义 | 同上 | B |
| `from("kubernetes:...")` | Fabric8 Kubernetes Client + @Scheduled | 同上 | 同上 | B |
| `from("consul:...")` | Spring Cloud Consul | 服务发现/配置中心交给 Spring Cloud | 同上 | B |
| `from("eureka:...")` | Spring Cloud Netflix Eureka | 同上 | 同上 | B |
| `from("zookeeper:...")` | Curator + @Scheduled | 同上 | 同上 | B |
| `from("ssh:...")` | JSch / Apache MINA SSHD + @Scheduled | 同上 | 同上 | B |
| `from("jmx:...")` | JMX MBean / Actuator | 同上 | 同上 | B |
| `from("snmp:...")` | SNMP4J + @Scheduled | 同上 | 同上 | C |
| `from("sip:...")` | SIP Servlet | 同上 | 同上 | C |
| `from("smpp:...")` | SMPP 客户端库 | 同上 | 同上 | C |
| `from("xmpp:...")` | Smack | 同上 | 同上 | C |
| `from("weather:...")` | RestClient | 纯 HTTP 查询，直接换 RestClient | 同上 | A |
| `from("geocoder:...")` | RestClient | 同上 | 同上 | A |
| `from("dns:...")` | InetAddress / dnsjava | 同上 | 同上 | B |
| `from("solr:...")` | SolrJ + @Scheduled | 同上 | 同上 | B |
| `from("couchdb:...")` | CouchDB 客户端 | 同上 | 同上 | B |
| `from("cassandra:...")` | Cassandra Driver + @Scheduled | 同上 | 同上 | B |
| `from("neo4j:...")` | Neo4j Driver | 同上 | 同上 | B |
| `from("influxdb:...")` | InfluxDB Client | 同上 | 同上 | B |
| `from("clickhouse:...")` | ClickHouse JDBC | 同上 | 同上 | B |
| `from("hashicorp-vault:...")` | Spring Vault | 同上 | 同上 | B |
| `from("etcd3:...")` | Jetcd | 同上 | 同上 | B |
| `from("hbase:...")` | HBase Client | 同上 | 同上 | C |
| `from("jt400:...")` | JTOpen + @Scheduled | AS/400，建议保留 | 同上 | C |
| `from("sap:...")` | SAP JCo + @Scheduled | SAP RFC，建议保留 | 同上 | C |
| `from("quickfix:...")` | QuickFIX/J Application | FIX 协议，建议保留 | 同上 | C |
| `from("opcua:...")` | OPC UA 栈 | 工业协议，建议保留 | 同上 | C |
| `from("modbus:...")` | Modbus 库 | 同上 | 同上 | C |
| `from("iec60870:...")` | IEC 60870 库 | 同上 | 同上 | C |
| `from("ldap:...")` | Spring LDAP | 同上 | 同上 | B |
| `from("elasticsearch-rest:...")` | ElasticsearchClient | 同上 | 同上 | B |
| `from("airtable:...")` | RestClient | SaaS 表格，直接换 RestClient | 同上 | A |

## 七、路由与分发（EIP）

*EIP（企业集成模式） · 62 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `.choice()` | if / else if / switch | 分支顺序、条件表达式逐条对应，不合并条件、不调整顺序 | 一个 when 一个 if 分支，顺序即 DSL 顺序 | A |
| `.when(simple("${header.type} == 'A'"))` | if (条件) | simple/xpath 表达式要能直译成 Java 布尔表达式 | 条件文本写进注释，便于对照 | A |
| `.when(header("x").isEqualTo(1))` | if ("1".equals(...)) | Header 值是 String，"1" 与 1 的比较要显式转换 | 类型转换差异要写进审查 | A |
| `.otherwise()` | else | Camel 的 otherwise 覆盖其余全部情况，MVC 要保证没有遗漏分支 | 最后一个 else 必须存在 | A |
| `.end()` | } | DSL 块结束，只影响缩进 | 无 | A |
| `.filter(simple("${body} != null"))` | if (...) { ... } 或提前 return | 被过滤时的行为要与原逻辑一致（通常是静默丢弃） | 过滤条件写注释 | A |
| `.split(body())` | for / Stream.flatMap | 并行度、streaming、聚合策略必须显式 | split 后每条消息的异常处理语义不能变 | B |
| `.split(body()).parallelProcessing()` | parallelStream() 或显式 Executor | Camel 默认线程池 10，commonPool 是 CPU-1；单条异常会中断整个批次 | 并发度与异常隔离必须显式，属 error 高发点 | B |
| `.split(body()).streaming()` | Stream / Iterator 惰性遍历 | streaming 降低内存，但聚合前不能排序 | 大集合要注意 OOM | B |
| `.aggregate(header("id"), new MyAggregationStrategy())` | Collectors.groupingBy / 有状态 Service | 完成条件（completionSize/Timeout/Predicate）、并发、超时必须显式 | 聚合超时丢失会导致请求永久挂起 | C |
| `.aggregationStrategy(...)` | BinaryOperator 合并函数 | 合并顺序（先到先合并）要与原策略一致 | 同上 | B |
| `.completionSize(10)` | 分批 10 条 | 同上 | 同上 | A |
| `.completionTimeout(2000)` | 定时 flush / 超时兜底 | 超时后未满批次如何处理（丢弃 / 落库 / 补发）必须显式 | 超时批次静默丢失是常见事故 | B |
| `.multicast()` | 遍历 handler 列表（串行/并行） | parallelProcessing 与 stopOnException 必须还原 | 同上 | B |
| `.recipientList(header("targets"))` | Map<String, Handler> 策略分发 | 动态 endpoint 名 → 策略 key，未知 key 的兜底行为要保留 | 同上 | B |
| `.routingSlip(header("slip"))` | 责任链 / 递归分派 | slip 中途失败时的已完成步骤不回滚，语义要保持 | 同上 | C |
| `.dynamicRouter(bean(...))` | 递归路由表 | Camel 用返回值决定下一跳，MVC 里要显式循环 | 同上 | C |
| `.loadBalance().roundRobin()` | AtomicInteger 轮询 / Spring 的 @LoadBalanced | 算法（roundRobin/random/sticky/failover/weighted）必须一致 | sticky 依赖 exchange 状态，MVC 需自行维护 | C |
| `.loadBalance().roundRobin().to(a, b)` | AtomicInteger 取模轮询 | 计数器要线程安全，起点与重置策略一致 | 并发下用普通 int 会丢轮询 | A |
| `.recipientList(...).ignoreInvalidEndpoints()` | 未匹配目标忽略并告警 | 原语义是「忽略」还是「失败」必须确认，不能默默改成抛异常 | 改成失败会造成可用性下降 | B |
| `.throttle(100)` | Resilience4j RateLimiter / Bucket4j | 时间窗口、并发上限、拒绝策略照抄 | 被限流时的返回要一致 | B |
| `.throttle(5).timePeriodMillis(1000)` | RateLimiter 的刷新周期 | Camel 默认按固定周期补充许可，与令牌桶的平滑补充不同 | 突发流量表现会不同 | B |
| `.delay(1000)` | ScheduledExecutorService / Thread.sleep（禁止） | 阻塞 Web 线程是事故，必须异步延迟 | 禁止在 Controller 里 sleep | B |
| `.loop(3)` | for (int i=0;i<3;i++) | 循环体内的消息副本语义 | 同上 | A |
| `.sampling(1)` | 计数器 / 概率判断 | 采样率语义一致 | 同上 | B |
| `.sort(body(), comparator)` | List.sort / Stream.sorted | 比较器必须一致（含 null 处理） | 同上 | A |
| `.wireTap("direct:audit")` | ApplicationEventPublisher.publishEvent + @Async 监听 | 必须真正异步，且监听方异常不外溢主流程；copy 语义（默认深拷贝） | wireTap 变同步是 error 级 | B |
| `.enrich("http://x", strategy)` | Service 组合调用（先取再合并） | 超时、合并策略、原 body 保留规则 | 超时缺失会拖死主流程 | B |
| `.pollEnrich("file:inbox")` | @Scheduled 拉取 / 一次性查询 | pollEnrich 无数据时的超时行为（默认立即返回 null） | 同上 | B |
| `.idempotentConsumer(header("id"), repo)` | 唯一约束 + 幂等表 / Redis SETNX | key 构造规则必须一致；重复消息的处理（跳过 vs 报错） | 幂等键变更会导致重复入账 | B |
| `.claimCheck(...)` | 对象存储暂存 + 引用 | 大消息外置的阈值与清理策略 | 同上 | C |
| `.resequence(header("seq"))` | DB 排序 / 有状态缓冲区 | 容量、超时、拒绝策略必须显式 | 同上 | C |
| `.resequence(...).batch()` | 先缓冲再排序（不能流式） | batch 必须等齐或超时，转换后要有等价的缓冲实现 | 缓冲无上限会 OOM | B |
| `.resequence(...).timeout(1000)` | 超时 flush 定时器 | 超时值必须一致，且要有兜底 flush | 超时丢失会让消息卡住 | B |
| `.saga()` | Saga 编排（状态机 / 补偿服务） | 补偿动作必须逐条实现，Camel 的 saga 是内存/委托实现 | 补偿缺失会导致数据不一致 | C |
| `.circuitBreaker()` | Resilience4j @CircuitBreaker | 阈值、半开、熔断时长照抄 | 同上 | B |
| `.onFallback()` | fallback 方法 / 降级响应 | 降级返回值要一致 | 同上 | A |
| `.convertBodyTo(Order.class)` | 类型化方法参数 / ObjectMapper.convertValue | 隐式转换显式化，转换失败异常类型要对齐 | 同上 | A |
| `.transform(body())` | 赋值 / map 表达式 | 表达式翻译成 Java | 同上 | A |
| `.setBody(constant("ok"))` | return "ok" / 赋值 | 常量、表达式、方法引用三种形态分别处理 | 同上 | A |
| `.setHeader("k", constant("v"))` | 局部变量 / DTO 字段 | 不要用 request.setAttribute 模拟 Header | Header 名与值语义保持 | A |
| `.setHeaders(map)` | 批量赋值 / Map 构造 | 同上 | 同上 | A |
| `.removeHeader("k")` | 删除（MVC 无 Header 污染） | 在报告标注"有意删除" | 无 | A |
| `.removeHeaders("*")` | 删除 | 同上 | 无 | A |
| `.copyHeaders(map)` | Map.putAll | 同上 | 同上 | A |
| `.setProperty("p", v)` | 局部变量 | property 是 exchange 级，跨线程不传递，MVC 里就是方法内变量 | 跨异步边界要显式传参 | A |
| `.removeProperty("p")` | 删除 | 同上 | 无 | A |
| `.setVariable("v", x)` | 局部变量（Camel 4 语义） | 同上 | 无 | A |
| `.setExchangePattern(InOnly)` | void 方法 / 异步发送 | InOnly 表示不等响应，MVC 里要显式异步 | 语义变化写进审查 | B |
| `.marshal().json()` | @ResponseBody + Jackson | ObjectMapper 配置（命名策略、日期格式）要与原 dataFormat 一致 | 字段名大小写策略不能变 | A |
| `.unmarshal().json(Order.class)` | @RequestBody / ObjectMapper.readValue | 未知字段处理（FAIL_ON_UNKNOWN_PROPERTIES）要一致 | 同上 | A |
| `.validate()` | @Valid + Bean Validation | 校验消息、字段顺序、失败返回码 | 校验注解要能一一对应原规则 | B |
| `.script("groovy", ...)` | 翻译成 Java 或保留脚本引擎 | 脚本逻辑不可静态分析，优先手写等价 Java | 脚本必须逐行对照翻译 | C |
| `.doTry()` | try { | Camel 的 doTry 是局部异常边界 | 异常边界不能扩大 | A |
| `.doCatch(Exception.class)` | catch (Exception e) | catch 的匹配顺序要与 DSL 一致 | 同上 | A |
| `.doFinally()` | finally | finally 里的清理动作不能丢 | 资源泄漏点 | A |
| `.log("received ${body}")` | log.info("received {}", body) | 保留原消息措辞与关键字段；level 映射到日志级别 | 日志文本保持可比，线上可对照 | A |
| `.throwException(new OrderException())` | throw new OrderException() | 异常类型与消息不变 | 同上 | A |
| `.policy(...)` | AOP 切面 / HandlerInterceptor | 横切逻辑（审计、权限）抽成切面，不要塞进业务方法 | 切面顺序要一致 | B |
| `.stop()` | return（提前结束） | stop 之后不再执行后续步骤，MVC 里就是 return | 后续步骤不能被执行 | A |
| `.inOnly()` | void / 异步 | 同上 | 同上 | B |
| `.inOut()` | 同步返回 | 默认模式，通常无感 | 同上 | A |

## 八、异常与可靠性

*EIP（企业集成模式） · 22 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `onException(IllegalArgumentException.class)` | @ExceptionHandler（@RestControllerAdvice） | 仅当异常在 HTTP 边界处理；Service 内部消化用 try/catch + 领域异常 | Advice 方法名对应异常类型，便于对照 | A |
| `.handled(true)` | catch 后不再抛出 | handled(true) 表示异常被吞，MVC 里要显式转成响应而不是让 500 | 吞异常会让监控失去信号，需记录日志 | A |
| `.handled(false)` | throw / ResponseStatusException | 状态码映射要与原 setHeader(HTTP_RESPONSE_CODE) 一致 | 同上 | B |
| `.continued(true)` | catch 后继续（少见） | Camel 的 continued 是继续路由，MVC 无直接对应 | 建议改写为显式流程 | C |
| `.maximumRedeliveries(3)` | @Retryable(maxAttempts=4) | Camel 的 N 次重投 = 首次 + N 次重试，Spring 的 maxAttempts 含首次，差 1 | 次数差 1 是高频错误 | B |
| `.redeliveryDelay(2000)` | @Retryable(backoff=@Backoff(delay=2000)) | 固定延迟 vs 指数退避，要按原配置选 | 同上 | A |
| `.backOffMultiplier(2)` | @Backoff(multiplier=2) | 同上 | 同上 | A |
| `.useExponentialBackOff()` | @Backoff(multiplier=2) | 线性退避与指数退避必须区分，默认是固定延迟 | 退避策略错会导致重试风暴 | A |
| `.retryWhile(...)` | RetryTemplate + 自定义 policy | 条件重试，Spring 需自定义 | 同上 | B |
| `.onRedelivery(...)` | @Recover / 重试监听 | 每次重投前的加工逻辑不能丢 | 同上 | B |
| `.useOriginalMessage()` | 保存原始 payload 副本 | 重试时用原始消息而非被修改过的消息 | 语义差异会导致重试结果不同 | B |
| `errorHandler(deadLetterChannel("jms:queue:DLQ"))` | @Retryable + 失败后发 DLQ 的 Service | 重试次数、退避、DLQ 目标照抄；DLQ 消息头要保留 | DLQ 丢失会导致消息永久消失，error 级 | B |
| `errorHandler(defaultErrorHandler())` | 默认异常传播 | Camel 默认不吞异常，MVC 里 500 | 状态码要一致 | A |
| `errorHandler(noErrorHandler())` | 直接抛出 | 同上 | 同上 | A |
| `.onCompletion()` | finally / @AfterReturning | 完成回调（成功/失败两条路径）要分开实现 | 回调异常不能影响主流程 | B |
| `.onCompletion().modeBeforeConsumer()` | @AfterReturning（返回前执行） | before/after consumer 的时机不同，会影响响应体 | 时机错会改掉响应 | B |
| `.onException(...).to("log:...")` | log.error(...) | 日志级别与措辞保持 | 同上 | A |
| `.transacted()` | @Transactional（Service public 方法） | 事务边界不能变大也不能变小；Camel 的 transacted 默认 PROPAGATION_REQUIRED | 自调用失效是高频坑 | B |
| `.transacted("PROPAGATION_REQUIRES_NEW")` | @Transactional(propagation=REQUIRES_NEW) | 传播行为逐字对应 | 同上 | B |
| `.rollback()` | throw + @Transactional 回滚 | 标记回滚但不抛异常的场景要显式 | 同上 | B |
| `.markRollbackOnly()` | TransactionAspectSupport.currentTransactionStatus().setRollbackOnly() | 同上 | 同上 | B |
| `.routePolicy(...)` | @Scheduled + 健康检查 / 定时开关 | 路由启停策略（如 cron 时段）要还原 | 同上 | C |

## 九、并发与线程

*EIP（企业集成模式） · 5 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `.threads(5)` | ThreadPoolTaskExecutor(core=5) | 池大小、队列、拒绝策略、keepAlive 必须显式 | 默认线程池不可用 | B |
| `.threads(5).maxPoolSize(20)` | setMaxPoolSize(20) | 同上 | 同上 | B |
| `.threadPoolProfile("p")` | @Bean ThreadPoolTaskExecutor | profile 名 → Bean 名 | Bean 名对应 | A |
| `.async()` | @Async | 必须开启 @EnableAsync 且线程池已定义 | 默认 SimpleAsyncTaskExecutor 会无界建线程 | B |
| `.executorService(...)` | 注入 Executor | 共享线程池 vs 独立线程池要区分 | 同上 | B |

## 十、拦截与横切

*EIP（企业集成模式） · 4 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `.intercept()` | HandlerInterceptor / Filter / AOP | 拦截点（from/to/sendToEndpoint）语义不同，要分别映射 | 拦截逻辑顺序要一致 | B |
| `.interceptFrom("direct:*")` | Filter / @ControllerAdvice | 按入口拦截 → Servlet Filter | 同上 | B |
| `.interceptSendToEndpoint("http*")` | RestClient 拦截器 / ClientHttpRequestInterceptor | 按出站目标拦截 → 客户端拦截器 | 同上 | B |
| `.intercept().to("log:...")` | MDC / 日志切面 | traceId 传播要还原 | traceId 断链是常见问题 | B |

## 十一、数据格式

*数据格式（Data Format） · 22 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `.json()` | Jackson ObjectMapper | 命名策略、日期格式、null 处理、未知字段策略 | DTO 字段名不变 | A |
| `.jacksonxml()` | Jackson XML | 根元素名、命名空间 | 同上 | B |
| `.jaxb()` | JAXB / Jackson XML | 注解（@XmlRootElement）保留 | 同上 | B |
| `.xml()` | Jackson XML / DOM | 同上 | 同上 | B |
| `.soap()` | JAX-WS / Spring WS | SOAP 不是 MVC 语义，建议保留 | 见 C 档 | C |
| `.csv()` | OpenCSV / Jackson CSV | 分隔符、引号、表头、字符集 | 解析规则一致 | B |
| `.avro()` | Avro SpecificRecord | schema 版本兼容 | 同上 | B |
| `.protobuf()` | Protobuf Message | 字段编号不能变 | 同上 | B |
| `.string()` | String 直传 | 字符集 UTF-8 | 同上 | A |
| `.base64()` | Base64.getEncoder() | 换行、URL-safe 变体 | 同上 | A |
| `.marshal().gzipDeflater()` | GZIPOutputStream | 压缩级别与是否保留原 header 要一致 | 压缩流必须关闭，否则文件损坏 | A |
| `.zip()` | ZipOutputStream | 同上 | 同上 | A |
| `.tar()` | Commons Compress | 同上 | 同上 | B |
| `.yaml()` | Jackson YAML | 同上 | 同上 | B |
| `.beanio()` | 固定宽/分隔符解析（手写） | 格式规范必须逐字段对齐 | 同上 | C |
| `.bindy()` | 手写解析 / BeanIO | 同上 | 同上 | C |
| `.hl7()` | HAPI HL7 | 消息版本、段结构 | 同上 | C |
| `.pgp()` | BouncyCastle PGP | 密钥、算法 | 同上 | C |
| `.crypto()` | JCE | 算法、密钥管理 | 密钥不能硬编码 | C |
| `.ical()` | iCal4j | 同上 | 同上 | C |
| `.rss()` | ROME | 同上 | 同上 | C |
| `.univocity()` | Univocity Parsers | 同上 | 同上 | B |

## 十二、表达式语言

*表达式（Expression） · 19 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `simple("${header.id}")` | 方法参数 / 局部变量 | ${header.x}→参数，${body}→入参，${exchangeProperty.x}→局部变量 | 表达式原文写进注释 | A |
| `simple("${body.id}")` | order.getId() | 嵌套属性访问要处理 null | 同上 | A |
| `constant("x")` | 字面量 | 同上 | 同上 | A |
| `header("x")` | @RequestHeader("x") / 方法参数 | Header 名大小写不敏感，值语义一致 | 同上 | A |
| `body()` | 方法入参 | 同上 | 同上 | A |
| `exchangeProperty("p")` | 局部变量 | property 不跨线程 | 同上 | A |
| `variable("v")` | 局部变量 | 同上 | 同上 | A |
| `xpath("/order/id")` | XPath / JAXB 取值 | 命名空间前缀必须一致 | namespace 丢失是高频问题 | B |
| `jsonpath("$.order.id")` | Jackson JsonNode / JsonPath | 路径表达式语法差异（Jayway vs Camel） | 同上 | B |
| `groovy("...")` | 翻译成 Java | 不可静态分析 | 逐行对照 | C |
| `js("...")` | 翻译成 Java / GraalJS | 同上 | 同上 | C |
| `jexl("...")` | 翻译成 Java | 同上 | 同上 | C |
| `mvel("...")` | 翻译成 Java | 同上 | 同上 | C |
| `ognl("...")` | 翻译成 Java | 同上 | 同上 | C |
| `spel("...")` | SpEL 表达式 | Spring 原生支持，可保留 | 同上 | A |
| `method("bean", "m")` | 直接调用 Bean 方法 | 同上 | 同上 | A |
| `ref("bean")` | @Autowired | 同上 | 同上 | A |
| `date("yyyy-MM-dd")` | DateTimeFormatter | 时区必须显式 | 时区差异会导致跨天错误 | B |
| `i18n("key")` | MessageSource | 消息 key 与资源文件一致 | 同上 | B |

## 十三、配置与生命周期

*配置与生命周期 · 27 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `camel.main.*` | application.yml 的 server.* / spring.* | 逐项对照，删除项写明去向 | 配置项变更进迁移计划 | B |
| `camel.springboot.*` | application.yml | 同上 | 同上 | B |
| `camel.servlet.mapping` | server.servlet.context-path / @RequestMapping 前缀 | 原 /camel/* 前缀消失会导致 404 | 同上 | B |
| `camel.rest.*` | spring.jackson.* + server.* | 同上 | 同上 | B |
| `camel.component.xxx.*` | 对应 starter 的 spring.* 配置 | 组件级配置逐项迁移 | 同上 | B |
| `properties("classpath:app.properties")` | @PropertySource / application.yml | 占位符 ${x} 语法一致 | 同上 | A |
| `{{placeholder}}` | ${placeholder} | Camel 用 {{}}，Spring 用 ${}，批量替换要防误伤 | 替换后必须编译+启动验证 | A |
| `routeId("order-create")` | @RouteRef("order-create") 注解 | 自定义注解，RUNTIME 保留，供审查与 blame 追溯 | 方法上必须有，否则报告无法定位 | A |
| `.routeDescription("...")` | Javadoc | 同上 | 同上 | A |
| `.routeGroup("orders")` | 类级注释 / 包划分 | 同上 | 同上 | A |
| `.startupOrder(1)` | @DependsOn / @Order | 启动顺序影响依赖就绪 | 顺序错会导致启动失败 | B |
| `.autoStartup(false)` | @ConditionalOnProperty | 默认不启动的路由要保留开关 | 同上 | B |
| `.routeTemplate("t")` | 模板方法 / 工厂 | 动态路由，静态化成本高 | 见 C 档 | C |
| `kamelet:xxx` | 无对应（Kamelet 是 Camel 生态） | 建议保留为独立模块 | 同上 | C |
| `getContext().addRoutes(...)` | @Bean 动态注册 | 运行时动态建路由，MVC 无等价物 | 同上 | C |
| `Exchange.HTTP_RESPONSE_CODE` | ResponseEntity.status(...) | 状态码必须逐个核对 | 状态码是外部契约 | A |
| `Exchange.HTTP_QUERY / HTTP_PATH` | @RequestParam / @PathVariable | 同上 | 同上 | A |
| `Exchange.FILE_NAME` | Path.getFileName() | 同上 | 同上 | A |
| `getIn().getHeader("x")` | @RequestHeader / 参数 | 同上 | 同上 | A |
| `getIn().getBody()` | 方法入参 | 同上 | 同上 | A |
| `getIn().setBody(...)` | return / 赋值 | 同上 | 同上 | A |
| `ProducerTemplate.requestBody(...)` | 注入 Service 直接调用 | 去掉模板层，别把 ProducerTemplate 带进 MVC | 同上 | A |
| `ProducerTemplate.sendBody(...)` | 同上 | 同上 | 同上 | A |
| `MDC / exchange 属性做 traceId` | MDC.put + Filter | traceId 传播链路要补齐 | 断链会导致排障失真 | B |
| `streamCaching()` | 无需（MVC 无流式 body） | Camel 的流缓存是为了多次读取 body | 删除要标注 | A |
| `messageHistory()` | 无需 / Micrometer Tracing | 调试用途 | 同上 | A |
| `tracer()` | Micrometer Tracing / OTel | 可观测性替代方案要给出 | 同上 | B |

## 十四、测试

*测试 · 8 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `MockEndpoint` | MockMvc + jsonPath 断言 | 原 expectedMessageCount / expectedHeaderReceived 逐条翻译 | 断言数量一致 | A |
| `AdviceWith` | @MockBean / @MockitoBean 替换依赖 | 路由织入 → 替换 Bean | 同上 | A |
| `@UseAdviceWith` | @WebMvcTest | 同上 | 同上 | A |
| `NotifyBuilder` | Awaitility + MockMvc 轮询 | 异步断言，别用 Thread.sleep | 超时要显式 | B |
| `ProducerTemplate.requestBody("direct:x")` | 直接调用 Service | 同上 | 同上 | A |
| `camel-test-spring-junit5` | @SpringBootTest + MockMvc | 测试基类替换 | 同上 | A |
| `@MockEndpoints` | @MockBean | 同上 | 同上 | A |
| `assertMockEndpointsSatisfied()` | MockMvc 断言 + verify() | 同上 | 同上 | A |

## 十五、XML DSL 结构

*配置与生命周期 · 6 条*

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `<camelContext>` | @SpringBootApplication + 删除 routes-include-pattern | XML 的 camelContext 由 Spring 容器接管；camel.main.routes-include-pattern 迁完后必须删除，否则启动重复加载 | 启动类与 XML 文件一一对应，删除项写进计划 | A |
| `<routeContext id="x">` | @Configuration 内按组注册 RouteBuilder / 分组 Service | 同一 routeContext 的路由在 MVC 里保持同组，不拆散 | 组名作为 @RouteRef 前缀，便于回溯 | A |
| `<routeContextRef ref="x"/>` | @Import / 组件扫描 | 引用关系转成 Spring 装配关系 | 分组边界不能丢，否则报告里路由会被打散 | A |
| `<endpoint id="x" uri="..."/>` | @Bean 具名端点 / 常量 | 具名端点在多处引用时用 Bean 或常量替代 | 端点 id 保持原名 | A |
| `<dataFormats><json id="j"/></dataFormats>` | ObjectMapper Bean | 命名 data format 在 MVC 里用 ObjectMapper Bean 表达 | id 与用途写进迁移计划 | A |
| `<routes> 与 <route id="x">` | Controller 方法 / Service 方法 | 每个 XML route 一个方法；route 只做编排，逻辑抽 Service | @RouteRef 用 XML 的 id；报告「原代码」列直接给 XML 片段 | A |

## 未列名的 component 怎么处理

Camel 有 300+ component，不可能逐条列。上表覆盖了工程里 99% 会出现的那部分；遇到表里没有的，按它的**方向**套统一规则：

| 形态 | 判定 | 落点 |
|---|---|---|
| `from("xxx:...")` | 它是输入源 | 定时轮询 / 消息监听 / 事件订阅 / 协议服务器。先确认「触发方式」和「失败重投」，再套用 §二/§三 里最接近的一类 |
| `to("xxx:...")` | 它是输出目标 | 对应的客户端 SDK（官方 starter 优先）。必须保留超时、重试、幂等、序列化四项 |
| 双向（可 from 可 to） | 先看方向再判定 | 同上 |
| `camel-xxx-starter` 依赖 | 迁移后应可删除 | 删之前确认没有别处引用；删不掉的说明还有 Camel 残留，进保留清单 |

`tools/camel_inventory.py` 会把项目里实际用到、但表里没有的 token 列成 `unmapped`，遇到就先补表（改 `DATA` 重跑本脚本），再转换。这条保证「通用」不是嘴上说说。

## 维护

```bash
python3 tools/build_mapping_ref.py      # 重新生成 json + md
```

新增条目只需在 `DATA` 里加一行，六段用 `||` 分隔：`Camel 写法 || [匹配 token] || Spring 落点 || 转换规则 || 可比性锚点 || 风险等级`。
