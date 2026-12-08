# 行为一致性验证：录制 · 回放 · 比对

迁移最大的风险不是「编译不过」，而是**编译通过、测试通过、上线后行为变了**。
状态码从 204 变 200、400 的提示文案改了一个词、ID 从 `ORD-1001` 变 `1`、
列表顺序从插入序变字典序 —— 这些都不会让单元测试变红，但会打断下游。

这份文档定义一套可执行的办法：**改代码之前，先把现有系统的输入输出录下来；
改完之后，用同一份输入再跑一遍，逐字段比对**。工业界叫 Golden Master / Approval Testing，
在遗留系统重写里是最划算的一道保险。

配套工具：`tools/camel_parity.py`（`scan` / `record` / `diff` 三个子命令，只依赖 `requests`）。

---

## 1. 「行为一致」到底指什么

不谈虚的，就四条，按优先级：

| 层级 | 内容 | 判定方式 | 不一致的后果 |
|---|---|---|---|
| **契约层** | 状态码、Content-Type、响应体结构 | 精确比较 | 调用方直接报错 |
| **语义层** | 业务字段值、错误文案、集合顺序 | JSON 语义比较（忽略空白/字段顺序/数字表示） | 前端展示错、对账错 |
| **传输层** | 响应头、字符集、分块方式 | 白名单比较 | 一般是实现细节，个别会被网关依赖 |
| **副作用层** | 落库、发消息、写文件、审计日志 | **黑盒看不到**，需另建断言 | 最隐蔽，往往上线几天后才发现 |

黑盒只能覆盖前两层 + 部分传输层。**别把「黑盒全绿」当成「迁移正确」**，
它只证明「从外部看一样」。副作用必须用另外的手段（见 §6）。

---

## 2. 可观测面：哪些入口能被黑盒驱动

Camel 的入口分三类，能黑盒驱动的只有第一类：

```
外部可驱动   servlet / rest / jms / kafka / file / ftp      → 从进程外发请求，看响应
进程内        direct / seda / vm                            → 只能进程内调用，不算黑盒
不可确定性    timer / quartz / cron                          → 依赖时钟，需推进时间或改造
```

`scan` 子命令会自动盘点并分类：

```bash
python3 tools/camel_parity.py scan --project . --out parity/entrypoints.json
# 入口 62 个：外部 10 / 内部 52
# 可直接黑盒驱动 6 个：file=2, http=1, jms=3
# 不可直接驱动 4 个（需时钟/外部中间件）
```

输出里的 `drivable` 就是**黑盒覆盖率的分母**。这个数要写进报告 ——
「16 条用例覆盖 6 个可驱动入口中的 6 个」是有意义的；
「16 条用例」单独说没有意义。

> `direct:` 路由不是不能验，而是不能**黑盒**验。它们要靠契约测试
> （直接调 Service）或对上游入口的端到端用例间接覆盖。

---

## 3. 五个步骤

### 步骤 1 · 盘点入口（`scan`）

先知道分母。扫出来的 `notDrivable` 逐条记原因，进 `parity/README.md`。

### 步骤 2 · 设计用例集（`cases.json`）

一个 endpoint 至少一条；**错误路径与成功路径同权**。用例是 JSON，字段含义：

| 字段 | 作用 |
|---|---|
| `request.method/path/body/headers` | 请求。`path` 里可写 `${var}` 引用前面捕获的值 |
| `capture` | 从响应提取变量，供后续用例使用（`$.id`、`header:Location`、`$status`） |
| `routeId` | 对应哪条 Camel route，报告里按它聚合，也是和 mapping.json 的连接点 |
| `description` | 这条用例在验证什么。写不清就别加 |

**顺序即语义**。真实调用是有状态的：创建 → 查询 → 改 → 删 → 再查。
用例按这个顺序排，用 `capture` 串起来；不要每条都重新造数据，
否则「状态没持久化」「删了还能查到」这类 bug 一条都测不出来。

反面例子（常见但无效）：

```json
{ "id": "create", "request": { "method": "POST", "path": "/orders", "body": {...} } },
{ "id": "get",    "request": { "method": "GET",  "path": "/orders/ORD-1001" } }
```

第二条硬编码了 `ORD-1001`。迁移后若 ID 生成规则变了（比如从数据库自增），
两条会同时失败，你分不清是「ID 规则变了」还是「查询坏了」。
正确做法是 `capture` + `${orderId}`，让 ID 规则的变化只影响第一条。

### 步骤 3 · 录基线（`record`，在**未改动**的代码上）

```bash
python3 tools/camel_parity.py record --cases parity/cases.json \
  --base http://localhost:8080 --label "camel-baseline" \
  --out parity/baseline/camel.trace.json
```

