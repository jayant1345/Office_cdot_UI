# dashboard.py — Unified Network Monitoring Dashboard
# Four panels in tile view; click Expand for full dashboard; Back returns to tile grid.

import io, re, os, json, datetime, warnings, logging
from logging.handlers import RotatingFileHandler
from dateutil.relativedelta import relativedelta

import pandas as pd
import mysql.connector
from dash import html, dcc, Dash, callback, Input, Output, State, dash_table, no_update, ALL
import dash_bootstrap_components as dbc
import plotly.graph_objects as go
import plotly.express as px

warnings.filterwarnings("ignore")

# ─────────────────────────────────────────
#  LOGGING
# ─────────────────────────────────────────
os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    handlers=[
        RotatingFileHandler("logs/dashboard.log", maxBytes=5*1024*1024, backupCount=3),
        logging.StreamHandler(),
    ],
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("Dashboard")

# ─────────────────────────────────────────
#  DB CONFIGS
# ─────────────────────────────────────────
_BASE    = dict(host="10.135.9.60", user="noccm", password="Cm_Noc@2024")
DB_SGWDP = dict(**_BASE, database="tcs_sgwdp")
DB_MME   = dict(**_BASE, database="tcs_mme")
DB_PRTG  = dict(**_BASE, database="prtg")

# ═══════════════════════════════════════════════════════════════
#  SHARED UTILITIES
# ═══════════════════════════════════════════════════════════════
def ensure_hms(t):
    if not t: return "00:00:00"
    if re.fullmatch(r"\d{2}:\d{2}:\d{2}", t): return t
    if re.fullmatch(r"\d{2}:\d{2}", t): return t + ":00"
    try: return pd.to_datetime(t).strftime("%H:%M:%S")
    except: return "00:00:00"

def build_bounds(sd, ed, t0, t1):
    return f"{sd} {ensure_hms(t0)}", f"{ed} {ensure_hms(t1)}"

def shift_days(date_str, days):
    return (pd.to_datetime(date_str) + pd.Timedelta(days=days)).strftime("%Y-%m-%d")

def today_str():
    return datetime.date.today().strftime("%Y-%m-%d")

def today_bounds():
    t = today_str()
    return f"{t} 00:00:00", f"{t} 23:59:59"

# ═══════════════════════════════════════════════════════════════
#  SGWDP DATA
# ═══════════════════════════════════════════════════════════════
SGWDP_TABLE      = "sgwdp_0925_report"
SGWDP_METRICS    = ["UP_GBPS", "DOWN_GBPS", "TOTAL_GBPS"]
DATA_TIMEOUT_MIN = 6
ALARM_SRC        = "/assets/mixkit-classic-alarm-995.wav"

_last_ts     = None
_alarm_on    = False
_alarm_acked = False

YDAY_COLORS = {"TOTAL_GBPS": "#2ECC71", "UP_GBPS": "#E74C3C", "DOWN_GBPS": "#1F7784"}
WEEK_COLORS = {"TOTAL_GBPS": "#ADFF2F", "UP_GBPS": "#FF6984", "DOWN_GBPS": "#00CED1"}


def fetch_sgwdp(start_dt, end_dt):
    global _last_ts
    try:
        conn = mysql.connector.connect(**DB_SGWDP)
        df = pd.read_sql(
            f"SELECT SGW_no,Cpu_Usage,Memory_Usage,Total_Memory,STATUS,"
            f"Uplink_Data_In_Gbps,Downlink_Data_In_Gbps,Total_Data_Rate_In_Gbps,Time "
            f"FROM {SGWDP_TABLE} WHERE Time BETWEEN %s AND %s ORDER BY Time",
            conn, params=(start_dt, end_dt))
        conn.close()
        if df.empty: return df
        df.columns = ["SGW_DP","CPU","MEM","TOTAL_MEM","STATUS",
                      "UP_GBPS","DOWN_GBPS","TOTAL_GBPS","DATETIME"]
        df["DATETIME"] = pd.to_datetime(df["DATETIME"], errors="coerce")
        df["SGW_DP"]   = df["SGW_DP"].astype(str)
        latest = df["DATETIME"].max()
        if pd.notna(latest): _last_ts = latest
        df["SEC"] = (df["DATETIME"].dt.hour*3600
                     + df["DATETIME"].dt.minute*60
                     + df["DATETIME"].dt.second).astype("int32")
        return df
    except Exception as e:
        logger.error(f"SGWDP fetch: {e}"); return pd.DataFrame()


def check_freshness():
    global _alarm_on, _alarm_acked
    if _last_ts is None: return False, "No data received yet", 0
    diff = (datetime.datetime.now() - _last_ts).total_seconds() / 60
    if diff > DATA_TIMEOUT_MIN:
        _alarm_on = True
        return False, f"DATA STOPPED — last data {int(diff)} min ago", diff
    _alarm_on = False; _alarm_acked = False
    return True, f"Data Active (last: {int(diff)} min ago)", diff


def agg_sgwdp(df):
    return df.groupby(["DATETIME", "SEC"], as_index=False)[SGWDP_METRICS].sum()


def merge_asof_tol(base, ref, tol=120):
    b = base[["DATETIME","SEC"]].drop_duplicates().sort_values("SEC")
    r = ref[["SEC"] + SGWDP_METRICS].sort_values("SEC")
    return pd.merge_asof(b, r, on="SEC", direction="nearest", tolerance=tol)


def all_nan(df):
    return (df is None or df.empty
            or all(df[m].isna().all() for m in SGWDP_METRICS if m in df.columns))

# ═══════════════════════════════════════════════════════════════
#  MME SUCCESS RATE DATA
# ═══════════════════════════════════════════════════════════════
MME_SR_TABLE = "mme_combined_sr_0925_report"


def fetch_mme_sr(start_dt, end_dt):
    try:
        conn = mysql.connector.connect(**DB_MME)
        df = pd.read_sql(
            f"SELECT Date,Time,StatName,Value,Attach,Success,Success_rate AS Success_Rate,"
            f"MME,TIMESTAMP(Date,Time) AS TS "
            f"FROM tcs_mme.{MME_SR_TABLE} "
            f"WHERE TIMESTAMP(Date,Time) BETWEEN %s AND %s ORDER BY TS",
            conn, params=(start_dt, end_dt))
        conn.close()
        if df.empty: return df
        df.columns = ["DATE","TIME","STATNAME","VALUE","ATTACH","SUCCESS",
                      "SUCCESS_RATE","MME","DATETIME"]
        df["DATETIME"] = pd.to_datetime(df["DATETIME"], errors="coerce")
        df = df[(df["DATETIME"] >= pd.to_datetime(start_dt))
                & (df["DATETIME"] <= pd.to_datetime(end_dt))].copy()
        if df.empty: return df
        df["MME"] = df["MME"].astype(str)
        df["HMS"] = df["DATETIME"].dt.strftime("%H:%M:%S")
        return df
    except Exception as e:
        logger.error(f"MME SR fetch: {e}"); return pd.DataFrame()


