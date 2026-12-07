#!/usr/bin/env bash
# Create the tables + seed data on the SHARED MySQL server (instead of the local container).
#   export DB_HOST=10.x.x.x DB_USER=projectareawrite DB_NAME=<your_db>
#   ./scripts/apply_schema_remote.sh
# The user needs CREATE, ALTER, INDEX, REFERENCES, CREATE VIEW, INSERT, SELECT, UPDATE, DELETE
# on DB_NAME. Safe to re-run (IF NOT EXISTS / INSERT IGNORE).
set -euo pipefail
cd "$(dirname "$0")/.."

: "${DB_HOST:?set DB_HOST}"; : "${DB_USER:?set DB_USER}"; : "${DB_NAME:?set DB_NAME}"
DB_PORT="${DB_PORT:-3306}"

if ! command -v module >/dev/null 2>&1; then
  for f in /etc/profile.d/modules.sh /usr/share/lmod/lmod/init/bash /etc/profile.d/lmod.sh; do
    [ -f "$f" ] && source "$f" && break
  done
fi
command -v module >/dev/null 2>&1 && module add mysql/8.0.27

read -rsp "Password for $DB_USER@$DB_HOST: " MYSQL_PWD; echo
export MYSQL_PWD          # read by the mysql client; not visible in `ps`

for f in mysql/init/01_schema.sql mysql/init/02_seed_categories.sql; do
  echo ">> applying $f"
  mysql --host="$DB_HOST" --port="$DB_PORT" --user="$DB_USER" "$DB_NAME" < "$f"
done
mysql --host="$DB_HOST" --port="$DB_PORT" --user="$DB_USER" "$DB_NAME" \
  -e "SHOW TABLES; SELECT COUNT(*) AS categories FROM file_categories;"
unset MYSQL_PWD
