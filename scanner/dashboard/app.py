"""Storage Audit dashboard (Streamlit).  Open http://<server>:8501"""
import os
from urllib.parse import quote_plus

import pandas as pd
import plotly.express as px
import streamlit as st
from sqlalchemy import create_engine, text

st.set_page_config(page_title="Storage Audit", page_icon="🗄️", layout="wide")

ACCENT, MUTED = "#2563eb", "#cbd5e1"


@st.cache_resource
def engine():
    url = (f"mysql+pymysql://{quote_plus(os.getenv('DB_USER', ''))}:"
           f"{quote_plus(os.getenv('DB_PASSWORD', ''))}@{os.getenv('DB_HOST', 'mysql')}:"
           f"{os.getenv('DB_PORT', '3306')}/{os.getenv('DB_NAME', 'storage_audit')}?charset=utf8mb4")
    return create_engine(url, pool_pre_ping=True, pool_recycle=1800)


@st.cache_data(ttl=300, show_spinner=False)
def q(sql, **params):
    with engine().connect() as c:
        return pd.read_sql(text(sql), c, params=params)


def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1024 or unit == "PB":
            return f"{n:,.1f} {unit}"
        n /= 1024


UNIT, DIV = "GB", 1024**3          # set per run below (MB for small folders)


def sz(series):
    return (series.astype(float) / DIV).round(2)


# ------------------------------------------------------------------ sidebar
st.sidebar.title("🗄️ Storage Audit")
if st.sidebar.button("↻ Refresh data"):
    st.cache_data.clear()

try:
    roots = q("SELECT DISTINCT root_path FROM scan_runs WHERE status IN ('SUCCESS','PARTIAL') "
              "ORDER BY root_path")
except Exception as exc:
    st.error(f"Cannot reach the database: {exc}")
    st.stop()

if roots.empty:
    st.info("No completed scans yet. Run the **storage-scan** Jenkins job (or "
            "`sudo docker exec fs-scanner python scan.py --path /data/...`).")
    st.stop()

root = st.sidebar.selectbox("Scanned path", roots.root_path)
runs = q("""SELECT run_id, started_at, status FROM scan_runs
            WHERE root_path=:r AND status IN ('SUCCESS','PARTIAL') ORDER BY run_id DESC""", r=root)
run_label = {r.run_id: f"#{r.run_id} · {r.started_at:%d-%b-%Y %H:%M} · {r.status}"
             for r in runs.itertuples()}
run_id = st.sidebar.selectbox("Scan run", list(run_label), format_func=run_label.get)
run = q("SELECT * FROM scan_runs WHERE run_id=:id", id=run_id).iloc[0]
if run.total_bytes < 1024**3:
    UNIT, DIV = "MB", 1024**2

st.sidebar.caption(f"Stale = not accessed **and** not modified for {run.stale_days} days "
                   f"(~{run.stale_days / 365:.1f} years).")
if run.status == "PARTIAL":
    st.sidebar.warning(f"{run.error_count} paths were unreadable (permissions). "
                       "Totals exclude them.")

# ------------------------------------------------------------------ header + KPIs
st.title(root)
st.caption(f"Run #{run_id} · {run.started_at:%d %b %Y %H:%M} · took {run.duration_sec or 0}s · "
           f"{run.total_dirs:,} folders")

stale_pct = 100 * run.stale_bytes / run.total_bytes if run.total_bytes else 0
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Total size", human(run.total_bytes))
k2.metric("Files", f"{run.total_files:,}")
k3.metric(f"Stale ({run.stale_days}+ days)", human(run.stale_bytes), f"{stale_pct:.1f}% of total",
          delta_color="off", delta_arrow="off")
k4.metric("Duplicate copies", human(run.duplicate_bytes), f"{run.duplicate_files:,} extra files",
          delta_color="off", delta_arrow="off")
k5.metric("Reclaimable estimate", human(run.reclaimable_bytes),
          help="Stale files + old logs/temp + extra duplicate copies, each byte counted once.",
          delta_color="off")

tab_over, tab_dirs, tab_stale, tab_dup, tab_waste, tab_trend = st.tabs(
    ["Overview", "Folders", "Stale files", "Duplicates", "Wastage findings", "Trend"])

