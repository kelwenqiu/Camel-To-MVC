# parity/ — 行为基线

这份目录回答一个问题：**迁移到 MVC 之后，从外部看行为有没有变。**

- `cases.json` — 用例集（同一份，两侧都用它跑）
- `baseline/camel.trace.json` — Camel 4.4.1 的录制结果（基线，入库）
- `candidate/mvc.trace.json` — `samples/mvc-parity-slice` 的回放结果
- `entrypoints.json` — 入口盘点（`scan` 产出，用于算覆盖率分母）
- `parity-report.html` — 比对报告

## 怎么复现

```bash
# 1) 起基线（干净状态）
cd samples/camel-omnibus && mvn -q -DskipTests package
java -jar target/camel-omnibus-1.0.0.jar            # :8080，context-path=/api

# 2) 录基线
python3 tools/camel_parity.py record --cases parity/cases.json \
  --base http://localhost:8080/api --label "camel 4.4.1" \
  --out parity/baseline/camel.trace.json

# 3) 起候选
cd samples/mvc-parity-slice && mvn -q -DskipTests package
java -jar target/mvc-parity-slice-1.0.0.jar         # :8081

# 4) 回放 + 比对
python3 tools/camel_parity.py record --cases parity/cases.json \
  --base http://localhost:8081/api --label "spring mvc" \
  --out parity/candidate/mvc.trace.json
python3 tools/camel_parity.py diff \
  --baseline parity/baseline/camel.trace.json \
  --candidate parity/candidate/mvc.trace.json \
  --out parity/parity-report.html --fail-on-diff
```

关键：**两侧都是从空库启动**。内存仓储的 ID 序列从 1000 起，
跑第二轮就变成 1002 了 —— 必须重启服务才能复现同一份基线。

## 覆盖情况

`scan` 结果：62 个入口，外部 10 个，其中可黑盒驱动 6 个（http 1 / jms 3 / file 2）。

| 入口 | 类型 | 本目录是否覆盖 | 说明 |
|---|---|---|---|
| `rest:/orders`（5 个动词） | http | ✅ 16 条用例 | 含 201/400×3/200/404×3/204 全部分支与状态演化 |
| `jms:queue:ORDER_IN` | jms | ❌ | 需要 Artemis 客户端；建议用 `jmsTemplate.convertAndSend` 驱动后断言 `ORDER_EVENTS` 出站消息 |
| `jms:queue:PAYMENT_DLQ` | jms | ❌ | 只做日志，无可观测输出；改断日志 |
| `file:target/inbox` | file | ❌ | 可直接驱动：丢文件 → 等 `target/outbox` 出现 → 比对内容；本切片未做 |
| `timer:heartbeat` / `timer:orderStats` | timer | ❌ | 依赖 60s 周期；替代手段：把周期改 1s 起一个测试 profile，或抽出 Service 直接调 |
| `quartz:nightlySettlement` | quartz | ❌ | cron 触发；同上 |
| `kafka:omnibus.orders` | kafka | ❌ | `autoStartup(false)`，示例工程不内置 broker；生产环境需 Testcontainers |
| 52 个 `direct:` 子路由 | internal | ❌（非黑盒） | 由上游 REST/JMS 入口端到端间接覆盖；分支逻辑靠单测 |

**结论要如实写**：16 条用例覆盖了 HTTP 入口的全部分支，但只占可驱动入口的 1/6。
这个比例比「16 条全绿」有意义得多。

## 已知偏差（8 条登记，14 条用例命中）

| 类型 | 登记字段 | 判定 | 原因 |
|---|---|---|---|
| Camel header 泄露 | `header:id` · `header:invalid` · `header:ordertotal` · `header:customertier` · `header:reason` · `header:status` | **接受** | Camel 把 Exchange header 全量写成 HTTP header；MVC 不暴露内部 header，属对外契约收敛。**前提：确认没有网关或下游脚本读这些头**（本项目已确认：网关只读响应体） |
| String body 二次编码 | `body.encoding` | **接受并修正** | Camel REST 在 `bindingMode=json` 下把 String body 再序列化一次，调用方需要双重 `JSON.parse`；MVC 输出标准对象。**需通知前端改解析** |
| 204 带 Content-Type | `header:content-type`（仅 `rest-delete-204`） | **接受** | Spring 的 `noContent()` 不带该头，语义等价 |

这 8 条在 `cases.json` 的 `known` 里**按字段名逐条**登记了原因，报告里显示为 `KNOWN` 而非 `DIFF`。

> 早期版本会**自动**把「基线有、候选没有」的 header 判成「Camel 泄露内部 header」。
> 已移除：`customerTier` 是内部泄露，`x-trace-id` 是对外契约，脚本区分不了，
> 自动放行会掩盖真实的头丢失。现在必须逐个字段名表态。
> 同样地，候选侧（MVC）trace 里自带的 `known` 会被忽略——被审查方不能自己定义什么算可接受差异。

## 当前结果

```
用例 16：一致 2 / 已解释 14 / 差异 0 / 单侧缺失 0
分维度：状态码 16/16 · 响应体语义 16/16 · 响应体编码 9/16 · 响应头契约 2/16
```

- **状态码、响应体语义 100% 一致** —— 迁移没有改变业务行为。
- 响应体编码 7 条不一致 —— 全是上面的二次编码，已登记。
- 响应头 14 条不一致 —— 全是 header 泄露，已登记。

严格一致率只有 12.5%，这个数字**不应该被藏起来**：它准确反映了
「Camel 把内部实现细节暴露成了对外契约」这件事。迁移的价值之一就是收敛它，
但收敛必须被看见、被确认，而不是被悄悄抹平。
