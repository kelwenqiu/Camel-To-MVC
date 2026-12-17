# Stub 生成指南（HTTP / MQ）

只覆盖下游 HTTP 与 MQ。原则：**stub 替换的是依赖服务，不是业务代码**。Service/Repository/DAO 不 mock，SQL 与消息体仍由真实代码生成。

## 1. 找出全部下游

静态扫描只能发现字面量 URI（`to("http://...")`、`from("jms:...")`）。以下位置必须人工核对并补进 stub 清单：

- `application*.properties/yml` 中的下游 base URL、host、port、队列/topic 名称（如 `pricing.base-url`）
- 代码里拼接 URL 的调用（如 `baseUrl() + "/quote?sku=..."`）
- `RestTemplate` / `RestClient` / `WebClient` / Apache HttpClient 的调用点
- Camel `to("http...")`、`to("http4...")`、`to("ahc...")`、`to("jms:...")`、`to("kafka:...")`
- Camel 消费者 `from("jms:...")`、`from("kafka:...")`、`from("amqp:...")`
- 定时任务、启动初始化里的下游调用（其录制事件会进入 `background.json`，同样需要 stub 可用）

漏掉一个下游会导致录制时真实请求打到不存在的地址，用例超时或返回 5xx；如果两边都失败但报错一致，会被误判为"一致"。因此 stub 阶段必须跑通每条下游调用。

## 2. 脚手架

```bash
python3 .opencode/skills/camel-mvc-parity/scripts/scaffold_stubs.py \
  --inventory parity-tests/api-inventory.json \
  --root . --out parity-tests/stubs \
  --extra-http http://downstream-host/quote \
  --extra-http http://downstream-host/echo
```

生成：
- `http/mappings/<path>.json`：WireMock mapping 草稿（`metadata._draft=true`）
- `docker-compose.yml`：WireMock + 检测到的 MQ broker（RabbitMQ / Kafka / ActiveMQ / MQTT）
- `reset.sh`：重置脚本模板
- `mq/consumers.json` 与 `README.md`

## 3. HTTP stub（WireMock）

固定端口（默认 8089）。应用通过配置/环境变量把下游 base URL 指向 `http://127.0.0.1:8089`，不要改代码默认值。

正常响应示例：

```json
{
  "name": "pricing-quote-sku-001-qty-2",
  "request": {
    "method": "GET",
    "urlPath": "/quote",
    "queryParameters": {
      "sku": { "equalTo": "SKU-001" },
      "qty": { "equalTo": "2" }
    }
  },
  "response": {
    "status": 200,
    "headers": { "Content-Type": "application/json" },
    "jsonBody": { "sku": "SKU-001", "qty": 2, "unitPrice": 19.99, "total": 39.98, "quoteId": "Q-FIXED-001" }
  }
}
```

场景/错误分支示例（先 503 后 200，验证重试逻辑）：

```json
{
  "scenarioName": "quote-retry",
  "requiredScenarioState": "Started",
  "newScenarioState": "Recovered",
  "request": { "method": "GET", "urlPath": "/quote", "queryParameters": { "sku": { "equalTo": "SKU-RETRY" } } },
  "response": { "status": 503, "body": "temporarily unavailable" }
}
```

要求：
- 响应字段必须满足调用方 DTO 的反序列化；不确定时按源码里的 DTO / `Map.get(...)` 补齐字段
- 同一请求永远返回同一结果（无随机、无当前时间、无自增；需要 ID 就写死）
- 不要加 catch-all 的 200 兜底；未命中让它 404，便于暴露漏配
- 修改 mapping 后 `POST http://127.0.0.1:8089/__admin/mappings/reset` 或重启容器重新加载
- 用 `curl` 逐个验证路径返回预期状态与 body，并把验证命令记录进 `stubs/README.md`

## 4. MQ stub（本地 broker）

优先本地 broker（真实序列化/投递行为），不是进程内 mock：

| 协议 | compose 服务 | 本地地址 | 发送方式 |
| --- | --- | --- | --- |
| AMQP / RabbitMQ | `rabbitmq:3-management` | 5672 / 管理 API 15672 | 管理 API publish 或 `rabbitmqadmin` |
| Kafka | `bitnami/kafka:3.7`（KRaft） | 9092 | `kafka-console-producer.sh` |
| JMS / ActiveMQ | `apache/activemq-classic` | 61616 / 8161 | 项目 MQ 客户端或 Web 控制台 |
| MQTT | `eclipse-mosquitto` | 1883 | `mosquitto_pub` |

消费用例（`kind: "trigger"`）要求：
- 在 `stubs/mq/send-<name>.sh` 写可重复执行的发送脚本（同一份脚本 before/after 都用）
- 消息体使用 seed 中确定的字段值；同时准备一条畸形消息用例（畸形 JSON / 缺字段 / 未知类型）
- `settleMs` 覆盖消费到完成的时间；消费线程的事件会进入 `background.json`
- 每次录制前清空队列/topic（`reset.sh` 或 broker 重启），避免上一轮残留消息被消费

RabbitMQ 发送示例：

```bash
curl -fsS -u guest:guest -X POST http://127.0.0.1:15672/api/exchanges/%2f/amq.default/publish \
  -H 'Content-Type: application/json' \
  -d '{"properties":{},"routing_key":"orders.created","payload":"{\"orderId\":1,\"sku\":\"SKU-001\",\"qty\":2}","payload_encoding":"string"}'
```

Kafka 发送示例：

```bash
echo '{"orderId":1,"sku":"SKU-001","qty":2}' | \
  docker compose -f parity-tests/stubs/docker-compose.yml exec -T kafka \
  kafka-console-producer.sh --bootstrap-server localhost:9092 --topic orders.created
```

## 5. reset.sh（每次录制前执行）

必须把状态恢复到与 seed 完全一致：
1. WireMock：`POST /__admin/reset`（清 journal + 重置 scenario 状态）
2. MQ：清空队列 / 重建 topic / 重启 broker 容器
3. 文件：清空 `-Dtape.fileRoot` 对应目录
4. 数据库：重新执行 schema+seed，或让应用使用每次启动重建的内存库（如示例的 H2）
5. 应用自身缓存：重启应用进程即可

`reset.sh` 需幂等，可重复执行；执行失败要显式报错（`set -euo pipefail`），不能静默跳过。

## 6. 交给 test agent 的说明（写入 stubs/README.md）

- 每个应用配置键名与指向 stub 的值（如 `--pricing.base-url=http://127.0.0.1:8089`、`SPRING_DATASOURCE_URL=...`、`SPRING_RABBITMQ_HOST=127.0.0.1`）
- 启动 stub 的命令、等待就绪的检查命令
- 重置命令
- mapping 清单（路径 / 场景 / 对应下游）
