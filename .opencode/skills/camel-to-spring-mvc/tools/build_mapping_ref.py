#!/usr/bin/env python3
"""Build the complete Camel → Spring Boot MVC mapping reference (JSON + Markdown + HTML).

The single source of truth is DATA, with fields separated by `||`. To change the table, edit DATA only, then run:
    python3 tools/build_mapping_ref.py
Outputs:
    references/camel-mvc-mapping.json   machine-readable; used by inventory / agent / report scripts
    references/camel-mvc-mapping.md     human-readable; referenced by agent answers and plan documents
    references/camel-mvc-mapping.html   searchable web version
"""
from __future__ import annotations

import html as _html
import json
import re
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = ROOT / "references" / "camel-mvc-mapping.json"
OUT_MD = ROOT / "references" / "camel-mvc-mapping.md"

KIND_TITLE = {
    "endpoint": "Endpoint / Component",
    "eip": "EIP (Enterprise Integration Pattern)",
    "dataformat": "Data Format",
    "expression": "Expression",
    "config": "Configuration & Lifecycle",
    "test": "Testing",
}

RISK_TITLE = {
    "A": "A · Straightforward conversion",
    "B": "B · Needs manual confirmation",
    "C": "C · Do not force it",
}

DATA = r"""
# 1. HTTP Entry Points
kind: endpoint
rest("/orders")||[rest]||@RestController + @RequestMapping("/orders")||One rest() block → one Controller; nest @RequestMapping for sub-resources||Keep the class-name prefix (OrderRoute → OrderController); method order = DSL order||A
restConfiguration()||[restConfiguration]||server.* / spring.jackson.* / server.servlet.context-path||port→server.port; bindingMode(json)→Jackson; component(servlet|jetty|undertow|netty-http)→corresponding starter; contextPath→context-path||Map each option into the migration plan; document the fate of removed ones||B
.get()||[get]||@GetMapping||HTTP method and path must match verbatim; no verb "improvements"||Method name = camelCase of routeId, e.g. order-get → getOrder||A
.post()||[post]||@PostMapping||Same as above; note the original DSL defaults to 200 while MVC often uses 201 — that is a contract change||Declare status codes explicitly; no defaults||B
.put()||[put]||@PutMapping||Same as above||Same as above||A
.delete()||[delete]||@DeleteMapping||Same as above||Same as above||A
.patch()||[patch]||@PatchMapping||Same as above||Same as above||A
.path("/{id}")||[path]||@GetMapping("/{id}") + @PathVariable("id")||Variable names match verbatim, including case||Put parameter names in annotations; do not rely on the -parameters compiler flag||A
.queryParam("status")||[queryParam]||@RequestParam(name="status", required=false)||Camel's queryParam is optional by default, MVC is required by default; must set required=false explicitly||Restore required=true for mandatory params and cover missing-param cases in tests||B
.consumes(APPLICATION_JSON_VALUE)||[consumes]||@PostMapping(consumes=...)||Content-Type set unchanged||Compare request-body parse failure behavior (Camel 415 vs MVC 415)||A
.produces(APPLICATION_JSON_VALUE)||[produces]||@PostMapping(produces=...)||Same as above||Same as above||A
.type(Order.class)||[type]||@RequestBody Order||Keep the original DTO; do not merge or trim fields||Keep DTO class and field names unchanged so left/right comparison stays readable||A
.outType(Order.class)||[outType]||Method return type||Restore generics; List<Order> must not degrade to Object||Same as above||A
.responseMessage()||[responseMessage]||@ApiResponse / method Javadoc||Documentation only; keep the description during migration||Does not affect runtime behavior||A
.bindingMode(RestBindingMode.json)||[bindingMode]||Jackson auto-binding||json→Jackson; xml→Jackson XML; off→manual DTO conversion||Error body on binding failure must match the original implementation||B
.to("rest:get:/x")||[rest]||@GetMapping||This is the rest component consumer form, equivalent to the rest DSL||Same as above||A
from("servlet:/x")||[servlet]||@RestController method||Migrate the Camel servlet component's contextPath/mapping to server.servlet.context-path||Restore the original URL prefix (e.g. /camel/*) as the @RequestMapping prefix, or callers get 404||B
from("jetty:http://0.0.0.0:8080/x")||[jetty]||@RestController + server.port||Jetty thread pool and maxThreads are no longer needed; MVC uses Tomcat defaults||Port/path must match||B
from("undertow:http://0.0.0.0:8080/x")||[undertow]||@RestController||Same as above||Same as above||B
from("netty-http:http://0.0.0.0:8080/x")||[netty-http]||@RestController||Camel's netty-http often carries a custom codec; under MVC Jackson takes over||Document codec behavior differences in the review comments||B
from("netty4-http:http://...")||[netty4-http]||@RestController||Same as above||Same as above||B
from("platform-http:/x")||[platform-http]||@RestController||Under Spring Boot, platform-http already runs on DispatcherServlet — lowest migration risk||Move the path as-is||A
from("cxfrs:bean:...")||[cxfrs]||@RestController (JAX-RS style)||Migrate @Path/@GET to @RequestMapping; JAX-RS @QueryParam to @RequestParam||Keep the resource class-name prefix||B
from("coap:...")||[coap]||CoAP controller (non-MVC)||CoAP is not HTTP semantics; migrating to MVC loses protocol features||Recommend retaining; see category C||C

# 2. Messaging and Event Entry Points
kind: endpoint
from("jms:queue:orders")||[jms]||@JmsListener(destination="orders")||Stay at the messaging layer with a dedicated Listener class, not a Controller; concurrentConsumers→concurrency||Class name OrderRoute → OrderListener; keep routeId as the method name||A
from("activemq:queue:orders")||[activemq]||@JmsListener||Same as above; brokerURL migrates to spring.activemq.broker-url||Same as above||A
from("sjms2:queue:orders")||[sjms2]||@JmsListener||Same as above; JMS 1.1/2.0 differences are determined by the starter||Same as above||A
from("amqp:queue:orders")||[amqp]||@RabbitListener(queues="orders")||Restore exchange/routingKey semantics as @RabbitListener bindings||Queue declarations (Durable/autoDelete) must not be lost||B
from("rabbitmq:exchange?routingKey=x")||[rabbitmq]||@RabbitListener + @QueueBinding||Declare the exchange type (direct/topic/fanout) explicitly||Same as above||B
from("kafka:orders?groupId=g1")||[kafka]||@KafkaListener(topics="orders", groupId="g1")||Copy consumer group, offset commit mode (autoCommit→AckMode), and partition strategy verbatim||Restore concurrency or throughput drops sharply||B
from("pulsar:persistent://tenant/ns/topic")||[pulsar]||@PulsarListener (Spring for Apache Pulsar)||Subscription type (Exclusive/Shared/Failover) must be explicit||Same as above||B
from("aws2-sqs:queue")||[aws2-sqs]||@SqsListener||Copy visibilityTimeout, waitTime, and batch size verbatim||Align message deletion policy (delete-on-success vs manual)||B
from("aws2-sns:topic")||[aws2-sns]||@SqsListener (SNS→SQS subscription) or HTTP endpoint||SNS has no native listener; usually via SQS or a webhook||Restore subscription filter policies||B
from("aws2-kinesis:stream")||[aws2-kinesis]||KinesisMessageDrivenChannelAdapter / @Scheduled polling||Shard iterator type (LATEST/TRIM_HORIZON) must be explicit||Align checkpoint semantics||B
from("azure-servicebus:queue")||[azure-servicebus]||@ServiceBusQueueTrigger (Spring Cloud Azure)||Copy peekLock and maxConcurrentCalls verbatim||Same as above||B
from("google-pubsub:project:topic")||[google-pubsub]||PubSubSubscriberTemplate||Copy ack deadline and concurrent subscriber count verbatim||Same as above||B
from("mqtt:topic")||[mqtt]||MqttClient callback / Integration MqttPahoMessageDrivenChannelAdapter||QoS level must match||Document QoS 0/1/2 semantic differences in the review||B
from("nats:subject")||[nats]||NATS Dispatcher||Restore queue group semantics||Same as above||B
from("redis:channel")||[redis]||RedisMessageListenerContainer||Pub/sub has no persistence; still none after migration||Confirm reconnect behavior on disconnect||B
from("timer:foo?period=5000")||[timer]||@Scheduled(fixedRate=5000)||period→fixedRate; delay→initialDelay; fixedRate and fixedDelay differ semantically — choose per original intent||Keep the timer name as the method name, e.g. sweep||B
from("timer:foo?cron=...")||[timer]||@Scheduled(cron="...")||Copy the cron expression verbatim; note Camel 6-field vs Spring 6-field alignment||Same as above||A
from("quartz:group/job?cron=...")||[quartz]||@Scheduled(cron="...") or Quartz JobDetail||Do not degrade to @Scheduled when using stateful jobs, clustering, or misfire policies||Lost misfire policies are a common incident source||B
from("quartz2:...")||[quartz2]||Same as above||Same as above||Same as above||B
from("cron:tab?schedule=...")||[cron]||@Scheduled(cron="...")||Convert Camel cron syntax (tab/space separated) to Spring 6 fields||Manually verify trigger times after conversion||B
from("scheduler:foo?delay=1000")||[scheduler]||@Scheduled(fixedDelay=1000)||scheduler is fixedDelay semantics; do not write fixedRate||Same as above||B

# 3. File and Batch Entry Points
kind: endpoint
from("file:inbox?move=.done")||[file]||@Scheduled polling + Files.move||Must restore idempotency (idempotentRepository), move/pre-move, and readLock; otherwise files get processed twice or read half-written||Make the post-processing move explicit; never omit it||B
from("ftp://host/dir")||[ftp]||@Scheduled + SftpRemoteFileTemplate / Integration FTP||Copy passive mode, binary mode, and filename encoding verbatim||Same as above||B
from("sftp://host/dir")||[sftp]||@Scheduled + SftpRemoteFileTemplate||Migrate knownHosts and private-key auth config to application.yml||Same as above||B
from("ftps://host/dir")||[ftps]||Same as above||TLS version and certificate validation must not be relaxed||Same as above||B
from("smb://host/share")||[smb]||jcifs-ng + polling||Copy domain authentication config verbatim||Same as above||B
from("aws2-s3:bucket?prefix=x")||[aws2-s3]||@Scheduled + S3Client listObjects||Restore deleteAfterRead and moveAfterRead semantics||Object deletion timing is a common incident source in financial systems||B
from("azure-blob:container")||[azure-blob]||@Scheduled + BlobContainerClient||Same as above||Same as above||B
from("google-storage:bucket")||[google-storage]||@Scheduled + Storage||Same as above||Same as above||B
from("sql:select * from t where status='NEW'")||[sql]||@Scheduled + Repository||Must restore onConsume (status update after consumption), useIterator, and outputType||Lost onConsume causes duplicate consumption — error severity||B
from("jdbc:...")||[jdbc]||@Scheduled + JdbcTemplate||Same as above||Same as above||B
from("jpa:com.x.Entity?query=...")||[jpa]||@Scheduled + Repository||When consumeDelete=false, explicitly preserve the no-delete semantics||Same as above||B
from("mybatis:selectNodes")||[mybatis]||@Scheduled + Mapper||The statement id must resolve in the Mapper XML||Same as above||B
from("mongodb:db?collection=x")||[mongodb]||@Scheduled + MongoTemplate (except tailable cursors)||Do not degrade tailable cursors/change streams into polling||Change-stream real-time behavior is lost||C
from("elasticsearch:...")||[elasticsearch]||@Scheduled + ElasticsearchClient||Restore scroll semantics||Same as above||C

# 4. In-Process Channels
kind: endpoint
.to("direct:validate")||[direct]||Private method in the same class / injected Service call||direct is a synchronous in-process call, semantically equivalent to a method call||Keep the direct name as the target method name, e.g. validateOrder||A
from("direct:validate")||[direct]||Service public method||Same as above; one direct endpoint = one method callable from multiple places||Javadoc: Migrated from direct:validate||A
.to("direct-vm:x")||[direct-vm]||Cross-context call becomes an injected Bean||direct-vm crosses CamelContexts; in MVC it is a plain Bean call||Confirm lifecycle alignment on both sides||A
.to("seda:x")||[seda]||@Async + ThreadPoolTaskExecutor / ApplicationEventPublisher||seda is an async queue: threads, queue capacity, and rejection policy must be declared explicitly||Silently becoming synchronous is an error-level defect||B
from("seda:x?concurrentConsumers=5")||[seda]||@Async("xExecutor") + custom thread pool||concurrentConsumers→corePoolSize||Thread pool parameters must not rely on defaults||B
.to("vm:x")||[vm]||@Async + Executor||Same as seda||Same as above||B
from("vm:x")||[vm]||@Async method||Same as above||Same as above||B
from("disruptor:queue")||[disruptor]||@Async + LMAX Disruptor / bounded queue||Ring buffer size and wait strategy (BlockingWaitStrategy) must be explicit||Lost discard policies cause runaway backpressure||C
.to("disruptor:queue")||[disruptor]||Same as above||Same as above||Same as above||C
from("mock:result")||[mock]||Mockito verify / MockMvc assertions||Test-only; keep out of production code||Assertion counts must match the original expectedMessageCount||A
from("mock:result").expectedMessageCount(1)||[expectedMessageCount]||MockMvc + jsonPath||Translate each original assertion individually; do not merge||Keep assertion counts identical||A
from("dataset:...")||[dataset]||@ParameterizedTest + data source||Test-only||Same as above||A
from("browse:...")||[browse]||Delete (debugging aid)||browse in production code is leftover debugging||Mark as "intentionally removed" in the report||A
from("controlbus:...")||[controlbus]||Actuator endpoints||start/stop route → /actuator or @ConditionalOnProperty||Preserve runtime control semantics||B
from("ref:...")||[ref]||Inject Bean||ref points to a container Bean; use @Autowired directly||Bean names must line up||A

# 5. Outbound Endpoints to External Systems
kind: endpoint
.to("http://host/path")||[http]||RestClient / RestClient.Builder||Configure timeout, retry, and connection pool explicitly; Camel http has no default timeout||Missing timeouts exhaust threads — error severity||B
.to("https://host/path")||[https]||RestClient + TLS config||Do not relax certificate validation; migrate truststore config to application.yml||Same as above||B
.to("http4://host/path")||[http4]||RestClient||Same as above; bridgeEndpoint semantics disappear — watch for URL rewriting differences||Same as above||B
.toD("http://host/${header.id}")||[toD]||RestClient + URI template||Dynamic URLs → UriComponentsBuilder; watch encoding differences||Verify path-variable encoding behavior||B
.to("https://host/x?bridgeEndpoint=true")||[https]||RestClient||bridgeEndpoint is Camel-specific with no MVC equivalent; often causes double slashes in URLs||Unit-test URL assembly after migration||B
.to("bean:orderService?method=create")||[bean]||Direct call after injection||Keep the method name; match arguments by type||Keep original method names so grep comparison works||A
.process(new OrderProcessor())||[process]||@Service method||Stateless Processor → Service method; with member state → standalone Bean with explicit state parameters||Never pass Exchange into a Service||A
.process(exchange -> {...})||[process]||Private Service method||Split Exchange reads/writes in the lambda into parameters/return values||Preserve statement order from the original lambda||A
.to("class:com.x.Foo?method=bar")||[class]||new Foo().bar() / injection||The class endpoint bypasses the container; convert to a Bean in MVC||Check whether the original class relies on injection||B
.to("ref:foo")||[ref]||@Autowired Foo||Same as above||Match Bean names||A
.to("language:simple:...")||[language]||Expression evaluation (see the expression section)||Prefer translating the expression directly into Java||Complex expressions fall under category C||B
.to("dataformat:json:unmarshal")||[dataformat]||ObjectMapper.readValue||Same as above||Same as above||B
.to("jms:queue:audit")||[jms]||JmsTemplate.convertAndSend("audit", payload)||Copy persistence mode (persistent), priority, and TTL verbatim||Do not silently turn persistent delivery into non-persistent||B
.to("activemq:queue:audit")||[activemq]||JmsTemplate||Same as above||Same as above||B
.to("kafka:topic?acks=all")||[kafka]||KafkaTemplate.send||Copy acks, key, partitioner, and transactions verbatim||Make the acks=all vs default difference explicit||B
.to("rabbitmq:exchange?routingKey=k")||[rabbitmq]||RabbitTemplate.convertAndSend||Copy mandatory and confirm mode verbatim||Same as above||B
.to("aws2-s3:bucket?key=x")||[aws2-s3]||S3Client.putObject||Copy content-type, encryption, and storage class verbatim||Same as above||B
.to("aws2-sqs:queue")||[aws2-sqs]||SqsClient.sendMessage||Same as above||Same as above||B
.to("redis:key")||[redis]||RedisTemplate||Specify the serializer explicitly (StringRedisSerializer vs JDK)||Serializer mismatch makes data unreadable||B
.to("mongodb:db?collection=x")||[mongodb]||MongoTemplate.save||Same as above||Same as above||B
.to("jdbc:insert...")||[jdbc]||JdbcTemplate.update||Copy the SQL verbatim; keep parameter binding order||Keep SQL text greppable||A
.to("sql:insert...")||[sql]||JdbcTemplate.update||Same as above||Same as above||A
.to("file:outbox")||[file]||Files.write / FileChannel||Charset, line endings, temp-file + rename atomicity||Partial-file problems||B
.to("ftp://host/dir")||[ftp]||SftpRemoteFileTemplate.put||Same as above||Same as above||B
.to("mail:smtp://host")||[mail]||JavaMailSender.send||Copy subject/body encoding and attachment MIME types verbatim||Same as above||B
.to("smtp://host")||[smtp]||JavaMailSender||Same as above||Same as above||B
.to("log:foo?level=INFO")||[log]||log.info(...)||Keep the original message wording and key fields; map level to the matching log level||Keep log text comparable for production cross-checking||A
.to("exec:cmd")||[exec]||ProcessBuilder||Copy working directory, environment variables, and timeout verbatim||No timeout hangs threads forever||C
.to("caffeine:cache")||[caffeine]||@Cacheable / Caffeine Cache||Key generation rules must match||Same as above||B
.to("micrometer:counter:x")||[micrometer]||MeterRegistry.counter("x").increment()||Copy metric names and tags verbatim or dashboards break||Metric names are external contracts; never change them||A
.to("spring-redis:...")||[spring-redis]||RedisTemplate||Same as above||Same as above||B

# 6. Protocol and SaaS Integrations (Long-Tail Components)
kind: endpoint
from("cxf:bean:orderService")||[cxf]||JAX-WS client (cxf-spring-boot-starter-jaxws)||SOAP is not MVC semantics; keep on the consumer side, switch producers to WebServiceTemplate||Keep the original WSDL contract||C
from("spring-ws:...")||[spring-ws]||@Endpoint + @PayloadRoot (Spring Web Services)||Use Spring WS annotations for SOAP endpoints; do not mix into @RestController||Keep the XML contract (XSD) unchanged||C
from("grpc:...")||[grpc]||gRPC Service (grpc-spring-boot-starter)||HTTP/2 + protobuf; a different protocol from MVC||Do not touch .proto files||C
from("thrift:...")||[thrift]||TServlet / Thrift processor||Same as above||Same as above||C
from("netty:tcp://...")||[netty]||TCP server (Netty / Spring Integration)||Raw TCP is not HTTP; MVC cannot host it||Same as above||C
from("netty4:tcp://...")||[netty4]||Same as above||Same as above||Same as above||C
from("mina:tcp://...")||[mina]||Same as above||Same as above||Same as above||C
from("mllp:...")||[mllp]||HL7 MLLP server||Healthcare protocol; recommend retaining||Same as above||C
from("fhir:...")||[fhir]||HAPI FHIR server||Same as above||Same as above||C
from("websocket:...")||[websocket]||@ServerEndpoint / WebSocketHandler||WS is not MVC but can coexist with it||Keep paths identical||B
from("stomp:...")||[stomp]||STOMP over WebSocket||Same as above||Same as above||B
from("jira:...")||[jira]||@Scheduled + Jira REST Client, or @RestController webhook||Choose polling vs webhook to match the original implementation||Trigger mode must not change||B
from("github:...")||[github]||@RestController (webhook) + signature verification||Webhooks must verify signatures; never leave them open||Signature verification is a security boundary; missing is an error||B
from("slack:...")||[slack]||@RestController (Events API) + signature verification||Same as above||Same as above||B
from("telegram:...")||[telegram]||@Scheduled long polling / @RestController (webhook)||Token comes from configuration; never in code||Same as above||B
from("salesforce:...")||[salesforce]||@Scheduled + Salesforce REST Client||Use OAuth2; keep credentials external||Same as above||B
from("google-mail:...")||[google-mail]||@Scheduled + Gmail API||Same as above||Same as above||B
from("google-calendar:...")||[google-calendar]||@Scheduled + Calendar API||Same as above||Same as above||B
from("google-drive:...")||[google-drive]||@Scheduled + Drive API||Same as above||Same as above||B
from("aws2-ddb:...")||[aws2-ddb]||DynamoDB Streams (Kinesis Adapter)||Streaming semantics must not degrade into polling||Same as above||B
from("aws2-lambda:...")||[aws2-lambda]||Lambda Handler / @Scheduled invocation||Same as above||Same as above||B
from("aws2-kinesis:...")||[aws2-kinesis]||KinesisMessageDrivenChannelAdapter||Iterator position semantics||Same as above||B
from("kubernetes:...")||[kubernetes]||Fabric8 Kubernetes Client + @Scheduled||Same as above||Same as above||B
from("consul:...")||[consul]||Spring Cloud Consul||Service discovery/config center moves to Spring Cloud||Same as above||B
from("eureka:...")||[eureka]||Spring Cloud Netflix Eureka||Same as above||Same as above||B
from("zookeeper:...")||[zookeeper]||Curator + @Scheduled||Same as above||Same as above||B
from("ssh:...")||[ssh]||JSch / Apache MINA SSHD + @Scheduled||Same as above||Same as above||B
from("jmx:...")||[jmx]||JMX MBean / Actuator||Same as above||Same as above||B
from("snmp:...")||[snmp]||SNMP4J + @Scheduled||Same as above||Same as above||C
from("sip:...")||[sip]||SIP Servlet||Same as above||Same as above||C
from("smpp:...")||[smpp]||SMPP client library||Same as above||Same as above||C
from("xmpp:...")||[xmpp]||Smack||Same as above||Same as above||C
from("weather:...")||[weather]||RestClient||Pure HTTP query; switch directly to RestClient||Same as above||A
from("geocoder:...")||[geocoder]||RestClient||Same as above||Same as above||A
from("dns:...")||[dns]||InetAddress / dnsjava||Same as above||Same as above||B
from("solr:...")||[solr]||SolrJ + @Scheduled||Same as above||Same as above||B
from("couchdb:...")||[couchdb]||CouchDB client||Same as above||Same as above||B
from("cassandra:...")||[cassandra]||Cassandra Driver + @Scheduled||Same as above||Same as above||B
from("neo4j:...")||[neo4j]||Neo4j Driver||Same as above||Same as above||B
from("influxdb:...")||[influxdb]||InfluxDB Client||Same as above||Same as above||B
from("clickhouse:...")||[clickhouse]||ClickHouse JDBC||Same as above||Same as above||B
from("hashicorp-vault:...")||[hashicorp-vault]||Spring Vault||Same as above||Same as above||B
from("etcd3:...")||[etcd3]||Jetcd||Same as above||Same as above||B
from("hbase:...")||[hbase]||HBase Client||Same as above||Same as above||C
from("jt400:...")||[jt400]||JTOpen + @Scheduled||AS/400; recommend retaining||Same as above||C
from("sap:...")||[sap]||SAP JCo + @Scheduled||SAP RFC; recommend retaining||Same as above||C
from("quickfix:...")||[quickfix]||QuickFIX/J Application||FIX protocol; recommend retaining||Same as above||C
from("opcua:...")||[opcua]||OPC UA stack||Industrial protocol; recommend retaining||Same as above||C
from("modbus:...")||[modbus]||Modbus library||Same as above||Same as above||C
from("iec60870:...")||[iec60870]||IEC 60870 library||Same as above||Same as above||C
from("ldap:...")||[ldap]||Spring LDAP||Same as above||Same as above||B
from("elasticsearch-rest:...")||[elasticsearch-rest]||ElasticsearchClient||Same as above||Same as above||B
from("airtable:...")||[airtable]||RestClient||SaaS spreadsheet; switch directly to RestClient||Same as above||A

# 7. Routing and Distribution (EIP)
kind: eip
.choice()||[choice]||if / else if / switch||Branch order and conditions map one-to-one; do not merge conditions or reorder||One when → one if branch; order = DSL order||A
.when(simple("${header.type} == 'A'"))||[when]||if (condition)||simple/xpath expressions must translate directly into Java boolean expressions||Put the original condition text in a comment for comparison||A
.when(header("x").isEqualTo(1))||[when]||if ("1".equals(...))||Header values are Strings; comparisons like "1" vs 1 need explicit conversion||Document type-conversion differences in the review||A
.otherwise()||[otherwise]||else||Camel's otherwise covers all remaining cases; MVC must guarantee no branch is missed||The final else must exist||A
.end()||[end]||}||Ends a DSL block; only affects indentation||None||A
.filter(simple("${body} != null"))||[filter]||if (...) { ... } or early return||Behavior when filtered out must match the original (usually silent drop)||Put the filter condition in a comment||A
.split(body())||[split]||for / Stream.flatMap||Parallelism, streaming, and aggregation strategy must be explicit||Per-message exception handling semantics must not change after split||B
.split(body()).parallelProcessing()||[parallelProcessing]||parallelStream() or explicit Executor||Camel's default pool is 10; commonPool is CPU-1; one failure aborts the whole batch||Concurrency and failure isolation must be explicit — a high-frequency error source||B
.split(body()).streaming()||[streaming]||Stream / Iterator lazy traversal||streaming reduces memory, but no sorting before aggregation||Watch for OOM on large collections||B
.aggregate(header("id"), new MyAggregationStrategy())||[aggregate]||Collectors.groupingBy / stateful Service||Completion conditions (completionSize/Timeout/Predicate), concurrency, and timeout must be explicit||Lost aggregation timeouts leave requests hanging forever||C
.aggregationStrategy(...)||[aggregationStrategy]||BinaryOperator merge function||Merge order (first-arrived first-merged) must match the original strategy||Same as above||B
.completionSize(10)||[completionSize]||Batch of 10||Same as above||Same as above||A
.completionTimeout(2000)||[completionTimeout]||Timed flush / timeout fallback||Must specify what happens to incomplete batches (drop / persist / resend)||Silently dropped timeout batches are a common incident||B
.multicast()||[multicast]||Iterate handler list (serial/parallel)||parallelProcessing and stopOnException must be restored||Same as above||B
.recipientList(header("targets"))||[recipientList]||Map<String, Handler> strategy dispatch||Dynamic endpoint name → strategy key; preserve unknown-key fallback behavior||Same as above||B
.routingSlip(header("slip"))||[routingSlip]||Chain of responsibility / recursive dispatch||Completed steps do not roll back when a later slip step fails; preserve that semantics||Same as above||C
.dynamicRouter(bean(...))||[dynamicRouter]||Recursive routing table||Camel uses the return value to pick the next hop; model it as an explicit loop in MVC||Same as above||C
.loadBalance().roundRobin()||[loadBalance]||AtomicInteger round-robin / Spring's @LoadBalanced||Algorithm (roundRobin/random/sticky/failover/weighted) must match||sticky depends on exchange state; MVC must maintain its own||C
.loadBalance().roundRobin().to(a, b)||[roundRobin]||AtomicInteger modulo round-robin||Counter must be thread-safe; start point and reset policy must match||Plain int loses turns under concurrency||A
.recipientList(...).ignoreInvalidEndpoints()||[ignoreInvalidEndpoints]||Ignore unknown targets and warn||Confirm whether the original semantics is "ignore" or "fail"; do not silently turn it into an exception||Changing it to fail reduces availability||B
.throttle(100)||[throttle]||Resilience4j RateLimiter / Bucket4j||Copy time window, concurrency limit, and rejection policy verbatim||Response when throttled must match||B
.throttle(5).timePeriodMillis(1000)||[timePeriodMillis]||RateLimiter refresh period||Camel refills permits on a fixed period, unlike the smooth refill of a token bucket||Burst behavior differs||B
.delay(1000)||[delay]||ScheduledExecutorService / Thread.sleep (forbidden)||Blocking a web thread is an incident; delay must be asynchronous||Never sleep inside a Controller||B
.loop(3)||[loop]||for (int i=0;i<3;i++)||Semantics of the message copy inside the loop||Same as above||A
.sampling(1)||[sampling]||Counter / probability check||Sampling rate semantics must match||Same as above||B
.sort(body(), comparator)||[sort]||List.sort / Stream.sorted||Comparator must be identical (including null handling)||Same as above||A
.wireTap("direct:audit")||[wireTap]||ApplicationEventPublisher.publishEvent + @Async listeners||Must be truly asynchronous and listener failures must not leak into the main flow; preserve copy semantics (deep copy by default)||Synchronous wireTap is an error-level defect||B
.enrich("http://x", strategy)||[enrich]||Composed Service calls (fetch then merge)||Timeout, merge strategy, and original-body retention rules||Missing timeout drags down the main flow||B
.pollEnrich("file:inbox")||[pollEnrich]||@Scheduled fetch / one-shot query||pollEnrich timeout behavior when no data (returns null immediately by default)||Same as above||B
.idempotentConsumer(header("id"), repo)||[idempotentConsumer]||Unique constraint + idempotency table / Redis SETNX||Key construction rules must match; duplicate handling (skip vs error)||Changing the idempotency key causes double postings||B
.claimCheck(...)||[claimCheck]||Object-storage staging + references||Size threshold for externalizing large messages and cleanup policy||Same as above||C
.resequence(header("seq"))||[resequence]||DB ordering / stateful buffer||Capacity, timeout, and rejection policy must be explicit||Same as above||C
.resequence(...).batch()||[batch]||Buffer first, then sort (cannot stream)||batch must wait for all items or timeout; reproduce equivalent buffering after conversion||Unbounded buffering causes OOM||B
.resequence(...).timeout(1000)||[timeout]||Timeout flush timer||Timeout value must match and a fallback flush must exist||Lost timeouts leave messages stuck||B
.saga()||[saga]||Saga orchestration (state machine / compensation service)||Every compensation action must be implemented; Camel's saga is in-memory/delegated||Missing compensation causes data inconsistency||C
.circuitBreaker()||[circuitBreaker]||Resilience4j @CircuitBreaker||Copy thresholds, half-open, and open duration verbatim||Same as above||B
.onFallback()||[onFallback]||Fallback method / degraded response||Fallback return value must match||Same as above||A
.convertBodyTo(Order.class)||[convertBodyTo]||Typed method parameter / ObjectMapper.convertValue||Make implicit conversion explicit; conversion failure exception types must align||Same as above||A
.transform(body())||[transform]||Assignment / map expression||Translate the expression into Java||Same as above||A
.setBody(constant("ok"))||[setBody]||return "ok" / assignment||Handle constants, expressions, and method references separately||Same as above||A
.setHeader("k", constant("v"))||[setHeader]||Local variable / DTO field||Do not simulate headers with request.setAttribute||Keep header names and value semantics||A
.setHeaders(map)||[setHeaders]||Batch assignment / Map construction||Same as above||Same as above||A
.removeHeader("k")||[removeHeader]||Remove (MVC does not leak headers)||Mark as "intentionally removed" in the report||None||A
.removeHeaders("*")||[removeHeaders]||Remove||Same as above||None||A
.copyHeaders(map)||[copyHeaders]||Map.putAll||Same as above||Same as above||A
.setProperty("p", v)||[setProperty]||Local variable||Properties are exchange-scoped and not propagated across threads; in MVC they are method-local variables||Pass explicitly across async boundaries||A
.removeProperty("p")||[removeProperty]||Remove||Same as above||None||A
.setVariable("v", x)||[setVariable]||Local variable (Camel 4 semantics)||Same as above||None||A
.setExchangePattern(InOnly)||[setExchangePattern]||void method / async send||InOnly means fire-and-forget; make it explicitly async in MVC||Document semantic changes in the review||B
.marshal().json()||[marshal]||@ResponseBody + Jackson||ObjectMapper configuration (naming strategy, date format) must match the original dataFormat||Do not change field-name casing strategy||A
.unmarshal().json(Order.class)||[unmarshal]||@RequestBody / ObjectMapper.readValue||Unknown-field handling (FAIL_ON_UNKNOWN_PROPERTIES) must match||Same as above||A
.validate()||[validate]||@Valid + Bean Validation||Validation messages, field order, and failure status codes||Validation annotations must map one-to-one to original rules||B
.script("groovy", ...)||[script]||Translate to Java or keep a script engine||Script logic cannot be analyzed statically; prefer hand-written equivalent Java||Translate scripts line by line||C
.doTry()||[doTry]||try {||Camel's doTry is a local exception boundary||Exception boundaries must not widen||A
.doCatch(Exception.class)||[doCatch]||catch (Exception e)||Catch matching order must follow the DSL||Same as above||A
.doFinally()||[doFinally]||finally||Cleanup in finally must not be lost||Resource leak point||A
.log("received ${body}")||[log]||log.info("received {}", body)||Keep original wording and key fields; map level to log level||Keep log text comparable for production cross-checking||A
.throwException(new OrderException())||[throwException]||throw new OrderException()||Exception type and message unchanged||Same as above||A
.policy(...)||[policy]||AOP aspect / HandlerInterceptor||Extract cross-cutting logic (audit, authorization) into aspects; do not inline into business methods||Aspect ordering must match||B
.stop()||[stop]||return (early exit)||No steps execute after stop; in MVC that is a return||Subsequent steps must not execute||A
.inOnly()||[inOnly]||void / async||Same as above||Same as above||B
.inOut()||[inOut]||Synchronous return||Default mode; usually transparent||Same as above||A

# 8. Exceptions and Reliability
kind: eip
onException(IllegalArgumentException.class)||[onException]||@ExceptionHandler (@RestControllerAdvice)||Only for exceptions handled at the HTTP boundary; internal Service handling uses try/catch + domain exceptions||Advice method name maps to the exception type for easy comparison||A
.handled(true)||[handled]||Do not rethrow after catch||handled(true) swallows the exception; in MVC convert it to a response instead of letting it become 500||Swallowing exceptions blinds monitoring; log them||A
.handled(false)||[handled]||throw / ResponseStatusException||Status code mapping must match the original setHeader(HTTP_RESPONSE_CODE)||Same as above||B
.continued(true)||[continued]||Continue after catch (rare)||Camel's continued keeps routing; no direct MVC equivalent||Rewrite as an explicit flow||C
.maximumRedeliveries(3)||[maximumRedeliveries]||@Retryable(maxAttempts=4)||Camel's N redeliveries = initial + N retries; Spring's maxAttempts includes the initial attempt — off by one||The off-by-one is a high-frequency mistake||B
.redeliveryDelay(2000)||[redeliveryDelay]||@Retryable(backoff=@Backoff(delay=2000))||Fixed delay vs exponential backoff; choose per original config||Same as above||A
.backOffMultiplier(2)||[backOffMultiplier]||@Backoff(multiplier=2)||Same as above||Same as above||A
.useExponentialBackOff()||[useExponentialBackOff]||@Backoff(multiplier=2)||Linear and exponential backoff must be distinguished; default is fixed delay||Wrong backoff strategy causes retry storms||A
.retryWhile(...)||[retryWhile]||RetryTemplate + custom policy||Conditional retry requires a custom policy in Spring||Same as above||B
.onRedelivery(...)||[onRedelivery]||@Recover / retry listener||Pre-redelivery processing must not be lost||Same as above||B
.useOriginalMessage()||[useOriginalMessage]||Keep a copy of the original payload||Retries must use the original message, not the modified one||Semantic differences change retry outcomes||B
errorHandler(deadLetterChannel("jms:queue:DLQ"))||[deadLetterChannel]||@Retryable + Service that sends to DLQ on failure||Copy retry count, backoff, and DLQ target verbatim; preserve DLQ message headers||Lost DLQ means messages vanish forever — error severity||B
errorHandler(defaultErrorHandler())||[defaultErrorHandler]||Default exception propagation||Camel does not swallow by default; MVC returns 500||Status codes must match||A
errorHandler(noErrorHandler())||[noErrorHandler]||Throw directly||Same as above||Same as above||A
.onCompletion()||[onCompletion]||finally / @AfterReturning||Implement completion callbacks for both success and failure paths separately||Callback failures must not affect the main flow||B
.onCompletion().modeBeforeConsumer()||[modeBeforeConsumer]||@AfterReturning (run before response is returned)||before/after consumer timing differs and affects the response body||Wrong timing changes the response||B
.onException(...).to("log:...")||[log]||log.error(...)||Keep log level and wording||Same as above||A
.transacted()||[transacted]||@Transactional (public Service method)||Transaction boundaries must neither grow nor shrink; Camel's transacted defaults to PROPAGATION_REQUIRED||Self-invocation bypass is a common pitfall||B
.transacted("PROPAGATION_REQUIRES_NEW")||[transacted]||@Transactional(propagation=REQUIRES_NEW)||Propagation behavior maps verbatim||Same as above||B
.rollback()||[rollback]||throw + @Transactional rollback||Cases that mark rollback without throwing must be explicit||Same as above||B
.markRollbackOnly()||[markRollbackOnly]||TransactionAspectSupport.currentTransactionStatus().setRollbackOnly()||Same as above||Same as above||B
.routePolicy(...)||[routePolicy]||@Scheduled + health check / scheduled toggle||Restore route start/stop policies (e.g. cron windows)||Same as above||C

# 9. Concurrency and Threading
kind: eip
.threads(5)||[threads]||ThreadPoolTaskExecutor(core=5)||Pool size, queue, rejection policy, and keepAlive must be explicit||Default thread pools are not acceptable||B
.threads(5).maxPoolSize(20)||[maxPoolSize]||setMaxPoolSize(20)||Same as above||Same as above||B
.threadPoolProfile("p")||[threadPoolProfile]||@Bean ThreadPoolTaskExecutor||Profile name → Bean name||Match Bean names||A
.async()||[async]||@Async||Must enable @EnableAsync and define a thread pool||The default SimpleAsyncTaskExecutor creates unbounded threads||B
.executorService(...)||[executorService]||Inject Executor||Distinguish shared vs dedicated thread pools||Same as above||B

# 10. Interception and Cross-Cutting Concerns
kind: eip
.intercept()||[intercept]||HandlerInterceptor / Filter / AOP||Interception points (from/to/sendToEndpoint) differ semantically and must be mapped separately||Interceptor order must match||B
.interceptFrom("direct:*")||[interceptFrom]||Filter / @ControllerAdvice||Intercept by entry point → Servlet Filter||Same as above||B
.interceptSendToEndpoint("http*")||[interceptSendToEndpoint]||RestClient interceptor / ClientHttpRequestInterceptor||Intercept by outbound target → client interceptor||Same as above||B
.intercept().to("log:...")||[log]||MDC / logging aspect||Restore traceId propagation||Broken traceId chains are a common problem||B

# 11. Data Formats
kind: dataformat
.json()||[json]||Jackson ObjectMapper||Naming strategy, date format, null handling, unknown-field policy||Keep DTO field names unchanged||A
.jacksonxml()||[jacksonxml]||Jackson XML||Root element name, namespaces||Same as above||B
.jaxb()||[jaxb]||JAXB / Jackson XML||Keep annotations (@XmlRootElement)||Same as above||B
.xml()||[xml]||Jackson XML / DOM||Same as above||Same as above||B
.soap()||[soap]||JAX-WS / Spring WS||SOAP is not MVC semantics; recommend retaining||See category C||C
.csv()||[csv]||OpenCSV / Jackson CSV||Delimiter, quoting, header, charset||Parsing rules must match||B
.avro()||[avro]||Avro SpecificRecord||Schema version compatibility||Same as above||B
.protobuf()||[protobuf]||Protobuf Message||Field numbers must not change||Same as above||B
.string()||[string]||Pass String through||UTF-8 charset||Same as above||A
.base64()||[base64]||Base64.getEncoder()||Line breaks, URL-safe variant||Same as above||A
.marshal().gzipDeflater()||[gzip][gzipDeflater]||GZIPOutputStream||Compression level and whether to keep the original header||Compression streams must be closed or files get corrupted||A
.zip()||[zip]||ZipOutputStream||Same as above||Same as above||A
.tar()||[tar]||Commons Compress||Same as above||Same as above||B
.yaml()||[yaml]||Jackson YAML||Same as above||Same as above||B
.beanio()||[beanio]||Fixed-width/delimited parsing (hand-written)||Format specification must align field by field||Same as above||C
.bindy()||[bindy]||Hand-written parsing / BeanIO||Same as above||Same as above||C
.hl7()||[hl7]||HAPI HL7||Message version, segment structure||Same as above||C
.pgp()||[pgp]||BouncyCastle PGP||Keys, algorithms||Same as above||C
.crypto()||[crypto]||JCE||Algorithm, key management||Keys must not be hard-coded||C
.ical()||[ical]||iCal4j||Same as above||Same as above||C
.rss()||[rss]||ROME||Same as above||Same as above||C
.univocity()||[univocity]||Univocity Parsers||Same as above||Same as above||B

# 12. Expression Languages
kind: expression
simple("${header.id}")||[simple]||Method parameter / local variable||${header.x}→parameter, ${body}→input parameter, ${exchangeProperty.x}→local variable||Put the original expression in a comment||A
simple("${body.id}")||[simple]||order.getId()||Nested property access must handle null||Same as above||A
constant("x")||[constant]||Literal||Same as above||Same as above||A
header("x")||[header]||@RequestHeader("x") / method parameter||Header names are case-insensitive; value semantics must match||Same as above||A
body()||[body]||Method input parameter||Same as above||Same as above||A
exchangeProperty("p")||[exchangeProperty]||Local variable||Properties are not propagated across threads||Same as above||A
variable("v")||[variable]||Local variable||Same as above||Same as above||A
xpath("/order/id")||[xpath]||XPath / JAXB extraction||Namespace prefixes must match||Lost namespaces are a common problem||B
jsonpath("$.order.id")||[jsonpath]||Jackson JsonNode / JsonPath||Path-expression syntax differences (Jayway vs Camel)||Same as above||B
groovy("...")||[groovy]||Translate to Java||Not statically analyzable||Line-by-line comparison||C
js("...")||[js]||Translate to Java / GraalJS||Same as above||Same as above||C
jexl("...")||[jexl]||Translate to Java||Same as above||Same as above||C
mvel("...")||[mvel]||Translate to Java||Same as above||Same as above||C
ognl("...")||[ognl]||Translate to Java||Same as above||Same as above||C
spel("...")||[spel]||SpEL expression||Native in Spring; can be kept||Same as above||A
method("bean", "m")||[method]||Direct Bean method call||Same as above||Same as above||A
ref("bean")||[ref]||@Autowired||Same as above||Same as above||A
date("yyyy-MM-dd")||[date]||DateTimeFormatter||Time zone must be explicit||Timezone differences cause off-by-one-day bugs||B
i18n("key")||[i18n]||MessageSource||Message keys must match resource files||Same as above||B

# 13. Configuration and Lifecycle
kind: config
camel.main.*||[camel-main]||server.* / spring.* in application.yml||Map item by item; document the fate of removed entries||Record config changes in the migration plan||B
camel.springboot.*||[camel-springboot]||application.yml||Same as above||Same as above||B
camel.servlet.mapping||[camel-servlet]||server.servlet.context-path / @RequestMapping prefix||Losing the /camel/* prefix causes 404s||Same as above||B
camel.rest.*||[camel-rest]||spring.jackson.* + server.*||Same as above||Same as above||B
camel.component.xxx.*||[camel-component]||spring.* config of the corresponding starter||Migrate component-level config item by item||Same as above||B
properties("classpath:app.properties")||[properties]||@PropertySource / application.yml||Placeholder ${x} syntax must match||Same as above||A
{{placeholder}}||[placeholder]||${placeholder}||Camel uses {{}}, Spring uses ${}; batch replacement must avoid false matches||Compile and start to verify after replacement||A
routeId("order-create")||[routeId]||@RouteRef("order-create") annotation||Custom annotation with RUNTIME retention for review and blame traceability||Must be on the method, or the report cannot locate it||A
.routeDescription("...")||[routeDescription]||Javadoc||Same as above||Same as above||A
.routeGroup("orders")||[routeGroup]||Class-level comment / package grouping||Same as above||Same as above||A
.startupOrder(1)||[startupOrder]||@DependsOn / @Order||Startup order affects dependency readiness||Wrong order causes startup failure||B
.autoStartup(false)||[autoStartup]||@ConditionalOnProperty||Preserve the switch for routes disabled by default||Same as above||B
.routeTemplate("t")||[routeTemplate]||Template method / factory||Dynamic routing; high cost to staticize||See category C||C
kamelet:xxx||[kamelet]||No equivalent (Kamelet is a Camel ecosystem feature)||Recommend keeping as an independent module||Same as above||C
getContext().addRoutes(...)||[addRoutes]||@Bean dynamic registration||Dynamic route creation at runtime has no MVC equivalent||Same as above||C
Exchange.HTTP_RESPONSE_CODE||[HTTP_RESPONSE_CODE]||ResponseEntity.status(...)||Verify status codes one by one||Status codes are external contracts||A
Exchange.HTTP_QUERY / HTTP_PATH||[HTTP_QUERY]||@RequestParam / @PathVariable||Same as above||Same as above||A
Exchange.FILE_NAME||[FILE_NAME]||Path.getFileName()||Same as above||Same as above||A
getIn().getHeader("x")||[getHeader]||@RequestHeader / parameter||Same as above||Same as above||A
getIn().getBody()||[getBody]||Method input parameter||Same as above||Same as above||A
getIn().setBody(...)||[setBody]||return / assignment||Same as above||Same as above||A
ProducerTemplate.requestBody(...)||[ProducerTemplate]||Inject Service and call directly||Remove the template layer; do not bring ProducerTemplate into MVC||Same as above||A
ProducerTemplate.sendBody(...)||[sendBody]||Same as above||Same as above||Same as above||A
MDC / exchange property for traceId||[MDC]||MDC.put + Filter||Complete the traceId propagation chain||Broken chains distort troubleshooting||B
streamCaching()||[streamCaching]||Not needed (MVC has no streaming body)||Camel's stream caching enables reading the body multiple times||Mark as removed||A
messageHistory()||[messageHistory]||Not needed / Micrometer Tracing||Debugging aid||Same as above||A
tracer()||[tracer]||Micrometer Tracing / OTel||Provide an observability replacement||Same as above||B

# 14. Testing
kind: test
MockEndpoint||[MockEndpoint]||MockMvc + jsonPath assertions||Translate each expectedMessageCount / expectedHeaderReceived assertion individually||Keep assertion counts identical||A
AdviceWith||[AdviceWith]||@MockBean / @MockitoBean dependency replacement||Route weaving → Bean replacement||Same as above||A
@UseAdviceWith||[UseAdviceWith]||@WebMvcTest||Same as above||Same as above||A
NotifyBuilder||[NotifyBuilder]||Awaitility + MockMvc polling||Async assertions; never use Thread.sleep||Timeouts must be explicit||B
ProducerTemplate.requestBody("direct:x")||[ProducerTemplate]||Call the Service directly||Same as above||Same as above||A
camel-test-spring-junit5||[camel-test]||@SpringBootTest + MockMvc||Replace the test base class||Same as above||A
@MockEndpoints||[MockEndpoints]||@MockBean||Same as above||Same as above||A
assertMockEndpointsSatisfied()||[assertMockEndpointsSatisfied]||MockMvc assertions + verify()||Same as above||Same as above||A

# 15. XML DSL Structure
kind: config
<camelContext>||[camelContext]||@SpringBootApplication + remove routes-include-pattern||Spring takes over the XML camelContext; camel.main.routes-include-pattern must be removed after migration or routes load twice at startup||Map the startup class to the XML file one-to-one and document removals in the plan||A
<routeContext id="x">||[routeContext]||RouteBuilder per group inside @Configuration / grouped Services||Routes in the same routeContext stay grouped in MVC; do not split them||Use the group name as the @RouteRef prefix for traceability||A
<routeContextRef ref="x"/>||[routeContextRef]||@Import / component scanning||Convert references into Spring wiring relationships||Group boundaries must be preserved or routes scatter in the report||A
<endpoint id="x" uri="..."/>||[endpoint]||@Bean named endpoint / constant||Replace named endpoints referenced in multiple places with Beans or constants||Keep the endpoint id unchanged||A
<dataFormats><json id="j"/></dataFormats>||[dataFormats]||ObjectMapper Bean||Express named data formats as ObjectMapper Beans in MVC||Document ids and purposes in the migration plan||A
<routes> and <route id="x">||[xmlRoute]||Controller method / Service method||One method per XML route; routes only orchestrate, extract logic into Services||Use the XML id for @RouteRef; the "original code" column shows the XML snippet||A
"""


