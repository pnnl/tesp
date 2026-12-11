"""
Pareto plot for:
  - <mult_case>_fixed{base_fixed_factor} across baseline multipliers
  - <mult_case>_fixed{factor} at fixed_mult
  - Flat Rate and Transactive Rate reference points

Baseline-sweep points use the discrete BrBG colorbar and are connected in
multiplier order. Fixed-sensitivity points use the same diamond marker, with
white fill and colorblind-friendly Cividis edge shades.
"""

from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib as mpl
from matplotlib.cm import ScalarMappable
from matplotlib.lines import Line2D
import os
from pathlib import Path
from typing import Optional


# =============================================================================
# CONFIG
# =============================================================================
#   <PROJECT_ROOT>/                      e.g. C:\Rate Ananlysis Work\Sub
#     tesp/examples/analysis/dsot/code/<this file>
#     Rates_Scenario/<SCENARIO>/<RESULTS_SUBFOLDER>/   <- mult*_* case folders
#     Rates_Scenario/flat-rate/post/                   <- flat reference
# -----------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent         # .../dsot/code
PROJECT_ROOT = SCRIPT_DIR.parents[4]                 # .../Sub

RATES_ROOT = Path(os.environ.get("RATES_SCENARIO_DIR",
                                 PROJECT_ROOT / "Rates_Scenario_old"))

# ---- USER CHOICE: which rate scenario, and which results subfolder ----------
# SCENARIO must be a folder under Rates_Scenario ("Subscription" or "Options").
# RESULTS_SUBFOLDER is the folder inside it holding the mult*_* case dirs.
SCENARIO = "Subscription"                            # or "Options"
RESULTS_SUBFOLDER = "fixed_charge_deliverable_sept"

base_dir = RATES_ROOT / SCENARIO / RESULTS_SUBFOLDER

# The transactive reference comes from a SEPARATE project tree ("Orig"),
# a sibling of PROJECT_ROOT. Override with TRANSACTIVE_ROOT if it moves.
TRANSACTIVE_ROOT = Path(os.environ.get(
    "TRANSACTIVE_ROOT",
    PROJECT_ROOT.parent / "Orig" / "Rates_Scenario"))

csv_filename = "Master_Customer_Dataframe.csv"


def _resolve_master_csv(scenario_post_dir: Path, label: str) -> Path:
    """Locate Master_Customer_Dataframe.csv for a reference scenario.

    The runner writes it into the per-sweep output folder (e.g. fixed0/ or
    mult1.0_time_varying_fixed0/), not into post/ directly, so check post/
    first and then fall back to the sweep subfolders.
    """
    candidates = [scenario_post_dir / csv_filename]
    candidates += sorted(
        p / csv_filename
        for p in scenario_post_dir.glob("*")
        if p.is_dir() and (p / csv_filename).is_file()
    )
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(
        f"{label} CSV not found. Looked in:\n  "
        + "\n  ".join(str(c) for c in candidates))


flat_rate_csv = _resolve_master_csv(
    RATES_ROOT / "flat-rate" / "post", "Flat-rate")

transactive_rate_csv = _resolve_master_csv(
    TRANSACTIVE_ROOT / "Transactive" / "post", "Transactive-rate")

csv_filename = "Master_Customer_Dataframe.csv"

# Which baseline variant to analyze. Must match the folder naming, e.g.
#   mult1.0_<mult_case>_fixed0.0
# Valid values include:
#   time_varying
#   hourly_tariff_class                     hourly_tariff_class_building_type
#   monthly_tariff_class                    monthly_tariff_class_building_type
#   seasonal_tariff_class                   seasonal_tariff_class_building_type
#   yearly_tariff_class                     yearly_tariff_class_building_type
#   monthly_weekday_weekend_tariff_class    (and the _building_type variant)
#   seasonal_weekday_weekend_tariff_class   (and the _building_type variant)
#   yearly_weekday_weekend_tariff_class     (and the _building_type variant)
mult_case = "yearly_tariff_class"

# Baseline multiplier sweep
bl_mult_list = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2]

# Fixed-charge sensitivity, evaluated only at this baseline multiplier
fixed_mult = 0.4
fixed_factors = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]

# Every run folder carries a _fixed{factor} suffix. This is the factor held
# constant while the baseline multiplier is swept.
base_fixed_factor = 0.0

# When True, the fixed-sensitivity point that coincides with a baseline-sweep
# point is omitted. Set False to draw both markers.
skip_duplicate_point = False

