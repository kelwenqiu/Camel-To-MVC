# camel_scaffold.py · Camel DSL → Spring MVC 骨架生成器

把「DSL → Controller / Processor → Service」里确定性的那部分固化成脚本，让人和 AI 的注意力
集中在真正需要语义判断的地方。

```bash
python3 tools/camel_scaffold.py --repo <camel 工程> --package com.acme.mvc \
    --out .camel-migration/scaffold --strict
```

退出码：`0` 正常；`1` 参数或文件错误；`2` 存在映射表未收录的 step 或 XML 解析降级。

## 为什么不是「全自动转换」

Camel 是**消息流模型**，MVC 是**调用栈模型**。`Exchange` 的 header / property 是跨步骤的
隐式数据流，脚本在不理解语义的前提下无法决定某个 header 该落到方法参数、返回值还是请求上下文。
`to("bean:orderStore?method=findById")` 里的 body 类型只能靠 `getBody(X.class)` 反推，
反推不出来的必须留 TODO。

所以脚本的定位是：**把 77% 的机械劳动做掉，把 23% 的语义决策显式暴露出来**，
而不是替代验证。脚本生成 ≠ 行为一致。

## 三层边界

| 层 | 内容 | 负责 |
|---|---|---|
| **L1 骨架** | 包结构、`@RestController`/`@RequestMapping`、`@RouteRef`、方法签名与顺序、import、构造器注入、route→方法调用图 | 脚本 100% |
| **L2 确定性** | 见下表 | 脚本 |
| **L3 语义** | `aggregate`/`loadBalance`/`resequence`/`multicast`/`recipientList`/`wireTap`/`enrich`/`onCompletion`/`threads`/`throttle`/`transacted`/`idempotentConsumer`、非 direct 端点、`simple`/`xpath`/`jsonpath` 表达式、unmarshal 目标类型 | 人 / AI |

### L2 映射表

| Camel | MVC |
|---|---|
| `rest("/orders").get("/{id}")` | `@GetMapping("/{id}")` + `@PathVariable` |
| `to("bean:orderRepository?method=findById")` | `orderRepository.findById((String) body)` |
| `to("direct:validateOrder")` | Service 方法调用（同类内直接调，跨类注入） |
| `to("seda:queue")` | 同步调用 + `// TODO(L3) [seda]` 提示改 `@Async` |
| `setHeader(Exchange.HTTP_RESPONSE_CODE, constant(201))` | `headers.put("CamelHttpResponseCode", 201)` → `ScaffoldResponses` 还原状态码 |
| `setBody(header("id"))` | `body = headers.get("id");` |
| `choice().when(pred).otherwise()` | `if / else` |
| `filter(pred)` | `if (pred) { ... }` |
| `doTry().doCatch(X).doFinally()` | `try / catch (X e) / finally` |
| `onException(X.class).handled(true)` | `@ExceptionHandler(X.class)` |
| `.log(LoggingLevel.WARN, "...")` | `log.warn("...")` |
| `.marshal().json(JsonLibrary.Jackson)` | `ScaffoldJson.write(objectMapper, body)` |
| `.process(new OrderValidator())` / `<process ref="x"/>` | `orderValidatorService.apply(body, headers)` |
| `Processor` 类 | `@Service` + 强类型目标方法 + `apply` 桥接 |

### Processor → Service 的机械改写

`process(Exchange)` 的方法体按调用点改写：

| 原写法 | 改写后 |
|---|---|
| `exchange.getIn().getBody(Order.class)` | 方法参数 `Order body` |
| `exchange.getIn().getHeader("id", String.class)` | 方法参数 `String id` |
| `exchange.getIn().setBody(x)` | `result.body = x` / `return x` |
| `exchange.getIn().setHeader("k", v)` | `result.k = v` |
| `getOut` / `getProperty` / `getMessage` 等 | 整条语句换 `ScaffoldTodoException` |

同时搬过来：类级常量与字段（`OrderValidator.LIMIT` 被方法体引用，不搬会编译不过）、
import。参数名与局部变量撞名时自动加 `Param` 后缀。

生成两个方法：
- **目标签名**（强类型，如 `ValidationResult validate(Order body)`）—— 真正要交付的
- **`apply(Object body, Map headers)` 桥接** —— 让 route 骨架能编译；签名收敛后应删除

## 产物

```
<out>/
  scaffold.json         每处 L3 的位置 / ruleToken / risk / spring 落点 / 原因
  mapping.draft.json    camel_diff_report.py 的输入初稿
  review.draft.json     审查意见初稿（每个 TODO 一条 error/warn）
  src/main/java/<pkg>/
    web/       *Controller、GlobalExceptionAdvice
    service/   *Service（含 Processor 改写产物）
    listener/  非 HTTP / 非 direct 入口
    support/   RouteRef、ScaffoldResponses、ScaffoldJson、ScaffoldTodoException
```

## L3 的表达方式

未实现的位置是：

```java
// TODO(L3) [aggregate] risk=C  原 DSL: .aggregate(simple("${body.sku}"))
//   落点: Collectors.groupingBy / 有状态 Service
//   规则: 完成条件、聚合策略、超时与持久化必须显式
//   原因: 块级/有状态 EIP，需按业务语义选型
if (ScaffoldTodoException.enabled()) {
    throw new ScaffoldTodoException("line-aggregate:aggregate");
}
```

用 `if (ScaffoldTodoException.enabled())` 包住而不是裸 `throw`：裸 `throw` 会让后续语句
在编译期变成 unreachable statement，骨架就编译不过了。开关恒为 `true`，行为上仍然是
第一次回放就失败 —— **不要为了「让它跑起来」把 TODO 改成猜测实现**。

## 验证现状

在两个样例工程上实测：

| 工程 | route | DSL step | L2 | L3 | L3 占比 | 编译 |
|---|---|---|---|---|---|---|
| `camel-xml-dsl` | 18 | 63 | 28 | 16 | 36.4% | 10 class 通过 |
| `camel-omnibus` | 66 | 178 | 86 | 54 | 38.6% | 30 class 通过 |

门禁负向验证：未收录 step → exit 2；XML 不合法 → exit 2 且登记 `degraded`；正常样例 → exit 0。

## 与其他脚本的关系

```
camel_inventory.py    盘点用了哪些 Camel 元素、覆盖率、--strict 门禁
        ↓
camel_scaffold.py     生成 L1+L2 骨架 + scaffold.json（L3 清单）   ← 本脚本
        ↓
（人 / AI 消 TODO）
        ↓
camel_diff_report.py  代码级三列对照报告（原代码 / 新代码 / 审查意见）
camel_parity.py       行为级一致性（基线 trace vs 候选 trace）
```

两份报告回答不同问题，不能互相替代：代码报告看「改得对不对」，行为报告看「跑起来一不一样」。
骨架编译通过只说明结构对，行为一致只能由 `camel_parity.py` 证明。

## 已知限制

- 骨架签名是 `(Object body, Map<String,Object> headers)`，不是最终签名。
- `simple` / `xpath` / `jsonpath` / `spel` 表达式一律 L3，不做直译。
- 非 direct 端点（jms / kafka / file / timer / quartz / sql / http）只生成方法体骨架，
  触发方式（`@JmsListener` / `@Scheduled` / `WatchService`）必须按部署形态选型。
- XML 解析失败时该文件的 route 全部不生成骨架，并登记 `degraded`；`--strict` 下 exit 2。
