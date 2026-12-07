#!/usr/bin/env python3
"""
scan.py - Storage audit scanner (single file)
=============================================

Scans a folder tree and stores in MySQL, for every file:
  owner, group, category, size, last access / modified, stale flag (2+ years unused).
Also finds storage wastage: large stale files, old logs/temp, DUPLICATE files,
empty files and empty folders.

USAGE (inside the container, WORKDIR /app):
  python scan.py --path /data/projects/teamA              # scan + duplicates, save to DB
  python scan.py --path /data/projects/teamA --no-dedupe  # skip duplicate check (faster)
  python scan.py --path /data/projects/teamA --dry-run    # no DB, print summary
  python scan.py --healthcheck                            # DB + mount check
  python scan.py --purge --keep 3 [--dry-run]             # retention of file detail

FILE LAYOUT (top to bottom):
  1. SETTINGS        values from environment / .env
  2. CATEGORIES      extension -> category (DB table, built-in default for dry-run)
  3. OWNERS          uid/gid -> user/group name (host passwd/group files)
  4. HELPERS         path translation, text cleaning, hashing
  5. DATABASE        all SQL in one place
  6. SCANNER         walk -> per-file record -> rules -> duplicates -> summaries
  7. COMMANDS        scan / healthcheck / purge
  8. MAIN            command-line parsing
"""
import argparse
import datetime as dt
import grp
import hashlib
import json
import logging
import os
import pwd
import re
import socket
import sys
import time
from collections import defaultdict

import pymysql

log = logging.getLogger("scanner")


# =============================================================================
# 1. SETTINGS  (from environment variables; Docker loads them from .env)
# =============================================================================
def _env_int(name, default):
    return int(os.getenv(name, default))


DB = dict(
    host=os.getenv("DB_HOST", "mysql"),
    port=_env_int("DB_PORT", 3306),
    user=os.getenv("DB_USER", "audit_rw"),
    password=os.getenv("DB_PASSWORD", ""),
    database=os.getenv("DB_NAME", "storage_audit"),
)
# Host folder that may be scanned, and where it is mounted inside the container.
# Running directly on the host (no Docker)? Leave SCAN_CONTAINER_ROOT unset.
SCAN_HOST_ROOT = os.getenv("SCAN_HOST_ROOT", "/data").rstrip("/") or "/"
SCAN_CONTAINER_ROOT = (os.getenv("SCAN_CONTAINER_ROOT") or SCAN_HOST_ROOT).rstrip("/") or "/"
HOST_PASSWD_FILE = os.getenv("HOST_PASSWD_FILE", "/etc/passwd")
HOST_GROUP_FILE = os.getenv("HOST_GROUP_FILE", "/etc/group")

STALE_DAYS = _env_int("STALE_DAYS", 730)          # 2 years
LARGE_FILE_MB = _env_int("LARGE_FILE_MB", 100)    # STALE_LARGE threshold
JUNK_DAYS = _env_int("JUNK_DAYS", 90)             # old logs / temp
SUMMARY_DEPTH = _env_int("SUMMARY_DEPTH", 4)      # folder levels in directory_summary
DEDUPE_MIN_KB = _env_int("DEDUPE_MIN_KB", 1024)   # files smaller than this are not dedup-checked
BATCH_SIZE = _env_int("BATCH_SIZE", 5000)

DAY = 86400
PARTIAL_HASH_BYTES = 64 * 1024


# =============================================================================
# 2. CATEGORIES  (source of truth = DB tables; DEFAULT_MAP used for --dry-run)
# =============================================================================
DEFAULT_MAP = {
    "Documents": "doc docx txt pdf md rtf odt",
    "Spreadsheets": "xls xlsx xlsm ods",
    "Presentations": "ppt pptx odp",
    "Images": "jpg jpeg png gif bmp tif tiff svg webp",
    "Video": "mp4 mkv avi mov wmv webm",
    "Audio": "mp3 wav flac aac ogg",
    "Archives": "zip tar gz tgz tar.gz bz2 tar.bz2 xz tar.xz 7z rar zst",
    "Code": "py java c cpp h js ts go sh pl rb html css yaml yml xml ipynb groovy",
    "Data": "csv tsv json parquet avro h5 hdf5 nc npy pkl dat",
    "Databases": "db sqlite sql dmp mdb ibd",
    "Logs": "log out err trc",
    "Temp": "tmp temp bak old swp swo cache part crdownload",
    "Binaries": "exe bin so o a jar dll rpm deb",
    "Disk Images": "iso img qcow2 vmdk vdi ova vhd vhdx",
}
EXTRA_CATEGORIES = ["No Extension", "Other"]
_CORE_DUMP = re.compile(r"^core(\.\d+)?$")
_ROTATED_LOG = re.compile(r"\.log(\.\d+)?(\.(gz|bz2|xz|zst))?$")


