#!/usr/bin/env bash
# Trigger the storage-scan Jenkins job for one path, follow its console log live,
# and exit with the build result. Works with any Jenkins reachable over HTTP.
#
#   export JENKINS_URL=http://localhost:8080           # default; or your own Jenkins
#   echo 'admin:<api-token>' > ~/.jenkins_auth && chmod 600 ~/.jenkins_auth
#   ./scripts/trigger_scan.sh /data/projA
#   ./scripts/trigger_scan.sh /data/projA --no-dedupe --stale-days 365 --large-mb 500
#
# Env: JENKINS_URL, JOB (default storage-scan), JENKINS_AUTH_FILE (default ~/.jenkins_auth)
set -euo pipefail

usage() { echo "usage: $0 <host-path> [--no-dedupe] [--stale-days N] [--large-mb N]"; exit 1; }
[ $# -ge 1 ] || usage

JENKINS_URL="${JENKINS_URL:-http://localhost:8080}"; JENKINS_URL="${JENKINS_URL%/}"
JOB="${JOB:-storage-scan}"
AUTH_FILE="${JENKINS_AUTH_FILE:-$HOME/.jenkins_auth}"
[ -r "$AUTH_FILE" ] || { echo "Missing $AUTH_FILE (one line: user:api-token)"; exit 1; }

SCAN_PATH="$1"; shift
DEDUPE=true; STALE=730; LARGE=100
while [ $# -gt 0 ]; do
  case "$1" in
    --no-dedupe)  DEDUPE=false ;;
    --stale-days) STALE="$2"; shift ;;
    --large-mb)   LARGE="$2"; shift ;;
    *) usage ;;
  esac
  shift
done

JAR="$(mktemp)"; trap 'rm -f "$JAR"' EXIT
jc() { curl -fsS -u "$(cat "$AUTH_FILE")" -b "$JAR" -c "$JAR" "$@"; }
json() { python3 -c "import sys,json; d=json.load(sys.stdin); print(eval(sys.argv[1]))" "$1"; }

# CSRF crumb: not needed with an API token, required with a password. Harmless either way.
CRUMB=()
if c=$(jc "$JENKINS_URL/crumbIssuer/api/json" 2>/dev/null); then
  CRUMB=(-H "$(echo "$c" | json 'd["crumbRequestField"]+":"+d["crumb"]')")
fi

# 1. Queue the build. Jenkins answers with the queue item URL in the Location header.
QUEUE=$(jc -X POST "${CRUMB[@]}" -o /dev/null -D - \
          --data-urlencode "SCAN_PATH=$SCAN_PATH" \
          --data-urlencode "STALE_DAYS=$STALE" \
          --data-urlencode "LARGE_FILE_MB=$LARGE" \
          --data-urlencode "FIND_DUPLICATES=$DEDUPE" \
          "$JENKINS_URL/job/$JOB/buildWithParameters" \
        | awk 'tolower($1)=="location:"{print $2}' | tr -d '\r')
[ -n "$QUEUE" ] || { echo "Jenkins did not queue the build"; exit 1; }
echo ">> queued $JOB for SCAN_PATH=$SCAN_PATH"

# 2. Wait until the queue item becomes a build number.
for _ in $(seq 1 300); do
  N=$(jc "${QUEUE%/}/api/json" | json '(d.get("executable") or {}).get("number","")')
  [ -n "$N" ] && break
  sleep 2
done
[ -n "${N:-}" ] || { echo "Build did not start within 10 minutes (no free executor?)"; exit 1; }
BUILD="$JENKINS_URL/job/$JOB/$N"
echo ">> build #$N  $BUILD/console"

# 3. Stream the console log until the build ends.
OFF=0
while :; do
  HDR=$(mktemp)
  jc -D "$HDR" "$BUILD/logText/progressiveText?start=$OFF" \
    | sed -E $'s/\x1b\\[8mha:[^\x1b]*\x1b\\[0m//g' | grep -v '^$' || true   # drop Jenkins' hidden annotations
  OFF=$(awk 'tolower($1)=="x-text-size:"{print $2}' "$HDR" | tr -d '\r')
  MORE=$(awk 'tolower($1)=="x-more-data:"{print $2}' "$HDR" | tr -d '\r')
  rm -f "$HDR"
  [ "$MORE" = "true" ] || break
  sleep 3
done

# 4. Result.
RESULT=$(jc "$BUILD/api/json" | json 'd["result"]')
echo ">> result: $RESULT   (JSON report: $BUILD/artifact/reports/scan_$N.json)"
[ "$RESULT" = "SUCCESS" ]
