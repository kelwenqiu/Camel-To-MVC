#!/usr/bin/env python3
"""Generate Spring MVC skeleton code from Camel DSL, turning mechanical work into a script.

    python3 tools/camel_scaffold.py --repo <camel project> --package com.acme.mvc \
        --out .camel-migration/scaffold

What it does (three tiers, aligned with the risk levels in references/camel-mvc-mapping.json):

  L1 skeleton tier (100% scripted)
      Package layout, @RestController/@RequestController, @RouteRef, method signatures and ordering,
      imports, constructor injection, route -> method call graph, mapping.json / review.json drafts.

  L2 deterministic mapping tier (script + rule table, ~77% of call sites)
      rest().get() -> @GetMapping; to("bean:x?method=m") -> x.m(...);
      to("direct:y") -> service method call; setHeader/setBody -> local variables;
      choice/when/otherwise -> if/else; doTry/doCatch/doFinally -> try/catch/finally;
      onException -> @ExceptionHandler; log -> log.info; marshal().json() -> ObjectMapper.

  L3 semantic tier (the script never guesses; always TODO + registration)
      aggregate / loadBalance / resequence / multicast / recipientList / wireTap /
      enrich / onCompletion / threads / throttle / transacted / idempotentConsumer /
      non-direct endpoints (jms/kafka/file/timer/quartz/sql/http) ...
      Every TODO carries the mapping-rule token, risk level, and target hint, and is recorded in scaffold.json.

Script generation != behavior parity. The output only guarantees "structurally correct, compiles, all semantic gaps explicit";
behavior parity can still only be proven by camel_parity.py's record/replay/diff.

Exit codes: 0 success; 1 bad arguments or files; 2 unmapped steps or degraded XML parsing.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from camel_inventory import DEFAULT_MAPPING, strip_java_comments  # noqa: E402

REST_VERBS = {"get", "post", "put", "delete", "patch", "head", "options"}

# DSL methods that open a block. .end() closes one level.
PUSH = {
    "choice", "when", "otherwise", "filter", "split", "multicast", "recipientList",
    "loop", "onCompletion", "doTry", "doCatch", "doFinally", "aggregate", "loadBalance",
    "resequence", "idempotentConsumer", "transacted", "threads", "throttle", "batch",
    "onException", "interceptFrom", "intercept", "saga", "circuitBreaker", "policy",
}
# These require popping a sibling container first; otherwise when/otherwise nest incorrectly
AUTO_POP = {
    "when": {"when", "otherwise"},
    "otherwise": {"when", "otherwise"},
    "doCatch": {"doTry", "doCatch"},
    "doFinally": {"doTry", "doCatch", "doFinally"},
}

CHAIN_START_RE = re.compile(
    r"(?<![\w.$])(restConfiguration|rest|onException|interceptFrom|intercept|from)\s*\("
)
IDENT_RE = re.compile(r"[A-Za-z_$][\w$]*")

EXCHANGE_CONST = {
    "Exchange.HTTP_RESPONSE_CODE": "CamelHttpResponseCode",
    "Exchange.HTTP_METHOD": "CamelHttpMethod",
    "Exchange.HTTP_PATH": "CamelHttpPath",
    "Exchange.HTTP_QUERY": "CamelHttpQuery",
    "Exchange.HTTP_URI": "CamelHttpUri",
    "Exchange.CONTENT_TYPE": "Content-Type",
    "Exchange.FILE_NAME": "CamelFileName",
    "Exchange.FILE_NAME_ONLY": "CamelFileNameOnly",
    "Exchange.REDELIVERY_COUNTER": "CamelRedeliveryCounter",
    "Exchange.REDELIVERY_EXHAUSTED": "CamelRedeliveryExhausted",
    "Exchange.EXCEPTION_CAUGHT": "CamelExceptionCaught",
}

XML_EXPR_TAGS = {"simple", "xpath", "jsonpath", "spel", "groovy", "jexl", "mvel", "ognl",
                 "constant", "header", "body", "exchangeProperty", "method", "ref", "tokenize"}
XML_DATAFORMAT_TAGS = {"json", "jaxb", "xml", "csv", "protobuf", "avro", "soap",
                       "gzipDeflater", "string", "base64", "zip", "yaml", "jackson"}
XML_BLOCK_TAGS = {"choice", "when", "otherwise", "filter", "split", "aggregate", "multicast",
                  "recipientList", "routingSlip", "dynamicRouter", "loadBalance", "throttle",
                  "loop", "onCompletion", "doTry", "doCatch", "doFinally", "transacted",
                  "idempotentConsumer", "resequence", "batch", "onException", "saga",
                  "circuitBreaker", "policy", "threads", "interceptFrom", "intercept"}

# Camel internal headers that must not leak as HTTP response headers
CAMEL_INTERNAL_PREFIX = "Camel"


# --------------------------------------------------------------------------
# Utilities
# --------------------------------------------------------------------------
def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def unquote(s: str) -> str:
    """Return the value of a Java string literal; concatenations like "a" + "b" are joined first."""
    s = s.strip()
    # Long URIs in source are often split as "..." + "..."; without normalization the value includes stray ` + "` fragments
    parts = [p.strip() for p in re.split(r'"\s*\+\s*"', s)]
    if len(parts) > 1:
        s = '"' + "".join(
            (p[1:-1] if len(p) >= 2 and p[0] == '"' and p[-1] == '"' else p)
            for p in parts
        ) + '"'
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return s


def jstr(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def lower_camel(s: str) -> str:
    parts = re.split(r"[^A-Za-z0-9]+", s)
    parts = [p for p in parts if p]
    if not parts:
        return "unnamed"
    head = parts[0]
    head = head[0].lower() + head[1:] if head else head
    return head + "".join(p[0].upper() + p[1:] for p in parts[1:])


def upper_camel(s: str) -> str:
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", s) if p]
    if not parts:
        return "Unnamed"
    return "".join(p[0].upper() + p[1:] for p in parts)


def sanitize_ident(name: str) -> str:
    ident = lower_camel(name)
    if not ident or not (ident[0].isalpha() or ident[0] == "_"):
        ident = "h" + ident
    if ident in {"class", "new", "return", "if", "else", "for", "while", "try", "catch",
                 "finally", "switch", "case", "default", "public", "private", "protected",
                 "static", "void", "int", "long", "boolean", "double", "float", "char",
                 "byte", "short", "null", "true", "false", "this", "super", "package",
                 "import", "interface", "enum", "extends", "implements", "throws", "throw",
                 "do", "break", "continue", "instanceof", "native", "synchronized",
                 "transient", "volatile", "abstract", "final", "assert", "const", "goto"}:
        ident = ident + "Value"
    return ident


def mask_strings(text: str) -> str:
    """Replace string/char literal contents with equal-length spaces so indices stay stable for safe structural scanning."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    out[j] = " "
                    if j + 1 < n:
                        out[j + 1] = " "
                    j += 2
                    continue
                if text[j] == '"':
                    break
                if text[j] != "\n":
                    out[j] = " "
                j += 1
            i = j + 1
            continue
        if c == "'":
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    out[j] = " "
                    if j + 1 < n:
                        out[j + 1] = " "
                    j += 2
                    continue
                if text[j] == "'":
                    break
                if text[j] != "\n":
                    out[j] = " "
                j += 1
            i = j + 1
            continue
        i += 1
    return "".join(out)


def read_balanced(text: str, i: int) -> Tuple[str, int]:
    """i points at '(' / '[' / '{'. Returns (text inside brackets, index after the matching closing bracket)."""
    if i >= len(text) or text[i] not in "([{":
        raise ValueError("read_balanced: position is not an opening bracket")
    depth = 0
    out: List[str] = []
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    break
                j += 1
            out.append(text[i:j + 1])
            i = j + 1
            continue
        if c == "'":
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "'":
                    break
                j += 1
            out.append(text[i:j + 1])
            i = j + 1
            continue
        if c in "([{":
            depth += 1
            if depth > 1:
                out.append(c)
            i += 1
            continue
        if c in ")]}":
            depth -= 1
            if depth == 0:
                return "".join(out), i + 1
            out.append(c)
            i += 1
            continue
        out.append(c)
        i += 1
    raise ValueError("read_balanced: unclosed bracket")


def split_args(s: str) -> List[str]:
    s = s.strip()
    if not s:
        return []
    parts: List[str] = []
    cur: List[str] = []
    depth = 0
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == '"':
            j = i + 1
            while j < n:
                if s[j] == "\\":
                    j += 2
                    continue
                if s[j] == '"':
                    break
                j += 1
            cur.append(s[i:j + 1])
            i = j + 1
            continue
        if c == "'":
            j = i + 1
            while j < n:
                if s[j] == "\\":
                    j += 2
                    continue
                if s[j] == "'":
                    break
                j += 1
            cur.append(s[i:j + 1])
            i = j + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    parts.append("".join(cur).strip())
    return [p for p in parts if p != ""]


# --------------------------------------------------------------------------
# IR
# --------------------------------------------------------------------------
@dataclass
class Step:
    name: str
    args: List[str]
    line: int
    children: List["Step"] = field(default_factory=list)
    raw: str = ""

    def flat(self) -> List["Step"]:
        out = [self]
        for c in self.children:
            out.extend(c.flat())
        return out


@dataclass
class Route:
    route_id: str
    entry: str
    component: str
    steps: List[Step]
    file: str
    line: int
    source: str                       # java | xml
    http: Optional[Tuple[str, str]] = None   # (verb, path)
    body_type: str = ""
    consumes: str = ""
    produces: str = ""
    auto_startup: bool = True

    def all_steps(self) -> List[Step]:
        out: List[Step] = []
        for s in self.steps:
            out.extend(s.flat())
        return out


@dataclass
class GlobalChain:
    kind: str          # onException | restConfiguration | interceptFrom
    steps: List[Step]
    args: List[str]
    file: str
    line: int


@dataclass
class BeanMethod:
    name: str
    ret: str
    params: List[str]


@dataclass
class BeanInfo:
    bean_name: str
    class_name: str
    package: str
    imports: List[str]
    methods: Dict[str, BeanMethod]
    source: str


@dataclass
class ProcessorInfo:
    class_name: str
    package: str
    bean_name: str
    imports: List[str]
    body: str                 # Original process(Exchange) method body
    body_line: int
    source: str
    members: str = ""         # Original class-level constants/fields/helper methods (outside process)
    # Analysis results
    params: List[Tuple[str, str, str]] = field(default_factory=list)  # (type, name, source)
    write_body: bool = False
    write_headers: List[str] = field(default_factory=list)
    unresolved: List[str] = field(default_factory=list)
    method_name: str = ""
    ret_type: str = "void"
    param_rename: Dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------
# Mapping rules
# --------------------------------------------------------------------------
class Rules:
    def __init__(self, mapping: dict):
        self.entries = mapping["entries"]
        self.by_token: Dict[str, List[dict]] = {}
        for e in self.entries:
            for t in e["tokens"]:
                self.by_token.setdefault(t, []).append(e)

    def lookup(self, token: str, kind: Optional[str] = None) -> Optional[dict]:
        cands = self.by_token.get(token) or []
        if not cands:
            return None
        if kind:
            same = [e for e in cands if e["kind"] == kind]
            if same:
                return same[0]
        return cands[0]

    def token_of(self, entry: dict) -> str:
        return entry["tokens"][0] if entry.get("tokens") else ""


# --------------------------------------------------------------------------
# Java DSL parsing
# --------------------------------------------------------------------------
@dataclass
class Chain:
    name: str
    args: List[str]
    steps: List[Step]
    line: int


def scan_java_chains(text: str) -> List[Chain]:
    masked = mask_strings(text)
    chains: List[Chain] = []
    n = len(text)
    for m in CHAIN_START_RE.finditer(masked):
        name = m.group(1)
        popen = m.end() - 1
        try:
            argstr, i = read_balanced(text, popen)
        except ValueError:
            continue
        args = split_args(argstr)
        line = line_of(text, m.start())
        steps: List[Step] = []
        while True:
            j = i
            while j < n and masked[j] in " \t\r\n":
                j += 1
            if j < n and masked[j] == ".":
                mm = IDENT_RE.match(masked, j + 1)
                if not mm:
                    break
                sname = mm.group(0)
                p = mm.end()
                while p < n and masked[p] in " \t\r\n":
                    p += 1
                if p < n and masked[p] == "(":
                    try:
                        sargs, i = read_balanced(text, p)
                    except ValueError:
                        break
                    sargs_list = split_args(sargs)
                else:
                    sargs_list = []
                    i = p
                steps.append(Step(sname, sargs_list, line_of(text, j),
                                  raw=text[j:i].strip()))
                continue
            if j < n and masked[j] == ";":
                i = j + 1
                break
            break
        chains.append(Chain(name, args, steps, line))
    return chains


