# Design Notes & Decisions

## 1. How reliable is "not accessed in 2 years"?

The scanner uses **atime** (last access) and **mtime** (last modification), and marks a file
stale only when **both** are older than the threshold. Know how your filesystem handles atime:

| Mount option | atime behaviour | Effect on this tool |
|---|---|---|
| `relatime` (Linux default) | updated on read only if atime < mtime **or** atime is older than 24 h | Good enough to answer "used in the last 2 years". |
| `noatime` | never updated | atime is useless. The tool falls back to mtime, so "stale" really means "not **modified** in 2 years". |
| `strictatime` | every read updates it | Most precise, rarely used. |

Check with `findmnt -no OPTIONS --target /data`.

**Things that silently reset atime:** backup agents, antivirus, `grep -r`, indexers
(`updatedb`/locate, desktop search), rsync-based replication. If almost nothing shows as
stale on a share you know is old, one of these is probably reading every file.

**This scanner doesn't disturb atime:** the data is mounted `:ro` (read-only mounts never
update atime), it uses `stat()` without reading content, and duplicate detection opens files with
`O_NOATIME` where permitted.

## 2. Streamlit vs plain HTML: why Streamlit

| | Streamlit | HTML + JS |
|---|---|---|
| Language | Python only (same as scanner) | HTML/CSS/JS **plus** a backend API (Flask/FastAPI). A browser can't query MySQL directly. |
| Time to first dashboard | hours | days |
| Filters, tables, CSV download | built in | build yourself |
| DB credentials | stay on the server | API layer needed to keep them off the browser |
| Look & feel control | moderate | full |
| Many concurrent users (100+) | OK for internal teams | better |
| Auth | none built in (put behind nginx/SSO) | you build it |

**Recommendation:** use Streamlit for this internal ops tool. Switch to HTML + an API (or
Grafana, which also reads MySQL natively) only if you need public/large-audience
dashboards, pixel-perfect branding or embedding in another portal.
**Grafana** is a good third option if your team already runs it: point a MySQL data source at
this schema and the "Useful queries" in DB_SCHEMA.md become panels.

## 3. Why the scanner runs via `sudo docker exec` (and not a new container per job)

Three containers were the requirement. The Python container stays up running the dashboard,
and Jenkins starts scans inside it with `sudo docker exec`. This keeps the volume mounts (data,
passwd) defined in one place, compose.

Trade-off: mounting `/var/run/docker.sock` gives Jenkins root-equivalent control of the host's
Docker. That's acceptable on a dedicated internal box. On a shared server, prefer one of:
- a Jenkins **agent** on the host with the scanner installed (`run_scan_on_host.sh`), or
- Jenkins calling the scanner over SSH.

## 4. Separate dashboard container (optional, 4th service)

To give the dashboard a read-only DB user and restart it independently of scans:
```yaml
  dashboard:
    build: ./scanner
    container_name: fs-dashboard
    env_file: .env
    environment: { DB_USER: audit_ro, DB_PASSWORD: "${DB_RO_PASSWORD}" }
    ports: ["8501:8501"]
    networks: [audit_net]
```
Then change the `scanner` service's command to `sleep infinity` and remove its port.

## 5. Scale & performance

- Uses `os.scandir` (one syscall per directory, cached `d_type`) and never follows symlinks,
  so there are no loops and nothing is counted twice.
- Inserts happen in batches of `BATCH_SIZE` (5000) with `executemany`.
- Memory use is bounded: summaries are kept per owner/category/folder (to `SUMMARY_DEPTH`),
  not per file. The exception is duplicate detection, which holds candidate files ≥ `DEDUPE_MIN_KB`
  in memory until the end.
- Rough speed on local disk: 20–50k files/s for `stat`. On NFS: 2–10k files/s, depending on
  latency. A 10 M-file NFS share can take about 30–90 min. The Jenkins timeout is 8 h.
- Duplicate detection (on by default, `--no-dedupe` to skip) reads file content (only same-size candidates, first 64 KB before full hash), so
  run it monthly rather than weekly on big shares.
- Very large estates: run one Jenkins job per top-level folder (parallel stages), each with its
  own `scan_runs` row.

## 6. Security checklist

- [ ] `.env` is `chmod 600` and not in Git
- [ ] Data mounted read-only (`:ro`). Done in compose.
- [ ] Jenkins `SCAN_PATH` is validated by regex, and the scanner refuses paths outside
      `SCAN_HOST_ROOT` (also after resolving symlinks)
- [ ] Dashboard behind internal network / reverse proxy auth
- [ ] Read-only DB user for the dashboard
- [ ] Passwords never on the command line (`mysql -p` prompts; scripts use `MYSQL_PWD`)
- [ ] Remember the reports show file names and owners, which may be sensitive. Share them accordingly.

## 7. Ideas for next iterations

- Email each owner their own stale-file list (Jenkins `emailext` + the per-owner query).
- File-age histogram buckets (0–6 m, 6–12 m, 1–2 y, 2–5 y, 5 y+) in `category_summary`.
- Quota comparison: join `owner_summary` with a `user_quota` table.
- Feed `scan_runs` trend into your capacity forecasting models.
