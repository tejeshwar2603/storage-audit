#!/usr/bin/env bash
# Open a MySQL prompt on the LOCAL fs-mysql container, from the Ubuntu terminal.
#   ./scripts/db_shell.sh                       # interactive mysql> prompt
#   ./scripts/db_shell.sh -e "SELECT * FROM scan_runs ORDER BY run_id DESC LIMIT 5"
#   ./scripts/db_shell.sh < some_query.sql
# Uses the credentials already inside the container (no password typing).
set -euo pipefail
TTY=""; [ -t 0 ] && TTY="-t"
exec sudo docker exec -i $TTY fs-mysql sh -c \
  'MYSQL_PWD="$MYSQL_PASSWORD" exec mysql -u"$MYSQL_USER" --table "$MYSQL_DATABASE" "$@"' sh "$@"
