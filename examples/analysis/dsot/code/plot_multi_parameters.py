import os
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib as mpl
from matplotlib.cm import ScalarMappable
from matplotlib.lines import Line2D


# =============================================================================
# CONFIGURATION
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
# RESULTS_SUBFOLDER is the folder inside it that holds the mult*_* case dirs.
SCENARIO = "Subscription"                            # or "Options"
RESULTS_SUBFOLDER = "post_12_10_one_iteration_second_iter_remaining"

base_dir = RATES_ROOT / SCENARIO / RESULTS_SUBFOLDER

# The transactive reference comes from a SEPARATE project tree ("Orig"),
# which is a sibling of PROJECT_ROOT rather than part of it. Override with
# TRANSACTIVE_ROOT if it moves.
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

columns_of_interest = [
    "Customer ID",
    "BillVolatility",
    "tariff_class",
    "Bills",
    "cust_participating",
    "dso",
]

bl_mult_list = [0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2]
# Fixed-charge factors to include, matching the runner's
#   folder = f"mult{bl_mult}_{mult_case}_fixed{factor}"
# Use [None] if a results tree has no _fixed* suffix.
fixed_charge_factor_list = [0]

cases_to_compare = [
    "time_varying",

    "monthly_tariff_class",
    "seasonal_tariff_class",
    "yearly_tariff_class",

    "monthly_tariff_class_building_type",
    "seasonal_tariff_class_building_type",
    "yearly_tariff_class_building_type",

    # "time_varying_fixed",
    # "monthly_tariff_class_fixed",

    # "monthly_weekday_weekend_tariff_class",
    # "seasonal_weekday_weekend_tariff_class",
    # "yearly_weekday_weekend_tariff_class",

    # "monthly_weekday_weekend_tariff_class_building_type",
    # "seasonal_weekday_weekend_tariff_class_building_type",
    # "yearly_weekday_weekend_tariff_class_building_type",
]

# DSO to plot
dso_filter = 1

# Tariff classes for Step 4
tariff_classes_step4 = [
    "residential",
    "commercial",
    "industrial",
]

# Color settings
COLORBREWER_CMAP_NAME = "BrBG"
COLORBREWER_REVERSE = False

# Output directory for plots, inside the results subfolder being analyzed.
output_dir = base_dir / "plot"



print("PROJECT_ROOT :", PROJECT_ROOT)
print("SCENARIO     :", SCENARIO)
print("base_dir     :", base_dir, base_dir.is_dir())
print("flat CSV     :", flat_rate_csv)
print("transactive  :", transactive_rate_csv)
print("output_dir   :", output_dir)

# =============================================================================
# FOLDER-NAME HANDLING
# =============================================================================

def multiplier_text(multiplier) -> str:
    """
    Convert multiplier values to folder-friendly text.

    Examples:
        0.0 -> '0'
        1.0 -> '1'
        0.2 -> '0.2'
    """
    multiplier = float(multiplier)

    if multiplier.is_integer():
        return str(int(multiplier))

    return str(multiplier)

def possible_case_directories(case: str, multiplier) -> list[Path]:
    """Return candidate folder names for a case/multiplier combination.

    Supports:
        mult0.2_case_name_fixed0     (runner's current convention)
        mult_0.2_case_name_fixed0
        mult0.2_case_name            (no fixed-charge suffix)
        mult_0.2_case_name
    and integer multipliers written either as 1 or 1.0.
    """
    mult_raw = str(multiplier)
    mult_clean = multiplier_text(multiplier)

    folder_names = []
    for mult_text in dict.fromkeys([mult_clean, mult_raw]):
        for prefix in (f"mult{mult_text}", f"mult_{mult_text}"):
            stem = f"{prefix}_{case}"
            for factor in fixed_charge_factor_list:
                if factor is None:
                    folder_names.append(stem)
                else:
                    folder_names.append(f"{stem}_fixed{factor}")
            folder_names.append(stem)

    unique_names = list(dict.fromkeys(folder_names))
    return [base_dir / name for name in unique_names]

def find_case_csv(case: str, multiplier) -> Optional[Path]:
    """
    Find the CSV for a case/multiplier combination.
    """
    for case_directory in possible_case_directories(case, multiplier):
        csv_path = case_directory / csv_filename

        if csv_path.exists():
            return csv_path

    return None