def align_mme_sr(ref_df, curr_df):
    out = {}
    for mme in sorted(curr_df["MME"].unique()):
        base = curr_df[curr_df["MME"] == mme][["DATETIME","HMS"]].drop_duplicates()
        ref  = ref_df[ref_df["MME"] == mme].copy()
        if ref.empty: continue
        ref["HMS"] = pd.to_datetime(ref["DATETIME"]).dt.strftime("%H:%M:%S")
        merged = base.merge(ref[["HMS","SUCCESS_RATE"]], on="HMS", how="left"
                            ).rename(columns={"SUCCESS_RATE": "OVERLAY_SR"})
        out[mme] = merged
    return out

# ═══════════════════════════════════════════════════════════════
#  MME SYSTEM DATA
# ═══════════════════════════════════════════════════════════════
MME_DATA_COLS = [
    "MME","Number_of_IMSIs_attached_in_System","Number_of_Sessions_in_System",
    "Number_of_Bearers_in_System","Number_of_eNodeBs_currently_connected",
    "Number_of_IMSIs_Active","Number_of_paging_requests_ongoing",
    "Number_of_GBR_bearers_in_system","Number_of_Visited_IMSIs_attached_in_System","Time",
]
MME_DATA_PARAMS = [
    {"label":"IMSIs Attached",    "value":"Number_of_IMSIs_attached_in_System"},
    {"label":"Sessions",          "value":"Number_of_Sessions_in_System"},
    {"label":"Bearers",           "value":"Number_of_Bearers_in_System"},
    {"label":"eNodeBs Connected", "value":"Number_of_eNodeBs_currently_connected"},
    {"label":"Active IMSIs",      "value":"Number_of_IMSIs_Active"},
    {"label":"Paging Requests",   "value":"Number_of_paging_requests_ongoing"},
    {"label":"GBR Bearers",       "value":"Number_of_GBR_bearers_in_system"},
    {"label":"Visited IMSIs",     "value":"Number_of_Visited_IMSIs_attached_in_System"},
]


def table_for_date(dt):
    if isinstance(dt, str): dt = datetime.datetime.strptime(dt[:10], "%Y-%m-%d")
    return f"mme_{dt.strftime('%m%y')}_report_dt"


def tables_in_range(start_dt, end_dt):
    start = datetime.datetime.strptime(start_dt[:10], "%Y-%m-%d")
    end   = datetime.datetime.strptime(end_dt[:10],   "%Y-%m-%d")
    tables, cursor = [], start.replace(day=1)
    while cursor <= end:
        t = table_for_date(cursor)
        if t not in tables: tables.append(t)
        cursor += relativedelta(months=1)
    return tables


def fetch_mme_data(start_dt, end_dt):
    try:
        conn   = mysql.connector.connect(**DB_MME)
        frames = []
        for table in tables_in_range(start_dt, end_dt):
            try:
                df = pd.read_sql(
                    f"SELECT * FROM {table} WHERE Time BETWEEN %s AND %s ORDER BY Time",
                    conn, params=[start_dt, end_dt])
                if not df.empty:
                    df.columns = MME_DATA_COLS; frames.append(df)
            except: pass
        conn.close()
        if not frames: return pd.DataFrame(columns=MME_DATA_COLS)
        result = pd.concat(frames, ignore_index=True)
        result["MME"]  = result["MME"].astype(str).str.strip().str.upper()
        result["Time"] = pd.to_datetime(result["Time"], dayfirst=True, errors="coerce")
        return result.sort_values("Time").reset_index(drop=True)
    except Exception as e:
        logger.error(f"MME data fetch: {e}"); return pd.DataFrame(columns=MME_DATA_COLS)


def get_mme_options(date_str=None):
    table = table_for_date(date_str or today_str())
    try:
        conn = mysql.connector.connect(**DB_MME)
        df   = pd.read_sql(
            f"SELECT DISTINCT UPPER(TRIM(MME)) AS MME FROM {table} ORDER BY MME", conn)
        conn.close()
        return [{"label": m, "value": m} for m in df["MME"].dropna().tolist()]
    except: return []

# ═══════════════════════════════════════════════════════════════
#  NOKIA DATA
# ═══════════════════════════════════════════════════════════════
NOKIA_PORTS = [
    "SHB_SRT_LAG1","SHB_PUNE_LAG11","SHB_TCS_LAG23","SRT_PUNE_LAG7",
    "ZTE_NIB_0/3/0/2","ZTE_NIB_0/3/0/4","SHB_NIB_1/3/1","SHB_NIB_2/1/5",
    "RJK_NIB_1/1/3","SRT_NIB_1/1/4","SRT_NIB_2/1/4","SHB_PUNE_1/1/4",
    "SHB_PUNE_1/1/6_RAILTEL","SHB_PUNE_2/1/6","SHB_PUNE_1/3/6",
    "SRT_PUNE_1/1/3","SRT_PUNE_1/3/3","SHB_RJK_LAG3","SRT_RJK_LAG3",
    "SHB_MAINDC_1/3/2","SHB_VST_LAG13","SENSOR_2216","SENSOR_2224",
    "TOTAL_4G_TRAFFIC_Nokia","TOTAL_NOKIA_TCS",
]
ALL_LAGS = [
    "TOTAL_4G_TRAFFIC_Nokia","TOTAL_NOKIA_TCS","SHB_PUNE_LAG11","SHB_TCS_LAG23",
    "SHB_SRT_LAG1","SRT_PUNE_LAG7","SHB_RJK_LAG3","SRT_RJK_LAG3",
    "SHB_MAINDC_1/3/2","SHB_VST_LAG13",
]
VIRTUAL_PORTS  = {"TOTAL_4G_TRAFFIC_Nokia", "TOTAL_NOKIA_TCS"}
NOKIA_METRICS  = [
    {"label": "Traffic Total Speed (Mbps)", "value": "TOTAL_SPEED"},
    {"label": "Traffic Total Volume (MB)",  "value": "TOTAL_VOLUME"},
]
NOKIA_M_LABEL  = {m["value"]: m["label"] for m in NOKIA_METRICS}