def split_extension(name):
    """'a.tar.gz' -> ('gz', 'tar.gz');  'README' -> (None, None);  '.bashrc' -> (None, None)"""
    base = name.lstrip(".")
    if "." not in base:
        return None, None
    parts = base.lower().split(".")
    ext = parts[-1][:32] or None
    compound = ".".join(parts[-2:])[:32] if len(parts) >= 3 else None
    return ext, compound


class Categorizer:
    def __init__(self, ext_to_cat, cat_ids):
        self.ext_to_cat = ext_to_cat      # 'pdf' -> 'Documents'
        self.cat_ids = cat_ids            # 'Documents' -> 1  (name -> name in dry-run)

    @classmethod
    def from_db(cls, conn):
        with conn.cursor() as cur:
            cur.execute("SELECT category_id, category_name FROM file_categories")
            cat_ids = {name: cid for cid, name in cur.fetchall()}
            cur.execute("""SELECT m.extension, c.category_name FROM extension_category_map m
                           JOIN file_categories c ON c.category_id = m.category_id""")
            ext_to_cat = dict(cur.fetchall())
        missing = [c for c in EXTRA_CATEGORIES if c not in cat_ids]
        if missing:
            raise RuntimeError(f"categories {missing} missing - load 02_seed_categories.sql")
        return cls(ext_to_cat, cat_ids)

    @classmethod
    def default(cls):
        ext_to_cat = {e: cat for cat, exts in DEFAULT_MAP.items() for e in exts.split()}
        return cls(ext_to_cat, {n: n for n in list(DEFAULT_MAP) + EXTRA_CATEGORIES})

    def classify(self, name):
        """file name -> (extension, category_name, category_id)"""
        ext, compound = split_extension(name)
        if _CORE_DUMP.match(name) or name.endswith("~"):
            cat = "Temp"
        elif _ROTATED_LOG.search(name.lower()):
            cat = "Logs"
        elif compound and compound in self.ext_to_cat:
            cat = self.ext_to_cat[compound]
        elif ext is None:
            cat = "No Extension"
        else:
            cat = self.ext_to_cat.get(ext, "Other")
        if cat not in self.cat_ids:
            cat = "Other"
        return ext, cat, self.cat_ids[cat]


# =============================================================================
# 3. OWNERS  (uid -> name using the HOST's passwd/group, mounted into the container)
# =============================================================================
def _load_id_file(path):
    table = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.strip().split(":")
                if len(parts) >= 3 and parts[2].isdigit():
                    table[int(parts[2])] = parts[0][:64]
    except OSError:
        pass
    return table


class OwnerResolver:
    def __init__(self):
        self.users = _load_id_file(HOST_PASSWD_FILE)
        self.groups = _load_id_file(HOST_GROUP_FILE)

    def user(self, uid):
        if uid not in self.users:
            try:
                self.users[uid] = pwd.getpwuid(uid).pw_name[:64]   # LDAP when run on the host
            except KeyError:
                self.users[uid] = f"uid:{uid}"
        return self.users[uid]

    def group(self, gid):
        if gid not in self.groups:
            try:
                self.groups[gid] = grp.getgrgid(gid).gr_name[:64]
            except KeyError:
                self.groups[gid] = f"gid:{gid}"
        return self.groups[gid]


# =============================================================================
# 4. HELPERS
# =============================================================================
def clean(text):
    """Linux file names may contain invalid UTF-8 bytes; make them safe for MySQL utf8mb4."""
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def to_dt(ts):
    try:
        return dt.datetime.fromtimestamp(ts).replace(microsecond=0)
    except (OverflowError, OSError, ValueError):
        return None


