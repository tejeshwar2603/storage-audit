#!/usr/bin/env bash
# Run the scanner directly on a host WITHOUT Docker (e.g. a shared server where
# you can't run containers). Uses a Python venv and the same .env file.
#   ./scripts/run_scan_on_host.sh /data/projects/teamA [--no-dedupe]
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || { echo "create .env first (cp .env.example .env)"; exit 1; }
set -a; source .env; set +a
unset SCAN_CONTAINER_ROOT                 # host mode: paths are used as-is
export HOST_PASSWD_FILE=/etc/passwd HOST_GROUP_FILE=/etc/group REPORT_DIR="$PWD/reports"

if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r scanner/requirements.txt
fi

cd scanner
exec ../.venv/bin/python scan.py --path "$1" "${@:2}" \
     --json-out "../reports/scan_$(date +%Y%m%d_%H%M%S).json"
