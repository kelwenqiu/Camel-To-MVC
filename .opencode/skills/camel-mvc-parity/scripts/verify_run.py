#!/usr/bin/env python3
"""Verify that a Tape run directory is complete and covers all test cases.

Checks:
  - manifest.json exists, status == finished
  - requests/*.json parse and carry request/response/events
  - every HTTP case id from --cases appears as traceId in a request file
  - --results case list contains no failed cases
  - --require categories have non-zero counts (catches missing instrumentation)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify a Tape run directory")
    parser.add_argument("--run-dir", required=True, help="path to <dir>/<run>")
    parser.add_argument("--cases", help="cases JSON file used for the run")
    parser.add_argument("--results", help="results JSON written by run_cases.py")
    parser.add_argument("--expect-requests", type=int, help="expected number of request files")
    parser.add_argument("--require", default="", help="comma-separated categories that must have >0 events, e.g. http-client,message")
    parser.add_argument("--lenient-background", action="store_true", help="do not warn when background events exist")
    args = parser.parse_args()

    run_dir = Path(args.run_dir)
    problems = []
    warnings = []

    manifest_path = run_dir / "manifest.json"
    if not manifest_path.is_file():
        print(f"[FAIL] manifest missing: {manifest_path}", file=sys.stderr)
        return 1
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    status = manifest.get("status")
    if status != "finished":
        problems.append(f"manifest status is {status!r}, expected 'finished' (was shutdown hook reached?)")

    counts = manifest.get("counts") or {}
    request_files = sorted((run_dir / "requests").glob("*.json")) if (run_dir / "requests").is_dir() else []

    trace_ids = {}
    for rf in request_files:
        try:
            data = json.loads(rf.read_text(encoding="utf-8"))
        except Exception as e:
            problems.append(f"{rf.name}: invalid JSON: {e}")
            continue
        for key in ("request", "response", "events"):
            if key not in data:
                problems.append(f"{rf.name}: missing '{key}'")
        tid = data.get("traceId")
        if tid in trace_ids:
            warnings.append(f"duplicate traceId {tid!r} in {trace_ids[tid]} and {rf.name}")
        trace_ids[tid] = rf.name

    if args.expect_requests is not None and len(request_files) != args.expect_requests:
        problems.append(f"request files: {len(request_files)}, expected {args.expect_requests}")

    if args.cases:
        raw = json.loads(Path(args.cases).read_text(encoding="utf-8"))
        cases = raw["cases"] if isinstance(raw, dict) else raw
        http_cases = [c for c in cases if (c.get("kind") or "http") == "http" and not c.get("disabled")]
        missing = [c["id"] for c in http_cases if c["id"] not in trace_ids]
        if missing:
            problems.append("cases with no recorded request file: " + ", ".join(missing))
        expected_ids = {c["id"] for c in http_cases}
        extra = [tid for tid in trace_ids if tid not in expected_ids]
        if extra:
            warnings.append(
                f"{len(extra)} request file(s) have a traceId not in cases (health probes or background traffic?): "
                + ", ".join(str(t) for t in extra[:5]))
        trigger_cases = [c["id"] for c in cases if (c.get("kind") or "http") != "http" and not c.get("disabled")]
        if trigger_cases:
            warnings.append(f"{len(trigger_cases)} trigger/MQ case(s) have no HTTP request file; check background.json")

    if args.results:
        res = json.loads(Path(args.results).read_text(encoding="utf-8"))
        failed = [c for c in res.get("cases", []) if not c.get("ok") and not c.get("skipped")]
        if failed:
            problems.append("failed cases: " + ", ".join(f"{c['id']} ({c.get('error')})" for c in failed))

    required = [c.strip() for c in args.require.split(",") if c.strip()]
    for cat in required:
        if int(counts.get(cat) or 0) <= 0:
            problems.append(f"required category '{cat}' has 0 events (hook not installed or no such call happened)")

    background = manifest.get("backgroundEvents", 0)
    if background and not args.lenient_background:
        warnings.append(f"background.json has {background} event(s) without an inbound request (startup SQL, MQ consumers, ...)")

    print(f"run: {run_dir}")
    print(f"status: {status}")
    print(f"request files: {len(request_files)}")
    print(f"counts: {json.dumps(counts, ensure_ascii=False)}")
    print(f"backgroundEvents: {background}")
    for w in warnings:
        print(f"  [WARN] {w}")
    if problems:
        for p in problems:
            print(f"  [FAIL] {p}")
        return 1
    print("verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
