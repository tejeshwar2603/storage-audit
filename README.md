# Storage Audit – File Ownership, Staleness & Wastage Analyser

Scans a folder tree on Linux, records **who owns what**, **what type of files** they are,
**which files nobody has touched in 2+ years**, and **where storage is being wasted**
(stale data, old logs/temp, duplicates, empty files and folders). Results go into MySQL,
Jenkins runs the scans on demand or on a schedule, and a Streamlit dashboard shows the results.

```
                 ┌──────────────────────── Ubuntu host ─────────────────────────┐
                 │                                                              │
  Browser ──────►│  :8080  ┌──────────────┐  docker exec   ┌──────────────────┐  │
  (Jenkins UI)   │         │  fs-jenkins  │ ─────────────► │   fs-scanner     │  │
                 │         │  pipelines   │  (docker.sock) │  python scanner  │  │
                 │         └──────────────┘                │  + Streamlit     │  │
  Browser ──────►│  :8501 ───────────────────────────────► │   dashboard      │  │
  (Dashboard)    │                                         └───────┬──────────┘  │
                 │   /data (host) ──── mounted READ-ONLY ──► /scan_root          │
                 │                                                 │ SQL        │
                 │                                         ┌───────▼──────────┐  │
                 │  :3307 ───────────────────────────────► │    fs-mysql      │  │
                 │                                         │   MySQL 8.0      │  │
                 │                                         └──────────────────┘  │
                 └──────────────────────────────────────────────────────────────┘
        (or point DB_HOST at your shared MySQL server and skip fs-mysql)
```

## What you get

| Question | Where it's answered |
|---|---|
| Who owns the files / who uses the most space? | `owner_summary`, dashboard **Overview** |
| What kinds of files are there? | `category_summary` (16 categories, configurable in DB) |
| Which sub-folders hold the most (stale) data? | `directory_summary` (recursive totals per folder level), **Folders** tab |
| Which files haven't been used in 2 years? | `file_inventory.is_stale`, **Stale files** tab + CSV export |
| Which files are duplicates? | `duplicate_groups` + DUPLICATE findings, **Duplicates** tab |
| How much space could we free up? | `scan_runs.reclaimable_bytes`, `wastage_findings`, **Wastage** tab |
| Is it getting better or worse? | one `scan_runs` row per scan, **Trend** tab |

## Quick start (local MySQL container)

```bash
cp .env.example .env               # set passwords, SCAN_HOST_ROOT, DOCKER_GID
sudo docker compose up -d --build
sudo docker compose ps                  # all 3 should be "running"/"healthy"
sudo docker exec fs-scanner python scan.py --healthcheck
sudo docker exec fs-scanner python scan.py --path /data/some/folder
# dashboard -> http://<server-ip>:8501     jenkins -> http://<server-ip>:8080
```

**Main guide: `docs/Storage_Audit_Guide_v2.pdf`** (code flow, sample-data walkthrough, dashboard screenshots).

Markdown walkthrough, including Jenkins job setup and using your shared MySQL server
(`module add mysql/8.0.27`): **[docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md)**

## Project layout

```
storage-audit/
├── docker-compose.yml          # 3 services: mysql, scanner, jenkins
├── .env.example                # all settings (copy to .env)
├── mysql/
│   ├── init/01_schema.sql      # tables, indexes, views
│   ├── init/02_seed_categories.sql  # categories + extension mapping
│   ├── upgrade/v2_duplicates.sql    # one-time upgrade of a v1 database
│   └── conf/my.cnf
├── scanner/                    # Python image
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── scan.py                 # THE scanner, one file: settings, categories, owners,
│   │                           #   DB, walk, duplicates, --healthcheck, --purge
│   └── dashboard/app.py        # Streamlit dashboard
├── jenkins/
│   ├── Dockerfile              # Jenkins LTS + docker CLI + plugins
│   └── pipelines/
│       ├── Jenkinsfile.scan    # job: storage-scan  (parameterised + weekly cron)
│       └── Jenkinsfile.purge   # job: storage-purge-old-detail (monthly)
├── scripts/
│   ├── scan.sh                 # run a scan from the terminal (sudo docker exec)
│   ├── db_shell.sh             # mysql prompt on the local DB container
│   ├── jenkins_cli.sh          # any Jenkins CLI command from the terminal
│   ├── jenkins_create_jobs.sh  # create/update both Jenkins jobs, no browser
│   ├── db_connect.sh           # module add mysql + connect to shared DB
│   ├── apply_schema_remote.sh  # create tables on shared DB
│   └── run_scan_on_host.sh     # run scanner without Docker
├── reports/                    # JSON report per run
└── docs/
    ├── SETUP_GUIDE.md          # step-by-step, end to end
    ├── DB_SCHEMA.md            # tables, ER diagram, sample queries
    └── DESIGN_NOTES.md         # Streamlit vs HTML, atime caveats, scaling
```

## Scanner options

```
python scan.py --path /data/projects/teamA   # required, HOST path under SCAN_HOST_ROOT
               [--stale-days 730]            # 2 years
               [--large-mb 100]              # STALE_LARGE threshold
               [--summary-depth 4]           # folder levels kept in directory_summary
               [--no-dedupe]                 # skip duplicate detection (ON by default)
               [--dry-run]                   # no DB, print JSON summary
               [--json-out file.json]
python scan.py --healthcheck                 # DB + mount check
python scan.py --purge --keep 3 [--dry-run]  # retention of file-level detail
```

**Definition of "stale"**: a file is stale when **both** its last access time (atime)
**and** last modification time (mtime) are older than `--stale-days`.
Read [docs/DESIGN_NOTES.md](docs/DESIGN_NOTES.md#1-how-reliable-is-not-accessed-in-2-years)
before you rely on atime.
