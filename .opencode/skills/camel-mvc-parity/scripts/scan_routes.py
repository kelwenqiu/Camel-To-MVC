#!/usr/bin/env python3
"""Best-effort scanner for HTTP endpoints / MQ consumers in a Java project.

Supports:
  - Spring MVC annotations (@RestController / @RequestMapping / @GetMapping / ...)
  - Camel Java DSL: rest("base").get("/x"), from("jetty:http://..."), from("jms:...")
  - Camel XML routes: <rest path="..."><get path="..."/></rest>, <from uri="..."/>
  - <to uri="..."> and Java .to("...") collected as downstream dependencies (http / mq only)

The output is a starting inventory, not a complete spec. Always review it against the
route/controller code and fill in what static regexes cannot see (dynamic paths, custom
servlets, property placeholders, servlet context path, auth requirements, ...).
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", "target", "build", "out", "node_modules", ".idea", ".gradle", "dist", ".mvn", ".opencode"}
EXTS = {".java", ".xml"}

HTTP_SCHEMES = {"jetty", "servlet", "platform-http", "netty-http", "undertow", "cxfrs", "rest",
                "spark-rest", "http", "https", "cxf", "coap", "spring-ws"}
MQ_SCHEMES = {"jms", "activemq", "sjms", "sjms2", "amqp", "rabbitmq", "rabbit", "kafka", "mqtt",
              "paho", "pulsar", "ibm-mq", "wmq", "amqp10", "nats", "stomp"}

SPRING_ANNOT = re.compile(
    r"@(RequestMapping|GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping)\s*\(([^)]*)\)")
VERB_BY_ANNOT = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
}

CAMEL_REST_START = re.compile(r'\brest\s*\(\s*"([^"]*)"')
CAMEL_REST_VERB = re.compile(r'\b(get|post|put|delete|patch|head|options)\s*\(\s*"([^"]*)"')
CAMEL_FROM = re.compile(r'\bfrom\s*\(\s*"([^"]+)"')
CAMEL_TO = re.compile(r'\b(?:to|toD)\s*\(\s*"([^"]+)"')

XML_REST_BLOCK = re.compile(r"<rest\b([^>]*)>(.*?)</rest\s*>", re.S | re.I)
XML_REST_VERB = re.compile(r"<(get|post|put|delete|patch|head|options)\b([^>]*)>", re.I)
XML_FROM = re.compile(r"<from\b[^>]*\buri\s*=\s*[\"']([^\"']+)[\"']", re.I)
XML_TO = re.compile(r"<to(?:D)?\b[^>]*\buri\s*=\s*[\"']([^\"']+)[\"']", re.I)

ATTR_PATH = re.compile(r"\b(?:path|uri)\s*=\s*[\"']([^\"']*)[\"']", re.I)


def scheme_of(uri: str) -> str:
    uri = uri.strip()
    if ":" not in uri:
        return ""
    return uri.split(":", 1)[0].lower()


def classify(uri: str):
    s = scheme_of(uri)
    if s in HTTP_SCHEMES:
        return "http"
    if s in MQ_SCHEMES:
        return "mq"
    return None


def http_endpoint_from_uri(uri: str):
    """Extract (method, path) from a Camel HTTP consumer URI. Best effort."""
    m = re.search(r"https?://[^/?]+(/[^?]*)?", uri, re.I)
    if m:
        return "ANY", m.group(1) or "/"
    body = uri.split(":", 1)[1] if ":" in uri else uri
    if body.startswith("//"):
        body = body[2:]
    if "?" in body:
        body = body.split("?", 1)[0]
    if not body.startswith("/"):
        body = "/" + body
    return "ANY", body


def join_paths(base: str, path: str) -> str:
    base = (base or "").strip()
    path = (path or "").strip()
    if not base:
        return path or "/"
    if not path:
        return base if base.startswith("/") else "/" + base
    return base.rstrip("/") + "/" + path.lstrip("/")


def extract_spring_path(args: str) -> str:
    m = re.search(r"\b(?:value|path)\s*=\s*\{?\s*\"([^\"]*)\"", args)
    if m:
        return m.group(1)
    m = re.match(r"\s*\{?\s*\"([^\"]*)\"", args)
    if m:
        return m.group(1)
    return ""


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


class Inventory:
    def __init__(self, root: Path):
        self.root = root
        self.endpoints = []
        self.downstream = []
        self._downstream_keys = set()

    def add_endpoint(self, kind, method, path, source, line, snippet=""):
        self.endpoints.append({
            "kind": kind,
            "method": method,
            "path": path or "/",
            "source": source,
            "line": line,
            "snippet": snippet.strip()[:200],
        })

    def add_downstream(self, kind, uri, source, line):
        key = (kind, uri)
        if key in self._downstream_keys:
            return
        self._downstream_keys.add(key)
        self.downstream.append({"kind": kind, "uri": uri, "source": source, "line": line})


def scan_java(inv: Inventory, file: Path):
    text = file.read_text(encoding="utf-8", errors="replace")
    rel = str(file.relative_to(inv.root))

    # ---- Spring MVC annotations -------------------------------------------------
    if "@RestController" in text or "@Controller" in text or "@RequestMapping" in text:
        class_match = re.search(
            r"(?m)^\s*(?:public\s+|protected\s+)?(?:abstract\s+|final\s+|static\s+)*(?:class|record|interface|enum)\s+\w+",
            text)
        class_pos = class_match.start() if class_match else 0
        base = ""
        for m in SPRING_ANNOT.finditer(text):
            if m.start() >= class_pos:
                break
            if m.group(1) == "RequestMapping":
                p = extract_spring_path(m.group(2))
                if p:
                    base = p
        for m in SPRING_ANNOT.finditer(text):
            if m.start() < class_pos:
                continue
            annot = m.group(1)
            method = VERB_BY_ANNOT.get(annot, "ANY")
            path = join_paths(base, extract_spring_path(m.group(2)))
            snippet = text[m.start():m.start() + 160].replace("\n", " ")
            inv.add_endpoint("spring-mvc", method, path, rel, line_of(text, m.start()), snippet)

    # ---- Camel Java DSL ---------------------------------------------------------
    if any(tok in text for tok in ("org.apache.camel", "RouteBuilder", "RoutesBuilder")):
        rest_base = None
        for idx, line in enumerate(text.splitlines(), start=1):
            m = CAMEL_REST_START.search(line)
            if m:
                rest_base = m.group(1)
            v = CAMEL_REST_VERB.search(line)
            if v and rest_base is not None:
                inv.add_endpoint("camel-rest", v.group(1).upper(),
                                 join_paths(rest_base, v.group(2)), rel, idx, line)
            for f in CAMEL_FROM.finditer(line):
                uri = f.group(1)
                kind = classify(uri)
                if kind == "http":
                    method, path = http_endpoint_from_uri(uri)
                    inv.add_endpoint("camel-http", method, path, rel, idx, line)
                elif kind == "mq":
                    inv.add_endpoint("camel-mq", "MQ", uri, rel, idx, line)
            for t in CAMEL_TO.finditer(line):
                uri = t.group(1)
                kind = classify(uri)
                if kind:
                    inv.add_downstream(kind, uri, rel, idx)


def scan_xml(inv: Inventory, file: Path):
    text = file.read_text(encoding="utf-8", errors="replace")
    rel = str(file.relative_to(inv.root))

    for m in XML_REST_BLOCK.finditer(text):
        base_match = ATTR_PATH.search(m.group(1))
        base = base_match.group(1) if base_match else ""
        body = m.group(2)
        body_start = m.start(2)
        for vm in XML_REST_VERB.finditer(body):
            pm = ATTR_PATH.search(vm.group(2))
            path = join_paths(base, pm.group(1) if pm else "")
            inv.add_endpoint("camel-rest", vm.group(1).upper(), path, rel,
                             line_of(text, body_start + vm.start()),
                             vm.group(0))
        for tm in XML_TO.finditer(body):
            uri = tm.group(1)
            kind = classify(uri)
            if kind:
                inv.add_downstream(kind, uri, rel, line_of(text, body_start + tm.start()))

    for fm in XML_FROM.finditer(text):
        uri = fm.group(1)
        kind = classify(uri)
        line = line_of(text, fm.start())
        if kind == "http":
            method, path = http_endpoint_from_uri(uri)
            inv.add_endpoint("camel-http", method, path, rel, line, fm.group(0))
        elif kind == "mq":
            inv.add_endpoint("camel-mq", "MQ", uri, rel, line, fm.group(0))
    for tm in XML_TO.finditer(text):
        uri = tm.group(1)
        kind = classify(uri)
        if kind:
            inv.add_downstream(kind, uri, rel, line_of(text, tm.start()))


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    parser = argparse.ArgumentParser(description="Scan a Java/Camel project for HTTP endpoints and MQ consumers")
    parser.add_argument("--root", default=".", help="project root to scan (default: .)")
    parser.add_argument("--out", help="write inventory JSON to this path")
    parser.add_argument("--include-generated", action="store_true", help="also scan target/ and build/ (off by default)")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2

    inv = Inventory(root)
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in EXTS:
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts) and not args.include_generated:
            continue
        try:
            if path.suffix == ".java":
                scan_java(inv, path)
            else:
                scan_xml(inv, path)
        except OSError as e:
            logging.warning("skip %s: %s", path, e)

    result = {
        "scannedRoot": str(root),
        "note": "Best-effort static scan. Review against source before generating test cases.",
        "endpoints": sorted(inv.endpoints, key=lambda e: (e["source"], e["line"], e["path"])),
        "downstream": sorted(inv.downstream, key=lambda e: (e["kind"], e["uri"])),
    }

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {out} ({len(result['endpoints'])} endpoints, {len(result['downstream'])} downstream targets)")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))

    if result["endpoints"]:
        print("\nEndpoints:", file=sys.stderr)
        for e in result["endpoints"]:
            print(f"  {e['method']:7s} {e['path']:40s} {e['kind']}  {e['source']}:{e['line']}", file=sys.stderr)
    if result["downstream"]:
        print("\nDownstream (http/mq):", file=sys.stderr)
        for d in result["downstream"]:
            print(f"  {d['kind']:4s} {d['uri']}  ({d['source']}:{d['line']})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