# List every folder found under base_dir before loading
list_available_folders = True

# A readable label for titles and legends
mult_case_label = mult_case.replace("_", " ")

# Filters
dso_filter = 1
pool_key = "p"  # "p" = participating; "np" = non-participating
tariff_class: Optional[str] = "residential"  # or None for all tariff classes

# Output
out_png = base_dir / "plot" / (
    f"{SCENARIO.lower()}_pareto_{mult_case}_mult_sweep_plus_fixedsens_"
    f"mult{fixed_mult}_{pool_key}_{tariff_class or 'all'}.png"
)

columns_of_interest = [
    "Customer ID",
    "BillVolatility",
    "tariff_class",
    "Bills",
    "cust_participating",
    "dso",
]

# Match the discrete multiplier colors used in the other plotting code
COLORBREWER_CMAP_NAME = "BrBG"
COLORBREWER_REVERSE = False


# =============================================================================
# FOLDER-NAME HELPERS
# =============================================================================

def multiplier_text(value) -> str:
    """Convert a multiplier to folder-friendly text, e.g. 1.0 -> '1'."""
    value = float(value)
    return str(int(value)) if value.is_integer() else str(value)


def possible_case_directories(case: str, multiplier) -> list[Path]:
    """Support mult0.4_case and mult_0.4_case folder formats."""
    mult_raw = str(multiplier)
    mult_clean = multiplier_text(multiplier)

    folder_names = [
        f"mult{mult_clean}_{case}",
        f"mult_{mult_clean}_{case}",
        f"mult{mult_raw}_{case}",
        f"mult_{mult_raw}_{case}",
    ]

    return [
        base_dir / name
        for name in dict.fromkeys(folder_names)
    ]


def find_case_csv(case: str, multiplier) -> Optional[Path]:
    """Find a case CSV using the supported folder-name formats."""
    for case_dir in possible_case_directories(case, multiplier):
        csv_path = case_dir / csv_filename
        if csv_path.exists():
            return csv_path
    return None


def find_fixed_case_csv(
    factor: float,
    multiplier: float,
    case: str = None,
) -> tuple[Optional[str], Optional[Path]]:
    """
    Find fixed-factor folders using either naming style:

      <case>_fixed0.8
      <case>_fixed_0.8

    Also tries both '1' and '1.0' when factor is 1.0.
    """
    if case is None:
        case = mult_case

    factor_clean = multiplier_text(factor)
    factor_raw = str(float(factor))

    case_candidates = [
        f"{case}_fixed{factor_clean}",
        f"{case}_fixed_{factor_clean}",
        f"{case}_fixed{factor_raw}",
        f"{case}_fixed_{factor_raw}",
    ]

    for candidate in dict.fromkeys(case_candidates):
        csv_path = find_case_csv(candidate, multiplier)
        if csv_path is not None:
            return candidate, csv_path

    return None, None


# =============================================================================
# DATA HELPERS
# =============================================================================

def read_and_filter_csv(
    csv_path: Path,
    *,
    apply_participation_filter: bool,
) -> pd.DataFrame:
    """Read CSV and filter by DSO, optional participation, and tariff class."""
    df = pd.read_csv(csv_path)

    missing_columns = [
        column for column in columns_of_interest
        if column not in df.columns
    ]
    if missing_columns:
        raise ValueError(f"{csv_path} is missing columns: {missing_columns}")

    df = df[columns_of_interest].copy()
    df["dso"] = pd.to_numeric(df["dso"], errors="coerce")
    df = df[df["dso"] == dso_filter].copy()

    if apply_participation_filter:
        participation = pd.to_numeric(
            df["cust_participating"],
            errors="coerce",
        )
        if pool_key == "p":
            df = df[participation == 1].copy()
        elif pool_key == "np":
            df = df[participation == 0].copy()
        else:
            raise ValueError("pool_key must be 'p' or 'np'")

    if tariff_class is not None:
        df = df[df["tariff_class"] == tariff_class].copy()

    return df.dropna(subset=["BillVolatility", "Bills"])


def means(df: pd.DataFrame) -> tuple[float, float]:
    """Return mean BillVolatility and mean Bills."""
    return (
        float(df["BillVolatility"].mean()),
        float(df["Bills"].mean()),
    )


def subset_by_customer_ids(
    df: pd.DataFrame,
    ids,
) -> pd.DataFrame:
    """Match customer IDs after converting both sides to stripped strings."""
    ids = pd.Index(ids).astype(str).str.strip()
    customer_ids = df["Customer ID"].astype(str).str.strip()
    return df[customer_ids.isin(ids)].copy()