def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1024 or unit == "PB":
            return f"{n:,.1f} {unit}"
        n /= 1024


def _under(path, root):
    return root == "/" or path == root or path.startswith(root + "/")


def to_host(container_path):
    """/scan_root/projects/a  ->  /data/projects/a   (what users see and what we store)"""
    if SCAN_HOST_ROOT == SCAN_CONTAINER_ROOT:
        return container_path
    return (SCAN_HOST_ROOT.rstrip("/") + container_path[len(SCAN_CONTAINER_ROOT):]) or "/"


def resolve_scan_path(user_path):
    """Validate --path and return (container_path, host_path). Raises ValueError."""
    p = os.path.normpath(user_path)
    if _under(p, SCAN_HOST_ROOT):
        rest = p[len(SCAN_HOST_ROOT):] if SCAN_HOST_ROOT != "/" else p
        container = SCAN_CONTAINER_ROOT.rstrip("/") + rest if rest else SCAN_CONTAINER_ROOT
    elif _under(p, SCAN_CONTAINER_ROOT):
        container = p
    else:
        raise ValueError(f"{user_path} is not under the allowed root {SCAN_HOST_ROOT}")
    real = os.path.realpath(container)
    if not _under(real, SCAN_CONTAINER_ROOT):
        raise ValueError(f"{user_path} resolves outside the allowed root (symlink?)")
    if not os.path.isdir(real):
        raise ValueError(f"{user_path} is not a directory or is not mounted ({real})")
    return real, to_host(real)


def open_noatime(path):
    """Open for reading without changing the file's access time (where permitted)."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOATIME", 0))
    except PermissionError:
        fd = os.open(path, os.O_RDONLY)          # O_NOATIME needs file ownership
    return os.fdopen(fd, "rb")


# =============================================================================
# 5. DATABASE  (every SQL statement used by the scanner)
# =============================================================================
def db_connect():
    return pymysql.connect(**DB, charset="utf8mb4", autocommit=False, connect_timeout=15,
                           read_timeout=3600, write_timeout=3600)


def db_create_run(conn, root_path, stale_days, started):
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO scan_runs (root_path, scan_host, triggered_by, jenkins_build,
                                              stale_days, status, started_at)
                       VALUES (%s,%s,%s,%s,%s,'RUNNING',%s)""",
                    (root_path, socket.gethostname(), os.getenv("TRIGGERED_BY", "manual"),
                     os.getenv("JENKINS_BUILD"), stale_days, started))
        run_id = cur.lastrowid
    conn.commit()
    return run_id