def fetch_nokia(start_dt, end_dt):
    try:
        conn = mysql.connector.connect(**DB_PRTG)
        df   = pd.read_sql(
            f"SELECT datetime,Traffic_Total_Volume,Traffic_Total_Speed,"
            f"Traffic_In_Volume,Traffic_In_Speed,Traffic_Out_Volume,Traffic_Out_Speed,port "
            f"FROM prtg_traffic WHERE datetime BETWEEN '{start_dt}' AND '{end_dt}' ORDER BY datetime",
            conn)
        conn.close()
        df.columns = ["TIME","TOTAL_VOLUME","TOTAL_SPEED","TOTAL_IN_VOLUME",
                      "TOTAL_IN_SPEED","TOTAL_OUT_VOLUME","TOTAL_OUT_SPEED","PORT/LAG"]
        df["TIME"] = pd.to_datetime(df["TIME"], errors="coerce")

        def make_virtual(components, name):
            merged = None
            for alias, (pval, _) in components.items():
                tmp = (df[df["PORT/LAG"] == pval][["TIME","TOTAL_IN_SPEED"]]
                       .rename(columns={"TOTAL_IN_SPEED": alias}))
                merged = tmp if merged is None else pd.merge(merged, tmp, on="TIME", how="inner")
            if merged is None or merged.empty: return pd.DataFrame()
            for alias, (_, thr) in components.items():
                merged = merged[merged[alias] > thr]
            if merged.empty: return pd.DataFrame()
            aliases = list(components.keys())
            return pd.DataFrame({
                "TIME": merged["TIME"].values,
                "TOTAL_VOLUME": float("nan"), "TOTAL_SPEED": float("nan"),
                "TOTAL_IN_VOLUME": float("nan"),
                "TOTAL_IN_SPEED": merged[aliases].sum(axis=1).values,
                "TOTAL_OUT_VOLUME": float("nan"), "TOTAL_OUT_SPEED": float("nan"),
                "PORT/LAG": name,
            })

        for vdf in [
            make_virtual({"LAG11":("SHB_PUNE_LAG11",5),"LAG7":("SRT_PUNE_LAG7",5)},
                         "TOTAL_4G_TRAFFIC_Nokia"),
            make_virtual({"LAG11":("SHB_PUNE_LAG11",5),"LAG7":("SRT_PUNE_LAG7",5),
                          "TCS":("SHB_TCS_LAG23",5)}, "TOTAL_NOKIA_TCS"),
        ]:
            if not vdf.empty: df = pd.concat([df, vdf], ignore_index=True)
        return df
    except Exception as e:
        logger.error(f"Nokia fetch: {e}"); return pd.DataFrame()

# ═══════════════════════════════════════════════════════════════
#  CHART STYLE CONSTANTS
# ═══════════════════════════════════════════════════════════════
_COLORS = dict(
    paper_bgcolor="#1f2937", plot_bgcolor="#0f172a",
    font=dict(color="#9ca3af"),
    xaxis=dict(gridcolor="#374151", color="#6b7280", zerolinecolor="#374151"),
    yaxis=dict(gridcolor="#374151", color="#6b7280", zerolinecolor="#374151"),
)

# Tile layout (compact, no axis titles)
_TL = dict(template="plotly_dark", **_COLORS,
           margin=dict(l=30, r=10, t=10, b=30),
           legend=dict(orientation="h", y=1.05, font=dict(size=9, color="#9ca3af")),
           font=dict(size=10, color="#9ca3af"))

# Full-panel layout base (adds hover + larger font)
_FL = dict(template="plotly_dark", **_COLORS,
           legend=dict(orientation="h", y=1.04, font=dict(color="#9ca3af")),
           font=dict(color="#9ca3af"),
           hovermode="x unified",
           hoverlabel=dict(bgcolor="#1f2937", bordercolor="#374151",
                           font=dict(color="#e5e7eb")))


def tile_fig_sgwdp(compare=None):
    compare = compare or []
    today   = today_str()
    s, e    = f"{today} 00:00:00", f"{today} 23:59:59"

    df  = fetch_sgwdp(s, e)
    fig = go.Figure()

    if not df.empty:
        tot = agg_sgwdp(df)
        for col, nm, color in [
            ("TOTAL_GBPS", "Today Total", "#22c55e"),
            ("UP_GBPS",    "Today Up",    "#ef4444"),
            ("DOWN_GBPS",  "Today Down",  "#1F7784"),
        ]:
            fig.add_trace(go.Scatter(x=tot["DATETIME"], y=tot[col],
                                     mode="lines", name=nm,
                                     line=dict(width=1.5, color=color)))

        if "yday" in compare:
            ys, ye = f"{shift_days(today,-1)} 00:00:00", f"{shift_days(today,-1)} 23:59:59"
            ydf = fetch_sgwdp(ys, ye)
            if not ydf.empty:
                aln = merge_asof_tol(tot, agg_sgwdp(ydf))
                if not all_nan(aln):
                    for col, nm, color in [
                        ("TOTAL_GBPS","Yday Total",YDAY_COLORS["TOTAL_GBPS"]),
                        ("UP_GBPS",   "Yday Up",   YDAY_COLORS["UP_GBPS"]),
                        ("DOWN_GBPS", "Yday Down", YDAY_COLORS["DOWN_GBPS"]),
                    ]:
                        fig.add_trace(go.Scatter(x=aln["DATETIME"], y=aln[col],
                                                 mode="lines", name=nm,
                                                 line=dict(width=1, color=color, dash="dash")))

        if "week" in compare:
            ws, we = f"{shift_days(today,-7)} 00:00:00", f"{shift_days(today,-7)} 23:59:59"
            wdf = fetch_sgwdp(ws, we)
            if not wdf.empty:
                aln = merge_asof_tol(tot, agg_sgwdp(wdf))
                if not all_nan(aln):
                    for col, nm, color in [
                        ("TOTAL_GBPS","Wk Total",WEEK_COLORS["TOTAL_GBPS"]),
                        ("UP_GBPS",   "Wk Up",   WEEK_COLORS["UP_GBPS"]),
                        ("DOWN_GBPS", "Wk Down", WEEK_COLORS["DOWN_GBPS"]),
                    ]:
                        fig.add_trace(go.Scatter(x=aln["DATETIME"], y=aln[col],
                                                 mode="lines", name=nm,
                                                 line=dict(width=1, color=color, dash="dot")))

    fig.update_layout(**_TL, yaxis_title="Gbps"); return fig


def tile_fig_mme_sr():
    s, e = today_bounds()
    df   = fetch_mme_sr(s, e)
    fig  = go.Figure()
    if not df.empty:
        for mme in sorted(df["MME"].unique()):
            sub = df[df["MME"] == mme]
            fig.add_trace(go.Scatter(x=sub["DATETIME"], y=sub["SUCCESS_RATE"],
                                     mode="lines", name=mme, line=dict(width=1.5)))
    fig.update_layout(**_TL, yaxis_title="SR (%)"); return fig


def tile_fig_mme_data():
    s, e = today_bounds()
    df   = fetch_mme_data(s, e)
    fig  = go.Figure()
    if not df.empty:
        for mme in sorted(df["MME"].unique()):
            sub = df[df["MME"] == mme]
            fig.add_trace(go.Scatter(
                x=sub["Time"],
                y=pd.to_numeric(sub["Number_of_IMSIs_Active"], errors="coerce"),
                mode="lines", name=mme, line=dict(width=1.5)))
    fig.update_layout(**_TL, yaxis_title="Active IMSIs"); return fig


def tile_fig_nokia():
    s, e = today_bounds()
    df   = fetch_nokia(s, e)
    fig  = go.Figure()
    if not df.empty:
        data = df[df["PORT/LAG"].isin(ALL_LAGS)].copy()
        mask = data["PORT/LAG"].isin(VIRTUAL_PORTS)
        data.loc[mask, "TOTAL_SPEED"] = data.loc[mask, "TOTAL_IN_SPEED"].values
        for port in sorted(data["PORT/LAG"].unique()):
            sub = data[data["PORT/LAG"] == port]
            fig.add_trace(go.Scatter(
                x=sub["TIME"],
                y=pd.to_numeric(sub["TOTAL_SPEED"], errors="coerce"),
                mode="lines", name=port, line=dict(width=1.5)))
    fig.update_layout(**_TL, yaxis_title="Mbps"); return fig