# =============================================================================
# WHAT IS ACTUALLY ON DISK
# =============================================================================

if list_available_folders:
    print(f"Folders under {base_dir}:")
    if not base_dir.exists():
        print("  [ERROR] base_dir does not exist.")
    else:
        found_any = False
        for path in sorted(base_dir.iterdir()):
            if path.is_dir() and path.name.startswith("mult"):
                found_any = True
                has_csv = (path / csv_filename).exists()
                print(f"  {'OK  ' if has_csv else 'no CSV'} {path.name}")
        if not found_any:
            print("  [WARN] No folders starting with 'mult' were found.")
    print()


# =============================================================================
# DISCRETE COLOR MAP FOR BASELINE MULTIPLIERS
# =============================================================================

def build_mult_color_map(
    mult_values,
    cmap_name="BrBG",
    reverse=False,
):
    """Build a discrete color map and boundaries for multiplier values."""
    mult_values = sorted(mult_values)
    n_colors = len(mult_values)

    cmap_name_final = cmap_name + ("_r" if reverse else "")

    try:
        base_cmap = mpl.colormaps[cmap_name_final]
    except KeyError:
        print(f"Colormap {cmap_name_final!r} not found; using viridis.")
        base_cmap = mpl.colormaps["viridis"]

    cmap = base_cmap.resampled(n_colors)
    colors = [cmap(i) for i in range(n_colors)]
    mult_to_color = dict(zip(mult_values, colors))

    values = np.asarray(mult_values, dtype=float)

    if n_colors == 1:
        boundaries = np.array([values[0] - 0.5, values[0] + 0.5])
    else:
        midpoints = (values[:-1] + values[1:]) / 2.0
        boundaries = np.concatenate([
            [values[0] - (midpoints[0] - values[0])],
            midpoints,
            [values[-1] + (values[-1] - midpoints[-1])],
        ])

    norm = mpl.colors.BoundaryNorm(boundaries, ncolors=n_colors)
    return cmap, mult_to_color, norm, boundaries


cmap, mult_to_color, norm, boundaries = build_mult_color_map(
    bl_mult_list,
    cmap_name=COLORBREWER_CMAP_NAME,
    reverse=COLORBREWER_REVERSE,
)

# Colorblind-friendly sequential shades for fixed-factor outlines
fixed_factors_sorted = sorted(fixed_factors)
fixed_cmap = mpl.colormaps["cividis"].resampled(len(fixed_factors_sorted))
factor_to_edge = {
    factor: fixed_cmap(i)
    for i, factor in enumerate(fixed_factors_sorted)
}


# =============================================================================
# LOAD BASELINE MULTIPLIER-SWEEP POINTS
# =============================================================================

loaded_base = []
loaded_fixed = []
missing = []

# Baseline sweep: mult_case at base_fixed_factor, across all multipliers
for mult in bl_mult_list:
    case_name, csv_path = find_fixed_case_csv(base_fixed_factor, mult)

    if csv_path is None:
        expected_case = (
            f"{mult_case}_fixed{multiplier_text(base_fixed_factor)}"
        )
        missing.append((expected_case, mult))
        continue

    df_case = read_and_filter_csv(
        csv_path,
        apply_participation_filter=True,
    )

    if df_case.empty:
        missing.append((f"{case_name} (empty after filters)", mult))
        continue

    x, y = means(df_case)
    loaded_base.append({
        "mult": mult,
        "factor": base_fixed_factor,
        "case": case_name,
        "x": x,
        "y": y,
        "df": df_case,
    })


# Fixed-charge sensitivity cases at fixed_mult
for factor in fixed_factors:
    if (
        skip_duplicate_point
        and factor == base_fixed_factor
        and fixed_mult in bl_mult_list
    ):
        print(
            f"Skipping fixed factor {multiplier_text(factor)} at "
            f"mult={multiplier_text(fixed_mult)}; already in the "
            "baseline sweep."
        )
        continue

    case_name, csv_path = find_fixed_case_csv(factor, fixed_mult)

    if csv_path is None:
        expected_case = f"{mult_case}_fixed{multiplier_text(factor)}"
        missing.append((expected_case, fixed_mult))
        continue

    df_case = read_and_filter_csv(
        csv_path,
        apply_participation_filter=True,
    )

    if df_case.empty:
        missing.append((f"{case_name} (empty after filters)", fixed_mult))
        continue

    x, y = means(df_case)
    loaded_fixed.append({
        "mult": fixed_mult,
        "factor": factor,
        "case": case_name,
        "x": x,
        "y": y,
        "df": df_case,
    })