DATAFORMAT_METHODS = {"json", "jaxb", "xml", "csv", "base64", "gzipDeflater", "string",
                      "zip", "protobuf", "avro", "soap", "yaml", "jackson"}


def fold_dataformat(steps: List[Step]) -> List[Step]:
    """Fold .marshal().json() into one step: marshal's args carry the data format name.

    In the Java DSL, marshal/unmarshal take no arguments; the data format is the next method call,
    which parses as a separate sibling step. Without folding, two independent TODOs are generated, masking the real semantics.
    """
    out: List[Step] = []
    i = 0
    while i < len(steps):
        st = steps[i]
        if st.name in ("marshal", "unmarshal") and not st.args \
                and i + 1 < len(steps) and steps[i + 1].name in DATAFORMAT_METHODS:
            nxt = steps[i + 1]
            merged = Step(st.name, [nxt.name], st.line, raw=f"{st.raw}{nxt.raw}")
            out.append(merged)
            i += 2
            continue
        out.append(st)
        i += 1
    return out


def group_try_family(steps: List[Step]) -> List[Step]:
    """Group sibling doTry / doCatch / doFinally steps as children of doTry.

    In the Java DSL these are sibling chain calls (closed by .end()), so they do not parse as parent/child.
    Without grouping, the generated code has a bare try or an orphan catch and does not compile.
    """
    out: List[Step] = []
    i = 0
    while i < len(steps):
        st = steps[i]
        if st.name != "doTry":
            out.append(st)
            i += 1
            continue
        node = Step("doTry", st.args, st.line, children=[], raw=st.raw)
        i += 1
        while i < len(steps) and steps[i].name not in ("doCatch", "doFinally"):
            node.children.append(steps[i])
            i += 1
        while i < len(steps) and steps[i].name in ("doCatch", "doFinally"):
            c = steps[i]
            node.children.append(Step(c.name, c.args, c.line, children=[], raw=c.raw))
            i += 1
            while i < len(steps) and steps[i].name not in ("doCatch", "doFinally"):
                node.children[-1].children.append(steps[i])
                i += 1
        out.append(node)
    return out


def build_java_tree(steps: List[Step]) -> List[Step]:
    steps = group_try_family(fold_dataformat(steps))
    root: List[Step] = []
    stack: List[Tuple[str, List[Step]]] = [("", root)]
    for st in steps:
        if st.name == "end":
            if len(stack) > 1:
                stack.pop()
            continue
        if st.name in PUSH:
            for pop_kind in AUTO_POP.get(st.name, set()):
                while len(stack) > 1 and stack[-1][0] in pop_kind:
                    stack.pop()
                    break
            node = Step(st.name, st.args, st.line, children=[], raw=st.raw)
            stack[-1][1].append(node)
            stack.append((st.name, node.children))
            continue
        stack[-1][1].append(st)
    return root


def parse_java_file(text: str, rel: str) -> Tuple[List[Route], List[GlobalChain]]:
    routes: List[Route] = []
    globals_: List[GlobalChain] = []
    for ch in scan_java_chains(text):
        if ch.name == "rest":
            base = unquote(ch.args[0]) if ch.args else ""
            groups: List[Dict[str, Any]] = []
            cur: Optional[Dict[str, Any]] = None
            for st in ch.steps:
                if st.name in REST_VERBS:
                    cur = {"verb": st.name, "sub": unquote(st.args[0]) if st.args else "",
                           "steps": [], "routeId": "", "type": "", "line": st.line}
                    groups.append(cur)
                elif cur is not None:
                    if st.name == "routeId" and st.args:
                        cur["routeId"] = unquote(st.args[0])
                    elif st.name == "type" and st.args:
                        cur["type"] = st.args[0].replace(".class", "").strip()
                    elif st.name in ("consumes", "produces") and st.args:
                        cur[st.name] = unquote(st.args[0])
                    else:
                        cur["steps"].append(st)
            for g in groups:
                path = base.rstrip("/") + g["sub"]
                rid = g["routeId"] or f"rest-{g['verb']}-{path.strip('/') or 'root'}"
                routes.append(Route(
                    route_id=rid, entry=f"{g['verb'].upper()} {path}", component="rest",
                    steps=build_java_tree(g["steps"]), file=rel, line=g["line"],
                    source="java", http=(g["verb"], path or "/"),
                    body_type=g["type"], consumes=g.get("consumes", ""),
                    produces=g.get("produces", ""),
                ))
        elif ch.name == "from":
            uri = unquote(ch.args[0]) if ch.args else ""
            rid = ""
            body_type = ""
            kept: List[Step] = []
            for st in ch.steps:
                if st.name == "routeId" and st.args:
                    rid = unquote(st.args[0])
                elif st.name == "type" and st.args:
                    body_type = st.args[0].replace(".class", "").strip()
                elif st.name == "autoStartup" and st.args:
                    pass
                else:
                    kept.append(st)
            uri = uri.strip().strip('"')
            comp = uri.split(":", 1)[0] if ":" in uri else "unknown"
            http = None
            if comp == "rest":
                # form: from("rest:get:/orders/{id}")
                m = re.match(r"rest:([a-z]+):(.*)$", uri)
                if m:
                    http = (m.group(1), m.group(2) or "/")
                    comp = "rest"
            routes.append(Route(
                route_id=rid or sanitize_ident(uri), entry=uri, component=comp,
                steps=build_java_tree(kept), file=rel, line=ch.line, source="java",
                http=http, body_type=body_type,
            ))
        elif ch.name == "onException":
            globals_.append(GlobalChain("onException", build_java_tree(ch.steps),
                                        ch.args, rel, ch.line))
        elif ch.name in ("restConfiguration", "interceptFrom", "intercept"):
            globals_.append(GlobalChain(ch.name, build_java_tree(ch.steps),
                                        ch.args, rel, ch.line))
    return routes, globals_


# --------------------------------------------------------------------------
# XML DSL parsing
# --------------------------------------------------------------------------
@dataclass
class XNode:
    tag: str
    attrs: Dict[str, str]
    line: int
    text: str = ""
    children: List["XNode"] = field(default_factory=list)


def parse_xml_tree(text: str) -> XNode:
    import xml.parsers.expat as expat

    parser = expat.ParserCreate(namespace_separator=" ")
    root = XNode("#root", {}, 0)
    stack: List[XNode] = [root]

    def local(name: str) -> str:
        return name.rsplit(" ", 1)[-1].rsplit("}", 1)[-1]

    def start(name, attrs):
        node = XNode(local(name), dict(attrs), parser.CurrentLineNumber)
        stack[-1].children.append(node)
        stack.append(node)

    def end(_name):
        if len(stack) > 1:
            stack.pop()

    def chars(data):
        stack[-1].text += data

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.Parse(text.encode("utf-8"), True)
    return root


def fqcn_to_class(t: str) -> str:
    t = t.strip()
    if not t:
        return "Object.class"
    simple = t.rsplit(".", 1)[-1]
    return f"{simple}.class"


def xml_child_expr(node: XNode) -> str:
    """Normalize <setBody><header>id</header></setBody> into a header("id") expression."""
    if not node.children:
        txt = node.text.strip()
        if not txt:
            return ""
        return f"constant({jstr(txt)})"
    child = node.children[0]
    tag, txt = child.tag, child.text.strip()
    if tag == "constant":
        if re.fullmatch(r"-?\d+(\.\d+)?|true|false|null", txt):
            return f"constant({txt})"
        return f"constant({jstr(txt)})"
    if tag in XML_EXPR_TAGS:
        if tag in ("header", "body", "exchangeProperty", "method", "ref", "tokenize"):
            return f'{tag}({jstr(txt)})'
        return f"{tag}({jstr(txt)})"
    if tag in XML_DATAFORMAT_TAGS:
        return f"{tag}()"
    return f"{tag}({jstr(txt)})"


def xml_step(node: XNode) -> Optional[Step]:
    tag, a = node.tag, node.attrs
    if tag == "from":
        return None
    if tag in ("to", "toD", "wireTap", "enrich", "pollEnrich", "inOnly", "inOut"):
        return Step(tag, [jstr(a.get("uri", ""))], node.line)
    if tag == "bean":
        uri = "bean:" + a.get("ref", "")
        if a.get("method"):
            uri += "?method=" + a["method"]
        return Step("to", [jstr(uri)], node.line)
    if tag == "process":
        ref = a.get("ref", "")
        return Step("process", [f'ref("{ref}")'], node.line)
    if tag in ("setHeader", "setProperty"):
        return Step(tag, [jstr(a.get("name", "")), xml_child_expr(node)], node.line)
    if tag == "setBody":
        return Step("setBody", [xml_child_expr(node)], node.line)
    if tag in ("removeHeader", "removeHeaders"):
        return Step(tag, [jstr(a.get("header", a.get("pattern", "")))], node.line)
    if tag == "log":
        args = [jstr(a.get("message", ""))]
        if a.get("loggingLevel"):
            args = ["LoggingLevel." + a["loggingLevel"].upper()] + args
        return Step("log", args, node.line)
    if tag == "convertBodyTo":
        return Step("convertBodyTo", [fqcn_to_class(a.get("type", ""))], node.line)
    if tag in ("marshal", "unmarshal"):
        df = ""
        for c in node.children:
            if c.tag in XML_DATAFORMAT_TAGS:
                df = c.tag
                break
        return Step(tag, [f"{df}()" if df else ""], node.line)
    if tag in ("when", "filter", "split", "validate", "loop", "throttle", "delay"):
        return Step(tag, [xml_child_expr(node)] if node.children or node.text.strip() else [],
                    node.line)
    if tag in ("onException", "doCatch"):
        exc = ""
        for c in node.children:
            if c.tag == "exception":
                exc = c.text.strip()
                break
        return Step(tag, [fqcn_to_class(exc)] if exc else [], node.line)
    if tag == "handled":
        return Step("handled", [xml_child_expr(node) or "constant(true)"], node.line)
    if tag in ("idempotentConsumer", "aggregate", "resequence", "loadBalance", "multicast"):
        return Step(tag, [xml_child_expr(node)] if node.children else [], node.line)
    return Step(tag, [], node.line)


def build_xml_steps(nodes: List[XNode]) -> List[Step]:
    out: List[Step] = []
    for node in nodes:
        st = xml_step(node)
        if st is None:
            continue
        if node.tag in XML_BLOCK_TAGS:
            st.children = build_xml_steps(node.children)
        out.append(st)
    return out


def parse_xml_file(text: str, rel: str) -> Tuple[List[Route], List[GlobalChain]]:
    root = parse_xml_tree(text)
    routes: List[Route] = []
    globals_: List[GlobalChain] = []

    def walk(node: XNode) -> None:
        for child in node.children:
            if child.tag == "route":
                frm = next((c for c in child.children if c.tag == "from"), None)
                uri = (frm.attrs.get("uri", "") if frm else "").strip().strip('"')
                rid = child.attrs.get("id", "")
                auto = child.attrs.get("autoStartup", "true").lower() != "false"
                steps = build_xml_steps([c for c in child.children if c.tag != "from"])
                routes.append(Route(
                    route_id=rid or sanitize_ident(uri or "route"),
                    entry=uri, component=uri.split(":", 1)[0] if ":" in uri else "unknown",
                    steps=steps, file=rel, line=child.line, source="xml",
                    auto_startup=auto,
                ))
            elif child.tag == "rest":
                base = (child.attrs.get("path") or "").rstrip("/")
                for verb in child.children:
                    if verb.tag not in REST_VERBS:
                        continue
                    sub = verb.attrs.get("path") or ""
                    path = base + sub
                    rid = verb.attrs.get("id") or f"rest-{verb.tag}-{path.strip('/') or 'root'}"
                    routes.append(Route(
                        route_id=rid, entry=f"{verb.tag.upper()} {path}", component="rest",
                        steps=build_xml_steps(verb.children), file=rel, line=verb.line,
                        source="xml", http=(verb.tag, path or "/"),
                        body_type=(verb.attrs.get("type") or "").rsplit(".", 1)[-1],
                        consumes=verb.attrs.get("consumes", child.attrs.get("consumes", "")),
                        produces=verb.attrs.get("produces", child.attrs.get("produces", "")),
                    ))
            elif child.tag == "onException":
                globals_.append(GlobalChain("onException", build_xml_steps(child.children),
                                            [], rel, child.line))
            elif child.tag == "restConfiguration":
                globals_.append(GlobalChain("restConfiguration", build_xml_steps(child.children),
                                            [], rel, child.line))
            else:
                walk(child)

    walk(root)
    return routes, globals_


