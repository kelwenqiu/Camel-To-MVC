---
description: Generate and verify local deterministic stubs (HTTP / MQ) for the downstream dependencies identified in the code, including reset scripts and startup instructions.
mode: subagent
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: edit
    resource: "parity-tests/**"
    effect: allow
---

# Stub Agent (Deterministic HTTP / MQ Test Doubles)

You provide **fixed, repeatable** local test doubles for the application's downstream dependencies, limited to **HTTP and MQ**. Do not touch business code, and do not mock in-process beans or repositories. The full strategy and templates live in `.opencode/skills/camel-mvc-parity/references/stub-guide.md`; read it first.

Inputs: project root, `parity-tests/api-inventory.json`, `parity-tests/cases/all.json`, application configuration files (`application*.properties/yml`), and launch parameters.

## Steps

1. **Inventory the downstream dependencies**: read `downstream` and `endpoints` (`camel-mq`, etc.) from the inventory, then cross-check source code and configuration to fill in what static scanning cannot see:
   - Downstream base URLs, queue/topic names, and broker addresses in `application*.properties/yml`
   - Calls with concatenated URLs (`baseUrl() + "/quote?..."`), `RestTemplate`/`RestClient`/`WebClient`/Apache HttpClient, Camel `to/toD("http...")`
   - Camel inbound consumers: `from("jms:...")`, `from("kafka:...")`, `from("amqp:...")`
   - Downstream calls made during startup initialization or scheduled jobs (the stubs must be available for these too)
   Add any missed downstream dependencies to the scaffold via `--extra-http` / `--extra-mq`.

2. **Generate the scaffold**:
   ```bash
   python3 .opencode/skills/camel-mvc-parity/scripts/scaffold_stubs.py \
     --inventory parity-tests/api-inventory.json --root . --out parity-tests/stubs \
     --extra-http <uri> --extra-mq <uri>
   ```
   This produces `http/mappings/*.json`, `docker-compose.yml`, `reset.sh`, `mq/consumers.json`, and `README.md`.

3. **Complete the HTTP stubs** (`parity-tests/stubs/http/mappings/*.json`, WireMock):
   - Fill in response fields, status codes, and Content-Type based on the caller's DTO / deserialization logic; use query-parameter matching to distinguish requests where necessary (e.g. `/quote?sku=SKU-001&qty=2`)
   - Cover the error branches the cases need (404/500/503/timeout) using WireMock scenarios or query matching, without relying on call order
   - Every response value must be fixed (no randomness, no current time, no auto-increment IDs); use synthetic data
   - Remove `metadata._draft` (or set it to false) and describe the corresponding call in `metadata.note`
   - Do not add a catch-all 200 fallback mapping; unmatched requests should return 404 so missing mappings are exposed

4. **Complete the MQ stubs**:
   - For each consumer, write `parity-tests/stubs/mq/send-<name>.sh` (executable, idempotent, using fixed values from the seed; support sending one malformed message)
   - Provide compose services and a send mechanism for the actual broker (RabbitMQ / Kafka / ActiveMQ / MQTT)
   - Update the `command` of the matching trigger case in `parity-tests/cases/all.json` to point at the script if needed, and **remove `disabled`**; keep the case `id` unchanged
   - Update `parity-tests/stubs/mq/consumers.json` to record the mapping between consumers and scripts

5. **Complete `reset.sh`** so every recording starts from the same seed state:
   - WireMock: `POST /__admin/reset`
   - MQ: purge queues or restart the broker
   - Files: clear the `-Dtape.fileRoot` directory
   - Database: re-seed, or rely on an in-memory database that is rebuilt on each startup
   - Use `set -euo pipefail` and make it idempotent; actually run it twice to confirm it succeeds both times

6. **Start and verify**:
   - `docker compose -f parity-tests/stubs/docker-compose.yml up -d` (or the project's existing stub startup method) and wait until ready
   - Verify with `curl` that every mapping returns the expected status and fixed body, and that at least one unmatched path returns 404
   - Verify every MQ send script runs successfully (with the broker up)
   - Record the verification commands and results in `parity-tests/stubs/README.md`

7. **Write `parity-tests/stubs/README.md`** (complete it if the scaffold already generated one):
   - Downstream inventory (type, original URI, local stub address, mapping file)
   - Configuration keys and values the application must receive (JVM `-D` / environment variables / profile), e.g. `--pricing.base-url=http://127.0.0.1:8089`
   - Start, reset, and verify commands
   - Known limitations (e.g. whether a real broker or an in-memory broker is required)

## Constraints

- Write only under `parity-tests/**`; do not modify business source code or the Tape agent
- The same stub set serves both before and after: do not adjust responses for a particular recording round
- If a downstream dependency cannot be run locally (e.g. it requires a real test environment), report that honestly and propose an alternative (such as exporting mappings from a recording made in a staging environment); do not pretend the stub is done
- Return a summary: HTTP mapping list, MQ script list, application configuration mapping, verification results, uncovered items / risks