# ------------------------------------------------------------------ overview
with tab_over:
    c1, c2 = st.columns(2)
    cats = q("""SELECT c.category_name AS category, s.file_count, s.total_bytes, s.stale_bytes
                FROM category_summary s JOIN file_categories c USING (category_id)
                WHERE s.run_id=:id ORDER BY s.total_bytes DESC""", id=run_id)
    cats[f"Active {UNIT}"] = sz(cats.total_bytes - cats.stale_bytes)
    cats[f"Stale {UNIT}"] = sz(cats.stale_bytes)
    fig = px.bar(cats, y="category", x=[f"Active {UNIT}", f"Stale {UNIT}"], orientation="h",
                 color_discrete_sequence=[MUTED, ACCENT], title="Size by file category")
    fig.update_layout(yaxis={"categoryorder": "total ascending"}, legend_title=None,
                      xaxis_title=UNIT, yaxis_title=None, height=480)
    c1.plotly_chart(fig, width="stretch")

    owners = q("""SELECT owner_name AS owner, file_count, total_bytes, stale_bytes
                  FROM owner_summary WHERE run_id=:id ORDER BY stale_bytes DESC LIMIT 15""", id=run_id)
    owners[f"Active {UNIT}"] = sz(owners.total_bytes - owners.stale_bytes)
    owners[f"Stale {UNIT}"] = sz(owners.stale_bytes)
    fig = px.bar(owners, y="owner", x=[f"Active {UNIT}", f"Stale {UNIT}"], orientation="h",
                 color_discrete_sequence=[MUTED, ACCENT], title="Top 15 owners by stale data")
    fig.update_layout(yaxis={"categoryorder": "array", "categoryarray": owners.owner[::-1].tolist()},
                      legend_title=None, xaxis_title=UNIT, yaxis_title=None, height=480)
    c2.plotly_chart(fig, width="stretch")

    all_owners = q("""SELECT owner_name AS Owner, file_count AS Files, total_bytes, stale_files AS
                      `Stale files`, stale_bytes FROM owner_summary WHERE run_id=:id
                      ORDER BY stale_bytes DESC""", id=run_id)
    all_owners["Total"] = all_owners.total_bytes.map(human)
    all_owners["Stale"] = all_owners.stale_bytes.map(human)
    all_owners["Stale %"] = (100 * all_owners.stale_bytes / all_owners.total_bytes.clip(lower=1)).round(1)
    st.subheader("All owners")
    st.dataframe(all_owners[["Owner", "Files", "Total", "Stale files", "Stale", "Stale %"]],
                 hide_index=True, width="stretch")

# ------------------------------------------------------------------ folders
with tab_dirs:
    max_depth = int(q("SELECT COALESCE(MAX(depth),0) d FROM directory_summary WHERE run_id=:id",
                      id=run_id).d[0])
    if max_depth > 1:
        depth = st.slider("Folder level below scan path", 1, max_depth, 1)
    else:
        depth = max_depth
    dirs = q("""SELECT dir_path, file_count, total_bytes, stale_files, stale_bytes, last_used
                FROM directory_summary WHERE run_id=:id AND depth=:d
                ORDER BY stale_bytes DESC LIMIT 200""", id=run_id, d=depth)
    if dirs.empty:
        st.info("No sub-folders at this level.")
    else:
        top = dirs.head(20).copy()
        top["folder"] = top.dir_path.str.replace(root, "…", n=1, regex=False)
        top[f"Stale {UNIT}"] = sz(top.stale_bytes)
        fig = px.bar(top, y="folder", x=f"Stale {UNIT}", orientation="h",
                     color_discrete_sequence=[ACCENT], title=f"Top 20 folders at level {depth} by stale data")
        fig.update_layout(yaxis={"categoryorder": "total ascending"}, yaxis_title=None, height=560)
        st.plotly_chart(fig, width="stretch")
        dirs["Total"] = dirs.total_bytes.map(human)
        dirs["Stale"] = dirs.stale_bytes.map(human)
        dirs["Stale %"] = (100 * dirs.stale_bytes / dirs.total_bytes.clip(lower=1)).round(1)
        st.dataframe(dirs[["dir_path", "file_count", "Total", "Stale", "Stale %", "last_used"]]
                     .rename(columns={"dir_path": "Folder", "file_count": "Files",
                                      "last_used": "Last used (newest file)"}),
                     hide_index=True, width="stretch")

