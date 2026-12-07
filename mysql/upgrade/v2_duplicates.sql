-- Upgrade an EXISTING v1 database to v2 (duplicate detection tables). Run ONCE.
-- New installs don't need this: mysql/init/01_schema.sql already contains it.
--   sudo docker exec -i fs-mysql mysql -uroot -p storage_audit < mysql/upgrade/v2_duplicates.sql
ALTER TABLE scan_runs
  ADD COLUMN duplicate_files BIGINT UNSIGNED NOT NULL DEFAULT 0 AFTER stale_bytes,
  ADD COLUMN duplicate_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0 AFTER duplicate_files;

CREATE TABLE IF NOT EXISTS duplicate_groups (
  run_id          INT UNSIGNED NOT NULL,
  dup_group       CHAR(64) NOT NULL,
  file_size       BIGINT UNSIGNED NOT NULL,
  copies          INT UNSIGNED NOT NULL,
  wasted_bytes    BIGINT UNSIGNED NOT NULL,
  original_path   VARCHAR(2560) NOT NULL,
  original_owner  VARCHAR(64) NULL,
  PRIMARY KEY (run_id, dup_group),
  KEY idx_dg_run_wasted (run_id, wasted_bytes),
  CONSTRAINT fk_dg_run FOREIGN KEY (run_id) REFERENCES scan_runs(run_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- views using r.* must be recreated to pick up the new columns
CREATE OR REPLACE VIEW v_latest_runs AS
SELECT r.* FROM scan_runs r
JOIN (SELECT root_path, MAX(run_id) AS run_id FROM scan_runs
      WHERE status IN ('SUCCESS','PARTIAL') GROUP BY root_path) x ON x.run_id = r.run_id;
