#!/usr/bin/env python3
"""Scan any Camel project, inventory the Camel elements actually used, and compare coverage against the mapping table.

    python3 tools/camel_inventory.py --repo . --out .camel-migration/inventory.json

What it does:
  1. Extracts components, EIPs, data formats, expressions, and config items from Java / XML / YAML;
  2. Looks up each token in references/camel-mvc-mapping.json for its target and risk level;
  3. Lists tokens missing from the table as unmapped — both a to-do list for extending the table and the safety net for "general-purpose";
  4. Also extracts the route list (routeId + from URI) for the agent to write mapping.json.

Exit codes: 0 success; 2 unmapped elements exist (with --strict); 1 argument or file error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MAPPING = ROOT / "references" / "camel-mvc-mapping.json"

JAVA_GLOB = ("**/*.java",)
XML_GLOB = ("**/*.xml",)
YAML_GLOB = ("**/*.yaml", "**/*.yml")

# Entry methods that extract a component: the first word of the URI is the component name
URI_CALLS = (
    "from", "to", "toD", "toF", "wireTap", "enrich", "pollEnrich", "inOnly", "inOut",
    "requestBody", "requestBodyAndHeaders", "sendBody", "sendBodyAndHeaders",
    "asyncRequestBody", "asyncSendBody", "send", "request", "template",
)
URI_RE = re.compile(
    r"\b(?:" + "|".join(URI_CALLS) + r")\s*\(\s*\"([a-zA-Z][\w\-]*)", re.S
)
# For from("rest:get:/x"), the component is rest and the method is get
METHOD_CALL_RE = re.compile(r"\.([a-z][A-Za-z0-9_]*)\s*\(")
DATAFORMAT_RE = re.compile(r"\.(?:marshal|unmarshal)\s*\(\s*\)\s*\.\s*([a-z][A-Za-z0-9_]*)")
EXPRESSION_RE = re.compile(
    r"\b(simple|xpath|jsonpath|groovy|jexl|mvel|ognl|spel|constant|header|body|exchangeProperty|"
    r"variable|method|ref|date|i18n)\s*\("
)
ROUTE_ID_RE = re.compile(r"\.routeId\s*\(\s*\"([^\"]+)\"")
FROM_RE = re.compile(r"\bfrom\s*\(\s*\"([^\"]+)\"")

XML_URI_RE = re.compile(r"<(?:\w+:)?(?:from|to|toD|wireTap|enrich|pollEnrich)\s+uri=\"([a-zA-Z][\w\-]*):")
XML_EIP_RE = re.compile(
    r"<(?:\w+:)?(choice|when|otherwise|filter|split|aggregate|multicast|recipientList|"
    r"routingSlip|dynamicRouter|loadBalance|throttle|delay|loop|wireTap|enrich|pollEnrich|"
    r"idempotentConsumer|resequence|transacted|doTry|doCatch|doFinally|onException|"
    r"onCompletion|errorHandler|deadLetterChannel|marshal|unmarshal|convertBodyTo|"
    r"setHeader|setBody|removeHeader|removeHeaders|log|bean|process|validate|convertBody)\b"
)
XML_ROUTE_ID_RE = re.compile(r"<(?:\w+:)?route\s+id=\"([^\"]+)\"")

# Method names that are not Camel semantics; picking them up does not count as a miss
NOISE = {
    "to", "from", "toD", "toF", "inOnly", "inOut", "wireTap", "enrich", "pollEnrich",
    "createProducerTemplate", "requestBody", "requestBodyAndHeaders", "sendBody",
    "sendBodyAndHeaders", "asyncRequestBody", "asyncSendBody", "getEndpoint",
    "getProducerTemplate", "createConsumerTemplate", "multiply", "divide", "subtract",
    "configure", "toString", "equals", "hashCode", "getClass", "getContext", "setContext",
    "addRoutes", "getIn", "getOut", "getExchange", "getId", "setId", "getName", "setName",
    "size", "isEmpty", "add", "put", "get", "stream", "forEach", "valueOf", "of", "builder",
    "format", "append", "trim", "substring", "split", "replace", "replaceAll", "matches",
    "length", "charAt", "toString", "join", "copy", "clone", "compareTo", "iterator", "next",
    "hasNext", "getMessage", "getCause", "printStackTrace", "stackTrace", "info", "warn",
    "parseInt", "parseLong", "parseDouble", "parseBoolean", "valueOf", "values", "keySet",
    "entrySet", "comparing", "equalsIgnoreCase", "compareToIgnoreCase", "incrementAndGet",
    "decrementAndGet", "getAndIncrement", "contains", "containsKey", "containsValue",
    "putIfAbsent", "computeIfAbsent", "computeIfPresent", "removeIf", "forEachEntry",
    "debug", "error", "trace", "isDebugEnabled", "isInfoEnabled", "getLogger", "apply",
    "accept", "test", "run", "call", "andThen", "orElse", "orElseThrow", "map", "flatMap",
    "collect", "filter", "reduce", "distinct", "sorted", "limit", "skip", "peak", "count",
}

# Builder methods of restConfiguration / rest DSL: configuration, not misses
BUILDER = {
    "component", "bindingMode", "dataFormatProperty", "enableCORS", "apiContextPath",
    "apiProperty", "apiContextRouteId", "host", "port", "contextPath", "jsonDataFormat",
    "xmlDataFormat", "skipBindingOnErrorCode", "clientRequestValidation", "scheme",
    "useXForwardHeaders", "producerApiDoc", "consumerApiDoc", "inlineRoutes", "enableCors",
    "apiVendorExtension", "apiContextListing", "queryParam", "type", "outType",
    "consumes", "produces", "path", "param", "responseMessage", "description", "deprecated",
    "param", "get", "post", "put", "delete", "patch", "head", "options", "endResponse",
}


def iter_files(repo: Path, globs: Iterable[str], ignore: Iterable[str],
               include_tests: bool = False) -> List[Path]:
    pats = [p for p in ignore if p]
    out: List[Path] = []
    for g in globs:
        for p in repo.glob(g):
            if not p.is_file():
                continue
            rel = p.relative_to(repo).as_posix()
            if any(part in rel for part in (".git/", "target/", "build/", "node_modules/")):
                continue
            if any(Path(rel).match(pat) for pat in pats):
                continue
            if not include_tests and "/src/test/" in f"/{rel}":
                continue
            out.append(p)
    return sorted(set(out))


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


class Inventory:
    def __init__(self, mapping: dict):
        self.entries = mapping["entries"]
        self.by_token: Dict[str, List[dict]] = OrderedDict()
        for e in self.entries:
            for t in e["tokens"]:
                self.by_token.setdefault(t, []).append(e)
        self.hits: Dict[Tuple[str, str], Dict] = OrderedDict()
        self.unmapped: List[dict] = []
        self.routes: List[dict] = []
        # Files whose parsing degraded (invalid XML, etc.). Degradation misses elements and must be surfaced explicitly, never silently
        self.degraded: List[dict] = []

    def hit(self, kind: str, token: str, file: str, line: int) -> None:
        cands = self.by_token.get(token) or []
        same = [e for e in cands if e["kind"] == kind]
        pick = (same or cands or [None])[0]
        if pick is None:
            self.unmapped.append({"kind": kind, "token": token, "file": file, "line": line})
            return
        kind = pick["kind"]  # trust the mapping table so .get() is not counted as an EIP
        key = (kind, token)
        if key in self.hits:
            h = self.hits[key]
            h["count"] += 1
            if file not in h["files"] and len(h["files"]) < 8:
                h["files"].append(file)
            return
        self.hits[key] = {
            "kind": kind, "token": token, "count": 1, "files": [file],
            "risk": pick["risk"], "spring": pick["spring"], "rule": pick["rule"],
            "camel": pick["camel"], "category": pick["category"],
        }

    def merge(self, other: "Inventory") -> None:
        """Merge staged results into this inventory (combining counts and file lists for the same token)."""
        for key, h in other.hits.items():
            if key in self.hits:
                cur = self.hits[key]
                cur["count"] += h["count"]
                for f in h["files"]:
                    if f not in cur["files"] and len(cur["files"]) < 8:
                        cur["files"].append(f)
            else:
                self.hits[key] = h
        self.unmapped.extend(other.unmapped)
        self.routes.extend(other.routes)
        self.degraded.extend(other.degraded)

    def to_json(self, repo: Path, scanned: dict) -> dict:
        usages = sorted(self.hits.values(), key=lambda h: (-h["count"], h["kind"], h["token"]))
        risk = Counter()
        for h in usages:
            risk[h["risk"]] += 1
        # Coverage is computed by kind: unmapped keeps every occurrence location, but one unknown element
        # appearing 50 times does not mean a 50x gap; otherwise repeated use would dilute or inflate coverage
        unmapped_kinds = {(u["kind"], u["token"]) for u in self.unmapped}
        denom = len(usages) + len(unmapped_kinds)
        return {
            "version": 1,
            "repo": repo.name,
            "scanned": scanned,
            "routes": self.routes,
            "usages": usages,
            "byRisk": {"A": risk["A"], "B": risk["B"], "C": risk["C"]},
            "unmapped": self.unmapped,
            "unmappedKinds": len(unmapped_kinds),
            "degraded": self.degraded,
            "coverage": round(1 - len(unmapped_kinds) / max(denom, 1), 3),
        }


def strip_java_comments(text: str) -> str:
    """Replace comments with whitespace (preserving newlines) so example code in comments is not counted as real usage."""
    out: List[str] = []
    i, n, state = 0, len(text), ""
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if not state:
            if c == "/" and nxt == "/":
                state, out, i = "line", out + ["  "], i + 2
            elif c == "/" and nxt == "*":
                state, out, i = "block", out + ["  "], i + 2
            elif c == '"':
                state, out, i = "str", out + [c], i + 1
            elif c == "'":
                state, out, i = "char", out + [c], i + 1
            else:
                out.append(c)
                i += 1
        elif state == "line":
            out.append("\n" if c == "\n" else " ")
            state = "" if c == "\n" else "line"
            i += 1
        elif state == "block":
            if c == "*" and nxt == "/":
                state, out, i = "", out + ["  "], i + 2
            else:
                out.append("\n" if c == "\n" else " ")
                i += 1
        else:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if (state == "str" and c == '"') or (state == "char" and c == "'"):
                state = ""
            i += 1
    return "".join(out)


def scan_java(inv: Inventory, path: Path, rel: str) -> None:
    raw = path.read_text(encoding="utf-8", errors="replace")
    if "import org.apache.camel" not in raw:
        return
    text = strip_java_comments(raw)

    for m in URI_RE.finditer(text):
        inv.hit("endpoint", m.group(1), rel, line_of(text, m.start()))

    for m in DATAFORMAT_RE.finditer(text):
        inv.hit("dataformat", m.group(1), rel, line_of(text, m.start()))

    for m in EXPRESSION_RE.finditer(text):
        inv.hit("expression", m.group(1), rel, line_of(text, m.start()))

    for m in METHOD_CALL_RE.finditer(text):
        name = m.group(1)
        if name in NOISE and name not in inv.by_token:
            continue
        if name in BUILDER:
            continue
        if any(name.startswith(p) for p in ("get", "set", "is", "add", "with", "on")) and name not in inv.by_token:
            continue
        inv.hit("eip", name, rel, line_of(text, m.start()))

    scan_routes(inv, text, rel)


HTTP_METHOD_RE = re.compile(r"\.(get|post|put|delete|patch|head|options)\s*\(\s*(?:\"([^\"]*)\")?\s*\)")
REST_START_RE = re.compile(r"\brest\s*\(\s*\"([^\"]*)\"")


def scan_routes(inv: Inventory, text: str, rel: str) -> None:
    """Extract the route list. Two forms: from(uri) and rest("/base").get("/sub")."""
    lines = text.splitlines()
    rest_base: Optional[str] = None
    pending_http: Optional[Tuple[str, str, int]] = None
    last_from: Optional[Tuple[str, int]] = None

    for i, line in enumerate(lines, 1):
        rm = REST_START_RE.search(line)
        if rm:
            rest_base = rm.group(1)
            pending_http = None

        hm = HTTP_METHOD_RE.search(line)
        if hm and rest_base is not None:
            sub = hm.group(2) or ""
            pending_http = (hm.group(1), rest_base.rstrip("/") + sub, i)

        fm = FROM_RE.search(line)
        if fm:
            rest_base = None
            pending_http = None
            last_from = (fm.group(1), i)

        rid = ROUTE_ID_RE.search(line)
        if not rid:
            continue
        name = rid.group(1)

        if pending_http:
            method, path, ln = pending_http
            inv.routes.append({"file": rel, "line": ln, "from": f"rest:{method}:{path}",
                               "component": "rest", "routeId": name, "httpMethod": method})
            pending_http = None
            last_from = None
        elif last_from and i - last_from[1] <= 2:
            uri, ln = last_from
            inv.routes.append({"file": rel, "line": ln, "from": uri,
                               "component": uri.split(":", 1)[0], "routeId": name})
            last_from = None

    # List from() routes without a routeId too (the agent needs to name them)
    named = {(r["file"], r["line"]) for r in inv.routes}
    for i, line in enumerate(lines, 1):
        fm = FROM_RE.search(line)
        if not fm or (rel, i) in named:
            continue
        uri = fm.group(1)
        if uri.split(":", 1)[0] in ("direct", "seda", "vm", "direct-vm"):
            continue
        inv.routes.append({"file": rel, "line": i, "from": uri,
                           "component": uri.split(":", 1)[0], "routeId": ""})


XML_EIP_TAGS = {
    "choice", "when", "otherwise", "filter", "split", "aggregate", "multicast", "recipientList",
    "routingSlip", "dynamicRouter", "loadBalance", "throttle", "delay", "loop", "wireTap",
    "enrich", "pollEnrich", "idempotentConsumer", "resequence", "transacted", "doTry", "doCatch",
    "doFinally", "onException", "onCompletion", "errorHandler", "deadLetterChannel", "marshal",
    "unmarshal", "convertBodyTo", "setHeader", "setBody", "setProperty", "removeHeader",
    "removeHeaders", "log", "bean", "process", "validate", "sample", "threads", "threadPool",
    "policy", "circuitBreaker", "claimCheck", "transform", "setExchangePattern",
}
XML_EXPR_TAGS = {"simple", "xpath", "jsonpath", "spel", "groovy", "jexl", "mvel", "ognl"}
XML_DATAFORMAT_TAGS = {"json", "jaxb", "xml", "csv", "protobuf", "avro", "soap", "gzipDeflater",
                       "string", "base64", "zip"}
XML_CONFIG_TAGS = {"camelContext", "routeContext", "routeContextRef", "restConfiguration",
                   "endpoint", "dataFormats", "routeTemplate"}
REST_VERBS = {"get", "post", "put", "delete", "patch", "head", "options"}
URI_TAGS = {"from", "to", "toD", "wireTap", "enrich", "pollEnrich", "inOnly", "inOut", "bean"}


def _local(name: str) -> str:
    """With expat's namespace_separator=" " names come as "{uri} local" or "uri local"."""
    return name.rsplit(" ", 1)[-1].rsplit("}", 1)[-1]


