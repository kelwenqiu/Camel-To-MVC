#!/usr/bin/env python3
"""Generate a full-coverage test-case skeleton from the scanned API inventory.

Reads api-inventory.json (produced by scan_routes.py) and, when the project source is
available, inspects controller method signatures / DTO records / seed SQL to emit a
first-pass cases/all.json:

  - every HTTP endpoint -> happy + validation + not-found (+ unauthorized when auth annotations exist)
  - every MQ consumer    -> a disabled "trigger" draft (fill in the real send command, then remove "disabled")

Generated cases are deterministic skeletons, not a finished suite: fields that need a real
seed value or a human decision are marked with "_draft": true. Review them against
references/test-design.md, replace placeholder values, add business branches, and delete
cases that do not apply before recording.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan_routes as sr  # noqa: E402

SCALAR_TYPES = {
    "string", "int", "integer", "long", "short", "byte", "bigdecimal", "double", "float",
    "boolean", "char", "character", "number", "object", "date", "localdate", "localdatetime",
}
COLLECTION_TYPES = {"list", "set", "collection", "arraylist", "hashset", "iterable"}

RECORD_RE = re.compile(
    r"(?:public|private|protected)?\s*(?:static\s+)?record\s+(\w+)\s*(?:<[^>]*>)?\s*\(([^)]*)\)")
CLASS_FIELD_RE = re.compile(
    r"(?:private|protected|public)\s+(?:final\s+)?([\w<>\[\],.?\s]+?)\s+(\w+)\s*(?:=|;)")
METHOD_RE = re.compile(
    r"(?:public|protected)\s+(?:static\s+)?(?:final\s+)?[\w<>\[\],.?\s]+\s+(\w+)\s*\(", re.S)
AUTH_RE = re.compile(
    r"@(PreAuthorize|Secured|RolesAllowed|SaCheckLogin|SaCheckPermission|RequiresPermissions|RequiresRoles)\b")
STATUS_RE = re.compile(r"@ResponseStatus\s*\(\s*(?:value\s*=\s*)?(?:HttpStatus\.)?(\w+)")
SEED_SKU_RE = re.compile(r"\b([A-Z]{2,}-[A-Za-z0-9_-]+)\b")
SEED_WORD_RE = re.compile(r'"([A-Za-z0-9][A-Za-z0-9_.-]{1,40})"')


def base_type(t: str) -> str:
    t = re.sub(r"@\w+(\([^)]*\))?", "", t).strip()
    t = t.replace("...", "").strip()
    if t.endswith("[]"):
        return "list"
    m = re.match(r"(?:[\w.]*\.)?(\w+)\s*(?:<.*>)?", t)
    return (m.group(1) if m else t).lower()


def split_top_level(text: str, sep: str = ","):
    parts, buf, depth = [], [], 0
    for ch in text:
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf))
    return parts


class SourceIndex:
    def __init__(self, root: Path):
        self.root = root
        self.texts = {}
        self.records = {}
        self.seed_skus = []
        self.seed_numbers = []
        self._load()

    def _load(self):
        for p in sorted(self.root.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(self.root)
            if any(part in sr.SKIP_DIRS or part in ("parity-tests", "recordings") for part in rel.parts):
                continue
            if p.suffix == ".java":
                try:
                    text = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                self.texts[p.resolve()] = text
                for m in RECORD_RE.finditer(text):
                    self.records.setdefault(m.group(1), []).append(m.group(2))
                for m in re.finditer(
                        r"(?:public|private|protected)?\s*(?:static\s+)?class\s+(\w+)[^{]*\{", text):
                    body = self._brace_block(text, m.end() - 1)
                    fields = CLASS_FIELD_RE.findall(body)
                    if fields:
                        self.records.setdefault(m.group(1), []).extend(
                            f"{t.strip()} {n}" for t, n in fields)
            elif p.suffix in (".sql", ".json"):
                try:
                    text = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for m in SEED_SKU_RE.finditer(text):
                    v = m.group(1)
                    if v.upper().startswith(("SKU-", "PRD-", "ITEM-")) and v not in self.seed_skus:
                        self.seed_skus.append(v)
                if p.suffix == ".sql":
                    for m in re.finditer(r"'([^']{1,40})'", text):
                        self.seed_numbers.append(m.group(1))

    @staticmethod
    def _brace_block(text: str, open_idx: int) -> str:
        depth = 0
        for i in range(open_idx, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    return text[open_idx + 1:i]
        return text[open_idx + 1:open_idx + 4000]

    def text_for(self, rel_path: str) -> str:
        for key, val in self.texts.items():
            if key.name == Path(rel_path).name or str(key).endswith(rel_path):
                return val
        return ""

    def fields_of(self, type_name: str):
        simple = re.split(r"[.<]", type_name.strip())[-1] if "." in type_name else type_name.strip()
        simple = simple.split("<")[0].strip()
        raw = self.records.get(simple)
        if not raw:
            return None
        out = []
        for entry in raw:
            for part in split_top_level(entry):
                tokens = part.replace("final ", " ").strip().split()
                if len(tokens) >= 2:
                    out.append((tokens[-1], " ".join(tokens[:-1])))
        return out or None

    def sku(self):
        return self.seed_skus[0] if self.seed_skus else "SKU-001"


def slugify(method: str, path: str) -> str:
    segs = []
    for seg in path.strip("/").split("/"):
        seg = seg.strip()
        if not seg:
            continue
        seg = re.sub(r"[{}]", "", seg)
        seg = re.sub(r"[^A-Za-z0-9]+", "-", seg).strip("-").lower()
        if seg:
            segs.append(seg)
    body = "-".join(segs) or "root"
    return f"{method.lower()}-{body}"[:100]


def parse_method_block(text: str, line: int):
    """Return (annotations_text, params_text, return_block) for the handler at `line`."""
    lines = text.splitlines()
    offset = sum(len(lines[i]) + 1 for i in range(min(line - 1, len(lines))))
    window = text[offset:offset + 2600]
    m = METHOD_RE.search(window)
    if not m:
        return window[:400], "", ""
    start = m.start()
    open_idx = offset + m.end() - 1
    depth = 0
    end_params = None
    for i in range(open_idx, min(len(text), open_idx + 1200)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                end_params = i
                break
    params = text[open_idx + 1:end_params] if end_params else ""
    annotations = text[offset:start]
    body = ""
    if end_params:
        brace = text.find("{", end_params)
        if brace != -1:
            body = SourceIndex._brace_block(text, brace)
    return annotations, params, body


def analyze_handler(text: str, line: int):
    annotations, params_text, body = parse_method_block(text, line)
    has_body = False
    body_type = None
    path_vars = []
    for part in split_top_level(params_text):
        part = part.strip()
        if not part:
            continue
        if "@RequestBody" in part:
            has_body = True
            cleaned = re.sub(r"@\w+(\([^)]*\))?", " ", part).strip()
            tokens = cleaned.split()
            if len(tokens) >= 2:
                body_type = " ".join(tokens[:-1])
            elif tokens:
                body_type = tokens[0]
        for m in re.finditer(r"@PathVariable(?:\s*\(\s*(?:value|name)\s*=\s*)?\"([^\"]+)\"", part):
            path_vars.append(m.group(1))
    if "@PathVariable" in params_text and not path_vars:
        for p in re.findall(r"\{(\w+)\}", ""):
            path_vars.append(p)
    status = 200
    sm = STATUS_RE.search(annotations)
    if sm:
        name = sm.group(1).upper()
        status = {"CREATED": 201, "NO_CONTENT": 204, "ACCEPTED": 202}.get(name, 200)
    elif re.search(r"ResponseEntity\.(?:created|status\s*\(\s*HttpStatus\.CREATED)", body):
        status = 201
    elif re.search(r"HttpStatus\.(CREATED)", " ".join(str(x) for x in (body,))):
        status = 201
    auth = bool(AUTH_RE.search(annotations)) or bool(AUTH_RE.search(text[:400]))
    return {
        "has_body": has_body,
        "body_type": body_type,
        "status": status,
        "auth": auth,
        "annotations": annotations,
    }


def sample_value(index: SourceIndex, name: str, ftype: str, depth: int = 0):
    t = base_type(ftype)
    if t in COLLECTION_TYPES:
        return []
    if t in ("int", "integer", "long", "short", "byte"):
        return 2 if name.lower() in ("qty", "quantity", "count", "size", "limit", "page") else 1
    if t in ("bigdecimal", "double", "float"):
        return 1.0
    if t == "boolean":
        return True
    if t == "string":
        low = name.lower()
        if "sku" in low:
            return index.sku()
        if "email" in low or "mail" in low:
            return "alice@example.com"
        if "customer" in low or "name" in low:
            return "alice"
        if "status" in low or "type" in low:
            return "NEW"
        if "phone" in low:
            return "13800000000"
        return "sample"
    if depth < 2:
        fields = index.fields_of(ftype)
        if fields:
            return {fname: sample_value(index, fname, ftype2, depth + 1) for fname, ftype2 in fields}
    return "sample"


def path_with_value(path: str, default_value: str) -> str:
    return re.sub(r"\{[^}]+\}", default_value, path)


def path_with_values(path: str, resolver) -> str:
    def repl(m):
        return resolver(m.group(1))
    return re.sub(r"\{([^}]+)\}", repl, path)


def seed_value_for_var(index: SourceIndex, var: str):
    low = var.lower()
    if "sku" in low or "product" in low:
        return index.sku(), True
    if low in ("id",) or low.endswith("id") or low.endswith("Id"):
        return "1", True
    if "code" in low or "no" in low:
        for v in index.seed_numbers:
            if re.fullmatch(r"[A-Za-z0-9_-]+", v) and any(c.isdigit() for c in v):
                return v, True
    return "sample", False


def not_found_value(var: str):
    low = var.lower()
    if "sku" in low or "code" in low:
        return "NO-SUCH-" + re.sub(r"[^A-Za-z0-9]", "", var).upper()
    return "999999" if (low == "id" or low.endswith("id")) else "no-such-" + low


def build_cases(inventory: dict, root: Path, include_mq: bool):
    index = SourceIndex(root)
    cases = []
    used_ids = set()
    draft_count = 0
    mq_count = 0

    def add(case: dict, draft: bool = False):
        nonlocal draft_count
        base = case["id"]
        cid, n = base, 2
        while cid in used_ids:
            cid = f"{base}-{n}"
            n += 1
        used_ids.add(cid)
        case["id"] = cid
        if draft:
            case["_draft"] = True
            draft_count += 1
        cases.append(case)

    for ep in inventory.get("endpoints", []):
        kind = ep.get("kind")
        method = (ep.get("method") or "GET").upper()
        path = ep.get("path") or "/"

        if kind == "camel-mq" or method == "MQ":
            if not include_mq:
                continue
            uri = path
            slug = "mq-" + re.sub(r"[^a-z0-9]+", "-", uri.split(":", 1)[-1].lower()).strip("-")[:80]
            add({
                "id": f"{slug}-consume-happy",
                "kind": "trigger",
                "disabled": True,
                "command": f"echo 'replace with a real MQ send command for {uri}'",
                "settleMs": 2000,
            }, draft=True)
            add({
                "id": f"{slug}-consume-malformed",
                "kind": "trigger",
                "disabled": True,
                "command": f"echo 'replace with a malformed-payload send command for {uri}'",
                "settleMs": 2000,
            }, draft=True)
            mq_count += 2
            continue

        if kind not in ("spring-mvc", "camel-rest", "camel-http"):
            continue
        if method == "ANY":
            method = "GET"

        source = ep.get("source") or ""
        text = index.text_for(source)
        info = {"has_body": False, "body_type": None, "status": 200, "auth": False}
        if text and ep.get("line"):
            info = analyze_handler(text, int(ep["line"]))
        status = info["status"]
        path_vars = re.findall(r"\{([^}]+)\}", path)
        slug = slugify(method, path)

        # --- happy path ---------------------------------------------------------
        draft = False
        happy_path = path
        if path_vars:
            resolved = [seed_value_for_var(index, v) for v in path_vars]
            if not all(ok for _, ok in resolved):
                draft = True
            happy_path = path_with_values(path, lambda v: seed_value_for_var(index, v)[0])
        happy = {
            "id": f"{slug}-happy",
            "method": method,
            "path": happy_path,
            "expectStatus": status,
        }
        body_value = None
        if info["has_body"]:
            btype = info["body_type"] or "Object"
            fields = index.fields_of(btype) if btype else None
            if fields:
                body_value = {fname: sample_value(index, fname, ftype) for fname, ftype in fields}
            elif base_type(btype) == "string":
                body_value = {"message": "sample"}
                draft = True
            else:
                body_value = {"message": "sample"}
                draft = True
            happy["body"] = body_value
            if method in ("POST", "PUT", "PATCH"):
                happy.setdefault("headers", {})["Content-Type"] = "application/json"
        add(happy, draft=draft)

        # --- validation failure -------------------------------------------------
        if info["has_body"] and body_value is not None:
            btype = info["body_type"] or "Object"
            if index.fields_of(btype):
                add({
                    "id": f"{slug}-validation",
                    "method": method,
                    "path": happy_path,
                    "headers": {"Content-Type": "application/json"},
                    "body": {},
                    "expectStatus": 400,
                })

        # --- resource not found -------------------------------------------------
        if path_vars:
            add({
                "id": f"{slug}-not-found",
                "method": method,
                "path": path_with_values(path, not_found_value),
                "expectStatus": 404,
            }, draft=True)

        # --- unauthorized -------------------------------------------------------
        if info["auth"]:
            add({
                "id": f"{slug}-unauthorized",
                "method": method,
                "path": happy_path,
                "expectStatus": [401, 403],
            }, draft=True)

    summary = {
        "endpoints": len(inventory.get("endpoints", [])),
        "cases": len(cases),
        "drafts": draft_count,
        "mqDrafts": mq_count,
    }
    return cases, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate test-case skeleton from api-inventory.json")
    parser.add_argument("--inventory", help="api-inventory.json from scan_routes.py")
    parser.add_argument("--root", default=".", help="project root (for DTO/seed inspection)")
    parser.add_argument("--out", help="cases JSON output (default: <root>/parity-tests/cases/all.json)")
    parser.add_argument("--no-mq", action="store_true", help="skip MQ trigger drafts")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2

    if args.inventory:
        inv_path = Path(args.inventory)
    else:
        inv_path = root / "parity-tests" / "api-inventory.json"
    if not inv_path.is_file():
        print(f"inventory not found: {inv_path} (run scan_routes.py first)", file=sys.stderr)
        return 2
    inventory = json.loads(inv_path.read_text(encoding="utf-8"))

    cases, summary = build_cases(inventory, root, include_mq=not args.no_mq)
    out = Path(args.out) if args.out else root / "parity-tests" / "cases" / "all.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generatedFrom": str(inv_path),
        "note": "Skeleton generated from source. Review _draft cases, remove disabled, add business branches per references/test-design.md.",
        "cases": cases,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"wrote {out}: {summary['cases']} cases from {summary['endpoints']} endpoints "
          f"({summary['drafts']} drafts, {summary['mqDrafts']} disabled MQ trigger drafts)")
    for c in cases:
        flag = "DRAFT" if c.get("_draft") else "     "
        status = c.get("expectStatus", "")
        line = f"  [{flag}] {c['id']:44s} {c.get('kind', 'http'):7s} {c.get('method', ''):6s} " \
               f"{c.get('path', ''):36s} expect={status}"
        if c.get("disabled"):
            line += "  (disabled)"
        print(line)
    print("\nnext: review drafts against references/test-design.md, replace seed values, "
          "fill MQ commands and remove \"disabled\", add conflict/boundary cases.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
