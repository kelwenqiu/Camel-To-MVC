# Camel → Spring Boot MVC 迁移 Agent

一个 GitHub Copilot 自定义 Agent，把**任意** Apache Camel 工程逐路由等价迁移成 Spring Boot MVC 的
Controller / Service，并交付两份可核对的证据：`git diff` 驱动的三列审查报告，
以及迁移前后**逐用例比对**的行为一致性报告。

它不是「让模型重写一遍代码」，而是把迁移变成**可审计的机械动作**：
先用 333 条映射表把工程里每个 Camel 元素查一遍，再定契约，再一对一翻译，
迁完用同一份黑盒用例打两遍服务，逐字段比对，最后出审查意见。

## 四条原则落在哪

| 原则 | 实现方式 | 位置 |
|---|---|---|
| **1. 先列映射关系** | 全量映射表 **333 条**（端点 158 / EIP 93 / 数据格式 22 / 表达式 19 / 配置 33 / 测试 8），每条带落点、转换规则、可比性锚点、A/B/C 风险等级；agent 先跑盘点脚本把项目用到的元素逐个查出落点，再产出 `docs/camel-migration-plan.md` + `mapping.json`，等用户确认 | `references/camel-mvc-mapping.md`、agent §3 阶段 1–2 |
| **2. 尽量保留可比性** | 一个 route ↔ 一个 Controller（+ Service），类名前缀不变，方法体顺序 = DSL 顺序，原语句以 `// [camel]` 原位留痕，routeId 用 `@RouteRef` 追溯 | agent §5 |
| **3. git diff 三列报告** | 左列 `git show <base>:<camel>`、中列工作区文件、右列 AI 审查意见；另有「Camel 特性覆盖」一节列出工程用到的每个元素及风险 | `tools/camel_diff_report.py` |
| **4. 迁完行为一致** | 改代码前把现有服务的输入输出录成 trace（Golden Master），迁完用同一份用例回放，逐字段比对；差异分「表示差异 / 已知偏差 / 行为差异」三档，未解释差异为 0 才算完成 | `tools/camel_parity.py`、`references/behavior-parity.md` |

## 为什么是「通用」的

不是靠提示词说「你要通用」，而是三件可验证的事：

1. **映射表覆盖整个 DSL**：从 `rest()` 到 `kamelet`，从 `.choice()` 到 `.saga()`，从 `json` 到 `pgp`，
   从 `timer` 到 `quickfix`。表里没有的 component 有统一的方向规则（`from` 是输入源，`to` 是输出目标）。
2. **盘点脚本先扫一遍**：`camel_inventory.py` 抽 Java / XML / YAML 里的 component、EIP、data format、
   表达式、routeId，逐个查表。**查不到就退出码 2**，逼你先补表再转换——这是「不漏」的机器保证。
3. **不预设业务**：agent 里没有任何订单、支付、库存的假设；所有判断来自盘点结果和版本探测
   （Camel 2/3/4、Boot 2/3、Java 8/17）。

## 两种入口：Copilot Agent / OpenCode Skill

同一套流程、脚本与映射表，提供两个入口，逻辑完全一致：

| 入口 | 本体文件 | 怎么用 |
|---|---|---|
| GitHub Copilot agent | `.github/agents/camel-to-spring-mvc.agent.md` | 放进目标仓库 `.github/agents/`，脚本从仓库根的 `tools/`、`references/` 调用 |
| OpenCode skill | `.opencode/skills/camel-to-spring-mvc/SKILL.md` | 把整个 `.opencode/skills/camel-to-spring-mvc/` 复制到目标工程的 `.opencode/skills/`，或复制到全局 `~/.config/opencode/skills/`；OpenCode 按 `description` 自动发现，也可用 `@camel-to-spring-mvc` 显式加载 |

OpenCode 的 skill 是自包含目录：`SKILL.md` 同级带 `tools/`、`references/`、`templates/`，
**不需要把脚本复制进目标工程**，命令统一通过 `$SKILL_DIR/tools/...` 调用。
`SKILL.md` 是单独维护的；其余文件是仓库根的副本，改完仓库根后跑一次同步：

```bash
python3 tools/sync_opencode_skill.py          # 同步到 skill 目录
python3 tools/sync_opencode_skill.py --check  # 只校验，漂移退出码 2
```

## 目录

