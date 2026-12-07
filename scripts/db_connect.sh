#!/usr/bin/env bash
# Connect to the shared MySQL server using Environment Modules (module avail / module add).
#
#   export DB_HOST=10.x.x.x DB_USER=projectareawrite DB_NAME=<your_db>
#   ./scripts/db_connect.sh
#
# NOTE:  -P (capital) = port,  -p (small) = password prompt.
#        "mysql -p 3306" would treat 3306 as the DATABASE name, not the port.
set -euo pipefail

: "${DB_HOST:?set DB_HOST}"; : "${DB_USER:?set DB_USER}"; : "${DB_NAME:?set DB_NAME}"
DB_PORT="${DB_PORT:-3306}"

# Make the 'module' command available in non-interactive shells
if ! command -v module >/dev/null 2>&1; then
  for f in /etc/profile.d/modules.sh /usr/share/lmod/lmod/init/bash /etc/profile.d/lmod.sh; do
    [ -f "$f" ] && source "$f" && break
  done
fi

if command -v module >/dev/null 2>&1; then
  module avail mysql 2>&1 | grep -i mysql || true
  module add mysql/8.0.27
fi

command -v mysql >/dev/null || { echo "mysql client not found (module load failed?)"; exit 1; }

# -p with no value => prompts for password (keeps it out of shell history / ps output)
exec mysql --host="$DB_HOST" --port="$DB_PORT" --user="$DB_USER" -p "$DB_NAME"
