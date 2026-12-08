#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
camel_parity.py — 迁移前后行为一致性验证（黑盒录制 / 回放 / 比对）。

做法是工业界常说的 Golden Master（黄金基线）：
  1. scan   盘点 Camel 工程的入口端点，判定哪些能被外部黑盒驱动；
  2. record 用同一份 cases 打真实服务，把「请求 → 响应」整条链路存成 trace；
  3. diff   把基线（Camel）与候选（MVC）两份 trace 逐字段比对，出 HTML 报告。

关键约束：两侧必须从**同一个干净状态**开始跑同一份 cases、同一顺序。
否则 ID 自增、列表顺序、库存扣减都会漂移，比出来的差异没有意义。

用法：
  python tools/camel_parity.py scan   --project samples/camel-omnibus --out parity/entrypoints.json
  python tools/camel_parity.py record --cases parity/cases.json --base http://localhost:8080 \
                                      --label camel --out parity/baseline/camel.trace.json
  python tools/camel_parity.py diff   --baseline parity/baseline/camel.trace.json \
                                      --candidate parity/candidate/mvc.trace.json \
                                      --out parity/parity-report.html --fail-on-diff

退出码：
  0  全部一致（或未开 --fail-on-diff）
  1  存在行为差异
  2  用例集 / 输入文件有问题
  3  record 时有请求失败（网络层，非断言层）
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
    sys.stderr.write("需要 requests：pip install requests\n")
    raise

MAX_BODY = 64 * 1024          # trace 里单条 body 上限，超出存 hash
JSON_DIFF_LIMIT = 40          # 单个用例最多列出的差异条目


# --------------------------------------------------------------------------- #
# 通用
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
    """超长 body 截断，返回 (内容, 是否截断, 全量 hash)。"""
    if len(text) <= MAX_BODY:
        return text, False, None
    return text[:MAX_BODY], True, _sha(text)


def _lower_headers(headers: MappingLike) -> Dict[str, str]:
    return {str(k).lower(): str(v) for k, v in dict(headers).items()}


MappingLike = Any


# --------------------------------------------------------------------------- #
# cases：变量替换 / JSON 取值
# --------------------------------------------------------------------------- #

_VAR_RE = re.compile(r"\$\{([A-Za-z0-9_.\-]+)\}")


def _subst(value: Any, variables: Dict[str, Any], missing: Optional[List[str]] = None) -> Any:
    """把 ${var} 替换进字符串；整串就是 ${var} 时保留原类型（数字/布尔）。

    `missing` 非 None 时，未解析的变量名会被收集进去——调用方据此报错。
    静默替换成 None 会把后续请求打成 /orders/None，两侧都 404 就判成「一致」。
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
            # 变量不存在，或 capture 取值失败留下的 None：都必须报出来，
            # 否则请求会被打成 /orders/None，两侧同样 404 → 假绿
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
    """支持 $.a.b / $.items[0].id / $[0].id；header:Name 由调用方处理。"""
    if not expr.startswith("$"):
        raise ValueError(f"capture 表达式需以 $ 开头：{expr}")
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
    """从响应里取 capture 声明的变量。

    取不到就往 `problems` 里记一条，绝不静默返回 None：
    静默失败会让后续请求变成 /orders/None，两侧同样 404 → 报告全绿但用例链没跑通。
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
                problems.append(f"capture {name}: 响应头 {hname} 不存在")
        elif expr == "$status":
            val = resp.get("status")
            if val is None:
                problems.append(f"capture {name}: 响应没有状态码（请求可能失败）")
        elif body_json is None:
            problems.append(
                f"capture {name}: 响应体不是 JSON（bodyKind={resp.get('bodyKind')}），"
                f"无法用 {expr} 取值")
        else:
            try:
                val = _json_path(body_json, expr)
            except ValueError as exc:
                problems.append(f"capture {name}: {exc}")
                continue
            if val is None:
                problems.append(f"capture {name}: 路径 {expr} 在响应体里取不到值")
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
        # 变量没解析出来就发请求，等于把 /orders/None 打到服务上；
        # 两侧都这样就会得到「一致」的假绿结果
        return ({"method": None, "url": None, "path": None, "headers": {}},
                {"status": None, "headers": {}, "body": None,
                 "bodyKind": "error", "durationMs": None},
                f"未解析的变量 ${{...}}：{', '.join(sorted(set(missing)))}"
                f"（前置用例的 capture 没取到值，用例链已断）")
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
    except Exception as exc:  # 网络层失败要单独标记，不能算「行为差异」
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
        sys.stderr.write("cases 为空\n")
        return 2

    session = requests.Session()
    variables: Dict[str, Any] = dict(cases_doc.get("vars") or {})

    # 干净状态：先跑 reset（HTTP 或 shell），失败则中止
    reset = cases_doc.get("reset")
    if reset:
        if reset.get("command"):
            proc = subprocess.run(reset["command"], shell=True, capture_output=True, text=True)
            if proc.returncode != 0:
                sys.stderr.write(f"reset 命令失败：{proc.stderr.strip()}\n")
                return 2
        if reset.get("http"):
            spec = _subst(reset["http"], variables)
            r = session.request(spec.get("method", "POST"),
                                args.base.rstrip("/") + "/" + str(spec.get("path", "")).lstrip("/"),
                                json=spec.get("body"), timeout=args.timeout)
            if r.status_code >= 400:
                sys.stderr.write(f"reset 接口返回 {r.status_code}：{r.text[:200]}\n")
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
            # 只把成功取到的值放进变量表，取不到的不能污染后续请求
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
            # 比对契约随 trace 一起归档：半年后回看，仍知道当时按什么规则判定
            "compare": cases_doc.get("compare"),
            "known": cases_doc.get("known"),
            "normalize": cases_doc.get("normalize"),
        },
        "cases": trace_cases,
    }
    _write_json(Path(args.out), trace)
    print(f"\n写入 {args.out}：{len(trace_cases)} 条，失败 {failures} 条")
    return 3 if failures else 0


