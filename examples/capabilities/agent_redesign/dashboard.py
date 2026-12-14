# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: dashboard.py
"""Builds a self-contained HTML dashboard from run_case.py results.

Usage:
    python dashboard.py example_case                 # results/         -> example_case/dashboard.html
    python dashboard.py example_case --planner       # results_planner/ -> example_case/dashboard_planner.html
    python dashboard.py example_case --results NAME  # NAME/            -> example_case/dashboard_<NAME>.html

The page embeds plotly.js and the data, so it opens offline in any browser.
Sections:
    - Summary tiles: energy, peak load vs. capacity, average price,
      congestion, customer comfort, EV departure targets, bills.
    - Market: retail price (RT and DA), substation load by end use against
      capacity, and market-cleared vs. measured load.
    - House detail (selectable): indoor temperature with comfort band and
      setpoints, HVAC power, EV state of charge, EV charging power.
Every chart has a data table (hourly averages) underneath.
"""
import argparse
import html
import json
from pathlib import Path

import pandas as pd
from plotly.offline import get_plotlyjs

from tesp_support.agent_redesign.ev_agent_stub import EVDefinition


def _fmt(x, digits):
    return "" if pd.isna(x) else f"{x:,.{digits}f}"


def _table(df: pd.DataFrame, formats: dict) -> str:
    """HTML table with the given column formats {column: (header, digits)}."""
    head = "".join(f"<th>{html.escape(h)}</th>" for h, _ in formats.values())
    rows = []
    for _, r in df.iterrows():
        cells = []
        for col, (_, digits) in formats.items():
            v = r[col]
            cells.append(f"<td>{v:%a %H:%M}</td>" if digits is None else f"<td>{_fmt(v, digits)}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def _spans(times: pd.Series, flags: pd.Series, step: pd.Timedelta) -> list[list[str]]:
    """Merges consecutive flagged intervals into [start, end] spans (ISO strings)."""
    spans, start = [], None
    for t, f in zip(times, flags):
        if f and start is None:
            start = t
        elif not f and start is not None:
            spans.append([start.isoformat(), t.isoformat()])
            start = None
    if start is not None:
        spans.append([start.isoformat(), (times.iloc[-1] + step).isoformat()])
    return spans

def _as_bool(s: pd.Series) -> pd.Series:
    """Parse a CSV boolean column that may have blanks (houses without an EV).

    With blanks, read_csv returns object dtype: there ~True == -2 and
    astype(bool) turns NaN into True, so parse each value explicitly.
    """
    def parse(v):
        if isinstance(v, str):
            return v.strip().lower() == "true"
        return False if pd.isna(v) else bool(v)
    return s.map(parse).astype(bool)


def _clean(s: pd.Series, digits: int) -> list:
    """Rounded values as a JSON-ready list, with NaN written as null."""
    return [None if pd.isna(v) else float(v) for v in s.round(digits)]

def build_dashboard(case_dir: Path, results: str = "results") -> Path:
    """Build the dashboard for one run of a case.

    Args:
        case_dir: Case folder written by prepare_case.py.
        results: Results subfolder written by run_case.py, e.g. "results"
            or "results_planner".
    """
    res = case_dir / results
    if not (res / "summary.json").is_file():
        hint = " --planner" if results == "results_planner" else ""
        raise FileNotFoundError(f"No results in {res}; run: python run_case.py {case_dir}{hint}")
    cfg = json.loads((case_dir / "case_config.json").read_text())
    summary = json.loads((res / "summary.json").read_text())
    m = pd.read_csv(res / "rt_market.csv", parse_dates=["time"])
    d = pd.read_csv(res / "rt_devices.csv", parse_dates=["time"])
    bills = pd.read_csv(res / "bills.csv")
    step = m.time.iloc[1] - m.time.iloc[0]
    step_h = step.total_seconds() / 3600.0
    capacity = summary["capacity_kw"]

    # ---- summary tiles
    energy_kwh = (m.measured_kw * step_h).sum()
    peak = m.measured_kw.max()
    avg_price = (m.price * m.measured_kw).sum() / m.measured_kw.sum()
    congested = int((m.clear_type == "CONGESTED").sum())
    in_band = ((d.indoor_temp_f >= d.comfort_low_f - 1e-6) & (d.indoor_temp_f <= d.comfort_high_f + 1e-6)).mean()
    ev_defs = {n: EVDefinition.config(h["ev"]) for n, h in cfg["houses"].items()
               if h.get("ev") is not None}
    departures, met = 0, 0
    for name, g in d.groupby("house"):
        if name not in ev_defs:
            continue
        g = g.reset_index(drop=True)
        ev_def = ev_defs[name]
        target = ev_def.departure_target_kwh / ev_def.capacity_kwh
        plugged = _as_bool(g.ev_plugged)
        for i in g.index[plugged & ~plugged.shift(-1, fill_value=True)]:
            departures += 1
            met += g.ev_soc[i] >= target - 1e-3
    tiles = [
        ("Energy delivered", f"{energy_kwh:,.0f}", "kWh", f"{len(cfg['houses'])} houses, "
         f"{(m.time.iloc[-1] + step - m.time.iloc[0]).total_seconds() / 3600:.0f} h", None),
        ("Peak load", f"{peak:,.1f}", "kW", f"capacity {capacity:,.1f} kW",
         ("serious", "Above capacity") if peak > capacity else ("good", "Within capacity")),
        ("Average retail price", f"{avg_price:.3f}", "$/kWh", "energy-weighted", None),
        ("Congested intervals", f"{congested}", f"of {len(m)}", f"{congested / len(m):.0%} of RT intervals",
         ("serious", "Congestion occurred") if congested else ("good", "No congestion")),
        ("Time inside comfort band", f"{in_band:.0%}", "", "all houses, RT intervals", None),
        ("EV departure targets met", f"{met}", f"of {departures}",
         f"{len(ev_defs)} of {len(cfg['houses'])} houses have an EV", None),
        ("Customer bills", f"${bills.bill_usd.sum():,.2f}", "", f"${bills.bill_usd.mean():,.2f} per house", None),
    ]
    icons = {"serious": "&#9650;", "good": "&#10003;"}
    tile_html = "".join(
        f'<div class="tile"><div class="tile-label">{html.escape(label)}</div>'
        f'<div class="tile-value">{html.escape(value)}<span class="tile-unit">{html.escape(unit)}</span></div>'
        f'<div class="tile-note">{html.escape(note)}</div>'
        + (f'<div class="status status-{s[0]}"><span aria-hidden="true">{icons[s[0]]}</span> {s[1]}</div>' if s else "")
        + "</div>" for label, value, unit, note, s in tiles)

    # ---- data for the charts
    iso = [t.isoformat() for t in m.time]
    market = {
        "time": iso,
        "end": (m.time.iloc[-1] + step).isoformat(),
        "price": m.price.round(5).tolist(),
        "da_price": m.da_price.round(5).tolist(),
        "cleared": m.cleared_kw.round(3).tolist(),
        "measured": m.measured_kw.round(3).tolist(),
        "hvac": m.hvac_actual_kw.round(3).tolist(),
        "ev": m.ev_actual_kw.round(3).tolist(),
        "other": m.other_actual_kw.round(3).tolist(),
        "capacity": capacity,
        "congested": _spans(m.time, m.clear_type == "CONGESTED", step),
    }
    houses = {}
    for name, g in d.groupby("house"):
        has_ev = name in ev_defs
        houses[name] = {
            "has_ev": has_ev,
            "time": [t.isoformat() for t in g.time],
            "indoor": g.indoor_temp_f.round(2).tolist(),
            "setpoint": g.cooling_setpoint_f.round(2).tolist(),
            "customer": g.customer_cooling_setpoint_f.round(2).tolist(),
            "band_low": g.comfort_low_f.round(2).tolist(),
            "band_high": g.comfort_high_f.round(2).tolist(),
            "hvac_cleared": g.hvac_cleared_kw.round(3).tolist(),
            "hvac_actual": g.hvac_actual_kw.round(3).tolist(),
            "soc": _clean(100 * g.ev_soc, 2),
            "ev_cleared": _clean(g.ev_cleared_kw, 3),
            "ev_actual": _clean(g.ev_actual_kw, 3),
            "ev_baseline": _clean(g.ev_baseline_kw, 3) if "ev_baseline_kw" in g else [],
            "plugged": _spans(g.time, _as_bool(g.ev_plugged), step) if has_ev else [],
        }

    # ---- table views (hourly averages)
    mh = m.set_index("time").resample("1h").agg(
        {"price": "mean", "da_price": "mean", "cleared_kw": "mean", "measured_kw": "mean",
         "hvac_actual_kw": "mean", "ev_actual_kw": "mean", "other_actual_kw": "mean",
         "clear_type": lambda s: int((s == "CONGESTED").sum())}).reset_index()
    tables = {
        "price": _table(mh, {"time": ("Hour", None), "price": ("RT price ($/kWh)", 4),
                             "da_price": ("DA price ($/kWh)", 4), "clear_type": ("Congested intervals", 0)}),
        "load": _table(mh, {"time": ("Hour", None), "hvac_actual_kw": ("HVAC (kW)", 2),
                            "ev_actual_kw": ("EV (kW)", 2), "other_actual_kw": ("Other (kW)", 2),
                            "measured_kw": ("Total (kW)", 2)}),
        "track": _table(mh, {"time": ("Hour", None), "cleared_kw": ("Cleared (kW)", 2),
                             "measured_kw": ("Measured (kW)", 2)}),
    }
    house_tables = {}
    for name, g in d.groupby("house"):
        gh = g.set_index("time").resample("1h").agg(
            {"indoor_temp_f": "mean", "cooling_setpoint_f": "mean", "customer_cooling_setpoint_f": "mean",
             "hvac_cleared_kw": "mean", "hvac_actual_kw": "mean", "ev_soc": "last",
             "ev_cleared_kw": "mean", "ev_actual_kw": "mean"}).reset_index()
        gh["ev_soc"] *= 100
        house_tables[name] = {
            "temp": _table(gh, {"time": ("Hour", None), "indoor_temp_f": ("Indoor (°F)", 2),
                                "cooling_setpoint_f": ("Setpoint written (°F)", 2),
                                "customer_cooling_setpoint_f": ("Customer setpoint (°F)", 1)}),
            "hvac": _table(gh, {"time": ("Hour", None), "hvac_cleared_kw": ("Cleared (kW)", 2),
                                "hvac_actual_kw": ("Actual (kW)", 2)}),
            "soc": _table(gh, {"time": ("Hour", None), "ev_soc": ("State of charge at hour end (%)", 1)}),
            "ev": _table(gh, {"time": ("Hour", None), "ev_cleared_kw": ("Cleared (kW)", 2),
                              "ev_actual_kw": ("Actual (kW)", 2)}),
        }
        if name not in ev_defs:
          no_ev = "<p>No EV at this house.</p>"
          house_tables[name]["soc"] = house_tables[name]["ev"] = no_ev

    options = "".join(
        f'<option value="{n}">{n.replace("_", " ").title()}{"" if n in ev_defs else " (no EV)"}</option>'
        for n in houses)
    pricing = ("transformer aging ({})".format(summary["transformer_pricing"]) if summary["transformer_degradation"]
               else f"congestion ramp {summary['congestion_price']} $/kWh per kW")
    meta = (f"{summary['start']} to {summary['end']} &middot; {summary['houses']} houses with participating "
            f"HVAC, {len(ev_defs)} with a participating EV &middot; capacity {capacity:,.1f} kW "
            f"&middot; network adder: {pricing}")

    run_label = "" if results == "results" else f" ({results.removeprefix('results_')})"
    page = (TEMPLATE
            .replace("__TITLE__", html.escape(f"Transactive DSO example: {summary['case_name']}{run_label}"))
            .replace("__META__", meta)
            .replace("__TILES__", tile_html)
            .replace("__OPTIONS__", options)
            .replace("__TABLE_PRICE__", tables["price"])
            .replace("__TABLE_LOAD__", tables["load"])
            .replace("__TABLE_TRACK__", tables["track"])
            .replace("__DATA__", json.dumps({"market": market, "houses": houses, "houseTables": house_tables}))
            .replace("__PLOTLYJS__", get_plotlyjs()))
    out = case_dir / ("dashboard.html" if results == "results"
                      else f"dashboard_{results.removeprefix('results_')}.html")
    out.write_text(page, encoding="utf-8")
    print(f"Wrote {out}")
    return out


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
.viz-root {
  color-scheme: light;
  --page: #f9f9f7; --surface-1: #fcfcfb;
  --text-primary: #0b0b0b; --text-secondary: #52514e; --muted: #898781;
  --grid: #e1e0d9; --baseline: #c3c2b7; --border: rgba(11,11,11,0.10);
  --band: #e9e8e3;
  --series-1: #2a78d6; --series-2: #eb6834; --series-3: #1baf7a;
  --status-good: #0ca30c; --status-serious: #ec835a; --good-text: #006300;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) .viz-root {
    color-scheme: dark;
    --page: #0d0d0d; --surface-1: #1a1a19;
    --text-primary: #f0efec; --text-secondary: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --baseline: #383835; --border: rgba(255,255,255,0.10);
    --band: #2e2e2b;
    --series-1: #3987e5; --series-2: #d95926; --series-3: #199e70;
    --good-text: #0ca30c;
  }
}
:root[data-theme="dark"] .viz-root {
  color-scheme: dark;
  --page: #0d0d0d; --surface-1: #1a1a19;
  --text-primary: #f0efec; --text-secondary: #c3c2b7; --muted: #898781;
  --grid: #2c2c2a; --baseline: #383835; --border: rgba(255,255,255,0.10);
  --band: #2e2e2b;
  --series-1: #3987e5; --series-2: #d95926; --series-3: #199e70;
  --good-text: #0ca30c;
}
* { box-sizing: border-box; }
body { margin: 0; }
.viz-root {
  background: var(--page); color: var(--text-primary); min-height: 100vh;
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; padding: 24px 32px 48px;
}
header { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; }
h1 { font-size: 20px; font-weight: 600; margin: 0 0 4px; }
h2 { font-size: 16px; font-weight: 600; margin: 32px 0 12px; }
.meta { color: var(--text-secondary); font-size: 13px; }
button, select {
  font: inherit; color: var(--text-primary); background: var(--surface-1);
  border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; cursor: pointer;
}
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 12px; margin-top: 20px; }
.tile, .card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px; }
.tile { padding: 14px 16px; }
.tile-label { color: var(--text-secondary); font-size: 12px; }
.tile-value { font-size: 26px; font-weight: 600; margin-top: 2px; }
.tile-unit { font-size: 13px; font-weight: 400; color: var(--text-secondary); margin-left: 4px; }
.tile-note { color: var(--muted); font-size: 12px; }
.status { font-size: 12px; margin-top: 6px; color: var(--text-secondary); }
.status-serious span { color: var(--status-serious); }
.status-good span { color: var(--status-good); }
.filters { display: flex; gap: 12px; align-items: center; margin-bottom: 12px; color: var(--text-secondary); }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(520px, 1fr)); gap: 16px; }
.card { padding: 14px 16px 8px; }
.card h3 { font-size: 14px; font-weight: 600; margin: 0; }
.card .sub { color: var(--text-secondary); font-size: 12px; margin: 2px 0 0; }
.key { display: inline-flex; align-items: center; gap: 6px; margin-right: 12px; }
.swatch { width: 12px; height: 12px; border-radius: 3px; display: inline-block; }
.chart { height: 300px; }
details { margin: 4px 0 6px; color: var(--text-secondary); font-size: 12px; }
summary { cursor: pointer; padding: 4px 0; }
.table-wrap { max-height: 260px; overflow: auto; margin-top: 6px; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
th, td { text-align: right; padding: 3px 8px; border-bottom: 1px solid var(--grid); color: var(--text-primary); }
th { position: sticky; top: 0; background: var(--surface-1); color: var(--text-secondary); font-weight: 600; }
th:first-child, td:first-child { text-align: left; }
</style>
</head>
<body>
<div class="viz-root">
<header>
  <div><h1>__TITLE__</h1><div class="meta">__META__</div></div>
  <button id="theme" type="button" aria-label="Toggle dark theme">Dark theme</button>
</header>

<section class="tiles" aria-label="Summary">__TILES__</section>

<h2>Market</h2>
<div class="grid">
  <div class="card">
    <h3>Retail price</h3>
    <p class="sub">RT cleared price every 5 minutes and the DA price for the current hour.
      <span class="key"><span class="swatch" style="background: var(--status-serious); opacity: .35"></span>&#9650; Congested interval</span></p>
    <div id="c-price" class="chart" role="img" aria-label="Retail price over time"></div>
    <details><summary>Data table (hourly)</summary><div class="table-wrap">__TABLE_PRICE__</div></details>
  </div>
  <div class="card">
    <h3>Substation load by end use</h3>
    <p class="sub">Measured average power each RT interval, stacked, against substation capacity.</p>
    <div id="c-load" class="chart" role="img" aria-label="Substation load by end use"></div>
    <details><summary>Data table (hourly)</summary><div class="table-wrap">__TABLE_LOAD__</div></details>
  </div>
  <div class="card">
    <h3>Market-cleared vs. measured load</h3>
    <p class="sub">What the retail market cleared and what the devices then drew.</p>
    <div id="c-track" class="chart" role="img" aria-label="Cleared versus measured load"></div>
    <details><summary>Data table (hourly)</summary><div class="table-wrap">__TABLE_TRACK__</div></details>
  </div>
</div>

<h2>House detail</h2>
<div class="filters"><label for="house">House</label><select id="house">__OPTIONS__</select></div>
<div class="grid">
  <div class="card">
    <h3>Indoor temperature</h3>
    <p class="sub">Shaded: the customer's comfort band.</p>
    <div id="c-temp" class="chart" role="img" aria-label="Indoor temperature and setpoints"></div>
    <details><summary>Data table (hourly)</summary><div class="table-wrap" id="t-temp"></div></details>
  </div>
  <div class="card">
    <h3>HVAC power</h3>
    <p class="sub">Cleared average power and what the stub house drew.</p>
    <div id="c-hvac" class="chart" role="img" aria-label="HVAC power"></div>
    <details><summary>Data table (hourly)</summary><div class="table-wrap" id="t-hvac"></div></details>
  </div>
  <div class="card">
    <h3>EV state of charge</h3>
    <p class="sub">Shaded: plugged in at home.</p>
    <div id="c-soc" class="chart" role="img" aria-label="EV state of charge"></div>
    <details><summary>Data table (hourly)</summary><div class="table-wrap" id="t-soc"></div></details>
  </div>
  <div class="card">
    <h3>EV charging power</h3>
    <p class="sub">Cleared average power and what the stub vehicle drew.</p>
    <div id="c-ev" class="chart" role="img" aria-label="EV charging power"></div>
    <details><summary>Data table (hourly)</summary><div class="table-wrap" id="t-ev"></div></details>
  </div>
</div>
</div>

<script>__PLOTLYJS__</script>
<script>
const DATA = __DATA__;
const root = document.querySelector('.viz-root');
const css = name => getComputedStyle(root).getPropertyValue(name).trim();
const CONFIG = {displayModeBar: false, responsive: true};

function alpha(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16 & 255}, ${n >> 8 & 255}, ${n & 255}, ${a})`;
}

function baseLayout(yTitle, extra = {}) {
  const axis = {
    gridcolor: css('--grid'), gridwidth: 1, linecolor: css('--baseline'), linewidth: 1,
    zeroline: false, tickfont: {color: css('--muted'), size: 11}, ticks: '', showline: true,
  };
  return Object.assign({
    paper_bgcolor: css('--surface-1'), plot_bgcolor: css('--surface-1'),
    font: {family: 'system-ui, -apple-system, "Segoe UI", sans-serif', color: css('--text-secondary'), size: 12},
    margin: {l: 52, r: 96, t: 30, b: 34},
    hovermode: 'x unified',
    hoverlabel: {bgcolor: css('--surface-1'), bordercolor: css('--border'), font: {color: css('--text-primary')}},
    legend: {orientation: 'h', x: 0, y: 1.13, font: {color: css('--text-secondary')}},
    xaxis: Object.assign({}, axis, {type: 'date', tickformat: '%a %H:%M', showspikes: true, spikemode: 'across',
                                     spikethickness: 1, spikecolor: css('--muted'), spikedash: 'solid'}),
    yaxis: Object.assign({}, axis, {title: {text: yTitle, font: {size: 11, color: css('--muted')}}}),
    shapes: [], annotations: [],
  }, extra);
}

function line(name, x, y, color, opts = {}) {
  return Object.assign({type: 'scatter', mode: 'lines', name, x, y,
                        line: {color, width: 2, shape: opts.shape || 'linear'},
                        hovertemplate: `%{y:${opts.fmt || '.2f'}} ${opts.unit || ''}<extra>${name}</extra>`}, opts.extra || {});
}

function ok(x) { return x !== null && !Number.isNaN(x); }
function last(arr) { for (let i = arr.length - 1; i >= 0; i--) if (ok(arr[i])) return arr[i]; return null; }
function extent(...arrs) {
  const v = arrs.flat().filter(ok);
  return v.length ? [Math.min(...v), Math.max(...v)] : [0, 1];
}

function noData(id, yTitle, message) {
  const L = baseLayout(yTitle);
  L.xaxis.visible = false;
  L.yaxis.visible = false;
  L.annotations.push({xref: 'paper', yref: 'paper', x: 0.5, y: 0.5, text: message, showarrow: false,
                      font: {size: 13, color: css('--muted')}});
  Plotly.react(id, [], L, CONFIG);
}

// Direct end labels in text ink, nudged apart when they would collide.
function endLabels(layout, items, yRange) {
  const sorted = items.slice().sort((a, b) => a.y - b.y);
  const span = (yRange[1] - yRange[0]) || 1;
  let lastY = -Infinity, shift = 0;
  sorted.forEach(it => {
    shift = (it.y - lastY) / span < 0.08 ? shift + 14 : 0;
    lastY = it.y;
    layout.annotations.push({x: it.x, y: it.y, xref: 'x', yref: 'y', text: it.text, showarrow: false,
                             xanchor: 'left', xshift: 6, yshift: shift, font: {size: 11, color: css('--text-secondary')}});
  });
}

function bands(layout, spans, color) {
  spans.forEach(([x0, x1]) => layout.shapes.push({type: 'rect', xref: 'x', yref: 'paper', x0, x1, y0: 0, y1: 1,
                                                  fillcolor: color, line: {width: 0}, layer: 'below'}));
}

function renderMarket() {
  const M = DATA.market, t = M.time, end = M.end;
  const s1 = css('--series-1'), s2 = css('--series-2'), s3 = css('--series-3');

  // price
  let L = baseLayout('$/kWh');
  bands(L, M.congested, alpha(css('--status-serious'), 0.18));
  endLabels(L, [{x: end, y: last(M.price), text: 'RT price'}, {x: end, y: last(M.da_price), text: 'DA price'}],
            extent(M.price, M.da_price));
  Plotly.react('c-price', [
    line('RT cleared price', t, M.price, s1, {shape: 'hv', fmt: '.4f', unit: '$/kWh'}),
    line('DA price (current hour)', t, M.da_price, s2, {shape: 'hv', fmt: '.4f', unit: '$/kWh'}),
  ], L, CONFIG);

  // load by end use (stacked) + capacity threshold
  L = baseLayout('kW');
  const surface = css('--surface-1');
  const area = (name, y, color) => ({type: 'scatter', mode: 'lines', name, x: t, y, stackgroup: 'load',
    line: {color: surface, width: 1.5, shape: 'hv'}, fillcolor: color,
    hovertemplate: `%{y:.1f} kW<extra>${name}</extra>`});
  const total = M.hvac.map((v, i) => v + M.ev[i] + M.other[i]);
  L.shapes.push({type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: M.capacity, y1: M.capacity,
                 line: {color: css('--text-secondary'), width: 1.5, dash: 'dash'}});
  L.annotations.push({xref: 'paper', x: 1, y: M.capacity, yref: 'y', xanchor: 'left', xshift: 6, showarrow: false,
                      text: `Capacity ${M.capacity.toFixed(1)} kW`, font: {size: 11, color: css('--text-secondary')}});
  L.yaxis.range = [0, Math.max(...total, M.capacity) * 1.08];
  Plotly.react('c-load', [area('Other load', M.other, s3), area('HVAC', M.hvac, s1), area('EV', M.ev, s2)], L, CONFIG);

  // cleared vs measured
  L = baseLayout('kW');
  endLabels(L, [{x: end, y: last(M.cleared), text: 'Cleared'}, {x: end, y: last(M.measured), text: 'Measured'}],
            extent(M.cleared, M.measured));
  Plotly.react('c-track', [
    line('Market cleared', t, M.cleared, s1, {shape: 'hv', fmt: '.1f', unit: 'kW'}),
    line('Measured', t, M.measured, s2, {shape: 'hv', fmt: '.1f', unit: 'kW'}),
  ], L, CONFIG);
}

function renderHouse() {
  const name = document.getElementById('house').value;
  const H = DATA.houses[name], t = H.time, end = DATA.market.end;
  const s1 = css('--series-1'), s2 = css('--series-2');

  // temperature: comfort band (neutral fill), indoor temp, written setpoint, customer setpoint (reference)
  let L = baseLayout('°F');
  const band = [
    {type: 'scatter', mode: 'lines', x: t, y: H.band_low, line: {width: 0, shape: 'hv'}, hoverinfo: 'skip', showlegend: false},
    {type: 'scatter', mode: 'lines', name: 'Comfort band', x: t, y: H.band_high, fill: 'tonexty',
     fillcolor: css('--band'), line: {width: 0, shape: 'hv'}, hovertemplate: '%{y:.1f} °F<extra>Band top</extra>'},
  ];
  endLabels(L, [{x: end, y: last(H.indoor), text: 'Indoor'}, {x: end, y: last(H.setpoint), text: 'Setpoint'}],
            extent(H.band_low, H.band_high));
  Plotly.react('c-temp', band.concat([
    line('Customer setpoint', t, H.customer, css('--muted'), {shape: 'hv', fmt: '.1f', unit: '°F',
         extra: {line: {color: css('--muted'), width: 1.5, dash: 'dot', shape: 'hv'}}}),
    line('Indoor air', t, H.indoor, s1, {fmt: '.2f', unit: '°F'}),
    line('Setpoint written', t, H.setpoint, s2, {shape: 'hv', fmt: '.2f', unit: '°F'}),
  ]), L, CONFIG);

  // HVAC power
  L = baseLayout('kW');
  endLabels(L, [{x: end, y: last(H.hvac_cleared), text: 'Cleared'}, {x: end, y: last(H.hvac_actual), text: 'Actual'}],
            extent(H.hvac_cleared, H.hvac_actual));
  Plotly.react('c-hvac', [
    line('Cleared', t, H.hvac_cleared, s1, {shape: 'hv', fmt: '.2f', unit: 'kW'}),
    line('Actual', t, H.hvac_actual, s2, {shape: 'hv', fmt: '.2f', unit: 'kW'}),
  ], L, CONFIG);

  // EV charts, or placeholders for houses without an EV
  if (H.has_ev) {
    L = baseLayout('%');
    bands(L, H.plugged, css('--band'));
    L.yaxis.range = [0, 100];
    Plotly.react('c-soc', [line('State of charge', t, H.soc, s1, {fmt: '.1f', unit: '%'})], L, CONFIG);

    L = baseLayout('kW');
    endLabels(L, [{x: end, y: last(H.ev_cleared), text: 'Cleared'}, {x: end, y: last(H.ev_actual), text: 'Actual'}],
              extent(H.ev_cleared, H.ev_actual));
    bands(L, H.plugged, css('--band'));
    Plotly.react('c-ev', [
      line('Uncontrolled baseline', t, H.ev_baseline, css('--muted'), {shape: 'hv', fmt: '.2f', unit: 'kW',
           extra: {line: {color: css('--muted'), width: 1.5, dash: 'dot', shape: 'hv'}}}),
      line('Cleared', t, H.ev_cleared, s1, {shape: 'hv', fmt: '.2f', unit: 'kW'}),
      line('Actual', t, H.ev_actual, s2, {shape: 'hv', fmt: '.2f', unit: 'kW'}),
    ], L, CONFIG);
  } else {
    noData('c-soc', '%', 'No EV at this house');
    noData('c-ev', 'kW', 'No EV at this house');
  }

  const T = DATA.houseTables[name];
  ['temp', 'hvac', 'soc', 'ev'].forEach(k => document.getElementById('t-' + k).innerHTML = T[k]);
}

function isDark() {
  const set = document.documentElement.dataset.theme;
  return set ? set === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
}
function renderAll() {
  document.getElementById('theme').textContent = isDark() ? 'Light theme' : 'Dark theme';
  renderMarket();
  renderHouse();
}
document.getElementById('theme').addEventListener('click', () => {
  document.documentElement.dataset.theme = isDark() ? 'light' : 'dark';
  renderAll();
});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', renderAll);
document.getElementById('house').addEventListener('change', renderHouse);
renderAll();
</script>
</body>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description="Build the HTML dashboard for a case run by run_case.py")
    parser.add_argument("case", nargs="?", default="example_case", help="case folder")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--planner", action="store_true",
                       help="use results_planner/ (from run_case.py --planner)")
    which.add_argument("--results", help="results subfolder inside the case folder, e.g. results_planner")
    args = parser.parse_args()
    results = args.results or ("results_planner" if args.planner else "results")
    build_dashboard(Path(args.case), results)

if __name__ == "__main__":
    main()