# ═══════════════════════════════════════════════════════════════
#  REUSABLE UI PIECES
# ═══════════════════════════════════════════════════════════════
_SIDEBAR_STYLE = {
    "width": "16.66%", "position": "fixed", "left": "0", "top": "0",
    "height": "100vh", "overflowY": "auto", "background": "#212529", "padding": "12px",
}
_MAIN_STYLE = {"marginLeft": "16.66%", "padding": "12px"}

_TBL_HDR  = {"backgroundColor": "#343a40", "color": "white"}
_TBL_CELL = {"textAlign": "center", "backgroundColor": "#222", "color": "white"}


def back_btn():
    return dcc.Link(
        dbc.Button("Back to Dashboard", color="secondary", size="sm",
                   className="mb-3 ms-1 mt-2"),
        href="/",
    )


def expand_link(panel_id):
    return dcc.Link(
        dbc.Button("Expand", color="primary", size="sm", className="px-2 py-0"),
        href=f"/{panel_id}",
    )


def make_tile(panel_id, title, controls=None):
    body_height = "calc(100% - 68px)" if controls else "calc(100% - 42px)"
    return dbc.Card([
        dbc.CardHeader(
            dbc.Row([
                dbc.Col(html.H6(title, className="mb-0 text-white",
                                style={"fontSize": "0.88rem"}), width=9),
                dbc.Col(expand_link(panel_id), width=3, className="text-end"),
            ], align="center", className="g-0"),
            className="bg-dark py-2",
        ),
        # Optional compact controls bar (checkboxes / radio buttons)
        html.Div(controls, style={
            "padding": "2px 10px",
            "borderBottom": "1px solid #374151",
            "background": "#0f172a",
        }) if controls else None,
        dbc.CardBody(
            dcc.Graph(id=f"tile-{panel_id}",
                      config={"displayModeBar": False},
                      style={"height": "100%", "width": "100%"}),
            style={"padding": "4px", "height": body_height},
        ),
    ], className="h-100 border-secondary")

# ═══════════════════════════════════════════════════════════════
#  TILE LAYOUT
# ═══════════════════════════════════════════════════════════════
_SGWDP_COMPARE = dcc.Checklist(
    id="sgwdp-tile-compare",
    options=[
        {"label": " Yesterday", "value": "yday"},
        {"label": " Last Week", "value": "week"},
    ],
    value=[],
    inline=True,
    inputStyle={"marginRight": "3px", "marginLeft": "10px",
                "cursor": "pointer", "accentColor": "#2563eb"},
    labelStyle={"fontSize": "0.72rem", "color": "#9ca3af",
                "cursor": "pointer", "marginRight": "2px"},
)

def get_tile_layout():
    return html.Div([
        html.H5("Network Monitoring Dashboard",
                className="text-center text-white py-2 mb-1",
                style={"background": "#111827"}),
        dbc.Row([
            dbc.Col(make_tile("sgwdp",  "SGWDP Traffic + Alarm",
                              controls=_SGWDP_COMPARE),            width=6,
                    style={"height": "calc(50vh - 40px)"}, className="mb-2"),
            dbc.Col(make_tile("mme-sr", "MME Success Rate"),        width=6,
                    style={"height": "calc(50vh - 40px)"}, className="mb-2"),
        ], className="g-2 px-2"),
        dbc.Row([
            dbc.Col(make_tile("mme-data", "MME System Metrics"),       width=6,
                    style={"height": "calc(50vh - 40px)"}),
            dbc.Col(make_tile("nokia",    "Nokia Router Throughput"),  width=6,
                    style={"height": "calc(50vh - 40px)"}),
        ], className="g-2 px-2"),
        dcc.Interval(id="tile-refresh", interval=180_000, n_intervals=0),
    ], style={"height": "100vh", "overflow": "hidden", "background": "#111827"})

# ═══════════════════════════════════════════════════════════════
#  FULL PANEL LAYOUTS
# ═══════════════════════════════════════════════════════════════

def sgwdp_full():
    t = today_str()
    return html.Div([
        back_btn(),
        html.Div([
            # Sidebar
            html.Div([
                html.H5("SGWDP Filters", className="text-center text-white"),
                html.Div(id="sg-status", className="alert alert-info text-center mb-2",
                         style={"fontSize": "0.8rem"}),
                dbc.Button("Test Alarm", id="sg-test-alarm", color="warning",
                           size="sm", className="w-100 mb-1", n_clicks=0),
                dbc.Button("Stop & Ack Alarm", id="sg-stop-alarm", color="danger",
                           size="sm", className="w-100 mb-3",
                           style={"display": "none"}, n_clicks=0),
                html.Label("Select SGWDP:", className="text-white"),
                dcc.Dropdown(id="sg-ports",
                             options=[{"label":"All Ports","value":"All Ports"}],
                             multi=True, value=["All Ports"], clearable=False,
                             className="p-2", style={"backgroundColor":"black"}),
                html.Br(),
                html.Label("Date Range", className="text-white fw-bold"),
                dcc.DatePickerRange(id="sg-dates", start_date=t, end_date=t,
                                    display_format="DD-MM-YYYY", className="p-2"),
                html.Label("Start Time", className="text-white mt-2"),
                dbc.Input(id="sg-t0", type="time", value="00:00:00", className="mb-2"),
                html.Label("End Time", className="text-white"),
                dbc.Input(id="sg-t1", type="time", value="23:59:59", className="mb-3"),
                html.Hr(),
                html.Label("Compare:", className="text-white"),
                dcc.Checklist(id="sg-compare",
                              options=[{"label":" Yesterday","value":"yday"},
                                       {"label":" Last Week","value":"week"}],
                              value=[],
                              inputStyle={"marginRight":"6px","marginLeft":"8px"},
                              labelStyle={"display":"block","marginBottom":"4px"},
                              className="text-white"),
                html.Small("Overlays align by time-of-day ±120s.", className="text-muted"),
            ], style=_SIDEBAR_STYLE),
            # Main
            html.Div([
                html.H4("SGWDP Traffic Monitor",
                        className="text-center text-white bg-dark p-2"),
                html.Audio(id="sg-audio", src=ALARM_SRC,
                           autoPlay=False, loop=True, controls=False),
                html.Div(id="sg-alarm-trigger", style={"display":"none"}),
                html.Div(id="sg-stop-trigger",  style={"display":"none"}),
                dcc.Graph(id="sg-chart", style={"height":"73vh"}),
                dcc.Interval(id="sg-interval", interval=60_000, n_intervals=0),
                dbc.Collapse(id="sg-expand", is_open=False, children=[
                    dash_table.DataTable(id="sg-table",
                        columns=[{"name":c,"id":c} for c in
                                 ["SGW_DP","CPU","MEM","STATUS",
                                  "UP_GBPS","DOWN_GBPS","TOTAL_GBPS","DATETIME"]],
                        style_table={"overflowX":"auto"},
                        style_header=_TBL_HDR, style_cell=_TBL_CELL, page_size=20)
                ]),
                dbc.Row([
                    dbc.Col(dbc.Button("Show/Hide Data", id="sg-toggle",
                                       color="secondary", size="sm"), width="auto"),
                    dbc.Col(dbc.Button("Download CSV",   id="sg-dl-btn",
                                       color="primary",   size="sm"), width="auto"),
                    dcc.Download(id="sg-download"),
                ], className="mt-2 g-2"),
                dcc.Store(id="sg-alarm-state",
                          data={"triggered":False,"acknowledged":False}),
            ], style=_MAIN_STYLE),
        ], className="d-flex"),
    ])


