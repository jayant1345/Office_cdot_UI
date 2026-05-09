# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A suite of **Plotly Dash** monitoring dashboards for telecom network operations. All applications live as self-contained Jupyter notebooks — there is no separate build system or package manager.

## Running the Unified Dashboard

`dashboard.py` is the primary entry point — it combines all four panels into one app on **port 8800**:

```bash
python dashboard.py
```

Tile view (2×2 grid) auto-refreshes every 3 minutes. Each tile has an **Expand** button that navigates to the full dashboard for that panel (with complete sidebar controls). A **Back to Dashboard** button returns to the tile grid.

## Running Individual Notebooks

Each notebook is also a standalone Dash app. Execute all cells; the server starts at the bottom cell.

| Notebook | Port | Purpose |
|---|---|---|
| `1_3-mme_sr_plotter.ipynb` | 8827 | MME Success Rate Timeline |
| `2_3-sgwdp_plot_8825.ipynb` | 8825 | SGWDP Traffic (UL/DL/Total Gbps) |
| `2_3_sgwdp_plot_audio_8826.ipynb` | 8826 | SGWDP Traffic + Audio Staleness Alarm |
| `5_3-MME_data_plot281025.ipynb` | 8829 | MME System Metrics (multi-table) |
| `6_3-Nokia_router_throughput_Graph.ipynb` | 8823 | Nokia Router LAG/Port Throughput |

## Dependencies

```
dash
dash-bootstrap-components
plotly
pandas
mysql-connector-python
python-dateutil
```

No `requirements.txt` exists — install manually if setting up a new environment.

## Architecture

### Common Structure (all notebooks)

All five notebooks follow the same pattern:

1. **`DB_CONFIG` dict** — MySQL connection parameters at the top (host, user, password, database)
2. **`fetch_data()` function(s)** — Opens a connection, queries, returns a DataFrame, closes connection
3. **Layout** — Fixed left sidebar with filters (`dbc.Col` width ~2–3) + main content area
4. **Callbacks** — Drive all interactivity; inputs are sidebar controls, outputs are graphs/tables
5. **`dcc.Interval`** — Periodic auto-refresh (varies: 60 s, 1 min, 3 min depending on notebook)
6. **Data table** — Collapsible `dash_table.DataTable` with CSV download button
7. **Dark theme** — `dbc.themes.DARKLY` throughout

### Database

MySQL at `10.135.9.60`. Databases used:
- `tcs_mme` — MME success-rate and metrics tables (monthly naming: `mme_MMYY_report_dt`)
- `tcs_sgwdp` — SGW-DP traffic (`sgwdp_0925_report`)
- `prtg` — Nokia router traffic (`prtg_traffic`)

### Cross-Month Querying (`5_3-MME_data_plot281025.ipynb`)

When a selected date range spans multiple months, the app auto-generates table names for each month and `UNION ALL`s them. The dropdown of available tables is populated by querying `information_schema`.

### Virtual Ports (`6_3-Nokia_router_throughput_Graph.ipynb`)

`TOTAL_4G_TRAFFIC_Nokia` and `TOTAL_NOKIA_TCS` are computed aggregates, not real DB columns. They conditionally sum physical LAG columns (e.g., LAG11 + LAG7) only when both exceed 5 Mbps. Special-cased in `fetch_data()` and the callback.

### Audio Alarm (`2_3_sgwdp_plot_audio_8826.ipynb`)

Uses a clientside callback (JavaScript) to control `<audio>` playback. Alarm triggers when the latest DB timestamp is >6 minutes old. Log file written to `logs/sgwdp_monitor.log` (rotating, 5 MB max). Audio asset required: `assets/mixkit-classic-alarm-995.wav`.

### Overlay Comparisons (`2_3-sgwdp_plot_8825.ipynb`, `2_3_sgwdp_plot_audio_8826.ipynb`)

"Yesterday" and "Last week" traces are fetched separately and merged onto today's timeline using a tolerance-based merge (±120 seconds) to handle imperfect timestamps. Rendered with dashed/dotted line styles.
