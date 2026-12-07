# Setup Guide – end to end on Ubuntu

> The PDF **Storage_Audit_Ubuntu_Guide.pdf** is the main, terminal-only version of this guide
> (everything with `sudo docker`, Jenkins via CLI). This file is the short Markdown reference.

Steps 1–3 set up the server, 4 the database, 5 the containers, 6 Jenkins, 7 the first scan,
8 the dashboard, and 9 day-to-day running. Every step finishes with a check.

---

## 1. Prerequisites

| Item | Minimum |
|---|---|
| Ubuntu | 22.04 / 24.04 |
| RAM | 4 GB (MySQL 1 GB buffer pool + Jenkins + Streamlit) |
| Disk for MySQL | roughly **300–400 bytes per file scanned, per run kept**. 10 M files × 3 runs ≈ 10–12 GB |
| Access | sudo on the host, read access to the folders you want to scan |

## 2. Install Docker Engine + Compose plugin

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
 | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker $USER      # log out and back in afterwards
```

✅ **Check:** `sudo docker run --rm hello-world` and `sudo docker compose version`

## 3. Get the project and configure `.env`

```bash
cd /opt && sudo mkdir storage-audit && sudo chown $USER storage-audit
# copy/unzip the project here, then:
cd /opt/storage-audit
cp .env.example .env
chmod 600 .env
stat -c %g /var/run/docker.sock      # put this number in DOCKER_GID
```

Edit `.env`:

| Variable | What to set |
|---|---|
| `SCAN_HOST_ROOT` | Top folder on the host that may be scanned, e.g. `/data` or `/projects`. It is mounted **read-only**. Every scan path must sit under it. |
| `DB_*`, `MYSQL_ROOT_PASSWORD` | Strong passwords (local DB), or your shared-DB details (step 4B). |
| `DOCKER_GID` | Output of the `getent` command above. |
| `STALE_DAYS`, `LARGE_FILE_MB`, `JUNK_DAYS` | Defaults: 730 / 100 / 90. |

✅ **Check:** `ls $SCAN_HOST_ROOT` works as your user, and `grep DOCKER_GID .env` shows the right number.

## 4. Database – choose A or B

### 4A. Local MySQL container (default, easiest)
Nothing to do yet. On its **first** start, the `fs-mysql` container runs
`mysql/init/01_schema.sql` and `02_seed_categories.sql` automatically.

> The init scripts only run when the `mysql_data` volume is empty. To re-initialise:
> `sudo docker compose down -v` (**this deletes all scan data**).

### 4B. Your shared MySQL server (the `module add mysql` setup)

Your shared servers use Environment Modules to provide the MySQL client:

```bash
module avail mysql            # list available versions
module add mysql/8.0.27       # same as: module load mysql/8.0.27
which mysql && mysql --version
```

Connect like this. **Note: capital `-P` is the port and small `-p` asks for the password.**
`mysql -h 10.x.x.x -p 3306 ...` would treat `3306` as the *database name*.

```bash
mysql -h 10.x.x.x -P 3306 -u projectareawrite -p <database_name>
```

Create the tables on the shared server (safe to re-run):

```bash
export DB_HOST=10.x.x.x DB_PORT=3306 DB_USER=projectareawrite DB_NAME=<database_name>
./scripts/apply_schema_remote.sh        # runs module add, prompts for password
./scripts/db_connect.sh                 # interactive shell later
```

The user needs these privileges on that database: `SELECT, INSERT, UPDATE, DELETE, CREATE,
ALTER, INDEX, REFERENCES, CREATE VIEW`. Ask your DBA if `apply_schema_remote.sh` fails with
"command denied".

Then in `.env` set `DB_HOST=10.x.x.x`, `DB_PORT=3306`, `DB_USER=projectareawrite`,
`DB_PASSWORD=...`, `DB_NAME=<database_name>`.

> `module add` is only needed on the **host** for the `mysql` command-line client. The Python
> container talks to MySQL with its own driver (PyMySQL) and needs no modules.
> Make sure the Docker host can reach the DB: `nc -zv 10.x.x.x 3306`.

✅ **Check:** `SHOW TABLES;` lists 9 tables + 2 views, and `SELECT COUNT(*) FROM file_categories;` returns 16.

## 5. Build and start the containers

```bash
cd /opt/storage-audit
# 4A (local DB):
sudo docker compose up -d --build
# 4B (shared DB) - don't start the local mysql:
sudo docker compose up -d --build --no-deps scanner jenkins

