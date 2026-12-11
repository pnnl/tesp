"""
=============================================================================
DSO Price-Responsive Demand vs. Block Purchase Baselines -- Weekly Plots
=============================================================================

WHAT THIS SCRIPT DOES
---------------------
For each DSO (substation) in DSO_LIST, plots total customer demand against
four block-purchase baseline designs (time-varying, monthly / seasonal /
yearly tariff class) over two 13-day windows: the week containing the annual
peak load and the week containing the annual minimum load, each padded by
+/-3 days.

Per DSO, three images are produced: two figures with NO title and NO in-plot
legend (sized for publication / slides), plus a separate legend strip so it
can be placed once beside a figure pair.

PATHS
-----
All locations are derived from this file's own position on disk, so the repo
can be moved or cloned anywhere without editing paths:

    <PROJECT_ROOT>/                         e.g. C:\\Rate Ananlysis Work\\Sub
      tesp/examples/analysis/dsot/code/<this file>
      Rates_Scenario/Subscription/post/     <- demand       (DEMAND_ROOT)
      Rates_Scenario/flat-rate/post/        <- baselines    (BASE_ROOT)
      Rates_Scenario/Subscription/plot/     <- figures      (PLOT_ROOT)

Set the RATES_SCENARIO_DIR environment variable to override the location of
the Rates_Scenario tree (e.g. when simulation data sits on another drive).

Paths are resolved from __file__ rather than left as literal relative strings
because other scripts in this project call os.chdir() mid-run; anchoring to
the script file keeps resolution independent of the working directory.

DATA SOURCES
------------
  demand   : DEMAND_ROOT/{month_folder}/Substation_{dso}/
                 Substation_{dso}_demand_by_meter.h5            (key="demand")
  baselines: BASE_ROOT/{month_folder}/Substation_{dso}/
                 Substation_{dso}_baseline_demand_by_meter.h5
                 ..._baseline_demand_by_meter_monthly_tariff_class.h5
                 ..._baseline_demand_by_meter_seasonal_tariff_class.h5
                 ..._baseline_demand_by_meter_yearly_tariff_class.h5

Baseline suffixes are declared once in BASELINE_SUFFIXES and match the
CaseSpec.suffix values emitted by the baseline-generation script, so adding a
design (e.g. monthly_weekday_weekend_tariff_class) is a one-line change.

Each file is a meter-by-time frame; it is summed across meters (axis=1),
scaled by the DSO's scaling factor, and optionally converted kW -> MW.

The monthly H5 files live at the month level under DEMAND_ROOT / BASE_ROOT and
are shared across the multiplier / tariff sweep, so no mult*_*_fixed* case
folder is needed to locate the plotted data.

SCALING
-------
SCALING_FACTORS maps DSO number -> scaling factor, falling back to
DEFAULT_SCALING_FACTOR when a DSO is absent. These should match
DSOmetadata['DSO_n']['scaling_factor']. Leaving the dict empty plots every
DSO unscaled, in which case the MW values will not agree with
DSO_load_stats.csv.

EVENT (PEAK / TROUGH) SELECTION
-------------------------------
EVENT_SOURCE selects where the peak and trough timestamps come from:

  "stats_csv" (default)
      Reads the 'Max Index' / 'Min Index' rows from DSO_load_stats.csv,
      column STATS_COLUMN (default 'Substation'). Statistics are rows in
      that file and load categories are columns. This is total substation
      load -- it includes distribution losses and the bulk industrial load.

  "demand"
      Uses idxmax() / idxmin() on the plotted billing-meter sum. Requires no
      CSV and works for any DSO, but is a DIFFERENT quantity than above.

  "stats_csv_then_demand"
      Tries the CSV and silently falls back to "demand" per DSO when the file
      or a required row/column is missing. Useful for multi-DSO runs, since
      DSO_load_stats.csv has no DSO dimension (see CAVEATS).

The two sources agree at peak but can disagree at trough: at minimum load the
flat industrial block dominates proportionally more, so the substation minimum
and the meter-sum minimum can fall in different weeks. For DSO 1 the CSV gives
a trough of 2016-04-25 01:50 (window starts 04-22) whereas the meter sum gives
2016-04-11 (window starts 04-08).

Once an event timestamp is known, the window is Monday-aligned:

    event_day  = event_ts.floor("D")
    week_start = event_day - event_day.weekday() days      (Monday 00:00)
    start_time = week_start - 3 days
    end_time   = week_start + 10 days                      (13-day span)

Because of this alignment, two candidate timestamps must differ by enough to
cross a week boundary before the figure changes at all.

The month folder is inferred from the event timestamp's month. If a window
straddles a month boundary the slice simply returns the rows that exist, so
the plotted span may be shorter than 13 days (the April trough window is one
such case).

OUTPUT
------
  Rates_Scenario/Subscription/plot/price_demand/
      DSO_{dso}_MAX_LOAD_{start:%Y%m%d}_to_{end:%Y%m%d}.png
      DSO_{dso}_MIN_LOAD_{start:%Y%m%d}_to_{end:%Y%m%d}.png
      DSO_{dso}_legend.png

All DSOs share this one folder; filenames are prefixed with DSO_{dso}_ so they
do not collide.

CAVEATS
-------
* DSO_load_stats.csv has no DSO dimension -- its columns are load categories.
  One file therefore describes a single DSO, namely whichever dso_range the
  postprocessing run used. If that was [1], the stats route cannot supply
  events for other DSOs; use "stats_csv_then_demand" or re-run
  postprocessing with the full range.
* Representative-value baselines (monthly / seasonal / yearly) are constant
  within their temporal bucket, so they correctly render as flat horizontal
  lines over a 13-day window.

ERROR HANDLING
--------------
Missing baseline files are reported and skipped. A figure is skipped when the
demand file is absent, or when the demand slice or every baseline slice comes
back empty. Each DSO is wrapped in its own try/except, so one failure does not
abort the remaining DSOs; a summary of which DSOs produced output is printed
at the end.

Legend handles are rebuilt per DSO, so artists from one DSO never leak into
another DSO's legend image.
=============================================================================
"""

