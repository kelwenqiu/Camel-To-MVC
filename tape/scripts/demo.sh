#!/usr/bin/env bash
# End-to-end demo: start the sample Spring Boot app with the recorder agent, run a few API calls,
# then show the recorded run directory (API inputs + HTTP outputs, SQL, files, messages).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AGENT="$ROOT/tape-agent/target/tape-agent.jar"
SAMPLE="$ROOT/examples/sample-springboot"
CONFIG="$SAMPLE/tape.properties"
WORK="$ROOT/recordings"
RUNS="$WORK"
HOST="127.0.0.1"
PORT="${TAPE_DEMO_PORT:-18080}"
APP_PID=""

if [[ "${1:-}" == "--build" || ! -f "$AGENT" || ! -f "$SAMPLE/target/tape-sample.jar" ]]; then
  echo "== building agent and sample app =="
  (cd "$ROOT" && mvn -q -DskipTests package) || exit 1
  (cd "$SAMPLE" && mvn -q -DskipTests package) || exit 1
fi

log()  { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }
fail() { printf '\n[FAIL] %s\n' "$*" >&2; exit 1; }

wait_port() {
  for _ in $(seq 1 160); do
    if (echo > "/dev/tcp/$HOST/$1") 2>/dev/null; then return 0; fi
    sleep 0.25
  done
  return 1
}

stop_app() {
  if [[ -n "$APP_PID" ]] && kill -0 "$APP_PID" 2>/dev/null; then
    kill -TERM "$APP_PID" 2>/dev/null || true
    for _ in $(seq 1 80); do
      kill -0 "$APP_PID" 2>/dev/null || break
      sleep 0.1
    done
    kill -KILL "$APP_PID" 2>/dev/null || true
    wait "$APP_PID" 2>/dev/null || true
  fi
  APP_PID=""
}
trap stop_app EXIT

log "starting sample app with tape agent (run=baseline)"
rm -rf "$WORK"
mkdir -p "$RUNS"
rm -rf "$SAMPLE/target/sample-files"
(cd "$SAMPLE" && exec java \
    -Dtape.dir="$RUNS" \
    -Dtape.run="baseline" \
    -Dtape.fileRoot="$SAMPLE/target/sample-files" \
    -Dtape.debug=false \
    -javaagent:"$AGENT=@$CONFIG" \
    -jar target/tape-sample.jar \
    --server.port="$PORT") > "$WORK/app.log" 2>&1 &
APP_PID=$!
if ! wait_port "$PORT"; then
  tail -40 "$WORK/app.log" >&2
  fail "sample app did not start"
fi

log "running API calls (7 requests)"
curl -fsS -o /dev/null -H 'X-Tape-Trace-Id: demo-1' "http://$HOST:$PORT/api/products/SKU-001"
curl -fsS -o /dev/null -X POST "http://$HOST:$PORT/api/orders" -H 'Content-Type: application/json' \
     -H 'X-Tape-Trace-Id: demo-2' -d '{"customer":"alice","sku":"SKU-001","qty":2}'
curl -fsS -o /dev/null -H 'X-Tape-Trace-Id: demo-3' "http://$HOST:$PORT/api/orders/1"
curl -fsS -o /dev/null -H 'X-Tape-Trace-Id: demo-4' "http://$HOST:$PORT/api/orders/1/confirmation"
curl -fsS -o /dev/null -X POST "http://$HOST:$PORT/api/orders" -H 'Content-Type: application/json' \
     -H 'X-Tape-Trace-Id: demo-5' -d '{"customer":"bob","sku":"SKU-002","qty":3}'
curl -fsS -o /dev/null -H 'X-Tape-Trace-Id: demo-6' "http://$HOST:$PORT/api/orders/2"
curl -fsS -o /dev/null -X POST "http://$HOST:$PORT/api/echo" -H 'Content-Type: application/json' \
     -H 'X-Tape-Trace-Id: demo-7' -d '{"message":"hello-restclient"}'
stop_app

if grep -q "internal error" "$WORK/app.log"; then
  fail "agent logged internal errors (see $WORK/app.log)"
fi

log "recorded run: $RUNS/baseline"
echo "request files: $(find "$RUNS/baseline/requests" -name '*.json' | wc -l)"
if [ -f "$RUNS/baseline/background.json" ]; then
  echo "background events: $(grep -c '"seq"' "$RUNS/baseline/background.json" || true)"
fi

log "manifest"
cat "$RUNS/baseline/manifest.json"

log "requests directory"
ls -1 "$RUNS/baseline/requests"

log "one formatted request file (GET /api/products/SKU-001)"
cat "$RUNS/baseline/requests/"*-GET-api-products-sku-001.json | head -80

echo
echo "Run directory: $RUNS/baseline"
