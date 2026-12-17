# Stub Generation Guide (HTTP / MQ)

Covers downstream HTTP and MQ only. Principle: **stubs replace dependency services, not business code**. Do not mock services, repositories, or DAOs — SQL and message payloads are still produced by the real code.

## 1. Find every downstream dependency

Static scanning only detects literal URIs (`to("http://...")`, `from("jms:...")`). The following must be checked by hand and added to the stub inventory:

- Downstream base URLs, hosts, ports, and queue/topic names in `application*.properties/yml` (e.g. `pricing.base-url`)
- Calls with concatenated URLs (e.g. `baseUrl() + "/quote?sku=..."`)
- Call sites of `RestTemplate` / `RestClient` / `WebClient` / Apache HttpClient
- Camel `to("http...")`, `to("http4...")`, `to("ahc...")`, `to("jms:...")`, `to("kafka:...")`
- Camel consumers `from("jms:...")`, `from("kafka:...")`, `from("amqp:...")`
- Downstream calls in scheduled jobs or startup initialization (their events land in `background.json`, and they also need working stubs)

Missing a downstream causes real requests to hit nonexistent addresses during recording, so cases time out or return 5xx; if both sides fail with the same error, it will be misjudged as "identical". Every downstream call must therefore work during the stub phase.

## 2. Scaffold

```bash
python3 .opencode/skills/camel-mvc-parity/scripts/scaffold_stubs.py \
  --inventory parity-tests/api-inventory.json \
  --root . --out parity-tests/stubs \
  --extra-http http://downstream-host/quote \
  --extra-http http://downstream-host/echo
```

Generates:
- `http/mappings/<path>.json`: WireMock mapping drafts (`metadata._draft=true`)
- `docker-compose.yml`: WireMock + detected MQ brokers (RabbitMQ / Kafka / ActiveMQ / MQTT)
- `reset.sh`: reset script template
- `mq/consumers.json` and `README.md`

## 3. HTTP stubs (WireMock)

Fixed port (8089 by default). Point the application's downstream base URLs at `http://127.0.0.1:8089` via configuration/environment variables; do not change code defaults.

Happy-path response example:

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

Scenario / error branch example (503 then 200, to exercise retry logic):

```json
{
  "scenarioName": "quote-retry",
  "requiredScenarioState": "Started",
  "newScenarioState": "Recovered",
  "request": { "method": "GET", "urlPath": "/quote", "queryParameters": { "sku": { "equalTo": "SKU-RETRY" } } },
  "response": { "status": 503, "body": "temporarily unavailable" }
}
```

Requirements:
- Response fields must satisfy the caller's DTO deserialization; when unsure, follow the DTO / `Map.get(...)` usage in source code
- The same request always returns the same result (no randomness, no current time, no auto-increment; hard-code IDs)
- Do not add a catch-all 200 fallback; let unmatched requests return 404 so missing mappings are exposed
- After changing mappings, reload with `POST http://127.0.0.1:8089/__admin/mappings/reset` or restart the container
- Verify each path with `curl` for the expected status and body, and record the verification commands in `stubs/README.md`

## 4. MQ stubs (local broker)

Prefer a local broker (real serialization/delivery behavior) over an in-process mock:

| Protocol | Compose service | Local address | Send mechanism |
| --- | --- | --- | --- |
| AMQP / RabbitMQ | `rabbitmq:3-management` | 5672 / management API 15672 | Management API publish or `rabbitmqadmin` |
| Kafka | `bitnami/kafka:3.7` (KRaft) | 9092 | `kafka-console-producer.sh` |
| JMS / ActiveMQ | `apache/activemq-classic` | 61616 / 8161 | Project MQ client or web console |
| MQTT | `eclipse-mosquitto` | 1883 | `mosquitto_pub` |

Consumer cases (`kind: "trigger"`) require:
- A repeatable send script in `stubs/mq/send-<name>.sh` (the same script is used before and after)
- Message bodies using fixed field values from the seed; also prepare one malformed-message case (bad JSON / missing field / unknown type)
- `settleMs` long enough to cover consumption to completion; consumer-thread events land in `background.json`
- Purging queues/topics before each recording (`reset.sh` or broker restart) so leftover messages are not consumed

RabbitMQ send example:

```bash
curl -fsS -u guest:guest -X POST http://127.0.0.1:15672/api/exchanges/%2f/amq.default/publish \
  -H 'Content-Type: application/json' \
  -d '{"properties":{},"routing_key":"orders.created","payload":"{\"orderId\":1,\"sku\":\"SKU-001\",\"qty\":2}","payload_encoding":"string"}'
```

Kafka send example:

```bash
echo '{"orderId":1,"sku":"SKU-001","qty":2}' | \
  docker compose -f parity-tests/stubs/docker-compose.yml exec -T kafka \
  kafka-console-producer.sh --bootstrap-server localhost:9092 --topic orders.created
```

## 5. reset.sh (run before every recording)

Restore state to exactly the seed:
1. WireMock: `POST /__admin/reset` (clears the journal and resets scenario state)
2. MQ: purge queues / recreate topics / restart broker containers
3. Files: clear the directory configured via `-Dtape.fileRoot`
4. Database: re-run schema+seed, or let the app use an in-memory DB rebuilt on each startup (such as H2 in the sample)
5. Application caches: simply restart the app process

`reset.sh` must be idempotent and repeatable; failures must fail loudly (`set -euo pipefail`), never silently skip.

## 6. Handoff to the test agent (write into stubs/README.md)

- Every application configuration key and the value pointing at a stub (e.g. `--pricing.base-url=http://127.0.0.1:8089`, `SPRING_DATASOURCE_URL=...`, `SPRING_RABBITMQ_HOST=127.0.0.1`)
- Commands to start the stubs and to wait for readiness
- Reset command
- Mapping inventory (path / scenario / corresponding downstream)