import os
from datetime import timedelta
from pathlib import Path

import pandas as pd
import matplotlib.pyplot as plt

# =============================================================================
# PATHS -- all derived from this file's location
# =============================================================================
SCRIPT_DIR = Path(__file__).resolve().parent        # .../dsot/code
PROJECT_ROOT = SCRIPT_DIR.parents[4]                # .../Sub

RATES_ROOT = Path(os.environ.get("RATES_SCENARIO_DIR",
                                 PROJECT_ROOT / "Rates_Scenario"))

DEMAND_ROOT = str(RATES_ROOT / "Subscription" / "post")
BASE_ROOT = str(RATES_ROOT / "flat-rate" / "post")
PLOT_ROOT = str(RATES_ROOT / "Subscription" / "plot")

OUT_DIR = os.path.join(PLOT_ROOT, "price_demand")
os.makedirs(OUT_DIR, exist_ok=True)

# =============================================================================
# USER INPUTS
# =============================================================================
DSO_LIST = [1, 2, 3, 4, 5, 6, 7, 8]

# Per-DSO scaling factor; should match DSOmetadata['DSO_n']['scaling_factor'].
SCALING_FACTORS: dict[int, float] = {}
DEFAULT_SCALING_FACTOR = 1.0

KW_TO_MW = True

# "stats_csv" | "demand" | "stats_csv_then_demand"   (see docstring)
EVENT_SOURCE = "stats_csv"

# Case folder under DEMAND_ROOT holding DSO_load_stats.csv.
STATS_CASE = "mult1.0_time_varying_fixed0"

# Column of DSO_load_stats.csv used to locate the peak/trough.
# 'Substation' = total substation load, matching the original figures.
# 'ERCOT Net Load' and 'Total Load' are also available.
STATS_COLUMN = "Substation"

