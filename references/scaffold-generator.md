# camel_scaffold.py · Camel DSL → Spring MVC Skeleton Generator

This script encodes the deterministic part of "DSL → Controller / Processor → Service" so that human and AI attention
can focus on the places that truly require semantic judgment.

```bash
python3 tools/camel_scaffold.py --repo <camel project> --package com.acme.mvc \
    --out .camel-migration/scaffold --strict
```

Exit codes: `0` success; `1` argument or file error; `2` a step not covered by the mapping table exists, or XML parsing degraded.

## Why Not "Fully Automatic Conversion"

Camel is a **message-flow model**; MVC is a **call-stack model**. `Exchange` headers and properties form an implicit data flow across steps;
without understanding semantics, the script cannot decide whether a header belongs in a method parameter, return value, or request context.
The body type behind `to("bean:orderStore?method=findById")` can only be inferred from `getBody(X.class)`; what cannot be inferred must remain a TODO.

So the script's role is: **do 77% of the mechanical work and explicitly surface the 23% semantic decisions**,
not replace verification. Script generation ≠ behavioral parity.

## Three-Layer Boundary

| Layer | Contents | Owner |
|---|---|---|
| **L1 skeleton** | Package structure, `@RestController`/`@RequestMapping`, `@RouteRef`, method signatures and ordering, imports, constructor injection, route→method call graph | Script (100%) |
| **L2 deterministic** | See table below | Script |
| **L3 semantics** | `aggregate`/`loadBalance`/`resequence`/`multicast`/`recipientList`/`wireTap`/`enrich`/`onCompletion`/`threads`/`throttle`/`transacted`/`idempotentConsumer`, non-direct endpoints, `simple`/`xpath`/`jsonpath` expressions, unmarshal target types | Human / AI |

### L2 Mapping Table

| Camel | MVC |
|---|---|
| `rest("/orders").get("/{id}")` | `@GetMapping("/{id}")` + `@PathVariable` |
| `to("bean:orderRepository?method=findById")` | `orderRepository.findById((String) body)` |
| `to("direct:validateOrder")` | Service method call (direct call within the same class; injected across classes) |
| `to("seda:queue")` | Synchronous call + `// TODO(L3) [seda]` hint to switch to `@Async` |
| `setHeader(Exchange.HTTP_RESPONSE_CODE, constant(201))` | `headers.put("CamelHttpResponseCode", 201)` → `ScaffoldResponses` restores the status code |
| `setBody(header("id"))` | `body = headers.get("id");` |
| `choice().when(pred).otherwise()` | `if / else` |
| `filter(pred)` | `if (pred) { ... }` |
| `doTry().doCatch(X).doFinally()` | `try / catch (X e) / finally` |
| `onException(X.class).handled(true)` | `@ExceptionHandler(X.class)` |
| `.log(LoggingLevel.WARN, "...")` | `log.warn("...")` |
| `.marshal().json(JsonLibrary.Jackson)` | `ScaffoldJson.write(objectMapper, body)` |
| `.process(new OrderValidator())` / `<process ref="x"/>` | `orderValidatorService.apply(body, headers)` |
| `Processor` class | `@Service` + strongly typed target method + `apply` bridge |

### Mechanical Rewrite of Processor → Service

The body of `process(Exchange)` is rewritten per call site:

| Original | Rewritten |
|---|---|
| `exchange.getIn().getBody(Order.class)` | Method parameter `Order body` |
| `exchange.getIn().getHeader("id", String.class)` | Method parameter `String id` |
| `exchange.getIn().setBody(x)` | `result.body = x` / `return x` |
| `exchange.getIn().setHeader("k", v)` | `result.k = v` |
| `getOut` / `getProperty` / `getMessage`, etc. | Whole statement replaced with `ScaffoldTodoException` |

Also carried over: class-level constants and fields (referenced in the method body, e.g. `OrderValidator.LIMIT` — omitting them breaks compilation),
plus imports. When a parameter name collides with a local variable, a `Param` suffix is appended automatically.

Two methods are generated:
- **Target signature** (strongly typed, e.g. `ValidationResult validate(Order body)`) — the real deliverable
- **`apply(Object body, Map headers)` bridge** — keeps the route skeleton compilable; delete it once signatures are narrowed

## Artifacts

```
<out>/
  scaffold.json         Location / ruleToken / risk / spring target / reason for each L3 site
  mapping.draft.json    Input draft for camel_diff_report.py
  review.draft.json     Review comment draft (one error/warn per TODO)
  src/main/java/<pkg>/
    web/       *Controller, GlobalExceptionAdvice
    service/   *Service (including Processor rewrite output)
    listener/  Non-HTTP / non-direct entry points
    support/   RouteRef, ScaffoldResponses, ScaffoldJson, ScaffoldTodoException
```

## How L3 Is Expressed

Unimplemented sites look like:

```java
// TODO(L3) [aggregate] risk=C   original DSL: .aggregate(simple("${body.sku}"))
//   target: Collectors.groupingBy / stateful Service
//   rule: completion condition, aggregation strategy, timeout and persistence must be explicit
//   reason: block-level/stateful EIP; requires selection by business semantics
if (ScaffoldTodoException.enabled()) {
    throw new ScaffoldTodoException("line-aggregate:aggregate");
}
```

The `if (ScaffoldTodoException.enabled())` wrapper avoids a bare `throw`, which would make subsequent statements
unreachable at compile time and break the skeleton. The switch is always `true`, so behaviorally it still fails on the first replay —
**never replace a TODO with a guessed implementation to "make it run"**.

## Validation Status

Measured on two sample projects:

| Project | routes | DSL steps | L2 | L3 | L3 share | Compilation |
|---|---|---|---|---|---|---|
| `camel-xml-dsl` | 18 | 63 | 28 | 16 | 36.4% | 10 classes pass |
| `camel-omnibus` | 66 | 178 | 86 | 54 | 38.6% | 30 classes pass |

Negative gate checks: unrecorded step → exit 2; invalid XML → exit 2 and registers `degraded`; normal samples → exit 0.

## Relationship to Other Scripts

```
camel_inventory.py    Inventory of Camel elements, coverage, --strict gate
        ↓
camel_scaffold.py     Generate L1+L2 skeletons + scaffold.json (L3 list)   ← this script
        ↓
(human / AI resolves TODOs)
        ↓
camel_diff_report.py  Code-level three-column report (original / new / review comments)
camel_parity.py       Behavioral parity (baseline trace vs candidate trace)
```

The two reports answer different questions and cannot substitute for each other: the code report checks "was it changed correctly", the behavioral report checks "does it behave the same".
A compiling skeleton only proves the structure is right; behavioral parity can only be proven by `camel_parity.py`.

## Known Limitations

- Skeleton signatures are `(Object body, Map<String,Object> headers)`, not final signatures.
- `simple` / `xpath` / `jsonpath` / `spel` expressions are all L3; no literal translation.
- Non-direct endpoints (jms / kafka / file / timer / quartz / sql / http) only get method-body skeletons;
  the trigger mechanism (`@JmsListener` / `@Scheduled` / `WatchService`) must be chosen according to the deployment model.
- When XML parsing fails, none of that file's routes get skeletons and `degraded` is registered; exit 2 under `--strict`.