# ---- Quick reference: a two-column cheat sheet of the most frequent mappings (full table below) ----
QUICK = [
    ('from("http://…") / rest("/x")', '@RestController + @GetMapping/@PostMapping'),
    ('.process(...) / .bean(xxx)', '@Service method'),
    ('.marshal() / .unmarshal()', 'Jackson / Gson / manual DTO conversion'),
    ('.choice().when()', 'if / switch / strategy pattern'),
    ('.split()', 'Loop over a List'),
    ('.aggregate()', 'Collectors.groupingBy / aggregation method'),
    ('.to("kafka:xxx")', 'KafkaTemplate'),
    ('.to("jms:queue:xxx")', 'JmsTemplate'),
    ('.to("http://…")', 'RestClient'),
    ('.wireTap(...)', 'ApplicationEventPublisher + @Async'),
    ('.transacted()', '@Transactional'),
    ('onException(...)', '@ExceptionHandler / @RestControllerAdvice'),
    ('from("jms:…")', '@JmsListener'),
    ('from("kafka:…")', '@KafkaListener'),
    ('from("timer:…")', '@Scheduled(fixedRate/delay)'),
    ('from("quartz:…") / cron:', '@Scheduled(cron)'),
    ('from("file:…")', '@Scheduled polling + WatchService'),
    ('from("direct:…")', 'Method call in the same class'),
    ('from("seda:…") / vm:', '@Async + ThreadPoolTaskExecutor'),
    ('Exchange.HTTP_RESPONSE_CODE', 'ResponseEntity.status(...)'),
    ('{{placeholder}}', '${placeholder}'),
    ('ProducerTemplate.requestBody(…)', 'Inject the Service and call directly'),
]