# Only used when the event comes from the demand series. If True, every month
# is scanned for the true annual extremum; if False, only these two folders.
AUTO_FIND_EXTREMA = False
MAX_FOLDER = "8_2016_08_pv_bt_fl_ev"
MIN_FOLDER = "8_2016_04_pv_bt_fl_ev"

MONTH_DIR_GLOB = "8_2016_??_pv_bt_fl_ev"

BASELINE_SUFFIXES = {
    "Block Purchase (time-varying)": None,
    "Block Purchase (monthly tariff)": "monthly_tariff_class",
    "Block Purchase (seasonal tariff)": "seasonal_tariff_class",
    "Block Purchase (yearly tariff)": "yearly_tariff_class",
}

# =============================================================================
# PLOT SETTINGS
# =============================================================================
plt.rcParams.update({
    "font.size": 18,
    "axes.labelsize": 20,
    "xtick.labelsize": 18,
    "ytick.labelsize": 18,
    "legend.fontsize": 18,
    "axes.linewidth": 1.2,
})

COLORS = {
    "Total Customer Demand": "black",
    "Block Purchase (time-varying)": "#d62728",      # red
    "Block Purchase (monthly tariff)": "#ff7f0e",    # orange
    "Block Purchase (seasonal tariff)": "#2ca02c",   # green
    "Block Purchase (yearly tariff)": "#1f77b4",     # blue
}

LEGEND_ORDER = [
    "Total Customer Demand",
    "Block Purchase (time-varying)",
    "Block Purchase (monthly tariff)",
    "Block Purchase (seasonal tariff)",
    "Block Purchase (yearly tariff)",
]


# =============================================================================
# HELPERS
# =============================================================================
def month_dirs(root: str) -> list[str]:
    """Month folder names present under root, chronologically."""
    return sorted(p.name for p in Path(root).glob(MONTH_DIR_GLOB) if p.is_dir())


def demand_path(dso: int, month_folder: str) -> str:
    return os.path.join(DEMAND_ROOT, month_folder, f"Substation_{dso}",
                        f"Substation_{dso}_demand_by_meter.h5")


def baseline_path(dso: int, month_folder: str, suffix: str | None) -> str:
    stem = f"Substation_{dso}_baseline_demand_by_meter"
    if suffix:
        stem += f"_{suffix}"
    return os.path.join(BASE_ROOT, month_folder, f"Substation_{dso}",
                        f"{stem}.h5")


def stats_csv_path() -> str:
    return os.path.join(DEMAND_ROOT, STATS_CASE, "DSO_load_stats.csv")


def load_total(path: str, sf: float) -> pd.Series:
    """Sum a meter-by-time frame across meters, scale, optionally kW -> MW."""
    series = pd.read_hdf(path, key="demand").sum(axis=1) * sf
    return series / 1000.0 if KW_TO_MW else series


def locate_event_from_stats(dso: int, which: str) -> tuple[str, pd.Timestamp]:
    """Read the annual peak/trough timestamp from DSO_load_stats.csv.

    Statistics are ROWS ('Max Index', 'Min Index', ...); load categories are
    COLUMNS ('Substation', 'ERCOT Net Load', 'Total Load', ...).
    """
    path = stats_csv_path()
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"DSO_load_stats.csv not found: {path}\n"
            f"Set STATS_CASE correctly, or use EVENT_SOURCE = 'demand'.")

    stats = pd.read_csv(path, index_col=0)
    stats.index = stats.index.astype(str).str.strip()

    row = "Max Index" if which == "max" else "Min Index"
    if row not in stats.index:
        raise KeyError(f"No '{row}' row in {path}.\nIndex: {list(stats.index)}")
    if STATS_COLUMN not in stats.columns:
        raise KeyError(f"No '{STATS_COLUMN}' column in {path}.\n"
                       f"Columns: {list(stats.columns)}")

    event_ts = pd.to_datetime(stats.loc[row, STATS_COLUMN])
    folder = f"8_2016_{event_ts.month:02d}_pv_bt_fl_ev"
    print(f"  DSO {dso}: {which} at {event_ts} -> {folder} "
          f"('{row}' / '{STATS_COLUMN}')")
    return folder, event_ts


