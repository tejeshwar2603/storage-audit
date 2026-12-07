#!/usr/bin/env bash
# Create (or update) the two Jenkins jobs from the Jenkinsfiles - terminal only.
#   ./scripts/jenkins_create_jobs.sh
# Re-run it any time you edit jenkins/pipelines/Jenkinsfile.* to push the change.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p jenkins/jobs

# Build a Jenkins job config.xml: pipeline script + parameter definitions
make_xml() {   # $1=Jenkinsfile  $2=description  $3=params "TYPE|NAME|DEFAULT|DESC;..."
  python3 - "$1" "$2" "$3" <<'PY'
import sys, html
src, desc, params = sys.argv[1:4]
e = html.escape
pdefs = []
for p in filter(None, params.split(";")):
    kind, name, default, pdesc = p.split("|")
    if kind == "bool":
        pdefs.append(f"<hudson.model.BooleanParameterDefinition><name>{e(name)}</name>"
                     f"<description>{e(pdesc)}</description><defaultValue>{default}</defaultValue>"
                     f"</hudson.model.BooleanParameterDefinition>")
    else:
        pdefs.append(f"<hudson.model.StringParameterDefinition><name>{e(name)}</name>"
                     f"<description>{e(pdesc)}</description><defaultValue>{e(default)}</defaultValue>"
                     f"<trim>true</trim></hudson.model.StringParameterDefinition>")
print(f"""<?xml version='1.1' encoding='UTF-8'?>
<flow-definition plugin="workflow-job">
  <description>{e(desc)}</description>
  <keepDependencies>false</keepDependencies>
  <properties>
    <hudson.model.ParametersDefinitionProperty>
      <parameterDefinitions>{''.join(pdefs)}</parameterDefinitions>
    </hudson.model.ParametersDefinitionProperty>
  </properties>
  <definition class="org.jenkinsci.plugins.workflow.cps.CpsFlowDefinition" plugin="workflow-cps">
    <script>{e(open(src).read())}</script>
    <sandbox>true</sandbox>
  </definition>
  <disabled>false</disabled>
</flow-definition>""")
PY
}

make_xml jenkins/pipelines/Jenkinsfile.scan "Scan a folder for owners, categories, stale files and wastage" \
 "str|SCAN_PATH|/data|HOST folder to scan (under SCAN_HOST_ROOT);str|STALE_DAYS|730|730 = 2 years;str|LARGE_FILE_MB|100|Stale files at least this big are flagged STALE_LARGE;bool|FIND_DUPLICATES|true|Find duplicate files (reads file content - untick for a faster scan)" \
 > jenkins/jobs/storage-scan.xml

make_xml jenkins/pipelines/Jenkinsfile.purge "Keep file-level detail only for the newest N runs per path" \
 "str|KEEP_RUNS|3|Runs per path to keep file detail for;bool|DRY_RUN|true|Only list what would be purged" \
 > jenkins/jobs/storage-purge-old-detail.xml

for job in storage-scan storage-purge-old-detail; do
  if ./scripts/jenkins_cli.sh get-job "$job" >/dev/null 2>&1; then
    ./scripts/jenkins_cli.sh update-job "$job" < "jenkins/jobs/$job.xml" && echo "updated: $job"
  else
    ./scripts/jenkins_cli.sh create-job "$job" < "jenkins/jobs/$job.xml" && echo "created: $job"
  fi
done
./scripts/jenkins_cli.sh list-jobs