```
.github/agents/camel-to-spring-mvc.agent.md    Agent 本体（阶段 0–6 流水线 + 查表方法 + 可比性规约）
.opencode/skills/camel-to-spring-mvc/          OpenCode skill（SKILL.md + 同步的 tools/references/templates）
references/camel-mvc-mapping.md                映射表（人读，333 条，按 15 个类别分节）
references/camel-mvc-mapping.html              同一份表的可搜索网页版（输入关键词 / 按 A·B·C 过滤）
references/camel-mvc-mapping.json              同一份表的机读版（inventory 用）
references/behavior-parity.md                  行为一致性方法论（录制/回放/三档判定/高频差异）
references/parity-prerequisites.md              前置条件与改造清单（哪些要改、哪些绝不能改）
references/trace-instrumentation.md             采集输入输出：三条路线与两侧埋点代码
references/scaffold-generator.md                骨架生成器的三层边界、L2 映射表、Processor 改写规则
tools/build_mapping_ref.py                     表的单一数据源 + 生成器（改表只改这里的 DATA）
tools/camel_inventory.py                       工程盘点 + 覆盖率门禁
tools/camel_scaffold.py                        Camel DSL → MVC 骨架生成器（L1+L2 自动，L3 留 TODO）
tools/camel_diff_report.py                     三列报告生成器
tools/camel_parity.py                          行为基线：scan / record / diff
tools/sync_opencode_skill.py                   把 tools/references/templates 同步到 OpenCode skill 目录（--check 检测漂移）
templates/mapping.example.json                 映射契约模板
templates/review.example.json                  审查意见模板
templates/parity-cases.example.json            黑盒用例模板（含 capture / normalize / known）
samples/camel-omnibus/                         全量特性示例工程（66 route / 85 元素 / 映射覆盖 100%）
samples/camel-xml-dsl/                         纯 XML DSL 示例（18 route / 24 元素 / 6 个 REST verb + routeContext）
samples/mvc-parity-slice/                      REST 切片的 MVC 对照实现（用于回放比对）
parity/                                        用例集 + 基线 trace + 比对报告（实跑产物）
examples/camel-to-mvc-report.example.html      三列审查报告实跑样例
.opencode/agents/camel-to-spring-mvc.md        多 Agent 流程中的转换角色（上游 Copilot agent 的 OpenCode 适配）
.opencode/skills/camel-to-spring-mvc/          转换 skill（映射表 + 盘点/骨架/报告脚本）
.opencode/skills/camel-mvc-parity/             录制验收 skill（用例生成、stub 脚手架、Tape 录制、前后对比脚本与规范）
.opencode/agents/camel-mvc-*.md                多 Agent 编排：orchestrator / test / stub / qa
tape/                                          Tape Java Agent 源码（tape-runtime / tape-agent / 示例应用 / demo 与录制样例）
```

## 示例工程：`samples/camel-omnibus`

一个**全量覆盖 Camel 功能面**的可运行工程，用来当转换器的输入样本，也用来验证映射表没有缺口。

| 指标 | 数值 |
|---|---|
| route | 66（REST / direct / seda / timer / quartz / file / JMS / Kafka / SQL） |
| Camel 元素 | 85 种：端点 13 · EIP 50 · 数据格式 5 · 表达式 9 · 配置 8 |
| 映射表覆盖率 | **100%**，无未登记元素 |
| 风险分布 | A 44 · B 38 · C 3 |
| 测试 | 8 个，`mvn test` 全绿；Artemis / H2 内嵌，不依赖外部服务 |

它刻意把「转换时最容易出事」的写法都放进来：`split().parallelProcessing()`、`onException` 重投 +
DLQ、`transacted` + `idempotentConsumer`、`wireTap` 旁路、`onCompletion` 共享 Exchange、
`recipientList` 动态目标、`aggregate` 的 size/timeout、`resequence` 的 batch/timeout、XML DSL 混用。

```bash
cd samples/camel-omnibus
mvn test
mvn spring-boot:run
python3 ../../tools/camel_inventory.py --repo . --out .camel-migration/inventory.json --markdown COVERAGE.md --strict
```

覆盖明细见 [`samples/camel-omnibus/COVERAGE.md`](samples/camel-omnibus/COVERAGE.md)，
设计约定与「故意没放进来」的元素见 [`samples/camel-omnibus/README.md`](samples/camel-omnibus/README.md)。

## XML DSL 工程：`samples/camel-xml-dsl`

Camel 工程用 XML DSL 写（`<routes>` / `<rests>` / `<routeContext>`），走的是**同一张映射表**，
差别在于工程里没有 Java 类可对照，route 清单必须从 XML 结构里读出来。