# --------------------------------------------------------------------------
# Bean / Processor indexes
# --------------------------------------------------------------------------
CLASS_RE = re.compile(
    r"(?:@(?P<ann>Component|Service|Repository|Controller|RestController)\s*"
    r"(?:\(\s*(?P<name>[^)]*)\))?\s*)*"
    r"(?:public\s+)?(?:final\s+|abstract\s+)?class\s+(?P<cls>\w+)"
)
METHOD_RE = re.compile(
    r"public\s+(?:static\s+)?(?:final\s+)?(?P<ret>[\w.<>,\[\]\s?]+?)\s+"
    r"(?P<name>\w+)\s*\((?P<params>[^)]*)\)"
)
IMPORT_RE = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+)\s*;", re.M)
PACKAGE_RE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.M)


def parse_params(param_str: str) -> List[str]:
    out = []
    for p in split_args(param_str):
        p = re.sub(r"@\w+(?:\([^)]*\))?\s*", "", p).strip()
        if not p:
            continue
        parts = p.rsplit(" ", 1)
        out.append(parts[0].strip() if len(parts) == 2 else p)
    return out


def index_beans(repo: Path, files: List[Path]) -> Dict[str, BeanInfo]:
    beans: Dict[str, BeanInfo] = {}
    for p in files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        if "org.apache.camel" in raw and "RouteBuilder" in raw:
            continue
        text = strip_java_comments(raw)
        cm = CLASS_RE.search(text)
        if not cm:
            continue
        cls = cm.group("cls")
        ann = cm.group("ann") or ""
        name_attr = (cm.group("name") or "").strip()
        bean_name = unquote(name_attr) if name_attr else lower_camel(cls)
        pkg = (PACKAGE_RE.search(text) or [None, ""])[1] if PACKAGE_RE.search(text) else ""
        pm = PACKAGE_RE.search(text)
        pkg = pm.group(1) if pm else ""
        imports = IMPORT_RE.findall(text)
        methods: Dict[str, BeanMethod] = {}
        for mm in METHOD_RE.finditer(text):
            mname = mm.group("name")
            if mname == cls or mname in ("equals", "hashCode", "toString"):
                continue
            ret = " ".join(mm.group("ret").split())
            if ret in ("", "return"):
                continue
            methods[mname] = BeanMethod(mname, ret, parse_params(mm.group("params")))
        beans[bean_name] = BeanInfo(bean_name, cls, pkg, imports, methods,
                                    p.relative_to(repo).as_posix())
        beans.setdefault(lower_camel(cls), beans[bean_name])
        beans.setdefault(cls, beans[bean_name])
    return beans


def index_types(repo: Path, files: List[Path]) -> Dict[str, str]:
    """Simple class name -> fully qualified name. Used to add imports for casts / @RequestBody."""
    out: Dict[str, str] = {}
    for p in files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        pm = PACKAGE_RE.search(raw)
        cm = CLASS_RE.search(strip_java_comments(raw))
        if not pm or not cm:
            continue
        out.setdefault(cm.group("cls"), f"{pm.group(1)}.{cm.group('cls')}")
    return out


def extract_members(text: str, process_pos: int) -> str:
    """Extract class-level members outside process(Exchange): constants, fields, helper methods.

    Constants like private static final in a Processor may be referenced by the method body (OrderValidator.LIMIT);
    moving only the method body would fail to compile.
    """
    # Class body range: from the { of the class declaration to the last } in the file
    cm = CLASS_RE.search(text)
    if not cm:
        return ""
    try:
        cls_body, _ = read_balanced(text, text.index("{", cm.end() - 1))
    except (ValueError, IndexError):
        return ""
    # Remove the process method itself
    out: List[str] = []
    i = 0
    while i < len(cls_body):
        m = re.compile(r"\bpublic\s+void\s+process\s*\(").search(cls_body, i)
        if not m:
            out.append(cls_body[i:])
            break
        out.append(cls_body[i:m.start()])
        brace = cls_body.find("{", m.end())
        if brace == -1:
            break
        try:
            _, nxt = read_balanced(cls_body, brace)
        except ValueError:
            break
        i = nxt
    cleaned = "".join(out)
    # The Processor interface no longer exists; @Override / @SuppressWarnings would fail to compile
    cleaned = re.sub(r"^\s*@Override\s*\n", "", cleaned, flags=re.M)
    cleaned = re.sub(r"^\s*@SuppressWarnings\s*\([^)]*\)\s*\n", "", cleaned, flags=re.M)
    return cleaned.strip("\n")


PROCESS_METHOD_RE = re.compile(
    r"public\s+void\s+process\s*\(\s*(?:final\s+)?Exchange\s+(\w+)\s*\)\s*(?:throws\s+[\w.,\s]+)?\{"
)


def index_processors(repo: Path, files: List[Path]) -> Dict[str, ProcessorInfo]:
    out: Dict[str, ProcessorInfo] = {}
    for p in files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        if "implements Processor" not in raw and "org.apache.camel.Processor" not in raw:
            continue
        text = strip_java_comments(raw)
        cm = CLASS_RE.search(text)
        pm = PROCESS_METHOD_RE.search(text)
        if not cm or not pm:
            continue
        cls = cm.group("cls")
        name_attr = (cm.group("name") or "").strip()
        bean_name = unquote(name_attr) if name_attr else lower_camel(cls)
        pkg_m = PACKAGE_RE.search(text)
        pkg = pkg_m.group(1) if pkg_m else ""
        # Extract the process method body: from after { to the matching }
        try:
            body, _ = read_balanced(text, pm.end() - 1)
        except ValueError:
            body = ""
        info = ProcessorInfo(
            class_name=cls, package=pkg, bean_name=bean_name,
            imports=IMPORT_RE.findall(text), body=body,
            body_line=line_of(text, pm.start()),
            source=p.relative_to(repo).as_posix(),
            members=extract_members(text, pm.start()),
        )
        analyze_processor(info)
        out[cls] = info
        out.setdefault(bean_name, info)
        out.setdefault(lower_camel(cls), info)
    return out


EX_IN_BODY = re.compile(r"(\w+)\.getIn\(\)\.getBody\(\s*([^)]*?)\s*\)")
EX_IN_BODY_NC = re.compile(r"(\w+)\.getIn\(\)\.getBody\(\s*\)")
EX_IN_HEADER = re.compile(r"(\w+)\.getIn\(\)\.getHeader\(\s*([^)]*?)\s*\)")
EX_IN_SETBODY = re.compile(r"(\w+)\.getIn\(\)\.setBody\(")
EX_IN_SETHEADER = re.compile(r"(\w+)\.getIn\(\)\.setHeader\(")


def analyze_processor(info: ProcessorInfo) -> None:
    body = info.body
    ex = "exchange"
    m = PROCESS_METHOD_RE.search("public void process(Exchange exchange) {")
    # Parameter list: body / header reads
    params: List[Tuple[str, str, str]] = []
    seen = set()

    for mm in EX_IN_BODY.finditer(body):
        arg = mm.group(2).strip()
        typ = arg.replace(".class", "").strip() if arg else "Object"
        if typ.endswith(")"):
            typ = "Object"
        if "body" not in seen:
            params.append((typ, "body", "getBody"))
            seen.add("body")
    if "body" not in seen and EX_IN_BODY_NC.search(body):
        params.append(("Object", "body", "getBody"))
        seen.add("body")

    for mm in EX_IN_HEADER.finditer(body):
        args = split_args(mm.group(2))
        if not args:
            continue
        hname = unquote(args[0])
        typ = args[1].replace(".class", "").strip() if len(args) > 1 else "Object"
        pname = sanitize_ident(hname)
        if pname in seen:
            continue
        params.append((typ, pname, f'getHeader("{hname}")'))
        seen.add(pname)

    # Parameter names must not collide with local variables in the body, or rewriting yields `Object id = id;`
    local_vars = set(re.findall(r"\b(?:final\s+)?[\w.<>,\[\]\s]+?\s+(\w+)\s*=",
                                body))
    local_vars |= set(re.findall(r"for\s*\(\s*(?:final\s+)?[\w.<>,\[\]\s]+?\s+(\w+)\s*:",
                                 body))
    renamed: List[Tuple[str, str, str]] = []
    taken = set()
    for typ, name, src in params:
        new_name = name
        if new_name in local_vars or new_name in taken:
            base = new_name + "Param"
            new_name = base
            i = 2
            while new_name in local_vars or new_name in taken:
                new_name = f"{base}{i}"
                i += 1
        taken.add(new_name)
        if new_name != name:
            info.param_rename[name] = new_name
        renamed.append((typ, new_name, src))
    params = renamed

    info.params = params
    info.write_body = bool(EX_IN_SETBODY.search(body))
    headers: List[str] = []
    for mm in re.finditer(r"getIn\(\)\.setHeader\(\s*([^,)]+)", body):
        headers.append(unquote(mm.group(1)))
    info.write_headers = list(OrderedDict.fromkeys(headers))

    # Unsupported Exchange APIs
    unresolved = []
    for mm in re.finditer(r"\b(\w+)\.(getIn|getOut|getMessage|getProperty|setProperty|"
                          r"getContext|getExchangeId|getPattern|getException|getUnitOfWork)\b",
                          body):
        if mm.group(2) == "getIn":
            continue
        unresolved.append(f"{mm.group(1)}.{mm.group(2)}()")
    info.unresolved = list(OrderedDict.fromkeys(unresolved))

    base = re.sub(r"(Processor|Binder|Validator)$", "", info.class_name) or info.class_name
    info.method_name = lower_camel(base)
    if info.write_body and info.write_headers:
        info.ret_type = f"{info.class_name}Result"
    elif info.write_headers:
        info.ret_type = f"{info.class_name}Result"
    elif info.write_body:
        info.ret_type = "Object"
    else:
        info.ret_type = "void"


