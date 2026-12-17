#!/usr/bin/env python3
"""Compare two Tape run directories (before / after) for a Camel -> MVC migration.

Both runs are aligned by traceId (the test case id written as X-Tape-Trace-Id), then the
recorded HTTP request/response and every side-effect event (http_client / sql / file /
message / mq) are compared field by field. Dynamic values (timestamps, UUIDs, generated
ids, ...) are normalised through an optional JSON config.

Exit codes: 0 = identical, 1 = differences found (or unpaired cases), 2 = usage/IO error.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

DEFAULT_CONFIG = {
    "ignoreHeaders": [
        "date", "content-length", "host", "connection", "keep-alive", "transfer-encoding",
        "accept-encoding", "user-agent", "x-tape-trace-id", "upgrade", "http2-settings", "te",
    ],
    "ignoreJsonPaths": ["$..createdAt", "$..updatedAt", "$..timestamp"],
    "ignoreSqlColumns": ["CREATED_AT", "UPDATED_AT"],
    "ignoreEventFields": ["seq", "timestamp", "durationMs", "traceId", "runId", "requestId"],
    "ignoreEventTypes": [],
    "normalizeText": [
        {"pattern": r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?",
         "replacement": "<TIMESTAMP>"},
        {"pattern": r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
         "replacement": "<UUID>"},
        {"pattern": r"127\.0\.0\.1:\d+", "replacement": "127.0.0.1:<PORT>"},
    ],
    "maxDiffsPerRequest": 50,
    "maxPreviewChars": 300,
}

REMOVE = object()


def load_config(path):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        for k, v in raw.items():
            if k in ("normalizeText", "ignoreHeaders", "ignoreJsonPaths", "ignoreSqlColumns",
                     "ignoreEventFields", "ignoreEventTypes") and not isinstance(v, list):
                raise ValueError(f"config field '{k}' must be a list")
            cfg[k] = v
    return cfg


def normalize_text(text, cfg):
    if not isinstance(text, str):
        return text
    for rule in cfg.get("normalizeText", []):
        try:
            text = re.sub(rule["pattern"], rule.get("replacement", ""), text)
        except re.error:
            continue
    return text


def parse_json_path(path):
    p = path.strip()
    if p.startswith("$"):
        p = p[1:]
    tokens = []
    for part in p.split("."):
        if not part:
            continue
        if part == "**":
            tokens.append("**")
            continue
        # split keys and [n]/[*] accessors
        for m in re.finditer(r"([^\[\]]+)|\[(\*|\d+)\]", part):
            if m.group(1):
                tokens.append(m.group(1))
            elif m.group(2) == "*":
                tokens.append("[*]")
            else:
                tokens.append(f"[{m.group(2)}]")
    return tokens


def _prune(node, tokens, cfg):
    if not tokens:
        return REMOVE
    tok, rest = tokens[0], tokens[1:]
    if tok == "**":
        node = _prune_any(node, rest, cfg)
        return node
    if isinstance(node, dict):
        for key in list(node.keys()):
            if tok == "*" or tok == key:
                if not rest:
                    del node[key]
                else:
                    child = _prune(node[key], rest, cfg)
                    if child is REMOVE:
                        del node[key]
                    else:
                        node[key] = child
        return node
    if isinstance(node, list):
        if tok == "[*]":
            indices = range(len(node))
        elif tok.startswith("[") and tok.endswith("]"):
            try:
                idx = int(tok[1:-1])
            except ValueError:
                return node
            indices = [idx] if 0 <= idx < len(node) else []
        elif tok == "*":
            indices = range(len(node))
        else:
            return node
        if not rest:
            for idx in sorted(indices, reverse=True):
                if idx < len(node):
                    del node[idx]
        else:
            for idx in indices:
                child = _prune(node[idx], rest, cfg)
                if child is REMOVE:
                    del node[idx]
                else:
                    node[idx] = child
        return node
    return node


def _prune_any(node, rest, cfg):
    if rest:
        pruned = _prune(node, rest, cfg)
        if pruned is REMOVE:
            return REMOVE
        node = pruned
    if isinstance(node, dict):
        for key in list(node.keys()):
            child = _prune_any(node[key], rest, cfg)
            if child is REMOVE:
                del node[key]
            else:
                node[key] = child
    elif isinstance(node, list):
        out = []
        for item in node:
            child = _prune_any(item, rest, cfg)
            if child is not REMOVE:
                out.append(child)
        node = out
    return node


def apply_ignore_paths(value, cfg):
    if value is None:
        return value
    try:
        tree = copy.deepcopy(value)
    except Exception:
        tree = value
    for path in cfg.get("ignoreJsonPaths", []):
        tokens = parse_json_path(path)
        if not tokens:
            continue
        result = _prune(tree, tokens, cfg)
        if result is not REMOVE:
            tree = result
    return tree


def normalize_headers(headers, cfg):
    if not isinstance(headers, dict):
        return headers
    ignore = {h.lower() for h in cfg.get("ignoreHeaders", [])}
    out = {}
    for k, v in headers.items():
        lk = str(k).lower()
        if lk in ignore:
            continue
        if isinstance(v, list):
            out[lk] = [normalize_text(str(x), cfg) for x in v]
        else:
            out[lk] = normalize_text(str(v), cfg)
    return out


def normalize_sql_rows(rows, cfg):
    if not isinstance(rows, list):
        return rows
    ignore = {c.lower() for c in cfg.get("ignoreSqlColumns", [])}
    out = []
    for row in rows:
        if isinstance(row, dict):
            cleaned = {}
            for k, v in row.items():
                if str(k).lower() in ignore:
                    continue
                cleaned[str(k)] = normalize_text(v, cfg) if isinstance(v, str) else v
            out.append(cleaned)
        else:
            out.append(normalize_text(row, cfg) if isinstance(row, str) else row)
    return out


def normalize_value(value, cfg):
    """Recursively normalise strings inside arbitrary JSON values."""
    if isinstance(value, str):
        return normalize_text(value, cfg)
    if isinstance(value, list):
        return [normalize_value(x, cfg) for x in value]
    if isinstance(value, dict):
        return {k: normalize_value(v, cfg) for k, v in value.items()}
    return value


def extract_payload(container, prefix, cfg):
    """Return ('text', normalized text) | ('json', normalized tree) | ('hash', sha, size)."""
    if not isinstance(container, dict):
        return None
    enc = container.get(f"{prefix}Encoding")
    text = container.get(prefix)
    size = container.get(f"{prefix}Size")
    sha = container.get(f"{prefix}Sha256")
    truncated = bool(container.get(f"{prefix}Truncated"))
    ref = container.get(f"{prefix}Ref")
    if enc == "text" and isinstance(text, str) and not truncated:
        stripped = text.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                tree = json.loads(text)
                return ("json", apply_ignore_paths(tree, cfg))
            except Exception:
                pass
        return ("text", normalize_text(text, cfg))
    if enc == "text" and not isinstance(text, str) and ref:
        return ("hash", sha, size)
    if sha or ref or truncated:
        return ("hash", sha, size)
    if text is None:
        return None
    return ("text", normalize_text(str(text), cfg))


def classify_payload_value(value, cfg):
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                return ("json", apply_ignore_paths(json.loads(value), cfg))
            except Exception:
                pass
        return ("text", normalize_text(value, cfg))
    if isinstance(value, (dict, list)):
        return ("json", apply_ignore_paths(normalize_value(value, cfg), cfg))
    return ("scalar", value)


def clean_event(event, cfg):
    if not isinstance(event, dict):
        return normalize_value(event, cfg)
    ev = {}
    ignore_fields = {f.lower() for f in cfg.get("ignoreEventFields", [])}
    for k, v in event.items():
        if k.lower() in ignore_fields:
            continue
        ev[k] = v
    etype = ev.get("type")
    if etype == "sql":
        ev["sql"] = normalize_text(ev.get("sql"), cfg) if isinstance(ev.get("sql"), str) else ev.get("sql")
        if isinstance(ev.get("params"), list):
            ev["params"] = [normalize_text(p, cfg) if isinstance(p, str) else p for p in ev["params"]]
        if "rows" in ev:
            ev["rows"] = normalize_sql_rows(ev.get("rows"), cfg)
        if isinstance(ev.get("error"), str):
            ev["error"] = normalize_text(ev["error"], cfg)
        return ev
    if etype in ("http_client", "http_server"):
        for side in ("request", "response"):
            sub = ev.get(side)
            if isinstance(sub, dict):
                if "headers" in sub:
                    sub["headers"] = normalize_headers(sub.get("headers"), cfg)
                if "url" in sub and isinstance(sub["url"], str):
                    sub["url"] = normalize_text(sub["url"], cfg)
                if "path" in sub and isinstance(sub["path"], str):
                    sub["path"] = normalize_text(sub["path"], cfg)
                if "query" in sub and isinstance(sub["query"], str):
                    sub["query"] = normalize_text(sub["query"], cfg)
        for side in ("request", "response"):
            sub = ev.get(side)
            if isinstance(sub, dict):
                payload = extract_payload(sub, "body", cfg)
                if payload is not None:
                    sub["_normalizedBody"] = payload
                    for suffix in ("Encoding", "Size", "Sha256", "Truncated", "Ref"):
                        sub.pop("body" + suffix, None)
                    sub.pop("body", None)
    # generic: file content / message payload (uses the same key-prefix payload layout)
    for prefix in ("content", "payload"):
        payload = extract_payload(ev, prefix, cfg)
        if payload is not None:
            ev[f"_{prefix}Normalized"] = payload
            for suffix in ("Encoding", "Size", "Sha256", "Truncated", "Ref"):
                ev.pop(prefix + suffix, None)
            ev.pop(prefix, None)
    # remaining scalar fields (sql, path, channel, target, error, ...)
    for k, v in list(ev.items()):
        if k in ("request", "response", "_normalizedBody", "_contentNormalized", "_payloadNormalized"):
            continue
        if isinstance(v, str):
            ev[k] = normalize_text(v, cfg)
        elif isinstance(v, dict) and "headers" in v:
            v["headers"] = normalize_headers(v.get("headers"), cfg)
    return ev


def numeric_equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        try:
            return Decimal(str(a)) == Decimal(str(b))
        except (InvalidOperation, ValueError):
            return a == b
    return None


def diff_values(a, b, path, diffs, cfg, depth=0):
    if len(diffs) >= int(cfg.get("maxDiffsPerRequest", 50)):
        return
    if a == b or (numeric_equal(a, b) is True):
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a.keys()) | set(b.keys()), key=str):
            if key not in b:
                diffs.append({"path": f"{path}.{key}", "kind": "missing-after", "before": preview(a[key], cfg), "after": None})
            elif key not in a:
                diffs.append({"path": f"{path}.{key}", "kind": "extra-after", "before": None, "after": preview(b[key], cfg)})
            else:
                diff_values(a[key], b[key], f"{path}.{key}", diffs, cfg, depth + 1)
        return
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            diffs.append({"path": f"{path}.length", "kind": "changed", "before": len(a), "after": len(b)})
        for i in range(min(len(a), len(b))):
            diff_values(a[i], b[i], f"{path}[{i}]", diffs, cfg, depth + 1)
        return
    diffs.append({"path": path, "kind": "changed", "before": preview(a, cfg), "after": preview(b, cfg)})


def preview(value, cfg):
    if isinstance(value, str):
        limit = int(cfg.get("maxPreviewChars", 300))
        return value if len(value) <= limit else value[:limit] + f"...<+{len(value) - limit} chars>"
    try:
        s = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except Exception:
        s = str(value)
    limit = int(cfg.get("maxPreviewChars", 300))
    if len(s) <= limit:
        return value
    return s[:limit] + f"...<+{len(s) - limit} chars>"


def load_run(run_dir: Path):
    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    requests = {}
    duplicates = []
    req_dir = run_dir / "requests"
    if req_dir.is_dir():
        for f in sorted(req_dir.glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            tid = data.get("traceId")
            if tid is None:
                continue
            if tid in requests:
                duplicates.append(tid)
                continue
            requests[tid] = data
    background = {}
    bg_path = run_dir / "background.json"
    if bg_path.is_file():
        background = json.loads(bg_path.read_text(encoding="utf-8"))
    return {"dir": run_dir, "manifest": manifest, "requests": requests,
            "duplicates": duplicates, "background": background}


def compare_request(tid, before, after, cfg, ignore_event_types):
    diffs = []

    def req_clean(req_doc, data):
        out = {
            "request": {
                "method": data["request"].get("method"),
                "path": data["request"].get("path"),
                "query": data["request"].get("query"),
                "headers": normalize_headers(data["request"].get("headers"), cfg),
            },
            "response": {
                "status": data["response"].get("status"),
                "headers": normalize_headers(data["response"].get("headers"), cfg),
                "error": normalize_text(data["response"].get("error"), cfg) if isinstance(data["response"].get("error"), str) else data["response"].get("error"),
            },
        }
        for side in ("request", "response"):
            payload = extract_payload(data[side], "body", cfg)
            out[side]["body"] = payload
        return out

    b = req_clean(before, before)
    a = req_clean(after, after)
    diff_values(b, a, "http", diffs, cfg)

    b_events = []
    a_events = []
    for ev in before.get("events", []) or []:
        if ev.get("type") in ignore_event_types:
            continue
        b_events.append(clean_event(ev, cfg))
    for ev in after.get("events", []) or []:
        if ev.get("type") in ignore_event_types:
            continue
        a_events.append(clean_event(ev, cfg))
    # compare events grouped/preserving order, with stable summary
    if len(b_events) != len(a_events):
        diffs.append({
            "path": "events.length", "kind": "changed",
            "before": [e.get("type") for e in b_events],
            "after": [e.get("type") for e in a_events],
        })
    for i in range(min(len(b_events), len(a_events))):
        diff_values(b_events[i], a_events[i], f"events[{i}]", diffs, cfg)
    return diffs


def summarize_events(requests, cfg):
    counts = {}
    for data in requests.values():
        for ev in data.get("events", []) or []:
            t = ev.get("type", "unknown")
            if t in cfg.get("ignoreEventTypes", []):
                continue
            counts[t] = counts.get(t, 0) + 1
    return counts


def build_report(before, after, cfg, ignored=None):
    ignore_event_types = set(cfg.get("ignoreEventTypes", []))
    ignored = ignored or {"before": [], "after": []}
    b_req = before["requests"]
    a_req = after["requests"]
    common = sorted(set(b_req) & set(a_req))
    only_before = sorted(set(b_req) - set(a_req))
    only_after = sorted(set(a_req) - set(b_req))

    per_request = {}
    total_diffs = 0
    for tid in common:
        diffs = compare_request(tid, b_req[tid], a_req[tid], cfg, ignore_event_types)
        if diffs:
            per_request[tid] = diffs[: int(cfg.get("maxDiffsPerRequest", 50))]
            total_diffs += len(diffs)

    differences = []
    for tid in only_before:
        differences.append({"traceId": tid, "kind": "missing-in-after", "message": "recorded before but not after"})
        total_diffs += 1
    for tid in only_after:
        differences.append({"traceId": tid, "kind": "extra-in-after", "message": "recorded after but not before"})
        total_diffs += 1

    identical = not per_request and not differences
    bg_b = len(before["background"].get("events", []) or [])
    bg_a = len(after["background"].get("events", []) or [])

    report = {
        "verdict": "IDENTICAL" if identical else "DIFFERENT",
        "before": {
            "dir": str(before["dir"]),
            "status": before["manifest"].get("status"),
            "requestFiles": len(b_req),
            "counts": before["manifest"].get("counts"),
            "eventCounts": summarize_events(b_req, cfg),
            "backgroundEvents": bg_b,
        },
        "after": {
            "dir": str(after["dir"]),
            "status": after["manifest"].get("status"),
            "requestFiles": len(a_req),
            "counts": after["manifest"].get("counts"),
            "eventCounts": summarize_events(a_req, cfg),
            "backgroundEvents": bg_a,
        },
        "summary": {
            "pairedRequests": len(common),
            "identicalRequests": len(common) - len(per_request),
            "differentRequests": len(per_request),
            "missingInAfter": only_before,
            "extraInAfter": only_after,
            "totalDifferences": total_diffs,
        },
        "differencesByRequest": per_request,
        "unpaired": differences,
        "ignoredNonCase": ignored,
    }
    return report


def render_markdown(report, cfg):
    lines = []
    lines.append("# QA Comparison Report (before vs after)")
    lines.append("")
    verdict = report["verdict"]
    lines.append(f"- **Verdict**: {verdict}")
    lines.append(f"- **before**: `{report['before']['dir']}` — status={report['before']['status']}, "
                 f"requests={report['before']['requestFiles']}, background={report['before']['backgroundEvents']}")
    lines.append(f"- **after**: `{report['after']['dir']}` — status={report['after']['status']}, "
                 f"requests={report['after']['requestFiles']}, background={report['after']['backgroundEvents']}")
    lines.append("")

    s = report["summary"]
    lines.append("## Overview")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| Paired requests | {s['pairedRequests']} |")
    lines.append(f"| Identical requests | {s['identicalRequests']} |")
    lines.append(f"| Requests with differences | {s['differentRequests']} |")
    lines.append(f"| Total differences | {s['totalDifferences']} |")
    lines.append(f"| Missing in after / extra in after | {len(s['missingInAfter'])} / {len(s['extraInAfter'])} |")
    lines.append("")

    lines.append("### Event Counts")
    lines.append("")
    lines.append("| Category | before | after |")
    lines.append("| --- | --- | --- |")
    cats = sorted(set(report["before"]["eventCounts"]) | set(report["after"]["eventCounts"]))
    for c in cats:
        lines.append(f"| {c} | {report['before']['eventCounts'].get(c, 0)} | {report['after']['eventCounts'].get(c, 0)} |")
    if not cats:
        lines.append("| (none) | 0 | 0 |")
    lines.append("")

    if report["differencesByRequest"]:
        lines.append("## Differences by Request")
        lines.append("")
        for tid, diffs in report["differencesByRequest"].items():
            lines.append(f"### `{tid}` — {len(diffs)} difference(s)")
            lines.append("")
            lines.append("| Field path | Type | before | after |")
            lines.append("| --- | --- | --- | --- |")
            for d in diffs:
                b = format_cell(d.get("before"), cfg)
                a = format_cell(d.get("after"), cfg)
                lines.append(f"| `{d['path']}` | {d.get('kind', 'changed')} | {b} | {a} |")
            lines.append("")

    if report["unpaired"]:
        lines.append("## Unpaired Requests")
        lines.append("")
        for item in report["unpaired"]:
            lines.append(f"- `{item['traceId']}`: {item['kind']} — {item['message']}")
        lines.append("")

    ignored = report.get("ignoredNonCase") or {}
    if ignored.get("before") or ignored.get("after"):
        lines.append("## Requests Not Matching Any Case (ignored)")
        lines.append("")
        lines.append(f"- before: {', '.join(ignored.get('before') or []) or '(none)'}")
        lines.append(f"- after: {', '.join(ignored.get('after') or []) or '(none)'}")
        lines.append("")

    if report["verdict"] == "IDENTICAL":
        lines.append("## Result")
        lines.append("")
        lines.append("All paired requests have identical API inputs/outputs and side-effect events after normalization.")
        lines.append("")
    return "\n".join(lines)


def format_cell(value, cfg):
    if value is None:
        return "(null)"
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = text.replace("|", "\\|").replace("\n", "<br>")
    if len(text) > 160:
        text = text[:160] + "…"
    return f"`{text}`"


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare two Tape runs (before / after) and write a QA report")
    parser.add_argument("--before", required=True, help="baseline run directory")
    parser.add_argument("--after", required=True, help="post-migration run directory")
    parser.add_argument("--config", help="compare config JSON (defaults to built-in + parity-tests/compare.json if present)")
    parser.add_argument("--out", help="Markdown report output path")
    parser.add_argument("--json-out", help="JSON report output path")
    parser.add_argument("--cases", help="cases JSON; when given, only traceIds in cases are compared (health probes etc. are listed as ignored)")
    args = parser.parse_args()

    before_dir = Path(args.before)
    after_dir = Path(args.after)
    for d in (before_dir, after_dir):
        if not (d.is_dir() and (d / "manifest.json").is_file()):
            print(f"not a Tape run directory (manifest.json missing): {d}", file=sys.stderr)
            return 2
    cfg_path = args.config
    if not cfg_path:
        candidate = Path("parity-tests/compare.json")
        if candidate.is_file():
            cfg_path = str(candidate)
    try:
        cfg = load_config(cfg_path)
    except Exception as e:
        print(f"invalid config {cfg_path}: {e}", file=sys.stderr)
        return 2

    before = load_run(before_dir)
    after = load_run(after_dir)
    ignored = {"before": [], "after": []}
    if args.cases:
        raw = json.loads(Path(args.cases).read_text(encoding="utf-8"))
        cases = raw["cases"] if isinstance(raw, dict) else raw
        allowed = {str(c["id"]) for c in cases if not c.get("disabled")}
        for name, run in (("before", before), ("after", after)):
            ignored[name] = sorted(t for t in run["requests"] if t not in allowed)
            run["requests"] = {k: v for k, v in run["requests"].items() if k in allowed}
    report = build_report(before, after, cfg, ignored)
    md = render_markdown(report, cfg)

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md + "\n", encoding="utf-8")
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    s = report["summary"]
    print(f"verdict: {report['verdict']} | paired={s['pairedRequests']} identical={s['identicalRequests']} "
          f"different={s['differentRequests']} totalDiffs={s['totalDifferences']} "
          f"missingInAfter={len(s['missingInAfter'])} extraInAfter={len(s['extraInAfter'])}")
    if args.out:
        print(f"report: {args.out}")
    if not args.out and not args.json_out:
        print()
        print(md)
    return 0 if report["verdict"] == "IDENTICAL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