# =============================================================================
# DATA HELPERS
# =============================================================================

def subset_by_customer_ids(
    df: pd.DataFrame,
    ids
) -> pd.DataFrame:
    """
    Match customer IDs after converting both sides to stripped strings.
    """
    ids = pd.Index(ids).astype(str).str.strip()
    customer_ids = df["Customer ID"].astype(str).str.strip()

    return df[customer_ids.isin(ids)].copy()


def read_and_filter_csv(csv_path: Path) -> pd.DataFrame:
    """
    Read a CSV, select required columns, and filter by DSO.
    """
    df = pd.read_csv(csv_path)

    missing_columns = [
        column for column in columns_of_interest
        if column not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"{csv_path} is missing columns: {missing_columns}"
        )

    df = df[columns_of_interest].copy()

    # Make DSO comparison robust if the CSV stores DSO as text
    df["dso"] = pd.to_numeric(df["dso"], errors="coerce")

    df = df[df["dso"] == dso_filter].copy()

    return df


def means(df: pd.DataFrame) -> tuple[float, float]:
    """
    Return mean BillVolatility and mean Bills.
    """
    return (
        float(df["BillVolatility"].mean()),
        float(df["Bills"].mean()),
    )


# =============================================================================
# LOAD FLAT RATE
# =============================================================================

if not flat_rate_csv.exists():
    raise FileNotFoundError(
        f"Flat-rate CSV not found:\n{flat_rate_csv}"
    )

flat_rate_df = read_and_filter_csv(flat_rate_csv)

print(
    f"Loaded flat-rate data: {len(flat_rate_df):,} rows "
    f"after dso == {dso_filter} filter"
)


def flat_rate_subset_by_ids(ids) -> pd.DataFrame:
    return subset_by_customer_ids(flat_rate_df, ids)


# =============================================================================
# LOAD TRANSACTIVE RATE
# =============================================================================

if not transactive_rate_csv.exists():
    raise FileNotFoundError(
        f"Transactive-rate CSV not found:\n{transactive_rate_csv}"
    )

transactive_rate_df = read_and_filter_csv(transactive_rate_csv)

print(
    f"Loaded transactive-rate data: {len(transactive_rate_df):,} rows "
    f"after dso == {dso_filter} filter"
)


def transactive_rate_subset_by_ids(ids) -> pd.DataFrame:
    return subset_by_customer_ids(transactive_rate_df, ids)


# =============================================================================
# LOAD SUBSCRIPTION CASES
#
# data[case][multiplier] = {
#     "p": participating dataframe,
#     "np": non-participating dataframe
# }
# =============================================================================

if not base_dir.exists():
    raise FileNotFoundError(
        f"Subscription base directory not found:\n{base_dir}"
    )

print("\nSubscription base directory:")
print(base_dir)

print("\nFolders found under subscription base directory:")
subscription_folders = sorted(
    folder.name
    for folder in base_dir.iterdir()
    if folder.is_dir()
)

for folder_name in subscription_folders:
    print(f"  {folder_name}")


data = {}
missing_cases = []
empty_cases = []
load_errors = []

for case in cases_to_compare:
    data[case] = {}

    for mult in bl_mult_list:
        csv_path = find_case_csv(case, mult)

        if csv_path is None:
            expected_paths = [
                str(path / csv_filename)
                for path in possible_case_directories(case, mult)
            ]

            missing_cases.append(
                {
                    "case": case,
                    "mult": mult,
                    "expected": expected_paths,
                }
            )

            continue

        try:
            df = read_and_filter_csv(csv_path)

        except Exception as error:
            load_errors.append(
                {
                    "case": case,
                    "mult": mult,
                    "path": str(csv_path),
                    "error": str(error),
                }
            )

            continue

        if df.empty:
            empty_cases.append(
                {
                    "case": case,
                    "mult": mult,
                    "path": str(csv_path),
                }
            )

            continue

        #  Convert participation flag to numeric where possible
        participation_numeric = pd.to_numeric(
            df["cust_participating"],
            errors="coerce"
        )

        participating_df = df[
            participation_numeric == 1
        ].copy()

        non_participating_df = df[
            participation_numeric == 0
        ].copy()

        data[case][mult] = {
            "p": participating_df,
            "np": non_participating_df,
        }


# =============================================================================
# PRINT LOADING SUMMARY
# =============================================================================