# --------------------------------------------------------------------------- #
# diff：字段级比较
# --------------------------------------------------------------------------- #

@dataclass
class FieldDiff:
    field: str
    baseline: Any
    candidate: Any
    note: str = ""          # 描述性说明（为什么不同），不参与「是否已解释」的判定
    reason: str = ""        # 登记在 cases.json known 里的理由；有它才算「已解释」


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
                out.append(FieldDiff(f"{path}.{key}", "<absent>", b[key], "仅候选侧存在"))
            elif key not in b:
                out.append(FieldDiff(f"{path}.{key}", a[key], "<absent>", "仅基线侧存在"))
            else:
                _json_diff(a[key], b[key], f"{path}.{key}", out, limit)
            if len(out) >= limit:
                return
        return
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(FieldDiff(f"{path}.length", len(a), len(b), "数组长度不同"))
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
            # charset / boundary 属传输细节，只比 media type
            bv = (bv or "").split(";")[0].strip().lower()
            cv = (cv or "").split(";")[0].strip().lower()
        if bv != cv:
            # 不再自动把「基线有、候选没有」的 header 判成「Camel 泄露内部 header」：
            # customerTier 是内部泄露，x-trace-id / x-rate-limit-remaining 是对外契约，
            # 脚本无法区分。一律要求在 cases.json 的 known 里按头名显式登记。
            diffs.append(FieldDiff(f"header:{h}", bv or None, cv or None))

    rules = ctx.get("bodyRules") or []
    bb = _normalize_body(base["response"].get("body"), rules)
    cb = _normalize_body(cand["response"].get("body"), rules)
    if bb == cb:
        return diffs

    if compare.get("jsonSemantic", True):
        bok, bj = _decode_json(bb)
        cok, cj = _decode_json(cb)
        # Camel REST 在 bindingMode=json 下会把 String body 再序列化一次：
        # 响应体是 "{\"error\":...}" 这个 JSON 字符串，而不是对象。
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
                "json-string（二次编码）" if b_double else "json-object",
                "json-string（二次编码）" if c_double else "json-object",
                "Camel REST 把 String body 二次 JSON 编码，调用方需双重 parse；"
                "MVC 输出标准对象。属有意修正，需确认下游解析逻辑"))
        if bok and cok and not isinstance(bj, str) and not isinstance(cj, str):
            before = len(diffs)
            _json_diff(bj, cj, "$", diffs, JSON_DIFF_LIMIT)
            if len(diffs) == before:
                return diffs       # 仅编码层差异，内容一致
            return diffs

    if bb != cb:
        diffs.append(FieldDiff("body", bb, cb, "文本不同"))
    return diffs