def _scan_xml_structure(inv: Inventory, text: str, rel: str) -> None:
    import xml.parsers.expat as expat

    parser = expat.ParserCreate(namespace_separator=" ")
    stack: List[Dict[str, Any]] = []

    def nearest(tag: str) -> Optional[Dict[str, Any]]:
        for node in reversed(stack):
            if node["tag"] == tag:
                return node
        return None

    def start(name: str, attrs: Dict[str, str]) -> None:
        tag = _local(name)
        node = {"tag": tag, "attrs": attrs, "line": parser.CurrentLineNumber}
        stack.append(node)
        try:
            _handle_start(inv, node, stack, nearest, rel)
        finally:
            pass

    def end(_name: str) -> None:
        if stack:
            stack.pop()

    def chars(data: str) -> None:
        # XML placeholders use {{...}}, exactly like the Java DSL
        for _ in re.finditer(r"\{\{[^}]+\}\}", data):
            inv.hit("config", "placeholder", rel, parser.CurrentLineNumber)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.Parse(text.encode("utf-8"), True)


def _handle_start(inv: Inventory, node: Dict[str, Any], stack: List[Dict[str, Any]],
                  nearest, rel: str) -> None:
    tag, attrs, line = node["tag"], node["attrs"], node["line"]
    parent = stack[-2]["tag"] if len(stack) > 1 else ""

    if tag in URI_TAGS and attrs.get("uri"):
        uri = attrs["uri"]
        if uri.startswith("{{"):
            inv.hit("config", "placeholder", rel, line)
        else:
            inv.hit("endpoint", uri.split(":", 1)[0], rel, line)
        if tag == "from":
            owner = nearest("route")
            inv.routes.append({
                "file": rel, "line": line, "from": uri,
                "component": uri.split(":", 1)[0],
                "routeId": (owner["attrs"].get("id", "") if owner else ""),
                "autoStartup": (owner["attrs"].get("autoStartup", "true").lower() != "false"
                                if owner else True),
            })

    if tag in XML_EIP_TAGS and not (tag in URI_TAGS and attrs.get("uri")):
        inv.hit("eip", tag, rel, line)

    if tag in XML_EXPR_TAGS:
        inv.hit("expression", tag, rel, line)

    if tag in XML_DATAFORMAT_TAGS and parent in ("marshal", "unmarshal", "dataFormats"):
        inv.hit("dataformat", tag, rel, line)

    if tag in XML_CONFIG_TAGS:
        inv.hit("config", tag, rel, line)
        if tag == "endpoint" and attrs.get("uri"):
            inv.hit("endpoint", attrs["uri"].split(":", 1)[0], rel, line)

    if tag == "rest":
        inv.hit("endpoint", "rest", rel, line)

    if tag in REST_VERBS and parent == "rest":
        rest = stack[-2]
        base = (rest["attrs"].get("path") or "").rstrip("/")
        sub = attrs.get("path") or ""
        route_id = attrs.get("id") or f"rest-{tag}-{(base + sub).strip('/') or 'root'}"
        inv.routes.append({
            "file": rel, "line": line,
            "from": f"{tag.upper()} {base}{sub}",
            "component": "rest", "routeId": route_id,
            "autoStartup": True,
        })


