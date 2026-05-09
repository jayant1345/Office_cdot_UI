# Office CDOT UI — Network Monitoring Dashboards

A suite of real-time Plotly Dash dashboards for telecom network operations monitoring, covering MME success rates, SGW-DP traffic, and Nokia router throughput.

## Unified Dashboard (recommended)

`dashboard.py` combines all four panels into a single app running on **port 8800**.

- **Tile view** — 2×2 grid showing all panels live, auto-refreshes every 3 minutes
- **Expand** — click the Expand button on any tile to open that dashboard full-screen with its full sidebar controls
- **Back to Dashboard** — returns to the tile grid from any expanded panel

```bash
.venv\Scripts\activate
python dashboard.py
# open http://10.135.9.60:8800
```

## Individual Notebooks

Each notebook is a standalone Dash app (independent of the unified dashboard).

| Notebook | Port | Description |
|---|---|---|
| `1_3-mme_sr_plotter.ipynb` | 8827 | MME Success Rate Timeline |
| `2_3-sgwdp_plot_8825.ipynb` | 8825 | SGWDP Uplink/Downlink/Total Traffic |
| `2_3_sgwdp_plot_audio_8826.ipynb` | 8826 | SGWDP Traffic with Data Staleness Alarm |
| `5_3-MME_data_plot281025.ipynb` | 8829 | MME System Metrics (multi-table, cross-month) |
| `6_3-Nokia_router_throughput_Graph.ipynb` | 8823 | Nokia Router LAG/Port Throughput |

## Requirements

Install dependencies into the virtual environment:

```bash
.venv\Scripts\activate
pip install dash dash-bootstrap-components plotly pandas mysql-connector-python python-dateutil
```

## Running an Individual Notebook

Open the desired notebook in Jupyter and run all cells. The Dash server starts automatically at the bottom cell.

```bash
jupyter notebook
```

## Features

- **Auto-refresh** — dashboards poll the database every 1–3 minutes
- **Date/time filtering** — date range picker with start/end time inputs
- **Overlay comparisons** — yesterday and last-week traces on the same chart (SGWDP)
- **Cross-month querying** — automatically unions monthly MME tables across date boundaries
- **Virtual ports** — computed LAG aggregates for Nokia router total traffic
- **Audio alarm** — audible alert when SGWDP data collection stops for >6 minutes
- **CSV export** — collapsible data table with download on every dashboard

## Data Sources

MySQL database at `10.135.9.60`:

| Database | Tables | Used By |
|---|---|---|
| `tcs_mme` | `mme_combined_sr_*_report`, `mme_MMYY_report_dt` | MME dashboards |
| `tcs_sgwdp` | `sgwdp_0925_report` | SGWDP dashboards |
| `prtg` | `prtg_traffic` | Nokia router dashboard |

## Assets

The audio alarm notebook requires a WAV file placed at:

```
assets/mixkit-classic-alarm-995.wav
```
