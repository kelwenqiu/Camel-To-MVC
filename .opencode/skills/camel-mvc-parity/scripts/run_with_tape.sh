#!/usr/bin/env bash
# Start an app with tape-agent, wait until ready, run test cases, gracefully stop, verify the run.
#
# Example:
#   scripts/run_with_tape.sh \
#     --agent /abs/tape-agent.jar \
#     --app-jar target/app.jar \
#     --run-dir ./recordings --run before \
#     --port 8080 --health http://127.0.0.1:8080/actuator/health \
#     --cases parity-tests/cases/all.json \
#     -- --spring.profiles.active=local
#
# Anything after "--" is appended to the application command line.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

AGENT="${TAPE_AGENT:-}"
CONFIG=""
APP_JAR=""
RUN_DIR="./recordings"
RUN_NAME=""
PORT=""
HEALTH=""
BASE_URL=""
STARTUP_TIMEOUT=120
STOP_TIMEOUT=30
CASES=""
RESULTS=""
FILE_ROOT=""
FORCE=0
VERIFY=1
JVM_ARGS=()
APP_ARGS=()

usage() {
  cat <<'USAGE'
Usage: run_with_tape.sh --agent <tape-agent.jar> --app-jar <app.jar> --run <name> [options] [-- app args...]

Required:
  --agent PATH         tape-agent.jar (or env TAPE_AGENT)
  --app-jar PATH       executable application jar (started with: java -jar)
  --run NAME           run name, output goes to <run-dir>/<run>/

Options:
  --config PATH        tape properties file passed as -javaagent:agent.jar=@PATH
  --run-dir DIR        output root directory (default: ./recordings)
  --port PORT          TCP port to wait for
  --health URL         HTTP URL polled until 2xx/3xx (takes precedence over --port)
  --base-url URL       base URL for test cases (default: http://127.0.0.1:<port>)
  --startup-timeout N  seconds to wait for readiness (default: 120)
  --stop-timeout N     seconds to wait for graceful shutdown (default: 30)
  --cases PATH         cases JSON executed after startup
  --results PATH       results JSON path (default: <run-dir>/<run>.results.json)
  --file-root DIR      value for -Dtape.fileRoot
  --jvm-arg ARG        extra JVM arg before -javaagent (repeatable)
  --force              delete an existing <run-dir>/<run> directory first
  --no-verify          skip verify_run.py after shutdown
  -h, --help           show this help

The script exits non-zero if the app fails to start, any case fails, or verification fails.
USAGE
}

die() { echo "[run_with_tape] $*" >&2; exit 2; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --agent) AGENT="$2"; shift 2 ;;
    --config) CONFIG="$2"; shift 2 ;;
    --app-jar) APP_JAR="$2"; shift 2 ;;
    --run-dir) RUN_DIR="$2"; shift 2 ;;
    --run) RUN_NAME="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --health) HEALTH="$2"; shift 2 ;;
    --base-url) BASE_URL="$2"; shift 2 ;;
    --startup-timeout) STARTUP_TIMEOUT="$2"; shift 2 ;;
    --stop-timeout) STOP_TIMEOUT="$2"; shift 2 ;;
    --cases) CASES="$2"; shift 2 ;;
    --results) RESULTS="$2"; shift 2 ;;
    --file-root) FILE_ROOT="$2"; shift 2 ;;
    --jvm-arg) JVM_ARGS+=("$2"); shift 2 ;;
    --force) FORCE=1; shift ;;
    --no-verify) VERIFY=0; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift; APP_ARGS+=("$@"); break ;;
    *) die "unknown option: $1 (use --help)" ;;
  esac
done

[[ -n "$AGENT" ]] || die "--agent is required (or set TAPE_AGENT)"
[[ -n "$APP_JAR" ]] || die "--app-jar is required"
[[ -n "$RUN_NAME" ]] || die "--run is required"
[[ -f "$AGENT" ]] || die "agent jar not found: $AGENT"
[[ -f "$APP_JAR" ]] || die "app jar not found: $APP_JAR"
if [[ -n "$CONFIG" && ! -f "$CONFIG" ]]; then die "config file not found: $CONFIG"; fi
if [[ -n "$CASES" && ! -f "$CASES" ]]; then die "cases file not found: $CASES"; fi
if [[ -z "$PORT" && -z "$HEALTH" ]]; then die "provide --port or --health"; fi
if [[ -z "$BASE_URL" ]]; then BASE_URL="http://127.0.0.1:${PORT:-8080}"; fi

AGENT="$(cd "$(dirname "$AGENT")" && pwd)/$(basename "$AGENT")"
APP_JAR="$(cd "$(dirname "$APP_JAR")" && pwd)/$(basename "$APP_JAR")"
if [[ -n "$CONFIG" ]]; then CONFIG="$(cd "$(dirname "$CONFIG")" && pwd)/$(basename "$CONFIG")"; fi
if [[ -n "$CASES" ]]; then CASES="$(cd "$(dirname "$CASES")" && pwd)/$(basename "$CASES")"; fi

