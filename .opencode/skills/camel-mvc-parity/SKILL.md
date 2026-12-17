---
name: camel-mvc-parity
description: 为 Camel 迁移到 Spring MVC 的功能确定性测试录制基线。根据现有代码扫描全部 HTTP API 与 MQ 入口，生成全覆盖测试用例并执行，使用 Tape Java agent 启动应用，按请求记录输入与下游输出（HTTP 调用、MQ 消息、SQL、文件）到格式化 JSON，供改造前后对比。适用于：Camel 转 MVC 前抓取行为基线、生成 API 回归用例、录制接口输入输出、验证迁移前后行为一致。
---

# Camel → MVC 功能确定性录制测试

本技能把"改造前的行为"完整录下来：**扫描代码 → 生成全覆盖 API 测试 → 挂 Tape agent 启动 → 跑测试 → 校验产物**。改造完成后对同一套用例再录一次，两份 `requests/*.json` 就是可对比的基线。

范围限定：下游只考虑 **HTTP** 和 **MQ**。DB 事件 Tape 仍会顺带录制，但本流程不依赖 DB stub。

> 本仓库同时提供 OpenCode 多 Agent 编排（`.opencode/agents/`）：`camel-mvc-orchestrator`（primary）按 **用例生成 → stub 生成 → 录制 before → Camel→MVC 转换 → 录制 after → QA 对比评审** 调度 `camel-mvc-test` / `camel-mvc-stub` / `camel-to-spring-mvc` / `camel-mvc-qa` 四个 subagent，gate 定义与产物目录见 `references/workflow.md`。SKILL 中的脚本是这套流程的执行基础。

## 开始前确认（缺失就问用户，不要猜）

1. **项目根目录**：待测应用代码所在目录
2. **Tape agent jar**：默认 `tape/tape-agent/target/tape-agent.jar`（本仓库 `tape/` 模块）；不存在时先在 `tape/` 执行 `mvn -q -DskipTests package`
3. **启动方式**：可执行 jar 路径、主端口、健康检查 URL（如 `/actuator/health` 或任意返回 200 的 GET）
4. **下游依赖**：HTTP 下游地址与 stub 启动方式；MQ broker 地址与清空方式（见第 3 步）
5. **run 名**：改造前用 `before`，改造后用 `after`；输出目录默认 `./recordings/<run>`

## 第 1 步：扫描代码，产出 API 清单

```bash
python3 scripts/scan_routes.py --root <project-root> --out <project-root>/parity-tests/api-inventory.json
```

脚本能识别 Spring MVC 注解、Camel Java DSL（`rest().get()`、`from("jetty:...")`、`from("jms:...")`）、Camel XML（`<rest>`、`<get>`、`<from>`），并收集 `<to>`/`.to()` 里的 HTTP/MQ 下游目标。

**脚本是起点，必须人工补齐**。对照 `references/camel-inventory.md` 检查：
- 每个 HTTP 入口都要有 `METHOD + path`（路径参数保留 `{id}` 占位）
- 每个 MQ 消费者都要列出（`jms:queue:orders`、`activemq:...`、`kafka:topic` 等）
- 补上正则看不到的：`restConfiguration().contextPath()`、`server.servlet.context-path`、配置文件里的 `{{placeholder}}`、自定义 Servlet、CXF-RS、Spring WS、鉴权方式（Basic/Bearer/租户 header）
- 与用户确认清单是否完整——漏一个入口，整个流程就漏测一个 API

产物：`parity-tests/api-inventory.json`（结构见模板）。

## 第 2 步：根据代码生成测试脚本

分两小步：先用脚本从源码**自动生成用例骨架**，再人工审查补全。不要跳过生成器直接手写——它保证每个入口至少有 happy/validation/not-found 骨架，不会漏接口。

### 2.1 自动生成骨架

```bash
python3 scripts/generate_cases.py \
  --inventory <project-root>/parity-tests/api-inventory.json \
  --root <project-root> \
  --out <project-root>/parity-tests/cases/all.json
```

生成器会读取 `api-inventory.json` 指向的源码位置，进一步解析：

| 解析对象 | 生成的用例 |
| --- | --- |
| 每个 HTTP 入口 | `<slug>-happy`（方法 + 路径参数替换为 seed 值，`expectStatus` 从 `@ResponseStatus` / `ResponseEntity.status(...)` 推断，默认 200） |
| `@RequestBody` DTO（record/class 字段） | happy 的 `body` 按字段名/类型生成示例值（如 `sku` → seed 里的 SKU、`qty` → 2）；并生成 `<slug>-validation`（空 body，期待 400） |
| 路径含 `{var}` | `<slug>-not-found`（参数替换为 `999999` / `NO-SUCH-*`，期待 404） |
| 鉴权注解（`@PreAuthorize`/`@Secured`/`@RolesAllowed` 等） | `<slug>-unauthorized`（期待 401/403） |
| 每个 MQ 消费者（Camel `jms:`/`kafka:`/`amqp:` 等） | 2 条 `kind: "trigger"` 草稿（happy + malformed），默认 `disabled: true`，`command` 为占位命令 |