def rewrite_processor_body(info: ProcessorInfo) -> Tuple[str, List[str]]:
    """Mechanically rewrite the process(Exchange) method body into a plain method body.

    Returns (new method body, list of statements that could not be rewritten).
    Approach: locate each call site matching "exchange.getIn().<op>(...)";
    read operations (getBody/getHeader) become parameter names; write operations (setBody/setHeader)
    replace the whole statement including the leading `var.` and trailing `;`.
    Any unsupported Exchange API statement is replaced by a TODO that throws — logic is never silently dropped.
    """
    body = info.body
    out: List[str] = []
    unresolved: List[str] = []
    use_result = info.ret_type.endswith("Result")

    CALL_RE = re.compile(
        r"(?:\b(?P<var>\w+)\s*\.\s*)?getIn\(\)\s*\.\s*"
        r"(?P<op>getBody|getHeader|setBody|setHeader)\s*\("
    )

    def read_expr(op: str, argstr: str) -> str:
        args = split_args(argstr)
        if op == "getBody":
            return "body"
        hname = unquote(args[0]) if args else ""
        orig = sanitize_ident(hname)
        return info.param_rename.get(orig, orig)

    def rewrite_expr(expr: str) -> str:
        """Replace read calls nested inside the expression recursively.

        In setHeader("orderId", "CSV-" + exchange.getIn().getHeader("CamelFileName"))
        the second argument is itself a read call; replacing only the outer call would miss it.
        """
        out: List[str] = []
        pos = 0
        while True:
            m = CALL_RE.search(expr, pos)
            if not m:
                out.append(expr[pos:])
                break
            out.append(expr[pos:m.start()])
            try:
                inner, nxt2 = read_balanced(expr, m.end() - 1)
            except ValueError:
                out.append(expr[m.start():])
                break
            out.append(read_expr(m.group("op"), inner))
            pos = nxt2
        return "".join(out)

    def write_stmt(op: str, argstr: str) -> Optional[str]:
        args = split_args(argstr)
        if op == "setBody":
            expr = rewrite_expr(argstr.strip())
            return f"result.body = {expr};" if use_result else f"return {expr};"
        if len(args) < 2:
            return None
        hname = unquote(args[0])
        expr = rewrite_expr(", ".join(args[1:]))
        if use_result:
            return f"result.{sanitize_ident(hname)} = {expr};"
        return f"headers.put({jstr(hname)}, {expr});"

    i, n = 0, len(body)
    while i < n:
        m = CALL_RE.search(body, i)
        if not m:
            mm = re.search(r"\b(?:\w+\.)?(getIn|getOut|getMessage|getProperty|"
                           r"setProperty|getContext|getExchangeId|getPattern|"
                           r"getException|getUnitOfWork)\b", body[i:])
            if not mm:
                out.append(body[i:])
                break
            stmt_start = i + mm.start()
            prev = max(body.rfind(";", 0, stmt_start), body.rfind("{", 0, stmt_start),
                       body.rfind("}", 0, stmt_start))
            stmt_start = prev + 1
            semi = body.find(";", i + mm.end())
            stmt_end = (semi + 1) if semi != -1 else n
            stmt = " ".join(body[stmt_start:stmt_end].split())
            unresolved.append(stmt)
            out.append(body[i:stmt_start])
            out.append(
                "        // TODO(L3) Unsupported Exchange API in Processor; the script never guesses semantics\n"
                f"        //      original statement: {stmt[:160]}\n"
                "        if (ScaffoldTodoException.enabled()) {\n"
                f"            throw new ScaffoldTodoException({jstr(info.class_name + ': ' + stmt[:80])});\n"
                "        }\n"
            )
            i = stmt_end
            continue

        op = m.group("op")
        var = m.group("var")
        is_write = op in ("setBody", "setHeader")

        # Call start: write operations consume the leading `var.` as well
        start = m.start()
        if is_write and var:
            start = m.start("var")
        out.append(body[i:start])

        try:
            argstr, nxt = read_balanced(body, m.end() - 1)
        except ValueError:
            out.append(body[start:])
            break

        if not is_write:
            out.append(read_expr(op, argstr))
            i = nxt
            continue

        rep = write_stmt(op, argstr)
        if rep is None:
            unresolved.append(" ".join(body[start:nxt].split()))
            out.append(
                "if (ScaffoldTodoException.enabled()) { "
                f'throw new ScaffoldTodoException({jstr("setHeader has too few arguments")}); }}'
            )
            i = nxt
            continue
        # Consume the trailing semicolon only; do not swallow later content on the same line (more reads may follow)
        j = nxt
        while j < n and body[j] in " \t":
            j += 1
        if j < n and body[j] == ";":
            nxt = j + 1
        out.append(rep)
        i = nxt

    return "".join(out), unresolved