mkdir -p "$RUN_DIR"
RUN_DIR="$(cd "$RUN_DIR" && pwd)"
RUN_OUT="$RUN_DIR/$RUN_NAME"
if [[ -e "$RUN_OUT" ]]; then
  if [[ "$FORCE" == "1" ]]; then
    rm -rf "$RUN_OUT"
  else
    die "run directory already exists: $RUN_OUT (pass --force to replace it)"
  fi
fi

if [[ -n "$FILE_ROOT" ]]; then
  mkdir -p "$FILE_ROOT"
  FILE_ROOT="$(cd "$FILE_ROOT" && pwd)"
fi
LOG_FILE="$RUN_DIR/$RUN_NAME.app.log"
if [[ -z "$RESULTS" && -n "$CASES" ]]; then
  RESULTS="$RUN_DIR/$RUN_NAME.results.json"
fi

cmd=(java "-Dtape.dir=$RUN_DIR" "-Dtape.run=$RUN_NAME")
if [[ -n "$FILE_ROOT" ]]; then cmd+=("-Dtape.fileRoot=$FILE_ROOT"); fi
for a in "${JVM_ARGS[@]}"; do cmd+=("$a"); done
if [[ -n "$CONFIG" ]]; then
  cmd+=("-javaagent:$AGENT=@$CONFIG")
else
  cmd+=("-javaagent:$AGENT")
fi
cmd+=(-jar "$APP_JAR")
for a in "${APP_ARGS[@]}"; do cmd+=("$a"); done

APP_PID=""
stop_app() {
  if [[ -n "$APP_PID" ]] && kill -0 "$APP_PID" 2>/dev/null; then
    kill -TERM "$APP_PID" 2>/dev/null || true
    local ticks=$((STOP_TIMEOUT * 10))
    for _ in $(seq 1 "$ticks"); do
      kill -0 "$APP_PID" 2>/dev/null || break
      sleep 0.1
    done
    if kill -0 "$APP_PID" 2>/dev/null; then
      echo "[run_with_tape] app did not stop within ${STOP_TIMEOUT}s, sending SIGKILL" >&2
      kill -KILL "$APP_PID" 2>/dev/null || true
    fi
    wait "$APP_PID" 2>/dev/null || true
  fi
  APP_PID=""
}
trap 'stop_app' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "[run_with_tape] starting app with tape agent (run=$RUN_NAME, dir=$RUN_DIR)"
echo "[run_with_tape] log: $LOG_FILE"
"${cmd[@]}" >"$LOG_FILE" 2>&1 &
APP_PID=$!

wait_ready() {
  local deadline=$((SECONDS + STARTUP_TIMEOUT))
  while [[ $SECONDS -lt $deadline ]]; do
    if ! kill -0 "$APP_PID" 2>/dev/null; then
      echo "[run_with_tape] app process exited before becoming ready" >&2
      return 1
    fi
    if [[ -n "$HEALTH" ]]; then
      if curl -fsS --max-time 2 -o /dev/null "$HEALTH" 2>/dev/null; then return 0; fi
    else
      if (echo > "/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then return 0; fi
    fi
    sleep 0.25
  done
  echo "[run_with_tape] app not ready within ${STARTUP_TIMEOUT}s" >&2
  return 1
}

if ! wait_ready; then
  echo "----- last 60 lines of $LOG_FILE -----" >&2
  tail -n 60 "$LOG_FILE" >&2 || true
  exit 1
fi
echo "[run_with_tape] app is ready ($BASE_URL)"

CASE_RC=0
if [[ -n "$CASES" ]]; then
  set +e
  if [[ -n "${TAPE_RUN_HEADER:-}" ]]; then
    python3 "$SCRIPT_DIR/run_cases.py" --cases "$CASES" --base-url "$BASE_URL" --out "$RESULTS" \
      --trace-header "$TAPE_RUN_HEADER"
  else
    python3 "$SCRIPT_DIR/run_cases.py" --cases "$CASES" --base-url "$BASE_URL" --out "$RESULTS"
  fi
  CASE_RC=$?
  set -e
fi

echo "[run_with_tape] stopping app (graceful shutdown writes manifest.finished)"
stop_app

VERIFY_RC=0
if [[ "$VERIFY" == "1" ]]; then
  args=(--run-dir "$RUN_OUT")
  if [[ -n "$CASES" ]]; then args+=(--cases "$CASES"); fi
  if [[ -n "$RESULTS" && -f "$RESULTS" ]]; then args+=(--results "$RESULTS"); fi
  if [[ -n "${TAPE_VERIFY_REQUIRE:-}" ]]; then args+=(--require "$TAPE_VERIFY_REQUIRE"); fi
  set +e
  python3 "$SCRIPT_DIR/verify_run.py" "${args[@]}"
  VERIFY_RC=$?
  set -e
fi

if [[ "$CASE_RC" != "0" || "$VERIFY_RC" != "0" ]]; then
  echo "[run_with_tape] finished with failures (cases=$CASE_RC, verify=$VERIFY_RC); run dir: $RUN_OUT" >&2
  exit 1
fi
echo "[run_with_tape] done: $RUN_OUT"
