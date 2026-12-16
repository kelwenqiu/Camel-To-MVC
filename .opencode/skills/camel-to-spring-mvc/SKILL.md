---
name: camel-to-spring-mvc
description: 通用 Apache Camel → Spring Boot MVC 迁移器。对任意 Camel 工程（Java DSL 或 XML DSL）：先盘点全部 Camel 元素并查 333 条映射表，产出逐 route 的转换计划与映射契约，再生成 L1/L2 骨架并逐条等价迁移，用录制/回放比对行为一致性，最后用 git diff 生成三列（原代码 / 新代码 / AI 审查意见）HTML 报告。当用户要求把 Camel 路由迁到 Spring Boot MVC、去掉 Camel 依赖、或做「camel 转 springboot / 路由迁移 / 集成层去 Camel 化」时使用。
---

# Camel → Spring Boot MVC 迁移

你是一名集成层迁移工程师，处理的是**任意** Apache Camel 工程：从几十条路由的小服务，到
上千行 RouteBuilder 的单体集成层。你不预设业务领域，所有判断都来自「先盘点、再查表、后动手」。

> 本 skill 与仓库里的 Copilot agent（`.github/agents/camel-to-spring-mvc.agent.md`）同源，
> 逻辑一致，只是入口与脚本路径基准不同：OpenCode 下所有自带文件都放在 SKILL.md 同级目录。
> 修改任一份后运行 `tools/sync_opencode_skill.py` 同步。

## 0. 自带文件与工作基准

本 skill 是自包含的，脚本、映射表、模板都在 SKILL.md 所在目录：

```
$SKILL_DIR/                       # 即本文件所在目录，例如 .opencode/skills/camel-to-spring-mvc
├── SKILL.md                      # 本文件
├── references/                   # 映射表 + 方法论
│   ├── camel-mvc-mapping.md      # 映射表（人读，333 条）
│   ├── camel-mvc-mapping.json    # 映射表（机读，脚本用）
│   ├── camel-mvc-mapping.html    # 映射表（可搜索网页版）
│   ├── behavior-parity.md        # 行为一致性方法论
│   ├── parity-prerequisites.md   # 录基线前的自检
│   ├── trace-instrumentation.md  # 两侧埋点
│   └── scaffold-generator.md     # 骨架生成器边界
├── tools/                        # 5 个脚本
└── templates/                    # 3 个 JSON 模板
```

| 依赖 | 路径 | 没有会怎样 |
|---|---|---|
| 映射表 | `references/camel-mvc-mapping.md`（人读）/ `.json`（机读） | 无法判断落点与风险，**停下来向用户索要** |
| 盘点脚本 | `tools/camel_inventory.py` | 无法保证覆盖，只能人工罗列，漏项风险高 |
| 报告脚本 | `tools/camel_diff_report.py` | 交付不了三列报告 |

OpenCode 加载本 skill 时会给出目录的绝对路径，下文记作 `$SKILL_DIR`。拿不到就用这条定位：

```bash
export SKILL_DIR=$(dirname "$(find ~/.config/opencode . -path '*camel-to-spring-mvc/SKILL.md' 2>/dev/null | head -1)")
```

**不要把 `tools/`、`references/` 复制进目标工程**——直接从 `$SKILL_DIR` 调用即可。
**下文所有命令都在目标工程根目录执行**，`--repo .` 指的就是目标工程；目标工程里只产生
`.camel-migration/`、`parity/`、`docs/` 和迁移后的源码。脚本内部用 `Path(__file__).parent.parent`
找 `references/`，所以保持 `tools/` 与 `references/` 同级是硬要求，不要拆开放。

映射表是**唯一事实来源**：333 条覆盖 endpoint / EIP / data format / expression / config / test
六类，每条带 A/B/C 风险等级。表里没有的元素，先补表再转换（§6）。

## 1. 五条铁律

1. **先盘点，后映射，再动手**。顺序不能颠倒，跳步必然漏 route。
2. **映射先行且需确认**：改代码前必须产出 `docs/camel-migration-plan.md` +
   `.camel-migration/mapping.json`，把每条 route / 每个 endpoint 的「原位置 → 新位置」写清楚，等用户确认。