def mme_sr_full():
    t = today_str()
    return html.Div([
        back_btn(),
        html.Div([
            html.Div([
                html.H5("MME SR Filters", className="text-center text-white"),
                html.Label("Select MME:", className="text-white"),
                dcc.Dropdown(id="sr-mmes",
                             options=[{"label":"All MMEs","value":"All MMEs"}],
                             multi=True, value=["All MMEs"], clearable=False,
                             className="p-2", style={"backgroundColor":"black"}),
                html.Br(),
                html.Label("Date Range", className="text-white fw-bold"),
                dcc.DatePickerRange(id="sr-dates", start_date=t, end_date=t,
                                    display_format="DD-MM-YYYY", className="p-2"),
                html.Label("Start Time", className="text-white mt-2"),
                dbc.Input(id="sr-t0", type="time", value="00:00:00", className="mb-2"),
                html.Label("End Time", className="text-white"),
                dbc.Input(id="sr-t1", type="time", value="23:59:59", className="mb-3"),
                html.Hr(),
                html.Label("Compare:", className="text-white"),
                dcc.Checklist(id="sr-compare",
                              options=[{"label":" Yesterday","value":"yday"},
                                       {"label":" Last Week","value":"week"}],
                              value=[],
                              inputStyle={"marginRight":"6px","marginLeft":"8px"},
                              labelStyle={"display":"block","marginBottom":"4px"},
                              className="text-white"),
                html.Small("Overlays align by time-of-day (HH:MM:SS).", className="text-muted"),
            ], style=_SIDEBAR_STYLE),
            html.Div([
                html.H4("MME Success Rate Timeline",
                        className="text-center text-white bg-dark p-2"),
                dcc.Graph(id="sr-chart", style={"height":"75vh"}),
                dcc.Interval(id="sr-interval", interval=60_000, n_intervals=0),
                dbc.Collapse(id="sr-expand", is_open=False, children=[
                    dash_table.DataTable(id="sr-table",
                        columns=[{"name":c,"id":c} for c in
                                 ["DATETIME","MME","SUCCESS_RATE","ATTACH","SUCCESS"]],
                        style_table={"overflowX":"auto"},
                        style_header=_TBL_HDR, style_cell=_TBL_CELL, page_size=20)
                ]),
                dbc.Row([
                    dbc.Col(dbc.Button("Show/Hide Data", id="sr-toggle",
                                       color="secondary", size="sm"), width="auto"),
                    dbc.Col(dbc.Button("Download CSV",   id="sr-dl-btn",
                                       color="primary",   size="sm"), width="auto"),
                    dcc.Download(id="sr-download"),
                ], className="mt-2 g-2"),
            ], style=_MAIN_STYLE),
        ], className="d-flex"),
    ])


def mme_data_full():
    t     = today_str()
    inits = get_mme_options()
    return html.Div([
        back_btn(),
        html.Div([
            html.Div([
                html.H5("MME Data Filters", className="text-center text-white"),
                html.Label("Parameter:", className="text-white"),
                dcc.Dropdown(id="md-param", options=MME_DATA_PARAMS,
                             value="Number_of_IMSIs_Active", clearable=False,
                             className="p-2 mb-3",
                             style={"backgroundColor":"white","color":"black"}),
                html.Label("Date Range", className="text-white fw-bold"),
                dcc.DatePickerRange(id="md-dates", start_date=t, end_date=t,
                                    display_format="DD-MM-YYYY", className="p-2"),
                html.Label("Start Time", className="text-white mt-2"),
                dbc.Input(id="md-t0", type="time", value="00:00:00", className="mb-2"),
                html.Label("End Time", className="text-white"),
                dbc.Input(id="md-t1", type="time", value="23:59:59", className="mb-2"),
                html.Small("Cross-month ranges handled automatically.",
                           className="text-muted"),
            ], style=_SIDEBAR_STYLE),
            html.Div([
                html.H4("MME System Metrics",
                        className="text-center text-white bg-dark p-2"),
                dbc.Row([
                    dbc.Col([
                        html.Label("Select MME:", className="text-white"),
                        dcc.Dropdown(id="md-mme",
                                     options=inits,
                                     value=inits[0]["value"] if inits else None,
                                     clearable=False, className="p-2",
                                     style={"backgroundColor":"white","color":"black"}),
                    ], width=3),
                    dbc.Col(html.Div(id="md-table-label", className="text-white mt-4",
                                    style={"fontSize":"0.85rem","opacity":0.7}), width=9),
                ], className="mb-2"),
                dcc.Graph(id="md-chart", style={"height":"70vh"}),
                dcc.Interval(id="md-interval", interval=60_000, n_intervals=0),
                dbc.Row([
                    dbc.Col(dbc.Button("Download CSV", id="md-dl-btn",
                                       color="primary", size="sm"), width="auto"),
                    dcc.Download(id="md-download"),
                ], className="mt-2 g-2"),
            ], style=_MAIN_STYLE),
        ], className="d-flex"),
    ])


def nokia_full():
    t = today_str()
    return html.Div([
        back_btn(),
        html.Div([
            html.Div([
                html.H5("Nokia Filters", className="text-center text-white"),
                html.Label("Select PORT/LAG:", className="text-white"),
                dcc.Dropdown(id="nk-ports",
                             options=([{"label":"All Lags","value":"All Ports"}]
                                      + [{"label":p,"value":p} for p in NOKIA_PORTS]),
                             multi=True, value=["All Ports"], clearable=False,
                             className="p-2",
                             style={"backgroundColor":"black","color":"black"}),
                html.Hr(style={"borderColor":"#555"}),
                html.Label("Metric:", className="text-white fw-bold"),
                dbc.RadioItems(id="nk-metric", options=NOKIA_METRICS,
                               value="TOTAL_SPEED", className="text-white mt-1",
                               inputClassName="me-2"),
                html.Hr(style={"borderColor":"#555"}),
                html.Label("Date Range", className="text-white fw-bold"),
                dcc.DatePickerRange(id="nk-dates", start_date=t, end_date=t,
                                    display_format="DD-MM-YYYY", className="p-1"),
                html.Label("Start Time", className="text-white mt-2"),
                dbc.Input(id="nk-t0", type="time", value="00:00:00", className="mb-2"),
                html.Label("End Time", className="text-white"),
                dbc.Input(id="nk-t1", type="time", value="23:59:59", className="mb-2"),
            ], style=_SIDEBAR_STYLE),
            html.Div([
                html.H4(id="nk-title", className="text-center text-white bg-dark p-2"),
                dcc.Graph(id="nk-chart", style={"height":"75vh"}),
                dcc.Interval(id="nk-interval", interval=60_000, n_intervals=0),
                dbc.Collapse(id="nk-expand", is_open=False, children=[
                    dash_table.DataTable(id="nk-table",
                        columns=[{"name":c,"id":c} for c in
                                 ["TIME","TOTAL_VOLUME","TOTAL_SPEED",
                                  "TOTAL_IN_SPEED","PORT/LAG"]],
                        style_table={"overflowX":"auto"},
                        style_header=_TBL_HDR, style_cell=_TBL_CELL)
                ]),
                dbc.Row([
                    dbc.Col(dbc.Button("Show/Hide Data", id="nk-toggle",
                                       color="secondary", size="sm"), width="auto"),
                    dbc.Col(dbc.Button("Download CSV",   id="nk-dl-btn",
                                       color="primary",   size="sm"), width="auto"),
                    dcc.Download(id="nk-download"),
                ], className="mt-2 g-2"),
            ], style=_MAIN_STYLE),
        ], className="d-flex"),
    ])