print("\n" + "=" * 80)
print("LOADED SUBSCRIPTION CASES")
print("=" * 80)

loaded_count = 0

for case in cases_to_compare:
    print(f"\n{case}")

    for mult in bl_mult_list:
        record = data.get(case, {}).get(mult)

        if record is None:
            print(f"  mult={mult}: NOT LOADED")

        else:
            loaded_count += 1

            p_count = len(record["p"])
            np_count = len(record["np"])

            print(
                f"  mult={mult}: "
                f"participating={p_count:,}, "
                f"non-participating={np_count:,}"
            )

print(f"\nLoaded case/multiplier combinations: {loaded_count}")

if loaded_count == 0:
    raise SystemExit(
        f"\nNo case/multiplier combinations loaded from:\n  {base_dir}\n"
        f"Check bl_mult_list, cases_to_compare, and "
        f"fixed_charge_factor_list against the folder names listed above.")

if missing_cases:
    print("\n" + "=" * 80)
    print("MISSING CASES")
    print("=" * 80)

    for item in missing_cases[:20]:
        print(
            f"\nCase: {item['case']}, multiplier: {item['mult']}"
        )
        print("Expected one of:")

        for expected_path in item["expected"]:
            print(f"  {expected_path}")

    if len(missing_cases) > 20:
        print(
            f"\n... plus {len(missing_cases) - 20} additional missing cases"
        )


if empty_cases:
    print("\n" + "=" * 80)
    print("EMPTY CASES AFTER DSO FILTER")
    print("=" * 80)

    for item in empty_cases[:20]:
        print(
            f"Case: {item['case']}, "
            f"multiplier: {item['mult']}, "
            f"path: {item['path']}"
        )


if load_errors:
    print("\n" + "=" * 80)
    print("LOAD ERRORS")
    print("=" * 80)

    for item in load_errors:
        print(f"\nCase: {item['case']}")
        print(f"Multiplier: {item['mult']}")
        print(f"Path: {item['path']}")
        print(f"Error: {item['error']}")


# =============================================================================
# PLOT STYLE HELPERS
# =============================================================================

def case_family(case: str) -> str:
    """
    Identify the visual family of a case.
    Strip "_fixed" suffix for classification.
    """
    # Strip "_fixed" suffix for base classification
    base_case = case.replace("_fixed", "")

    if base_case == "time_varying":
        return "time_varying"

    has_weekday_weekend = "weekday_weekend" in base_case
    has_building_type = "building_type" in base_case

    if has_weekday_weekend and has_building_type:
        return "weekday_weekend_tariff_class_building_type"

    if has_weekday_weekend:
        return "weekday_weekend_tariff_class"

    if has_building_type:
        return "tariff_class_building_type"

    return "tariff_class"


def case_how(case: str) -> str:
    """
    Identify the aggregation method.
    Strip "_fixed" suffix for classification.
    """
    # Strip "_fixed" suffix for base classification
    base_case = case.replace("_fixed", "")

    if base_case == "time_varying":
        return "time_varying"

    if base_case.startswith("monthly"):
        return "monthly"

    if base_case.startswith("seasonal"):
        return "seasonal"

    if base_case.startswith("yearly"):
        return "yearly"

    if base_case.startswith("hourly"):
        return "hourly"

    return "unknown"


def case_is_fixed(case: str) -> bool:
    """
    Check if a case has the _fixed suffix.
    """
    return case.endswith("_fixed")


def case_label(case: str) -> str:
    """
    Generate a human-readable label for a case.
    Includes "_fixed" indicator if present.
    """
    base_case = case.replace("_fixed", "")
    is_fixed = case.endswith("_fixed")
    fixed_suffix = " (Fixed)" if is_fixed else ""

    family = case_family(case)
    how = case_how(case)

    if base_case == "time_varying":
        return f"Time varying{fixed_suffix}"

    if family == "tariff_class":
        return f"{how.capitalize()} | Tariff class{fixed_suffix}"

    if family == "tariff_class_building_type":
        return f"{how.capitalize()} | Tariff class + building type{fixed_suffix}"

    if family == "weekday_weekend_tariff_class":
        return f"{how.capitalize()} | Weekday/weekend tariff class{fixed_suffix}"

    if family == "weekday_weekend_tariff_class_building_type":
        return f"{how.capitalize()} | Weekday/weekend tariff class + building type{fixed_suffix}"

    return f"{base_case}{fixed_suffix}"


