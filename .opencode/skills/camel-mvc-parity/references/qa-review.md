# QA 评审规范（before vs after）

## 输入

- `recordings/before/`、`recordings/after/`：由同一份 `parity-tests/cases/all.json`、同一份 stub、同一套 reset 流程录制的 Tape 产物
- `parity-tests/cases/all.json`：用例集（`traceId` 即用例 id）
- `parity-tests/stubs/README.md`：环境配置，用于判断差异是否来自环境不一致
- `parity-tests/migration/camel-to-mvc.md`：迁移映射，用于判断哪些差异是"预期变更"

## 对比命令

```bash
python3 .opencode/skills/camel-mvc-parity/scripts/compare_runs.py \
  --before recordings/before --after recordings/after \
  --cases parity-tests/cases/all.json \
  --config parity-tests/compare.json \
  --out parity-tests/qa/compare-report.md \
  --json-out parity-tests/qa/compare-report.json
```

退出码：0 = IDENTICAL；1 = 有差异；2 = 参数/IO 错误。

`compare.json` 初始模板（只忽略确属动态的字段，并在文件里写理由）：

```json
{
  "ignoreHeaders": ["date", "content-length", "host", "connection", "keep-alive", "transfer-encoding",
                    "accept-encoding", "user-agent", "x-tape-trace-id", "upgrade", "http2-settings", "te"],
  "ignoreJsonPaths": ["$..createdAt", "$..updatedAt"],
  "ignoreSqlColumns": ["CREATED_AT"],
  "ignoreEventFields": ["seq", "timestamp", "durationMs", "traceId", "runId", "requestId"],
  "ignoreEventTypes": [],
  "normalizeText": [
    { "pattern": "\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?Z", "replacement": "<TIMESTAMP>" }
  ],
  "maxDiffsPerRequest": 50,
  "maxPreviewChars": 300
}
```

规则：
- 禁止忽略业务字段、整个 event 类型、整段 SQL 文本、整个响应 body 来"消除"差异
- 每增加一条忽略规则，必须在报告里写明"为什么是动态值"以及"是否可能与真实回归混淆"
- 修改 `compare.json` 后必须重跑并保存新的 `compare-report.*`

## 逐条 review 的差异分类

| 分类 | 含义 | 处理 |
| --- | --- | --- |
| **预期变更** | 改造明确要求的差异（如框架默认行为变化且已获用户批准） | 在报告里逐条列出，给出迁移文档/需求依据，不得仅口头确认 |
| **回归 / 缺陷** | 业务响应、状态码、错误体、SQL 结果、出站请求、文件内容、消息内容/顺序发生变化且非预期 | 阻塞项，回到 `camel-to-spring-mvc` 修复 |
| **环境 / 测试噪音** | 动态字段（时间、UUID、自增）、stub 未对齐、状态未重置、端口差异 | 修正环境或用最小忽略规则后重跑；不得用它掩盖回归 |
| **无法判断** | 录制覆盖不足（如事件缺失、埋点未生效、MQ 消费未录） | 标 NEEDS_REVIEW，补埋点/补用例后再判 |

## 完整性检查清单（与差异同等重要）

1. `manifest.json`：before / after 的 `status` 均为 `finished`；`requestFiles` 等于启用的 HTTP 用例数；无 `capability` 缺口
2. `verify_run.py` 输出 `verification passed`；`results.json` 无 failed（skipped 应为 0）
3. cases 文件：before/after 期间未被修改（可用 `git diff -- parity-tests/cases`），无 `disabled: true` 残留，无 `_draft` 残留
4. `counts` 与事件类别计数对比：`http-client`、`message`、`sql`、`file` 若在 after 骤降/归零，通常是迁移时换了未被 Tape 埋点覆盖的客户端/框架——即使响应对得上也属于**不可接受的覆盖缺口**
5. `background.json`：after 与 before 的 `backgroundEvents` 数量/大类是否接近（启动初始化、MQ 消费事件都在这里，需单独抽查；MQ 消费用例的验证依赖它）
6. 未配对请求：出现在 `ignoredNonCase` 的是健康检查等噪音；出现在 `unpaired` 的必须解释原因（用例遗漏/超时/进程提前退出）
7. stub 与 reset：确认两次录制使用同一份 mapping、同一个 reset 脚本；before/after 端口、profile、启动参数一致（可对比 `manifest.json` 的 config）

## qa-report.md 模板

```markdown
# Camel → MVC 迁移 QA 报告

## 结论

- 结论：PASS | FAIL | NEEDS_REVIEW
- 一句话总结：
- 阻塞项数量：
- 对比基线：`recordings/before` → `recordings/after`（用例数 N）

## 范围与证据

| 项 | before | after |
| --- | --- | --- |
| manifest.status | finished | finished |
| requestFiles | N | N |
| counts.http-server | .. | .. |
| counts.http-client | .. | .. |
| counts.sql | .. | .. |
| counts.file | .. | .. |
| counts.message | .. | .. |
| backgroundEvents | .. | .. |

- 用例文件：`parity-tests/cases/all.json`（sha256 / git diff：无变化）
- Stub：`parity-tests/stubs/`（未变化）
- 对比报告：`parity-tests/qa/compare-report.md`
- 迁移映射：`parity-tests/migration/camel-to-mvc.md`

## 差异明细与归因

| # | traceId / 用例 | 字段路径 | before | after | 分类 | 依据 / 建议 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `post-orders-happy` | `http.response.body.status` | `CREATED` | `CONFIRMED` | 回归 | 与迁移映射不符，需修复 |

## 覆盖与完整性发现

- 未覆盖入口 / MQ 消费者：
- 埋点缺口（事件类别计数异常）：
- 被忽略的动态字段及理由：
- background.json 抽查结果：

## 阻塞项（需修复后重跑）

1. `post-orders-happy`：响应 `status` 由 `CREATED` 变为 `CONFIRMED` —— 定位到 `OrderService` 分支差异，修复后重录 after

## 残余风险与建议

- 未覆盖的异常路径 / 并发场景：
- stub 与真实下游的漂移风险：
- 部署环境测试（真实 DB/MQ/下游）建议验证项：

## 复现命令

```bash
./parity-tests/stubs/reset.sh
...
python3 .opencode/skills/camel-mvc-parity/scripts/compare_runs.py --before recordings/before --after recordings/after \
  --cases parity-tests/cases/all.json --config parity-tests/compare.json \
  --out parity-tests/qa/compare-report.md --json-out parity-tests/qa/compare-report.json
```
```

## 结论判定

- **PASS**：compare 为 IDENTICAL；或所有差异都逐条归为已批准预期且有依据，同时完整性检查全部通过、无覆盖缺口。
- **FAIL**：存在回归差异、用例失败、未配对用例、录制不完整、cases/stub 被改动。
- **NEEDS_REVIEW**：差异无法归因、埋点缺口导致无法判断、或需要用户确认的预期变更。
- QA agent 只写 `parity-tests/qa/**`；不修改业务代码、用例、stub。