# ═══════════════════════════════════════════════════════════════
#  APP
# ═══════════════════════════════════════════════════════════════
app = Dash(__name__, external_stylesheets=[dbc.themes.DARKLY],
           suppress_callback_exceptions=True)

app.layout = html.Div([
    dcc.Location(id="url", refresh=False),
    html.Div(id="page-content"),
], style={"minHeight": "100vh", "background": "#111827"})

# ─────────────────────────────────────────
#  ROUTER
# ─────────────────────────────────────────
@callback(Output("page-content", "children"), Input("url", "pathname"))
def router(pathname):
    if pathname == "/sgwdp":    return sgwdp_full()
    if pathname == "/mme-sr":   return mme_sr_full()
    if pathname == "/mme-data": return mme_data_full()
    if pathname == "/nokia":    return nokia_full()
    return get_tile_layout()

# ─────────────────────────────────────────
#  TILE REFRESH
# ─────────────────────────────────────────
@callback(Output("tile-sgwdp", "figure"),
          [Input("tile-refresh", "n_intervals"),
           Input("sgwdp-tile-compare", "value")])
def _t_sgwdp(_, compare): return tile_fig_sgwdp(compare)

@callback(Output("tile-mme-sr",   "figure"), Input("tile-refresh", "n_intervals"))
def _t_mme_sr(_):   return tile_fig_mme_sr()

@callback(Output("tile-mme-data", "figure"), Input("tile-refresh", "n_intervals"))
def _t_mme_data(_): return tile_fig_mme_data()

@callback(Output("tile-nokia",    "figure"), Input("tile-refresh", "n_intervals"))
def _t_nokia(_):    return tile_fig_nokia()

# ═══════════════════════════════════════════════════════════════
#  SGWDP CLIENTSIDE ALARM CALLBACKS
# ═══════════════════════════════════════════════════════════════
app.clientside_callback(
    """function(v) {
        if (v && v !== '') {
            var a = document.getElementById('sg-audio');
            if (a) { a.load(); a.volume = 1; a.currentTime = 0;
                     a.play().catch(function(e){ alert('Audio blocked: ' + e); }); }
        }
        return '';
    }""",
    Output("sg-audio", "title"),
    Input("sg-alarm-trigger", "children"),
)
app.clientside_callback(
    """function(v) {
        if (v && v !== '') {
            var a = document.getElementById('sg-audio');
            if (a) { a.pause(); a.currentTime = 0; }
        }
        return false;
    }""",
    Output("sg-audio", "autoPlay"),
    Input("sg-stop-trigger", "children"),
)

# ─────────────────────────────────────────
#  SGWDP SERVER CALLBACKS
# ─────────────────────────────────────────
@callback(
    [Output("sg-ports","options"),
     Output("sg-dates","start_date"),
     Output("sg-dates","end_date")],
    Input("sg-interval","n_intervals"),
)
def sg_update_ports(_):
    t  = today_str()
    df = fetch_sgwdp(f"{t} 00:00:00", f"{t} 23:59:59")
    opts = [{"label":"All Ports","value":"All Ports"}]
    if not df.empty:
        opts += [{"label":p,"value":p} for p in sorted(df["SGW_DP"].dropna().unique())]
    return opts, t, t


@callback(
    [Output("sg-chart",         "figure"),
     Output("sg-status",        "children"),
     Output("sg-status",        "className"),
     Output("sg-alarm-state",   "data"),
     Output("sg-alarm-trigger", "children"),
     Output("sg-stop-alarm",    "style")],
    [Input("sg-interval",  "n_intervals"),
     Input("sg-ports",     "value"),
     Input("sg-dates",     "start_date"),
     Input("sg-dates",     "end_date"),
     Input("sg-t0",        "value"),
     Input("sg-t1",        "value"),
     Input("sg-compare",   "value")],
    State("sg-alarm-state","data"),
)
def sg_chart(_, ports, sd, ed, t0, t1, compare, astate):
    if not isinstance(ports, (list,tuple)):
        ports = [ports] if ports else ["All Ports"]
    s, e       = build_bounds(sd, ed, t0, t1)
    df         = fetch_sgwdp(s, e)
    fresh, msg, _ = check_freshness()

    alarm_trigger  = ""
    stop_style     = {"display": "none"}

    if not fresh:
        if not astate.get("triggered") and not astate.get("acknowledged"):
            alarm_trigger = f"PLAY_{datetime.datetime.now().timestamp()}"
        astate["triggered"] = True
        status_cls = "alert alert-danger text-center mb-2 fw-bold"
        stop_style = {"display": "block"}
    else:
        astate["triggered"] = False; astate["acknowledged"] = False
        status_cls = "alert alert-success text-center mb-2"

    fig = go.Figure()
    if df.empty:
        fig.update_layout(template="plotly_dark", title="No Data Available")
        return fig, msg, status_cls, astate, alarm_trigger, stop_style

    want_yday = "yday" in (compare or [])
    want_week = "week" in (compare or [])

    if "All Ports" in ports:
        tot = agg_sgwdp(df)
        for col, nm in [("TOTAL_GBPS","All-Total"),("UP_GBPS","All-Up"),("DOWN_GBPS","All-Down")]:
            fig.add_trace(go.Scatter(x=tot["DATETIME"], y=tot[col],
                                     mode="lines+markers", name=nm))
        if want_yday:
            ys, ye = shift_days(sd,-1), shift_days(ed,-1)
            ydf = fetch_sgwdp(*build_bounds(ys, ye, t0, t1))
            if not ydf.empty:
                y_tot = agg_sgwdp(ydf)
                aln   = merge_asof_tol(tot, y_tot)   # base=today(DATETIME), ref=yday(values)
                if not all_nan(aln):
                    for col, nm in [("TOTAL_GBPS","Yday-Total"),("UP_GBPS","Yday-Up"),("DOWN_GBPS","Yday-Down")]:
                        fig.add_trace(go.Scatter(x=aln["DATETIME"], y=aln[col], mode="lines",
                            line=dict(color=YDAY_COLORS[col], dash="dash"), name=nm))
        if want_week:
            ws, we = shift_days(sd,-7), shift_days(ed,-7)
            wdf = fetch_sgwdp(*build_bounds(ws, we, t0, t1))
            if not wdf.empty:
                w_tot = agg_sgwdp(wdf)
                aln   = merge_asof_tol(tot, w_tot)
                if not all_nan(aln):
                    for col, nm in [("TOTAL_GBPS","Wk-Total"),("UP_GBPS","Wk-Up"),("DOWN_GBPS","Wk-Down")]:
                        fig.add_trace(go.Scatter(x=aln["DATETIME"], y=aln[col], mode="lines",
                            line=dict(color=WEEK_COLORS[col], dash="dot"), name=nm))
    else:
        active = [p for p in ports if p != "All Ports"]
        sub    = df[df["SGW_DP"].isin(active)]
        for port in sorted(sub["SGW_DP"].unique()):
            p = sub[sub["SGW_DP"] == port]
            for col in SGWDP_METRICS:
                fig.add_trace(go.Scatter(x=p["DATETIME"], y=p[col],
                                         mode="lines+markers", name=f"{port}-{col}"))

    fig.update_layout(**_FL, title="SGWDP Traffic Monitor",
                      xaxis_title="Time", yaxis_title="Gbps",
                      legend=dict(orientation="h", y=1.02, font=dict(color="#9ca3af")))
    return fig, msg, status_cls, astate, alarm_trigger, stop_style