family_color = {
    "time_varying": "black",
    "tariff_class": "tab:blue",
    "tariff_class_building_type": "tab:orange",
    "weekday_weekend_tariff_class": "tab:green",
    "weekday_weekend_tariff_class_building_type": "tab:red",
}


marker_by_how = {
    "time_varying": "o",
    "monthly": "s",
    "seasonal": "^",
    "yearly": "D",
    "hourly": "p",
    "unknown": "o",
}


def get_marker_and_style(case: str) -> str:
    """
    Return marker for a case.
    Fixed cases get different markers to distinguish from non-fixed.
    
    Mapping:
        circle (o) → diamond (D) when fixed
        square (s) → up triangle (^) when fixed
        up triangle (^) → down triangle (v) when fixed
        diamond (D) → square (s) when fixed
        pentagon (p) → star (*) when fixed
    """
    how = case_how(case)
    is_fixed = case_is_fixed(case)
    
    base_marker = marker_by_how.get(how, "o")
    
    # Map: base marker → (non-fixed, fixed)
    marker_map = {
        "o": ("o", "D"),          # circle → diamond
        "s": ("s", "^"),          # square → up triangle
        "^": ("^", "v"),          # up triangle → down triangle
        "D": ("D", "s"),          # diamond → square
        "p": ("p", "*"),          # pentagon → star
    }
    
    non_fixed_marker, fixed_marker = marker_map.get(
        base_marker,
        (base_marker, "X")
    )
    
    marker = fixed_marker if is_fixed else non_fixed_marker
    
    return marker


# =============================================================================
# REFERENCE CUSTOMER SELECTION
# =============================================================================

def pick_reference_ids(
    pool_key: str,
    tariff_class: Optional[str]
) -> np.ndarray:
    """
    Select one stable customer ID set for both reference rates.

    Preference:
        1. time_varying at multiplier 0
        2. first available case/multiplier
    """

    # First preference: time_varying, multiplier 0
    time_varying_zero = data.get(
        "time_varying",
        {}
    ).get(0)

    if time_varying_zero is not None:
        df = time_varying_zero.get(
            pool_key,
            pd.DataFrame()
        ).copy()

        if tariff_class is not None and not df.empty:
            df = df[
                df["tariff_class"] == tariff_class
            ]

        if not df.empty:
            return df["Customer ID"].unique()

    # Fallback: first available case/multiplier
    for case in cases_to_compare:
        for mult in bl_mult_list:
            record = data.get(case, {}).get(mult)

            if record is None:
                continue

            df = record.get(
                pool_key,
                pd.DataFrame()
            ).copy()

            if tariff_class is not None and not df.empty:
                df = df[
                    df["tariff_class"] == tariff_class
                ]

            if not df.empty:
                return df["Customer ID"].unique()

    return np.array([])


# =============================================================================
# DISCRETE COLOR MAP
# =============================================================================

def build_mult_color_map(
    mult_values,
    cmap_name="BrBG",
    reverse=False
):
    """
    Build a discrete color map for multiplier values.
    """

    mult_values = sorted(mult_values)
    n_colors = len(mult_values)

    cmap_name_final = cmap_name

    if reverse:
        cmap_name_final += "_r"

    try:
        base_cmap = mpl.colormaps[cmap_name_final]
    except KeyError:
        print(
            f"Colormap {cmap_name_final} was not found. "
            "Using viridis instead."
        )
        base_cmap = mpl.colormaps["viridis"]

    cmap = base_cmap.resampled(n_colors)

    colors = [
        cmap(index)
        for index in range(n_colors)
    ]

    mult_to_color = dict(
        zip(mult_values, colors)
    )

    values = np.asarray(
        mult_values,
        dtype=float
    )

    if n_colors == 1:
        boundaries = np.array(
            [
                values[0] - 0.5,
                values[0] + 0.5,
            ]
        )

    else:
        midpoints = (
            values[:-1] + values[1:]
        ) / 2.0

        boundaries = np.concatenate(
            [
                [
                    values[0]
                    - (midpoints[0] - values[0])
                ],
                midpoints,
                [
                    values[-1]
                    + (values[-1] - midpoints[-1])
                ],
            ]
        )

    norm = mpl.colors.BoundaryNorm(
        boundaries,
        ncolors=n_colors
    )

    return (
        cmap,
        mult_to_color,
        norm,
        boundaries,
    )


