#!/usr/bin/env python3
"""Execute API test cases sequentially and tag each HTTP request with X-Tape-Trace-Id.

Cases file format (JSON):
{
  "cases": [
    {
      "id": "orders-create-happy",          # required, unique, safe for HTTP header, used as trace id
      "method": "POST",                     # default GET (http cases)
      "path": "/api/orders",                # or "url": "http://.../absolute"
      "headers": {"Authorization": "Bearer ..."},
      "body": {"customer": "alice"},        # object -> JSON; string -> raw; omit for no body
      "expectStatus": 201,                  # optional int or list of ints; recorded regardless, mismatch marks case failed
      "setup": ["curl -fsS ..."],           # optional shell commands executed before the request
      "settleMs": 0,                        # optional wait after the case (useful for async MQ consumers)
      "kind": "http",                       # optional; "trigger" runs only the "command" (MQ producer) and no HTTP call
      "disabled": false                     # optional; true -> skipped (used for unfinished drafts)
    }
  ]
}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def has_header(headers: dict, name: str) -> bool:
    low = name.lower()
    return any(k.lower() == low for k in headers)


def run_shell(cmd: str, timeout: float):
    try:
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "")[-500:], (proc.stderr or "")[-500:]
    except subprocess.TimeoutExpired:
        return 124, "", "setup command timed out"


def execute_case(case: dict, base_url: str, timeout_s: float, trace_header: str, default_headers: dict) -> dict:
    cid = str(case["id"])
    kind = (case.get("kind") or "http").lower()
    started = time.time()
    result = {
        "id": cid,
        "kind": kind,
        "method": case.get("method", "GET" if kind == "http" else "TRIGGER"),
        "path": case.get("path"),
        "status": None,
        "expectedStatus": case.get("expectStatus"),
        "ok": True,
        "durationMs": 0,
        "responseBytes": 0,
        "responseSha256": None,
        "error": None,
    }

    if kind in ("trigger", "mq"):
        command = case.get("command")
        if not command:
            result["ok"] = False
            result["error"] = "trigger case requires 'command'"
        else:
            rc, out, err = run_shell(command, timeout_s)
            result["status"] = rc
            if rc != 0:
                result["ok"] = False
                result["error"] = f"command exited {rc}: {err.strip() or out.strip()}"
            result["command"] = command
    elif kind == "http":
        headers = dict(default_headers)
        for k, v in (case.get("headers") or {}).items():
            headers[k] = str(v)
        trace_id = str(case.get("traceId") or cid)
        headers[trace_header] = trace_id

        for cmd in case.get("setup") or []:
            rc, out, err = run_shell(cmd, timeout_s)
            if rc != 0:
                result["ok"] = False
                result["error"] = f"setup failed ({rc}): {err.strip() or out.strip()}"
                break

        if result["ok"]:
            path = case.get("path") or "/"
            url = case.get("url") or (base_url.rstrip("/") + (path if path.startswith("/") else "/" + path))
            result["path"] = path
            data = None
            if "body" in case and case["body"] is not None:
                body = case["body"]
                if isinstance(body, (dict, list)):
                    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    if not has_header(headers, "Content-Type"):
                        headers["Content-Type"] = "application/json"
                elif isinstance(body, str):
                    data = body.encode("utf-8")
                else:
                    result["ok"] = False
                    result["error"] = "body must be an object, array or string"
            if result["ok"]:
                req = urllib.request.Request(url, data=data, method=case.get("method", "GET").upper(), headers=headers)
                try:
                    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                        payload = resp.read()
                        result["status"] = resp.status
                except urllib.error.HTTPError as e:
                    payload = e.read()
                    result["status"] = e.code
                except Exception as e:  # connection refused, timeout, ...
                    payload = b""
                    result["ok"] = False
                    result["error"] = f"{type(e).__name__}: {e}"
                result["responseBytes"] = len(payload)
                result["responseSha256"] = hashlib.sha256(payload).hexdigest() if payload else None
    else:
        result["ok"] = False
        result["error"] = f"unsupported kind: {kind}"

    expected = result.get("expectedStatus")
    if result["ok"] is not False and expected is not None:
        allowed = expected if isinstance(expected, list) else [expected]
        if result["status"] not in allowed:
            result["ok"] = False
            result["error"] = f"expected status {allowed}, got {result['status']}"

    settle = float(case.get("settleMs") or 0) / 1000.0
    if settle > 0:
        time.sleep(settle)

    result["durationMs"] = int((time.time() - started) * 1000)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Tape parity test cases")
    parser.add_argument("--cases", required=True, help="cases JSON file")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080", help="target base URL")
    parser.add_argument("--out", help="results JSON output path")
    parser.add_argument("--timeout-ms", type=int, default=30000, help="per-request timeout (ms)")
    parser.add_argument("--trace-header", default="X-Tape-Trace-Id", help="trace header name")
    parser.add_argument("--header", action="append", default=[], metavar="K: V", help="extra header for every HTTP case")
    parser.add_argument("--fail-fast", action="store_true", help="stop at the first failed case")
    args = parser.parse_args()

    cases_path = Path(args.cases)
    raw = json.loads(cases_path.read_text(encoding="utf-8"))
    cases = raw["cases"] if isinstance(raw, dict) else raw
    if not isinstance(cases, list) or not cases:
        print(f"no cases found in {cases_path}", file=sys.stderr)
        return 2

    default_headers = {}
    for h in args.header:
        if ":" not in h:
            print(f"invalid --header (expected 'K: V'): {h}", file=sys.stderr)
            return 2
        k, v = h.split(":", 1)
        default_headers[k.strip()] = v.strip()

    seen = set()
    for c in cases:
        cid = str(c.get("id") or "")
        if not re.match(ID_PATTERN, cid):
            print(f"invalid case id: {cid!r} (use lowercase letters, digits, . _ -, max 128)", file=sys.stderr)
            return 2
        if cid in seen:
            print(f"duplicate case id: {cid}", file=sys.stderr)
            return 2
        seen.add(cid)

    timeout_s = args.timeout_ms / 1000.0
    results = []
    failed = 0
    print(f"running {len(cases)} case(s) against {args.base_url} (trace header: {args.trace_header})")
    skipped = 0
    for case in cases:
        if case.get("disabled"):
            res = {
                "id": str(case.get("id")),
                "kind": (case.get("kind") or "http").lower(),
                "method": case.get("method", "GET"),
                "path": case.get("path"),
                "status": None,
                "ok": True,
                "skipped": True,
                "durationMs": 0,
                "error": None,
            }
            results.append(res)
            skipped += 1
            print(f"  [SKIP] {res['id']:36s} disabled in cases file")
            continue
        res = execute_case(case, args.base_url, timeout_s, args.trace_header, default_headers)
        results.append(res)
        status = "-" if res["status"] is None else str(res["status"])
        mark = "OK  " if res["ok"] else "FAIL"
        print(f"  [{mark}] {res['id']:36s} {res['method']:7s} {status:>4s} {res['durationMs']:5d}ms"
              + (f"  {res['error']}" if res["error"] else ""))
        if not res["ok"]:
            failed += 1
            if args.fail_fast:
                break

    report = {
        "startedAt": now_iso(),
        "baseUrl": args.base_url,
        "casesFile": str(cases_path),
        "total": len(results),
        "skipped": skipped,
        "failed": failed,
        "cases": results,
    }
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"results: {out}")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