# ------------------------------------------------------------------ stale files
with tab_stale:
    f1, f2, f3 = st.columns(3)
    owner_opts = ["(all)"] + q("SELECT owner_name FROM owner_summary WHERE run_id=:id "
                               "ORDER BY owner_name", id=run_id).owner_name.tolist()
    cat_opts = ["(all)"] + cats.category.tolist()
    sel_owner = f1.selectbox("Owner", owner_opts)
    sel_cat = f2.selectbox("Category", cat_opts)
    min_mb = f3.number_input("Min size (MB)", min_value=0, value=0, step=10)
    sql = """SELECT CONCAT(f.dir_path,'/',f.file_name) AS path, f.owner_name AS owner,
                    c.category_name AS category, f.size_bytes, f.last_access, f.last_modified,
                    f.days_since_used
             FROM file_inventory f LEFT JOIN file_categories c USING (category_id)
             WHERE f.run_id=:id AND f.is_stale=1 AND f.size_bytes >= :minb"""
    params = {"id": run_id, "minb": int(min_mb) * 1024 * 1024}
    if sel_owner != "(all)":
        sql += " AND f.owner_name=:o"
        params["o"] = sel_owner
    if sel_cat != "(all)":
        sql += " AND c.category_name=:c"
        params["c"] = sel_cat
    stale = q(sql + " ORDER BY f.size_bytes DESC LIMIT 5000", **params)
    if stale.empty:
        st.info("No stale files match (or file detail for this run was purged).")
    else:
        st.caption(f"Largest {len(stale):,} matching stale files · {human(stale.size_bytes.sum())}")
        stale["size"] = stale.size_bytes.map(human)
        st.dataframe(stale[["path", "owner", "category", "size", "last_access", "last_modified",
                            "days_since_used"]], hide_index=True, width="stretch")
        st.download_button("⬇ Download CSV", stale.drop(columns="size").to_csv(index=False),
                           file_name=f"stale_files_run{run_id}.csv", mime="text/csv")

# ------------------------------------------------------------------ duplicates
with tab_dup:
    groups = q("""SELECT dup_group, file_size, copies, wasted_bytes, original_path, original_owner
                  FROM duplicate_groups WHERE run_id=:id ORDER BY wasted_bytes DESC LIMIT 1000""",
               id=run_id)
    if groups.empty:
        st.info("No duplicate files found in this run (or the scan used --no-dedupe).")
    else:
        d1, d2, d3 = st.columns(3)
        d1.metric("Duplicate groups", f"{len(groups):,}")
        d2.metric("Extra copies", f"{int((groups.copies - 1).sum()):,}")
        d3.metric("Space wasted by copies", human(groups.wasted_bytes.sum()))

        by_owner = q("""SELECT owner_name AS owner, COUNT(*) AS copies, SUM(size_bytes) AS wasted
                        FROM wastage_findings WHERE run_id=:id AND finding_type='DUPLICATE'
                        GROUP BY owner_name ORDER BY wasted DESC LIMIT 15""", id=run_id)
        by_owner[f"Wasted {UNIT}"] = sz(by_owner.wasted)
        fig = px.bar(by_owner, y="owner", x=f"Wasted {UNIT}", orientation="h",
                     color_discrete_sequence=[ACCENT], title="Who owns the extra copies")
        fig.update_layout(yaxis={"categoryorder": "total ascending"}, yaxis_title=None, height=360)
        st.plotly_chart(fig, width="stretch")

        st.subheader("Duplicate groups (biggest waste first)")
        g = groups.copy()
        g["size"] = g.file_size.map(human)
        g["wasted"] = g.wasted_bytes.map(human)
        g["group"] = g.dup_group.str[:12]
        st.dataframe(g[["group", "copies", "size", "wasted", "original_path", "original_owner"]]
                     .rename(columns={"original_path": "Original (oldest copy, kept)",
                                      "original_owner": "Owner"}),
                     hide_index=True, width="stretch")

        pick = st.selectbox("Show all copies of group", g.group.tolist())
        full = g.loc[g.group == pick, "dup_group"].iloc[0]
        orig = g.loc[g.group == pick, "original_path"].iloc[0]
        orig_owner = g.loc[g.group == pick, "original_owner"].iloc[0]
        copies = q("""SELECT full_path, owner_name AS owner, size_bytes FROM wastage_findings
                      WHERE run_id=:id AND finding_type='DUPLICATE' AND dup_group=:g
                      ORDER BY full_path""", id=run_id, g=full)
        rows = pd.concat([pd.DataFrame([{"role": "ORIGINAL (keep)", "path": orig, "owner": orig_owner}]),
                          pd.DataFrame({"role": "copy", "path": copies.full_path,
                                        "owner": copies.owner})], ignore_index=True)
        st.dataframe(rows, hide_index=True, width="stretch")
        all_dups = q("""SELECT dup_group, full_path, owner_name, size_bytes, detail
                        FROM wastage_findings WHERE run_id=:id AND finding_type='DUPLICATE'
                        ORDER BY dup_group, full_path""", id=run_id)
        st.download_button("⬇ Download all duplicate copies (CSV)", all_dups.to_csv(index=False),
                           file_name=f"duplicates_run{run_id}.csv", mime="text/csv")