| 指标 | 数值 |
|---|---|
| route | 18（10 个 `<route>` + 6 个 REST verb + 2 个 routeContext 内的 timer） |
| Camel 元素 | 24 种：端点 8 · EIP 10 · 数据格式 1 · 表达式 1 · 配置 4 |
| 映射表覆盖率 | **100%**，无未登记元素 |
| 风险分布 | A 19 · B 5 · C 0 |

盘点脚本按 XML 结构解析（expat，不是正则），能识别 `<rest>` 每个 verb、`<routeContext>` 根文件、
route 级 `onException`、`<endpoint id>`、`<dataFormats>` 与 `{{placeholder}}`。
旧版正则扫描在这份工程上只认出 10 条 route、所有 `from` 都是空的，却仍报「覆盖率 100%」——
这类**假绿**正是结构化解析要解决的问题。

```bash
cd samples/camel-xml-dsl
mvn -DskipTests package && java -jar target/camel-xml-dsl-1.0.0.jar     # :8090
python3 ../../tools/camel_inventory.py --repo . \
  --out .camel-migration/inventory.json --markdown COVERAGE.md --strict
```

XML 特有的语法约束（verb 里只能挂 `<to>`、`{id}` 在 header 不在 body、`onException` 只能写在 route 内、
必须带 `camel-xml-io-dsl` 依赖）见 agent 的 §5.1。

## 安装（5 步）

```bash
# 1. agent
cp .github/agents/camel-to-spring-mvc.agent.md  <repo>/.github/agents/
# 2. 工具与映射表（agent 依赖它们，缺了会拒绝开工）
cp -r tools references                          <repo>/
# 3. 基线（打在未转换的代码上）
cd <repo> && git tag camel-baseline
# 4. 盘点
python3 tools/camel_inventory.py --repo . --out .camel-migration/inventory.json
# 5. 行为基线（先把现有服务起起来，改代码之前做完）
python3 tools/camel_parity.py scan --project . --out parity/entrypoints.json
cp templates/parity-cases.example.json parity/cases.json      # 按项目改用例
python3 tools/camel_parity.py record --cases parity/cases.json \
  --base http://localhost:8080 --label camel --out parity/baseline/camel.trace.json
```

组织级 agent 放 `.github-private/agents/`，个人级放 `~/.copilot/agents/`。
映射/盘点/骨架/报告脚本纯标准库，Python 3.9+；`camel_parity.py` 额外需要 `requests`。

## 触发

- **Copilot CLI**：`copilot --agent camel-to-spring-mvc --prompt "把 src/main/java/.../route 下的路由迁到 Spring MVC"`
- **VS Code / JetBrains**：Copilot Chat 的 agent 下拉里选它。
- **GitHub 云端**：issues / agents 面板选该 agent 后下发任务。

一句典型指令：

```
把 com.acme.order.route 下的 Camel 路由迁移成 Spring Boot MVC。
先盘点、出映射表和迁移计划，等我确认后再改代码。最后生成三列审查报告。
```

## 工作流（阶段 0–6，四道门禁）

```
阶段0   基线     git status 干净 + camel-baseline + 探测 Camel/Boot/Java 版本
阶段1   盘点     camel_inventory.py → route 清单 + 元素清单 + unmapped   ← 门禁：unmapped 为 0
阶段1.5 行为基线 camel_parity.py scan/record → parity/baseline/*.trace.json ← 门禁：重放自比对 0 差异
阶段2   映射     plan.md（路由/元素/契约/保留/风险五张表）+ mapping.json ← 门禁：用户确认后才动代码
阶段3   骨架     camel_scaffold.py → L1+L2 骨架 + scaffold.json（L3 清单）← 门禁：--strict 退出码 0
阶段4   转换     一个 route 一个 commit，先 GET 后写，最后定时/消息入口
阶段5   审查+报告 review.json → 三列报告 + 行为比对报告               ← 门禁：覆盖率 ≥ 0.9 且未解释差异 0
阶段6   自检     重跑 inventory，元素应只剩保留项；mvn test；候选侧回放比对
```

阶段 3 的骨架生成器把 DSL → Controller、Processor → Service 里确定性的部分（L1 骨架 + L2 映射，
实测约占调用点 77%）全部脚本化，剩下需要语义判断的（块级 EIP、事务/并发、`simple` 表达式、
非 direct 端点）显式留成 `ScaffoldTodoException` 并登记进 `scaffold.json`。
**脚本生成 ≠ 行为一致** —— 骨架编译通过只说明结构对，行为一致仍然只能由阶段 5 的 parity 比对证明。