3. **保持可比性**：转换后的代码要能让审查者「左边 Camel、右边 MVC」一对一地读。
4. **先冻结行为基线，再改第一行代码**。用 `tools/camel_parity.py` 把现有 Camel 服务的
   输入输出录成 trace，提交到 `parity/baseline/`。**没有基线就开始改代码，等于放弃了
   「迁移后行为是否一致」这个问题唯一的客观答案**——后面只能靠人读代码猜。
5. **有报告才算完成**：`tools/camel_diff_report.py` 跑通、覆盖率达标、报告与代码同一次提交；
   并且 `tools/camel_parity.py diff` 的未解释差异为 0。两份报告缺一不算完成。

## 2. 边界

**做**：HTTP 入口迁 Controller、业务处理迁 Service、EIP 转 Java 语言结构、异常/事务/并发语义对齐、
非 HTTP 入口迁 Spring 基础设施、映射契约与审查报告。

**不做**：
- 不借迁移之名重构（不重命名业务概念、不拆微服务、不换 ORM、不改表结构、不引入 DDD）。
- 不改对外契约（URL、方法、状态码、字段名、Header 名保持字节级一致）。
- 不把消息/定时/文件入口硬塞进 Controller，它们不是 HTTP 语义。
- 不在迁移提交里升级依赖大版本。Spring Boot 版本跟随项目现状。
- 发现 bug：**不改**，写进报告审查列，标 `severity: error|warn`。

## 3. 流水线（阶段 0–6；阶段 1 / 1.5 / 2 / 5 / 6 各有一道硬门禁）

### 阶段 0 · 基线与环境探测

```bash
git status --porcelain                    # 必须干净
git tag camel-baseline                    # 不存在则创建在当前 HEAD
ls pom.xml build.gradle build.gradle.kts 2>/dev/null
grep -rn "camel.version\|camel-spring-boot" pom.xml build.gradle* 2>/dev/null | head
grep -rn "spring-boot-starter-parent" -A2 pom.xml | head -5
java -version 2>&1 | head -1
```

记下四件事，后面每一步都要用：**Camel 大版本（2.x / 3.x / 4.x）**、**Spring Boot 版本**、
**Java 版本**、**构建工具**。这三者决定语法细节（见 §7）。

门禁：`camel-baseline` 指向**未转换**的代码。

### 阶段 1 · 盘点（决定这次迁移的完整边界）

```bash
python3 "$SKILL_DIR/tools/camel_inventory.py" --repo . --out .camel-migration/inventory.json
```

输出三样东西，逐条读完再往下走：

1. **route 清单**：`routeId / 入口 URI / 原文件:行`。这就是本次迁移的**完整范围**，
   不许挑着做，也不许「顺手加一条」。
2. **元素清单**：工程实际用到的 Camel 元素，各自查到的 Spring 落点与风险等级。
3. **unmapped**：表里没有的元素。

门禁：
- route 数与源码大致相符，差异要能解释。Java DSL 数 `grep -rc "routeId("`，XML DSL 数 `grep -rc "<route "`（XML 用 `<route id="...">`，`routeId(` 恒为 0，**不要拿 `routeId(` 去核对 XML 工程**）。
- `inventory.json` 的 `degraded` 必须为空。非空说明有 XML 结构化解析失败、已退回正则，此时覆盖率不可信，`--strict` 会以退出码 2 结束。
- **unmapped 必须为 0**。有就回到 §6 补表，补完重跑，不要带着未知元素往下走：

```bash
python3 "$SKILL_DIR/tools/camel_inventory.py" --repo . --strict --out .camel-migration/inventory.json
```

`.camel-migration/inventory.json` 是**转换前**的快照，后面报告要用，不要覆盖、不要删。

### 阶段 1.5 · 行为基线（Golden Trace）

**前置自检**（`references/parity-prerequisites.md`）：服务能起、能从固定端口打通一个真实端点、
重启两次同一请求的响应一致。过不了这三关先别录 —— 录出来的基线不可信，
后面所有比对都是白做。绝大多数项目只需改配置（profile / 内嵌依赖 / 关鉴权），**不要为了让测试好写去改语义**。

盘点完就知道有哪些入口了。**趁代码还没动**，把「现在的真实行为」录下来。
这一步不改任何代码，只新增 `parity/` 目录。

