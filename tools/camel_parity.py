#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
camel_parity.py — Pre/post-migration behavior parity verification (black-box record / replay / diff).

Implements the industry-standard Golden Master approach:
  1. scan   inventory the Camel project's inbound endpoints and determine which can be driven black-box from outside;
  2. record run the same cases against the real service and persist the full request → response chain as a trace;
  3. diff   compare the baseline (Camel) and candidate (MVC) traces field by field and produce an HTML report.

Key constraint: both sides must start from **the same clean state** and run the same cases in the same order.
Otherwise auto-increment IDs, list ordering, and stock decrements will drift, and any resulting diff is meaningless.

Usage:
  python tools/camel_parity.py scan   --project samples/camel-omnibus --out parity/entrypoints.json
  python tools/camel_parity.py record --cases parity/cases.json --base http://localhost:8080 \
                                      --label camel --out parity/baseline/camel.trace.json
  python tools/camel_parity.py diff   --baseline parity/baseline/camel.trace.json \
                                      --candidate parity/candidate/mvc.trace.json \
                                      --out parity/parity-report.html --fail-on-diff

Exit codes:
  0  all parity (or --fail-on-diff not set)
  1  behavior differences present
  2  invalid case set / input file
  3  request failures during record (transport layer, not assertion layer)
"""

from __future__ import annotations

import argparse
import datetime as _dt
import decimal
import fnmatch
import hashlib
import html
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import requests
except ImportError:  # pragma: no cover
    sys.stderr.write("requests is required: pip install requests\n")
    raise

MAX_BODY = 64 * 1024          # per-body cap in a trace; oversized bodies are stored as a hash
JSON_DIFF_LIMIT = 40          # max diff entries reported per case


# --------------------------------------------------------------------------- #
# Common helpers
# --------------------------------------------------------------------------- #

def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, default=str)
        fh.write("\n")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _clip(text: str) -> Tuple[str, bool, Optional[str]]:
    """Truncate an oversized body; returns (content, truncated, full hash)."""
    if len(text) <= MAX_BODY:
        return text, False, None
    return text[:MAX_BODY], True, _sha(text)


def _lower_headers(headers: MappingLike) -> Dict[str, str]:
    return {str(k).lower(): str(v) for k, v in dict(headers).items()}


MappingLike = Any


# --------------------------------------------------------------------------- #
# cases: variable substitution / JSON extraction
# --------------------------------------------------------------------------- #

_VAR_RE = re.compile(r"\$\{([A-Za-z0-9_.\-]+)\}")


def _subst(value: Any, variables: Dict[str, Any], missing: Optional[List[str]] = None) -> Any:
    """Substitute ${var} placeholders in strings; if the entire string is ${var}, preserve the original type (number/bool).

    When `missing` is not None, unresolved variable names are collected into it so the caller can fail loudly.
    Silently substituting None would send requests to /orders/None; if both sides return 404, they would be judged "in parity".
    """
    if isinstance(value, str):
        whole = _VAR_RE.fullmatch(value)
        if whole and variables.get(whole.group(1)) is not None:
            return variables[whole.group(1)]

        def _rep(m: "re.Match[str]") -> str:
            name = m.group(1)
            val = variables.get(name)
            if val is not None:
                return str(val)
            # Variable missing, or None left over from a failed capture: both must be reported,
            # otherwise the request hits /orders/None and both sides 404 → false green
            if missing is not None:
                missing.append(name)
            return m.group(0)

        return _VAR_RE.sub(_rep, value)
    if isinstance(value, dict):
        return {k: _subst(v, variables, missing) for k, v in value.items()}
    if isinstance(value, list):
        return [_subst(v, variables, missing) for v in value]
    return value


def _json_path(data: Any, expr: str) -> Any:
    """Supports $.a.b / $.items[0].id / $[0].id; header:Name is handled by the caller."""
    if not expr.startswith("$"):
        raise ValueError(f"capture expression must start with $: {expr}")
    cur = data
    for token in re.findall(r"\.([A-Za-z0-9_\-]+)|\[(\d+)\]", expr[1:]):
        if token[0]:
            if not isinstance(cur, dict) or token[0] not in cur:
                return None
            cur = cur[token[0]]
        else:
            idx = int(token[1])
            if not isinstance(cur, list) or idx >= len(cur):
                return None
            cur = cur[idx]
    return cur


def _capture(case: Dict[str, Any], resp: Dict[str, Any],
             problems: Optional[List[str]] = None) -> Dict[str, Any]:
    """Extract variables declared in `capture` from the response.

    On failure, record an entry in `problems`; never silently return None.
    A silent failure turns subsequent requests into /orders/None; if both sides 404, the report is all green even though the case chain is broken.
    """
    out: Dict[str, Any] = {}
    spec = case.get("capture") or {}
    if not spec:
        return out
    problems = problems if problems is not None else []
    body_json = None
    if resp.get("bodyKind") == "json":
        try:
            body_json = json.loads(resp["body"], parse_float=decimal.Decimal)
        except Exception:
            body_json = None
    for name, expr in spec.items():
        val: Any = None
        if isinstance(expr, str) and expr.lower().startswith("header:"):
            hname = expr.split(":", 1)[1].strip().lower()
            val = resp["headers"].get(hname)
            if val is None:
                problems.append(f"capture {name}: response header {hname} is missing")
        elif expr == "$status":
            val = resp.get("status")
            if val is None:
                problems.append(f"capture {name}: response has no status code (request may have failed)")
        elif body_json is None:
            problems.append(
                f"capture {name}: response body is not JSON (bodyKind={resp.get('bodyKind')}), "
                f"cannot extract {expr}")
        else:
            try:
                val = _json_path(body_json, expr)
            except ValueError as exc:
                problems.append(f"capture {name}: {exc}")
                continue
            if val is None:
                problems.append(f"capture {name}: path {expr} not found in response body")
        out[name] = val
    return out


# --------------------------------------------------------------------------- #
# normalize
# --------------------------------------------------------------------------- #

def _apply_rules(text: str, rules: Sequence[Sequence[str]]) -> str:
    for rule in rules or []:
        if len(rule) != 2:
            continue
        text = re.sub(rule[0], rule[1], text)
    return text


def _normalize_body(body: Optional[str], rules: Sequence[Sequence[str]]) -> Optional[str]:
    if body is None:
        return None
    return _apply_rules(body, rules)


# --------------------------------------------------------------------------- #
# record
# --------------------------------------------------------------------------- #

def _http_call(session: requests.Session, base: str, case: Dict[str, Any],
               variables: Dict[str, Any], default_headers: Dict[str, str],
               timeout: float) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[str]]:
    missing: List[str] = []
    req_spec = _subst(case.get("request") or {}, variables, missing)
    if missing:
        # Sending a request with unresolved variables is equivalent to hitting the service with /orders/None;
        # if both sides do this, the result is a false-green "parity"
        return ({"method": None, "url": None, "path": None, "headers": {}},
                {"status": None, "headers": {}, "body": None,
                 "bodyKind": "error", "durationMs": None},
                f"unresolved variables ${{...}}: {', '.join(sorted(set(missing)))}"
                f" (a prior case's capture returned no value; the case chain is broken)")
    method = str(req_spec.get("method", "GET")).upper()
    path = str(req_spec.get("path", "/"))
    url = path if path.startswith("http") else base.rstrip("/") + "/" + path.lstrip("/")
    headers = dict(default_headers)
    headers.update({str(k): str(v) for k, v in (req_spec.get("headers") or {}).items()})
    body = req_spec.get("body")
    payload: Optional[bytes] = None
    if body is not None:
        if isinstance(body, (dict, list)):
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            raw = body
            if raw.startswith("file:"):
                payload = Path(raw[5:]).read_bytes()
            else:
                payload = raw.encode("utf-8")
        else:
            payload = str(body).encode("utf-8")

    recorded_req = {"method": method, "url": url, "path": path, "headers": headers}
    if body is not None:
        recorded_req["body"] = body if isinstance(body, (dict, list)) else str(body)

    started = time.perf_counter()
    try:
        r = session.request(method, url, headers=headers, data=payload, timeout=timeout,
                            allow_redirects=False)
        elapsed = int((time.perf_counter() - started) * 1000)
    except Exception as exc:  # transport failures must be flagged separately; they are not "behavior differences"
        return recorded_req, {"status": None, "headers": {}, "body": None,
                              "bodyKind": "error", "durationMs": None}, f"{type(exc).__name__}: {exc}"

    raw_bytes = r.content
    ctype = r.headers.get("Content-Type", "")
    kind = "text"
    if "json" in ctype.lower():
        kind = "json"
    elif raw_bytes and _looks_binary(raw_bytes):
        kind = "binary"
    if kind == "binary":
        text = f"<binary {len(raw_bytes)} bytes sha256={_sha(raw_bytes.hex())[:16]}>"
        truncated, full_hash = False, None
    else:
        text = raw_bytes.decode(r.encoding or "utf-8", errors="replace")
        text, truncated, full_hash = _clip(text)

    resp = {
        "status": r.status_code,
        "headers": _lower_headers(r.headers),
        "body": text,
        "bodyKind": kind,
        "bytes": len(raw_bytes),
        "durationMs": elapsed,
    }
    if truncated:
        resp["truncated"] = True
        resp["bodySha256"] = full_hash
    return recorded_req, resp, None


def _looks_binary(data: bytes) -> bool:
    sample = data[:512]
    if b"\x00" in sample:
        return True
    try:
        sample.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return True


def cmd_record(args: argparse.Namespace) -> int:
    cases_doc = _read_json(Path(args.cases))
    suite = cases_doc.get("suite") or Path(args.cases).stem
    rules = (cases_doc.get("normalize") or {}).get("body") or []
    default_headers = cases_doc.get("headers") or {}
    cases = cases_doc.get("cases") or []
    if not cases:
        sys.stderr.write("cases is empty\n")
        return 2

    session = requests.Session()
    variables: Dict[str, Any] = dict(cases_doc.get("vars") or {})

    # Clean state: run reset first (HTTP or shell); abort on failure
    reset = cases_doc.get("reset")
    if reset:
        if reset.get("command"):
            proc = subprocess.run(reset["command"], shell=True, capture_output=True, text=True)
            if proc.returncode != 0:
                sys.stderr.write(f"reset command failed: {proc.stderr.strip()}\n")
                return 2
        if reset.get("http"):
            spec = _subst(reset["http"], variables)
            r = session.request(spec.get("method", "POST"),
                                args.base.rstrip("/") + "/" + str(spec.get("path", "")).lstrip("/"),
                                json=spec.get("body"), timeout=args.timeout)
            if r.status_code >= 400:
                sys.stderr.write(f"reset endpoint returned {r.status_code}: {r.text[:200]}\n")
                return 2

    trace_cases: List[Dict[str, Any]] = []
    failures = 0
    for case in cases:
        cid = case.get("id") or f"case-{len(trace_cases) + 1}"
        req, resp, err = _http_call(session, args.base, case, variables,
                                    default_headers, args.timeout)
        entry = {
            "id": cid,
            "description": case.get("description"),
            "routeId": case.get("routeId"),
            "kind": "http",
            "request": req,
            "response": resp,
        }
        if err:
            entry["error"] = err
            failures += 1
            print(f"  ! {cid:32s} {err}")
        else:
            cap_problems: List[str] = []
            caps = _capture(case, resp, cap_problems)
            if caps:
                entry["captures"] = {k: (str(v) if not isinstance(v, (int, float, bool, type(None))) else v)
                                     for k, v in caps.items()}
            # Only store successfully captured values in the variable table; failures must not pollute later requests
            variables.update({k: v for k, v in caps.items() if v is not None})
            if cap_problems:
                entry["captureProblems"] = cap_problems
                failures += 1
                for p in cap_problems:
                    print(f"  ! {cid:32s} {p}")
            else:
                print(f"  · {cid:32s} {resp['status']} {resp['durationMs']:>4}ms "
                      f"{len(resp['body'] or '')}B")
        trace_cases.append(entry)

    trace = {
        "meta": {
            "suite": suite,
            "label": args.label,
            "baseUrl": args.base,
            "recordedAt": _now(),
            "cases": len(trace_cases),
            "casesFile": str(Path(args.cases)),
            "casesSha256": _sha(Path(args.cases).read_text(encoding="utf-8"))[:16],
            "failures": failures,
            # Archive the comparison contract with the trace: months later it is still clear which rules were applied
            "compare": cases_doc.get("compare"),
            "known": cases_doc.get("known"),
            "normalize": cases_doc.get("normalize"),
        },
        "cases": trace_cases,
    }
    _write_json(Path(args.out), trace)
    print(f"\nWrote {args.out}: {len(trace_cases)} cases, {failures} failures")
    return 3 if failures else 0


# --------------------------------------------------------------------------- #
# diff: field-level comparison
# --------------------------------------------------------------------------- #

@dataclass
class FieldDiff:
    field: str
    baseline: Any
    candidate: Any
    note: str = ""          # descriptive note (why it differs); does not count as "explained"
    reason: str = ""        # reason registered under `known` in cases.json; required for "explained"


def _norm_scalar(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return ("num", v)
    return v


def _json_diff(a: Any, b: Any, path: str, out: List[FieldDiff], limit: int) -> None:
    if len(out) >= limit:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a:
                out.append(FieldDiff(f"{path}.{key}", "<absent>", b[key], "present only on candidate side"))
            elif key not in b:
                out.append(FieldDiff(f"{path}.{key}", a[key], "<absent>", "present only on baseline side"))
            else:
                _json_diff(a[key], b[key], f"{path}.{key}", out, limit)
            if len(out) >= limit:
                return
        return
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(FieldDiff(f"{path}.length", len(a), len(b), "array length differs"))
        for i in range(min(len(a), len(b))):
            _json_diff(a[i], b[i], f"{path}[{i}]", out, limit)
            if len(out) >= limit:
                return
        return
    if _norm_scalar(a) != _norm_scalar(b):
        out.append(FieldDiff(path, a, b))


def _decode_json(text: Optional[str]) -> Tuple[bool, Any]:
    if text is None:
        return False, None
    try:
        return True, json.loads(text, parse_float=decimal.Decimal)
    except Exception:
        return False, None


DEFAULT_IGNORE_HEADERS = [
    r"^date$", r"^server$", r"^transfer-encoding$", r"^connection$", r"^keep-alive$",
    r"^content-length$", r"^vary$", r"^access-control-.*", r"^x-application-context$",
]


def _compare_case(base: Dict[str, Any], cand: Dict[str, Any],
                  compare: Dict[str, Any], ctx: Dict[str, Any]) -> List[FieldDiff]:
    diffs: List[FieldDiff] = []
    if compare.get("status", True):
        if base["response"].get("status") != cand["response"].get("status"):
            diffs.append(FieldDiff("status", base["response"].get("status"),
                                   cand["response"].get("status")))

    bh = base["response"].get("headers") or {}
    ch = cand["response"].get("headers") or {}
    spec = compare.get("headers", "*")
    if spec == "*":
        names = sorted(set(bh) | set(ch))
    else:
        names = [str(n).lower() for n in spec]
    ignore = [re.compile(p, re.I) for p in (compare.get("ignoreHeaders") or DEFAULT_IGNORE_HEADERS)]
    hdr_rules = (compare.get("normalizeHeaders") or [])
    for h in names:
        if any(p.search(h) for p in ignore):
            continue
        bv = _apply_rules(bh.get(h) or "", hdr_rules)
        cv = _apply_rules(ch.get(h) or "", hdr_rules)
        if compare.get("headerPrefix", True) and h == "content-type":
            # charset / boundary are transport details; compare media type only
            bv = (bv or "").split(";")[0].strip().lower()
            cv = (cv or "").split(";")[0].strip().lower()
        if bv != cv:
            # No longer automatically treat "present on baseline, absent on candidate" headers as "Camel leaking internal headers":
            # customerTier is an internal leak, while x-trace-id / x-rate-limit-remaining are external contracts;
            # the script cannot tell them apart. Every such header must be explicitly registered by name under `known` in cases.json.
            diffs.append(FieldDiff(f"header:{h}", bv or None, cv or None))

    rules = ctx.get("bodyRules") or []
    bb = _normalize_body(base["response"].get("body"), rules)
    cb = _normalize_body(cand["response"].get("body"), rules)
    if bb == cb:
        return diffs

    if compare.get("jsonSemantic", True):
        bok, bj = _decode_json(bb)
        cok, cj = _decode_json(cb)
        # Under bindingMode=json, Camel REST serializes a String body a second time:
        # the response body is the JSON string "{\"error\":...}" rather than an object.
        b_double = c_double = False
        if bok and isinstance(bj, str):
            ok2, v2 = _decode_json(bj)
            if ok2:
                bj, b_double = v2, True
        if cok and isinstance(cj, str):
            ok2, v2 = _decode_json(cj)
            if ok2:
                cj, c_double = v2, True
        if b_double != c_double:
            diffs.append(FieldDiff(
                "body.encoding",
                "json-string (double-encoded)" if b_double else "json-object",
                "json-string (double-encoded)" if c_double else "json-object",
                "Camel REST double-encodes String bodies as JSON, forcing callers to parse twice; "
                "MVC emits a standard object. This is a deliberate fix; confirm downstream parsing logic"))
        if bok and cok and not isinstance(bj, str) and not isinstance(cj, str):
            before = len(diffs)
            _json_diff(bj, cj, "$", diffs, JSON_DIFF_LIMIT)
            if len(diffs) == before:
                return diffs       # encoding-layer difference only; content matches
            return diffs

    if bb != cb:
        diffs.append(FieldDiff("body", bb, cb, "text differs"))
    return diffs


def _text_diff_rows(a: str, b: str) -> List[Tuple[str, str, str]]:
    """Returns (left line, right line, marker), where marker ∈ same / left / right."""
    import difflib
    al, bl = a.splitlines(), b.splitlines()
    rows: List[Tuple[str, str, str]] = []
    for line in difflib.unified_diff(al, bl, lineterm="", n=2):
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("@@"):
            rows.append((line, line, "same"))
        elif line.startswith("-"):
            rows.append((line[1:], "", "left"))
        elif line.startswith("+"):
            rows.append(("", line[1:], "right"))
        else:
            rows.append((line[1:], line[1:], "same"))
    return rows


def cmd_diff(args: argparse.Namespace) -> int:
    base_doc = _read_json(Path(args.baseline))
    cand_doc = _read_json(Path(args.candidate))
    base_meta = base_doc.get("meta", {}) or {}
    cand_meta = cand_doc.get("meta", {}) or {}

    # Gate 1: both sides must use the exact same cases; otherwise the comparison is meaningless
    b_sha, c_sha = base_meta.get("casesSha256"), cand_meta.get("casesSha256")
    if b_sha and c_sha and b_sha != c_sha:
        sys.stderr.write(
            f"[fail] case sets differ between sides: baseline={b_sha} candidate={c_sha}\n"
            f"       recording must use the same cases.json (same order, same content); otherwise the comparison is meaningless.\n")
        return 2
    if not (b_sha and c_sha):
        sys.stderr.write("[warn] trace has no casesSha256; cannot prove both sides used the same cases. "
                         "Re-record with the current version.\n")

    # Gate 2: recording failures (network errors / failed captures) cannot be treated as parity
    for label, meta in (("baseline", base_meta), ("candidate", cand_meta)):
        n = meta.get("failures") or 0
        if n:
            sys.stderr.write(
                f"[fail] {label} recorded {n} failures (network errors or failed captures). "
                f"If the service is down or the case chain is broken, matching failures on both sides would be judged as parity. Fix first, then compare.\n")
            return 2
    for label, doc in (("baseline", base_doc), ("candidate", cand_doc)):
        bad = [c.get("id") for c in doc.get("cases", [])
               if (c.get("response") or {}).get("bodyKind") == "error" or c.get("error")]
        if bad:
            sys.stderr.write(f"[fail] {label} has {len(bad)} cases with no response: {', '.join(map(str, bad[:8]))}\n")
            return 2

    # The comparison contract comes from the baseline only: the candidate is under review and cannot define what counts as an "acceptable difference"
    compare = {"status": True, "headers": "*", "jsonSemantic": True}
    compare.update(base_meta.get("compare") or {})
    body_rules = (base_meta.get("normalize") or {}).get("body") or []
    known = list(base_meta.get("known") or [])
    cand_known = cand_meta.get("known") or []
    if cand_known and cand_known != known:
        sys.stderr.write(
            f"[warn] candidate trace carries {len(cand_known)} known entries that differ from baseline; ignored. "
            f"`known` may only be registered on the baseline side (cases.json).\n")

    def _known_reason(cid: str, field: str) -> Optional[str]:
        for item in known:
            pat = str(item.get("case", "*"))
            fpat = str(item.get("field", "*"))
            if fnmatch.fnmatchcase(cid, pat) and fnmatch.fnmatchcase(field, fpat):
                return item.get("reason") or "Registered known difference"
        return None

    base_map = {c["id"]: c for c in base_doc["cases"]}
    cand_map = {c["id"]: c for c in cand_doc["cases"]}
    order = [c["id"] for c in base_doc["cases"]]
    for cid in cand_map:
        if cid not in base_map:
            order.append(cid)

    results: List[Dict[str, Any]] = []
    for cid in order:
        b, c = base_map.get(cid), cand_map.get(cid)
        if b is None:
            results.append({"id": cid, "verdict": "ONLY_CANDIDATE", "diffs": [],
                            "baseline": None, "candidate": c})
        elif c is None:
            results.append({"id": cid, "verdict": "ONLY_BASELINE", "diffs": [],
                            "baseline": b, "candidate": None})
        else:
            diffs = _compare_case(b, c, compare, {"bodyRules": body_rules})
            unexplained, explained = [], []
            for d in diffs:
                # Only a reason registered under `known` counts as "explained".
                # d.note is a descriptive note (e.g. "text differs", "array length differs") and must not clear a diff.
                reason = _known_reason(cid, d.field)
                if reason:
                    d.reason = reason
                    explained.append(d)
                else:
                    unexplained.append(d)
            if not diffs:
                verdict = "PASS"
            elif unexplained:
                verdict = "DIFF"
            else:
                verdict = "KNOWN"
            results.append({"id": cid, "verdict": verdict, "diffs": diffs,
                            "explained": explained, "baseline": b, "candidate": c})

    total = len(results)
    passed = sum(1 for r in results if r["verdict"] == "PASS")
    known_n = sum(1 for r in results if r["verdict"] == "KNOWN")
    diffed = sum(1 for r in results if r["verdict"] == "DIFF")
    missing = total - passed - known_n - diffed
    strict_rate = passed / total if total else 0.0
    rate = (passed + known_n) / total if total else 0.0

    # Per-dimension stats: a single verdict gets drowned out by systemic differences such as header leakage, hiding true quality
    dims = {
        "status": {"label": "HTTP status", "match": 0, "total": 0},
        "bodyContent": {"label": "Body semantics", "match": 0, "total": 0},
        "bodyEncoding": {"label": "Body encoding", "match": 0, "total": 0},
        "headers": {"label": "Header contract", "match": 0, "total": 0},
    }
    for r in results:
        if r["baseline"] is None or r["candidate"] is None:
            continue
        fields = [d.field for d in r["diffs"]]
        for key in dims:
            dims[key]["total"] += 1
        if "status" not in fields:
            dims["status"]["match"] += 1
        if not any(f == "body" or f.startswith("$") for f in fields):
            dims["bodyContent"]["match"] += 1
        if "body.encoding" not in fields:
            dims["bodyEncoding"]["match"] += 1
        if not any(f.startswith("header:") for f in fields):
            dims["headers"]["match"] += 1

    summary = {
        "total": total, "pass": passed, "known": known_n, "diff": diffed, "missing": missing,
        "parityRate": round(rate, 4), "strictRate": round(strict_rate, 4),
        "dims": dims,
        "baselineLabel": base_doc.get("meta", {}).get("label"),
        "candidateLabel": cand_doc.get("meta", {}).get("label"),
    }
    out_json = Path(args.out).with_suffix(".json")
    _write_json(out_json, {"meta": {"generatedAt": _now(), **summary}, "results": [
        {"id": r["id"], "verdict": r["verdict"],
         "diffs": [{"field": d.field, "baseline": str(d.baseline),
                    "candidate": str(d.candidate), "note": d.note,
                    "reason": d.reason, "explained": bool(d.reason)} for d in r["diffs"]]}
        for r in results
    ]})

    Path(args.out).write_text(_render_html(base_doc, cand_doc, results, summary), encoding="utf-8")

    print(f"Cases {total}: pass {passed} / known {known_n} / diff {diffed} / one-sided {missing}")
    print(f"→ Parity rate {rate:.1%} (strict {strict_rate:.1%}, excluding registered known differences)")
    print("   By dimension: " + " · ".join(
        f"{v['label']} {v['match']}/{v['total']}" for v in dims.values()))
    for r in results:
        if r["verdict"] != "PASS":
            fields = ", ".join(d.field for d in r["diffs"][:3]) or "-"
            print(f"  {r['verdict']:15s} {r['id']:32s} {fields}")
    print(f"\nReport: {args.out}\nDetails: {out_json}")

    if args.fail_on_diff and (diffed or missing):
        return 1
    return 0


# --------------------------------------------------------------------------- #
# HTML report
# --------------------------------------------------------------------------- #

_CSS = """
:root{
  --bg:#f5f6f8;--panel:#fff;--ink:#1a1f26;--muted:#5c6774;--line:#dde1e7;--code-bg:#fbfcfd;
  --ok:#1a7f37;--ok-bg:#f1faf4;--bad:#c9252d;--bad-bg:#fdf3f3;--warn:#9a6700;--warn-bg:#fff8e6;
  --accent:#2f6feb;--left-bg:#fdf3f3;--right-bg:#f1faf4;--shadow:0 1px 2px rgba(16,24,40,.06);
}
@media (prefers-color-scheme:dark){
  :root{--bg:#0e1116;--panel:#151a21;--ink:#e4ebf2;--muted:#8b98a6;--line:#252c36;--code-bg:#11161d;
  --ok:#4ac97a;--ok-bg:#12241a;--bad:#ff6b6b;--bad-bg:#2a1719;--warn:#e3b341;--warn-bg:#2a2210;
  --accent:#5b93ff;--left-bg:#2a1719;--right-bg:#12241a;--shadow:0 1px 2px rgba(0,0,0,.4);}
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1480px;margin:0 auto;padding:28px 28px 80px}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.hero{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:26px 28px;box-shadow:var(--shadow)}
.eyebrow{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
h1{margin:6px 0 6px;font-size:24px;letter-spacing:-.01em}
.sub{color:var(--muted);margin:0 0 16px}
.meta{display:flex;flex-wrap:wrap;gap:6px 22px;color:var(--muted);font-size:12.5px}
.meta b{color:var(--ink);font-weight:600}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:18px 0 0}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;box-shadow:var(--shadow)}
.card .k{font-size:12px;color:var(--muted)}
.card .v{font-size:25px;font-weight:650;margin-top:2px;letter-spacing:-.02em}
.card.ok .v{color:var(--ok)}.card.bad .v{color:var(--bad)}
.notice{margin-top:16px;border-radius:12px;padding:13px 16px;border:1px solid;font-size:13px}
.notice.ok{background:var(--ok-bg);border-color:var(--ok);color:var(--ok)}
.notice.bad{background:var(--bad-bg);border-color:var(--bad);color:var(--bad)}
h2{font-size:14px;letter-spacing:.02em;color:var(--muted);margin:32px 0 10px;font-weight:600}
.bar{display:flex;gap:8px;align-items:center;margin:0 0 10px}
button{font:inherit;font-size:12.5px;padding:6px 12px;border-radius:8px;border:1px solid var(--line);
  background:var(--panel);color:var(--ink);cursor:pointer}
