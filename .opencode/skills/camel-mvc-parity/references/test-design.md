# API 全覆盖用例设计

目标是同一份用例在迁移前后产生可比的输入输出。覆盖优先于用例数量：每个入口先把四类场景写全，再补业务分支，不要只写 happy path。

## 0. 自动生成起点

`scripts/generate_cases.py` 从 `api-inventory.json` + 源码生成骨架：每个 HTTP 入口给 happy、validation（`{}`，400）、not-found（若路径含参数）、unauthorized（若有鉴权注解）；每个 MQ 消费者给两条 `disabled` 的 trigger 草稿。草稿带 `_draft: true`，代表其取值由推断得到，必须人工核对。

骨架只覆盖"入口级"最小矩阵，以下必须人工补：业务状态冲突、边界值、Content-Type 变体、真实 seed 值、MQ 发送命令（补完后删掉 `disabled`）。`disabled: true` 的用例会被 `run_cases.py` 跳过，不能留到最终用例集里。

## 1. 每个 HTTP 入口的最小矩阵

| 场景 | 何时需要 | 例子 |
| --- | --- | --- |
| 正常路径 | 必有 | 合法 JSON + 存在的 ID → 200/201，body 含关键字段 |
| 参数校验失败 | 有 `@Valid`/手写校验/必填参数 | 缺必填字段、类型错误（`"qty": "abc"`）、非法枚举、负数量 → 400 |
| 资源不存在 | 路径含 `{id}`/`{sku}` | 用不存在的 ID → 404（或项目约定的错误码） |
| 鉴权失败 | 有鉴权 | 不带 token → 401；角色不足 → 403 |
| 状态冲突/业务失败 | 有状态机/库存/幂等 | 重复创建、库存不足、重复请求 → 409/422 |
| Content-Type 变体 | 支持 XML/表单/multipart | 发错 Content-Type → 415 |
| 边界值 | 数值/长度限制 | qty=0、qty=上限、超长字符串、空列表分页 |

同一路径的不同 method 各算一个入口。

## 2. MQ 消费用例

Camel 的 `from("jms:queue:orders")` 没有 HTTP 输入，用 `kind: "trigger"` 用例：

```json
{
  "id": "mq-orders-consume-happy",
  "kind": "trigger",
  "command": "python3 parity-tests/send_mq.py --queue orders --payload '{\"orderId\":1}'",
  "settleMs": 2000
}
```

要求：
- `command` 发送的消息体与真实生产者一致（字段名、类型、Content-Type）
- `settleMs` 足够消费完成；若消费链路长（再调下游 HTTP），再加长
- 一个消费入口至少一条正常消息 + 一条异常消息（畸形 JSON、缺字段、未知类型），后者用于验证错误处理/死信行为
- 发送脚本放在 `parity-tests/`，与用例一起入库

MQ 消费线程没有入站 HTTP trace，相关事件会出现在 `background.json`（见 `references/tape-coverage.md`），对比时需要单独看 background。

## 3. 用例字段

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 是 | 唯一，匹配 `^[A-Za-z0-9][A-Za-z0-9._-]*$`；自动作为 `X-Tape-Trace-Id`；命名 `<资源>-<动作>-<场景>` |
| `kind` | 否 | `http`（默认）或 `trigger`（只执行 command，不发 HTTP） |
| `method` | http 时 | GET/POST/PUT/DELETE/PATCH |
| `path` | http 时 | 相对路径，如 `/api/orders`；可带 query `?page=1` |
| `url` | 否 | 绝对 URL，覆盖 `path` |
| `headers` | 否 | 额外请求头；http 用例自动加 `X-Tape-Trace-Id` |
| `body` | 否 | 对象/数组 → JSON 自动加 `Content-Type: application/json`；字符串 → 原样发送 |
| `expectStatus` | 建议 | 整数或数组。不匹配会把用例标为失败（录制仍会进行） |
| `setup` | 否 | 请求前执行的 shell 命令数组，用于准备状态（如先建一条数据） |
| `settleMs` | 否 | 用例执行后等待的毫秒数，用于异步消费完成 |
| `command` | trigger 时 | 发送 MQ 消息等的 shell 命令 |
| `traceId` | 否 | 覆盖默认 trace id（一般不用） |
| `disabled` | 否 | `true` 时执行器跳过该用例（用于未完成的 MQ trigger 草稿）；交付前必须全部补齐并删除 |

用例文件格式：`{"cases": [ ... ]}` 或直接数组。执行顺序即数组顺序。

## 4. 命名与数据

- `id` 示例：`orders-create-happy`、`orders-create-missing-qty`、`orders-get-not-found`、`products-get-happy`、`mq-orders-consume-malformed`
- `id` 会出现在 `requests/*.json` 的 `traceId` 字段里，靠它把文件和用例对上，**不要中途改名**
- 路径参数用 seed 里确定存在的值（如示例的 `SKU-001`）；固定随机/时间值，避免两次录制输入不同
- 写操作会改变状态：按顺序执行，并在开始录制前把数据库/文件/MQ 重置到初始 seed；如果两次录制之间状态不同，输出差异无法归因于代码
- 对响应里的动态字段（时间戳、自增 ID）不需要在用例里处理，比较阶段再归一化；但作为**输入**的字段必须是固定值

## 5. 完整示例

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