def parse(data: str) -> List[Dict]:
    entries: List[Dict] = []
    category, kind = "", ""
    for raw in data.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# "):
            category = line[2:].strip()
            continue
        if line.startswith("kind:"):
            kind = line[5:].strip()
            continue
        parts = [p.strip() for p in line.split("||")]
        if len(parts) != 6:
            raise SystemExit(f"Expected 6 fields (separated by ||), got: {line!r}")
        camel, tokens, spring, rule, anchor, risk = parts
        if risk not in RISK_TITLE:
            raise SystemExit(f"Unknown risk level {risk!r}: {line!r}")
        tok = re.findall(r"\[([^\]]+)\]", tokens)
        if not tok:
            raise SystemExit(f"Missing [token]: {line!r}")
        entries.append({
            "camel": camel, "tokens": tok, "spring": spring,
            "rule": rule, "anchor": anchor, "risk": risk,
            "kind": kind, "category": category,
        })
    return entries


def esc(text: str) -> str:
    return _html.escape(str(text), quote=False)


def cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", "<br>")


def render_md(entries: List[Dict]) -> str:
    from collections import Counter, OrderedDict

    counts = Counter(e["kind"] for e in entries)
    risks = Counter(e["risk"] for e in entries)
    out: List[str] = []
    a = out.append

    a("# Camel → Spring Boot MVC Mapping Reference (Complete)\n")
    a("> This file is generated by `tools/build_mapping_ref.py`; do not edit it by hand. To change the table, edit `DATA` in the script.\n")
    a(f"**{len(entries)}** mappings in total: endpoint {counts['endpoint']} · EIP {counts['eip']} · "
      f"data format {counts['dataformat']} · expression {counts['expression']} · "
      f"config {counts['config']} · test {counts['test']}.\n")
    a("**Risk levels** (determine how a mapping is used):\n")
    a("| Level | Meaning | Handling |")
    a("|---|---|---|")
    a("| **A** | Semantics map one-to-one; mechanically convertible | Generate directly; an `ok` comment in the report suffices |")
    a("| **B** | Convertible, but with semantic drift (config/concurrency/transactions/contracts) | Must write a review comment and confirm each item |")
    a("| **C** | Do not force it; after translation it \"looks right but runs wrong\" | Add to the retention list and isolate behind an adapter |\n")

    a("## Quick Reference\n")
    a("| Camel | Spring Boot MVC |")
    a("|---|---|")
    for c, s in QUICK:
        a(f"| `{cell(c)}` | {cell(s)} |")
    a("")

    a("## Browse by Category\n")
    seen = OrderedDict()
    for e in entries:
        seen.setdefault((e["kind"], e["category"]), []).append(e)
    for kind in ["endpoint", "eip", "dataformat", "expression", "config", "test"]:
        cats = [c for k, c in seen if k == kind]
        if not cats:
            continue
        a(f"- **{KIND_TITLE[kind]}**: " + " · ".join(cats))
    a("")

    for (kind, cat), items in seen.items():
        a(f"## {cat}\n")
        a(f"*{KIND_TITLE[kind]} · {len(items)} entries*\n")
        a("| Camel | Spring Boot MVC | Conversion Rule | Comparability Anchor | Risk |")
        a("|---|---|---|---|---|")
        for e in items:
            a(f"| `{cell(e['camel'])}` | {cell(e['spring'])} | {cell(e['rule'])} | "
              f"{cell(e['anchor'])} | {e['risk']} |")
        a("")

    a("## Handling Components Not Listed Here\n")
    a("Camel has 300+ components; listing every one is impossible. The tables above cover the 99% that show up in practice; "
      "for anything missing, apply the generic rule according to its **direction**:\n")
    a("| Shape | Interpretation | Target |")
    a("|---|---|---|")
    a("| `from(\"xxx:...\")` | It is an input source | Scheduled polling / message listener / event subscription / protocol server. "
      "Determine the trigger mode and failure redelivery first, then map to the closest category in sections 2/3 |")
    a("| `to(\"xxx:...\")` | It is an output target | The corresponding client SDK (prefer the official starter). "
      "Must preserve timeout, retry, idempotency, and serialization |")
    a("| Bidirectional (both from and to) | Check direction first | Same as above |")
    a("| `camel-xxx-starter` dependency | Should be removable after migration | Confirm no other references before removing; "
      "if it cannot be removed, Camel leftovers remain — add to the retention list |\n")
    a("`tools/camel_inventory.py` lists tokens actually used in the project but missing from the table as `unmapped`; "
      "when that happens, extend the table first (edit `DATA` and rerun this script), then convert. "
      "This is what makes \"general-purpose\" more than a slogan.\n")

    a("## Maintenance\n")
    a("```bash\npython3 tools/build_mapping_ref.py      # regenerate json + md + html\n```\n")
    a("To add an entry, add one line to `DATA` with six fields separated by `||`: "
      "`Camel syntax || [match token] || Spring target || conversion rule || comparability anchor || risk level`.")
    return "\n".join(out) + "\n"