三条纪律：

1. **干净状态启动**。内存库、自增序列、缓存都要是初始值。
   同一个服务连跑两轮，第二轮 ID 就从 1002 开始了 —— 基线立刻失真。
2. **基线随代码提交**。`parity/baseline/*.trace.json` 进 git，不是临时文件。
   半年后有人问「当初这个 400 返回什么」，答案在仓库里。
3. **先验证用例本身稳定**：`record` 两次 → `diff` 自己 → 必须 0 差异。
   有差异说明用例依赖了时间/随机数/并发顺序，先把用例修稳，再谈迁移。

### 步骤 4 · 改代码，然后回放（`record`，候选侧）

**同一份 `cases.json`，同一顺序，同样从干净状态启动**。
任何一处不同，比出来的差异都不可信。

### 步骤 5 · 比对（`diff`）

```bash
python3 tools/camel_parity.py diff \
  --baseline parity/baseline/camel.trace.json \
  --candidate parity/candidate/mvc.trace.json \
  --out docs/parity-report.html --fail-on-diff
```

输出三样：控制台摘要、`parity-report.html`（可展开看两侧全文与行级 diff）、
`parity-report.json`（给 CI 或二次分析用）。

---

## 4. 三档判定：只有三种差异，处理方式完全不同

比对结果不能只有「通过/失败」两档，否则要么大量误报、要么为了变绿而放宽规则。
工具按性质分三档：

### A. 表示差异 → 用**归一化规则**吸收

同一语义的不同写法：`39.80` vs `39.8`、`[ ]` vs `[]`、字段顺序、时间格式、UUID。
处理：写进 `cases.json` 的 `normalize`，**规则要窄**。

```json
"normalize": { "body": [["ORD-\\d+", "ORD-{seq}"]] }
```

窄的意思是：只替换确知无意义的部分。`ORD-\d+ → ORD-{seq}` 是合理的；
`\d+ → {n}` 就把「金额算错了」也一起吃掉了。

### B. 已知偏差 → **按字段名逐条登记原因**，不是放宽规则

真实迁移里必然有一些差异是你**决定接受**的。典型就是下面这个（本仓库实测到的）：

```json
"known": [
  { "case": "*", "field": "header:ordertotal",
    "reason": "Camel 把 exchange header 写进 HTTP 响应；MVC 不泄露内部 header。"
              "已确认网关与前端只读响应体，无人依赖该头。命中 3 条用例。" }
]
```

三条硬规矩：

1. **只能登记在 `parity/cases.json`**。脚本只读 baseline 侧的 `known`；
   候选侧（MVC）trace 里的 `known` 会被忽略并告警——被审查方不能自己定义
   什么算「可接受差异」。
2. **必须按字段名登记**，不要写 `header:*` 这种通配。
   脚本**不会**自动把「基线有、候选没有」的 header 判成「Camel 泄露内部 header」：
   `customerTier` 是内部泄露，`x-trace-id` / `x-rate-limit-remaining` 是对外契约，
   脚本区分不了，所以一律要你逐个表态。
3. **写清「为什么可以接受」和「谁可能受影响」**。「应该没影响」不是理由。
   报告里这类差异单列一档 `KNOWN`，不计入失败，但会显示影响面（14/16 条用例）
   —— 让 review 的人自己判断这个面是否可接受。

`case` 支持 `fnmatch` 通配（`*` 表示所有用例），`field` 也支持，
但**通配要慎用**：它会让「某一条用例上的真实差异」被整类掩盖。

### C. 行为差异 → 必须改代码

状态码不同、业务字段值不同、错误文案不同、该有的字段没了。
**不允许**通过加归一化规则或加 known 条目来消除。
这类差异出现在报告里就是 `DIFF`，`--fail-on-diff` 直接让 CI 红。

> 判断标准很简单：**把差异说给一个不懂代码的业务方听，他会不会说「这不行」**。
> 会，就是 C 类。

---

## 5. Camel → MVC 的高频差异（实测清单）

这些是这套工具在真实样本上跑出来的，按出现频率排序：

