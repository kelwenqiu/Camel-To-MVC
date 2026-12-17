#!/usr/bin/env python3
"""Scaffold local deterministic stubs for the downstream dependencies found in the inventory.

Supported dependency kinds (keep this tool focused):
  - HTTP downstream  -> WireMock mapping files under http/mappings/<slug>.json
  - MQ consumers/downstream -> consumers.json + broker service in docker-compose.yml + send examples

Generated files are starting points: the stub agent must fill real deterministic responses,
add per-case scenarios, wire MQ send scripts, and complete reset.sh.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan_routes as sr  # noqa: E402

MQ_KIND_BY_SCHEME = {
    "amqp": "rabbitmq", "rabbitmq": "rabbitmq", "rabbit": "rabbitmq",
    "kafka": "kafka",
    "jms": "activemq", "activemq": "activemq", "sjms": "activemq", "sjms2": "activemq",
    "mqtt": "mqtt", "paho": "mqtt",
}

HTTP_URI_RE = re.compile(r"(?:^|://)", re.I)


def scheme_of(uri: str) -> str:
    return sr.scheme_of(uri)


def mq_broker(uri: str) -> str:
    return MQ_KIND_BY_SCHEME.get(scheme_of(uri), "mq")


def http_path_of(uri: str) -> str:
    m = re.search(r"://[^/?#]+(/[^?#]*)?", uri)
    if m:
        path = m.group(1) or "/"
    else:
        body = uri.split(":", 1)[-1]
        path = body if body.startswith("/") else "/" + body
    if "?" in path:
        path = path.split("?", 1)[0]
    return path or "/"


def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s or "stub"


def write_if_changed(path: Path, content: str, force: bool):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        old = path.read_text(encoding="utf-8")
        if old != content:
            print(f"  keep existing {path} (pass --force to overwrite)")
        return False
    path.write_text(content, encoding="utf-8")
    print(f"  wrote {path}")
    return True


def mapping_template(uri: str, path: str) -> dict:
    return {
        "name": slugify(f"{path}"),
        "request": {
            "method": "ANY",
            "urlPath": path,
        },
        "response": {
            "status": 200,
            "headers": {"Content-Type": "application/json"},
            "jsonBody": {},
        },
        "metadata": {
            "_draft": True,
            "source": uri,
            "note": "Replace jsonBody/status with the deterministic response the caller expects; add query matchers or scenarios as needed.",
        },
    }


def compose_for(brokers: set, http_port: int) -> str:
    services = [
        "  wiremock:",
        "    image: wiremock/wiremock:3.9.1",
        "    ports:",
        f'      - "{http_port}:8080"',
        "    volumes:",
        "      - ./http/mappings:/home/wiremock/mappings:ro",
    ]
    if "rabbitmq" in brokers:
        services += [
            "  rabbitmq:",
            "    image: rabbitmq:3-management",
            "    ports:",
            '      - "5672:5672"',
            '      - "15672:15672"',
        ]
    if "kafka" in brokers:
        services += [
            "  kafka:",
            "    image: bitnami/kafka:3.7",
            "    ports:",
            '      - "9092:9092"',
            "    environment:",
            "      - KAFKA_CFG_NODE_ID=0",
            "      - KAFKA_CFG_PROCESS_ROLES=controller,broker",
            "      - KAFKA_CFG_LISTENERS=PLAINTEXT://:9092,CONTROLLER://:9093",
            "      - KAFKA_CFG_ADVERTISED_LISTENERS=PLAINTEXT://127.0.0.1:9092",
            "      - KAFKA_CFG_CONTROLLER_LISTENER_NAMES=CONTROLLER",
            "      - KAFKA_CFG_LISTENER_SECURITY_PROTOCOL_MAP=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT",
            "      - KAFKA_CFG_CONTROLLER_QUORUM_VOTERS=0@kafka:9093",
            "      - KAFKA_CFG_AUTO_CREATE_TOPICS_ENABLE=true",
        ]
    if "activemq" in brokers:
        services += [
            "  activemq:",
            "    image: apache/activemq-classic:6.1.0",
            "    ports:",
            '      - "61616:61616"',
            '      - "8161:8161"',
        ]
    if "mqtt" in brokers:
        services += [
            "  mqtt:",
            "    image: eclipse-mosquitto:2",
            "    ports:",
            '      - "1883:1883"',
        ]
    return "services:\n" + "\n".join(services) + "\n"


RESET_TEMPLATE = """#!/usr/bin/env bash
# Reset every downstream dependency to the exact same initial state before each recording
# (before and after must start from identical state). Fill in project-specific steps below.
set -euo pipefail
STUB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HTTP_PORT="${STUB_HTTP_PORT:-8089}"