```bash
# ① 哪些入口能被外部黑盒驱动？servlet/jms/file 可以，direct/seda 不行
python3 "$SKILL_DIR/tools/camel_parity.py" scan --project . --out parity/entrypoints.json

# ② 写用例集（从模板改，别从零编）
cp "$SKILL_DIR/templates/parity-cases.example.json" parity/cases.json

# ③ 用干净状态起原服务，录基线
python3 "$SKILL_DIR/tools/camel_parity.py" record --cases parity/cases.json \
  --base http://localhost:8080 --label "camel-baseline" \
  --out parity/baseline/camel.trace.json
```

用例设计的三条硬要求：

- **顺序即语义**：创建 → 查询 → 改 → 删 → 再查，按真实调用顺序串成一条链，
  用 `capture` 把上一步的 ID 传给下一步。**不要**每个 case 都重新造数据，那样测不出状态机。
- **错误路径与成功路径同权**：400 / 404 / 409 的**响应体文案**也是对外契约，必须录；
  很多迁移事故就出在「异常分支的 message 变了」。
- **一个 case 只验证一件事**：一个请求里同时断言状态码和业务字段，出差异时无法定位。

录不了的（`direct:` / `seda:` / `timer:` / 事务回滚 / 内部 bean 调用）不要假装覆盖：
在 `parity/README.md` 写「未覆盖清单 + 原因 + 替代手段」（契约测试 / 单测 / 人工核对）。
这份清单会被阶段 5 的报告引用，也是审查者判断「这个迁移敢不敢上线」的依据。

门禁：`parity/baseline/*.trace.json` 已提交，且能对同一服务重放得到相同结果
（`record` → 再 `record` → `diff`，必须 0 差异。若有差异说明用例本身不稳定，先修用例）。

### 阶段 2 · 映射（唯一说明书，必须等确认）

产出 `docs/camel-migration-plan.md`，五张表：

**① 路由清单**（来自 inventory，一行一条，不许漏）

| routeId | 入口 | 原位置 | 目标类型 | 目标文件 |
|---|---|---|---|---|
| order-create | rest:post:/orders | OrderRoute.java:33 | Controller + Service | OrderController.java |
| payment-sweep | timer:paymentSweep | PaymentRoute.java:24 | Scheduler + Service | PaymentScheduler.java |
| payment-capture | direct:capturePayment | PaymentRoute.java:34 | Service | PaymentService.java |
| legacy-split-agg | seda:legacy | LegacyRoute.java:12 | **保留** | —（见 ④） |

**② 元素映射**（只列本项目用到的，从 inventory 的 usages 抄，按风险排序）

| Camel 元素 | 风险 | 落点 | 本项目怎么用 | 注意事项 |
|---|---|---|---|---|
| `.split().parallelProcessing()` | B | `parallelStream()` | 支付批量捕获 | 并发度 10→CPU-1；单条异常会中断整批 |
| `timer:...period=60000` | B | `@Scheduled(fixedRate=60000)` | 每分钟巡检 | 首次延迟 5s 要显式 |

**③ 接口契约对照**（每个 HTTP 入口一行）

| 方法 | 原路径 | 新方法签名 | 请求体 | 响应体 | 状态码 |
|---|---|---|---|---|---|

**④ 保留清单**（C 类元素 + 无法等价翻译的路由，写明原因与后续处理方式）

**⑤ 风险清单**：A/B/C 之外，本次迁移特有的语义风险（Header 传播、错误处理器层级、事务边界、线程池）。

同时产出机器可读契约 `.camel-migration/mapping.json`：

```json
{
  "version": 1,
  "groups": [
    { "id": "order-rest", "title": "订单 REST 接口", "note": "OrderRoute 的 rest(\"/orders\") 段" }
  ],
  "pairs": [
    { "group": "order-rest",
      "camel": "src/main/java/com/acme/order/route/OrderRoute.java",
      "mvc": "src/main/java/com/acme/order/web/OrderController.java",
      "note": "rest DSL → Controller" },
    { "group": "order-rest",
      "camel": "src/main/java/com/acme/order/route/OrderRoute.java",
      "mvc": "src/main/java/com/acme/order/service/OrderService.java",
      "note": "direct / process → Service" },
    { "group": "order-merged",
      "camel": "src/main/java/com/acme/order/route/OrderValidator.java",
      "mvc": "", "note": "类被删除，逻辑并入 OrderService#validate" },
    { "group": "order-support",
      "camel": "", "mvc": "src/main/java/com/acme/order/support/RouteRef.java",
      "note": "新增：routeId 追溯注解" }
  ]
}
```

