# camel-xml-dsl — Pure XML DSL Migration Sample

A Camel project with only XML routes (no Java RouteBuilder), used to verify whether the migration toolchain can correctly count "which routes exist in the project" under **XML DSL**. It runs as an order service at `:8090/api/orders`.

## Why This Sample Exists

Java DSL routes have class names, line numbers, and `from(...)` to grep; XML routes live in files, REST verbs live inside `<rest>` blocks, and grouped routes live inside `<routeContext>` — scanning only Java files misses whole blocks. This project includes all three forms as a regression sample for the inventory script.

## Structure

| File | Purpose | Coverage |
|---|---|---|
| `camel/rests.xml` | `<rests><rest path="/orders">` | 6 verbs (GET list / GET detail / POST / PUT / DELETE / export), `bindingMode="json"` |
| `camel/rest-config.xml` | `<restConfiguration>` root element | A standalone root in XML; cannot be nested inside `<routes>` |
| `camel/orders.xml` | 10 `<route>` elements | choice / split / wireTap / route-level onException / marshal / convertBodyTo / bean / process / log |
| `camel/route-context.xml` | `<routeContext id="pricing-context">` | 2 timer routes with `autoStartup="false"` |
| `Java` | Beans and processors only | Business logic is outside routes, consistent with real projects |

## Measured Numbers

```bash
python3 ../../tools/camel_inventory.py --repo . \
  --out .camel-migration/inventory.json --markdown COVERAGE.md --strict
```

| Metric | Value |
|---|---|
| Routes | 18 (10 `<route>` + 6 REST verbs + 2 routeContext) |
| Camel elements | 24 kinds: endpoints 8 · EIP 10 · data formats 1 · expressions 1 · config 4 |
| Coverage | 100%, unmapped 0 |
| Risk distribution | A 19 · B 5 · C 0 |

The old regex scanner recognized only **10 routes with all `from` values empty, missing REST and routeContext entirely**, yet still reported "100% coverage". That is the most dangerous class of false negative: the report is green while the scope is wrong.

## Running It

```bash
mvn -DskipTests package
java -jar target/camel-xml-dsl-1.0.0.jar     # :8090

curl -s localhost:8090/api/orders
curl -s -X POST localhost:8090/api/orders -H 'Content-Type: application/json' \
  -d '{"customerId":"C-1","channel":"VIP","lines":[{"sku":"S1","qty":2,"unitPrice":19.90}]}'
```

## Four XML DSL Pitfalls (All Hit in This Project)

1. **`<restConfiguration>` and `<rest>` cannot go inside `<routes>`** — each is a standalone root element; nesting them prevents startup.
2. **Verbs can only contain `<to>`** — putting `<choice>` inside `<get>` raises `Unexpected element`; logic must delegate to `direct:`.
3. **`{id}` lands in a header, body is empty** — `bean:x?method=findById` gets null if it reads the body directly; first run `<setBody><header>id</header></setBody>` (in MVC this becomes `@PathVariable`).
4. **`<onException>` must be inside `<route>`** — root-level is invalid; in MVC this maps to a Controller-level `@ExceptionHandler`.

Also: the `camel-xml-io-dsl` dependency is required; without it `<routes>` is silently ignored — the service starts with zero routes.

## Intentionally Left Out

- Custom `AggregationStrategy` for `aggregate`: xml-io binding differs from Java DSL (needs explicit bean refs); to avoid mixing syntax issues into migration demos, aggregation examples remain in `samples/camel-omnibus`.
- JMS / Kafka / SFTP: require external middleware and are on the "not black-box drivable" list in the behavior baseline; see the method in `parity/README.md`.
