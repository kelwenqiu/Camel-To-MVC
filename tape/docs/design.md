# Tape 设计说明

Tape 是纯录制 Agent：在 `-javaagent` 启动时安装 ByteBuddy 埋点，把 API 输入与所有副作用输出以 JSONL + blob 形式落盘。不包含对比、回放或断言逻辑。

## 模块与类加载

`tape-agent.jar` 内包含三部分：

1. **`tape-bootstrap.jar`**（内嵌资源，由 Maven 从 `tape-runtime` 拷贝）：只依赖 `java.base` 的运行时 `io.tape.runtime.*`。premain 时解压到临时目录并 `appendToBootstrapClassLoaderSearch`，再以 `Class.forName("io.tape.runtime.TapeRuntime", true, null)` 从 bootstrap loader 加载。
2. **Agent 层 `io.tape.agent.*`**（随 agent jar 挂在 classpath）：`TapeAgent`、`TapeInstrumentation`、各类 Advice、Spring/文件/HTTP/消息适配支持类、JDBC 代理。
3. **Shaded ByteBuddy 1.18.17**。

为什么分成两层：

- JDK 类（`FileInputStream`、`FileOutputStream`、`Files`）由 bootstrap loader 加载，注入其字节码的 advice 只能调用 bootstrap 可见的类，因此 `TapeRuntime` 必须放在 bootstrap 上。
- Bootstrap 加载的类只能看到 `java.base`，看不到 `java.sql`，所以 JDBC 代理（需要 `java.sql.*` 接口）放在 agent 层 `TapeJdbc`；`JdbcDriverAdvice` 在 `Driver.connect` 返回时调用 `TapeJdbc.wrap(connection)`。
- Spring Boot fat jar 使用自定义 `LaunchedClassLoader`。因此 Advice 与框架适配代码只使用 JDK 类型 + 反射（`TapeReflect`、`TapeHttpServerSupport`、`TapeRestTemplateSupport`、`TapeMessageSupport`），并且入口方法必须是 `public`（否则被注入的业务类可能抛 `IllegalAccessError`）。
- Advice 内全部逻辑用 `try/catch` 包裹，异常交给 `TapeRuntime.adviceError`，`debug=true` 时打印堆栈，绝不向业务代码抛错。

## 埋点位置

| 类别 | 目标 | Advice | 说明 |
| --- | --- | --- | --- |
| http-server | `org.springframework.web.servlet.DispatcherServlet#doDispatch`（2 参） | `DispatcherServletAdvice` | `@Advice.Argument(value=0/1, readOnly=false, typing=Assigner.Typing.DYNAMIC)` 写回 `ContentCachingRequestWrapper`/`ContentCachingResponseWrapper`；退出时从原始响应读状态/头，从 wrapper 读 body，`copyBodyToResponse()` 在 finally 中保证响应照常输出 |
| http-client | `org.springframework.web.client.RestTemplate#doExecute`（4 参与 5 参） | `RestTemplateAdvice` / `RestTemplateAdvice5` | 用动态代理包装 `RequestCallback`、`ResponseExtractor`（捕获请求体与响应状态/头）以及 `ClientHttpRequest`/`ClientHttpResponse` 的 body 流（Tee 读写）；若类同时声明 5 参重载，则 4 参入口直接跳过避免双录 |
| http-client（通用） | `org.springframework.http.client.AbstractClientHttpRequest#getBody` / `#execute`；`AbstractStreamingClientHttpRequest#setBody` | `ClientHttpRequestGetBodyAdvice` / `ClientHttpRequestExecuteAdvice` / `StreamingClientHttpRequestSetBodyAdvice` | 覆盖所有基于 Spring `ClientHttpRequest` 的客户端（`RestClient` 等）：包装请求体 `OutputStream` / `StreamingHttpOutputMessage.Body` 与响应 `ClientHttpResponse`（动态代理 + Tee 流），响应体读完或 close 时记录；`RestTemplate` 采集期间通过 `TapeRestTemplateSupport.isCapturing()` 让路，避免双录 |
| sql | 所有实现 `java.sql.Driver` 的非接口类的 `connect(String, Properties)` | `JdbcDriverAdvice` | 返回 `Connection` 动态代理；拦截 `createStatement`/`prepareStatement`、`set*`、`addBatch`、`execute*`；包装 `ResultSet`，在 `next` 切换行时把上一行落入 `rows`，`close` 时 flush `sql` 事件 |
| file 读 | `FileInputStream(File)`、`Files.readAllBytes(Path)`、`Files.readString(Path, Charset)` | `FileInputStreamAdvice`、`FilesReadAdvice`、`FilesReadStringAdvice` | 构造器 advice 不能用 `onThrowable`；静态方法在 `onExit` 读取返回值/字符串转 UTF-8 记录；`FileReader` 底层走 `FileInputStream(File)` 已被覆盖 |
| file 写 | `FileOutputStream(File, boolean)` + `close()`、`Files.write(Path, byte[], OpenOption[])`、`Files.writeString(Path, CharSequence, OpenOption[])` | `FileOutputStreamOpenAdvice`/`CloseAdvice`、`FilesWriteAdvice`、`FilesWriteStringAdvice` | 打开时用 WeakHashMap 记录流→路径，close 时记录最终写入内容；`FileWriter` 底层走 `FileOutputStream(File)` 已被覆盖 |
| message（Spring 事件） | `org.springframework.context.support.AbstractApplicationContext#publishEvent(Object, ResolvableType)`（2 参重载，避免与 1 参公开重载双录） | `SpringEventAdvice` | `target` = 事件类名，`payload` = 事件 `toString()`，header 记录 `event-class` / `event-type` |
| message（Kafka） | `org.springframework.kafka.core.KafkaTemplate#doSend(ProducerRecord)` | `KafkaSendAdvice` | 反射读取 `topic`/`partition`/`key`/`value`/`headers`；key 与 partition 存入 `headers` |
| message（RabbitMQ） | `org.springframework.amqp.rabbit.core.RabbitTemplate#doSend(String, String, Message, CorrelationData)` | `RabbitSendAdvice` | 反射读取 `Message.getBody()` 与 `MessageProperties` 的 contentType/headers；`target` 为 `exchange -> routingKey` |