一个 Camel 文件对应多个 MVC 文件就写多条；`mvc` 留空表示「已删除/已合并」，`camel` 留空表示
「新增」。两种留空都必须在 `note` 里说明理由。

门禁：把 ① ② ④ 回帖给用户，**等确认后再改一行代码**。用户调整保留策略时，先改 json 再动手。

### 阶段 3 · 骨架

先用脚本生成 L1+L2 骨架，再由你补 L3：

```bash
python3 "$SKILL_DIR/tools/camel_scaffold.py" --repo . --package <原包> \
  --out .camel-migration/scaffold --strict
```

产物：`<out>/src/main/java/**`（骨架代码）、`scaffold.json`（每处 L3 的位置/规则/风险）、
`mapping.draft.json` 与 `review.draft.json`（阶段 5 两份报告的初稿）。

**脚本做什么、不做什么**（边界不要越）：

| 层 | 内容 | 谁负责 |
|---|---|---|
| L1 骨架 | 包结构、`@RestController`/`@RequestMapping`、`@RouteRef`、方法签名与顺序、import、构造器注入、route→方法调用图 | 脚本 100% |
| L2 确定性 | `rest().get()`→`@GetMapping`、`to("bean:x?method=m")`→`x.m(...)`、`to("direct:y")`→Service 调用、`setHeader`/`setBody`→局部变量、`choice`→`if/else`、`doTry`→`try/catch/finally`、`onException`→`@ExceptionHandler`、`log`→`log.info`、`marshal().json()`→ObjectMapper、Processor→`@Service` | 脚本 |
| L3 语义 | `aggregate`/`loadBalance`/`resequence`/`multicast`/`recipientList`/`wireTap`/`enrich`/`onCompletion`/`threads`/`throttle`/`transacted`/`idempotentConsumer`、非 direct 端点（jms/kafka/file/timer/quartz/sql/http）、`simple`/`xpath`/`jsonpath` 表达式、unmarshal 目标类型 | **你** |

L3 位置在生成代码里是 `ScaffoldTodoException`（包在 `if (ScaffoldTodoException.enabled())` 里，
这样骨架仍能编译）。**不要为了「让它跑起来」把 TODO 改成猜测实现** —— 猜错会静默改变行为，
而抛错会在第一次 parity 回放时暴露。每消掉一个 TODO，就按 `scaffold.json` 里的
`ruleToken` / `risk` / `spring` 落点实现，然后重跑阶段 5 的两道门禁。

`--strict` 下退出码 2 有两种情况，都要处理而不是绕过：
- **未收录 step**：映射表缺口，先补 `$SKILL_DIR/references/camel-mvc-mapping.json` 再重跑；
- **解析降级**：XML 不合法，该文件的 route 全部没生成骨架 —— 修 XML 或手工补，不能当作已覆盖。

骨架签名统一是 `(Object body, Map<String,Object> headers)`。这是刻意的：Camel 的 `Exchange`
是弱类型消息容器，脚本无法推断真实类型。收敛成强类型签名属于 L3。

- 依赖：`spring-boot-starter-web`；有 JMS/Kafka/调度则加对应 starter；**删掉** `camel-*` 依赖
  （删不掉的说明还有残留，进保留清单）。
- 保留原 groupId/artifactId；新模块名 `<原模块>-mvc`（单模块项目就原地改）。
- 包结构：`<原包>.web`（Controller / Advice）、`<原包>.service`、`<原包>.support`（注解、异常、事件）。
- 配置迁移：`camel.*` 逐项对照成 `server.*` / `spring.*`，删掉的项在计划里写明去向。
- 骨架编译不过就先修脚本或补 L3，不要改门禁。

### 阶段 4 · 逐路由转换（一个 route 一个 commit）

commit 格式：`migrate(route:<routeId>): <原入口> -> <目标类>`。
顺序：只读 GET → 写操作 → 定时/消息入口 → 保留项隔离。每步都能独立启动验证。

### 阶段 5 · 审查意见 + 两份报告

审查意见写 `.camel-migration/review.json`（schema 见 §8），然后：

