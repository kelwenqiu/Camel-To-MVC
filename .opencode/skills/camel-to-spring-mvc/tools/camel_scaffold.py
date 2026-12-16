#!/usr/bin/env python3
"""从 Camel DSL 生成 Spring MVC 骨架代码，把机械劳动固化成脚本。

    python3 tools/camel_scaffold.py --repo <camel 工程> --package com.acme.mvc \
        --out .camel-migration/scaffold

做什么（三层边界，与 references/camel-mvc-mapping.json 的风险等级对应）：

  L1 骨架层（100% 脚本化）
      包结构、@RestController/@RequestController、@RouteRef、方法签名与顺序、
      import、构造器注入、route -> 方法调用图、mapping.json / review.json 初稿。

  L2 确定性映射层（脚本 + 规则表，约 77% 调用点）
      rest().get() -> @GetMapping；to("bean:x?method=m") -> x.m(...)；
      to("direct:y") -> service 方法调用；setHeader/setBody -> 局部变量；
      choice/when/otherwise -> if/else；doTry/doCatch/doFinally -> try/catch/finally；
      onException -> @ExceptionHandler；log -> log.info；marshal().json() -> ObjectMapper。

  L3 语义层（脚本不猜，一律 TODO + 登记）
      aggregate / loadBalance / resequence / multicast / recipientList / wireTap /
      enrich / onCompletion / threads / throttle / transacted / idempotentConsumer /
      非 direct 端点（jms/kafka/file/timer/quartz/sql/http）……
      每处 TODO 带映射规则 token、风险等级、落点提示，写进 scaffold.json。

脚本生成 ≠ 行为一致。产物只保证「结构对、编译过、语义缺口全部显式」，
行为一致性仍然只能由 camel_parity.py 的录制/回放/比对证明。

退出码：0 正常；1 参数或文件错误；2 存在映射表未收录的 step 或 XML 解析降级。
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

# 会开启一个块的 DSL 方法。.end() 弹出一层。
PUSH = {
    "choice", "when", "otherwise", "filter", "split", "multicast", "recipientList",
    "loop", "onCompletion", "doTry", "doCatch", "doFinally", "aggregate", "loadBalance",
    "resequence", "idempotentConsumer", "transacted", "threads", "throttle", "batch",
    "onException", "interceptFrom", "intercept", "saga", "circuitBreaker", "policy",
}
# 遇到这些要先弹出同类容器，否则 when/otherwise 会嵌套错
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

# Camel 内部 header，不应作为 HTTP 响应头外泄
CAMEL_INTERNAL_PREFIX = "Camel"


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def unquote(s: str) -> str:
    """取 Java 字符串字面量的值；跨行写成 "a" + "b" 的先拼成一个。"""
    s = s.strip()
    # 源码里长 URI 常被拆成 "..." + "..."，不归一的话值里会带上 ` + "` 片段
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
    """把字符串/字符字面量的内容换成等长空白，索引保持不变，便于安全扫描结构。"""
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
    """i 指向 '(' / '[' / '{'。返回 (括号内文本, 配对右括号之后的下标)。"""
    if i >= len(text) or text[i] not in "([{":
        raise ValueError("read_balanced: 位置不是开括号")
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
    raise ValueError("read_balanced: 括号不闭合")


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
    body: str                 # process(Exchange) 的方法体原文
    body_line: int
    source: str
    members: str = ""         # 类级常量/字段/辅助方法原文（process 之外的部分）
    # 分析结果
    params: List[Tuple[str, str, str]] = field(default_factory=list)  # (类型, 名称, 来源)
    write_body: bool = False
    write_headers: List[str] = field(default_factory=list)
    unresolved: List[str] = field(default_factory=list)
    method_name: str = ""
    ret_type: str = "void"
    param_rename: Dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------
# 映射规则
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
# Java DSL 解析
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
    """把 .marshal().json() 折成一步：marshal 的 args 带上数据格式名。

    Java DSL 里 marshal/unmarshal 本身无参，数据格式是紧随其后的另一个方法调用，
    解析出来是平级两步。不折叠会生成两条互相独立的 TODO，掩盖真实语义。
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
    """把平级的 doTry / doCatch / doFinally 归成 doTry 的 children。

    Java DSL 里它们是链上的平级调用（靠 .end() 收口），解析出来不是父子关系。
    不归组会生成裸 try 或孤立的 catch，编译不过。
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
                # from("rest:get:/orders/{id}") 形态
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
# XML DSL 解析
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
    """把 <setBody><header>id</header></setBody> 归一成 header("id") 形态。"""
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
# Bean / Processor 索引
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
    """简单类名 -> 全限定名。用于给 cast / @RequestBody 补 import。"""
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
    """取 process(Exchange) 之外的类级成员：常量、字段、辅助方法。

    Processor 里的 private static final 常量被方法体引用（OrderValidator.LIMIT），
    只搬方法体会编译不过。
    """
    # 类体范围：从 class 声明的 { 到文件末尾最后一个 }
    cm = CLASS_RE.search(text)
    if not cm:
        return ""
    try:
        cls_body, _ = read_balanced(text, text.index("{", cm.end() - 1))
    except (ValueError, IndexError):
        return ""
    # 去掉 process 方法本身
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
    # Processor 接口已经不存在，@Override / @SuppressWarnings 会编译不过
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
        # 取 process 方法体：从 { 之后到配对的 }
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
    # 参数列表：body / header 读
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

    # 参数名不能和方法体里的局部变量撞名，否则改写后会出现 `Object id = id;`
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

    # 未覆盖的 Exchange API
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
    """把 process(Exchange) 的方法体机械改写成普通方法体。

    返回 (新方法体, 未能改写的语句列表)。
    做法：先按「exchange.getIn().<op>(...)」定位每个调用点，
    读操作（getBody/getHeader）替换成参数名，写操作（setBody/setHeader）
    连同前面的 `变量.` 与后面的 `;` 整条语句一起替换。
    覆盖不到的 Exchange API 整条语句换成 TODO 抛错，绝不静默丢逻辑。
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
        """表达式内部可能还嵌着读调用，递归替换掉。

        setHeader("orderId", "CSV-" + exchange.getIn().getHeader("CamelFileName"))
        里第二个参数本身就是一个读调用，只替换外层会漏掉。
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
                "        // TODO(L3) Processor 里未覆盖的 Exchange API，脚本不猜语义\n"
                f"        //      原语句: {stmt[:160]}\n"
                "        if (ScaffoldTodoException.enabled()) {\n"
                f"            throw new ScaffoldTodoException({jstr(info.class_name + ': ' + stmt[:80])});\n"
                "        }\n"
            )
            i = stmt_end
            continue

        op = m.group("op")
        var = m.group("var")
        is_write = op in ("setBody", "setHeader")

        # 调用起点：写操作要把前面的 `变量.` 一起吃掉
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
                f'throw new ScaffoldTodoException({jstr("setHeader 参数不足")}); }}'
            )
            i = nxt
            continue
        # 吃掉紧随其后的分号；不吞掉同一行后面的其它内容（可能还有读操作要处理）
        j = nxt
        while j < n and body[j] in " \t":
            j += 1
        if j < n and body[j] == ";":
            nxt = j + 1
        out.append(rep)
        i = nxt

    return "".join(out), unresolved


# --------------------------------------------------------------------------
# 代码生成上下文
# --------------------------------------------------------------------------
class Gen:
    def __init__(self, rules: Rules, beans: Dict[str, BeanInfo],
                 processors: Dict[str, ProcessorInfo],
                 types: Optional[Dict[str, str]] = None):
        self.rules = rules
        self.beans = beans
        self.processors = processors
        self.types = types or {}
        self.used_types: set = set()      # 生成过程中引用到的简单类名
        self.todos: List[dict] = []
        self.unknown: List[dict] = []
        self.stats = Counter()
        self.notes: List[str] = []
        self.dry = False          # 第一遍只收集依赖，不记 TODO / 统计
        self._route_index: Dict[str, Tuple[str, str]] = {}   # uri -> (class, method)
        self.self_class = ""      # 当前生成的类名，用于识别自调用
        self.route_props: Dict[str, bool] = {}   # uri -> 是否需要 props 参数

    # ---- TODO / 统计 ----
    def todo(self, route: Optional[Route], step: Step, reason: str,
             kind: Optional[str] = None, ind: str = "", token: Optional[str] = None) -> str:
        # token 允许覆盖 step.name：marshal(gzipDeflater) 该按 gzipDeflater 查规则，
        # 否则落点提示会是通用的 marshal 语义，掩盖真实差异（压缩级别、换行策略）
        lookup = token or step.name
        entry = self.rules.lookup(lookup, kind)
        if entry is None:
            if not self.dry:
                self.unknown.append({"token": lookup, "file": route.file if route else "",
                                     "line": step.line,
                                     "routeId": route.route_id if route else ""})
            risk, spring, rule, camel = "?", "映射表未收录，需先补 references/camel-mvc-mapping.json", "", ""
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
            f"// TODO(L3) [{lookup}] risk={risk}  原 DSL: .{step.name}({arg_repr})",
            f"//   落点: {spring}",
            f"//   规则: {rule}",
            f"//   原因: {reason}",
            # 用运行时开关包住：直接 throw 会让后续语句在编译期变成 unreachable，
            # 骨架就编译不过了。开关恒为 true，行为上仍然第一次回放就失败。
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

    # ---- 表达式 / 谓词 ----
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

    # ---- 单步翻译 ----
    def step_lines(self, route: Route, step: Step, ctx: Dict[str, Any], ind: str) -> List[str]:
        n = step.name
        a = step.args

        if n in ("routeId", "routeDescription", "routeGroup", "autoStartup", "startupOrder",
                 "type", "consumes", "produces", "description", "id"):
            return []

        if n == "streamCaching":
            self.l2()
            return [f"{ind}// streamCaching(): MVC 无等价物，改为按需流式读取；确认无副作用后删除"]

        if n == "setHeader" and len(a) >= 2:
            hname = self.header_name(a[0])
            if hname is None:
                return [ind + self.todo(route, step, f"header 名无法静态解析: {a[0]}")]
            val = self.value_expr(a[1])
            if val is None:
                return [ind + self.todo(route, step, f"值表达式需人工翻译: {a[1]}")]
            self.l2()
            return [f"{ind}headers.put({jstr(hname)}, {val});"]

        if n == "setProperty" and len(a) >= 2:
            pname = self.header_name(a[0])
            if pname is None:
                return [ind + self.todo(route, step, f"property 名无法静态解析: {a[0]}")]
            val = self.value_expr(a[1])
            if val is None:
                return [ind + self.todo(route, step, f"值表达式需人工翻译: {a[1]}")]
            ctx["props"] = True
            self.l2()
            return [f"{ind}props.put({jstr(pname)}, {val});"]

        if n == "setBody" and a:
            val = self.value_expr(a[0])
            if val is None:
                return [ind + self.todo(route, step, f"值表达式需人工翻译: {a[0]}")]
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
                return [ind + self.todo(route, step, f"日志模板含未覆盖表达式: {bad}")]
            self.l2()
            arglist = (", " + ", ".join(args)) if args else ""
            return [f'{ind}log.{level}({jstr(fmt)}{arglist});']

        if n == "convertBodyTo" and a:
            t = a[0].replace(".class", "").strip()
            if t in ("String", "java.lang.String"):
                self.l2()
                return [f"{ind}body = String.valueOf(body);"]
            return [ind + self.todo(route, step, f"目标类型 {t} 的转换规则需人工确认")]

        if n in ("marshal", "unmarshal"):
            # args[0] 是数据格式名：Java 由 fold_dataformat 折叠而来，
            # XML 由 xml_step 从子节点归一而来。
            df = a[0] if a else ""
            if n == "marshal":
                if df.startswith("json"):
                    self.l2()
                    ctx["objectMapper"] = True
                    return [f"{ind}body = ScaffoldJson.write(objectMapper, body);"]
                return [ind + self.todo(route, step,
                                        f"marshal 的数据格式 {df or '未识别'} 需人工映射",
                                        kind="dataformat", token=df or None)]
            return [ind + self.todo(route, step,
                                    f"unmarshal({df or '未识别'}) 需要目标类型，脚本无法从 DSL 推断",
                                    kind="dataformat", token=df or None)]

        if n in ("json", "jaxb", "xml", "csv", "base64", "gzipDeflater", "string", "zip",
                 "protobuf", "avro", "soap", "yaml") and not a:
            return [ind + self.todo(route, step, "数据格式步骤未挂在 marshal/unmarshal 下，"
                                             "需确认序列化方向与目标类型", kind="dataformat")]

        if n == "to" and len(a) == 1:
            uri = unquote(a[0])
            return self.to_lines(route, step, uri, ctx, ind)

        if n == "to" and len(a) > 1:
            return [ind + self.todo(route, step, "多目标 to() 等价于 multicast，需确认串行/并行与聚合策略")]

        if n == "process" and a:
            return self.process_lines(route, step, a[0], ctx, ind)

        if n == "choice":
            return self.choice_lines(route, step, ctx, ind)

        if n == "filter":
            cond = self.predicate(a[0]) if a else None
            if cond is None:
                return [ind + self.todo(route, step, f"filter 条件需人工翻译: {a[0] if a else ''}")]
            self.l2()
            out = [f"{ind}if ({cond}) {{"]
            for c in step.children:
                out.extend(self.step_lines(route, c, ctx, ind + "    "))
            out.append(f"{ind}}}")
            return out

        if n in ("doTry", "doCatch", "doFinally"):
            return self.try_lines(route, step, ctx, ind)

        if n == "throwException" and a:
            return [ind + self.todo(route, step, "throwException 需确认异常类型与消息")]

        if n == "handled":
            return []  # 由 onException 生成器处理

        # 其余一律 L3
        return [ind + self.todo(route, step, "块级/有状态 EIP，需按业务语义选型")]

    # ---- to() ----
    def to_lines(self, route: Route, step: Step, uri: str, ctx: Dict[str, Any],
                 ind: str) -> List[str]:
        if uri.startswith("{{"):
            return [ind + self.todo(route, step, "端点 URI 是占位符，需先解析配置")]
        comp = uri.split(":", 1)[0]
        rest = uri.split(":", 1)[1] if ":" in uri else ""

        if comp in ("direct", "direct-vm", "vm", "seda"):
            target = self._route_index.get(uri)
            if target is None:
                # 映射表里 direct 是有的，缺的是目标 route 的定义 —— 属于语义缺口，
                # 按 direct 规则登记 TODO，不能算「映射表未收录」
                entry = self.rules.lookup(comp, "endpoint")
                if entry is None:
                    return [ind + self.todo(route, step, f"找不到 {uri} 对应的 route，无法生成调用")]
                if not self.dry:
                    self.todos.append({
                        "routeId": route.route_id, "step": f"to({comp})", "args": [uri],
                        "file": route.file, "line": step.line,
                        "ruleToken": self.rules.token_of(entry), "risk": entry["risk"],
                        "spring": entry["spring"], "rule": entry["rule"],
                        "camel": entry["camel"],
                        "reason": f"找不到 {uri} 对应的 route 定义，无法生成调用",
                    })
                    self.stats["l3"] += 1
                return [ind + ln for ln in (
                    f"// TODO(L3) [to:{comp}] risk={entry['risk']}  原 DSL: .to(\"{uri}\")",
                    f"//   落点: {entry['spring']}",
                    f"//   规则: {entry['rule']}",
                    f"//   原因: 找不到 {uri} 对应的 route 定义，无法生成调用",
                    "if (ScaffoldTodoException.enabled()) {",
                    f'    throw new ScaffoldTodoException({jstr(route.route_id + ":to:" + uri)});',
                    "}",
                )]
            cls, meth = target
            self.l2()
            # 被调方是否带 props 参数，取决于它自己的 route 是否用 setProperty
            need_props = self.route_props.get(uri, False)
            if need_props:
                # 调用方自己没有 props 参数时传 null，由被调方方法体兜底成空 map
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
                    self.note("seda: 异步语义丢失 —— 生成的是同步调用，需改为 @Async 或消息队列")
                return [f"{ind}// TODO(L3) [seda] 原为异步队列，脚本按同步调用生成，需改 @Async/消息",
                        f"{ind}body = {call};"]
            return [f"{ind}body = {call};"]

        if comp == "bean":
            m = re.match(r"([\w.\-]+)(?:\?(.*))?$", rest)
            if not m:
                return [ind + self.todo(route, step, f"bean URI 无法解析: {uri}")]
            bname = m.group(1)
            query = m.group(2) or ""
            method = ""
            for kv in query.split("&"):
                if kv.startswith("method="):
                    method = kv[len("method="):]
            bean = self.beans.get(bname)
            if bean is None:
                return [ind + self.todo(route, step, f"找不到 bean `{bname}` 的定义，无法推断签名")]
            if not method:
                return [ind + self.todo(route, step, "bean URI 未指定 method，需人工确认调用哪个方法")]
            bm = bean.methods.get(method)
            if bm is None:
                return [ind + self.todo(route, step, f"`{bname}` 上找不到方法 `{method}`")]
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
                                        f"`{bname}.{method}` 有 {len(bm.params)} 个参数，body 只能填一个")]
            if bm.ret in ("void",):
                return [f"{ind}{call};"]
            return [f"{ind}body = {call};"]

        # 映射表按 component 名登记（file / http / jms / sql ...），不是按 to 这个方法名。
        # 直接拿 step.name="to" 查会误报 unknown。
        entry = self.rules.lookup(comp, "endpoint")
        if entry is None:
            return [ind + self.todo(route, step, f"非 direct/bean 端点（{comp}），需要外部驱动组件")]
        if not self.dry:
            self.todos.append({
                "routeId": route.route_id, "step": f"to({comp})", "args": [uri],
                "file": route.file, "line": step.line,
                "ruleToken": self.rules.token_of(entry), "risk": entry["risk"],
                "spring": entry["spring"], "rule": entry["rule"], "camel": entry["camel"],
                "reason": f"非 direct/bean 端点（{comp}），需要外部驱动组件",
            })
            self.stats["l3"] += 1
        return [ind + ln for ln in (
            f"// TODO(L3) [to:{comp}] risk={entry['risk']}  原 DSL: .to(\"{uri}\")",
            f"//   落点: {entry['spring']}",
            f"//   规则: {entry['rule']}",
            f"//   原因: 非 direct/bean 端点（{comp}），需要外部驱动组件",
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
            return [ind + self.todo(route, step, f"process 参数无法静态解析: {arg}")]
        proc = self.processors.get(key)
        if proc is None:
            return [ind + self.todo(route, step, f"找不到 Processor `{key}` 的源码，无法生成 Service")]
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
                                               f"when 条件需人工翻译: {child.args[0] if child.args else ''}"))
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
            return [ind + self.todo(route, step, "doCatch/doFinally 应挂在 doTry 下")]
        handlers = [c for c in step.children if c.name in ("doCatch", "doFinally")]
        if not handlers:
            # 裸 try 编译不过；没有 catch/finally 的 doTry 语义上也不成立
            return [ind + self.todo(route, step, "doTry 没有 doCatch/doFinally，无法生成合法 try")]
        self.l2()
        out = [f"{ind}try {{"]
        for c in step.children:
            if c.name in ("doCatch", "doFinally"):
                continue
            out.extend(self.step_lines(route, c, ctx, ind + "    "))
        # catch 必须排在 finally 前，且 finally 只能有一个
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
                out.append(f"{ind}    // 多个 doFinally 已合并到第一个，其余需人工确认")
        out.append(f"{ind}}}")
        return out

    # ---- log 模板 ----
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
                    "rule": "未 handled(true) 的 onException 会继续抛出，语义与 @ExceptionHandler 不同",
                    "camel": "onException(...)", "reason": "未 handled(true)，不能直接映射成 @ExceptionHandler",
                })
                self.stats["l3"] += 1
                out.append(
                    f"    // TODO(L3) [onException] risk=B  原 DSL: onException({exc}.class) 未 handled(true)\n"
                    f"    //   落点: @ExceptionHandler / @ControllerAdvice\n"
                    f"    //   原因: 未 handled(true) 时异常会继续传播，不能直接映射成 @ExceptionHandler\n"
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
                        lines.append("        " + self.todo(fake, s, f"异常消息模板需人工翻译: {tpl}"))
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
        """把 simple("{\"error\":\"${exception.message}\"}") 变成字符串拼接。"""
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
# 产物生成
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
    """两遍：先 dry 收集依赖，再正式渲染（避免字段漏注入）。"""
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
        body.append(f"     * 来源: {route.file}:{route.line}")
        body.append("     */")
        body.append(f'    @RouteRef("{route.route_id}")')
        body.append(f"    public Object {method_name_for(route)}({', '.join(sig)}) {{")
        if route_uses_props(route):
            # 调用方可能没传 props（被调方自己用 setProperty 时），兜底给个空 map
            body.append("        if (props == null) {")
            body.append("            props = new HashMap<>();")
            body.append("        }")
        if not lines:
            body.append("        return body;")
        else:
            body.extend(lines)
            # 只认真正的 return 语句：注释里的 "return \"ok\"" 不能算，
            # 否则会漏掉结尾 return，编译报 missing return statement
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
        " * 由 camel_scaffold.py 从 Camel DSL 机械生成，请勿手工大改结构。",
        " *",
        " * <p>签名统一为 (Object body, Map<String,Object> headers)：",
        " * Camel 的 Exchange 是弱类型消息容器，脚本无法推断真实类型。",
        " * 收敛成强类型签名是 L3 工作，scaffold.json 里每条 TODO 都标了位置。",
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
        # 类上已有 @RequestMapping(base)，方法上只写相对路径，否则路径会重复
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
        body.append(f"     * 来源: {route.file}:{route.line}")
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
        " * 由 camel_scaffold.py 从 Camel rest DSL 机械生成。",
        " *",
        " * <p>状态码与 Content-Type 由 ScaffoldResponses.respond 从 headers 还原，",
        " * 与 Camel 的 setHeader(HTTP_RESPONSE_CODE) 一一对应。",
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
        body.append(f"     * 来源: {route.file}:{route.line}")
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
    head.append(" * 由 camel_scaffold.py 生成：非 HTTP / 非 direct 的外部驱动入口。")
    head.append(" *")
    head.append(" * <p>这些入口的触发方式（@JmsListener / @KafkaListener / @Scheduled /")
    head.append(" * WatchService）必须按部署形态选型，脚本只保留路由体。")
    head.append(" */")
    head.append("@Component")
    head.append(f"public class {cls_name} {{")
    head.append("")
    head.extend(body)
    head.append("}")
    return "\n".join(head) + "\n"


def self_rules_hint(gen: Gen, route: Route) -> str:
    entry = gen.rules.lookup(route.component, "endpoint")
    spring = entry["spring"] if entry else "映射表未收录"
    risk = entry["risk"] if entry else "?"
    rule = entry["rule"] if entry else ""
    gen.todos.append({
        "routeId": route.route_id, "step": f"from({route.component})", "args": [route.entry],
        "file": route.file, "line": route.line,
        "ruleToken": route.component, "risk": risk, "spring": spring, "rule": rule,
        "camel": route.entry, "reason": "外部驱动入口，触发方式需按部署形态选型",
    })
    gen.stats["l3"] += 1
    return (
        f"// TODO(L3) [from:{route.component}] risk={risk}  原 DSL: from(\"{route.entry}\")\n"
        f"        //   落点: {spring}\n"
        f"        //   规则: {rule}\n"
        f"        //   原因: 外部驱动入口，触发方式需按部署形态选型\n"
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
    lines.append(f" * 由 Camel Processor `{proc.class_name}` 机械改写。")
    lines.append(f" * 来源: {proc.source}:{proc.body_line}")
    lines.append(" *")
    lines.append(" * <p>Exchange 的 body/header 读写已改成方法参数与返回值；")
    lines.append(" * 字段类型一律用 Object，收敛成真实类型是 L3 工作。")
    lines.append(" */")
    lines.append("@Service")
    lines.append(f"public class {proc.class_name}Service {{")
    lines.append("")
    if proc.members:
        lines.append("    // ---- 原 Processor 的类级成员，原样保留 ----")
        for ln in proc.members.splitlines():
            lines.append(ln if ln.strip() else "")
        lines.append("")
    if proc.ret_type.endswith("Result"):
        lines.append(f"    /** Processor 的输出建模：body + {len(proc.write_headers)} 个 header。 */")
        lines.append(f"    public static class {proc.ret_type} {{")
        lines.append("        public Object body;")
        for h in proc.write_headers:
            lines.append(f"        public Object {sanitize_ident(h)};")
        lines.append("    }")
        lines.append("")
    lines.append("    /**")
    lines.append(f"     * 目标签名。读: {', '.join(f'{t} {n}' for t, n, _ in proc.params) or '无'}")
    lines.append(f"     * 写: body={'是' if proc.write_body else '否'} "
                 f"headers={proc.write_headers or '无'}")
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
        # setBody 已经改写成 return，后面再补 return 会变成 unreachable statement
        lines.append("        return body;")
    lines.append("    }")
    lines.append("")
    lines.append("    /**")
    lines.append("     * L2 桥接：供 route 骨架调用。签名收敛成强类型后应删除本方法。")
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
                "spring": "方法参数 / 返回值 / 请求上下文",
                "rule": "Processor 里未覆盖的 Exchange API，脚本不猜语义",
                "camel": u, "reason": "未覆盖的 Exchange API",
            })
    return "\n".join(lines) + "\n", meta


def emit_support(pkg: str) -> Dict[str, str]:
    route_ref = f"""package {pkg}.support;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/**
 * 标记这个 Controller/Service 方法对应哪个 Camel routeId。
 *
 * <p>RUNTIME 保留，供 camel_diff_report.py 做代码级对照，
 * 也供 camel_parity.py 的 trace 关联原 route。
 */