| # | 现象 | 原因 | 归类 |
|---|---|---|---|
| 1 | 响应头多出 `invalid` / `orderTotal` / `customerTier` / `id` | Camel 把 Exchange header 全量写成 HTTP header | B（契约收敛） |
| 2 | 错误响应体是 `"{\"error\":\"...\"}"`（带引号的字符串） | `bindingMode=json` 下 String body 被二次序列化 | B（修正）或 A（若必须兼容） |
| 3 | `204` 仍带 `Content-Type: application/json` | Camel 不清理空响应的头 | B |
| 4 | BigDecimal `39.80` vs `39.8` | 序列化时 scale 处理不同 | A |
| 5 | `[ ]` vs `[]` | prettyPrint 开关不同 | A |
| 6 | 404 文案 `order not found: X` vs `Order X not found` | 迁移时顺手「优化」了文案 | **C** |
| 7 | ID 从 `ORD-1001` 变 `1` | 换了 ID 生成策略（数据库自增） | **C**（下游可能按前缀路由） |
| 8 | 列表顺序变了 | Camel 用 HashMap，MVC 用了排序 | **C**（若调用方依赖顺序） |

前 5 条可以用归一化或 known 处理，**后 3 条必须改代码**。
这份清单建议直接抄进项目的 `parity/README.md`，逐条标注本项目的情况。

---

## 6. 黑盒覆盖不到的地方，怎么补

| 场景 | 黑盒能看到吗 | 替代手段 |
|---|---|---|
| `direct:` 子路由 | 否 | 对 Service 写契约测试；或只通过上游入口端到端覆盖 |
| 消息发送（`to("jms:...")`） | 间接（看消费端） | 消费端断言 + 消息头断言；Testcontainers |
| 数据库写入 | 否 | 查询接口回读（本仓库用 GET 回读验证 PUT 生效） |
| 事务回滚 | 否 | 故意制造失败，再回读确认未写入 |
| 定时任务 | 否（除非等） | 抽出 Service 直接调用；或把周期改成 1s 跑一次 |
| 审计日志 / 指标 | 否 | 日志断言、Micrometer 断言 |

原则：**每一条「黑盒看不到」都要有一个明确的替代断言**，并写进 `parity/README.md`。
写不出替代手段的，就是这次迁移的真实风险，要在报告里点名，不能藏。

---

## 7. 接进 CI：两段式

```yaml
# 1) 转换前（在 baseline 分支上跑一次，产物入库）
- run: mvn -q -DskipTests package && java -jar target/app.jar &
- run: python3 tools/camel_parity.py record --cases parity/cases.json \
         --base http://localhost:8080 --label camel --out parity/baseline/camel.trace.json

# 2) 每次 PR（候选侧回放 + 比对，未解释差异即失败）
- run: mvn -q -DskipTests package && java -jar target/app-mvc.jar &
- run: python3 tools/camel_parity.py record --cases parity/cases.json \
         --base http://localhost:8081 --label mvc --out parity/candidate/mvc.trace.json
- run: python3 tools/camel_parity.py diff \
         --baseline parity/baseline/camel.trace.json \
         --candidate parity/candidate/mvc.trace.json \
         --out docs/parity-report.html --fail-on-diff
- uses: actions/upload-artifact@v4
  with: { name: parity-report, path: docs/parity-report.html }
```

注意：`diff` 的退出码只看「未解释差异 + 单侧缺失」，`KNOWN` 不导致失败。

但下面这几种情况**在比对之前就会被拦下**（退出码 2），因为它们比对出来的结论没有意义：

| 情况 | 为什么不能比 |
|---|---|
| 两侧 `casesSha256` 不一致 | 不是同一份用例，比的不是同一批请求 |
| 任一侧 `meta.failures > 0` | 录制时有网络失败或 `capture` 取不到值 |
| 任一用例 `bodyKind: error` | 两侧都没拿到响应，「同样失败」会被判成一致 |
| 候选侧自带 `known` | 只忽略并告警，不参与判定 |

`record` 的退出码 3 表示录制本身不干净（网络失败 / `capture` 取不到值 /
`${var}` 未解析）。**这种 trace 不要提交进 `parity/baseline/`**，也不要用 `|| true` 绕过。
这样 CI 才是可持续的 —— 否则团队第一周就会把整个 job 设成 `continue-on-error`。

---

## 8. 常见误区

1. **「我有单元测试，不需要录基线」**。单测断言的是你以为的行为，基线记录的是实际行为。
   两者不一致的地方，往往就是 bug 藏身之处。
2. **两侧环境不同**（数据库数据不同、时区不同、Camel 版本不同）。
   环境差异会被误判成行为差异，比到最后全是噪音。
3. **为了让报告变绿而放宽 `normalize`**。这是最危险的操作：它把「发现差异的能力」本身关掉了。
   规则一旦放宽，就再也不知道是真一致还是被吃掉了。
4. **只测 happy path**。迁移事故 80% 在错误分支：404 的文案、400 的字段、409 的重试语义。
5. **不录基线就开始改**。改完再想「原来的行为是什么」，只能去翻 git 历史猜 —— 那时已经晚了。