def main() -> None:
    entries = parse(DATA)
    ids = [e["camel"] for e in entries]
    dup = {x for x in ids if ids.count(x) > 1}
    if dup:
        raise SystemExit(f"Duplicate entries: {sorted(dup)}")
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "description": "Complete Camel → Spring Boot MVC mapping reference for inventory / agent / report scripts",
        "riskLegend": RISK_TITLE,
        "counts": {},
        "entries": entries,
    }
    from collections import Counter
    payload["counts"] = dict(Counter(e["kind"] for e in entries))
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    OUT_MD.write_text(render_md(entries), encoding="utf-8")
    print(f"entries={len(entries)}  kinds={payload['counts']}")
    print(f"json={OUT_JSON.relative_to(ROOT)}  md={OUT_MD.relative_to(ROOT)}")
    main_html(entries)




HTML_CSS = """
:root{--fg:#1b1f24;--muted:#5c6672;--line:#e3e7ec;--panel:#fff;--bg:#f6f8fa;
--a:#1a7f37;--b:#9a6700;--c:#c9252d;--accent:#2f6feb;--code:#f3f5f7}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:32px 24px 80px}
h1{font-size:24px;margin:0 0 6px}
.sub{color:var(--muted);margin:0 0 20px;font-size:13px}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:18px}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 14px;font-size:12px;color:var(--muted)}
.stat b{display:block;font-size:18px;color:var(--fg);font-weight:600}
.bar{position:sticky;top:0;z-index:5;background:rgba(246,248,250,.94);backdrop-filter:blur(8px);
padding:12px 0;border-bottom:1px solid var(--line);margin-bottom:20px;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
input[type=search]{flex:1;min-width:240px;padding:8px 12px;border:1px solid var(--line);border-radius:8px;
background:var(--panel);font-size:13px;color:inherit}
input[type=search]:focus{outline:2px solid color-mix(in srgb,var(--accent) 30%,transparent);border-color:var(--accent)}
button{padding:7px 12px;border:1px solid var(--line);background:var(--panel);border-radius:8px;
font-size:12px;cursor:pointer;color:var(--muted)}
button.on{border-color:currentColor;font-weight:600}
button[data-r=A].on{color:var(--a)} button[data-r=B].on{color:var(--b)} button[data-r=C].on{color:var(--c)}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);
border-radius:10px;overflow:hidden;font-size:13px;table-layout:fixed}
th{background:var(--code);text-align:left;font-size:11.5px;letter-spacing:.04em;color:var(--muted);
padding:9px 12px;font-weight:600;border-bottom:1px solid var(--line)}
td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:0}
tr.hide{display:none}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;
background:var(--code);padding:1px 5px;border-radius:4px;overflow-wrap:break-word}
td.c1 code{background:none;padding:0;color:var(--fg);font-weight:500}
.risk{display:inline-block;width:20px;text-align:center;border-radius:5px;font-size:11px;font-weight:700;
font-family:ui-monospace,monospace}
.risk.A{background:rgba(26,127,55,.12);color:var(--a)}
.risk.B{background:rgba(154,103,0,.14);color:var(--b)}
.risk.C{background:rgba(201,37,45,.12);color:var(--c)}
h2{font-size:15px;margin:34px 0 12px;padding-bottom:6px;border-bottom:1px solid var(--line)}
h2 span{color:var(--muted);font-weight:400;font-size:12px;margin-left:8px}
.quick{display:grid;grid-template-columns:1fr 1fr;gap:0 18px}
.quick div{padding:7px 0;border-bottom:1px dashed var(--line);font-size:13px}
.quick b{font-family:ui-monospace,monospace;font-weight:500;font-size:12px}
.quick span{color:var(--muted)}
.none{padding:40px;text-align:center;color:var(--muted)}
footer{margin-top:40px;color:var(--muted);font-size:12px;text-align:center}
"""