if not loaded_base and not loaded_fixed:
    raise RuntimeError(
        "No options data loaded. Check the folders and CSV files."
    )

print(f"Loaded baseline multiplier-sweep points: {len(loaded_base)}")
print(f"Loaded fixed-sensitivity points: {len(loaded_fixed)}")

if missing:
    print("\nMissing or empty cases:")
    for case, mult in missing:
        print(f"  case={case}, multiplier={mult}")


# =============================================================================
# FLAT AND TRANSACTIVE REFERENCE POINTS
# =============================================================================

# Use the baseline case at fixed_mult for the reference customer IDs, if
# available; otherwise use the first available point.
reference_record = next(
    (point for point in loaded_base if point["mult"] == fixed_mult),
    loaded_base[0] if loaded_base else loaded_fixed[0],
)
reference_ids = reference_record["df"]["Customer ID"].unique()
print(
    f"\nReference customer set from: {reference_record['case']} "
    f"@ mult={multiplier_text(reference_record['mult'])} "
    f"({len(reference_ids)} customers)"
)

flat_point = None
trans_point = None

if flat_rate_csv.exists():
    flat_df = read_and_filter_csv(
        flat_rate_csv,
        apply_participation_filter=False,
    )
    flat_df = subset_by_customer_ids(flat_df, reference_ids)

    if not flat_df.empty:
        flat_point = means(flat_df)
    else:
        print("[WARN] No flat-rate rows matched the reference customer IDs.")
else:
    print(f"[WARN] Flat-rate CSV not found: {flat_rate_csv}")

if transactive_rate_csv.exists():
    trans_df = read_and_filter_csv(
        transactive_rate_csv,
        apply_participation_filter=False,
    )
    trans_df = subset_by_customer_ids(trans_df, reference_ids)

    if not trans_df.empty:
        trans_point = means(trans_df)
    else:
        print(
            "[WARN] No transactive-rate rows matched the reference "
            "customer IDs."
        )
else:
    print(f"[WARN] Transactive-rate CSV not found: {transactive_rate_csv}")


# =============================================================================
# PLOT
# =============================================================================

fig, ax = plt.subplots(figsize=(12, 8))

# Connect ONLY the baseline multiplier-sweep points, in multiplier order.
base_sorted = sorted(loaded_base, key=lambda point: point["mult"])
if len(base_sorted) >= 2:
    ax.plot(
        [point["x"] for point in base_sorted],
        [point["y"] for point in base_sorted],
        color="0.35",
        linewidth=1.2,
        alpha=0.65,
        zorder=2,
        label="_nolegend_",
    )

# Baseline sweep: diamond marker, face color represents the multiplier.
for point in loaded_base:
    ax.scatter(
        point["x"],
        point["y"],
        s=120,
        marker="D",
        facecolors=mult_to_color[point["mult"]],
        edgecolors="black",
        linewidths=1.2,
        alpha=0.95,
        zorder=3,
    )

# Fixed sensitivity: same diamond marker, white fill, Cividis-colored edge.
for point in sorted(loaded_fixed, key=lambda item: item["factor"]):
    ax.scatter(
        point["x"],
        point["y"],
        s=150,
        marker="D",
        facecolors="white",
        edgecolors=[factor_to_edge[point["factor"]]],
        linewidths=2.4,
        alpha=0.98,
        zorder=4,
    )

# Flat Rate reference point
if flat_point is not None:
    ax.scatter(
        flat_point[0],
        flat_point[1],
        s=220,
        marker="X",
        facecolor="black",
        edgecolor="white",
        linewidth=0.9,
        alpha=0.95,
        zorder=6,
    )

# Transactive Rate reference point
if trans_point is not None:
    ax.scatter(
        trans_point[0],
        trans_point[1],
        s=240,
        marker="*",
        facecolor="magenta",
        edgecolor="black",
        linewidth=1.0,
        alpha=0.95,
        zorder=7,
    )

ax.set_xlabel("Mean Bill Volatility")
ax.set_ylabel("Mean Bills ($/MWh)")
ax.set_title(
    f"2D Pareto | {SCENARIO} | {mult_case_label}: baseline-mult sweep + "
    f"fixed-charge sensitivity @ mult={fixed_mult} | "
    f"{'Participating' if pool_key == 'p' else 'Non-Participating'} | "
    f"{tariff_class.capitalize() if tariff_class else 'All tariff classes'}"
)