阶段 1 的盘点结果是**转换前快照**，报告要用它证明「没有悄悄漏掉某条路由的某个步骤」。
阶段 6 重跑一次，扫到的 Camel 元素数应该归零（只剩保留清单里的）——这是唯一能自动验证
「真的去干净了」的手段。

## 映射表长什么样

`references/camel-mvc-mapping.md` 开头是截图式的速查卡，后面按 15 类展开，每条四要素：

| Camel | Spring Boot MVC | 转换规则 | 可比性锚点 | 风险 |
|---|---|---|---|---|
| `.split(body()).parallelProcessing()` | `parallelStream()` 或显式 Executor | Camel 默认线程池 10，commonPool 是 CPU-1；单条异常会中断整个批次 | 并发度与异常隔离必须显式，属 error 高发点 | B |
| `.aggregate(...)` | `Collectors.groupingBy` / 有状态 Service | 完成条件（size/timeout/predicate）、并发、超时必须显式 | 聚合超时丢失会导致请求永久挂起 | C |
| `from("file:inbox?move=.done")` | `@Scheduled` 轮询 + `Files.move` | 幂等、move、readLock 必须还原，否则重复处理或读到半截文件 | 处理完移走的逻辑要显式 | B |
| `.to("kafka:topic?acks=all")` | `KafkaTemplate.send` | acks、key、分区器、事务照抄 | acks=all 与默认值差异要显式 | B |

**风险等级决定审查精力分配**：A 直接生成、B 每条必须写意见、C 进保留清单不生成代码。

改表：

```bash
# 编辑 tools/build_mapping_ref.py 里的 DATA，一行一条，六段用 || 分隔
python3 tools/build_mapping_ref.py     # 重新生成 md + json + html
```

## 三列报告

```bash
python3 tools/camel_diff_report.py \
  --repo . --base camel-baseline \
  --mapping .camel-migration/mapping.json \
  --review  .camel-migration/review.json \
  --inventory .camel-migration/inventory.json \
  --out docs/migration-report.html \
  --fail-under 0.9 --strict-unmapped
```

产出四段：

1. **摘要卡**：文件对 / 变更块 / 意见分级 / 覆盖率；
2. **映射总览**：分组、源文件、目标文件、转换说明、每对的变更块与覆盖率；
3. **Camel 特性覆盖**：工程用到的每个元素、风险徽标、Spring 落点、出现次数、route 清单与迁移目标；
4. **逐文件三列对照**：原代码（行级红底）/ 新代码（行级绿底）/ 审查意见（error/warn/info/ok）。

整页单文件、无 CDN、无外链，可直接贴进 PR。退出码：`0` 正常；`1` 覆盖率不足；`2` 有未登记文件；
`3` 环境/基线错误，可直接接 CI。

### 关键参数

| 参数 | 默认 | 作用 |
|---|---|---|
| `--base` | `camel-baseline` | diff 基线 |
| `--inventory` | `.camel-migration/inventory.json` | 阶段 1 的盘点结果，缺省则跳过特性覆盖一节 |
| `--context` | `3` | 未变更上下文行数 |
| `--merge-gap` | `2` | 变更块之间 ≤N 行相同内容会合并，避免 import 级碎片 |
| `--max-block` | `60` | 单块最大跨度，保证「逐块」而不是「整文件一块」 |
| `--fail-under` | `0` | 覆盖率下限 |
| `--strict-unmapped` | 关 | 有未登记变更文件时退出码 2 |
| `--ignore` | 配置/文档/构建文件 | 追加忽略的 glob |
| `--markdown` | 空 | 额外输出 Markdown 覆盖报告（如 `COVERAGE.md`），可直接提交进仓库 |
| `--include-tests` | 关 | 连 `src/test` 一起盘点；默认只扫主代码，避免断言方法干扰 |

## 行为一致性验证（录制 → 回放 → 比对）

三列报告回答「改得对不对」，这一节回答「跑起来一不一样」。两份都要。

```bash
# 迁移前：盘点入口 + 录基线（服务从干净状态起）
python3 tools/camel_parity.py scan   --project . --out parity/entrypoints.json
python3 tools/camel_parity.py record --cases parity/cases.json --base http://localhost:8080 \
                                     --label camel --out parity/baseline/camel.trace.json
# 迁移后：同一份用例、同一顺序，打候选服务
python3 tools/camel_parity.py record --cases parity/cases.json --base http://localhost:8081 \
                                     --label mvc --out parity/candidate/mvc.trace.json
python3 tools/camel_parity.py diff   --baseline parity/baseline/camel.trace.json \
                                     --candidate parity/candidate/mvc.trace.json \
                                     --out docs/parity-report.html --fail-on-diff
```