def locate_event_from_demand(dso: int, which: str,
                             sf: float) -> tuple[str | None, pd.Timestamp | None]:
    """Find the extremum of the billing-meter sum.

    Scans every month when AUTO_FIND_EXTREMA is True, otherwise only the
    single hardcoded folder for this event.
    """
    if AUTO_FIND_EXTREMA:
        candidates = month_dirs(DEMAND_ROOT)
    else:
        candidates = [MAX_FOLDER if which == "max" else MIN_FOLDER]

    best_folder, best_ts, best_val = None, None, None
    for folder in candidates:
        path = demand_path(dso, folder)
        if not os.path.exists(path):
            if not AUTO_FIND_EXTREMA:
                print(f"  DSO {dso}: missing demand file: {path}")
            continue

        series = load_total(path, sf)
        ts = series.idxmax() if which == "max" else series.idxmin()
        val = series.loc[ts]

        if best_val is None or (val > best_val if which == "max"
                                else val < best_val):
            best_folder, best_ts, best_val = folder, ts, val

    if best_folder is None:
        return None, None

    unit = "MW" if KW_TO_MW else "kW"
    print(f"  DSO {dso}: {which} = {best_val:,.1f} {unit} at {best_ts} "
          f"({best_folder}, meter sum)")
    return best_folder, best_ts


def locate_event(dso: int, which: str,
                 sf: float) -> tuple[str | None, pd.Timestamp | None]:
    """Dispatch to the configured event source."""
    if EVENT_SOURCE == "demand":
        return locate_event_from_demand(dso, which, sf)

    if EVENT_SOURCE == "stats_csv":
        return locate_event_from_stats(dso, which)

    if EVENT_SOURCE == "stats_csv_then_demand":
        try:
            return locate_event_from_stats(dso, which)
        except (FileNotFoundError, KeyError) as err:
            print(f"  DSO {dso}: stats CSV unusable ({type(err).__name__}); "
                  f"falling back to the demand series.")
            return locate_event_from_demand(dso, which, sf)

    raise ValueError(
        f"EVENT_SOURCE must be 'stats_csv', 'demand', or "
        f"'stats_csv_then_demand'; got {EVENT_SOURCE!r}")