# 1) HTTP stub: reset WireMock request journal + scenario state
if curl -fsS -X POST "http://127.0.0.1:${HTTP_PORT}/__admin/reset" >/dev/null 2>&1; then
  echo "[reset] wiremock state reset"
else
  echo "[reset] WARN: wiremock not reachable on ${HTTP_PORT}" >&2
fi

# 2) MQ: purge queues / restart broker so no leftover messages are consumed
# docker compose -f "$STUB_DIR/docker-compose.yml" restart rabbitmq
# docker compose -f "$STUB_DIR/docker-compose.yml" restart kafka
# docker compose -f "$STUB_DIR/docker-compose.yml" restart activemq

# 3) Files: clear the directory the app writes to (must match -Dtape.fileRoot / app config)
if [[ -n "${TAPE_FILE_ROOT:-}" ]]; then
  mkdir -p "$TAPE_FILE_ROOT"
  find "$TAPE_FILE_ROOT" -mindepth 1 -delete 2>/dev/null || true
  echo "[reset] cleared files under $TAPE_FILE_ROOT"
fi

# 4) Database: re-seed / recreate schema so IDs and rows are deterministic
# e.g. mysql -h 127.0.0.1 app < db/schema.sql && mysql -h 127.0.0.1 app < db/seed.sql
# or restart the app against an in-memory DB (fresh state on every start).