# --------------------------------------------------------------------------
# Code-generation context
# --------------------------------------------------------------------------
class Gen:
    def __init__(self, rules: Rules, beans: Dict[str, BeanInfo],
                 processors: Dict[str, ProcessorInfo],
                 types: Optional[Dict[str, str]] = None):
        self.rules = rules
        self.beans = beans
        self.processors = processors
        self.types = types or {}
        self.used_types: set = set()      # Simple class names referenced during generation
        self.todos: List[dict] = []
        self.unknown: List[dict] = []
        self.stats = Counter()
        self.notes: List[str] = []
        self.dry = False          # First pass only collects dependencies; no TODOs / stats
        self._route_index: Dict[str, Tuple[str, str]] = {}   # uri -> (class, method)
        self.self_class = ""      # Name of the class being generated, for self-call detection
        self.route_props: Dict[str, bool] = {}   # uri -> whether a props parameter is required

    # ---- TODO / stats ----
    def todo(self, route: Optional[Route], step: Step, reason: str,
             kind: Optional[str] = None, ind: str = "", token: Optional[str] = None) -> str:
        # token may override step.name: marshal(gzipDeflater) must be looked up as gzipDeflater,
        # otherwise the target hint would be the generic marshal semantics, masking real differences (compression level, line-ending policy)
        lookup = token or step.name
        entry = self.rules.lookup(lookup, kind)
        if entry is None:
            if not self.dry:
                self.unknown.append({"token": lookup, "file": route.file if route else "",
                                     "line": step.line,
                                     "routeId": route.route_id if route else ""})
            risk, spring, rule, camel = "?", "Not in the mapping table; add it to references/camel-mvc-mapping.json first", "", ""
        else:
            risk, spring, rule, camel = entry["risk"], entry["spring"], entry["rule"], entry["camel"]
        rid = route.route_id if route else "(global)"
        if not self.dry:
            self.todos.append({
            "routeId": rid,
            "step": step.name,
            "args": step.args,
            "file": route.file if route else "",
            "line": step.line,
            "ruleToken": self.rules.token_of(entry) if entry else step.name,
            "risk": risk,
            "spring": spring,
            "rule": rule,
                "camel": camel,
                "reason": reason,
            })
            self.stats["l3"] += 1
        arg_repr = ", ".join(step.args)[:120]
        lines = [
            f"// TODO(L3) [{lookup}] risk={risk}  original DSL: .{step.name}({arg_repr})",
            f"//   Target: {spring}",
            f"//   Rule: {rule}",
            f"//   Reason: {reason}",
            # Wrap in a runtime switch: a bare throw would make following statements unreachable at compile time,
            # breaking the skeleton. The switch is always true, so behavior still fails on the first replay.
            f"if (ScaffoldTodoException.enabled()) {{",
            f'    throw new ScaffoldTodoException({jstr(rid + ":" + step.name)});',
            f"}}",
        ]
        return "\n".join(ind + ln for ln in lines)

    def l2(self) -> None:
        if not self.dry:
            self.stats["l2"] += 1

    def note(self, msg: str) -> None:
        if msg not in self.notes:
            self.notes.append(msg)

    # ---- Expressions / predicates ----
    def predicate(self, expr: str) -> Optional[str]:
        e = " ".join(expr.split())
        m = re.fullmatch(r'body\(\)\.isNull\(\)', e)
        if m:
            return "body == null"
        m = re.fullmatch(r'body\(\)\.isNotNull\(\)', e)
        if m:
            return "body != null"
        m = re.fullmatch(r'body\(\)\.isEqualTo\((.+)\)', e)
        if m:
            return f"java.util.Objects.equals(body, {m.group(1)})"
        m = re.fullmatch(r'body\(\)\.isNotEqualTo\((.+)\)', e)
        if m:
            return f"!java.util.Objects.equals(body, {m.group(1)})"
        m = re.fullmatch(r'header\("([^"]+)"\)\.isNull\(\)', e)
        if m:
            return f"headers.get({jstr(m.group(1))}) == null"
        m = re.fullmatch(r'header\("([^"]+)"\)\.isNotNull\(\)', e)
        if m:
            return f"headers.get({jstr(m.group(1))}) != null"
        m = re.fullmatch(r'header\("([^"]+)"\)\.isEqualTo\((.+)\)', e)
        if m:
            return f"java.util.Objects.equals(headers.get({jstr(m.group(1))}), {m.group(2)})"
        m = re.fullmatch(r'header\("([^"]+)"\)\.isNotEqualTo\((.+)\)', e)
        if m:
            return f"!java.util.Objects.equals(headers.get({jstr(m.group(1))}), {m.group(2)})"
        m = re.fullmatch(r'constant\((.+)\)', e)
        if m:
            return f"java.util.Objects.equals(body, {m.group(1)})"
        return None

    def value_expr(self, expr: str) -> Optional[str]:
        e = " ".join(expr.split())
        m = re.fullmatch(r'constant\((.*)\)', e)
        if m:
            return m.group(1).strip()
        m = re.fullmatch(r'header\("([^"]+)"(?:,\s*([\w.]+)\.class)?\)', e)
        if m:
            return f"headers.get({jstr(m.group(1))})"
        m = re.fullmatch(r"body\(\)", e)
        if m:
            return "body"
        m = re.fullmatch(r'exchangeProperty\("([^"]+)"\)', e)
        if m:
            return f"props.get({jstr(m.group(1))})"
        return None

    def header_name(self, raw: str) -> Optional[str]:
        r = raw.strip()
        if r in EXCHANGE_CONST:
            return EXCHANGE_CONST[r]
        if r.startswith('"') and r.endswith('"'):
            return unquote(r)
        return None

    # ---- Single-step translation ----
    def step_lines(self, route: Route, step: Step, ctx: Dict[str, Any], ind: str) -> List[str]:
        n = step.name
        a = step.args

        if n in ("routeId", "routeDescription", "routeGroup", "autoStartup", "startupOrder",
                 "type", "consumes", "produces", "description", "id"):
            return []

        if n == "streamCaching":
            self.l2()
            return [f"{ind}// streamCaching(): no MVC equivalent; read as a stream on demand, and remove after confirming no side effects"]

        if n == "setHeader" and len(a) >= 2:
            hname = self.header_name(a[0])
            if hname is None:
                return [ind + self.todo(route, step, f"header name cannot be resolved statically: {a[0]}")]
            val = self.value_expr(a[1])
            if val is None:
                return [ind + self.todo(route, step, f"value expression requires manual translation: {a[1]}")]
            self.l2()
            return [f"{ind}headers.put({jstr(hname)}, {val});"]

        if n == "setProperty" and len(a) >= 2:
            pname = self.header_name(a[0])
            if pname is None:
                return [ind + self.todo(route, step, f"property name cannot be resolved statically: {a[0]}")]
            val = self.value_expr(a[1])
            if val is None:
                return [ind + self.todo(route, step, f"value expression requires manual translation: {a[1]}")]
            ctx["props"] = True
            self.l2()
            return [f"{ind}props.put({jstr(pname)}, {val});"]

        if n == "setBody" and a:
            val = self.value_expr(a[0])
            if val is None:
                return [ind + self.todo(route, step, f"value expression requires manual translation: {a[0]}")]
            self.l2()
            return [f"{ind}body = {val};"]

        if n in ("removeHeader", "removeHeaders") and a:
            pat = unquote(a[0])
            self.l2()
            if pat.endswith("*"):
                prefix = pat[:-1]
                return [f'{ind}headers.keySet().removeIf(k -> k.startsWith({jstr(prefix)}));']
            return [f"{ind}headers.remove({jstr(pat)});"]

        if n == "log" and a:
            level = "info"
            msg_arg = a[0]
            if len(a) >= 2 and a[0].startswith("LoggingLevel"):
                level = a[0].split(".")[-1].lower()
                msg_arg = a[1]
            msg = unquote(msg_arg)
            fmt, args, bad = self.render_log(msg)
            if bad:
                return [ind + self.todo(route, step, f"log template contains unsupported expression: {bad}")]
            self.l2()
            arglist = (", " + ", ".join(args)) if args else ""
            return [f'{ind}log.{level}({jstr(fmt)}{arglist});']

        if n == "convertBodyTo" and a:
            t = a[0].replace(".class", "").strip()
            if t in ("String", "java.lang.String"):
                self.l2()
                return [f"{ind}body = String.valueOf(body);"]
            return [ind + self.todo(route, step, f"conversion rule for target type {t} requires manual confirmation")]

        if n in ("marshal", "unmarshal"):
            # args[0] is the data format name: in Java it comes from fold_dataformat,
            # in XML it is normalized from child nodes by xml_step.
            df = a[0] if a else ""
            if n == "marshal":
                if df.startswith("json"):
                    self.l2()
                    ctx["objectMapper"] = True
                    return [f"{ind}body = ScaffoldJson.write(objectMapper, body);"]
                return [ind + self.todo(route, step,
                                        f"marshal data format {df or 'unrecognized'} requires manual mapping",
                                        kind="dataformat", token=df or None)]
            return [ind + self.todo(route, step,
                                    f"unmarshal({df or 'unrecognized'}) requires a target type, which the script cannot infer from the DSL",
                                    kind="dataformat", token=df or None)]

        if n in ("json", "jaxb", "xml", "csv", "base64", "gzipDeflater", "string", "zip",
                 "protobuf", "avro", "soap", "yaml") and not a:
            return [ind + self.todo(route, step, "data format step is not attached to marshal/unmarshal; "
                                             "confirm serialization direction and target type", kind="dataformat")]

        if n == "to" and len(a) == 1:
            uri = unquote(a[0])
            return self.to_lines(route, step, uri, ctx, ind)

        if n == "to" and len(a) > 1:
            return [ind + self.todo(route, step, "multi-target to() is equivalent to multicast; confirm serial/parallel execution and aggregation strategy")]

        if n == "process" and a:
            return self.process_lines(route, step, a[0], ctx, ind)

        if n == "choice":
            return self.choice_lines(route, step, ctx, ind)

        if n == "filter":
            cond = self.predicate(a[0]) if a else None
            if cond is None:
                return [ind + self.todo(route, step, f"filter condition requires manual translation: {a[0] if a else ''}")]
            self.l2()
            out = [f"{ind}if ({cond}) {{"]
            for c in step.children:
                out.extend(self.step_lines(route, c, ctx, ind + "    "))
            out.append(f"{ind}}}")
            return out

        if n in ("doTry", "doCatch", "doFinally"):
            return self.try_lines(route, step, ctx, ind)

        if n == "throwException" and a:
            return [ind + self.todo(route, step, "throwException requires confirmation of exception type and message")]

        if n == "handled":
            return []  # Handled by the onException generator

        # Everything else is L3
        return [ind + self.todo(route, step, "block-level / stateful EIP; choose an implementation based on business semantics")]

    # ---- to() ----
    def to_lines(self, route: Route, step: Step, uri: str, ctx: Dict[str, Any],
                 ind: str) -> List[str]:
        if uri.startswith("{{"):
            return [ind + self.todo(route, step, "endpoint URI is a placeholder; resolve configuration first")]
        comp = uri.split(":", 1)[0]
        rest = uri.split(":", 1)[1] if ":" in uri else ""

        if comp in ("direct", "direct-vm", "vm", "seda"):
            target = self._route_index.get(uri)
            if target is None:
                # direct exists in the mapping table; what is missing is the target route definition — a semantic gap.
                # Register the TODO using the direct rule rather than reporting "not in mapping table".
                entry = self.rules.lookup(comp, "endpoint")
                if entry is None:
                    return [ind + self.todo(route, step, f"no route found for {uri}; cannot generate the call")]
                if not self.dry:
                    self.todos.append({
                        "routeId": route.route_id, "step": f"to({comp})", "args": [uri],
                        "file": route.file, "line": step.line,
                        "ruleToken": self.rules.token_of(entry), "risk": entry["risk"],
                        "spring": entry["spring"], "rule": entry["rule"],
                        "camel": entry["camel"],
                        "reason": f"no route definition found for {uri}; cannot generate the call",
                    })
                    self.stats["l3"] += 1
                return [ind + ln for ln in (
                    f"// TODO(L3) [to:{comp}] risk={entry['risk']}  original DSL: .to(\"{uri}\")",
                    f"//   Target: {entry['spring']}",
                    f"//   Rule: {entry['rule']}",
                    f"//   Reason: no route definition found for {uri}; cannot generate the call",
                    "if (ScaffoldTodoException.enabled()) {",
                    f'    throw new ScaffoldTodoException({jstr(route.route_id + ":to:" + uri)});',
                    "}",
                )]
            cls, meth = target
            self.l2()
            # Whether the callee takes a props parameter depends on whether its own route uses setProperty
            need_props = self.route_props.get(uri, False)
            if need_props:
                # Pass null when the caller has no props parameter; the callee falls back to an empty map
                arg_tail = "body, headers, " + ("props" if ctx.get("props") else "null")
            else:
                arg_tail = "body, headers"
            if cls == self.self_class:
                call = f"{meth}({arg_tail})"
            else:
                ctx["deps"].add(cls)
                call = f"{lower_camel(cls)}.{meth}({arg_tail})"
            if comp == "seda":
                if not self.dry:
                    self.note("seda: async semantics lost — generated as a synchronous call; switch to @Async or a message queue")
                return [f"{ind}// TODO(L3) [seda] originally an async queue; generated as a synchronous call; switch to @Async / messaging",
                        f"{ind}body = {call};"]
            return [f"{ind}body = {call};"]

        if comp == "bean":
            m = re.match(r"([\w.\-]+)(?:\?(.*))?$", rest)
            if not m:
                return [ind + self.todo(route, step, f"cannot parse bean URI: {uri}")]
            bname = m.group(1)
            query = m.group(2) or ""
            method = ""
            for kv in query.split("&"):
                if kv.startswith("method="):
                    method = kv[len("method="):]
            bean = self.beans.get(bname)
            if bean is None:
                return [ind + self.todo(route, step, f"no definition found for bean `{bname}`; cannot infer the signature")]
            if not method:
                return [ind + self.todo(route, step, "bean URI does not specify a method; confirm which method to call")]
            bm = bean.methods.get(method)
            if bm is None:
                return [ind + self.todo(route, step, f"method `{method}` not found on `{bname}`")]
            ctx["bean_deps"][bname] = bean
            self.l2()
            if len(bm.params) == 0:
                call = f"{bname}.{method}()"
            elif len(bm.params) == 1:
                p = bm.params[0]
                if p not in ("Object", "java.lang.Object"):
                    self.used_types.add(p)
                cast = "" if p in ("Object", "java.lang.Object") else f"({p}) "
                call = f"{bname}.{method}({cast}body)"
            else:
                return [ind + self.todo(route, step,
                                        f"`{bname}.{method}` takes {len(bm.params)} parameters; body can only fill one")]
            if bm.ret in ("void",):
                return [f"{ind}{call};"]
            return [f"{ind}body = {call};"]

        # The mapping table is keyed by component name (file / http / jms / sql ...), not by the method name "to".
        # Looking up step.name="to" directly would falsely report unknown.
        entry = self.rules.lookup(comp, "endpoint")
        if entry is None:
            return [ind + self.todo(route, step, f"non-direct/bean endpoint ({comp}) requires an externally driven component")]
        if not self.dry:
            self.todos.append({
                "routeId": route.route_id, "step": f"to({comp})", "args": [uri],
                "file": route.file, "line": step.line,
                "ruleToken": self.rules.token_of(entry), "risk": entry["risk"],
                "spring": entry["spring"], "rule": entry["rule"], "camel": entry["camel"],
                "reason": f"non-direct/bean endpoint ({comp}) requires an externally driven component",
            })
            self.stats["l3"] += 1
        return [ind + ln for ln in (
            f"// TODO(L3) [to:{comp}] risk={entry['risk']}  original DSL: .to(\"{uri}\")",
            f"//   Target: {entry['spring']}",
            f"//   Rule: {entry['rule']}",
            f"//   Reason: non-direct/bean endpoint ({comp}) requires an externally driven component",
            "if (ScaffoldTodoException.enabled()) {",
            f'    throw new ScaffoldTodoException({jstr(route.route_id + ":to:" + comp)});',
            "}",
        )]

    # ---- process() ----
    def process_lines(self, route: Route, step: Step, arg: str, ctx: Dict[str, Any],
                      ind: str) -> List[str]:
        key = None
        m = re.fullmatch(r'new\s+(\w+)\s*\(\s*\)', arg.strip())
        if m:
            key = m.group(1)
        else:
            m = re.fullmatch(r'ref\(\s*"([^"]+)"\s*\)', arg.strip())
            if m:
                key = m.group(1)
            elif re.fullmatch(r"\w+", arg.strip()):
                key = arg.strip()
        if key is None:
            return [ind + self.todo(route, step, f"process argument cannot be resolved statically: {arg}")]
        proc = self.processors.get(key)
        if proc is None:
            return [ind + self.todo(route, step, f"source for Processor `{key}` not found; cannot generate Service")]
        svc = f"{proc.class_name}Service"
        ctx["proc_deps"][proc.class_name] = proc
        self.l2()
        return [f"{ind}body = {lower_camel(svc)}.apply(body, headers);"]

    def note_dry(self, msg: str) -> None:
        if not self.dry:
            self.note(msg)

    # ---- choice ----
    def choice_lines(self, route: Route, step: Step, ctx: Dict[str, Any],
                     ind: str) -> List[str]:
        out: List[str] = []
        first = True
        for child in step.children:
            if child.name == "when":
                cond = self.predicate(child.args[0]) if child.args else None
                if cond is None:
                    out.append(ind + self.todo(route, child,
                                               f"when condition requires manual translation: {child.args[0] if child.args else ''}"))
                    continue
                self.l2()
                kw = "if" if first else "} else if"
                out.append(f"{ind}{kw} ({cond}) {{")
                for c in child.children:
                    out.extend(self.step_lines(route, c, ctx, ind + "    "))
                first = False
            elif child.name == "otherwise":
                self.l2()
                if first:
                    out.append(f"{ind}{{")
                else:
                    out.append(f"{ind}}} else {{")
                for c in child.children:
                    out.extend(self.step_lines(route, c, ctx, ind + "    "))
                out.append(f"{ind}}}")
                return out
            else:
                out.extend(self.step_lines(route, child, ctx, ind))
        if not first:
            out.append(f"{ind}}}")
        return out

    # ---- doTry ----
    def try_lines(self, route: Route, step: Step, ctx: Dict[str, Any],
                  ind: str) -> List[str]:
        if step.name != "doTry":
            return [ind + self.todo(route, step, "doCatch/doFinally must be nested under doTry")]
        handlers = [c for c in step.children if c.name in ("doCatch", "doFinally")]
        if not handlers:
            # A bare try does not compile; a doTry without catch/finally is semantically invalid too
            return [ind + self.todo(route, step, "doTry has no doCatch/doFinally; cannot generate a valid try")]
        self.l2()
        out = [f"{ind}try {{"]
        for c in step.children:
            if c.name in ("doCatch", "doFinally"):
                continue
            out.extend(self.step_lines(route, c, ctx, ind + "    "))
        # Catch blocks must precede finally, and only one finally is allowed
        catches = [c for c in step.children if c.name == "doCatch"]
        finallies = [c for c in step.children if c.name == "doFinally"]
        for c in catches:
            exc = c.args[0].replace(".class", "").strip() if c.args else "Exception"
            out.append(f"{ind}}} catch ({exc} e) {{")
            for cc in c.children:
                out.extend(self.step_lines(route, cc, ctx, ind + "    "))
        if finallies:
            out.append(f"{ind}}} finally {{")
            for cc in finallies[0].children:
                out.extend(self.step_lines(route, cc, ctx, ind + "    "))
            if len(finallies) > 1:
                out.append(f"{ind}    // Multiple doFinally blocks merged into the first; confirm the rest manually")
        out.append(f"{ind}}}")
        return out

    # ---- log templates ----
    def render_log(self, msg: str) -> Tuple[str, List[str], str]:
        args: List[str] = []
        bad = ""

        def sub(m: re.Match) -> str:
            nonlocal bad
            tok = m.group(1).strip()
            if tok == "body":
                args.append("body")
                return "{}"
            if tok.startswith("header."):
                args.append(f"headers.get({jstr(tok[len('header.'):])})")
                return "{}"
            if tok.startswith("exchangeProperty."):
                args.append(f"props.get({jstr(tok[len('exchangeProperty.'):])})")
                return "{}"
            if tok == "exception.message":
                args.append("e.getMessage()")
                return "{}"
            bad = tok
            return tok

        fmt = re.sub(r"\$\{([^}]*)\}", sub, msg)
        return fmt, args, bad

    # ---- onException ----
    def advice_methods(self, chains: List[GlobalChain]) -> List[str]:
        out: List[str] = []
        for ch in chains:
            if ch.kind != "onException":
                continue
            exc = ch.args[0].replace(".class", "").strip() if ch.args else "Exception"
            handled = any(s.name == "handled" for s in ch.steps)
            if not handled:
                self.todos.append({
                    "routeId": "(global)", "step": "onException", "args": ch.args,
                    "file": ch.file, "line": ch.line, "ruleToken": "onException",
                    "risk": "B", "spring": "@ExceptionHandler / @ControllerAdvice",
                    "rule": "onException without handled(true) keeps throwing; semantics differ from @ExceptionHandler",
                    "camel": "onException(...)", "reason": "not handled(true); cannot map directly to @ExceptionHandler",
                })
                self.stats["l3"] += 1
                out.append(
                    f"    // TODO(L3) [onException] risk=B  original DSL: onException({exc}.class) without handled(true)\n"
                    f"    //   Target: @ExceptionHandler / @ControllerAdvice\n"
                    f"    //   Reason: without handled(true) the exception keeps propagating and cannot map directly to @ExceptionHandler\n"
                    f'    // if (ScaffoldTodoException.enabled()) throw new ScaffoldTodoException("onException:{exc}");'
                )
                continue
            lines: List[str] = []
            lines.append(f"    @ExceptionHandler({exc}.class)")
            lines.append(f"    public ResponseEntity<Object> on{exc}({exc} e) {{")
            lines.append("        Map<String, Object> headers = new HashMap<>();")
            lines.append("        Object body = null;")
            ctx = {"deps": set(), "bean_deps": {}, "proc_deps": {}, "props": False,
                   "objectMapper": False}
            fake = Route("(global)", "", "onException", ch.steps, ch.file, ch.line, "java")
            for s in ch.steps:
                if s.name == "handled":
                    continue
                if s.name == "setBody" and s.args and s.args[0].startswith("simple("):
                    tpl = unquote(s.args[0][len("simple("):-1])
                    expr = self.exception_template(tpl)
                    if expr is None:
                        lines.append("        " + self.todo(fake, s, f"exception message template requires manual translation: {tpl}"))
                    else:
                        self.l2()
                        lines.append(f"        body = {expr};")
                    continue
                if s.name == "log":
                    for ln in self.step_lines(fake, s, ctx, "        "):
                        lines.append(ln.replace("e.getMessage()", "e.getMessage()"))
                    continue
                lines.extend(self.step_lines(fake, s, ctx, "        "))
            lines.append("        return ScaffoldResponses.respond(headers, body);")
            lines.append("    }")
            self.l2()
            out.append("\n".join(lines))
        return out

    def exception_template(self, tpl: str) -> Optional[str]:
        """Turn simple("{\"error\":\"${exception.message}\"}") into string concatenation."""
        parts: List[str] = []
        pos = 0
        for m in re.finditer(r"\$\{([^}]*)\}", tpl):
            lit = tpl[pos:m.start()]
            if lit:
                parts.append(jstr(lit))
            tok = m.group(1).strip()
            if tok == "exception.message":
                parts.append("e.getMessage()")
            elif tok == "exception.class":
                parts.append("e.getClass().getName()")
            else:
                return None
            pos = m.end()
        tail = tpl[pos:]
        if tail:
            parts.append(jstr(tail))
        if not parts:
            return None
        return " + ".join(parts)


