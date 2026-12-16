# 让现有 Camel 项目可被录制：前置条件与改造清单

先给结论：**绝大多数情况下，业务代码一行都不用改。** 需要动的是「运行环境」和「配置」，
不是「行为」。因为黑盒比对的前提就是**被测系统保持原样** —— 一旦为了好测而改语义，
录下来的基线就不再是「迁移前的真实行为」，比对也就失去了意义。

判断顺序：能不能起 → 能不能从外部打 → 两轮结果一不一样。三步都过，零改动。

---

## 1. 五分钟自检

```bash
# ① 能构建、能启动
mvn -q -DskipTests package && java -jar target/app.jar

# ② 能从一个固定端口打通一个真实端点
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8080/api/orders

# ③ 重启两次，同一个请求的响应一致（忽略时间/ID）
curl -s http://localhost:8080/api/orders/NOPE > /tmp/a.json
# 重启服务
curl -s http://localhost:8080/api/orders/NOPE > /tmp/b.json
diff /tmp/a.json /tmp/b.json && echo "确定性 OK"

# ④ 没有连不上的外部中间件
grep -rn "amqp://\|kafka:\|jdbc:oracle\|jdbc:mysql\|http://" src/main/resources | head
```

四条全过 → 直接 `record`，不改任何东西。有一条不过，按下面三类处理。

---

## 2. 三类改动（按侵入性递增）

### A. 配置层（改 `application-*.yml` / 环境变量，不动 Java）

| 项 | 怎么改 | 不改的后果 |
|---|---|---|
| 端口 / context-path | 固定 `server.port` + `camel.servlet.mapping.context-path` | 用例里的 `base` 每次变，没法复用 |
| 数据源 | 指向可重置的库（H2 mem / 每轮重建 schema 的容器） | 第二轮数据不同，基线失真 |
| 内嵌 broker | `spring.artemis.mode: embedded` 或 Testcontainers | 依赖外部 MQ，环境不稳 |
| 无 broker 的 MQ 路由 | `autoStartup(false)` | 启动时无限重连，日志刷屏、启动变慢 |
| 文件目录 | 指向 `target/` 下的临时目录，每轮清空 | 上一轮残留文件被当成新输入 |
| 外部 HTTP 依赖 | 指向本地 stub（WireMock），端口与配置对齐 | 依赖第三方可用性，还可能要收费/限流 |
| 鉴权 | 测试 profile 关闭或固定 token | 每个请求都要先换 token，用例写不动 |
| 定时任务 | `period` 拉长到不影响用例（或 profile 里关掉） | 跑用例途中被定时任务改了数据 |
| 就绪探针 | 加 `actuator/health` | 只能靠 sleep 猜服务起没起 |

### B. 测试支撑层（新增，不改原有逻辑）

| 项 | 说明 |
|---|---|
| `application-parity.yml` | 专门给录制用的 profile：内嵌依赖、固定端口、关鉴权、关定时 |
| 数据初始化脚本 | 每轮 `TRUNCATE ... RESTART IDENTITY` 或重建 schema，保证 ID 从同一个值开始 |
| （可选）`POST /__reset` | 仅 test profile 暴露，比重启快；**不要在生产 profile 注册** |
| 就绪脚本 | `until curl -f .../actuator/health; do sleep 1; done`，替代固定 sleep |

### C. 代码层（尽量避免）

只有两种情况值得动代码：

1. **路由根本起不来**（强依赖的中间件在测试环境不存在）。做法是把依赖抽成可替换的实现，
   或用 `@ConditionalOnProperty` 在 parity profile 下换成 no-op / 内存实现。
2. **4xx 响应体为空**，导致只能比状态码、比不出文案差异。若确实需要，在 `onException`
   里补结构化错误体 —— 但这**改变了对外契约**，必须同步登记，且只在 parity profile 生效。

除此之外不要动。特别是不要为了「好测」去改 route 结构（比如把 `direct:` 子路由改成 REST 端点）——
那会让基线覆盖到一个生产上不存在的路径。

---

## 3. 绝对不要改的东西

这些**正是要比对的对象**，改了就等于把尺子一起改了：

- ID 生成规则（`ORD-1001` → `1`、自增步长、前缀）
- 错误文案（`order not found: X` → `Order X not found`）
- 状态码（204 → 200、400 → 422）
- 集合顺序（插入序 → 字典序）
- 时间/金额格式（`39.80` → `39.8` 可以归一化，但**不要**在代码里改 `setScale`）
- 字段名、是否输出 null

如果发现某个值「不好比对」，先问：是**表示差异**（归一化解决）还是**行为差异**（必须原样保留，让报告暴露它）。

---

## 4. 起不来的项目：先做最小可运行环境

这是硬前提，绕不过去。顺序：

1. 用 `parity` profile 把外部依赖全部换成本地等价物（H2 / 内嵌 Artemis / WireMock）。
2. 起不来就逐个 `autoStartup(false)`，先把服务拉起来，再逐条打开确认哪些真的需要。
3. 记录「哪些路由在 parity 环境下没启动」，写进 `parity/README.md` 的未覆盖清单 ——
   **这些就是这次迁移的真实盲区**，不是可以含糊过去的地方。

---

## 5. 对照：`samples/camel-omnibus` 已经具备什么

| 条件 | 现状 |
|---|---|
| 固定端口 + context-path | `server.port: 8080`、`camel.servlet.mapping.context-path: /api/*` |
| 可重置数据 | H2 内存库 + 内存仓储，重启即空，ID 从 1000 重新开始 |
| 内嵌 broker | `spring.artemis.mode: embedded`，无外部依赖 |
| 无 broker 的 MQ | Kafka 路由 `autoStartup(false)` |
| 文件目录 | `target/inbox` / `target/outbox`，随 `mvn clean` 清空 |
| 定时任务 | 周期 60s + 延迟 40s，短时间录制不会触发 |
| 外部 HTTP | `omnibus.rates.host: localhost:9090`，仅由 `direct:fetchRates` 使用，REST 用例不经过 |

所以它做到了**零改动录制** —— 这也是它能当样本的原因。
真实项目通常会在「鉴权」「外部依赖」「ID 来自数据库」这三处卡住，按 §2 的 A/B 两类处理即可。