# =============================================================================
# PLOTTING FUNCTION
# =============================================================================

def plot_2d_color_by_mult(
    pool_key: str,
    tariff_class: Optional[str],
    title: str,
    out_png: Path
):
    """
    Plot mean BillVolatility versus mean Bills.

    X-axis:
        Mean BillVolatility

    Y-axis:
        Mean Bills

    Subscription cases:
        Face color = baseline-demand multiplier
        Marker shape = case type (aggregation method)
        Marker shape variant = fixed vs non-fixed
        Edge color = case family

    Reference cases:
        Flat Rate = black X
        Transactive Rate = magenta star
    """

    fig, ax = plt.subplots(
        figsize=(12, 8)
    )

    (
        cmap,
        mult_to_color,
        norm,
        boundaries,
    ) = build_mult_color_map(
        bl_mult_list,
        cmap_name=COLORBREWER_CMAP_NAME,
        reverse=COLORBREWER_REVERSE,
    )

    # -------------------------------------------------------------------------
    # Plot subscription cases
    # -------------------------------------------------------------------------

    for case in cases_to_compare:
        family = case_family(case)
        how = case_how(case)
        is_fixed = case_is_fixed(case)

        marker = get_marker_and_style(case)

        edge_color = family_color.get(
            family,
            "black"
        )

        for mult in bl_mult_list:
            record = data.get(case, {}).get(mult)

            if record is None:
                continue

            df_pool = record.get(pool_key)

            if df_pool is None or df_pool.empty:
                continue

            if tariff_class is not None:
                df_pool = df_pool[
                    df_pool["tariff_class"] == tariff_class
                ]

            if df_pool.empty:
                continue

            # Remove rows with missing plotting values
            df_pool = df_pool.dropna(
                subset=[
                    "BillVolatility",
                    "Bills",
                ]
            )

            if df_pool.empty:
                continue

            x, y = means(df_pool)

            ax.scatter(
                x,
                y,
                s=130 if case == "time_varying" else 95,
                marker=marker,
                facecolors=mult_to_color[mult],
                edgecolors=edge_color,
                linewidths=2.4 if case == "time_varying" else 1.8,
                alpha=0.9,
                zorder=3,
            )

    # -------------------------------------------------------------------------
    # Select stable reference customer IDs
    # -------------------------------------------------------------------------

    reference_ids = pick_reference_ids(
        pool_key=pool_key,
        tariff_class=tariff_class,
    )

    # -------------------------------------------------------------------------
    # Flat-rate reference
    # -------------------------------------------------------------------------

    if len(reference_ids) > 0:
        flat_reference = flat_rate_subset_by_ids(
            reference_ids
        )

        if tariff_class is not None:
            flat_reference = flat_reference[
                flat_reference["tariff_class"] == tariff_class
            ]

        flat_reference = flat_reference.dropna(
            subset=[
                "BillVolatility",
                "Bills",
            ]
        )

        if not flat_reference.empty:
            flat_x, flat_y = means(
                flat_reference
            )

            ax.scatter(
                flat_x,
                flat_y,
                s=210,
                marker="X",
                facecolor="black",
                edgecolor="white",
                linewidth=0.9,
                alpha=0.95,
                zorder=6,
            )

    # -------------------------------------------------------------------------
    # Transactive-rate reference
    # -------------------------------------------------------------------------

    if len(reference_ids) > 0:
        transactive_reference = (
            transactive_rate_subset_by_ids(reference_ids)
        )

        if tariff_class is not None:
            transactive_reference = transactive_reference[
                transactive_reference["tariff_class"] == tariff_class
            ]

        transactive_reference = transactive_reference.dropna(
            subset=[
                "BillVolatility",
                "Bills",
            ]
        )

        if not transactive_reference.empty:
            transactive_x, transactive_y = means(
                transactive_reference
            )

            ax.scatter(
                transactive_x,
                transactive_y,
                s=240,
                marker="*",
                facecolor="magenta",
                edgecolor="black",
                linewidth=1.0,
                alpha=0.95,
                zorder=7,
            )

    # -------------------------------------------------------------------------
    # Axes
    # -------------------------------------------------------------------------

    ax.set_xlabel("Mean Bill Volatility")
    ax.set_ylabel("Mean Bills ($/MWh)")
    ax.set_title(title)

    ax.grid(
        True,
        which="major",
        color="gray",
        alpha=0.6,
        linewidth=0.8,
    )

    ax.set_axisbelow(True)

    # -------------------------------------------------------------------------
    # Discrete colorbar
    # -------------------------------------------------------------------------

    scalar_map = ScalarMappable(
        norm=norm,
        cmap=cmap,
    )

    scalar_map.set_array([])

    colorbar = fig.colorbar(
        scalar_map,
        ax=ax,
        pad=0.02,
        boundaries=boundaries,
        ticks=bl_mult_list,
        spacing="proportional",
    )

    colorbar.set_label(
        "Baseline demand multiplier"
    )

    # -------------------------------------------------------------------------
    # Custom legend
    # -------------------------------------------------------------------------

    proxies = []
    labels = []

    for case in cases_to_compare:
        family = case_family(case)
        label = case_label(case)
        marker = get_marker_and_style(case)

        edge_color = family_color.get(
            family,
            "black"
        )

        proxies.append(
            Line2D(
                [],
                [],
                linestyle="None",
                marker=marker,
                markerfacecolor="white",
                markeredgecolor=edge_color,
                markeredgewidth=2,
                markersize=9,
            )
        )

        labels.append(label)

    # Flat-rate legend item
    proxies.append(
        Line2D(
            [],
            [],
            linestyle="None",
            marker="X",
            markerfacecolor="black",
            markeredgecolor="white",
            markersize=10,
        )
    )

    labels.append("Flat Rate")

    # Transactive-rate legend item
    proxies.append(
        Line2D(
            [],
            [],
            linestyle="None",
            marker="*",
            markerfacecolor="magenta",
            markeredgecolor="black",
            markersize=13,
        )
    )

    labels.append("Transactive Rate")

    # Remove duplicate labels while preserving order
    unique_legend = {}

    for label, proxy in zip(labels, proxies):
        if label not in unique_legend:
            unique_legend[label] = proxy

    ax.legend(
        unique_legend.values(),
        unique_legend.keys(),
        fontsize=8,
        ncol=2,
        loc="best",
        frameon=True,
    )

    # -------------------------------------------------------------------------
    # Save figure
    # -------------------------------------------------------------------------
    out_png.parent.mkdir(parents=True, exist_ok=True)

    fig.tight_layout()

    fig.savefig(
        out_png,
        dpi=150,
        bbox_inches="tight",
    )

    plt.close(fig)

    print(f"Saved: {out_png}")