# --------------------------------------------------------------------------
# Output generation
# --------------------------------------------------------------------------
def method_name_for(route: Route) -> str:
    if route.route_id:
        return sanitize_ident(route.route_id)
    return sanitize_ident(route.entry)


def class_base_for(route: Route) -> str:
    stem = Path(route.file).stem
    base = re.sub(r"(Routes|Route)$", "", stem) or stem
    return upper_camel(base)


def target_kind(route: Route) -> str:
    if route.component == "rest" or route.http:
        return "controller"
    if route.component in ("direct", "direct-vm", "vm", "seda"):
        return "service"
    return "listener"


def route_uses_props(route: Route) -> bool:
    for s in route.all_steps():
        if s.name in ("setProperty",):
            return True
        if s.name == "exchangeProperty":
            return True
        for a in s.args:
            if "exchangeProperty" in a or "props.get" in a:
                return True
    return False


def build_route_index(routes: List[Route], class_of: Dict[int, str]) -> Dict[str, Tuple[str, str]]:
    idx: Dict[str, Tuple[str, str]] = {}
    for r in routes:
        if r.component in ("direct", "direct-vm", "vm", "seda") and r.entry:
            idx[r.entry] = (class_of[id(r)], method_name_for(r))
    return idx


def _collect_and_render(gen: Gen, routes: List[Route], self_class: str) -> Tuple[
        List[str], Dict[str, BeanInfo], Dict[str, ProcessorInfo], set, bool, List[List[str]]]:
    """Two passes: first dry-run to collect dependencies, then render for real (so fields are not left uninjected)."""
    def run(dry: bool):
        gen.dry = dry
        gen.self_class = self_class
        gen.used_types = set()
        bean_deps: Dict[str, BeanInfo] = {}
        proc_deps: Dict[str, ProcessorInfo] = {}
        svc_deps: set = set()
        need_mapper = False
        rendered: List[List[str]] = []
        for route in routes:
            ctx: Dict[str, Any] = {"deps": set(), "bean_deps": {}, "proc_deps": {},
                                   "props": route_uses_props(route), "objectMapper": False}
            lines: List[str] = []
            for st in route.steps:
                lines.extend(gen.step_lines(route, st, ctx, "        "))
            bean_deps.update(ctx["bean_deps"])
            proc_deps.update(ctx["proc_deps"])
            svc_deps |= ctx["deps"]
            need_mapper = need_mapper or ctx["objectMapper"]
            rendered.append(lines)
        return bean_deps, proc_deps, svc_deps, need_mapper, rendered

    run(True)
    return run(False)


def _fields_and_ctor(cls_name: str, bean_deps: Dict[str, BeanInfo],
                     proc_deps: Dict[str, ProcessorInfo], svc_deps: set,
                     need_mapper: bool, imports: set,
                     need_log: bool = False) -> Tuple[List[str], List[str]]:
    fields: List[str] = []
    ctor: List[str] = []
    if need_log:
        imports.add("org.slf4j.Logger")
        imports.add("org.slf4j.LoggerFactory")
        fields.append(f"    private static final Logger log = LoggerFactory.getLogger({cls_name}.class);")
    for bname, bean in sorted(bean_deps.items()):
        if bean.package:
            imports.add(f"{bean.package}.{bean.class_name}")
        for imp in bean.imports:
            if imp.startswith(("java.", "javax.", "jakarta.")):
                imports.add(imp)
        fields.append(f"    private final {bean.class_name} {bname};")
        ctor.append(f"{bean.class_name} {bname}")
    for cname, proc in sorted(proc_deps.items()):
        svc = f"{cname}Service"
        fields.append(f"    private final {svc} {lower_camel(svc)};")
        ctor.append(f"{svc} {lower_camel(svc)}")
    for svc in sorted(svc_deps):
        fields.append(f"    private final {svc} {lower_camel(svc)};")
        ctor.append(f"{svc} {lower_camel(svc)}")
    if need_mapper:
        imports.add("com.fasterxml.jackson.databind.ObjectMapper")
        fields.append("    private final ObjectMapper objectMapper;")
        ctor.append("ObjectMapper objectMapper")
    return fields, ctor


def emit_service(gen: Gen, cls_name: str, pkg: str, routes: List[Route]) -> str:
    imports = {
        "java.util.HashMap", "java.util.Map",
        "org.springframework.stereotype.Service",
        f"{pkg}.support.RouteRef", f"{pkg}.support.ScaffoldTodoException",
    }
    bean_deps, proc_deps, svc_deps, need_mapper, rendered = _collect_and_render(
        gen, routes, cls_name)
    for cname in proc_deps:
        imports.add(f"{pkg}.service.{cname}Service")
    for svc in svc_deps:
        imports.add(f"{pkg}.service.{svc}")
    if need_mapper:
        imports.add(f"{pkg}.support.ScaffoldJson")
    need_log = any(re.search(r"\blog\.(info|warn|error|debug|trace)\(", ln)
                   for lines in rendered for ln in lines)
    fields, ctor = _fields_and_ctor(cls_name, bean_deps, proc_deps, svc_deps,
                                    need_mapper, imports, need_log)
    for simple in sorted(gen.used_types):
        fq = gen.types.get(simple)
        if fq:
            imports.add(fq)

    body: List[str] = []
    for route, lines in zip(routes, rendered):
        sig = ["Object body", "Map<String, Object> headers"]
        if route_uses_props(route):
            sig.append("Map<String, Object> props")
        body.append("    /**")
        body.append(f"     * Camel route `{route.route_id}` ← `{route.entry}`")
        body.append(f"     * Source: {route.file}:{route.line}")
        body.append("     */")
        body.append(f'    @RouteRef("{route.route_id}")')
        body.append(f"    public Object {method_name_for(route)}({', '.join(sig)}) {{")
        if route_uses_props(route):
            # The caller may not pass props (when the callee uses setProperty itself); fall back to an empty map
            body.append("        if (props == null) {")
            body.append("            props = new HashMap<>();")
            body.append("        }")
        if not lines:
            body.append("        return body;")
        else:
            body.extend(lines)
            # Only real return statements count: "return \"ok\"" inside a comment does not,
            # otherwise the trailing return is omitted and compilation fails with missing return statement
            if not any(re.match(r"\s*return\b", ln) for ln in lines):
                body.append("        return body;")
        body.append("    }")
        body.append("")

    for r in routes:
        gen.stats["steps"] += len(r.all_steps())

    head = [f"package {pkg}.service;", ""]
    head += [f"import {i};" for i in sorted(imports)]
    head += [
        "",
        "/**",
        " * Mechanically generated by camel_scaffold.py from Camel DSL; do not restructure by hand.",
        " *",
        " * <p>Signatures are uniformly (Object body, Map<String,Object> headers):",
        " * Camel's Exchange is a weakly typed message container, so the script cannot infer real types.",
        " * Narrowing to strongly typed signatures is L3 work; every TODO is located in scaffold.json.",
        " */",
        "@Service",
        f"public class {cls_name} {{",
        "",
    ]
    if fields:
        head += fields + ["", f"    public {cls_name}({', '.join(ctor)}) {{"]
        for c in ctor:
            n = c.rsplit(" ", 1)[-1]
            head.append(f"        this.{n} = {n};")
        head += ["    }", ""]
    head += body
    head.append("}")
    return "\n".join(head) + "\n"


def emit_controller(gen: Gen, cls_name: str, pkg: str, base_path: str,
                    routes: List[Route]) -> str:
    imports = {
        "java.util.HashMap", "java.util.Map",
        "org.springframework.http.ResponseEntity",
        "org.springframework.web.bind.annotation.PathVariable",
        "org.springframework.web.bind.annotation.RequestBody",
        "org.springframework.web.bind.annotation.RequestMapping",
        "org.springframework.web.bind.annotation.RestController",
        f"{pkg}.support.RouteRef", f"{pkg}.support.ScaffoldResponses",
        f"{pkg}.support.ScaffoldTodoException",
    }
    bean_deps, proc_deps, svc_deps, need_mapper, rendered = _collect_and_render(
        gen, routes, cls_name)
    for cname in proc_deps:
        imports.add(f"{pkg}.service.{cname}Service")
    for svc in svc_deps:
        imports.add(f"{pkg}.service.{svc}")
    fields, ctor = _fields_and_ctor(cls_name, bean_deps, proc_deps, svc_deps,
                                    need_mapper, imports)
    for simple in sorted(gen.used_types):
        fq = gen.types.get(simple)
        if fq:
            imports.add(fq)
    for route in routes:
        if route.body_type and gen.types.get(route.body_type):
            imports.add(gen.types[route.body_type])
    if need_mapper:
        imports.add(f"{pkg}.support.ScaffoldJson")
    need_log = any(re.search(r"\blog\.(info|warn|error|debug|trace)\(", ln)
                   for lines in rendered for ln in lines)

    body: List[str] = []
    for route, lines in zip(routes, rendered):
        verb, full_path = route.http or ("get", "/")
        ann = {"get": "GetMapping", "post": "PostMapping", "put": "PutMapping",
               "delete": "DeleteMapping", "patch": "PatchMapping"}.get(verb, "GetMapping")
        imports.add(f"org.springframework.web.bind.annotation.{ann}")
        # The class already has @RequestMapping(base); write only the relative path on methods, otherwise paths duplicate
        sub = full_path[len(base_path):] if base_path != "/" and full_path.startswith(base_path) else full_path
        sub = sub or ""
        path_vars = re.findall(r"\{(\w+)\}", sub)
        params = [f'@PathVariable("{v}") String {sanitize_ident(v)}' for v in path_vars]

        pre = ["        Map<String, Object> headers = new HashMap<>();"]
        for v in path_vars:
            pre.append(f'        headers.put({jstr(v)}, {sanitize_ident(v)});')
        if route.body_type:
            params.append(f"@RequestBody {route.body_type} requestBody")
            pre.append("        Object body = requestBody;")
        else:
            pre.append("        Object body = null;")

        body.append("    /**")
        body.append(f"     * Camel `{route.entry}` · routeId `{route.route_id}`")
        body.append(f"     * Source: {route.file}:{route.line}")
        body.append("     */")
        body.append(f'    @RouteRef("{route.route_id}")')
        body.append(f"    @{ann}({jstr(sub)})")
        body.append(f"    public ResponseEntity<Object> {method_name_for(route)}"
                    f"({', '.join(params)}) {{")
        body.extend(pre)
        body.extend(lines)
        body.append("        return ScaffoldResponses.respond(headers, body);")
        body.append("    }")
        body.append("")

    head = [f"package {pkg}.web;", ""]
    head += [f"import {i};" for i in sorted(imports)]
    head += [
        "",
        "/**",
        " * Mechanically generated by camel_scaffold.py from Camel rest DSL.",
        " *",
        " * <p>Status code and Content-Type are restored from headers by ScaffoldResponses.respond,",
        " * matching Camel's setHeader(HTTP_RESPONSE_CODE) one-to-one.",
        " */",
        "@RestController",
        f"@RequestMapping({jstr(base_path)})",
        f"public class {cls_name} {{",
        "",
    ]
    if fields:
        head += fields + ["", f"    public {cls_name}({', '.join(ctor)}) {{"]
        for c in ctor:
            n = c.rsplit(" ", 1)[-1]
            head.append(f"        this.{n} = {n};")
        head += ["    }", ""]
    head += body
    head.append("}")
    return "\n".join(head) + "\n"