@callback(
    [Output("sg-alarm-trigger","children", allow_duplicate=True),
     Output("sg-stop-alarm",   "style",    allow_duplicate=True)],
    Input("sg-test-alarm","n_clicks"),
    prevent_initial_call=True,
)
def sg_test_alarm(n):
    if n:
        return f"TEST_{datetime.datetime.now().timestamp()}", {"display":"block"}
    return "", {"display":"none"}


@callback(
    [Output("sg-stop-trigger",  "children"),
     Output("sg-alarm-state",   "data",  allow_duplicate=True),
     Output("sg-stop-alarm",    "style", allow_duplicate=True)],
    Input("sg-stop-alarm","n_clicks"),
    State("sg-alarm-state","data"),
    prevent_initial_call=True,
)
def sg_stop_alarm(n, astate):
    global _alarm_acked
    if n:
        _alarm_acked = True; astate["acknowledged"] = True
        return f"STOP_{datetime.datetime.now().timestamp()}", astate, {"display":"none"}
    return "", astate, {"display":"none"}


@callback(Output("sg-expand","is_open"), Input("sg-toggle","n_clicks"),
          prevent_initial_call=True)
def sg_toggle(n): return (n or 0) % 2 == 1


@callback(
    [Output("sg-table","data"), Output("sg-download","data")],
    [Input("sg-ports","value"), Input("sg-dates","start_date"),
     Input("sg-dates","end_date"), Input("sg-t0","value"),
     Input("sg-t1","value"), Input("sg-dl-btn","n_clicks")],
)
def sg_table(ports, sd, ed, t0, t1, n):
    if not isinstance(ports,(list,tuple)): ports = [ports] if ports else ["All Ports"]
    df = fetch_sgwdp(*build_bounds(sd, ed, t0, t1))
    if df.empty: return [], None
    specific = [p for p in ports if p != "All Ports"]
    if specific: df = df[df["SGW_DP"].isin(specific)]
    csv = None
    if n:
        buf = io.StringIO(); df.to_csv(buf, index=False)
        csv = {"content": buf.getvalue(), "filename": "sgwdp.csv"}
    return df.to_dict("records"), csv

# ═══════════════════════════════════════════════════════════════
#  MME SUCCESS RATE CALLBACKS
# ═══════════════════════════════════════════════════════════════
@callback(
    [Output("sr-mmes","options"),
     Output("sr-dates","start_date"),
     Output("sr-dates","end_date")],
    Input("sr-interval","n_intervals"),
)
def sr_update_mmes(_):
    t  = today_str()
    df = fetch_mme_sr(f"{t} 00:00:00", f"{t} 23:59:59")
    opts = [{"label":"All MMEs","value":"All MMEs"}]
    if not df.empty:
        opts += [{"label":m,"value":m} for m in sorted(df["MME"].dropna().unique())]
    return opts, t, t


@callback(
    Output("sr-chart","figure"),
    [Input("sr-interval","n_intervals"),
     Input("sr-mmes","value"),
     Input("sr-dates","start_date"), Input("sr-dates","end_date"),
     Input("sr-t0","value"), Input("sr-t1","value"),
     Input("sr-compare","value")],
)
def sr_chart(_, mmes, sd, ed, t0, t1, compare):
    if not isinstance(mmes,(list,tuple)): mmes = [mmes] if mmes else ["All MMEs"]
    s, e = build_bounds(sd, ed, t0, t1)
    df   = fetch_mme_sr(s, e)
    fig  = go.Figure()
    if df.empty:
        fig.update_layout(template="plotly_dark", title="No Data Available")
        return fig

    active = (sorted(df["MME"].unique()) if "All MMEs" in mmes
              else [m for m in mmes if m != "All MMEs"])
    df = df[df["MME"].isin(active)]

    for mme in active:
        sub = df[df["MME"] == mme]
        if sub.empty: continue
        fig.add_trace(go.Scatter(x=sub["DATETIME"], y=sub["SUCCESS_RATE"],
                                 mode="lines+markers", name=mme))

    want_yday = "yday" in (compare or [])
    want_week = "week" in (compare or [])

    if want_yday:
        ys, ye = shift_days(sd,-1), shift_days(ed,-1)
        ydf = fetch_mme_sr(*build_bounds(ys, ye, t0, t1))
        ydf = ydf[ydf["MME"].isin(active)]
        for mme, ov in align_mme_sr(ydf, df).items():
            if ov["OVERLAY_SR"].notna().any():
                fig.add_trace(go.Scatter(x=ov["DATETIME"], y=ov["OVERLAY_SR"],
                    mode="lines", line=dict(dash="dash"), name=f"{mme} (Yday)"))
    if want_week:
        ws, we = shift_days(sd,-7), shift_days(ed,-7)
        wdf = fetch_mme_sr(*build_bounds(ws, we, t0, t1))
        wdf = wdf[wdf["MME"].isin(active)]
        for mme, ov in align_mme_sr(wdf, df).items():
            if ov["OVERLAY_SR"].notna().any():
                fig.add_trace(go.Scatter(x=ov["DATETIME"], y=ov["OVERLAY_SR"],
                    mode="lines", line=dict(dash="dot"), name=f"{mme} (Wk)"))

    fig.update_layout(**_FL, title="MME Success Rate",
                      xaxis_title="Time", yaxis_title="Success Rate (%)",
                      legend=dict(orientation="h", y=1.02, font=dict(color="#9ca3af")))
    return fig


@callback(Output("sr-expand","is_open"), Input("sr-toggle","n_clicks"),
          prevent_initial_call=True)
def sr_toggle(n): return (n or 0) % 2 == 1