运行后会打印用例列表与 `DRAFT` 标记。带 `_draft: true` 的用例表示取值是推断的（路径参数未命中 seed、非 DTO 的 `@RequestBody String` 等），必须人工确认。

### 2.2 人工审查与补全（必做）

对照 `references/test-design.md` 逐项检查 `parity-tests/cases/all.json`：

- **替换所有 `_draft` 用例**为真实 seed 值（存在的主键、枚举、金额），确认后删除 `_draft` 标记
- **补齐业务分支**：状态冲突（409/422）、边界值（qty=0、超长、空列表）、Content-Type 变体、顺序依赖（创建后查询）
- **MQ 触发用例**：把 `command` 换成真实的发送命令（脚本放 `parity-tests/`），`settleMs` 留足消费时间（1000–3000ms），补异常消息用例，然后**删除 `disabled`**
- 删除不适用的场景（例如无校验的接口不需要 validation）；确认 `id` 语义清晰（`id` 自动作为 `X-Tape-Trace-Id`，也是请求文件 `traceId`，录制开始后不要改名）
- 确认用例顺序：写操作（创建/删除）在前、查询在后，确保重复运行时状态可预期；必要时用 `setup` 准备前置数据
- 确认没有残留的 `disabled: true`（会被执行器跳过，但会导致覆盖缺口）

用例格式与字段说明见 `references/test-design.md`，示例见 `assets/http-cases.example.json`。

## 第 3 步：固定下游（HTTP / MQ）

两次录制（before/after）的下游必须完全一致，否则差异不是代码造成的：

- **HTTP 下游**：启动本地 stub（WireMock / 项目已有替身 / `ExternalPricingServer` 这类固定返回服务）。端口、mapping、返回体都固定；记录本次 stub 版本。若直接调真实第三方，改为先录 stub 再跑。
- **MQ**：本地 broker 或项目内的 embedded broker；每次录制前清空队列/topic（或用唯一 vhost / 重建容器），避免上一轮残留消息被消费。
- **应用配置**：通过环境变量或 profile 把下游地址指向本地，不要改业务代码；把用到的配置写进 `parity-tests/README.md` 或运行参数记录。

## 第 4 步：挂 Tape agent 启动并跑测试

```bash
TAPE_VERIFY_REQUIRE=http-server scripts/run_with_tape.sh \
  --agent <path>/tape-agent.jar \
  --app-jar <path>/app.jar \
  --run-dir ./recordings --run before \
  --port 8080 --health http://127.0.0.1:8080/actuator/health \
  --cases parity-tests/cases/all.json \
  --force \
  -- --spring.profiles.active=local
```

脚本做的事情：清理同名 run → 拼 `-Dtape.dir/run` 与 `-javaagent` 启动 → 等就绪 → 逐条执行用例（每条带 `X-Tape-Trace-Id`）→ SIGTERM 优雅停机（写入 `manifest.finished`）→ 调用 `verify_run.py` 校验。

- 需要校验出站/MQ 埋点是否生效时，加环境变量：`TAPE_VERIFY_REQUIRE=http-server,http-client,message`（该类事件为 0 会直接失败）
- 应用不是 `java -jar` 而是 `mvn spring-boot:run` / WAR 时，手动拼命令：`-Dtape.dir`、`-Dtape.run` 放 `-javaagent` **之前**，其余步骤照旧（先起应用，再 `python3 scripts/run_cases.py ...`，最后 `kill -TERM`）
- agent 参数可用 `--config parity-tests/tape.properties` 传入；**健康检查路径会被当成普通请求录制**（带随机 traceId），务必用 `excludePaths=^/actuator(/.*)?$` 把它排除，且健康检查不要打业务接口。`verify_run.py` 会对"存在不属于任何用例的请求文件"给出 warning，检查并消除这类噪音后再交付

产物（`recordings/before/`）：

```
manifest.json            状态、配置、各类别计数、requestFiles、backgroundEvents
requests/*.json          每个 HTTP 请求一个格式化 JSON：request / response / events[]
background.json          无入站 trace 的事件（启动初始化、MQ 消费者线程等）
blobs/<sha256>.bin       超过 maxInlineBytes 的大 body 原文
```

## 第 5 步：校验完整性 + 能力预检（关键）