def _scan_xml_regex(inv: Inventory, text: str, rel: str) -> None:
    """Degraded path: extract elements with regex only. It is incomplete, so callers must record degraded."""
    for m in XML_URI_RE.finditer(text):
        inv.hit("endpoint", m.group(1), rel, line_of(text, m.start()))
    for m in XML_EIP_RE.finditer(text):
        inv.hit("eip", m.group(1), rel, line_of(text, m.start()))
    for m in XML_ROUTE_ID_RE.finditer(text):
        inv.routes.append({"file": rel, "line": line_of(text, m.start()),
                           "from": "", "component": "xml", "routeId": m.group(1)})


def scan_xml(inv: Inventory, path: Path, rel: str) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"<(?:\w+:)?(routes|camelContext|routeContext|rests|restConfiguration|routeTemplate)\b",
                     text):
        return
    # Parse into a staging inventory and merge only on success; otherwise an exception leaves partial results
    # and adding regex fallback afterwards records the same route twice
    stage = Inventory({"entries": inv.entries})
    try:
        _scan_xml_structure(stage, text, rel)
    except Exception as exc:
        inv.degraded.append({
            "file": rel,
            "reason": f"{type(exc).__name__}: {exc}"[:200],
            "fallback": "regex",
            "impact": "Structured parsing failed and fell back to regex; route from / rest verb / routeContext may be missed; "
                      "coverage is not reliable",
        })
        _scan_xml_regex(inv, text, rel)
        return
    inv.merge(stage)