def _text_diff_rows(a: str, b: str) -> List[Tuple[str, str, str]]:
    """返回 (左边行, 右边行, 标记)，标记 ∈ same / left / right。"""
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

    # 门禁一：两侧必须是同一份用例。否则比的不是同一批请求，结论无意义
    b_sha, c_sha = base_meta.get("casesSha256"), cand_meta.get("casesSha256")
    if b_sha and c_sha and b_sha != c_sha:
        sys.stderr.write(
            f"[fail] 两侧用例集不一致：baseline={b_sha} candidate={c_sha}\n"
            f"       录制必须用同一份 cases.json（同一顺序、同一内容），否则比对无意义。\n")
        return 2
    if not (b_sha and c_sha):
        sys.stderr.write("[warn] trace 里没有 casesSha256，无法证明两侧用的是同一份用例。"
                         "请用当前版本重新 record。\n")

    # 门禁二：录制阶段有失败（网络不通 / capture 取不到值）就不能拿来判一致
    for label, meta in (("baseline", base_meta), ("candidate", cand_meta)):
        n = meta.get("failures") or 0
        if n:
            sys.stderr.write(
                f"[fail] {label} 录制时有 {n} 条失败（网络错误或 capture 取不到值）。"
                f"服务没起来 / 用例链断掉时，两侧同样失败会被判成「一致」。先修好再比对。\n")
            return 2
    for label, doc in (("baseline", base_doc), ("candidate", cand_doc)):
        bad = [c.get("id") for c in doc.get("cases", [])
               if (c.get("response") or {}).get("bodyKind") == "error" or c.get("error")]
        if bad:
            sys.stderr.write(f"[fail] {label} 有 {len(bad)} 条用例没拿到响应：{', '.join(map(str, bad[:8]))}\n")
            return 2

    # 比对契约只认 baseline 侧：候选侧是被审查方，不能自己定义什么算「可接受差异」
    compare = {"status": True, "headers": "*", "jsonSemantic": True}
    compare.update(base_meta.get("compare") or {})
    body_rules = (base_meta.get("normalize") or {}).get("body") or []
    known = list(base_meta.get("known") or [])
    cand_known = cand_meta.get("known") or []
    if cand_known and cand_known != known:
        sys.stderr.write(
            f"[warn] 候选侧 trace 带了 {len(cand_known)} 条与基线不同的 known，已忽略。"
            f"known 只能由 baseline 侧（cases.json）登记。\n")

    def _known_reason(cid: str, field: str) -> Optional[str]:
        for item in known:
            pat = str(item.get("case", "*"))
            fpat = str(item.get("field", "*"))
            if fnmatch.fnmatchcase(cid, pat) and fnmatch.fnmatchcase(field, fpat):
                return item.get("reason") or "已登记差异"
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
                # 只有登记在 known 里的理由才算「已解释」。
                # d.note 是描述性说明（如「文本不同」「数组长度不同」），不能拿来放行。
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

    # 分维度统计：单一 verdict 会被「header 泄露」这类系统性差异淹没，看不到真实质量
    dims = {
        "status": {"label": "状态码", "match": 0, "total": 0},
        "bodyContent": {"label": "响应体语义", "match": 0, "total": 0},
        "bodyEncoding": {"label": "响应体编码", "match": 0, "total": 0},
        "headers": {"label": "响应头契约", "match": 0, "total": 0},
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

    print(f"用例 {total}：一致 {passed} / 已解释 {known_n} / 差异 {diffed} / 单侧缺失 {missing}")
    print(f"→ 行为一致率 {(rate):.1%}（严格 {strict_rate:.1%}，不含已登记差异）")
    print("   分维度：" + " · ".join(
        f"{v['label']} {v['match']}/{v['total']}" for v in dims.values()))
    for r in results:
        if r["verdict"] != "PASS":
            fields = ", ".join(d.field for d in r["diffs"][:3]) or "-"
            print(f"  {r['verdict']:15s} {r['id']:32s} {fields}")
    print(f"\n报告：{args.out}\n明细：{out_json}")

    if args.fail_on_diff and (diffed or missing):
        return 1
    return 0


# --------------------------------------------------------------------------- #
# HTML 报告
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
        return "（缺失）"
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
        "status": "HTTP 状态码",
        "bodyContent": "按 JSON 语义比较，忽略字段顺序与数字表示",
        "bodyEncoding": "Camel 把 String body 二次序列化为 JSON 字符串",
        "headers": "Camel 将 exchange / 请求 header 写入响应，MVC 不暴露",
    }
    rows = []
    for key in ("status", "bodyContent", "bodyEncoding", "headers"):
        v = dims.get(key)
        if not v:
            continue
        miss = v["total"] - v["match"]
        color = "var(--ok)" if miss == 0 else "var(--warn)"
        note = notes[key] if miss == 0 else f"{miss} 条差异 · {notes[key]}"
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
    parts.append(f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>迁移行为一致性报告 · {_esc(bmeta.get('suite'))}</title><style>{_CSS}</style></head><body><div class="wrap">
<div class="hero">
  <div class="eyebrow">Behavior Parity · 黑盒录制比对</div>
  <h1>{_esc(bmeta.get('suite'))} · 迁移前后行为一致性</h1>
  <p class="sub">同一份用例、同一顺序、两侧各自从干净状态启动，逐字段比对 HTTP 响应。</p>
  <div class="meta">
    <span>基线 <b>{_esc(bmeta.get('label'))}</b> · {_esc(bmeta.get('recordedAt'))} · {_esc(bmeta.get('baseUrl'))}</span>
    <span>候选 <b>{_esc(cmeta.get('label'))}</b> · {_esc(cmeta.get('recordedAt'))} · {_esc(cmeta.get('baseUrl'))}</span>
    <span>用例集 <b>{_esc(Path(bmeta.get('casesFile') or '').name)}</b> · sha {_esc(bmeta.get('casesSha256'))}</span>
  </div>
  <div class="cards">
    <div class="card"><div class="k">用例总数</div><div class="v">{summary['total']}</div></div>
    <div class="card ok"><div class="k">行为一致</div><div class="v">{summary['pass']}</div></div>
    <div class="card"><div class="k">已解释差异</div><div class="v">{summary['known']}</div>
      <div class="h" style="font-size:11px;color:var(--muted)">登记为已知偏差</div></div>
    <div class="card {'bad' if summary['diff'] else ''}"><div class="k">未解释差异</div><div class="v">{summary['diff']}</div></div>
    <div class="card {'bad' if summary['missing'] else ''}"><div class="k">单侧缺失</div><div class="v">{summary['missing']}</div></div>
    <div class="card {'ok' if ok else 'bad'}"><div class="k">一致率</div><div class="v">{summary['parityRate']:.1%}</div>
      <div style="font-size:11px;color:var(--muted)">严格 {summary['strictRate']:.1%}</div></div>
  </div>
  <div class="notice {'ok' if ok else 'bad'}">
    {('所有用例的响应状态与响应体语义完全一致' + ('；另有 %d 条仅有已登记的已知偏差。' % summary['known'] if summary['known'] else '。') + '可以认为迁移未改变外部可见行为。')
      if ok else '存在未收敛的差异。差异分三类：<b>表示差异</b>（ID 生成、字段顺序、时间格式）用归一化规则显式吸收；<b>已知偏差</b>（如 Camel 把 exchange header 泄露进 HTTP 响应）必须逐条登记原因，不能笼统放宽规则；<b>行为差异</b>（状态码、业务字段、分支结果）必须回到代码修复。'}
  </div>
</div>
<h2>分维度一致性</h2>
<div class="overview" style="box-shadow:none">
  <table><thead><tr><th style="width:130px">维度</th><th style="width:110px">一致 / 总数</th>
  <th>判定口径</th></tr></thead><tbody>{_dims_rows(summary)}</tbody></table>
</div>
<h2>用例明细</h2>
<div class="bar">
  <button onclick="toggleDiffOnly(this)">只看差异</button>
  <button onclick="expandAll(this)">展开全部</button>
  <span class="hint">点击任意行查看请求与两侧响应全文</span>
</div>
<table><thead><tr><th style="width:240px">用例</th><th style="width:152px">routeId</th><th>请求</th>
<th style="width:88px">判定</th><th>差异字段</th></tr></thead><tbody>""")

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

        # 请求
        req_body = req.get("body")
        parts.append(f"""<div class="full block"><div class="hd">请求 · {_esc(method)} {_esc(path)}</div>
<pre>{_esc(json.dumps(req_body, ensure_ascii=False, indent=2) if isinstance(req_body, (dict, list)) else (req_body or '（无 body）'))}</pre></div>""")

        # 差异表
        if r["diffs"]:
            rows = []
            for d in r["diffs"]:
                if d.reason:
                    tag = (f" <span style='color:var(--warn)'>已登记：{_esc(d.reason)}</span>")
                elif d.note:
                    tag = f" <span style='color:var(--muted)'>（{_esc(d.note)}）</span>"
                else:
                    tag = ""
                rows.append(f"<tr><td class='l'><b>{_esc(d.field)}</b>{tag}</td><td></td></tr>")
                rows.append(f"<tr class='d'><td class='l'>{_esc(d.baseline)}</td><td class='l' style='border:0'>{_esc(d.candidate)}</td></tr>")
            parts.append(f"""<div class="full block"><div class="hd">字段差异 · 左=基线，右=候选</div>
<table class="difftbl">{''.join(rows)}</table></div>""")
        else:
            # 文本级 diff（语义一致但格式不同时也给个视野）
            bb, cb = _pretty_body(b), _pretty_body(c)
            if bb != cb:
                rows = []
                for left, right, mark in _text_diff_rows(bb, cb):
                    cls = {"same": "same", "left": "d", "right": "a"}[mark]
                    rows.append(f"<tr class='{cls}'><td class='l'>{_esc(left)}</td><td class='l' style='border:0'>{_esc(right)}</td></tr>")
                parts.append(f"""<div class="full block"><div class="hd">响应体文本差异（JSON 语义一致，仅表示层不同）</div>
<table class="difftbl">{''.join(rows)}</table></div>""")

        parts.append(f"""<div class="block"><div class="hd">基线 · {_esc(bmeta.get('label'))} · HTTP {_esc((b or {}).get('response', {}).get('status'))}</div>
<pre>{_esc(_pretty_body(b))}</pre></div>
<div class="block"><div class="hd">候选 · {_esc(cmeta.get('label'))} · HTTP {_esc((c or {}).get('response', {}).get('status'))}</div>
<pre>{_esc(_pretty_body(c))}</pre></div></div></td></tr>""")

    parts.append(f"""</tbody></table>
<p class="hint" style="margin-top:18px">生成时间 {_now()} · camel_parity.py</p>
</div><script>{_JS}</script></body></html>""")
    return "".join(parts)


# --------------------------------------------------------------------------- #
# scan：入口盘点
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
        sys.stderr.write(f"目录不存在：{root}\n")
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
            # 只看本条 from(...) 语句链，避免把后面 route 的 autoStartup(false) 算进来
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
                "note": "REST DSL 块，具体路径见 cases",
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
            {"uri": e["uri"], "reason": ("autoStartup=false，默认不启动" if not e["autoStartup"]
                                         else f"driver={e['driver']}，需时钟推进或外部中间件")}
            for e in entries if not _is_drivable(e) and e["kind"] != "internal"
        ],
    }
    for e in drivable:
        summary["byDriver"][e["driver"]] = summary["byDriver"].get(e["driver"], 0) + 1

    doc = {"meta": summary, "entrypoints": entries}
    _write_json(Path(args.out), doc)
    print(f"入口 {summary['entrypoints']} 个：外部 {summary['external']} / 内部 {summary['internal']}")
    print(f"可直接黑盒驱动 {summary['drivable']} 个：" +
          ", ".join(f"{k}={v}" for k, v in sorted(summary["byDriver"].items())))
    if summary["notDrivable"]:
        print(f"不可直接驱动 {len(summary['notDrivable'])} 个（需时钟/外部中间件）：")
        for item in summary["notDrivable"][:8]:
            print(f"  - {item['uri']}  ({item['reason']})")
    print(f"\n写入 {args.out}")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Camel → MVC 行为一致性：录制 / 回放 / 比对")
    sub = p.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("scan", help="盘点 route 入口，判断黑盒可驱动性")
    ps.add_argument("--project", required=True)
    ps.add_argument("--out", default="parity/entrypoints.json")
    ps.add_argument("--include-tests", action="store_true")
    ps.set_defaults(func=cmd_scan)

    pr = sub.add_parser("record", help="执行 cases，记录输入输出")
    pr.add_argument("--cases", required=True)
    pr.add_argument("--base", required=True, help="服务根地址，如 http://localhost:8080")
    pr.add_argument("--label", default="unknown")
    pr.add_argument("--out", required=True)
    pr.add_argument("--timeout", type=float, default=15.0)
    pr.set_defaults(func=cmd_record)

    pd = sub.add_parser("diff", help="对比两份 trace，生成 HTML")
    pd.add_argument("--baseline", required=True)
    pd.add_argument("--candidate", required=True)
    pd.add_argument("--out", default="parity/parity-report.html")
    pd.add_argument("--fail-on-diff", action="store_true")
    pd.set_defaults(func=cmd_diff)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