SQL_FILE = """INSERT INTO file_inventory (run_id, path_hash, dir_path, file_name, extension,
    category_id, depth, owner_uid, owner_name, group_name, size_bytes, allocated_bytes,
    last_access, last_modified, last_status_change, days_since_used, is_stale)
    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""
SQL_FINDING = """INSERT INTO wastage_findings (run_id, finding_type, path_hash, full_path,
    owner_name, size_bytes, dup_group, detail) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"""
SQL_DUP_GROUP = """INSERT INTO duplicate_groups (run_id, dup_group, file_size, copies,
    wasted_bytes, original_path, original_owner) VALUES (%s,%s,%s,%s,%s,%s,%s)"""
SQL_DIR = """INSERT INTO directory_summary (run_id, path_hash, dir_path, depth, file_count,
    total_bytes, stale_files, stale_bytes, last_used) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)"""
SQL_OWNER = """INSERT INTO owner_summary (run_id, owner_name, file_count, total_bytes,
    stale_files, stale_bytes) VALUES (%s,%s,%s,%s,%s,%s)"""
SQL_CAT = """INSERT INTO category_summary (run_id, category_id, file_count, total_bytes,
    stale_files, stale_bytes) VALUES (%s,%s,%s,%s,%s,%s)"""


def db_insert_many(conn, sql, rows):
    if rows:
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
        conn.commit()


def db_finish_run(conn, run_id, status, t, duration, notes):
    with conn.cursor() as cur:
        cur.execute("""UPDATE scan_runs SET status=%s, finished_at=NOW(), duration_sec=%s,
                           total_dirs=%s, total_files=%s, total_bytes=%s, stale_files=%s,
                           stale_bytes=%s, duplicate_files=%s, duplicate_bytes=%s,
                           reclaimable_bytes=%s, error_count=%s, notes=%s
                       WHERE run_id=%s""",
                    (status, duration, t["dirs"], t["files"], t["bytes"], t["stale_files"],
                     t["stale_bytes"], t["dup_files"], t["dup_bytes"], t["reclaimable_bytes"],
                     t["errors"], notes, run_id))
    conn.commit()


# =============================================================================
# 6. SCANNER
#    walk()  -> for each directory: list entries
#            -> for each file: _record_file()  (row + aggregates + wastage rules)
#    _find_duplicates()  size groups -> 64KB hash -> full SHA-256
#    summary_rows()      directory / owner / category totals
# =============================================================================
class Scanner:
    def __init__(self, root, display_root, run_id, args, categorizer, owners, conn=None):
        self.root, self.display_root, self.run_id = root, display_root, run_id
        self.args, self.cat, self.owners, self.conn = args, categorizer, owners, conn

        self.now = time.time()
        self.stale_cutoff = self.now - args.stale_days * DAY
        self.junk_cutoff = self.now - JUNK_DAYS * DAY
        self.large_bytes = args.large_mb * 1024 * 1024
        self.dedupe_min = DEDUPE_MIN_KB * 1024

        self.totals = dict(dirs=0, files=0, bytes=0, stale_files=0, stale_bytes=0,
                           dup_files=0, dup_bytes=0, reclaimable_bytes=0, errors=0)
        self.owner_agg = defaultdict(lambda: [0, 0, 0, 0])      # files, bytes, stale_files, stale_bytes
        self.cat_agg = defaultdict(lambda: [0, 0, 0, 0])
        self.dir_agg = {}                                       # path -> [depth, files, bytes, s_files, s_bytes, last_used]
        self.size_groups = defaultdict(list)                    # size -> [file, ...]  (dedupe candidates)
        self.file_rows, self.finding_rows, self.dup_group_rows = [], [], []
        self.finding_counts = defaultdict(lambda: [0, 0])
        self.top_duplicates = []
        self.error_samples = []

    # ---------------------------------------------------------------- buffering
    def _flush(self, force=False):
        if self.conn is None:                                   # dry-run: nothing to write
            self.file_rows, self.finding_rows, self.dup_group_rows = [], [], []
            return
        for attr, sql in (("file_rows", SQL_FILE), ("finding_rows", SQL_FINDING),
                          ("dup_group_rows", SQL_DUP_GROUP)):
            rows = getattr(self, attr)
            if rows and (force or len(rows) >= BATCH_SIZE):
                db_insert_many(self.conn, sql, rows)
                setattr(self, attr, [])

    def _finding(self, ftype, full_path, owner, size, detail, dup_group=None):
        self.finding_rows.append((self.run_id, ftype, sha(full_path), full_path[:2560], owner,
                                  size, dup_group, (detail or "")[:512]))
        self.finding_counts[ftype][0] += 1
        self.finding_counts[ftype][1] += size

    def _error(self, path, exc):
        self.totals["errors"] += 1
        if len(self.error_samples) < 20:
            self.error_samples.append(f"{clean(to_host(path))}: {exc.__class__.__name__}")

    # ---------------------------------------------------------------- 6a. walk
    def walk(self):
        self.dir_agg[self.display_root] = [0, 0, 0, 0, 0, 0.0]
        stack = [(self.root, 0, [self.display_root])]           # (dir, depth, summary ancestors)
        last_log = time.time()
        while stack:
            cdir, depth, ancestors = stack.pop()
            self.totals["dirs"] += 1
            try:
                entries = list(os.scandir(cdir))
            except OSError as exc:
                self._error(cdir, exc)
                continue
            if not entries:
                self._finding("EMPTY_DIR", clean(to_host(cdir)), None, 0, "empty directory")
            for entry in entries:
                try:
                    if entry.is_symlink():
                        continue                                # never follow links
                    if entry.is_dir(follow_symlinks=False):
                        child_anc = ancestors
                        if depth + 1 <= self.args.summary_depth:
                            key = clean(to_host(entry.path))
                            self.dir_agg[key] = [depth + 1, 0, 0, 0, 0, 0.0]
                            child_anc = ancestors + [key]
                        stack.append((entry.path, depth + 1, child_anc))
                    elif entry.is_file(follow_symlinks=False):
                        self._record_file(entry, cdir, depth + 1, ancestors)
                except OSError as exc:
                    self._error(entry.path, exc)
            self._flush()
            if time.time() - last_log > 30:
                log.info("progress: %s dirs, %s files, %s", f"{self.totals['dirs']:,}",
                         f"{self.totals['files']:,}", human(self.totals["bytes"]))
                last_log = time.time()

        if self.args.dedupe:
            self._find_duplicates()
        self._flush(force=True)

    # ---------------------------------------------------------------- 6b. one file
    def _record_file(self, entry, cdir, depth, ancestors):
        st = entry.stat(follow_symlinks=False)
        size = st.st_size
        last_used = max(st.st_atime, st.st_mtime)               # noatime mounts: mtime still counts
        is_stale = last_used < self.stale_cutoff
        days = max(0, int((self.now - last_used) // DAY))

        name = clean(entry.name)
        dir_disp = clean(to_host(cdir))
        full = f"{dir_disp.rstrip('/')}/{name}"
        ext, cat_name, cat_id = self.cat.classify(name)
        owner, group = self.owners.user(st.st_uid), self.owners.group(st.st_gid)

        self.file_rows.append((
            self.run_id, sha(full), dir_disp[:2048], name[:512], ext, cat_id, depth,
            st.st_uid, owner, group, size, getattr(st, "st_blocks", 0) * 512,
            to_dt(st.st_atime), to_dt(st.st_mtime), to_dt(st.st_ctime), days, int(is_stale)))

        # aggregates for summary tables
        t = self.totals
        s_files, s_bytes = (1, size) if is_stale else (0, 0)
        t["files"] += 1
        t["bytes"] += size
        t["stale_files"] += s_files
        t["stale_bytes"] += s_bytes
        for agg in (self.owner_agg[owner], self.cat_agg[cat_id]):
            agg[0] += 1; agg[1] += size; agg[2] += s_files; agg[3] += s_bytes
        for key in ancestors:                                   # recursive folder totals
            d = self.dir_agg[key]
            d[1] += 1; d[2] += size; d[3] += s_files; d[4] += s_bytes
            d[5] = max(d[5], last_used)

        # wastage rules
        is_junk = cat_name in ("Temp", "Logs") and last_used < self.junk_cutoff
        if is_stale and size >= self.large_bytes:
            self._finding("STALE_LARGE", full, owner, size, f"{days} days unused, {human(size)}")
        if is_junk:
            self._finding("TEMP_JUNK", full, owner, size, f"{cat_name}, {days} days unused")
        if size == 0:
            self._finding("EMPTY_FILE", full, owner, 0, "zero-byte file")
        flagged = is_stale or is_junk
        if flagged:
            t["reclaimable_bytes"] += size

        if self.args.dedupe and size >= max(self.dedupe_min, 1):
            self.size_groups[size].append(
                dict(path=entry.path, full=full, owner=owner, mtime=st.st_mtime, flagged=flagged))

    # ---------------------------------------------------------------- 6c. duplicates
    def _hash(self, path, whole):
        h = hashlib.sha256()
        with open_noatime(path) as fh:
            if whole:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            else:
                h.update(fh.read(PARTIAL_HASH_BYTES))
        return h.hexdigest()

    def _group_by_hash(self, files, whole):
        groups = defaultdict(list)
        for f in files:
            try:
                groups[self._hash(f["path"], whole)].append(f)
            except OSError as exc:
                self._error(f["path"], exc)
        return groups

    def _find_duplicates(self):
        """Stage 1: same size (free, already known)
           Stage 2: same SHA-256 of the first 64 KB (cheap)
           Stage 3: same SHA-256 of the whole file (exact)
           In each identical group the OLDEST file (mtime) is the original; the rest are copies."""
        candidates = {s: g for s, g in self.size_groups.items() if len(g) > 1}
        log.info("duplicates: %s size groups to check (%s files)", f"{len(candidates):,}",
                 f"{sum(len(g) for g in candidates.values()):,}")
        for size, files in candidates.items():
            for pdigest, partial in self._group_by_hash(files, whole=False).items():
                if len(partial) < 2:
                    continue
                exact = ({pdigest: partial} if size <= PARTIAL_HASH_BYTES
                         else self._group_by_hash(partial, whole=True))
                for digest, group in exact.items():
                    if len(group) < 2:
                        continue
                    group.sort(key=lambda f: (f["mtime"], f["full"]))
                    original, copies = group[0], group[1:]
                    wasted = size * len(copies)
                    self.dup_group_rows.append((self.run_id, digest, size, len(group), wasted,
                                                original["full"][:2560], original["owner"]))
                    self.top_duplicates.append((wasted, len(group), original["full"]))
                    for f in copies:
                        self._finding("DUPLICATE", f["full"], f["owner"], size,
                                      f"copy of {original['full']}", dup_group=digest)
                        self.totals["dup_files"] += 1
                        self.totals["dup_bytes"] += size
                        if not f["flagged"]:                    # don't count bytes twice
                            self.totals["reclaimable_bytes"] += size
            self._flush()
        self.size_groups.clear()

    # ---------------------------------------------------------------- 6d. summaries
    def summary_rows(self):
        dirs = [(self.run_id, sha(p), p[:2048], d[0], d[1], d[2], d[3], d[4],
                 to_dt(d[5]) if d[5] else None) for p, d in self.dir_agg.items()]
        owners = [(self.run_id, o, *v) for o, v in self.owner_agg.items()]
        cats = [(self.run_id, c, *v) for c, v in self.cat_agg.items()]
        return dirs, owners, cats


# =============================================================================
# 7. COMMANDS
# =============================================================================
def cmd_scan(args):
    try:
        root, display_root = resolve_scan_path(args.path)
    except ValueError as exc:
        log.error(str(exc))
        return 2

    started = dt.datetime.now().replace(microsecond=0)
    t0 = time.time()
    conn, run_id = None, 0
    if args.dry_run:
        categorizer = Categorizer.default()
    else:
        conn = db_connect()
        categorizer = Categorizer.from_db(conn)
        run_id = db_create_run(conn, display_root, args.stale_days, started)
    log.info("run %s: scanning %s (stale > %s days, duplicates %s)", run_id, display_root,
             args.stale_days, "on" if args.dedupe else "off")

    sc = Scanner(root, display_root, run_id, args, categorizer, OwnerResolver(), conn)
    status, notes, rc = "SUCCESS", None, 0
    try:
        sc.walk()
        if sc.totals["errors"]:
            status = "PARTIAL"
            notes = "Unreadable paths (sample): " + "; ".join(sc.error_samples)
        if conn:
            dirs, owners, cats = sc.summary_rows()
            db_insert_many(conn, SQL_DIR, dirs)
            db_insert_many(conn, SQL_OWNER, owners)
            db_insert_many(conn, SQL_CAT, cats)
    except Exception as exc:                                    # record failure for Jenkins
        status, notes, rc = "FAILED", f"{exc.__class__.__name__}: {exc}", 1
        log.exception("scan failed")
    finally:
        duration = int(time.time() - t0)
        if conn:
            try:
                conn.rollback()
                db_finish_run(conn, run_id, status, sc.totals, duration, notes)
            finally:
                conn.close()

    t = sc.totals
    report = {
        "run_id": run_id, "status": status, "root_path": display_root,
        "started_at": started.isoformat(), "duration_sec": duration, "stale_days": args.stale_days,
        **t,
        "stale_pct": round(100 * t["stale_bytes"] / t["bytes"], 2) if t["bytes"] else 0,
        "findings": {k: {"count": v[0], "bytes": v[1]} for k, v in sc.finding_counts.items()},
        "top_duplicate_groups": [{"wasted_bytes": w, "copies": n, "original": o}
                                 for w, n, o in sorted(sc.top_duplicates, reverse=True)[:10]],
        "top_owners_by_stale": sorted(
            ({"owner": o, "stale_bytes": v[3], "total_bytes": v[1]} for o, v in sc.owner_agg.items()),
            key=lambda r: r["stale_bytes"], reverse=True)[:10],
        "error_samples": sc.error_samples,
    }
    log.info("done: %s | %s files | %s total | %s stale (%s%%) | %s duplicates (%s) | "
             "%s reclaimable | %s errors", status, f"{t['files']:,}", human(t["bytes"]),
             human(t["stale_bytes"]), report["stale_pct"], f"{t['dup_files']:,}",
             human(t["dup_bytes"]), human(t["reclaimable_bytes"]), t["errors"])
    text = json.dumps(report, indent=2, default=str)
    if args.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, "w") as fh:
            fh.write(text)
    else:
        print(text)
    return rc


def cmd_healthcheck(_args):
    ok = True
    try:
        conn = db_connect()
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM file_categories")
            n = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM information_schema.tables "
                        "WHERE table_schema=DATABASE() AND table_name='duplicate_groups'")
            has_dup = cur.fetchone()[0] == 1
        conn.close()
        print(f"[OK] DB {DB['host']}:{DB['port']}/{DB['database']} - {n} categories")
        if n == 0:
            print("[FAIL] file_categories is empty - load 02_seed_categories.sql"); ok = False
        if not has_dup:
            print("[FAIL] table duplicate_groups missing - apply mysql/upgrade/v2_duplicates.sql"); ok = False
    except Exception as exc:
        print(f"[FAIL] DB connection: {exc}"); ok = False
    if os.path.isdir(SCAN_CONTAINER_ROOT) and os.access(SCAN_CONTAINER_ROOT, os.R_OK | os.X_OK):
        print(f"[OK] scan root {SCAN_HOST_ROOT} mounted at {SCAN_CONTAINER_ROOT}")
    else:
        print(f"[FAIL] scan root {SCAN_CONTAINER_ROOT} not mounted/readable"); ok = False
    return 0 if ok else 1


def cmd_purge(args):
    """Keep file-level detail (file_inventory, wastage_findings) only for the newest N runs
    per path. Summaries and duplicate_groups are kept so trends keep working."""
    conn = db_connect()
    with conn.cursor() as cur:
        cur.execute("""SELECT run_id FROM (
                         SELECT run_id, ROW_NUMBER() OVER (PARTITION BY root_path ORDER BY run_id DESC) rn
                         FROM scan_runs WHERE status <> 'RUNNING'
                           AND COALESCE(notes,'') NOT LIKE '%%detail purged%%') x
                       WHERE rn > %s""", (args.keep,))
        old = [r[0] for r in cur.fetchall()]
    print(f"runs whose file detail will be purged: {old or 'none'}")
    if args.dry_run or not old:
        return 0
    for run_id in old:
        for table in ("file_inventory", "wastage_findings"):
            total = 0
            while True:
                with conn.cursor() as cur:
                    n = cur.execute(f"DELETE FROM {table} WHERE run_id=%s LIMIT 50000", (run_id,))
                conn.commit()
                total += n
                if n < 50000:
                    break
            print(f"run {run_id}: deleted {total:,} rows from {table}")
        with conn.cursor() as cur:
            cur.execute("UPDATE scan_runs SET notes=CONCAT(COALESCE(notes,''),' [detail purged]') "
                        "WHERE run_id=%s", (run_id,))
        conn.commit()
    conn.close()
    return 0


# =============================================================================
# 8. MAIN
# =============================================================================
def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Storage audit scanner (owners, categories, stale, duplicates)")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--path", help="HOST folder to scan (must be under SCAN_HOST_ROOT)")
    mode.add_argument("--healthcheck", action="store_true", help="check DB + mounted folder")
    mode.add_argument("--purge", action="store_true", help="delete old file-level detail")
    p.add_argument("--stale-days", type=int, default=STALE_DAYS)
    p.add_argument("--large-mb", type=int, default=LARGE_FILE_MB)
    p.add_argument("--summary-depth", type=int, default=SUMMARY_DEPTH)
    p.add_argument("--no-dedupe", dest="dedupe", action="store_false",
                   help="skip duplicate detection (duplicates are ON by default)")
    p.add_argument("--dry-run", action="store_true", help="scan/purge without writing to the DB")
    p.add_argument("--json-out", help="write the JSON run report to this file")
    p.add_argument("--keep", type=int, default=3, help="--purge: runs per path to keep detail for")
    p.add_argument("--verbose", "-v", action="store_true")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if args.healthcheck:
        return cmd_healthcheck(args)
    if args.purge:
        return cmd_purge(args)
    return cmd_scan(args)


if __name__ == "__main__":
    sys.exit(main())