def scan_yaml(inv: Inventory, path: Path, rel: str) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if "camel:" not in text:
        return
    for m in re.finditer(r"uri:\s*\"?([a-zA-Z][\w\-]*):", text):
        inv.hit("endpoint", m.group(1), rel, line_of(text, m.start()))
    for m in re.finditer(r"^\s*-?\s*(choice|filter|split|aggregate|multicast|recipientList|"
                         r"wireTap|enrich|pollEnrich|transacted|delay|throttle|loop):",
                         text, re.M):
        inv.hit("eip", m.group(1), rel, line_of(text, m.start()))


def render_markdown(data: dict) -> str:
    """Leave a committable coverage report in the repo so CI diffs reveal coverage changes."""
    s = data["scanned"]
    out: List[str] = []
    a = out.append
    a("# Camel Feature Coverage Report\n")
    a(f"> Generated by `tools/camel_inventory.py`; do not edit by hand. Project: `{data['repo']}`\n")
    a(f"Scanned {s['files']} files (java {s['java']} · xml {s['xml']} · yaml {s['yaml']}), "
      f"found **{len(data['routes'])}** routes and **{len(data['usages'])}** Camel elements, "
      f"mapping-table coverage **{data['coverage']:.0%}**.\n")
    a("| Risk | Count | Meaning |")
    a("|---|---|---|")
    a(f"| A | {data['byRisk']['A']} | Semantics map one-to-one; generate directly |")
    a(f"| B | {data['byRisk']['B']} | Semantic drift; confirm each item |")
    a(f"| C | {data['byRisk']['C']} | Do not force; add to the retention list |\n")

    a("## Route List\n")
    a("| routeId | Entry | Component | Source file:line |")
    a("|---|---|---|---|")
    for r in data["routes"]:
        a(f"| `{r['routeId'] or '(unnamed)'}` | `{r['from'] or '-'}` | {r['component']} | "
          f"`{r['file']}:{r.get('line', '')}` |")
    a("")

    a("## Element List\n")
    a("| Kind | Element | Risk | Spring target | Count | Files |")
    a("|---|---|---|---|---|---|")
    for u in sorted(data["usages"], key=lambda x: (x["kind"], x["token"])):
        files = ", ".join(Path(f).name for f in u["files"][:3])
        if len(u["files"]) > 3:
            files += ", ..."
        a(f"| {u['kind']} | `{u['token']}` | {u['risk']} | {u['spring']} | {u['count']} | {files} |")
    a("")

    if data["unmapped"]:
        a("## Mapping-Table Gaps\n")
        a("| Kind | Element | Location |")
        a("|---|---|---|")
        for u in data["unmapped"]:
            a(f"| {u['kind']} | `{u['token']}` | `{u['file']}:{u['line']}` |")
        a("")
    else:
        a("## Mapping-Table Gaps\n\nNone. Every recognized element resolves in `references/camel-mvc-mapping.json`.\n")

    if data.get("degraded"):
        a("## ⚠ Parsing Degraded (coverage unreliable)\n")
        a("| File | Reason | Impact |")
        a("|---|---|---|")
        for d in data["degraded"]:
            a(f"| `{d['file']}` | {d['reason']} | {d['impact']} |")
        a("")
    return "\n".join(out)