@Retention(RetentionPolicy.RUNTIME)
@Target({{ElementType.METHOD, ElementType.TYPE}})
public @interface RouteRef {{
    String value();
}}
"""
    todo_ex = f"""package {pkg}.support;

/**
 * 骨架里 L3 语义的占位异常。
 *
 * <p>凡是没有把握的语义，脚本一律抛这个而不是猜一个「看起来对」的实现 ——
 * 猜错会静默改变行为，抛错会在第一次回放时暴露。
 */
public class ScaffoldTodoException extends UnsupportedOperationException {{

    public ScaffoldTodoException(String what) {{
        super("scaffold TODO 未实现: " + what);
    }}

    /**
     * 恒为 true。TODO 位置的 throw 用它包住，
     * 这样编译器不会把后续语句判成 unreachable，骨架仍能编译。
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
 * 把 Camel 的 header 语义还原成 HTTP 响应。
 *
 * <p>对应关系：CamelHttpResponseCode -> 状态码；Content-Type -> 响应头；
 * body 为 null -> 空响应体（对应 setBody(constant(null))）。
 *
 * <p>注意：除状态码与 Content-Type 外，其余 header 一律不外泄。
 * Camel 的 servlet 组件对 header 的外泄规则比 Spring 宽松，
 * 如果原工程依赖某个自定义 header 透传，需要在 scaffold.json 登记并手工补。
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
 * marshal().json() 的落点。
 *
 * <p>Camel 的 marshal 失败会走 onException，Spring 的
 * ObjectMapper.writeValueAsString 抛受检异常 —— 这里统一包成运行时异常，
 * 让上层 @ExceptionHandler 能按原语义接住。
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
    ap = argparse.ArgumentParser(description="Camel DSL -> Spring MVC 骨架生成器")
    ap.add_argument("--repo", required=True, help="Camel 工程根目录")
    ap.add_argument("--package", required=True, dest="pkg", help="生成代码的根包名")
    ap.add_argument("--out", default=".camel-migration/scaffold", help="输出目录")
    ap.add_argument("--mapping", default=str(DEFAULT_MAPPING), help="映射表 JSON")
    ap.add_argument("--strict", action="store_true",
                    help="存在映射表未收录的 step 或 XML 解析降级时退出码 2")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(f"[error] --repo 不是目录: {repo}", file=sys.stderr)
        return 1
    mapping_path = Path(args.mapping)
    if not mapping_path.is_file():
        print(f"[error] 映射表不存在: {mapping_path}", file=sys.stderr)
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
                             "impact": "XML 结构化解析失败，该文件的 route 全部未生成骨架"})
            continue
        routes.extend(r)
        globals_.extend(g)

    beans = index_beans(repo, java_files)
    processors = index_processors(repo, java_files)
    types = index_types(repo, java_files)

    gen = Gen(rules, beans, processors, types)

    # 分组：controller 按 base path，service / listener 按源文件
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
            " * 由 Camel onException 机械生成。",
            " *",
            " * <p>只处理 handled(true) 的分支；未 handled 的会继续抛出，",
            " * 语义与 @ExceptionHandler 不同，已在方法上留 TODO。",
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

    # onException 里引用的异常类型需要 import：从源码里找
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

    # mapping.json 初稿：camel_diff_report.py 直接能吃
    mapping_draft = {
        "version": 1,
        "groups": [
            {"id": "scaffold", "title": "camel_scaffold.py 生成的骨架",
             "note": "L1+L2 自动生成，L3 位置见 scaffold.json 的 todos"}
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
            "note": f"{r.route_id} 等 · {target_kind(r)}",
        })
    for meta in proc_meta:
        mapping_draft["pairs"].append({
            "group": "scaffold", "camel": meta["camel"], "mvc": meta["mvc"],
            "note": "Processor -> Service 机械改写",
        })
    (out / "mapping.draft.json").write_text(
        json.dumps(mapping_draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # review.json 初稿：每个 TODO 一条 error/warn，AI 审查意见的起点
    review_draft = {
        "version": 1,
        "summary": (f"骨架由 camel_scaffold.py 生成：L2 已落 {l2} 处，"
                    f"L3 待人工 {l3} 处（{report['stats']['l3Ratio']:.1%}）。"
                    f"所有 L3 位置在生成代码里都是 ScaffoldTodoException，"
                    f"未实现前回放必然失败 —— 这是预期行为，不是回归。"),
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
                "comment": (f"事实：Camel 侧 `{td['camel']}`（{camel_file}:{td['line']}）"
                            f"未自动转换，生成代码里是 ScaffoldTodoException。"
                            f"影响：route `{td['routeId']}` 当前不可用。"
                            f"落点：{td['spring']}。规则：{td['rule']}"),
            })
        review_draft["pairs"].append({"camel": camel_file, "mvc": "", "fileComment": "", "items": items})
    (out / "review.draft.json").write_text(
        json.dumps(review_draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"route {len(routes)} 条 · DSL step {steps_total} 个")
    print(f"L2 已生成 {l2} · L3 待人工 {l3} · L3 占比 {report['stats']['l3Ratio']:.1%}")
    print(f"Processor -> Service {len(proc_meta)} 个")
    print(f"TODO {len(gen.todos)} 条 · 未收录 step {len(gen.unknown)} 个 · 解析降级 {len(degraded)} 个")
    print(f"产物: {out}")

    if args.strict and (gen.unknown or degraded):
        print("[strict] 存在未收录 step 或解析降级，退出码 2", file=sys.stderr)
        return 2
    if gen.unknown or degraded:
        return 2
    return 0


def fix_exception_imports(out: Path, pkg: str, globals_: List[GlobalChain],
                          java_files: List[Path], repo: Path) -> None:
    """给 GlobalExceptionAdvice 补上 onException 引用的异常类型 import。"""
    target = out / "src/main/java" / pkg.replace(".", "/") / "web/GlobalExceptionAdvice.java"
    if not target.is_file():
        return
    needed = set()
    for ch in globals_:
        if ch.kind == "onException" and ch.args:
            needed.add(ch.args[0].replace(".class", "").strip())
    if not needed:
        return
    # 在源码里找这些类的全限定名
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
