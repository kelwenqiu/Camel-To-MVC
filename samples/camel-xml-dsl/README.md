# camel-xml-dsl · 纯 XML DSL 迁移样本

一个只有 XML 路由（没有 Java RouteBuilder）的 Camel 工程，用来验证迁移工具链在 **XML DSL**
下能不能把「工程里到底有哪些 route」数清楚。跑起来是 `:8090/api/orders` 的订单服务。

## 为什么需要这个样本

Java DSL 的 route 有类名、有行号、有 `from(...)` 可 grep；XML 的 route 在文件里，REST 的 verb
在 `<rest>` 块里，分组的 route 在 `<routeContext>` 里——只盯 Java 文件会整块漏掉。
这个工程把这三种形态都放进来，作为盘点脚本的回归样本。

## 结构

| 文件 | 作用 | 覆盖点 |
|---|---|---|
| `camel/rests.xml` | `<rests><rest path="/orders">` | 6 个 verb（GET 列表 / GET 详情 / POST / PUT / DELETE / 导出），`bindingMode="json"` |
| `camel/rest-config.xml` | `<restConfiguration>` 根元素 | XML 里它是独立根，不能塞进 `<routes>` |
| `camel/orders.xml` | 10 条 `<route>` | choice / split / wireTap / onException（route 级）/ marshal / convertBodyTo / bean / process / log |
| `camel/route-context.xml` | `<routeContext id="pricing-context">` | 2 条 timer route，`autoStartup="false"` |
| `Java` | 只有 bean 与 processor | 业务逻辑不在 route 里，和真实项目一致 |

## 实测数字

```bash
python3 ../../tools/camel_inventory.py --repo . \
  --out .camel-migration/inventory.json --markdown COVERAGE.md --strict
```

| 指标 | 数值 |
|---|---|
| route | 18（10 `<route>` + 6 REST verb + 2 routeContext） |
| Camel 元素 | 24 种：端点 8 · EIP 10 · 数据格式 1 · 表达式 1 · 配置 4 |
| 覆盖率 | 100%，unmapped 0 |
| 风险分布 | A 19 · B 5 · C 0 |

改造前的正则扫描在同一份工程上只能认出 **10 条 route、`from` 全为空、REST 与 routeContext 全漏**，
却仍输出「覆盖率 100%」。这是最危险的一类漏报：报告是绿的，范围是错的。

## 跑起来

```bash
mvn -DskipTests package
java -jar target/camel-xml-dsl-1.0.0.jar     # :8090

curl -s localhost:8090/api/orders
curl -s -X POST localhost:8090/api/orders -H 'Content-Type: application/json' \
  -d '{"customerId":"C-1","channel":"VIP","lines":[{"sku":"S1","qty":2,"unitPrice":19.90}]}'
```

## XML DSL 的四个坑（工程里都踩过）

1. **`<restConfiguration>`、`<rest>` 不能放进 `<routes>`** —— 各自是独立根元素，放错直接启动失败。
2. **verb 里只能挂 `<to>`** —— 在 `<get>` 里写 `<choice>` 会报 `Unexpected element`；逻辑必须转 `direct:`。
3. **`{id}` 落在 header，body 是空的** —— `bean:x?method=findById` 直接拿 body 会拿到 null，
   必须先 `<setBody><header>id</header></setBody>`（迁 MVC 就是 `@PathVariable`）。
4. **`<onException>` 只能写在 `<route>` 内** —— 根级不合法；迁 MVC 时对应 Controller 级 `@ExceptionHandler`。

另外：`camel-xml-io-dsl` 依赖不能少，缺了 `<routes>` 会被静默忽略，服务能起来但一条路由都没有。

## 故意没放进来

- `aggregate` 的自定义 `AggregationStrategy`：xml-io 的绑定写法与 Java DSL 不同（需要显式 bean 引用），
  为避免把语法问题混进迁移演示，聚合示例保留在 `samples/camel-omnibus`。
- JMS / Kafka / SFTP：需要外部中间件，属于行为基线里的「不可黑盒驱动」清单，见 `parity/README.md` 的方法。