差异分三档，处理方式完全不同：

| 档 | 含义 | 处理 |
|---|---|---|
| 表示差异 | `39.80`/`39.8`、`[ ]`/`[]`、字段顺序 | 写**窄**归一化规则吸收 |
| 已知偏差 `KNOWN` | 你**决定接受**的实现差异，如 Camel 把 exchange header 写进响应 | 逐条登记原因 + 影响面，不计失败 |
| 行为差异 `DIFF` | 状态码、业务字段、错误文案 | **必须改代码**，`--fail-on-diff` 让 CI 红 |

实跑结果（`parity/`，16 条用例，Camel 4.4.1 vs MVC 切片）：

| 维度 | 一致/总数 | 说明 |
|---|---|---|
| 状态码 | 16/16 | 分支走向没变 |
| 响应体语义 | 16/16 | JSON 语义比较，忽略字段顺序与数字表示 |
| 响应体编码 | 9/16 | 7 条错误响应被 Camel 二次序列化成 JSON 字符串 |
| 响应头契约 | 2/16 | 14 条因 Camel 泄漏 `invalid`/`orderTotal`/`customerTier` 等内部 header |

严格一致率 12.5%、行为一致率 100%。**这个差距本身就是迁移要解决的问题**，
报告把它摊开而不是抹平：哪些差异被接受、为什么接受、影响多少条用例，都在报告里。

方法论与坑位清单见 [`references/behavior-parity.md`](references/behavior-parity.md)，
改造前置条件（含「绝对不能改」清单）见 [`references/parity-prerequisites.md`](references/parity-prerequisites.md)，
两侧怎么采集（零改动 / 测试驱动入口 / 埋点）见 [`references/trace-instrumentation.md`](references/trace-instrumentation.md)，
本项目的覆盖/未覆盖清单见 [`parity/README.md`](parity/README.md)。

> 关键约束：两侧必须**从同一个干净状态**、用**同一份用例**、**同一顺序**跑。
> 内存库的 ID 序列跑第二轮就变了，基线立刻失真。

## OpenCode 多 Agent 协作（Tape 录制验收）

把「Camel 迁移到 Spring MVC 前后的功能确定性测试」做成可自动编排的六步流水线：
**test 生成全覆盖用例 → stub 生成 HTTP/MQ 确定性替身 → 录制 before → camel-to-spring-mvc 转换 → 同一脚本录制 after → QA 对比评审**。

| 角色 | 模式 | 职责 |
|---|---|---|
| `camel-mvc-orchestrator` | primary | 编排六步流程、检查 gate、失败回退、最终汇报（不直接改代码/跑命令） |
| `camel-mvc-test` | subagent | 第 1 步扫描代码生成全覆盖用例；第 3 步挂 Tape 录 `recordings/before`；第 5 步用同一份用例录 `recordings/after` |
| `camel-mvc-stub` | subagent | 第 2 步生成 WireMock mappings、MQ 发送/重置脚本、docker-compose |
| `camel-to-spring-mvc` | subagent | 第 4 步执行转换：沿用本仓库阶段 0–6 流水线（盘点 → 映射计划 → L1/L2 骨架 → 逐路由迁移 → 三列报告），行为基线读取 Tape `recordings/before` |
| `camel-mvc-qa` | subagent | 第 6 步运行 `compare_runs.py` 逐条 review 差异，输出 `parity-tests/qa/qa-report.md`（PASS / FAIL / NEEDS_REVIEW） |

与上面 `camel_parity.py` 方案的区别：基线改用 Tape Java Agent 录制，除 HTTP 响应外还记录 SQL、文件、下游 HTTP、MQ 事件（每请求一个格式化 JSON），适合下游更复杂的迁移验收。

使用方式：在目标 Camel 工程根目录放入 `.opencode/agents/` 与 `.opencode/skills/{camel-mvc-parity,camel-to-spring-mvc}/`，在 OpenCode 中切换到 `camel-mvc-orchestrator`，提供项目根、app jar、端口/健康检查、`tape-agent.jar`、`tape.properties` 与 stub 端口等参数。

**必须准备的运行件**