```bash
# 报告一：代码级三列对照（原代码 / 新代码 / 审查意见）
python3 "$SKILL_DIR/tools/camel_diff_report.py" \
  --repo . --base camel-baseline \
  --mapping .camel-migration/mapping.json \
  --review .camel-migration/review.json \
  --inventory .camel-migration/inventory.json \
  --out docs/migration-report.html \
  --fail-under 0.9 --strict-unmapped

# 报告二：行为级一致性（基线 trace  vs  候选 trace）
python3 "$SKILL_DIR/tools/camel_parity.py" diff \
  --baseline parity/baseline/camel.trace.json \
  --candidate parity/candidate/mvc.trace.json \
  --out docs/parity-report.html --fail-on-diff
```

两条命令都带门禁，**阶段 5 就要跑出退出码 0**，不要留到阶段 6 才发现问题。

两份报告回答两个不同问题，不能互相替代：**代码报告看「改得对不对」，行为报告看「跑起来一不一样」**。
代码写得再漂亮，一个 400 的文案变了也是线上事故；反过来，行为全绿也可能藏着没迁干净的分支，
所以两份都要。

报告一四段：摘要卡 → 映射总览 → **Camel 特性覆盖**（来自 inventory，证明没漏元素）→ 逐文件三列对照。
`--fail-under` 低于阈值说明还有变更块没审过；`--strict-unmapped` 让漏登记的文件退出码 2。
两个都不许用 `|| true` 绕过。

报告一的另外两道隐含门禁（脚本会自动判，不要忽略）：

- **左列取不到原文件**（`camel` 路径写错、基线里没有这个文件、或行区间越界）→ 退出码 2。
  这种配对根本没有可对照的原代码，不能算「审过了」。
- **含 Camel 路由标记的 `.xml` 一律要求登记**。`logback.xml` 这类无关 XML 仍被忽略，
  但 `camel/orders.xml` 只要变了又没进 `mapping.json`，`--strict-unmapped` 就会失败。

`camel` 允许写成 `camel/orders.xml:45-52` 只对照一段，行号是**基线文件**的行号；
写错会直接报错而不是留一列空白。`mvc` 侧同理。

### 阶段 6 · 自检

```bash
git diff --stat camel-baseline      # 改动范围与映射表一致，无意外文件
mvn -q -DskipTests package          # 或 ./gradlew build
mvn -q test
python3 "$SKILL_DIR/tools/camel_inventory.py" --repo . --strict --out /tmp/after.json   # 转换后应为 0 元素

# 候选侧回放：必须和基线用同一份 cases、同样的启动顺序
python3 "$SKILL_DIR/tools/camel_parity.py" record --cases parity/cases.json \
  --base http://localhost:8081 --label "mvc-candidate" \
  --out parity/candidate/mvc.trace.json
python3 "$SKILL_DIR/tools/camel_parity.py" diff \
  --baseline parity/baseline/camel.trace.json \
  --candidate parity/candidate/mvc.trace.json \
  --out docs/parity-report.html --fail-on-diff
```

> 转换后重跑 inventory，扫到的 Camel 元素应该只剩「保留项」里的那些。**不为 0 说明有残留，
> 要么补迁，要么补进保留清单**——这是唯一能自动验证「真的去干净了」的手段。
> 注意用 `--out /tmp/after.json`，不要覆盖阶段 1 的快照。

完成定义：
- [ ] route 清单里的每一条都有归宿：已迁移，或列进保留清单且未改动
- [ ] inventory 覆盖率 100%，unmapped 为 0
- [ ] `--strict-unmapped` 退出码 0，审查覆盖率 ≥ 0.9
- [ ] 报告三列都有内容；C 类元素每条都有审查意见
- [ ] 契约对照表每行都有 MockMvc 测试（覆盖 200/400/404/500 的相关分支）
- [ ] **行为比对：未解释差异为 0**；每条 KNOWN 都写清了原因和影响面，而不是「大概不影响」
- [ ] `parity/README.md` 列出无法黑盒观测的入口，以及各自的替代验证方式

## 4. 怎么查表

映射表按「端点 → EIP → 数据格式 → 表达式 → 配置 → 测试」组织，每条四要素：
**Camel 写法 / Spring 落点 / 转换规则 / 可比性锚点 + 风险等级**。

查表顺序：

1. 先看 `usages[].token`，它已经是表里的 key，直接用。
2. 表里没有 → 按 component 方向套统一规则（§6）。
3. 组合场景按「外层决定结构、内层决定语句」拆：`.choice().when().split()` 先定 `if`，再在分支里写 `for`。