button.on{background:var(--accent);border-color:var(--accent);color:#fff}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);
  border-radius:12px;overflow:hidden;box-shadow:var(--shadow);font-size:13px}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{background:var(--code-bg);font-size:12px;color:var(--muted);font-weight:600;white-space:nowrap}
tr:last-child td{border-bottom:0}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11.5px;font-weight:600;border:1px solid}
.pill.PASS{color:var(--ok);background:var(--ok-bg);border-color:var(--ok)}
.pill.DIFF{color:var(--bad);background:var(--bad-bg);border-color:var(--bad)}
.pill.ONLY_BASELINE,.pill.ONLY_CANDIDATE{color:var(--warn);background:var(--warn-bg);border-color:var(--warn)}
.pill.KNOWN{color:var(--warn);background:var(--warn-bg);border-color:var(--warn)}
tr.detail td{background:var(--code-bg);padding:0}
.detail-inner{padding:14px 16px 18px;display:grid;grid-template-columns:1fr 1fr;gap:14px}
.detail-inner .full{grid-column:1/-1}
.block{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.block .hd{font-size:11.5px;color:var(--muted);padding:6px 10px;background:var(--code-bg);border-bottom:1px solid var(--line)}
pre{margin:0;padding:10px;font-size:11.5px;line-height:1.55;white-space:pre-wrap;word-break:break-word;max-height:340px;overflow:auto}
tr.d{background:var(--left-bg)}tr.a{background:var(--right-bg)}
.difftbl{width:100%;border:0;box-shadow:none;border-radius:0;background:transparent}
.difftbl td{padding:0 8px;border:0;font-family:ui-monospace,Menlo,monospace;font-size:11.5px;white-space:pre-wrap}
.difftbl td.l{width:50%;border-right:1px solid var(--line)}
.difftbl tr.same td{color:var(--muted)}
.hint{color:var(--muted);font-size:12px;margin:8px 0 0}
"""

_JS = """
function toggleDiffOnly(btn){
  var on = btn.classList.toggle('on');
  document.querySelectorAll('tr.row').forEach(function(tr){
    if(tr.dataset.verdict === 'PASS') tr.style.display = on ? 'none' : '';
  });
}
function expandAll(btn){
  var on = !btn.classList.contains('on');
  btn.classList.toggle('on', on);
  document.querySelectorAll('tr.row').forEach(function(tr){
    var d = tr.nextElementSibling;
    if(d && d.classList.contains('detail')) d.style.display = on ? '' : 'none';
  });
}
"""


def _esc(v: Any) -> str:
    if v is None:
        return "<span style='opacity:.55'>null</span>"
    return html.escape(str(v))


def _pretty_body(entry: Optional[Dict[str, Any]], key: str = "response") -> str:
    if not entry:
        return "(missing)"
    resp = entry.get(key) or {}
    if resp.get("bodyKind") == "json":
        try:
            obj = json.loads(resp["body"], parse_float=decimal.Decimal)
            return json.dumps(obj, ensure_ascii=False, indent=2, default=str)
        except Exception:
            return resp.get("body") or ""
    return resp.get("body") or ""


def _dims_rows(summary: Dict[str, Any]) -> str:
    dims = summary.get("dims") or {}
    notes = {
        "status": "HTTP status code",
        "bodyContent": "Compared as JSON semantics, ignoring field order and numeric representation",
        "bodyEncoding": "Camel double-serializes String bodies into JSON strings",
        "headers": "Camel writes exchange / request headers into responses; MVC does not expose them",
    }
    rows = []
    for key in ("status", "bodyContent", "bodyEncoding", "headers"):
        v = dims.get(key)
        if not v:
            continue
        miss = v["total"] - v["match"]
        color = "var(--ok)" if miss == 0 else "var(--warn)"
        note = notes[key] if miss == 0 else f"{miss} differences · {notes[key]}"
        rows.append(
            f"<tr><td>{_esc(v['label'])}</td>"
            f"<td class='mono' style='color:{color};font-weight:600'>{v['match']}/{v['total']}</td>"
            f"<td style='color:var(--muted);font-size:12px'>{_esc(note)}</td></tr>")
    return "".join(rows)


def _render_html(base_doc: Dict[str, Any], cand_doc: Dict[str, Any],
                 results: List[Dict[str, Any]], summary: Dict[str, Any]) -> str:
    bmeta, cmeta = base_doc.get("meta", {}), cand_doc.get("meta", {})
    ok = summary["diff"] == 0 and summary["missing"] == 0
    parts: List[str] = []
    parts.append(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Migration Behavior Parity Report · {_esc(bmeta.get('suite'))}</title><style>{_CSS}</style></head><body><div class="wrap">
<div class="hero">
  <div class="eyebrow">Behavior Parity · Black-box recording comparison</div>
  <h1>{_esc(bmeta.get('suite'))} · Pre/post-migration behavior parity</h1>
  <p class="sub">Same cases, same order, both sides started from a clean state; HTTP responses compared field by field.</p>
  <div class="meta">
    <span>Baseline <b>{_esc(bmeta.get('label'))}</b> · {_esc(bmeta.get('recordedAt'))} · {_esc(bmeta.get('baseUrl'))}</span>
    <span>Candidate <b>{_esc(cmeta.get('label'))}</b> · {_esc(cmeta.get('recordedAt'))} · {_esc(cmeta.get('baseUrl'))}</span>
    <span>Case set <b>{_esc(Path(bmeta.get('casesFile') or '').name)}</b> · sha {_esc(bmeta.get('casesSha256'))}</span>
  </div>
  <div class="cards">
    <div class="card"><div class="k">Total cases</div><div class="v">{summary['total']}</div></div>
    <div class="card ok"><div class="k">In parity</div><div class="v">{summary['pass']}</div></div>
    <div class="card"><div class="k">Known differences</div><div class="v">{summary['known']}</div>
      <div class="h" style="font-size:11px;color:var(--muted)">Registered as known deviations</div></div>
    <div class="card {'bad' if summary['diff'] else ''}"><div class="k">Unexplained differences</div><div class="v">{summary['diff']}</div></div>
    <div class="card {'bad' if summary['missing'] else ''}"><div class="k">Missing on one side</div><div class="v">{summary['missing']}</div></div>
    <div class="card {'ok' if ok else 'bad'}"><div class="k">Parity rate</div><div class="v">{summary['parityRate']:.1%}</div>
      <div style="font-size:11px;color:var(--muted)">Strict {summary['strictRate']:.1%}</div></div>
  </div>
  <div class="notice {'ok' if ok else 'bad'}">
    {('All cases have identical response status and body semantics' + ('; %d cases have only registered known deviations.' % summary['known'] if summary['known'] else '.') + ' The migration can be treated as preserving externally visible behavior.')
      if ok else 'Unresolved differences remain. They fall into three categories: <b>representational differences</b> (ID generation, field order, timestamp format) absorbed explicitly by normalization rules; <b>known deviations</b> (e.g. Camel leaking exchange headers into HTTP responses) must be registered case by case with a reason — rules must not be relaxed wholesale; <b>behavioral differences</b> (status codes, business fields, branch outcomes) must be fixed in code.'}
  </div>
</div>
<h2>Parity by dimension</h2>
<div class="overview" style="box-shadow:none">
  <table><thead><tr><th style="width:130px">Dimension</th><th style="width:110px">Match / Total</th>
  <th>Criteria</th></tr></thead><tbody>{_dims_rows(summary)}</tbody></table>
</div>
<h2>Case details</h2>
<div class="bar">
  <button onclick="toggleDiffOnly(this)">Differences only</button>
  <button onclick="expandAll(this)">Expand all</button>
  <span class="hint">Click any row to view the full request and both responses</span>
</div>
<table><thead><tr><th style="width:240px">Case</th><th style="width:152px">routeId</th><th>Request</th>
<th style="width:88px">Verdict</th><th>Diff fields</th></tr></thead><tbody>""")

    for idx, r in enumerate(results):
        b, c = r["baseline"], r["candidate"]
        req = (b or c or {}).get("request") or {}
        method = req.get("method", "")
        path = req.get("path") or req.get("url", "")
        rid = (b or c or {}).get("routeId") or "—"
        desc = (b or c or {}).get("description") or ""
        fields = ", ".join(d.field for d in r["diffs"][:4]) or "—"
        parts.append(f"""<tr class="row" data-verdict="{r['verdict']}" onclick="var d=this.nextElementSibling;d.style.display=d.style.display==='none'?'':'none'">
<td><div class="mono" style="font-size:12px">{_esc(r['id'])}</div>
<div class="hint" style="margin:2px 0 0">{_esc(desc)}</div></td>
<td class="mono" style="font-size:11px;line-height:1.35">{_esc(rid)}</td>
<td class="mono" style="font-size:11.5px">{_esc(method)} {_esc(path)}</td>
<td><span class="pill {r['verdict']}">{r['verdict']}</span></td>
<td class="mono" style="font-size:11px">{_esc(fields)}</td></tr>
<tr class="detail" style="display:none"><td colspan="5"><div class="detail-inner">""")

        # Request
        req_body = req.get("body")
        parts.append(f"""<div class="full block"><div class="hd">Request · {_esc(method)} {_esc(path)}</div>
<pre>{_esc(json.dumps(req_body, ensure_ascii=False, indent=2) if isinstance(req_body, (dict, list)) else (req_body or '(no body)'))}</pre></div>""")

        # Diff table
        if r["diffs"]:
            rows = []
            for d in r["diffs"]:
                if d.reason:
                    tag = (f" <span style='color:var(--warn)'>Registered: {_esc(d.reason)}</span>")
                elif d.note:
                    tag = f" <span style='color:var(--muted)'>({_esc(d.note)})</span>"
                else:
                    tag = ""
                rows.append(f"<tr><td class='l'><b>{_esc(d.field)}</b>{tag}</td><td></td></tr>")
                rows.append(f"<tr class='d'><td class='l'>{_esc(d.baseline)}</td><td class='l' style='border:0'>{_esc(d.candidate)}</td></tr>")
            parts.append(f"""<div class="full block"><div class="hd">Field differences · left = baseline, right = candidate</div>
<table class="difftbl">{''.join(rows)}</table></div>""")
        else:
            # Text-level diff (gives visibility even when semantics match but formatting differs)
            bb, cb = _pretty_body(b), _pretty_body(c)
            if bb != cb:
                rows = []
                for left, right, mark in _text_diff_rows(bb, cb):
                    cls = {"same": "same", "left": "d", "right": "a"}[mark]
                    rows.append(f"<tr class='{cls}'><td class='l'>{_esc(left)}</td><td class='l' style='border:0'>{_esc(right)}</td></tr>")
                parts.append(f"""<div class="full block"><div class="hd">Response body text diff (JSON semantics match; representation differs only)</div>
<table class="difftbl">{''.join(rows)}</table></div>""")

        parts.append(f"""<div class="block"><div class="hd">Baseline · {_esc(bmeta.get('label'))} · HTTP {_esc((b or {}).get('response', {}).get('status'))}</div>
<pre>{_esc(_pretty_body(b))}</pre></div>
<div class="block"><div class="hd">Candidate · {_esc(cmeta.get('label'))} · HTTP {_esc((c or {}).get('response', {}).get('status'))}</div>
<pre>{_esc(_pretty_body(c))}</pre></div></div></td></tr>""")

    parts.append(f"""</tbody></table>
<p class="hint" style="margin-top:18px">Generated at {_now()} · camel_parity.py</p>
</div><script>{_JS}</script></body></html>""")
    return "".join(parts)