- `tape-agent.jar`（`-javaagent` 方式挂载，启动应用时传入）：源码已在本仓库 `tape/`，执行 `cd tape && mvn -q -DskipTests package` 构建出 `tape/tape-agent/target/tape-agent.jar`；另需 `tape.properties`（建议 `excludePaths=^/actuator(/.*)?$`）
- 下游 stub 运行环境：WireMock（默认 8089）与所需 MQ broker（Kafka / RabbitMQ 等），由 `.opencode/skills/camel-mvc-parity/scripts/scaffold_stubs.py` 生成 `docker-compose.yml`、mapping、发送与重置脚本

**关键门禁与产物**

- 用例：每个 HTTP 入口覆盖 happy / validation / not-found（如适用）/ unauthorized（如适用），每个 MQ 消费者有可执行 trigger，无 `_draft` / `disabled` 残留
- 录制：`manifest.status=finished`，`verify_run.py` 通过，`results.json` 无 failed / skipped，`counts` 覆盖预期事件类别
- 转换：`.camel-migration/inventory.json` 中 `unmapped=0`、`degraded` 为空；`docs/camel-migration-plan.md` + `.camel-migration/mapping.json` 经确认；`camel_diff_report.py --fail-under 0.9 --strict-unmapped` 退出码 0；未改 `cases` / `stubs` / `recordings`
- 对比：`parity-tests/qa/compare-report.*` 与 `qa-report.md`，回归差异为 0 或全部有证据归为已批准预期

产物目录（目标工程根）：`parity-tests/{api-inventory.json,cases/,stubs/,migration/,qa/}`、`recordings/{before,after}`、`.camel-migration/`、`docs/`。流程、gate 回退与规范见 `.opencode/skills/camel-mvc-parity/references/workflow.md`，stub 与 QA 规范见 `stub-guide.md`、`qa-review.md`，Tape 埋点覆盖边界见 `tape-coverage.md`。

## 两个契约文件

**mapping.json** — 文件级映射，`camel` 与 `mvc` 至少填一个：

- 都填：正常转换对；
- `camel` 空：新增文件（注解、异常、配置类），左列显示「—」；
- `mvc` 空：被删除/被合并的类（如 `OrderValidator` 并进 `OrderService`），右列显示「—」。

**review.json** — 审查意见，`side` 为 `old`/`new`，`from`/`to` 是 1-based 闭区间行号。
每条写「事实 → 影响 → 建议」，核对通过也要写 `severity: ok` 说明依据——留空等于没审。

## 示例报告里的真实结论

`examples/camel-to-mvc-report.example.html` 是拿一个订单/支付模块实跑的：11 个文件对、14 个变更块、
36 条意见、覆盖率 100%，「特性覆盖」里列出 28 个元素（A 20 / B 8 / C 0）。几条典型问题：

- `split().parallelProcessing()` → `parallelStream()`：并发度从 Camel 线程池（10）变成 `commonPool`（CPU-1），
  且单条异常会中断整个 sweep → 批量漏单（error）；
- `onException(SQLException).maximumRedeliveries(3).to("jms:...DLQ")` 整段消失：不重试、不进死信（error）；
- `direct:rejectOrder` 的 `sendRejected` 补偿没迁：状态码对了，业务副作用丢了（error）；
- `rest().post()` 默认 200 → `ResponseEntity.status(CREATED)`：契约变更（warn，要求先确认）。

## 边界

- **不硬转**：C 类元素（`saga`、`resequence`、`claimCheck`、`dynamicRouter`、`cxf`/`grpc`/`netty` 等
  协议组件、`quickfix`/`sap` 等企业系统）列入保留清单，先用端口接口隔离，后续绞杀。
- **不顺手重构**：不改 URL/动词/状态码/字段名/Header，不换 ORM、不拆服务。发现问题写进报告。
- **消息入口不进 Controller**：JMS/Kafka/timer/file 迁 `@JmsListener` / `@KafkaListener` / `@Scheduled`。

## 已知限制

- 映射表覆盖工程里 99% 会出现的 component，长尾靠「方向规则 + 补表」兜底；`--strict` 会把未知项
  顶到你面前，不会静默放过。
- inventory 用正则抽 DSL，动态构造的路由（循环里 `from()`、`routeTemplate`）识别不全，
  这类本来就该进保留清单。
- 报告按文件对做 diff，一个 Camel 文件对应多个目标文件时拆成多节，同一段代码会在多节重复出现——
  这是映射关系的真实表达，不是渲染错误。
- 覆盖率只统计「变更块是否有意见」，不判断意见质量；靠 review 纪律约束。