def render_console(inv: Inventory, data: dict) -> str:
    out: List[str] = []
    a = out.append
    s = data["scanned"]
    a(f"Scanned {s['files']} files (java {s['java']} · xml {s['xml']} · yaml {s['yaml']}), "
      f"found {len(data['routes'])} routes")
    a(f"Used {len(data['usages'])} Camel elements: A {data['byRisk']['A']} · "
      f"B {data['byRisk']['B']} · C {data['byRisk']['C']}, coverage {data['coverage']:.0%}")
    if data["routes"]:
        a("")
        a("Routes")
        for r in data["routes"]:
            a(f"  {r['routeId'] or '(no routeId)':24} {r['component']:10} {r['from'] or '-'}")
    risky = [h for h in data["usages"] if h["risk"] in ("B", "C")]
    if risky:
        a("")
        a("Needs manual confirmation / recommend retaining")
        for h in sorted(risky, key=lambda x: (x["risk"], -x["count"])):
            a(f"  [{h['risk']}] {h['token']:26} ×{h['count']:<3} → {h['spring']}")
    if data["unmapped"]:
        a("")
        a(f"Elements missing from the mapping table ({len(data['unmapped'])} occurrences / {data['unmappedKinds']} kinds — extend the table before converting)")
        for u in data["unmapped"][:40]:
            a(f"  [{u['kind']}] {u['token']:24} {u['file']}:{u['line']}")
        if len(data["unmapped"]) > 40:
            a(f"  ... and {len(data['unmapped']) - 40} more, see inventory.json")
    if data.get("degraded"):
        a("")
        a(f"[warn] {len(data['degraded'])} files degraded during parsing; coverage unreliable:")
        for d in data["degraded"]:
            a(f"  {d['file']}  {d['reason']}")
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Inventory the Camel elements used in a project and compute coverage against the mapping table")
    ap.add_argument("--repo", default=".", help="repository root")
    ap.add_argument("--mapping", default=str(DEFAULT_MAPPING), help="mapping table JSON")
    ap.add_argument("--out", default=".camel-migration/inventory.json", help="output path (relative to repo)")
    ap.add_argument("--ignore", action="append", default=[], help="path glob to ignore; repeatable")
    ap.add_argument("--strict", action="store_true",
                    help="exit with code 2 when unmapped elements or degraded files exist")
    ap.add_argument("--quiet", action="store_true", help="suppress the summary")
    ap.add_argument("--include-tests", action="store_true", help="also scan src/test (main sources only by default)")
    ap.add_argument("--markdown", default="", help="also write a Markdown coverage report (relative to repo)")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(f"Not a directory: {repo}", file=sys.stderr)
        return 1
    mapping_path = Path(args.mapping)
    if not mapping_path.is_absolute():
        mapping_path = (Path.cwd() / mapping_path).resolve()
    if not mapping_path.exists():
        print(f"Mapping table not found: {mapping_path}\nRun python3 tools/build_mapping_ref.py first", file=sys.stderr)
        return 1
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))

    inv = Inventory(mapping)
    java = iter_files(repo, JAVA_GLOB, args.ignore, args.include_tests)
    xml = iter_files(repo, XML_GLOB, args.ignore, args.include_tests)
    yaml = iter_files(repo, YAML_GLOB, args.ignore, args.include_tests)

    for p in java:
        scan_java(inv, p, p.relative_to(repo).as_posix())
    for p in xml:
        scan_xml(inv, p, p.relative_to(repo).as_posix())
    for p in yaml:
        scan_yaml(inv, p, p.relative_to(repo).as_posix())

    data = inv.to_json(repo, {"files": len(java) + len(xml) + len(yaml),
                              "java": len(java), "xml": len(xml), "yaml": len(yaml)})
    out = Path(args.out)
    if not out.is_absolute():
        out = repo / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    if args.markdown:
        md = Path(args.markdown)
        if not md.is_absolute():
            md = repo / md
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text(render_markdown(data), encoding="utf-8")

    if not args.quiet:
        print(render_console(inv, data))
        print(f"\nWritten to {out}")

    if args.strict and data.get("degraded"):
        print(f"\nExit code 2: {len(data['degraded'])} file(s) degraded during parsing ({', '.join(d['file'] for d in data['degraded'])}). "
              f"Structured parsing failed and only regex fallback remained; route / rest verb may be missed, "
              f"so unmapped = 0 does not mean clean. Fix the XML and rerun.", file=sys.stderr)
        return 2
    if args.strict and data["unmapped"]:
        print(f"\nExit code 2: {len(data['unmapped'])} occurrence(s) / {data['unmappedKinds']} kind(s) of elements are missing from the mapping table. "
              f"Add them to DATA in tools/build_mapping_ref.py and rerun.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