# --------------------------------------------------------------------------- #
# scan: entrypoint inventory
# --------------------------------------------------------------------------- #

_EXTERNAL = {
    "servlet": "http", "jetty": "http", "undertow": "http", "netty-http": "http",
    "rest": "http", "platform-http": "http",
    "jms": "jms", "activemq": "jms", "amqp": "jms", "sjms": "jms", "sjms2": "jms",
    "file": "file", "ftp": "file", "sftp": "file", "smb": "file", "ftps": "file",
    "kafka": "kafka", "timer": "clock", "quartz": "clock", "cron": "clock",
    "sql": "sql", "jdbc": "sql", "http": "http-client", "https": "http-client",
}
_INTERNAL = {"direct", "seda", "vm", "mock", "stub", "dataset", "bean", "class"}

_FROM_JAVA = re.compile(r'from(?:F)?\(\s*"([^"]+)"')
_FROM_XML = re.compile(r'<from\s+uri="([^"]+)"')
_REST_JAVA = re.compile(r'\brest\(\s*"([^"]*)"')
_REST_XML = re.compile(r'<rest\s+[^>]*?path="([^"]*)"', re.S)
_AUTOSTART_OFF = re.compile(r'autoStartup\(\s*false\s*\)')
_XML_AUTOSTART_OFF = re.compile(r'autoStartup="false"')