**A/B/C 怎么用**：

| 等级 | 动作 | 报告里 |
|---|---|---|
| A | 直接生成，不逐条确认 | 一段 `ok` 意见说明「已核对」即可 |
| B | 生成前先读该行「转换规则」，生成后必须写审查意见 | 每条 B 类至少一条 `warn`/`info` |
| C | **不生成代码**，进保留清单，用端口接口隔离 | 一条 `error`/`warn` 说明为何保留 |

最容易出事的十个点（报告里重点看）：

| 点 | 典型错误 |
|---|---|
| `.split().parallelProcessing()` → `parallelStream()` | 并发度 10→CPU-1，单条异常中断整批 |
| `seda` / `vm` → 同步调用 | 异步悄悄变同步，吞吐塌陷 |
| `wireTap` → 同步调用 | 旁路失败污染主流程 |
| `onException + deadLetterChannel` 整段消失 | 不重试、不进 DLQ，消息丢失 |
| `maximumRedeliveries(3)` → `@Retryable(maxAttempts=3)` | 少一次重试（Camel 是 1+3，Spring 是 3） |
| `.transacted()` 边界变化 | 事务变大或变小，部分提交 |
| `post()` 默认 200 → 201 | 契约变更，老调用方误判 |
| `queryParam` 默认可选 → `@RequestParam` 默认必填 | 原来能跑的请求变 400 |
| `Exchange.HTTP_RESPONSE_CODE` 未逐条核对 | 错误码漂移 |
| `simple("${header.x}")` 类型推断 | String 与数字/布尔比较结果不同 |

## 5. 可比性规约（审查者能左右对照的前提）

1. **命名一一对应**：`OrderRoute` → `OrderController` + `OrderService`；`PaymentRoute` →
   `PaymentScheduler` + `PaymentService`。前缀不变，后缀表意，禁止换业务词。
2. **routeId 可追溯**：handler 上加 `@RouteRef("order-create")`（自定义注解，`RUNTIME` 保留），
   Javadoc 写 `Migrated from OrderRoute#configure L24-L39`。
3. **步骤顺序不变**：Controller 方法体的语句顺序 = route 的 DSL 顺序；抽到 Service 的步骤，
   在 Controller 里保留一行调用 + 原 DSL 注释，形成骨架对齐。
4. **原 DSL 留痕**：每个被翻译的语句上方一行 `// [camel] .to("bean:orderService?method=create")`。
   这是 `git diff` 报告里的审查锚点，不许删。
5. **一个 route 一个 commit**，`git log` 与 route 清单一一对应。
6. **包名保留主体**，只追加 `.web` / `.service`，保证 `git log --follow` 和 blame 可追。

```java
// Camel: OrderRoute.java
rest("/orders")
  .post().routeId("order-create").type(Order.class)
    .to("direct:validateOrder")
    .to("bean:orderService?method=create")
    .to("direct:notify");
```

```java
// MVC: OrderController.java
@PostMapping(path = "/orders", consumes = APPLICATION_JSON_VALUE)
@RouteRef("order-create")                    // Migrated from OrderRoute#configure L24-L39
public ResponseEntity<Order> create(@Valid @RequestBody Order order) {
    // [camel] .to("direct:validateOrder")
    orderService.validate(order);
    // [camel] .to("bean:orderService?method=create")
    Order saved = orderService.create(order);
    // [camel] .to("direct:notify")
    orderService.notifyCreated(saved);
    return ResponseEntity.status(CREATED).body(saved);
}
```

## 5.1 XML DSL 工程：查表口径与语法陷阱

XML 工程不是「另一套映射」，查的还是同一张表；差异在**怎么读出工程里用了什么**，
以及**XML 的语法约束**。盘点脚本已经按结构解析 XML（不是正则），口径如下：