def emit_listener(gen: Gen, cls_name: str, pkg: str, routes: List[Route]) -> str:
    imports = {
        "java.util.HashMap", "java.util.Map",
        "org.springframework.stereotype.Component",
        f"{pkg}.support.RouteRef", f"{pkg}.support.ScaffoldTodoException",
    }
    body: List[str] = []
    for route in routes:
        entry = self_rules_hint(gen, route)
        body.append("    /**")
        body.append(f"     * Camel `{route.entry}` · routeId `{route.route_id}`")
        body.append(f"     * Source: {route.file}:{route.line}")
        body.append("     */")
        body.append(f'    @RouteRef("{route.route_id}")')
        body.append(f"    public void {method_name_for(route)}(Object body, "
                    f"Map<String, Object> headers) {{")
        body.append("        " + entry)
        body.append("    }")
        body.append("")
    head = [f"package {pkg}.listener;", ""]
    for imp in sorted(imports):
        head.append(f"import {imp};")
    head.append("")
    head.append("/**")
    head.append(" * Generated by camel_scaffold.py: externally driven entrypoints that are neither HTTP nor direct.")
    head.append(" *")
    head.append(" * <p>How these entrypoints are triggered (@JmsListener / @KafkaListener / @Scheduled /")
    head.append(" * WatchService) must be chosen per deployment model; the script only preserves the route body.")
    head.append(" */")
    head.append("@Component")
    head.append(f"public class {cls_name} {{")
    head.append("")
    head.extend(body)
    head.append("}")
    return "\n".join(head) + "\n"


def self_rules_hint(gen: Gen, route: Route) -> str:
    entry = gen.rules.lookup(route.component, "endpoint")
    spring = entry["spring"] if entry else "Not in the mapping table"
    risk = entry["risk"] if entry else "?"
    rule = entry["rule"] if entry else ""
    gen.todos.append({
        "routeId": route.route_id, "step": f"from({route.component})", "args": [route.entry],
        "file": route.file, "line": route.line,
        "ruleToken": route.component, "risk": risk, "spring": spring, "rule": rule,
        "camel": route.entry, "reason": "externally driven entrypoint; trigger mechanism must be chosen per deployment model",
    })
    gen.stats["l3"] += 1
    return (
        f"// TODO(L3) [from:{route.component}] risk={risk}  original DSL: from(\"{route.entry}\")\n"
        f"        //   Target: {spring}\n"
        f"        //   Rule: {rule}\n"
        f"        //   Reason: externally driven entrypoint; trigger mechanism must be chosen per deployment model\n"
        f"        if (ScaffoldTodoException.enabled()) {{\n"
        f'            throw new ScaffoldTodoException({jstr(route.route_id + ":from")});\n'
        f"        }}"
    )


def emit_processor_service(gen: Gen, proc: ProcessorInfo, pkg: str) -> Tuple[str, dict]:
    imports = {
        "java.util.HashMap", "java.util.Map",
        "org.springframework.stereotype.Service",
        f"{pkg}.support.ScaffoldTodoException",
    }
    for imp in proc.imports:
        if imp.startswith("org.apache.camel"):
            continue
        imports.add(imp)

    new_body, unresolved = rewrite_processor_body(proc)
    if not proc.params:
        proc.params = [("Object", "body", "default")]
    sig_params = ", ".join(f"{t} {n}" for t, n, _ in proc.params)
    for typ, _n, _s in proc.params:
        fq = gen.types.get(typ)
        if fq:
            imports.add(fq)

    lines: List[str] = []
    lines.append(f"package {pkg}.service;")
    lines.append("")
    for imp in sorted(imports):
        lines.append(f"import {imp};")
    lines.append("")
    lines.append("/**")
    lines.append(f" * Mechanically rewritten from Camel Processor `{proc.class_name}`.")
    lines.append(f" * Source: {proc.source}:{proc.body_line}")
    lines.append(" *")
    lines.append(" * <p>Exchange body/header reads and writes have been converted to method parameters and return values;")
    lines.append(" * Field types are always Object; narrowing to real types is L3 work.")
    lines.append(" */")
    lines.append("@Service")
    lines.append(f"public class {proc.class_name}Service {{")
    lines.append("")
    if proc.members:
        lines.append("    // ---- Original Processor class-level members, preserved verbatim ----")
        for ln in proc.members.splitlines():
            lines.append(ln if ln.strip() else "")
        lines.append("")
    if proc.ret_type.endswith("Result"):
        lines.append(f"    /** Output model of the Processor: body + {len(proc.write_headers)} headers. */")
        lines.append(f"    public static class {proc.ret_type} {{")
        lines.append("        public Object body;")
        for h in proc.write_headers:
            lines.append(f"        public Object {sanitize_ident(h)};")
        lines.append("    }")
        lines.append("")
    lines.append("    /**")
    lines.append(f"     * Target signature. Reads: {', '.join(f'{t} {n}' for t, n, _ in proc.params) or 'none'}")
    lines.append(f"     * Writes: body={'yes' if proc.write_body else 'no'} "
                 f"headers={proc.write_headers or 'none'}")
    lines.append("     */")
    lines.append(f"    public {proc.ret_type} {proc.method_name}({sig_params}) {{")
    if proc.ret_type.endswith("Result"):
        lines.append(f"        {proc.ret_type} result = new {proc.ret_type}();")
        lines.append("        result.body = body;")
    for ln in new_body.splitlines():
        lines.append(ln if ln.strip() else "")
    if proc.ret_type.endswith("Result"):
        lines.append("        return result;")
    elif proc.ret_type == "Object" and not re.search(r"\breturn\b", new_body):
        # setBody has already been rewritten to return; adding another return would be unreachable
        lines.append("        return body;")
    lines.append("    }")
    lines.append("")
    lines.append("    /**")
    lines.append("     * L2 bridge for route skeletons to call. Delete this method once signatures are strongly typed.")
    lines.append("     */")
    lines.append("    public Object apply(Object body, Map<String, Object> headers) {")
    call_args: List[str] = []
    for t, n, src in proc.params:
        if src == "getBody" or n == "body":
            cast = "" if t in ("Object", "java.lang.Object") else f"({t}) "
            call_args.append(f"{cast}body")
        else:
            hname = src[len('getHeader("'):-2] if src.startswith("getHeader(") else n
            cast = "" if t in ("Object", "java.lang.Object") else f"({t}) "
            call_args.append(f"{cast}headers.get({jstr(hname)})")
    call = f"{proc.method_name}({', '.join(call_args)})"
    if proc.ret_type == "void":
        lines.append(f"        {call};")
        lines.append("        return body;")
    elif proc.ret_type == "Object":
        lines.append(f"        return {call};")
    else:
        lines.append(f"        {proc.ret_type} r = {call};")
        for h in proc.write_headers:
            lines.append(f"        headers.put({jstr(h)}, r.{sanitize_ident(h)});")
        lines.append("        return r.body != null ? r.body : body;")
    lines.append("    }")
    lines.append("}")

    meta = {
        "camel": proc.source,
        "mvc": f"{pkg}/service/{proc.class_name}Service.java",
        "reads": [{"type": t, "name": n, "from": s} for t, n, s in proc.params],
        "writes": {"body": proc.write_body, "headers": proc.write_headers},
        "unresolved": unresolved + proc.unresolved,
    }
    if unresolved or proc.unresolved:
        for u in set(unresolved) | set(proc.unresolved):
            gen.stats["l3"] += 1
            gen.todos.append({
                "routeId": f"(processor:{proc.class_name})", "step": "process",
                "args": [u], "file": proc.source, "line": proc.body_line,
                "ruleToken": "process", "risk": "B",
                "spring": "method parameters / return values / request context",
                "rule": "unsupported Exchange API in Processor; the script never guesses semantics",
                "camel": u, "reason": "unsupported Exchange API",
            })
    return "\n".join(lines) + "\n", meta