HTML_JS = """
const q = document.getElementById('q');
const btns = [...document.querySelectorAll('button[data-r]')];
const active = new Set(['A','B','C']);
let empty = 0;
function apply(){
  const kw = q.value.trim().toLowerCase();
  empty = 0;
  document.querySelectorAll('tbody tr').forEach(tr=>{
    const okR = active.has(tr.dataset.risk);
    const okK = !kw || tr.textContent.toLowerCase().includes(kw);
    const show = okR && okK;
    tr.classList.toggle('hide', !show);
    if(show) empty = 1;
  });
  document.querySelectorAll('section.cat').forEach(sec=>{
    const any = [...sec.querySelectorAll('tbody tr')].some(tr=>!tr.classList.contains('hide'));
    sec.style.display = any ? '' : 'none';
  });
  document.getElementById('none').style.display = empty ? 'none' : 'block';
}
q.addEventListener('input', apply);
btns.forEach(b=>b.addEventListener('click', ()=>{
  const r = b.dataset.r;
  if(active.has(r)){active.delete(r); b.classList.remove('on');}
  else {active.add(r); b.classList.add('on');}
  apply();
}));
apply();
"""


def render_html(entries: List[Dict]) -> str:
    from collections import Counter

    counts = Counter(e["kind"] for e in entries)
    risks = Counter(e["risk"] for e in entries)
    sections = []
    order = []
    bucket: Dict[str, List[Dict]] = {}
    for e in entries:
        key = e["category"]
        if key not in bucket:
            bucket[key] = []
            order.append(key)
        bucket[key].append(e)

    for key in order:
        items = bucket[key]
        trs = "".join(
            f"<tr data-risk='{e['risk']}'>"
            f"<td class='c1'><code>{esc(e['camel'])}</code></td>"
            f"<td><span class='risk {e['risk']}'>{e['risk']}</span></td>"
            f"<td>{esc(e['spring'])}</td>"
            f"<td>{esc(e['rule'])}</td>"
            f"<td>{esc(e['anchor'])}</td></tr>"
            for e in items
        )
        sections.append(
            f"<section class='cat'><h2>{esc(key)}<span>{esc(KIND_TITLE[items[0]['kind']])} · {len(items)} entries</span></h2>"
            "<table><colgroup><col style='width:24%'><col style='width:5%'><col style='width:19%'>"
            "<col style='width:31%'><col style='width:21%'></colgroup>"
            "<thead><tr><th>Camel</th><th>Risk</th><th>Spring Boot MVC</th><th>Conversion Rule</th>"
            f"<th>Comparability Anchor</th></tr></thead><tbody>{trs}</tbody></table></section>"
        )

    quick = "".join(f"<div><b>{esc(c)}</b><br><span>{esc(s)}</span></div>" for c, s in QUICK)

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Camel → Spring Boot MVC Mapping Reference</title>
<style>{HTML_CSS}</style></head><body><div class="wrap">
<h1>Camel → Spring Boot MVC Mapping Reference</h1>
<p class="sub">{len(entries)} entries covering endpoints / EIP / data formats / expressions / config / testing.
A straightforward · B needs confirmation · C do not force (retain). Generated by <code>tools/build_mapping_ref.py</code>.</p>

