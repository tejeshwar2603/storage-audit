#!/usr/bin/env bash
# Run any Jenkins CLI command from the Ubuntu terminal (no browser needed).
# The CLI runs inside the fs-jenkins container, which already has Java.
#
#   ./scripts/jenkins_cli.sh who-am-i
#   ./scripts/jenkins_cli.sh list-jobs
#   ./scripts/jenkins_cli.sh build storage-scan -p SCAN_PATH=/data/projects/teamA -s -v
#   ./scripts/jenkins_cli.sh console storage-scan          # log of last build
#   ./scripts/jenkins_cli.sh help
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "No .env - run: cp .env.example .env"; exit 1; }
set -a; source .env; set +a
: "${JENKINS_ADMIN_PASSWORD:?set JENKINS_ADMIN_PASSWORD in .env}"
JUSER="${JENKINS_ADMIN_USER:-admin}"

# 1) wait until Jenkins answers, 2) fetch the CLI jar once, 3) store credentials in a file
#    inside the container (so the password is not visible in the process list)
for i in $(seq 1 60); do
  if sudo docker exec fs-jenkins curl -sf -o /dev/null http://localhost:8080/login; then break; fi
  [ "$i" = 60 ] && { echo "Jenkins is not answering on :8080"; exit 1; }
  sleep 3
done
sudo docker exec fs-jenkins sh -c \
  'test -s /var/jenkins_home/jenkins-cli.jar || curl -sf -o /var/jenkins_home/jenkins-cli.jar http://localhost:8080/jnlpJars/jenkins-cli.jar'
printf '%s:%s' "$JUSER" "$JENKINS_ADMIN_PASSWORD" | \
  sudo docker exec -i fs-jenkins sh -c 'umask 077; cat > /var/jenkins_home/.cli_auth'

exec sudo docker exec -i fs-jenkins java -jar /var/jenkins_home/jenkins-cli.jar \
  -s http://localhost:8080/ -auth @/var/jenkins_home/.cli_auth "$@"
