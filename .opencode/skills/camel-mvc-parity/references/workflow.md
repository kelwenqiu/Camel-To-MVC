# Camel → MVC 多 Agent 协作流程

目标：在**只改变被测代码**的前提下，用 Tape 录制改造前后的 API 输入与全部下游输出，比较后给出可审计的 QA 结论。范围限定：下游只包括 **HTTP** 与 **MQ**（DB 事件由 Tape 顺带录制，但本流程不依赖 DB stub）。

## 角色与产物

| Agent | 类型 | 职责 | 允许写入 |
| --- | --- | --- | --- |
| `camel-mvc-orchestrator` | primary | 按 6 步编排、把关 gate、失败回退 | 无（只读产物、调用 subagent） |
| `camel-mvc-test` | subagent | 生成用例脚本；挂 Tape 录制 before / after 并校验 | `parity-tests/**`、`recordings/**`（脚本写） |
| `camel-mvc-stub` | subagent | 生成 HTTP / MQ stub、compose、发送脚本、重置脚本 | `parity-tests/**` |
| `camel-to-spring-mvc` | subagent | 使用 Camel-To-MVC skill（333 条映射表 + 盘点/骨架/报告脚本）执行 Camel → Spring MVC 代码转换 | 业务源码、`.camel-migration/**`、`docs/camel-migration-plan.md`、`docs/migration-report.html`、`parity-tests/migration/**` |
| `camel-mvc-qa` | subagent | 对比前后录制、逐条 review 差异、输出 QA report | `parity-tests/qa/**` |

## 产物目录约定（目标项目根）

```
parity-tests/
├── api-inventory.json          扫描出的 HTTP 入口、MQ 消费者与下游
├── cases/
│   ├── all.json                单一用例集（before 与 after 必须使用同一份）
│   └── review-notes.md         覆盖矩阵与未覆盖原因（test agent）
├── stubs/
│   ├── README.md               启动方式、应用配置映射、mapping 清单
│   ├── docker-compose.yml      WireMock + 本地 broker
│   ├── reset.sh                每次录制前重置全部下游状态
│   ├── http/mappings/*.json    WireMock mappings
│   └── mq/consumers.json + send-*.sh
├── compare.json                before/after 对比的归一化配置（最小化）
└── migration/camel-to-mvc.md   Camel 路由 → MVC 映射表、修改清单、预期变更与未覆盖项
.camel-migration/               转换前盘点快照、mapping.json、scaffold/、review.json
docs/
├── camel-migration-plan.md     转换计划（五张表，阶段 2 需确认）
└── migration-report.html       三列审查报告（camel_diff_report.py 产出）
└── qa/
    ├── compare-report.md/.json compare_runs.py 的机器差异
    └── qa-report.md            QA agent 的最终评审报告
recordings/
├── before/                     Tape 录制的基线
├── after/                      迁移后的录制
├── before.results.json / after.results.json
└── before.app.log / after.app.log
```

## 六步流程与 Gate

```
[1] test agent  扫描代码 → 生成全覆盖用例脚本 all.json
      Gate: 每个 HTTP 入口有 happy/validation/not-found(如适用)/unauthorized(如适用)；
            每个 MQ 消费者有 trigger 用例（disabled 已删除、command 可执行）；
            无残留 _draft，seed 值真实存在
[2] stub agent  根据代码/清单/用例生成 HTTP+MQ stub、reset.sh、启动说明
      Gate: 每个 HTTP 下游有固定响应 mapping；MQ 发送脚本可执行；
            compose 启动成功、curl 验证每个 mapping；reset.sh 可重复执行
[3] test agent  重置环境 → 挂 Tape 启动 → 跑 all.json → 优雅停止 → verify_run
      产出 recordings/before
      Gate: manifest.status=finished；verification passed；counts 覆盖预期类别；
            能力预检无 "应为 0 但不为 0" 缺口
[4] camel-to-spring-mvc  Camel → Spring MVC 转换（Camel-To-MVC skill）
      阶段 0-2：基线 tag、camel_inventory --strict（unmapped=0）、读 recordings/before 契约、
                产出 docs/camel-migration-plan.md + .camel-migration/mapping.json 并等确认
      阶段 3-4：camel_scaffold 生成 L1/L2 骨架 + 补 L3，逐路由迁移（保留 // [camel] 与 @RouteRef，
                下游 HTTP 走 RestTemplate/RestClient，MQ 生产走 Tape 覆盖的客户端，保留 stub 配置键）
      阶段 5-6：camel_diff_report --fail-under 0.9 --strict-unmapped（退出码 0）；编译/单测；
                转换后 inventory 只剩保留项；写 parity-tests/migration/camel-to-mvc.md
      Gate: 计划已确认；三列报告退出码 0；编译/单测通过；API 契约（method/path/query/status/
            header/body schema/错误码）与 MQ/下游调用语义不变或预期变更已记录；
            未修改 cases/stubs/recordings
[5] test agent  用完全相同 cases/stubs/reset 再录一次 → recordings/after
      Gate: 同 [3]，且 cases 文件 diff 为空、stub 映射未变
[6] qa agent    运行 compare_runs.py → 逐条 review 差异 → 写 qa-report.md
      Gate: 结论为 PASS（或所有差异有证据地归为已批准预期且无覆盖缺口）；
            FAIL 时列出阻塞项并回到 [4] 修复（最多 2 轮）
```

## Gate 失败时的回退

| 阶段 | 失败现象 | 回到 |
| --- | --- | --- |
| 1 | 用例有 `disabled`、缺入口、`_draft` 未清理 | 1 |
| 2 | HTTP 下游未命中（stub 404）、MQ 发送失败、reset 后状态仍不一致 | 2 |
| 3 | `http-server` 计数少于用例数、`http-client`/`message` 为 0 但代码确有调用 | 2（stub 地址未注入）或补埋点（见 `tape-coverage.md`）；不得直接进入 4 |
| 4 | 编译失败、改了测试输入、契约改变未记录 | 4 |
| 5 | cases/stub 被改动、verify 失败 | 5（恢复文件后用同一份重跑） |
| 6 | 回归差异或无法归因的差异 | 4 → 5 → 6 |

## 确定性约定（贯穿全流程）

1. before / after 只允许"业务代码"不同：用例、stub、reset 流程、端口、启动 profile 必须一致。
2. stub 响应固定（无随机值、无当前时间、无自增 ID）；动态字段在 `compare.json` 里最小化忽略并写明理由。
3. 每次录制前执行 `stubs/reset.sh`；数据库 seed 固定（H2 内存库自然重置，真实库需脚本重置）。
4. 不把 `parity-tests/cases` 当"可调参数"：改造后测试失败时不能改用例/断言，只能修代码或按流程声明预期差异。
5. 健康检查用 `/actuator/health` 并配置 `excludePaths`，不要拿业务接口当健康检查（会产出随机 traceId 噪音）。
