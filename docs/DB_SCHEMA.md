# Database Schema

MySQL 8.0, InnoDB, utf8mb4. DDL lives in `mysql/init/01_schema.sql`.

## Design in one paragraph

Every scan creates one **`scan_runs`** row (the header). The scanner writes one row per file
into **`file_inventory`** (the detail), and computes **summaries** in memory: per owner, per
category, and per folder (recursive, down to `SUMMARY_DEPTH` levels). It also writes a list of
actionable **`wastage_findings`**. The dashboard reads mostly the small summary tables, so it
stays fast even when `file_inventory` has tens of millions of rows. Detail rows can be purged
for old runs (`scan.py --purge`), while summaries are kept forever for trend charts.

## ER diagram

```
 file_categories 1───* extension_category_map
       │1
       │                ┌──────────────────── scan_runs (1 per scan) ────────────────────┐
       │                │1            │1              │1              │1             │1
       *                *             *               *               *              *
 file_inventory   directory_summary  owner_summary  category_summary  wastage_findings
  (1 per file)    (1 per folder,     (1 per owner)  (1 per category)  (action list)
                   recursive totals)
 file_inventory.(run_id, path_hash) ◄─── joins ───► wastage_findings.(run_id, path_hash)
```
All child tables use `ON DELETE CASCADE`: deleting a `scan_runs` row removes everything for that run.

## Tables

### `scan_runs`: one row per execution
| Column | Type | Notes |
|---|---|---|
| run_id | INT PK AI | |
| root_path | VARCHAR(1024) | host path scanned |
| scan_host, triggered_by, jenkins_build | VARCHAR | audit trail (`jenkins:<user>`, `cron`, `manual`) |
| stale_days | INT | threshold used for this run |
| status | ENUM RUNNING/SUCCESS/PARTIAL/FAILED | PARTIAL = some paths unreadable |
| started_at, finished_at, duration_sec | | |
| total_dirs, total_files, total_bytes | BIGINT | |
| stale_files, stale_bytes | BIGINT | |
| reclaimable_bytes | BIGINT | stale ∪ old temp/logs ∪ extra duplicate copies, each byte counted once |
| error_count, notes | | sample of unreadable paths |

### `file_inventory`: one row per file per run
| Column | Type | Notes |
|---|---|---|
| file_id | BIGINT PK AI | |
| run_id | FK → scan_runs | |
| path_hash | CHAR(64) | sha256(full path). **Why:** paths up to 4096 chars can't be indexed; the hash gives a unique key `(run_id, path_hash)` and lets you match the same file across runs. |
| dir_path, file_name | VARCHAR(2048), (512) | full path = `CONCAT(dir_path,'/',file_name)` |
| extension | VARCHAR(32) | lower-case, no dot |
| category_id | FK → file_categories | |
| depth | SMALLINT | 1 = directly in scan path |
| owner_uid, owner_name, group_name | | names resolved from the host's passwd/group |
| size_bytes | BIGINT | logical size |
| allocated_bytes | BIGINT | real disk blocks (sparse files, small-file overhead) |
| last_access / last_modified / last_status_change | DATETIME | atime / mtime / ctime |
| days_since_used | INT | days since max(atime, mtime) |
| is_stale | TINYINT | 1 if days_since_used ≥ stale_days |

Indexes: `(run_id, is_stale, size_bytes)` for "largest stale files",
`(run_id, owner_name)`, `(run_id, category_id)`.

### `directory_summary`: recursive totals per folder
`(run_id, path_hash)` PK, `dir_path`, `depth` (0 = scan root), `file_count`, `total_bytes`,
`stale_files`, `stale_bytes`, `last_used` (newest activity anywhere inside).
Only folders down to `SUMMARY_DEPTH` (default 4) are stored, which bounds the row count.
`last_used` older than 2 years means the **whole folder** is untouched. These are the best
archive candidates.

### `owner_summary` / `category_summary`
Per run: `file_count, total_bytes, stale_files, stale_bytes`.