`TapeInstrumentation` 使用 `AgentBuilder.Default().disableClassFormatChanges().with(RedefinitionStrategy.RETRANSFORMATION)`，可对已加载的 JDK/框架类重转换；忽略 `net.bytebuddy.`、`io.tape.`、`java.lang.invoke.` 前缀。消息框架类不存在时不匹配，不会报错。

`TapeMessageSupport` 是 public 支持类，所有对框架对象的访问通过 `TapeReflect`/反射完成，提取失败时返回空字段而不是抛错；统一调用 `TapeRuntime.recordMessage(...)` 落盘。

## 运行时数据流

- `TapeRuntime` 单例：`start(options)` 创建 `<dir>/<run>/requests`、`blobs`，写 `manifest.json`（`status=running`），注册 shutdown hook 在退出时 flush 未写出的请求文件、写 `background.json` 并把状态改为 `finished`。
- 类别：`http-server`、`http-client`、`sql`、`file`、`message`，由 `COUNTS` 记录启用状态与计数。每类可由配置独立开关，关闭则不计数、不安装埋点。
- 按请求分文件：内存中维护 `BUCKETS`（traceId → RequestBucket：入站 http-server 事件 + 该 trace 下的所有副作用事件）与 `BACKGROUND`（无 trace 事件）。`recordEvent` 给事件补 `seq`/`type`/`traceId`/`timestamp`：
  - 入站 `http-server` 事件写入对应 bucket 并生成 `requests/<seq4>-<METHOD>-<path-slug>.json`（若同一 traceId 被复用则开新 bucket）；
  - 带 trace 的副作用事件追加到 bucket 的 `events` 并重写该请求文件；无 trace 的追加到 `background.json`；
  - 写文件使用 `TapeJson.stringify(value, true)` 美化（2 空格缩进），先写 `.tmp` 再原子替换，写盘期间 `pushSuppress()` 防止被文件埋点递归记录。
- 请求文件结构：`runId`、`requestId`、`traceId`、`timestamp`、`durationMs`、`request`、`response`、`events`（副作用事件按 `seq` 排序，去掉重复的 `traceId`）。`background.json` 结构：`runId` + `events`。
- `traceId`：入站读取 `X-Tape-Trace-Id`（无则生成），`pushTrace`/`popTrace` 维护 ThreadLocal 栈；下游 advice 取 `currentTraceId()`，出站 RestTemplate 把 trace 头透传到下游。无 trace 上下文时事件 `traceId=null`。
- 递归抑制：`pushSuppress`/`popSuppress` 计数包装，写 JSONL/blob/manifest 期间的 JDK 文件 IO 不再触发 file 埋点。
- 大 payload：超过 `maxInlineBytes` 写入 `blobs/<sha256>.bin`（`CREATE_NEW`，内容寻址天然去重），事件保留 `*Truncated=true`、`*Ref`、`*Sha256`、`*Size`。`recordMessage` 复用 `bodyFields` 并重命名为 `payload*` 前缀。
- 脱敏：`sanitizeHeaders` 统一小写 key，`redactHeaders` 命中的值替换为 `<redacted>`；HTTP 与消息 headers 都经过该函数。

## 自定义接入

- **应用内直接调用**：`TapeRuntime` 在 bootstrap classloader 上，应用代码可直接调用 `TapeRuntime.recordMessage(traceId, startNanos, channel, operation, target, headers, contentType, payloadBytes, error)`（需将 `tape-runtime` 作为 compileOnly/provided 依赖），或通过反射调用避免编译依赖。
- **新增框架埋点**：
  1. 新建 `public final class XxxAdvice`，入口静态方法 `public`，用 `@Advice.OnMethodEnter`/`OnMethodExit` 捕获所需值，try/catch 后调用支持类；需要写回参数时用 `readOnly=false, typing=Assigner.Typing.DYNAMIC`。
  2. 支持类只引用 JDK 类型，框架对象通过 `TapeReflect` 反射访问；在 agent 加载阶段避免直接 `Class.forName` 框架类。
  3. 在 `TapeInstrumentation` 增加 `installXxxHooks`，`type(...)` 精确匹配目标类；若需新类别，在 `TapeRuntime.CATEGORIES`/`CATEGORY_FILES`/`EVENT_TYPES`、`TapeConfig`、`AgentOptions` 中同步增加，并在 `start` 中 `openWriter`，必要时在 `install` 中按开关安装并由 `isXxxEnabled()` 守卫。
  4. 在示例应用或单元测试中覆盖，跑 `mvn test` 与 `scripts/demo.sh` 回归。
