-- =====================================================================
-- Storage Audit - schema (MySQL 8.0)
-- No "USE db" here on purpose: run it against whatever database you
-- own, e.g.  mysql -h <host> -P 3306 -u projectareawrite -p <db> < 01_schema.sql
-- In Docker, the init process runs it inside $MYSQL_DATABASE automatically.
-- =====================================================================

-- ---------- Reference tables -----------------------------------------
CREATE TABLE IF NOT EXISTS file_categories (
  category_id    SMALLINT UNSIGNED NOT NULL AUTO_INCREMENT,
  category_name  VARCHAR(50)  NOT NULL,
  description    VARCHAR(255) NULL,
  PRIMARY KEY (category_id),
  UNIQUE KEY uq_category_name (category_name)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS extension_category_map (
  extension    VARCHAR(32)       NOT NULL,          -- lower-case, no dot: 'pdf', 'tar.gz'
  category_id  SMALLINT UNSIGNED NOT NULL,
  PRIMARY KEY (extension),
  CONSTRAINT fk_ext_cat FOREIGN KEY (category_id) REFERENCES file_categories(category_id)
) ENGINE=InnoDB;

-- ---------- One row per scan execution -------------------------------
CREATE TABLE IF NOT EXISTS scan_runs (
  run_id           INT UNSIGNED NOT NULL AUTO_INCREMENT,
  root_path        VARCHAR(1024) NOT NULL,              -- host path that was scanned
  scan_host        VARCHAR(255)  NULL,
  triggered_by     VARCHAR(100)  NULL,                  -- jenkins user / 'cron' / 'manual'
  jenkins_build    VARCHAR(150)  NULL,                  -- BUILD_TAG
  stale_days       INT UNSIGNED  NOT NULL DEFAULT 730,
  status           ENUM('RUNNING','SUCCESS','PARTIAL','FAILED') NOT NULL DEFAULT 'RUNNING',
  started_at       DATETIME NOT NULL,
  finished_at      DATETIME NULL,
  duration_sec     INT UNSIGNED NULL,
  total_dirs       BIGINT UNSIGNED NOT NULL DEFAULT 0,
  total_files      BIGINT UNSIGNED NOT NULL DEFAULT 0,
  total_bytes      BIGINT UNSIGNED NOT NULL DEFAULT 0,
  stale_files      BIGINT UNSIGNED NOT NULL DEFAULT 0,
  stale_bytes      BIGINT UNSIGNED NOT NULL DEFAULT 0,
  duplicate_files  BIGINT UNSIGNED NOT NULL DEFAULT 0,    -- extra copies found (originals not counted)
  duplicate_bytes  BIGINT UNSIGNED NOT NULL DEFAULT 0,    -- space used by those extra copies
  reclaimable_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0,  -- stale U junk U extra duplicate copies (no double counting)
  error_count      INT UNSIGNED NOT NULL DEFAULT 0,     -- permission denied etc.
  notes            TEXT NULL,
  PRIMARY KEY (run_id),
  KEY idx_runs_root_time (root_path(255), started_at),
  KEY idx_runs_status (status)
) ENGINE=InnoDB;

-- ---------- One row per file per run (the detail table) --------------
CREATE TABLE IF NOT EXISTS file_inventory (
  file_id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  run_id             INT UNSIGNED NOT NULL,
  path_hash          CHAR(64) NOT NULL,                 -- sha256(full path): full paths are too long to index
  dir_path           VARCHAR(2048) NOT NULL,
  file_name          VARCHAR(512)  NOT NULL,
  extension          VARCHAR(32)   NULL,
  category_id        SMALLINT UNSIGNED NULL,
  depth              SMALLINT UNSIGNED NOT NULL,        -- 1 = directly inside scan path
  owner_uid          INT UNSIGNED NULL,
  owner_name         VARCHAR(64)  NULL,
  group_name         VARCHAR(64)  NULL,
  size_bytes         BIGINT UNSIGNED NOT NULL,          -- logical size
  allocated_bytes    BIGINT UNSIGNED NOT NULL,          -- real disk usage (st_blocks*512)
  last_access        DATETIME NULL,                     -- atime
  last_modified      DATETIME NULL,                     -- mtime
  last_status_change DATETIME NULL,                     -- ctime
  days_since_used    INT UNSIGNED NOT NULL,             -- days since max(atime, mtime)
  is_stale           TINYINT(1) NOT NULL DEFAULT 0,     -- not accessed AND not modified for stale_days
  PRIMARY KEY (file_id),
  UNIQUE KEY uq_run_path (run_id, path_hash),
  KEY idx_fi_run_stale_size (run_id, is_stale, size_bytes),
  KEY idx_fi_run_owner (run_id, owner_name),
  KEY idx_fi_run_cat (run_id, category_id),
  CONSTRAINT fk_fi_run FOREIGN KEY (run_id) REFERENCES scan_runs(run_id) ON DELETE CASCADE,
  CONSTRAINT fk_fi_cat FOREIGN KEY (category_id) REFERENCES file_categories(category_id)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC;

-- ---------- Pre-aggregated summaries (fast dashboard, kept forever) ---
CREATE TABLE IF NOT EXISTS directory_summary (
  run_id         INT UNSIGNED NOT NULL,
  path_hash      CHAR(64) NOT NULL,
  dir_path       VARCHAR(2048) NOT NULL,
  depth          SMALLINT UNSIGNED NOT NULL,            -- 0 = scan path itself
  file_count     BIGINT UNSIGNED NOT NULL,              -- RECURSIVE totals (dir + all sub-dirs)
  total_bytes    BIGINT UNSIGNED NOT NULL,
  stale_files    BIGINT UNSIGNED NOT NULL,
  stale_bytes    BIGINT UNSIGNED NOT NULL,
  last_used      DATETIME NULL,                         -- newest max(atime,mtime) inside
  PRIMARY KEY (run_id, path_hash),
  KEY idx_ds_run_depth (run_id, depth, stale_bytes),
  CONSTRAINT fk_ds_run FOREIGN KEY (run_id) REFERENCES scan_runs(run_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS owner_summary (
  run_id       INT UNSIGNED NOT NULL,
  owner_name   VARCHAR(64) NOT NULL,
  file_count   BIGINT UNSIGNED NOT NULL,
  total_bytes  BIGINT UNSIGNED NOT NULL,
  stale_files  BIGINT UNSIGNED NOT NULL,
  stale_bytes  BIGINT UNSIGNED NOT NULL,
  PRIMARY KEY (run_id, owner_name),
  CONSTRAINT fk_os_run FOREIGN KEY (run_id) REFERENCES scan_runs(run_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS category_summary (
  run_id       INT UNSIGNED NOT NULL,
  category_id  SMALLINT UNSIGNED NOT NULL,
  file_count   BIGINT UNSIGNED NOT NULL,
  total_bytes  BIGINT UNSIGNED NOT NULL,
  stale_files  BIGINT UNSIGNED NOT NULL,
  stale_bytes  BIGINT UNSIGNED NOT NULL,
  PRIMARY KEY (run_id, category_id),
  CONSTRAINT fk_cs_run FOREIGN KEY (run_id) REFERENCES scan_runs(run_id) ON DELETE CASCADE,
  CONSTRAINT fk_cs_cat FOREIGN KEY (category_id) REFERENCES file_categories(category_id)
) ENGINE=InnoDB;

-- ---------- Wastage findings (action list) ---------------------------
CREATE TABLE IF NOT EXISTS wastage_findings (
  finding_id    BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  run_id        INT UNSIGNED NOT NULL,
  finding_type  ENUM('STALE_LARGE','TEMP_JUNK','DUPLICATE','EMPTY_FILE','EMPTY_DIR') NOT NULL,
  path_hash     CHAR(64) NOT NULL,                      -- joins to file_inventory(run_id, path_hash)
  full_path     VARCHAR(2560) NOT NULL,
  owner_name    VARCHAR(64) NULL,
  size_bytes    BIGINT UNSIGNED NOT NULL DEFAULT 0,     -- bytes that could be freed by acting on it
  dup_group     CHAR(64) NULL,                          -- sha256 of content, groups duplicate copies
  detail        VARCHAR(512) NULL,
  PRIMARY KEY (finding_id),
  KEY idx_wf_run_type (run_id, finding_type, size_bytes),
  KEY idx_wf_run_owner (run_id, owner_name),
  KEY idx_wf_dup (run_id, dup_group),
  CONSTRAINT fk_wf_run FOREIGN KEY (run_id) REFERENCES scan_runs(run_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- ---------- Duplicate groups (one row per set of identical files) ------
CREATE TABLE IF NOT EXISTS duplicate_groups (
  run_id          INT UNSIGNED NOT NULL,
  dup_group       CHAR(64) NOT NULL,                    -- sha256 of file content
  file_size       BIGINT UNSIGNED NOT NULL,             -- size of ONE copy
  copies          INT UNSIGNED NOT NULL,                -- total files incl. the original
  wasted_bytes    BIGINT UNSIGNED NOT NULL,             -- file_size * (copies - 1)
  original_path   VARCHAR(2560) NOT NULL,               -- oldest copy (kept)
  original_owner  VARCHAR(64) NULL,
  PRIMARY KEY (run_id, dup_group),
  KEY idx_dg_run_wasted (run_id, wasted_bytes),
  CONSTRAINT fk_dg_run FOREIGN KEY (run_id) REFERENCES scan_runs(run_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- ---------- Handy views -----------------------------------------------
CREATE OR REPLACE VIEW v_latest_runs AS
SELECT r.*
FROM scan_runs r
JOIN (SELECT root_path, MAX(run_id) AS run_id
      FROM scan_runs WHERE status IN ('SUCCESS','PARTIAL')
      GROUP BY root_path) x ON x.run_id = r.run_id;

CREATE OR REPLACE VIEW v_stale_files AS
SELECT f.run_id, CONCAT(f.dir_path, '/', f.file_name) AS full_path,
       f.owner_name, c.category_name, f.size_bytes, f.last_access, f.last_modified,
       f.days_since_used
FROM file_inventory f
LEFT JOIN file_categories c ON c.category_id = f.category_id
WHERE f.is_stale = 1;