sudo docker compose ps
sudo docker compose logs -f mysql        # wait for "ready for connections" (first start ~30-60 s)
```

✅ **Check:**
```bash
sudo docker exec fs-scanner python scan.py --healthcheck
# [OK] DB mysql:3306/storage_audit - 16 categories
# [OK] scan root /data mounted at /scan_root
sudo docker exec fs-jenkins docker ps    # Jenkins can talk to Docker
```

If `sudo docker exec fs-jenkins docker ps` says *permission denied*, `DOCKER_GID` is wrong. Fix it
and run `sudo docker compose up -d jenkins`.

## 6. Jenkins setup

### 6.1 Log in
There is no unlock wizard. On first start, `jenkins/init.groovy.d/` creates the admin user from
`JENKINS_ADMIN_USER` / `JENKINS_ADMIN_PASSWORD` in `.env` (look for
`[init] created Jenkins admin user` in `sudo docker compose logs jenkins`).
Open `http://<server-ip>:8080` and log in with those credentials. The image already contains
Pipeline, Git, Timestamper, Workspace Cleanup, Build Timeout and Email Extension.

### 6.2 Create the scan job – `storage-scan`
1. **New Item** → name `storage-scan` → **Pipeline** → OK
2. **Pipeline** section → Definition: choose one of:
   - **Pipeline script**: paste the contents of `jenkins/pipelines/Jenkinsfile.scan`
     (it is also inside the container at `/pipelines/Jenkinsfile.scan`)
   - **Pipeline script from SCM** (if you put this project in Git): SCM = Git, repo URL,
     Script Path = `jenkins/pipelines/Jenkinsfile.scan`  ← recommended long term
3. Save → click **Build Now** once. The first build registers the parameters and may fail
   or use defaults; that's normal for parameterised pipelines.
4. From then on, use **Build with Parameters**:

| Parameter | Example | Notes |
|---|---|---|
| `SCAN_PATH` | `/data/projects/teamA` | Host path under `SCAN_HOST_ROOT` |
| `STALE_DAYS` | `730` | 2 years |
| `LARGE_FILE_MB` | `100` | |
| `FIND_DUPLICATES` | off | Turn on for a deeper (slower) scan |

Stages: **Validate input → Pre-checks (healthcheck) → Scan → Report (archives JSON)**.
The job also runs automatically every Sunday at about 02:00 with the default parameters.
Change `defaultValue` of `SCAN_PATH` and the `cron(...)` line to suit you.

> **Several folders on a schedule?** Copy the job (`storage-scan-teamA`, `storage-scan-teamB`...)
> with a different default `SCAN_PATH`. Or create one "orchestrator" pipeline with
> `build job: 'storage-scan', parameters: [string(name: 'SCAN_PATH', value: '/data/x')]` per folder.

If Jenkins shows *"Scripts not permitted to use method ... getBuildCauses"*, approve it
under **Manage Jenkins → In-process Script Approval**.

### 6.3 Create the retention job – `storage-purge-old-detail`
Same steps, using `Jenkinsfile.purge`. It runs monthly and keeps per-file detail only for the
newest `KEEP_RUNS` scans of each path. It defaults to **DRY_RUN = true**, so review its output
before you untick it.

✅ **Check:** a `storage-scan` build is green, the console log ends with
`done: SUCCESS | N files | ...` and `scan_N.json` appears under **Build Artifacts**.

## 7. Run a scan by hand (without Jenkins)

```bash
sudo docker exec fs-scanner python scan.py --path /data/projects/teamA --dry-run   # test
sudo docker exec fs-scanner python scan.py --path /data/projects/teamA
sudo docker exec fs-scanner python scan.py --path /data/projects/teamA --no-dedupe   # skip duplicate check
```