ax.grid(
    True,
    which="major",
    color="gray",
    alpha=0.6,
    linewidth=0.8,
)
ax.set_axisbelow(True)


# Discrete colorbar for the baseline-multiplier sweep
scalar_map = ScalarMappable(norm=norm, cmap=cmap)
scalar_map.set_array([])

colorbar = fig.colorbar(
    scalar_map,
    ax=ax,
    pad=0.02,
    boundaries=boundaries,
    ticks=bl_mult_list,
    spacing="proportional",
)
colorbar.set_label(f"Baseline demand multiplier ({mult_case})")


# Legend: one entry per baseline multiplier, then one per fixed factor
handles = []

for point in sorted(loaded_base, key=lambda item: item["mult"]):
    handles.append(
        Line2D(
            [],
            [],
            linestyle="None",
            marker="D",
            markerfacecolor=mult_to_color[point["mult"]],
            markeredgecolor="black",
            markeredgewidth=1.2,
            markersize=9,
            label=(
                f"mult {multiplier_text(point['mult'])} "
                f"(fixed {multiplier_text(base_fixed_factor)})"
            ),
        )
    )

for point in sorted(loaded_fixed, key=lambda item: item["factor"]):
    handles.append(
        Line2D(
            [],
            [],
            linestyle="None",
            marker="D",
            markerfacecolor="white",
            markeredgecolor=factor_to_edge[point["factor"]],
            markeredgewidth=2.4,
            markersize=9,
            label=(
                f"fixed {multiplier_text(point['factor'])} "
                f"(mult {multiplier_text(fixed_mult)})"
            ),
        )
    )

if flat_point is not None:
    handles.append(
        Line2D(
            [],
            [],
            linestyle="None",
            marker="X",
            markerfacecolor="black",
            markeredgecolor="white",
            markersize=10,
            label="Flat Rate",
        )
    )

if trans_point is not None:
    handles.append(
        Line2D(
            [],
            [],
            linestyle="None",
            marker="*",
            markerfacecolor="magenta",
            markeredgecolor="black",
            markersize=12,
            label="Transactive Rate",
        )
    )

ax.legend(
    handles=handles,
    fontsize=8,
    ncol=2,
    loc="best",
    frameon=True,
)

fig.tight_layout()
out_png.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(out_png, dpi=300, bbox_inches="tight")
plt.close(fig)

print(f"\nSaved: {out_png}")


# =============================================================================
# PRINT PLOTTED VALUES
# =============================================================================

rows = []

for point in loaded_base:
    rows.append({
        "group": "mult_sweep",
        "case": point["case"],
        "multiplier": point["mult"],
        "fixed_factor": point["factor"],
        "pool": pool_key,
        "tariff_class": tariff_class or "all",
        "mean_bill_volatility": point["x"],
        "mean_bills": point["y"],
        "n_customers": len(point["df"]),
    })

for point in loaded_fixed:
    rows.append({
        "group": "fixed_sensitivity",
        "case": point["case"],
        "multiplier": point["mult"],
        "fixed_factor": point["factor"],
        "pool": pool_key,
        "tariff_class": tariff_class or "all",
        "mean_bill_volatility": point["x"],
        "mean_bills": point["y"],
        "n_customers": len(point["df"]),
    })

if flat_point is not None:
    rows.append({
        "group": "reference",
        "case": "flat_rate",
        "multiplier": np.nan,
        "fixed_factor": np.nan,
        "pool": "all",
        "tariff_class": tariff_class or "all",
        "mean_bill_volatility": flat_point[0],
        "mean_bills": flat_point[1],
        "n_customers": np.nan,
    })

if trans_point is not None:
    rows.append({
        "group": "reference",
        "case": "transactive_rate",
        "multiplier": np.nan,
        "fixed_factor": np.nan,
        "pool": "all",
        "tariff_class": tariff_class or "all",
        "mean_bill_volatility": trans_point[0],
        "mean_bills": trans_point[1],
        "n_customers": np.nan,
    })

summary_df = pd.DataFrame(rows)
if not summary_df.empty:
    summary_df = summary_df.sort_values(
        ["group", "multiplier", "fixed_factor"],
        na_position="last",
    )

    print("\nPLOT VALUES:")
    print(summary_df.to_string(index=False))