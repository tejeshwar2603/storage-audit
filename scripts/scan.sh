#!/usr/bin/env bash
# Run the Python scanner inside the fs-scanner container from the Ubuntu terminal.
#   ./scripts/scan.sh /data/projects/teamA                # scan + save to DB
#   ./scripts/scan.sh /data/projects/teamA --dry-run      # test only, no DB writes
#   ./scripts/scan.sh /data/projects/teamA --no-dedupe    # skip duplicate check (faster)
# The JSON report lands in ./reports/ on the host.
set -euo pipefail
[ $# -ge 1 ] || { echo "usage: $0 <host-path> [--dry-run] [--no-dedupe] [--stale-days N]"; exit 1; }
cd "$(dirname "$0")/.."
REPORT="scan_manual_$(date +%Y%m%d_%H%M%S).json"
sudo docker exec -e TRIGGERED_BY="manual:$USER" fs-scanner \
  python scan.py --path "$1" "${@:2}" --json-out "/app/reports/$REPORT"
echo "Report: $(pwd)/reports/$REPORT"