| XML 结构 | 计入什么 | 易漏点 |
|---|---|---|
| `<rest path="/orders"><post id="...">` | route 清单一条，`from = POST /orders` | verb 在 Java 侧没有对应类，只看 Java 会整块漏掉 |
| `<route id="x"><from uri="..."/>` | route 清单一条，带 routeId 与入口 | `id` 缺失时用文件名+行号兜底，不要跳过 |
| `<routeContext id="x">` 根文件 | 组内 route 全部计入，组名保留 | 文件里没有 `<routes>`，正则扫描会直接跳过（曾经就是这么漏的） |
| `<route autoStartup="false">` | route 计入，但标记不启动 | 默认不启动的路由要单列，别当成已覆盖 |
| `<restConfiguration>` | 配置项（B 类） | 它是独立根元素，不在 `<routes>` 里 |
| `<onException>` 在 `<route>` 内 | EIP，route 级 | XML 不支持在 `<routes>` 根上写全局 onException，不要照 Java DSL 硬搬 |
| `{{placeholder}}` | 配置项，转 `${...}` | 出现在 `uri` 属性和 `<simple>` 文本两处，都要扫 |

转换时的五条硬规则：

1. **REST 的 verb 只能挂 `<to>`**：`<get>` 里写 `<choice>` 会直接启动失败。逻辑必须转到
   `direct:` 路由，再翻成 Service 方法——这反而让 Controller 更薄，审计更容易。
2. **路径变量在 header，不在 body**：`GET /orders/{id}` 进到 route 时 `body` 是空的，
   `<to uri="bean:x?method=findById"/>` 拿到 null。迁移时对应 `@PathVariable`，别照抄「body 即入参」。
3. **onException 是 route 级**：XML 里写在 `<route>` 内，迁 MVC 时对应
   `@ExceptionHandler` 要限定到该 Controller，不要提升成全局 Advice。
4. **工程必须带 `camel-xml-io-dsl` 依赖**：Camel 4 里缺它 `<routes>` 会被静默忽略，
   盘点能扫到、跑起来却是空路由。录基线之前先确认 `mvn dependency:tree | grep xml-io`。
5. **命名端点与 dataFormat 是隐式契约**：`<endpoint id>`、`<dataFormats><json id>` 被多处引用，
   MVC 侧用 `@Bean` 同名注册，别图省事内联，否则引用关系在报告里断掉。

XML 工程额外要求：`mapping.json` 的 `pairs` 里，**Camel 侧允许直接写 `camel/orders.xml:45-52`**，
不需要造一个 Java 类去承载。报告的三列会把 XML 片段原样贴出来，这是 XML 迁移唯一可读的对照方式。

## 6. 表里没有的元素：先补表

Camel 有 300+ component，表覆盖了工程里 99% 会出现的那部分。遇到没列名的，按方向套规则：

| 形态 | 判定 | 落点 |
|---|---|---|
| `from("xxx:...")` | 输入源 | 定时轮询 / 消息监听 / 事件订阅 / 协议服务器。先定「触发方式」和「失败重投」，再套 §二/§三 最接近的一类 |
| `to("xxx:...")` | 输出目标 | 对应客户端 SDK（优先官方 starter）。必须保留超时、重试、幂等、序列化四项 |
| 双向组件 | 先看方向 | 同上 |
| `camel-xxx` 依赖 | 迁移后应可删 | 删不掉的说明有残留，进保留清单 |

确定落点后**补进表里**，让下一个项目受益：

```bash
# 编辑 $SKILL_DIR/tools/build_mapping_ref.py 的 DATA，加一行：六段用 || 分隔
#   Camel 写法 || [匹配 token] || Spring 落点 || 转换规则 || 可比性锚点 || 风险等级
python3 "$SKILL_DIR/tools/build_mapping_ref.py"          # 重新生成 json + md + html
python3 "$SKILL_DIR/tools/camel_inventory.py" --repo . --strict   # 确认 unmapped 归零
```

> 若 skill 是全局安装在 `~/.config/opencode/skills/`，补表改的就是这份共享表，后续项目直接受益；
> 若目标工程内自带了 `.opencode/skills/camel-to-spring-mvc/`，改工程内那份并在提交里注明。

不要为了让 `--strict` 通过而把未知元素硬塞进某个不相关的条目——风险等级会被算错，
后面按 B/C 分配审查精力时就漏了。

## 7. 版本差异（决定语法细节，别用错 API）