@callback(
    [Output("sr-table","data"), Output("sr-download","data")],
    [Input("sr-mmes","value"), Input("sr-dates","start_date"),
     Input("sr-dates","end_date"), Input("sr-t0","value"),
     Input("sr-t1","value"), Input("sr-dl-btn","n_clicks")],
)
def sr_table(mmes, sd, ed, t0, t1, n):
    if not isinstance(mmes,(list,tuple)): mmes = [mmes] if mmes else ["All MMEs"]
    df = fetch_mme_sr(*build_bounds(sd, ed, t0, t1))
    if df.empty: return [], None
    if "All MMEs" not in mmes:
        df = df[df["MME"].isin([m for m in mmes if m != "All MMEs"])]
    out = df[["DATETIME","MME","SUCCESS_RATE","ATTACH","SUCCESS"]].copy()
    csv = None
    if n:
        buf = io.StringIO(); out.to_csv(buf, index=False)
        csv = {"content": buf.getvalue(), "filename": "mme_sr.csv"}
    return out.to_dict("records"), csv

# ═══════════════════════════════════════════════════════════════
#  MME DATA CALLBACKS
# ═══════════════════════════════════════════════════════════════
@callback(
    [Output("md-mme","options"), Output("md-mme","value")],
    Input("md-dates","start_date"),
    State("md-mme","value"),
)
def md_refresh_mmes(sd, current_val):
    opts  = get_mme_options(sd)
    valid = {o["value"] for o in opts}
    value = current_val if current_val in valid else (opts[0]["value"] if opts else None)
    return opts, value


@callback(
    Output("md-table-label","children"),
    [Input("md-dates","start_date"), Input("md-dates","end_date"),
     Input("md-t0","value"), Input("md-t1","value")],
)
def md_table_label(sd, ed, t0, t1):
    tbls = tables_in_range(f"{sd} {ensure_hms(t0)}", f"{ed} {ensure_hms(t1)}")
    return f"Table(s): {', '.join(tbls)}"


@callback(
    Output("md-chart","figure"),
    [Input("md-interval","n_intervals"),
     Input("md-dates","start_date"), Input("md-dates","end_date"),
     Input("md-t0","value"), Input("md-t1","value"),
     Input("md-param","value"), Input("md-mme","value")],
)
def md_chart(_, sd, ed, t0, t1, param, mme):
    s, e = f"{sd} {ensure_hms(t0)}", f"{ed} {ensure_hms(t1)}"
    df   = fetch_mme_data(s, e)
    if mme: df = df[df["MME"] == mme]
    df[param] = pd.to_numeric(df[param], errors="coerce")
    if df.empty:
        fig = px.line(title="No Data Available", template="plotly_dark")
        fig.update_layout(**_FL, height=600); return fig
    s_d = pd.to_datetime(s).strftime("%d-%b-%Y %H:%M:%S")
    e_d = pd.to_datetime(e).strftime("%d-%b-%Y %H:%M:%S")
    fig = px.line(df, x="Time", y=param, markers=True, template="plotly_dark")
    fig.update_layout(
        **_FL,
        title={"text": f"<b>{param} — {mme}</b><br>"
                       f"<span style='font-size:0.8em;color:gray'>{s_d} → {e_d}</span>",
               "x": 0.5, "xanchor": "center"},
        height=600, yaxis=dict(title=param, gridcolor="#374151", color="#6b7280"),
        xaxis=dict(title="Time", gridcolor="#374151", color="#6b7280"),
        showlegend=False, margin=dict(l=40,r=20,t=80,b=40),
    )
    return fig


@callback(
    Output("md-download","data"),
    Input("md-dl-btn","n_clicks"),
    [State("md-dates","start_date"), State("md-dates","end_date"),
     State("md-t0","value"), State("md-t1","value"), State("md-mme","value")],
    prevent_initial_call=True,
)
def md_download(_, sd, ed, t0, t1, mme):
    df = fetch_mme_data(f"{sd} {ensure_hms(t0)}", f"{ed} {ensure_hms(t1)}")
    if mme: df = df[df["MME"] == mme]
    buf = io.StringIO(); df.to_csv(buf, index=False)
    return {"content": buf.getvalue(), "filename": f"mme_{mme}_{sd}_to_{ed}.csv"}

# ═══════════════════════════════════════════════════════════════
#  NOKIA CALLBACKS
# ═══════════════════════════════════════════════════════════════
@callback(
    [Output("nk-chart","figure"), Output("nk-title","children")],
    [Input("nk-interval","n_intervals"),
     Input("nk-ports","value"),
     Input("nk-dates","start_date"), Input("nk-dates","end_date"),
     Input("nk-t0","value"), Input("nk-t1","value"),
     Input("nk-metric","value")],
)
def nk_chart(_, ports, sd, ed, t0, t1, metric):
    label = NOKIA_M_LABEL.get(metric, metric)
    title = f"NOKIA ROUTER — {label}"
    s = f"{sd} {ensure_hms(t0)}"
    e = f"{ed} {ensure_hms(t1)}"
    df = fetch_nokia(s, e)
    if df.empty:
        return px.line(title="No Data Available", template="plotly_dark"), title

    if isinstance(ports, str): ports = [ports]
    combined = (list(set(ALL_LAGS + [p for p in ports if p != "All Ports"]))
                if "All Ports" in ports else ports)

    data = df[df["PORT/LAG"].isin(combined)].copy()
    for col in ["TOTAL_SPEED","TOTAL_VOLUME","TOTAL_IN_SPEED",
                "TOTAL_IN_VOLUME","TOTAL_OUT_SPEED","TOTAL_OUT_VOLUME"]:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    mask = data["PORT/LAG"].isin(VIRTUAL_PORTS)
    data.loc[mask, metric] = data.loc[mask, "TOTAL_IN_SPEED"].values

    fig = px.line(data, x="TIME", y=metric, color="PORT/LAG", markers=True,
                  labels={metric: label, "TIME": "Time"},
                  hover_data={metric: ":.2f"}, template="plotly_dark")
    fig.update_layout(**_FL, yaxis_title=label,
                      legend=dict(orientation="h", y=1.02, x=0,
                                  font=dict(color="#9ca3af")))
    return fig, title


@callback(Output("nk-expand","is_open"), Input("nk-toggle","n_clicks"),
          prevent_initial_call=True)
def nk_toggle(n): return (n or 0) % 2 == 1


@callback(
    [Output("nk-table","data"), Output("nk-download","data")],
    [Input("nk-ports","value"), Input("nk-dates","start_date"),
     Input("nk-dates","end_date"), Input("nk-t0","value"),
     Input("nk-t1","value"), Input("nk-dl-btn","n_clicks")],
)
def nk_table(ports, sd, ed, t0, t1, n):
    s = f"{sd} {ensure_hms(t0)}"; e = f"{ed} {ensure_hms(t1)}"
    df = fetch_nokia(s, e)
    if isinstance(ports, str): ports = [ports]
    if "All Ports" in ports: df = df[df["PORT/LAG"].isin(ALL_LAGS)]
    else:                     df = df[df["PORT/LAG"].isin(ports)]
    csv = None
    if n:
        buf = io.StringIO(); df.to_csv(buf, index=False)
        csv = {"content": buf.getvalue(), "filename": "nokia.csv"}
    return df.to_dict("records"), csv

# ─────────────────────────────────────────
#  RUN
# ─────────────────────────────────────────
if __name__ == "__main__":
    logger.info("Starting Unified Dashboard on port 8800")
    app.run(port=8800, host="10.135.9.60", debug=False)