<div class="stats">
  <div class="stat"><b>{len(entries)}</b>mappings</div>
  <div class="stat"><b>{counts['endpoint']}</b>endpoint</div>
  <div class="stat"><b>{counts['eip']}</b>EIP</div>
  <div class="stat"><b>{counts['dataformat']}</b>data format</div>
  <div class="stat"><b>{counts['expression']}</b>expression</div>
  <div class="stat"><b>{counts['config']}</b>config</div>
  <div class="stat"><b>{risks['A']} / {risks['B']} / {risks['C']}</b>A / B / C</div>
</div>

<div class="bar">
  <input id="q" type="search" placeholder="Search: split, kafka, transaction, file, jms, xpath…">
  <button data-r="A" class="on">A straightforward</button>
  <button data-r="B" class="on">B needs confirmation</button>
  <button data-r="C" class="on">C retain</button>
</div>

<div id="none" class="none" style="display:none">No matching entries</div>

<section class="cat"><h2>Quick Reference<span>The 22 most frequent mappings</span></h2><div class="quick">{quick}</div></section>

{''.join(sections)}

<footer>To change the table, edit DATA in <code>tools/build_mapping_ref.py</code> and rerun; do not edit this file by hand</footer>
</div><script>{HTML_JS}</script></body></html>"""


def main_html(entries: List[Dict]) -> None:
    out = OUT_MD.with_suffix(".html")
    out.write_text(render_html(entries), encoding="utf-8")
    print(f"html={out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