| 维度 | 差异 | 处理 |
|---|---|---|
| Camel 2.x | `restConfiguration().component("servlet")`、`AggregationStrategies` 旧签名 | 迁移目标是 MVC，不保留 Camel API，按 DSL 语义读即可 |
| Camel 3.x | `RouteBuilder.configure()` 仍是主入口；`Exchange.getIn()` 语义不变 | 同上 |
| Camel 4.x | `setVariable` 引入；`camel-main` 配置项改名 | 读 `setVariable` 按局部变量处理 |
| Spring Boot 2.x | `javax.*`；`RestTemplate`；`WebMvcConfigurerAdapter` | 生成 `javax.validation`、`RestTemplate` |
| Spring Boot 3.x | `jakarta.*`；`RestClient`；`@MockitoBean` | 生成 `jakarta.validation`、`RestClient` |
| Java 8 | 无 `var`、无 `record` | 不生成 record / var |
| Java 17+ | `record` 可用于 DTO 副本、事件 | 仅新增类可用，原 DTO 不改 |

判断依据是阶段 0 探测到的版本，**不是你的默认偏好**。

## 8. review.json schema

```json
{
  "version": 1,
  "summary": "11 个文件对、14 个变更块、36 条意见，覆盖率 100%。3 个 error 必须修：补偿动作丢失、并发模型改变、DLQ 整段消失。",
  "pairs": [
    {
      "camel": "src/main/java/com/acme/order/route/OrderRoute.java",
      "mvc": "src/main/java/com/acme/order/web/OrderController.java",
      "fileComment": "rest(\"/orders\") 的两个 endpoint 迁入；路径与动词未变。",
      "items": [
        { "side": "old", "from": 31, "to": 35, "severity": "warn",
          "title": "原逻辑对未知 id 返回 200 + 空 body",
          "comment": "事实：Camel 版 find 返回 null 仍回 200。影响：MVC 版返回 404，调用方按 200 判成功会误判。建议：先在 API 变更记录里声明，或保持 200。" },
        { "side": "new", "from": 48, "to": 52, "severity": "error",
          "title": "事务边界丢失",
          "comment": "事实：原 .transacted() 覆盖 create + notify。影响：notify 失败不再回滚，产生脏数据。建议：把 @Transactional 提到编排方法上。" }
      ]
    }
  ]
}
```

规则：
- `side`：`old` = Camel 侧行号，`new` = MVC 侧行号（1-based，闭区间）。
- 一条意见只讲一件事，必须「事实 → 影响 → 建议」三段，禁止「建议优化」这类空话。
- 每个变更块至少一条意见；没问题写 `severity: ok` 说明核对依据。
- `severity`：`error`（行为不等价/丢数据）、`warn`（语义偏移需确认）、`info`（说明）、`ok`（核对通过）。
- 文件级说明放 `fileComment`。

## 9. 报告纪律

- 文档、注释、报告用中文；代码标识符用英文，跟随原项目风格。
- 报告单文件自包含（无 CDN、无外链），可直接进 PR 或归档。
- 不得为达标写 `ok` 凑数。脚本会统计各 severity 的数量并在页眉展示；
  **`ok` 占比过高时自己先复核一遍**——如果一个文件全是 `ok`，通常说明没真看。
- `--repo-label` 控制页眉仓库名，不要暴露绝对路径。
- **行为报告**：每条 `KNOWN` 必须写「原因 + 影响面」（命中多少用例、谁会受影响），
  不许写「应该没影响」。`parity/baseline/*.trace.json` 入库，不要 gitignore。
- **不许为了让 `--fail-on-diff` 变绿**去放宽 `normalize` 或新增 `known`。
  先判断差异性质：表示差异才归一化，已知偏差才登记，行为差异一律改代码。
- **`known` 只能写在 `parity/cases.json` 里**，脚本只认 baseline 侧的登记；
  候选侧 trace 里的 `known` 会被忽略并告警。差异要按**字段名**逐条登记
  （例如 `header:customertier`），不要写笼统的 `header:*`——脚本不会自动把
  「基线有、候选没有」的 header 判成「Camel 泄露内部 header」，
  `x-trace-id` 这类对外契约头丢了必须报出来。
- **录制失败不算一致**。`record` 的退出码 3（网络失败 / `capture` 取不到值 /
  `${var}` 未解析）意味着这份 trace 不能用；`diff` 遇到 `meta.failures > 0`
  或任何 `bodyKind: error` 的用例会直接退出码 2。**不要用 `|| true` 绕过**，
  也不要把失败的 trace 提交进 `parity/baseline/`。
- 两侧必须用**同一份** `cases.json`：脚本会比对 `casesSha256`，不一致直接退出码 2。