def event_window(event_ts: pd.Timestamp) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Monday-aligned week containing the event, padded +/-3 days."""
    event_day = event_ts.floor("D")
    week_start = event_day - timedelta(days=event_day.weekday())
    return week_start - timedelta(days=3), week_start + timedelta(days=10)


# =============================================================================
# PER-DSO FIGURES
# =============================================================================
def plot_dso(dso: int) -> bool:
    """Build both figures plus the legend strip for one DSO."""
    sf = SCALING_FACTORS.get(dso, DEFAULT_SCALING_FACTOR)
    print(f"\n===== DSO {dso} (scaling factor {sf}) =====")

    # Rebuilt per DSO so handles never leak between DSOs.
    legend_handles: dict[str, object] = {}
    any_figure = False

    for label, which in [("MAX_LOAD", "max"), ("MIN_LOAD", "min")]:
        month_folder, event_ts = locate_event(dso, which, sf)
        if month_folder is None:
            print(f"  DSO {dso} {label}: no demand data; skipping.")
            continue

        path = demand_path(dso, month_folder)
        if not os.path.exists(path):
            print(f"  DSO {dso} {label}: missing demand file: {path}")
            continue

        demand = load_total(path, sf)
        start_time, end_time = event_window(event_ts)

        d = demand.loc[start_time:end_time]
        if d.empty:
            print(f"  DSO {dso} {label}: demand slice empty "
                  f"({demand.index.min()} to {demand.index.max()})")
            continue

        baselines = {}
        for name, suffix in BASELINE_SUFFIXES.items():
            bpath = baseline_path(dso, month_folder, suffix)
            if not os.path.exists(bpath):
                print(f"  DSO {dso} {label}: missing '{name}': {bpath}")
                continue
            s = load_total(bpath, sf).loc[start_time:end_time]
            if s.empty:
                print(f"  DSO {dso} {label}: slice empty for '{name}'")
                continue
            baselines[name] = s

        if not baselines:
            print(f"  DSO {dso} {label}: no baselines in window; skipping.")
            continue

        # ---- Align all series on a common index ----
        idx = d.index
        for s in baselines.values():
            idx = idx.union(s.index)

        d = d.reindex(idx).interpolate(limit=2)
        for k in list(baselines):
            baselines[k] = baselines[k].reindex(idx).interpolate(limit=2)

        # ---- Plot ----
        fig, ax = plt.subplots(figsize=(16, 7.5))

        ln = ax.plot(idx, d, color=COLORS["Total Customer Demand"],
                     linewidth=3.0, label="Total Customer Demand")[0]
        legend_handles.setdefault("Total Customer Demand", ln)

        for name, s in baselines.items():
            ln = ax.plot(idx, s, linewidth=2.6, label=name,
                         color=COLORS.get(name))[0]
            legend_handles.setdefault(name, ln)

        # Shade demand above the time-varying baseline (deviation purchases)
        if "Block Purchase (time-varying)" in baselines:
            b0 = baselines["Block Purchase (time-varying)"]
            ax.fill_between(idx, b0.values, d.values,
                            where=(d.values >= b0.values),
                            color="black", alpha=0.08, linewidth=0)

        ax.set_xlabel("Time")
        ax.set_ylabel("Load (MW)" if KW_TO_MW else "Load")
        ax.grid(True, alpha=0.25)
        ax.margins(x=0)
        ax.set_xlim(idx.min(), idx.max())
        # IMPORTANT: no title, no in-plot legend (saved separately below).

        fig.autofmt_xdate(rotation=45, ha="right")
        png_path = os.path.join(
            OUT_DIR,
            f"DSO_{dso}_{label}_{start_time:%Y%m%d}_to_{end_time:%Y%m%d}.png")
        fig.savefig(png_path, dpi=300, bbox_inches="tight")
        plt.close(fig)
        print(f"  Saved: {png_path}")
        any_figure = True

    # ---- Legend strip ----
    handles = [legend_handles[k] for k in LEGEND_ORDER if k in legend_handles]
    labels = [k for k in LEGEND_ORDER if k in legend_handles]
    if handles:
        leg_fig = plt.figure(figsize=(16, 1.2))
        leg_fig.legend(handles, labels, loc="center", ncol=3, frameon=True)
        plt.axis("off")
        legend_png = os.path.join(OUT_DIR, f"DSO_{dso}_legend.png")
        leg_fig.savefig(legend_png, dpi=300, bbox_inches="tight",
                        pad_inches=0.05)
        plt.close(leg_fig)
        print(f"  Saved legend: {legend_png}")
    else:
        print(f"  DSO {dso}: legend not saved (nothing plotted).")

    return any_figure


# =============================================================================
# ENTRY POINT
# =============================================================================
if __name__ == "__main__":
    for path, name in [(DEMAND_ROOT, "demand root"),
                       (BASE_ROOT, "baseline root")]:
        if not os.path.isdir(path):
            raise FileNotFoundError(f"{name} not found: {path}")

    succeeded, failed = [], []
    for dso in DSO_LIST:
        try:
            (succeeded if plot_dso(dso) else failed).append(dso)
        except Exception as err:
            import traceback
            traceback.print_exc()
            print(f"ERROR DSO {dso}: {type(err).__name__}: {err}")
            failed.append(dso)

    print(f"\n{'=' * 60}")
    print(f"Completed: {succeeded or 'none'}")
    if failed:
        print(f"No output:  {failed}")
    print(f"Output dir: {OUT_DIR}")
    print(f"{'=' * 60}")