`run_with_tape.sh` 会自动跑 `verify_run.py`，必须看到 `verification passed`。它检查 manifest 状态、每个 HTTP 用例都有对应请求文件、results 无失败、必需类别计数 > 0。

然后做**能力预检**，读 `manifest.json` 与 `requests/*.json`：

| 现象 | 含义 | 处理 |
| --- | --- | --- |
| `counts.http-server` 少于 HTTP 用例数 | 有请求没被录到 | 该入口不经过 Spring MVC `DispatcherServlet`（Camel servlet/jetty/netty/platform-http），需按 `references/tape-coverage.md` 补埋点 |
| `counts.http-client` 为 0 但代码确实调了下游 | Camel HTTP 组件（Apache HttpClient）未被现有埋点覆盖 | 补 `camel-http` / Apache HttpClient 埋点，或改用能落到 `ClientHttpRequest` 的客户端 |
| `counts.message` 为 0 但用例触发了 MQ | Camel JMS / ActiveMQ 不在内置消息埋点内 | 补 Camel JMS producer 埋点，或在 Camel 路由里用 `TapeRuntime.recordMessage` 自定义接入 |
| `background.json` 很大 | 启动 SQL、定时任务、MQ 消费者事件 | 正常；MQ 触发的消费链路没有入站 trace，只能落在 background.json，需在报告里说明 |
| manifest `status` 仍是 `running` | 进程被 kill 或没走 shutdown hook | 用 `run_with_tape.sh` 的 SIGTERM 停止；不要 `kill -9` |

**任何一类计数异常时，不要直接交付基线**——先按 `references/tape-coverage.md` 修埋点或告知用户当前覆盖缺口，否则两次录制的"一致"可能只是两边都没录到。

## 第 6 步：交付与照做

1. 将 `recordings/before/`、`parity-tests/`（inventory、cases、stub mapping、运行说明）交给用户/版本库
2. 迁移到 MVC 后，用**完全相同的 cases、stub、MQ 初始状态**执行第 3–5 步，run 名 `after`
3. 对比：运行 `python3 scripts/compare_runs.py --before recordings/before --after recordings/after --cases parity-tests/cases/all.json --config parity-tests/compare.json --out parity-tests/qa/compare-report.md --json-out parity-tests/qa/compare-report.json`（Tape 只录制，对比由脚本完成：按 `traceId` 配对，比较 `request`/`response` 与 `events`，输出报告与退出码）；`background.json` 单独核对。评审标准见 `references/qa-review.md`

## 脚本速查

| 脚本 | 作用 |
| --- | --- |
| `scripts/scan_routes.py` | 扫描 Java/XML 生成 `api-inventory.json`（尽力而为，需人工补全） |
| `scripts/generate_cases.py` | 根据 inventory + 源码（DTO 字段、seed、状态码、鉴权注解）生成 `cases/all.json` 用例骨架 |
| `scripts/run_cases.py` | 顺序执行用例；HTTP 带 trace header；支持 `setup`/`settleMs`/`trigger`；`disabled: true` 的用例跳过并记为 skipped；输出 results.json |
| `scripts/run_with_tape.sh` | 启动 → 等就绪 → 跑用例 → 优雅停止 → 校验，一步完成 |
| `scripts/verify_run.py` | 校验 run 完整性、用例覆盖率、类别计数 |
| `scripts/scaffold_stubs.py` | 根据 inventory 下游清单生成 WireMock mapping 草稿、docker-compose、reset.sh 与 MQ 清单 |
| `scripts/compare_runs.py` | 对比 before/after 两个 run（按 traceId 配对、归一化动态值），输出 Markdown/JSON 报告；退出码 0/1/2 |

所有脚本只依赖 Python 3 标准库与 bash，无第三方包。

## 常见问题

- **端口被占**：先确认没有旧进程，`--port` 换一个空闲端口，并同步改 `--base-url` 与用例里的路径前缀（用例用相对 `path` 则无需改）
- **启动超时**：看 `recordings/<run>.app.log`；确认 `--health` URL 可用（返回 200 即可）；Spring Boot 应用建议 `management.endpoints.web.exposure.include=health`
- **用例 401**：先在 `--header 'Authorization: Bearer ...'` 或 cases 的 `headers` 里补鉴权；脱敏头在录制里会是 `<redacted>`，这是预期
- **生成的 happy 用例 404/400**：seed 数据与生成时推断的不一致，改 `path`/`body` 里的值；不要改 `id`
- **用例之间互相影响**：调整 cases 顺序或使用 `setup` 重置；重复录制前重置数据库/文件/MQ
- **请求文件里 trace 对不上用例**：确认应用没有覆盖/丢弃 `X-Tape-Trace-Id` 头，且用例 `id` 未被改动
