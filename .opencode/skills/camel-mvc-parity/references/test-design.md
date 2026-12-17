# Designing Full-Coverage API Cases

The goal is for the same test suite to produce comparable inputs and outputs before and after the migration. Coverage matters more than raw case count: cover the four basic scenarios for every entry point first, then add business branches — do not write only the happy path.

## 0. Auto-generated starting point

`scripts/generate_cases.py` builds the skeleton from `api-inventory.json` + source code: every HTTP entry point gets happy, validation (`{}`, 400), not-found (if the path has variables), and unauthorized (if authorization annotations are present); every MQ consumer gets two `disabled` trigger drafts. Drafts carry `_draft: true`, meaning their values are inferred and must be verified manually.

The skeleton only covers the minimal "entry-point-level" matrix. The following must be added by hand: business state conflicts, boundary values, Content-Type variants, real seed values, and MQ send commands (and removing `disabled` afterward). Cases with `disabled: true` are skipped by `run_cases.py` and must not remain in the final suite.

## 1. Minimal matrix per HTTP entry point

| Scenario | When needed | Example |
| --- | --- | --- |
| Happy path | Always | Valid JSON + an existing ID → 200/201 with key fields in the body |
| Validation failure | `@Valid` / manual validation / required parameters | Missing required field, wrong type (`"qty": "abc"`), invalid enum, negative quantity → 400 |
| Resource not found | Path contains `{id}`/`{sku}` | Use a non-existent ID → 404 (or the project's error code) |
| Authorization failure | Endpoint is protected | No token → 401; insufficient role → 403 |
| State conflict / business failure | State machines, inventory, idempotency | Duplicate create, out of stock, duplicate request → 409/422 |
| Content-Type variants | XML/form/multipart supported | Wrong Content-Type → 415 |
| Boundary values | Numeric/length limits | qty=0, qty at max, overlong strings, empty-list pagination |

Different methods on the same path count as separate entry points.

## 2. MQ consumer cases

Camel's `from("jms:queue:orders")` has no HTTP input; use a `kind: "trigger"` case:

```json
{
  "id": "mq-orders-consume-happy",
  "kind": "trigger",
  "command": "python3 parity-tests/send_mq.py --queue orders --payload '{\"orderId\":1}'",
  "settleMs": 2000
}
```

Requirements:
- The message sent by `command` matches what the real producer sends (field names, types, Content-Type)
- `settleMs` gives consumption enough time to finish; increase it if the consumption chain is long (e.g. it calls downstream HTTP)
- Each consumer entry point needs at least one normal message and one malformed message (bad JSON, missing field, unknown type); the latter verifies error handling / dead-letter behavior
- Send scripts live under `parity-tests/` and are committed with the cases

MQ consumer threads have no inbound HTTP trace, so their events appear in `background.json` (see `references/tape-coverage.md`); inspect background separately during comparison.

## 3. Case fields

| Field | Required | Description |
| --- | --- | --- |
| `id` | Yes | Unique; matches `^[A-Za-z0-9][A-Za-z0-9._-]*$`; used automatically as `X-Tape-Trace-Id`; name as `<resource>-<action>-<scenario>` |
| `kind` | No | `http` (default) or `trigger` (only runs the command, sends no HTTP request) |
| `method` | For http | GET/POST/PUT/DELETE/PATCH |
| `path` | For http | Relative path, e.g. `/api/orders`; may include a query string `?page=1` |
| `url` | No | Absolute URL; overrides `path` |
| `headers` | No | Extra request headers; HTTP cases automatically add `X-Tape-Trace-Id` |
| `body` | No | Object/array → serialized as JSON with `Content-Type: application/json`; string → sent as-is |
| `expectStatus` | Recommended | Integer or array. A mismatch marks the case failed (recording still proceeds) |
| `setup` | No | Array of shell commands run before the request, for setting up state (e.g. creating a record first) |
| `settleMs` | No | Milliseconds to wait after the case runs, for asynchronous consumption to finish |
| `command` | For trigger | Shell command that sends the MQ message, etc. |
| `traceId` | No | Overrides the default trace id (rarely needed) |
| `disabled` | No | When `true`, the runner skips the case (used for unfinished MQ trigger drafts); everything must be completed and `disabled` removed before delivery |

Case file format: `{"cases": [ ... ]}` or a bare array. Execution order is array order.

## 4. Naming and data

- Example `id`s: `orders-create-happy`, `orders-create-missing-qty`, `orders-get-not-found`, `products-get-happy`, `mq-orders-consume-malformed`
- `id` appears in the `traceId` field of `requests/*.json`, which is how files are matched to cases — **never rename it midway**
- Use path-variable values that exist in the seed (e.g. `SKU-001` in the sample); fix random/time values so both recordings receive identical inputs
- Write operations mutate state: execute in order and reset database/files/MQ to the initial seed before recording; if state differs between the two recordings, output differences cannot be attributed to the code
- Dynamic fields in responses (timestamps, auto-increment IDs) need no special handling in cases — normalize them during comparison; fields used as **inputs** must be fixed values

## 5. Complete example

```json
{
  "cases": [
    {
      "id": "products-get-happy",
      "method": "GET",
      "path": "/api/products/SKU-001",
      "expectStatus": 200
    },
    {
      "id": "products-get-not-found",
      "method": "GET",
      "path": "/api/products/SKU-404",
      "expectStatus": 404
    },
    {
      "id": "orders-create-happy",
      "method": "POST",
      "path": "/api/orders",
      "headers": { "Content-Type": "application/json" },
      "body": { "customer": "alice", "sku": "SKU-001", "qty": 2 },
      "expectStatus": 201
    },
    {
      "id": "orders-create-missing-qty",
      "method": "POST",
      "path": "/api/orders",
      "headers": { "Content-Type": "application/json" },
      "body": { "customer": "alice", "sku": "SKU-001" },
      "expectStatus": 400
    },
    {
      "id": "mq-orders-created-consume",
      "kind": "trigger",
      "command": "python3 parity-tests/send_mq.py --queue orders.created --file parity-tests/fixtures/order-created.json",
      "settleMs": 2000
    }
  ]
}
```