### `wastage_findings`: the action list
| finding_type | Rule | size_bytes counts as |
|---|---|---|
| STALE_LARGE | stale **and** ≥ `LARGE_FILE_MB` | file size |
| TEMP_JUNK | category Temp or Logs (incl. `*.log.1.gz`, `core.1234`, `*~`) and unused ≥ `JUNK_DAYS` | file size |
| DUPLICATE | identical content (size → first 64 KB → full SHA-256); the oldest copy is treated as the original, every other copy is a finding | file size per extra copy |
| EMPTY_FILE | 0 bytes | 0 |
| EMPTY_DIR | folder with no entries | 0 |

`dup_group` = content hash, so `GROUP BY dup_group` lists all copies together.

### `duplicate_groups`: one row per set of identical files
`(run_id, dup_group)` PK, `file_size` (one copy), `copies` (including the original), `wasted_bytes`
= file_size × (copies − 1), `original_path` and `original_owner` (the oldest copy, kept).
Each extra copy also has a DUPLICATE row in `wastage_findings` with the same `dup_group`.
`scan_runs.duplicate_files` / `duplicate_bytes` hold the totals per run.

### Reference tables
`file_categories` (16 rows) and `extension_category_map` (~110 extensions). Edit them in SQL and
the next scan picks up the change. Compound extensions such as `tar.gz` are supported.

### Views
- `v_latest_runs`: latest successful/partial run per root path
- `v_stale_files`: stale files with category name and full path

## Useful queries

```sql
-- Latest run per path, sizes in GB
SELECT root_path, run_id, started_at,
       ROUND(total_bytes/POW(1024,3),1) total_gb,
       ROUND(stale_bytes/POW(1024,3),1) stale_gb,
       ROUND(100*stale_bytes/NULLIF(total_bytes,0),1) stale_pct,
       ROUND(reclaimable_bytes/POW(1024,3),1) reclaimable_gb
FROM v_latest_runs;

-- Top 20 owners by stale data in run 12
SELECT owner_name, ROUND(stale_bytes/POW(1024,3),2) stale_gb, stale_files
FROM owner_summary WHERE run_id = 12 ORDER BY stale_bytes DESC LIMIT 20;

-- Whole folders untouched for 2 years (archive candidates), level 2
SELECT dir_path, ROUND(total_bytes/POW(1024,3),2) gb, last_used
FROM directory_summary
WHERE run_id = 12 AND depth = 2 AND last_used < NOW() - INTERVAL 2 YEAR
ORDER BY total_bytes DESC;

-- 100 biggest stale files
SELECT full_path, owner_name, category_name, ROUND(size_bytes/POW(1024,2)) mb, last_access
FROM v_stale_files WHERE run_id = 12 ORDER BY size_bytes DESC LIMIT 100;

-- Duplicate groups wasting the most space
SELECT dup_group, COUNT(*) extra_copies, SUM(size_bytes) wasted, MIN(full_path) example
FROM wastage_findings WHERE run_id = 12 AND finding_type = 'DUPLICATE'
GROUP BY dup_group ORDER BY wasted DESC LIMIT 20;

-- Per-owner email list: what each person should clean up
SELECT owner_name, finding_type, COUNT(*) n, ROUND(SUM(size_bytes)/POW(1024,3),2) gb
FROM wastage_findings WHERE run_id = 12 AND size_bytes > 0
GROUP BY owner_name, finding_type ORDER BY owner_name, gb DESC;

-- Growth between two runs of the same path, per owner
SELECT a.owner_name,
       ROUND((b.total_bytes - a.total_bytes)/POW(1024,3),2) AS growth_gb
FROM owner_summary a JOIN owner_summary b
  ON b.owner_name = a.owner_name AND a.run_id = 10 AND b.run_id = 12
ORDER BY growth_gb DESC;
```

## Sizing and retention

- Roughly 300–400 bytes per `file_inventory` row including indexes.
  5 M files ≈ 2 GB per run.
- Keep detail for the last 2–3 runs (`purge --keep 3`). Summaries are tiny, so keep them forever.
- Above about 50 M rows, consider `PARTITION BY RANGE (run_id)` on `file_inventory` and
  `wastage_findings`, so that purging becomes `ALTER TABLE ... DROP PARTITION` (instant).
  MySQL partitioned tables can't have foreign keys, so you would drop the FK on `run_id` first.