Without Docker (e.g. on a shared server where containers aren't allowed):
```bash
./scripts/run_scan_on_host.sh /data/projects/teamA
```

✅ **Check (SQL):**
```sql
SELECT run_id, root_path, status, total_files,
       ROUND(total_bytes/POW(1024,3),2) AS total_gb,
       ROUND(stale_bytes/POW(1024,3),2) AS stale_gb, error_count
FROM scan_runs ORDER BY run_id DESC LIMIT 5;
```
`PARTIAL` means some folders couldn't be read. `notes` lists examples. See step 9.

## 8. Dashboard

Open `http://<server-ip>:8501`.

| Tab | Shows |
|---|---|
| KPIs | total size, file count, stale size and %, reclaimable estimate |
| Overview | size by category and by owner (active vs stale), owner table |
| Folders | top folders by stale data at a chosen depth below the scan path |
| Stale files | largest stale files, filter by owner/category/size, **CSV download** |
| Wastage findings | STALE_LARGE / TEMP_JUNK / DUPLICATE / EMPTY_* with CSV download |
| Trend | total vs stale over time for the same path |

Data is cached for 5 minutes. Use **↻ Refresh data** in the sidebar after a scan.

**Restricting access:** the dashboard has no login. Keep it on an internal network, or put it
behind nginx with basic auth / SSO. Ideally, also give it a read-only DB user:
```sql
CREATE USER 'audit_ro'@'%' IDENTIFIED BY '...';
GRANT SELECT ON storage_audit.* TO 'audit_ro'@'%';
```
To use that user, add a separate `dashboard` service with `DB_USER=audit_ro` (see DESIGN_NOTES §4).

## 9. Operations

| Task | Command |
|---|---|
| Logs | `sudo docker compose logs -f scanner` / `jenkins` / `mysql` |
| Run the Jenkins scan for a path and follow its log | `JENKINS_URL=http://localhost:8080 ./scripts/trigger_scan.sh /data/projects/teamA [--no-dedupe]` (needs `~/.jenkins_auth` = `user:api-token`) |
| Restart after code change | `sudo docker compose up -d --build scanner` |
| Backup DB | `sudo docker exec fs-mysql sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction storage_audit' \| gzip > backup_$(date +%F).sql.gz` |
| Backup Jenkins | `sudo docker run --rm -v storage-audit_jenkins_home:/v -v $PWD:/b alpine tar czf /b/jenkins_home.tgz -C /v .` |
| Add file extension → category | `INSERT INTO extension_category_map VALUES ('nii', (SELECT category_id FROM file_categories WHERE category_name='Data'));` (applies to the next scan) |
| Stop everything | `sudo docker compose down` (data kept) |

### Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `is not under the allowed root` | `SCAN_PATH` must start with `SCAN_HOST_ROOT`. To scan elsewhere, change `SCAN_HOST_ROOT` and `sudo docker compose up -d scanner`. |
| Status `PARTIAL`, many PermissionError | The container runs as root, but root-squashed NFS mounts still deny access. Scan from a host/user that can read those folders, or use `run_scan_on_host.sh` as a privileged service account. |
| Owners show as `uid:12345` | That user is in LDAP/AD, not in `/etc/passwd`. Run the scanner on the host (`run_scan_on_host.sh`) where `getent passwd` knows LDAP users, or export them: `getent passwd > /opt/storage-audit/passwd.full` and mount that file instead. |
| Almost nothing is stale even on old shares | The filesystem may be mounted `relatime`, or backup/antivirus jobs may be reading files and refreshing atime. See DESIGN_NOTES §1. |
| `Can't connect to MySQL server on 'mysql'` | Local DB not started, or `DB_HOST` is wrong for the shared DB. Run `sudo docker exec fs-scanner sh -c 'nc -zv $DB_HOST $DB_PORT'`. |
| Jenkins `permission denied ... docker.sock` | `DOCKER_GID` mismatch (step 5). |
| Build fails: `dial tcp ...:443: connect: no route to host` (WSL) | WSL itself has no internet, often because a third-party firewall (McAfee, 360…) blocks the WSL NAT network. Test with `curl -sI https://registry-1.docker.io/v2/` (expect `401`). Fix: set `networkingMode=mirrored` under `[wsl2]` in `%USERPROFILE%\.wslconfig`, then `wsl --shutdown`. |
| Build hangs at `jenkins-plugin-cli` | Plugin downloads stall on the Docker bridge network. The Jenkins build already uses `network: host` in `docker-compose.yml`. If it still hangs, cancel and rerun; `get.jenkins.io` picks a different mirror each time. |
| `Bind for 0.0.0.0:8080 failed: port is already allocated` | Another container or service is using the port (`sudo ss -ltnp \| grep 8080`). Stop it, or change `JENKINS_PORT` / `DASHBOARD_PORT` in `.env`. Then run `sudo docker compose up -d --force-recreate jenkins scanner`, because containers created during the failed start come up with no network. |
| MySQL init scripts didn't run | Volume already existed. Apply manually: `sudo docker exec -i fs-mysql mysql -uroot -p<root> storage_audit < mysql/init/01_schema.sql` (same for 02). |