echo "[reset] done — review the commented steps in reset.sh"
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Scaffold HTTP/MQ stubs from api-inventory.json")
    parser.add_argument("--inventory", required=True, help="api-inventory.json")
    parser.add_argument("--root", default=".", help="project root")
    parser.add_argument("--out", help="stub directory (default: <root>/parity-tests/stubs)")
    parser.add_argument("--http-port", type=int, default=8089, help="local WireMock port (default: 8089)")
    parser.add_argument("--force", action="store_true", help="overwrite existing generated files")
    parser.add_argument("--extra-http", action="append", default=[], metavar="URI",
                        help="additional HTTP downstream base/URI not caught by static scan (repeatable)")
    parser.add_argument("--extra-mq", action="append", default=[], metavar="URI",
                        help="additional MQ consumer/producer URI not caught by static scan (repeatable)")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    inv_path = Path(args.inventory)
    if not inv_path.is_file():
        print(f"inventory not found: {inv_path}", file=sys.stderr)
        return 2
    inventory = json.loads(inv_path.read_text(encoding="utf-8"))
    out = Path(args.out) if args.out else root / "parity-tests" / "stubs"
    out.mkdir(parents=True, exist_ok=True)

    http_targets = {}
    mq_targets = {}
    for d in inventory.get("downstream", []):
        kind = d.get("kind")
        uri = d.get("uri") or ""
        if kind == "http":
            http_targets.setdefault(http_path_of(uri), d)
        elif kind == "mq":
            mq_targets.setdefault(uri, d)
    for ep in inventory.get("endpoints", []):
        if ep.get("kind") == "camel-mq" or (ep.get("method") or "").upper() == "MQ":
            uri = ep.get("path") or ""
            mq_targets.setdefault(uri, {"kind": "mq", "uri": uri, "source": ep.get("source"),
                                        "line": ep.get("line")})
    for extra in args.extra_http:
        http_targets.setdefault(http_path_of(extra), {"kind": "http", "uri": extra, "source": "cli"})
    for extra in args.extra_mq:
        mq_targets.setdefault(extra, {"kind": "mq", "uri": extra, "source": "cli"})

    print("== scope ==")
    print(f"HTTP downstream paths: {len(http_targets)}")
    print(f"MQ uris: {len(mq_targets)}")

    print("== HTTP mappings ==")
    for path, meta in sorted(http_targets.items()):
        fname = slugify(path.strip("/")) + ".json"
        write_if_changed(out / "http" / "mappings" / fname,
                         json.dumps(mapping_template(meta.get("uri", path), path), ensure_ascii=False, indent=2) + "\n",
                         args.force)

    brokers = {mq_broker(u) for u in mq_targets}
    print("== compose / reset ==")
    write_if_changed(out / "docker-compose.yml", compose_for(brokers, args.http_port), args.force)
    reset_path = out / "reset.sh"
    write_if_changed(reset_path, RESET_TEMPLATE, args.force)
    reset_path.chmod(0o755)

    consumers = {
        "note": "Add a deterministic send script per consumer under mq/, then point cases trigger.command at it and remove \"disabled\".",
        "consumers": [
            {
                "uri": uri,
                "scheme": scheme_of(uri),
                "broker": mq_broker(uri),
                "source": meta.get("source"),
                "line": meta.get("line"),
                "suggestedScript": f"mq/send-{slugify(uri)}.sh",
            }
            for uri, meta in sorted(mq_targets.items())
        ],
    }
    write_if_changed(out / "mq" / "consumers.json",
                     json.dumps(consumers, ensure_ascii=False, indent=2) + "\n", args.force)

    readme = ["# Stub 环境（由 scaffold_stubs.py 生成，请补齐）", "",
              "本地确定性 stub 只覆盖下游 HTTP 与 MQ。应用源码、用例、断言都不应被修改来迁就 stub。", "",
              "## 下游清单", "", "| 类型 | 目标 | 对应文件 |", "| --- | --- | --- |"]
    for path, meta in sorted(http_targets.items()):
        readme.append(f"| HTTP | `{meta.get('uri', path)}` | `http/mappings/{slugify(path.strip('/'))}.json` |")
    for uri in sorted(mq_targets):
        readme.append(f"| MQ | `{uri}` | `mq/consumers.json` / `mq/send-{slugify(uri)}.sh` |")
    readme += [
        "", "## 启动与重置", "",
        "```bash",
        "cd parity-tests/stubs",
        "docker compose up -d          # WireMock: http://127.0.0.1:%d" % args.http_port,
        "curl -fsS http://127.0.0.1:%d/__admin/mappings   # 确认 mapping 已加载" % args.http_port,
        "./reset.sh                    # 每次录制（before/after）前执行",
        "```", "",
        "## 把应用指向 stub", "",
        "- 通过启动参数/环境变量把应用的 HTTP 下游 base URL 改为 `http://127.0.0.1:%d`（不要改业务代码里的默认值）" % args.http_port,
        "- 把 MQ broker 地址改为 docker-compose 暴露的本地端口；队列/topic 名称保持不变",
        "- 把实际使用的应用配置项记录在此文件（键名 + 值），供 test agent 启动时传入", "",
        "## WireMock mapping 注意", "",
        "- 响应必须是固定值（无随机数、无当前时间、无自增 ID）；需要动态值的地方要在 `parity-tests/compare.json` 中做最小归一化并记录理由",
        "- 不要添加 catch-all 的 200 mapping：未命中的下游请求应显式失败（404），避免假通过",
        "- 每个 case 需要的错误分支（4xx/5xx/超时）用 WireMock scenario 或 query/路径区分，不要依赖调用顺序",
        "", "## MQ 发送示例", "",
        "- RabbitMQ: `curl -u guest:guest -X POST http://127.0.0.1:15672/api/exchanges/%2f/amq.default/publish -H 'Content-Type: application/json' -d '{\"properties\":{},\"routing_key\":\"orders.created\",\"payload\":\"{\\\"orderId\\\":1}\",\"payload_encoding\":\"string\"}'`",
        "- Kafka: `echo '{\"orderId\":1}' | docker compose exec -T kafka kafka-console-producer.sh --bootstrap-server localhost:9092 --topic orders.created`",
        "- ActiveMQ: `curl -u admin:admin -X POST 'http://127.0.0.1:8161/api/message/orders.created?type=queue' -d 'body={\"orderId\":1}'`（或使用项目的 mq send 工具）",
        "",
    ]
    write_if_changed(out / "README.md", "\n".join(readme), args.force)

    print(f"\nstub dir: {out}")
    print("next: fill mapping responses, write MQ send scripts, complete reset.sh, start compose and verify with curl")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