# =============================================================================
# STEP 3: ALL TARIFF CLASSES
# =============================================================================

plot_2d_color_by_mult(
    pool_key="p",
    tariff_class=None,
    title=(
        "2D Pareto | All cases and multipliers | "
        "Participating | All tariff classes"
    ),
    out_png=(
        output_dir
        / "step3_2d_participating_all_tariffs_color_by_mult.png"
    ),
)

plot_2d_color_by_mult(
    pool_key="np",
    tariff_class=None,
    title=(
        "2D Pareto | All cases and multipliers | "
        "Non-Participating | All tariff classes"
    ),
    out_png=(
        output_dir
        / "step3_2d_nonparticipating_all_tariffs_color_by_mult.png"
    ),
)


# =============================================================================
# STEP 4: INDIVIDUAL TARIFF CLASSES
# =============================================================================

for tariff_class in tariff_classes_step4:

    plot_2d_color_by_mult(
        pool_key="p",
        tariff_class=tariff_class,
        title=(
            "2D Pareto | All cases and multipliers | "
            f"Participating | {tariff_class.capitalize()}"
        ),
        out_png=(
            output_dir
            / (
                f"step4_2d_participating_{tariff_class}"
                "_color_by_mult.png"
            )
        ),
    )

    plot_2d_color_by_mult(
        pool_key="np",
        tariff_class=tariff_class,
        title=(
            "2D Pareto | All cases and multipliers | "
            f"Non-Participating | {tariff_class.capitalize()}"
        ),
        out_png=(
            output_dir
            / (
                f"step4_2d_nonparticipating_{tariff_class}"
                "_color_by_mult.png"
            )
        ),
    )


print("\nDone. All plots were saved to:")
print(output_dir)