def _classify(uri: str) -> str:
    scheme = uri.split(":", 1)[0].lower()
    scheme = scheme.split("?")[0]
    if scheme in _INTERNAL:
        return "internal"
    if scheme in _EXTERNAL:
        return "external"
    return "unknown"


def cmd_scan(args: argparse.Namespace) -> int:
    root = Path(args.project)
    if not root.exists():
        sys.stderr.write(f"Directory does not exist: {root}\n")
        return 2
    entries: List[Dict[str, Any]] = []
    for path in sorted(list(root.rglob("*.java")) + list(root.rglob("*.xml"))):
        if "target" in path.parts or (
                "/test/" in str(path).replace("\\", "/") and not args.include_tests):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        is_xml = path.suffix == ".xml"
        for m in (_FROM_XML if is_xml else _FROM_JAVA).finditer(text):
            uri = m.group(1)
            line_no = text[: m.start()].count("\n") + 1
            # Scope to this from(...) statement chain only, so autoStartup(false) on a later route is not attributed here
            tail = text[m.end():]
            nxt = tail.find("from(") if not is_xml else tail.find("<from")
            window = tail[:nxt] if nxt >= 0 else tail
            disabled = bool((_XML_AUTOSTART_OFF if is_xml else _AUTOSTART_OFF).search(window))
            kind = _classify(uri)
            entries.append({
                "uri": uri,
                "kind": kind,
                "driver": _EXTERNAL.get(uri.split(":", 1)[0].lower(), "none"),
                "file": str(path.relative_to(root)),
                "line": line_no,
                "autoStartup": not disabled,
            })
        for m in (_REST_XML if is_xml else _REST_JAVA).finditer(text):
            entries.append({
                "uri": f"rest:{m.group(1) or '/'}",
                "kind": "external",
                "driver": "http",
                "file": str(path.relative_to(root)),
                "line": text[: m.start()].count("\n") + 1,
                "autoStartup": True,
                "note": "REST DSL block; see cases for concrete paths",
            })

    def _is_drivable(e: Dict[str, Any]) -> bool:
        return e["kind"] == "external" and e["autoStartup"] and e["driver"] in ("http", "jms", "file")

    drivable = [e for e in entries if _is_drivable(e)]
    summary = {
        "project": str(root),
        "scannedAt": _now(),
        "entrypoints": len(entries),
        "external": sum(1 for e in entries if e["kind"] == "external"),
        "internal": sum(1 for e in entries if e["kind"] == "internal"),
        "drivable": len(drivable),
        "byDriver": {},
        "notDrivable": [
            {"uri": e["uri"], "reason": ("autoStartup=false, disabled by default" if not e["autoStartup"]
                                         else f"driver={e['driver']}; requires clock advancement or external middleware")}
            for e in entries if not _is_drivable(e) and e["kind"] != "internal"
        ],
    }
    for e in drivable:
        summary["byDriver"][e["driver"]] = summary["byDriver"].get(e["driver"], 0) + 1

    doc = {"meta": summary, "entrypoints": entries}
    _write_json(Path(args.out), doc)
    print(f"{summary['entrypoints']} entrypoints: external {summary['external']} / internal {summary['internal']}")
    print(f"Directly black-box drivable: {summary['drivable']}: " +
          ", ".join(f"{k}={v}" for k, v in sorted(summary["byDriver"].items())))
    if summary["notDrivable"]:
        print(f"Not directly drivable: {len(summary['notDrivable'])} (requires clock / external middleware):")
        for item in summary["notDrivable"][:8]:
            print(f"  - {item['uri']}  ({item['reason']})")
    print(f"\nWrote {args.out}")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Camel → MVC behavior parity: record / replay / diff")
    sub = p.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("scan", help="Inventory route entrypoints and assess black-box drivability")
    ps.add_argument("--project", required=True)
    ps.add_argument("--out", default="parity/entrypoints.json")
    ps.add_argument("--include-tests", action="store_true")
    ps.set_defaults(func=cmd_scan)

    pr = sub.add_parser("record", help="Execute cases and record inputs/outputs")
    pr.add_argument("--cases", required=True)
    pr.add_argument("--base", required=True, help="Service base URL, e.g. http://localhost:8080")
    pr.add_argument("--label", default="unknown")
    pr.add_argument("--out", required=True)
    pr.add_argument("--timeout", type=float, default=15.0)
    pr.set_defaults(func=cmd_record)

    pd = sub.add_parser("diff", help="Compare two traces and generate an HTML report")
    pd.add_argument("--baseline", required=True)
    pd.add_argument("--candidate", required=True)
    pd.add_argument("--out", default="parity/parity-report.html")
    pd.add_argument("--fail-on-diff", action="store_true")
    pd.set_defaults(func=cmd_diff)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