def emit_support(pkg: str) -> Dict[str, str]:
    route_ref = f"""package {pkg}.support;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/**
 * Marks which Camel routeId this Controller/Service method corresponds to.
 *
 * <p>RUNTIME retention, used by camel_diff_report.py for code-level comparison,
 * and by camel_parity.py traces to associate the original route.
 */
@Retention(RetentionPolicy.RUNTIME)
@Target({{ElementType.METHOD, ElementType.TYPE}})
public @interface RouteRef {{
    String value();
}}
"""
    todo_ex = f"""package {pkg}.support;

/**
 * Placeholder exception for L3 semantics in the skeleton.
 *
 * <p>Whenever the script is not certain about semantics it throws this instead of guessing a "looks right" implementation —
 * a wrong guess silently changes behavior; throwing exposes it on the first replay.
 */
public class ScaffoldTodoException extends UnsupportedOperationException {{

    public ScaffoldTodoException(String what) {{
        super("scaffold TODO not implemented: " + what);
    }}

    /**
     * Always true. TODO throws are wrapped in this so the compiler
     * does not treat following statements as unreachable and the skeleton still compiles.
     */
    public static boolean enabled() {{
        return true;
    }}
}}
"""
    responses = f"""package {pkg}.support;

import java.util.Map;

import org.springframework.http.ResponseEntity;

/**
 * Restores Camel header semantics into HTTP responses.
 *
 * <p>Mapping: CamelHttpResponseCode -> status code; Content-Type -> response header;
 * null body -> empty response body (corresponds to setBody(constant(null))).
 *
 * <p>Note: apart from status code and Content-Type, no other header is exposed.
 * Camel's servlet component leaks headers more liberally than Spring;
 * if the original project relies on a custom header being passed through, register it in scaffold.json and add it by hand.
 */
public final class ScaffoldResponses {{

    private ScaffoldResponses() {{
    }}

    public static ResponseEntity<Object> respond(Map<String, Object> headers, Object body) {{
        Object status = headers.get("CamelHttpResponseCode");
        Object contentType = headers.get("Content-Type");
        int code = status instanceof Number ? ((Number) status).intValue() : 200;
        ResponseEntity.BodyBuilder builder = ResponseEntity.status(code);
        if (contentType != null) {{
            builder = builder.header("Content-Type", String.valueOf(contentType));
        }}
        return body == null ? builder.build() : builder.body(body);
    }}
}}
"""
    json_helper = f"""package {pkg}.support;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * Target of marshal().json().
 *
 * <p>Camel marshalling failures go to onException; Spring's
 * ObjectMapper.writeValueAsString throws checked exceptions — wrap them in a runtime exception here
 * so an upper @ExceptionHandler can catch them with the original semantics.
 */
public final class ScaffoldJson {{

    private ScaffoldJson() {{
    }}

    public static Object write(ObjectMapper mapper, Object body) {{
        try {{
            return mapper.writeValueAsString(body);
        }} catch (JsonProcessingException e) {{
            throw new IllegalStateException("marshal json failed: " + e.getMessage(), e);
        }}
    }}
}}
"""
    return {
        f"{pkg}/support/RouteRef.java": route_ref,
        f"{pkg}/support/ScaffoldTodoException.java": todo_ex,
        f"{pkg}/support/ScaffoldResponses.java": responses,
        f"{pkg}/support/ScaffoldJson.java": json_helper,
    }


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Camel DSL -> Spring MVC skeleton generator")
    ap.add_argument("--repo", required=True, help="Camel project root")
    ap.add_argument("--package", required=True, dest="pkg", help="Root package name for generated code")
    ap.add_argument("--out", default=".camel-migration/scaffold", help="Output directory")
    ap.add_argument("--mapping", default=str(DEFAULT_MAPPING), help="Mapping table JSON")
    ap.add_argument("--strict", action="store_true",
                    help="Exit with code 2 when unmapped steps or degraded XML parsing exist")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(f"[error] --repo is not a directory: {repo}", file=sys.stderr)
        return 1
    mapping_path = Path(args.mapping)
    if not mapping_path.is_file():
        print(f"[error] mapping table does not exist: {mapping_path}", file=sys.stderr)
        return 1
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    rules = Rules(mapping)

    java_files = sorted(p for p in repo.glob("**/*.java")
                        if "target/" not in p.as_posix() and "/src/test/" not in p.as_posix())
    xml_files = sorted(p for p in repo.glob("**/*.xml")
                       if "target/" not in p.as_posix() and "/src/test/" not in p.as_posix())

    routes: List[Route] = []
    globals_: List[GlobalChain] = []
    degraded: List[dict] = []

    for p in java_files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        if "RouteBuilder" not in raw:
            continue
        rel = p.relative_to(repo).as_posix()
        r, g = parse_java_file(strip_java_comments(raw), rel)
        routes.extend(r)
        globals_.extend(g)

    for p in xml_files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"<(?:\w+:)?(routes|camelContext|routeContext|rests|"
                         r"restConfiguration|routeTemplate)\b", raw):
            continue
        rel = p.relative_to(repo).as_posix()
        try:
            r, g = parse_xml_file(raw, rel)
        except Exception as exc:
            degraded.append({"file": rel, "reason": f"{type(exc).__name__}: {exc}"[:200],
                             "impact": "XML structural parsing failed; no skeleton generated for any route in this file"})
            continue
        routes.extend(r)
        globals_.extend(g)

    beans = index_beans(repo, java_files)
    processors = index_processors(repo, java_files)
    types = index_types(repo, java_files)

    gen = Gen(rules, beans, processors, types)

    # Grouping: controllers by base path, services / listeners by source file
    ctrl_groups: "OrderedDict[str, List[Route]]" = OrderedDict()
    svc_groups: "OrderedDict[str, List[Route]]" = OrderedDict()
    lis_groups: "OrderedDict[str, List[Route]]" = OrderedDict()
    class_of: Dict[int, str] = {}

    for r in routes:
        kind = target_kind(r)
        if kind == "controller":
            base = (r.http[1] if r.http else "/").split("/{")[0].rstrip("/") or "/"
            ctrl_groups.setdefault(base, []).append(r)
            class_of[id(r)] = upper_camel(base.strip("/") or "Root") + "Controller"
        elif kind == "service":
            key = class_base_for(r) + "Service"
            svc_groups.setdefault(key, []).append(r)
            class_of[id(r)] = key
        else:
            key = class_base_for(r) + "Listener"
            lis_groups.setdefault(key, []).append(r)
            class_of[id(r)] = key

    gen._route_index = build_route_index(routes, class_of)
    for r in routes:
        if r.entry:
            gen.route_props[r.entry] = route_uses_props(r)

    out = Path(args.out)
    pkg = args.pkg
    pkg_path = pkg.replace(".", "/")
    written: List[str] = []

    def write(rel: str, text: str) -> None:
        target = out / "src/main/java" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        written.append(rel)

    for rel, text in emit_support(pkg).items():
        write(rel.replace(pkg, pkg_path, 1), text)

    proc_meta: List[dict] = []
    for key, proc in sorted(processors.items()):
        if key != proc.class_name:
            continue
        text, meta = emit_processor_service(gen, proc, pkg)
        write(f"{pkg_path}/service/{proc.class_name}Service.java", text)
        proc_meta.append(meta)

    for cls, rs in svc_groups.items():
        write(f"{pkg_path}/service/{cls}.java", emit_service(gen, cls, pkg, rs))

    for base, rs in ctrl_groups.items():
        cls = upper_camel(base.strip("/") or "Root") + "Controller"
        write(f"{pkg_path}/web/{cls}.java", emit_controller(gen, cls, pkg, base, rs))

    for cls, rs in lis_groups.items():
        write(f"{pkg_path}/listener/{cls}.java", emit_listener(gen, cls, pkg, rs))

    advice = gen.advice_methods(globals_)
    if advice:
        imports = {
            "java.util.HashMap", "java.util.Map",
            "org.springframework.http.ResponseEntity",
            "org.springframework.web.bind.annotation.ExceptionHandler",
            "org.springframework.web.bind.annotation.RestControllerAdvice",
            f"{pkg}.support.ScaffoldResponses", f"{pkg}.support.ScaffoldTodoException",
        }
        if any(re.search(r"\blog\.(info|warn|error|debug|trace)\(", a) for a in advice):
            imports.add("org.slf4j.Logger")
            imports.add("org.slf4j.LoggerFactory")
        text = "\n".join([
            f"package {pkg}.web;", "",
            *[f"import {i};" for i in sorted(imports)], "",
            "/**",
            " * Mechanically generated from Camel onException.",
            " *",
            " * <p>Only handled(true) branches are processed; unhandled ones keep propagating,",
            " * which differs from @ExceptionHandler and is left as a TODO on the method.",
            " */",
            "@RestControllerAdvice",
            "public class GlobalExceptionAdvice {", "",
            *(["    private static final Logger log = "
               "LoggerFactory.getLogger(GlobalExceptionAdvice.class);", ""]
              if "org.slf4j.Logger" in imports else []),
            *advice,
            "}", "",
        ])
        write(f"{pkg_path}/web/GlobalExceptionAdvice.java", text)

    # Exception types referenced by onException need imports: look them up in the source
    fix_exception_imports(out, pkg, globals_, java_files, repo)

    steps_total = gen.stats["steps"]
    l2, l3 = gen.stats["l2"], gen.stats["l3"]
    report = {
        "version": 1,
        "repo": repo.name,
        "package": pkg,
        "generated": sorted(set(written)),
        "drafts": ["mapping.draft.json", "review.draft.json"],
        "stats": {
            "routes": len(routes),
            "steps": steps_total,
            "l2": l2,
            "l3": l3,
            "l3Ratio": round(l3 / max(l2 + l3, 1), 3),
            "processors": len(proc_meta),
            "unknownSteps": len(gen.unknown),
            "degradedFiles": len(degraded),
        },
        "routes": [
            {
                "routeId": r.route_id, "entry": r.entry, "component": r.component,
                "file": r.file, "line": r.line, "source": r.source,
                "target": target_kind(r), "targetClass": class_of.get(id(r), ""),
                "method": method_name_for(r), "autoStartup": r.auto_startup,
            }
            for r in routes
        ],
        "todos": gen.todos,
        "unknown": gen.unknown,
        "degraded": degraded,
        "processors": proc_meta,
        "notes": gen.notes,
    }
    (out / "scaffold.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # mapping.json draft: directly consumable by camel_diff_report.py
    mapping_draft = {
        "version": 1,
        "groups": [
            {"id": "scaffold", "title": "Skeleton generated by camel_scaffold.py",
             "note": "L1+L2 auto-generated; see todos in scaffold.json for L3 sites"}
        ],
        "pairs": [],
    }
    seen_pairs = set()
    for r in routes:
        camel = r.file
        mvc_rel = f"{pkg_path}/{('web' if target_kind(r) == 'controller' else 'service' if target_kind(r) == 'service' else 'listener')}/{class_of.get(id(r), '')}.java"
        key = (camel, mvc_rel)
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        mapping_draft["pairs"].append({
            "group": "scaffold", "camel": camel, "mvc": mvc_rel,
            "note": f"{r.route_id} et al. · {target_kind(r)}",
        })
    for meta in proc_meta:
        mapping_draft["pairs"].append({
            "group": "scaffold", "camel": meta["camel"], "mvc": meta["mvc"],
            "note": "Mechanical Processor -> Service rewrite",
        })
    (out / "mapping.draft.json").write_text(
        json.dumps(mapping_draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # review.json draft: one error/warn per TODO, a starting point for AI review comments
    review_draft = {
        "version": 1,
        "summary": (f"Skeleton generated by camel_scaffold.py: L2 resolved {l2} sites, "
                    f"L3 awaiting manual work {l3} sites ({report['stats']['l3Ratio']:.1%}). "
                    f"All L3 sites are ScaffoldTodoException in the generated code, "
                    f"so replay will fail before implementation — this is expected, not a regression."),
        "pairs": [],
    }
    by_file: "OrderedDict[str, List[dict]]" = OrderedDict()
    for td in gen.todos:
        by_file.setdefault(td["file"] or "(global)", []).append(td)
    for camel_file, tds in by_file.items():
        items = []
        for td in tds:
            items.append({
                "side": "new", "from": 0, "to": 0,
                "severity": "error" if td["risk"] in ("B", "C") else "warn",
                "title": f"[{td['ruleToken']}] {td['reason']}",
                "comment": (f"Fact: Camel side `{td['camel']}` ({camel_file}:{td['line']}) "
                            f"was not converted automatically; the generated code has ScaffoldTodoException. "
                            f"Impact: route `{td['routeId']}` is currently unavailable. "
                            f"Target: {td['spring']}. Rule: {td['rule']}"),
            })
        review_draft["pairs"].append({"camel": camel_file, "mvc": "", "fileComment": "", "items": items})
    (out / "review.draft.json").write_text(
        json.dumps(review_draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"{len(routes)} routes · {steps_total} DSL steps")
    print(f"L2 generated {l2} · L3 manual {l3} · L3 share {report['stats']['l3Ratio']:.1%}")
    print(f"Processor -> Service: {len(proc_meta)}")
    print(f"{len(gen.todos)} TODOs · {len(gen.unknown)} unmapped steps · {len(degraded)} degraded parses")
    print(f"Artifacts: {out}")

    if args.strict and (gen.unknown or degraded):
        print("[strict] unmapped steps or degraded parsing present; exit code 2", file=sys.stderr)
        return 2
    if gen.unknown or degraded:
        return 2
    return 0


def fix_exception_imports(out: Path, pkg: str, globals_: List[GlobalChain],
                          java_files: List[Path], repo: Path) -> None:
    """Add imports for exception types referenced by onException to GlobalExceptionAdvice."""
    target = out / "src/main/java" / pkg.replace(".", "/") / "web/GlobalExceptionAdvice.java"
    if not target.is_file():
        return
    needed = set()
    for ch in globals_:
        if ch.kind == "onException" and ch.args:
            needed.add(ch.args[0].replace(".class", "").strip())
    if not needed:
        return
    # Find fully qualified names of these classes in the source
    fq: Dict[str, str] = {}
    for p in java_files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        pm = PACKAGE_RE.search(raw)
        cm = CLASS_RE.search(strip_java_comments(raw))
        if pm and cm and cm.group("cls") in needed:
            fq[cm.group("cls")] = f"{pm.group(1)}.{cm.group('cls')}"
    text = target.read_text(encoding="utf-8")
    add = [f"import {fq[n]};" for n in sorted(needed) if n in fq and f"import {fq[n]};" not in text]
    if not add:
        return
    lines = text.splitlines()
    idx = max((i for i, l in enumerate(lines) if l.startswith("import ")), default=0)
    lines[idx + 1:idx + 1] = add
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