# ------------------------------------------------------------------ wastage
with tab_waste:
    w = q("""SELECT finding_type AS type, COUNT(*) AS findings, SUM(size_bytes) AS bytes
             FROM wastage_findings WHERE run_id=:id GROUP BY finding_type
             ORDER BY bytes DESC""", id=run_id)
    if w.empty:
        st.info("No findings for this run.")
    else:
        explain = {"STALE_LARGE": "Big files unused for the stale period",
                   "TEMP_JUNK": "Logs / temp / backup files not used recently",
                   "DUPLICATE": "Extra copies of identical files (originals not counted)",
                   "EMPTY_FILE": "Zero-byte files (clutter, no space)",
                   "EMPTY_DIR": "Empty folders (clutter, no space)"}
        w["What it means"] = w.type.map(explain)
        w["Size"] = w.bytes.map(human)
        st.dataframe(w[["type", "What it means", "findings", "Size"]], hide_index=True,
                     width="stretch")
        ftype = st.selectbox("Show findings of type", w.type.tolist())
        rows = q("""SELECT full_path, owner_name AS owner, size_bytes, detail, dup_group
                    FROM wastage_findings WHERE run_id=:id AND finding_type=:t
                    ORDER BY size_bytes DESC LIMIT 5000""", id=run_id, t=ftype)
        rows["size"] = rows.size_bytes.map(human)
        cols = ["full_path", "owner", "size", "detail"] + (["dup_group"] if ftype == "DUPLICATE" else [])
        st.dataframe(rows[cols], hide_index=True, width="stretch")
        st.download_button("⬇ Download CSV", rows.to_csv(index=False),
                           file_name=f"{ftype.lower()}_run{run_id}.csv", mime="text/csv")

# ------------------------------------------------------------------ trend
with tab_trend:
    tr = q("""SELECT started_at, total_bytes, stale_bytes, duplicate_bytes, reclaimable_bytes FROM scan_runs
              WHERE root_path=:r AND status IN ('SUCCESS','PARTIAL') ORDER BY started_at""", r=root)
    if len(tr) < 2:
        st.info("Trend appears after two or more scans of this path.")
    else:
        tr[f"Total {UNIT}"], tr[f"Stale {UNIT}"] = sz(tr.total_bytes), sz(tr.stale_bytes)
        tr[f"Duplicate {UNIT}"] = sz(tr.duplicate_bytes)
        fig = px.line(tr, x="started_at", y=[f"Total {UNIT}", f"Stale {UNIT}", f"Duplicate {UNIT}"], markers=True,
                      color_discrete_sequence=["#64748b", ACCENT, "#d97706"], title="Growth over time")
        fig.update_layout(legend_title=None, xaxis_title=None, yaxis_title=UNIT, yaxis_rangemode="tozero")
        st.plotly_chart(fig, width="stretch")
