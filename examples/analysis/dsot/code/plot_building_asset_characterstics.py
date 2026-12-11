"""
DSO+T subscription rate analysis: three families of plots from one loader.

FAMILY A - Per-asset Pareto (all multipliers)
    One figure per  case x pool x tariff_class x asset
    x = mean Bill Volatility, y = mean Bills
    shape = asset category, fill = baseline multiplier
    gray dashes = multiplier path, purple dots = flat-to-transactive gap

FAMILY B - Cross-asset comparison (single multiplier)
    One figure per  case x pool x tariff_class
    x = mean Bill Volatility, y = mean Bills
    color = asset, shape and fill = level position within the asset
    dashed guide = level progression, hexagons = population means

FAMILY C - Bill savings vs reference rates (all multipliers)
    One two-panel figure per  case x pool x tariff_class x asset
    left panel = savings vs flat rate, right panel = savings vs transactive
    y = mean bill savings, computed per customer then averaged by category

Savings convention throughout:
    savings = reference_bill - subscription_bill
    positive means the subscription design is cheaper than the reference

Each family writes its own summary CSV of every plotted value.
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
# CONFIGURATION
# =============================================================================

# ---- Which plot families to generate --------------------------------------
RUN_PARETO = True              # Family A
RUN_ASSET_IMPACT = True  # Family B
RUN_SAVINGS = True             # Family C

# ---- Paths -----------------------------------------------------------------
#   <PROJECT_ROOT>/                      e.g. C:\Rate Ananlysis Work\Sub
#     tesp/examples/analysis/dsot/code/<this file>
#     Rates_Scenario/<SCENARIO>/<RESULTS_SUBFOLDER>/   <- mult*_* case folders
#     Rates_Scenario/flat-rate/post/                   <- flat reference
SCRIPT_DIR = Path(__file__).resolve().parent         # .../dsot/code
PROJECT_ROOT = SCRIPT_DIR.parents[4]                 # .../Sub

RATES_ROOT = Path(os.environ.get("RATES_SCENARIO_DIR",
                                 PROJECT_ROOT / "Rates_Scenario_old"))

# ---- USER CHOICE: which rate scenario, and which results subfolder ---------
# SCENARIO must be a folder under Rates_Scenario ("Subscription" or "Options").
# RESULTS_SUBFOLDER is the folder inside it holding the mult*_* case dirs.
SCENARIO = "Subscription"                            # or "Options"
RESULTS_SUBFOLDER = "Subscription_deliverable_results_sept"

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

# ---- Cases to process ------------------------------------------------------
cases_to_compare = [
    "yearly_tariff_class_building_type",
    # "monthly_tariff_class_building_type",
    # "seasonal_tariff_class_building_type",
    # "yearly_tariff_class",
    # "monthly_tariff_class",
    # "seasonal_tariff_class",
    # "time_varying",
]

# ---- Features --------------------------------------------------------------
assets = [
    "income_level",
    "heating",
    "batt_participating",
    "ev_participating",
    "pv_participating",
    # "hvac_participating",
    # "wh_participating",
]

# ---- Baseline demand multipliers, low to high -----------------------------
bl_mult_list = [0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2]

# ---- Fixed-charge factors, matching the runner's
#        folder = f"mult{bl_mult}_{mult_case}_fixed{factor}"
#      Use [None] if a results tree has no _fixed* suffix. -----------------
fixed_charge_factor_list = [0]

# ---- The single multiplier used by Family B -------------------------------
comparison_mult = 0.6

# ---- Customer pools: "p" = participating, "np" = non-participating --------
pool_keys = [
    "p",
    # "np",
]

# ---- Tariff classes. Use None inside the list for "all tariff classes". ---
tariff_classes = [
    "residential",
    # "commercial",
    # "industrial",
    # None,
]

dso_filter = 1

base_columns = [
    "Customer ID",
    "BillVolatility",
    "tariff_class",
    "Bills",
    "cust_participating",
    "dso",
]

# ---- Group-size and category guards ---------------------------------------
min_group_size = 5
max_feature_categories = 8

# ---- Family A toggles ------------------------------------------------------
show_progression_lines = True
show_reference_by_category = True
show_reference_aggregate = True
show_reference_pair_links = True
show_aggregate_pair_link = True

# ---- Family B toggles ------------------------------------------------------
show_level_guide = True
show_population_markers = True
show_rate_references = True

# ---- Family C options ------------------------------------------------------
# x axis metric for the savings panels:
#   "volatility"         = mean Bill Volatility under the subscription run
#   "volatility_savings" = reference volatility minus subscription volatility
x_metric = "volatility"

share_savings_y_axis = True

# ---- Output ----------------------------------------------------------------
output_root = base_dir / "plot"

pareto_dir = output_root / "pareto"
comparison_dir = output_root / "asset_impact"
savings_dir = output_root / "savings"

pareto_csv = pareto_dir / "pareto_plot_values.csv"
comparison_csv = comparison_dir / "asset_impact_values.csv"
savings_csv = savings_dir / "savings_plot_values.csv"

PARETO_FIG_SIZE = (13.5, 9.0)
COMPARISON_FIG_SIZE = (13.5, 9.0)
SAVINGS_FIG_SIZE = (17.0, 8.5)
FIG_DPI = 300

# ---- Colors ----------------------------------------------------------------

# Multiplier fill ramp
COLORBREWER_CMAP_NAME = "BrBG"
COLORBREWER_REVERSE = False

# Navy keeps the flat rate clear of the dark teal end of BrBG
FLAT_RATE_COLOR = "#0b3d91"
TRANSACTIVE_COLOR = "#e500e5"

PROGRESSION_COLOR = "0.45"
REFERENCE_LINK_COLOR = "#6a4c93"

ALL_PARTICIPATING_COLOR = "0.15"
ALL_CUSTOMERS_COLOR = "0.85"

# Explicit per-asset colors for Family B, so nothing collides with the
# gray population markers and a asset keeps its color when the asset
# list changes length.
FEATURE_COLORS = {
    "income_level": "#1f77b4",        # blue
    "heating": "#d62728",             # red
    "batt_participating": "#2ca02c",  # green
    "ev_participating": "#9467bd",    # purple
    "pv_participating": "#ff7f0e",    # orange
    "hvac_participating": "#17becf",  # cyan
    "wh_participating": "#8c564b",    # brown
}

FEATURE_FALLBACK_COLORS = [
    "#e377c2",
    "#bcbd22",
    "#393b79",
    "#7f3b08",
]


# =============================================================================
# FOLDER HELPERS
# =============================================================================

def multiplier_text(value) -> str:
    """Convert a multiplier to folder-friendly text, e.g. 1.0 -> '1'."""
    value = float(value)
    return str(int(value)) if value.is_integer() else str(value)


def possible_case_directories(case: str, multiplier) -> list[Path]:
    """Support mult0.2_case_fixed0, mult_0.2_case_fixed0, and the
    suffix-free mult0.2_case / mult_0.2_case folder names."""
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

    return [base_dir / name for name in dict.fromkeys(folder_names)]

def find_case_csv(case: str, multiplier) -> Optional[Path]:
    """Find the master CSV for a case/multiplier combination."""
    for case_dir in possible_case_directories(case, multiplier):
        csv_path = case_dir / csv_filename

        if csv_path.exists():
            return csv_path

    return None


def safe_name(value) -> str:
    """Make a string safe for use in a file name."""
    text = str(value).strip().lower()

    for character in [" ", "/", "\\", ":", "*", "?", '"', "<", ">", "|", "."]:
        text = text.replace(character, "_")

    while "__" in text:
        text = text.replace("__", "_")

    return text.strip("_") or "na"


# =============================================================================
# DATA HELPERS
# =============================================================================

BOOL_MAP = {
    "true": 1,
    "t": 1,
    "yes": 1,
    "y": 1,
    "1": 1,
    "1.0": 1,
    "false": 0,
    "f": 0,
    "no": 0,
    "n": 0,
    "0": 0,
    "0.0": 0,
}


def participation_flag(series: pd.Series) -> pd.Series:
    """Convert boolean, string, or numeric participation values to 1 or 0."""
    return series.astype(str).str.strip().str.lower().map(BOOL_MAP)


def normalize_feature(series: pd.Series) -> pd.Series:
    """
    Normalize a asset column into readable string categories.

    Boolean-like columns become "No" / "Yes"; other columns are kept as
    trimmed strings.
    """
    cleaned = series.astype(str).str.strip()
    cleaned = cleaned.replace({"": np.nan, "nan": np.nan, "None": np.nan})

    mapped = cleaned.str.lower().map(BOOL_MAP)
    non_missing = cleaned.notna()

    if non_missing.any() and mapped[non_missing].notna().all():
        return mapped.map({1: "Yes", 0: "No"})

    return cleaned


def read_case_csv(
    csv_path: Path,
    feature_columns: list[str],
) -> pd.DataFrame:
    """Read a master customer CSV, apply the DSO filter, normalize assets."""
    df = pd.read_csv(csv_path)

    missing_base = [
        column for column in base_columns
        if column not in df.columns
    ]

    if missing_base:
        raise ValueError(
            f"{csv_path} is missing required columns: {missing_base}"
        )

    available = [
        column for column in feature_columns
        if column in df.columns
    ]

    df = df[base_columns + available].copy()

    df["dso"] = pd.to_numeric(df["dso"], errors="coerce")
    df["BillVolatility"] = pd.to_numeric(
        df["BillVolatility"], errors="coerce"
    )
    df["Bills"] = pd.to_numeric(df["Bills"], errors="coerce")

    df = df[df["dso"] == dso_filter].copy()

    df["tariff_class"] = (
        df["tariff_class"].astype(str).str.strip().str.lower()
    )

    df["participating"] = participation_flag(df["cust_participating"])

    # Normalized join key, used by the savings family
    df["customer_key"] = df["Customer ID"].astype(str).str.strip()

    for column in available:
        df[column] = normalize_feature(df[column])

    return df.dropna(subset=["BillVolatility", "Bills"]).copy()


def apply_plot_filters(
    df: pd.DataFrame,
    pool_key: Optional[str],
    tariff_class: Optional[str],
) -> pd.DataFrame:
    """Filter a loaded frame by customer pool and tariff class."""
    out = df

    if pool_key == "p":
        out = out[out["participating"] == 1]
    elif pool_key == "np":
        out = out[out["participating"] == 0]
    elif pool_key is not None:
        raise ValueError("pool_key must be 'p', 'np', or None")

    if tariff_class is not None:
        out = out[out["tariff_class"] == tariff_class.lower()]

    return out.copy()


def means(df: pd.DataFrame) -> tuple[float, float]:
    """Return mean BillVolatility and mean Bills."""
    return (
        float(df["BillVolatility"].mean()),
        float(df["Bills"].mean()),
    )


def subset_by_customer_ids(df: pd.DataFrame, customer_ids) -> pd.DataFrame:
    """Match customer IDs as stripped strings."""
    ids = pd.Index(customer_ids).astype(str).str.strip()
    return df[df["customer_key"].isin(ids)].copy()


def build_savings_frame(
    df_subscription: pd.DataFrame,
    df_reference: pd.DataFrame,
    asset: str,
) -> pd.DataFrame:
    """
    Join a subscription run to a reference run on Customer ID and compute
    per-customer savings.

    Each row is one customer paired with their own reference bill, so a
    category is always compared against itself: EV customers against the
    EV customers' reference bills, non-EV against non-EV.

    savings = reference_bill - subscription_bill
        positive means the subscription design is cheaper
    """
    left = df_subscription[
        ["customer_key", "Bills", "BillVolatility", asset]
    ].rename(
        columns={
            "Bills": "sub_bills",
            "BillVolatility": "sub_volatility",
        }
    )

    right = df_reference[
        ["customer_key", "Bills", "BillVolatility"]
    ].rename(
        columns={
            "Bills": "ref_bills",
            "BillVolatility": "ref_volatility",
        }
    )

    left = left.drop_duplicates(subset="customer_key")
    right = right.drop_duplicates(subset="customer_key")

    merged = left.merge(right, on="customer_key", how="inner")

    if merged.empty:
        return merged

    merged["savings"] = merged["ref_bills"] - merged["sub_bills"]
    merged["volatility_savings"] = (
        merged["ref_volatility"] - merged["sub_volatility"]
    )

    return merged.dropna(subset=["savings", asset])


def savings_point(group: pd.DataFrame) -> dict:
    """Summarize one asset category of a savings frame."""
    if x_metric == "volatility_savings":
        x_value = float(group["volatility_savings"].mean())
    else:
        x_value = float(group["sub_volatility"].mean())

    savings = group["savings"]

    return {
        "x": x_value,
        "y": float(savings.mean()),
        "savings_std": (
            float(savings.std(ddof=1)) if len(savings) > 1 else 0.0
        ),
        "win_rate": float((savings > 0).mean()),
        "n": int(len(group)),
        "mean_sub_bills": float(group["sub_bills"].mean()),
        "mean_ref_bills": float(group["ref_bills"].mean()),
        "mean_sub_volatility": float(group["sub_volatility"].mean()),
        "mean_ref_volatility": float(group["ref_volatility"].mean()),
    }


# =============================================================================
# CATEGORY ORDERING AND MARKERS
# =============================================================================

CATEGORY_RANK = {
    "no": 0,
    "none": 0,
    "yes": 1,
    "low": 0,
    "lower": 0,
    "middle": 1,
    "mid": 1,
    "moderate": 1,
    "upper": 2,
    "high": 2,
    "gas": 0,
    "heat_pump": 1,
    "heatpump": 1,
    "resistance": 2,
    "electric": 2,
}

MARKER_CYCLE = ["o", "s", "^", "D", "P", "v", "X", "*"]

# Family B keys shape and fill to level position, so the 1st level looks
# the same whether a asset has two levels or three.
LEVEL_MARKERS = ["o", "^", "s", "D", "P", "X"]
LEVEL_FILL_ALPHAS = [0.0, 0.45, 1.0]

LEVEL_ORDINALS = [
    "1st level",
    "2nd level",
    "3rd level",
    "4th level",
    "5th level",
    "6th level",
]


def sort_categories(values) -> list[str]:
    """Order asset categories using a known rank, then alphabetically."""
    return sorted(
        {str(value) for value in values},
        key=lambda value: (
            CATEGORY_RANK.get(value.lower(), 99),
            value.lower(),
        ),
    )


def build_marker_map(categories: list[str]) -> dict[str, str]:
    """Assign one marker shape per asset category."""
    return {
        category: MARKER_CYCLE[index % len(MARKER_CYCLE)]
        for index, category in enumerate(categories)
    }


def level_style(index: int) -> tuple[str, float]:
    """Return the marker and fill opacity for a level position."""
    marker = LEVEL_MARKERS[index % len(LEVEL_MARKERS)]

    if index < len(LEVEL_FILL_ALPHAS):
        fill_alpha = LEVEL_FILL_ALPHAS[index]
    else:
        fill_alpha = 1.0

    return marker, fill_alpha


def level_face_color(color, fill_alpha: float):
    """Resolve a marker face color for a given fill opacity."""
    if fill_alpha == 0.0:
        return "white"

    return mpl.colors.to_rgba(color, fill_alpha)


def level_ordinal(index: int) -> str:
    """Return a readable name for a level position."""
    if index < len(LEVEL_ORDINALS):
        return LEVEL_ORDINALS[index]

    return f"level {index + 1}"


# =============================================================================
# LABEL HELPERS
# =============================================================================

def pool_label(pool_key: Optional[str]) -> str:
    """Human-readable pool name."""
    if pool_key == "p":
        return "Participating"

    if pool_key == "np":
        return "Non-Participating"

    return "All customers"


def feature_label(asset: str) -> str:
    """Human-readable asset name."""
    pretty = asset.replace("_participating", "").replace("_", " ").strip()

    overrides = {
        "income level": "Income",
        "hvac": "HVAC",
        "wh": "Water heater",
        "batt": "Battery",
        "ev": "EV",
        "pv": "PV",
    }

    return overrides.get(pretty.lower(), pretty.title())


def category_label(category: str) -> str:
    """Tidy a category value for display."""
    return str(category).replace("_", " ").strip().title()


def named_category_label(asset: str, category: str) -> str:
    """Tidy a category value, naming the asset when the value is Yes/No."""
    tidy = category_label(category)

    if tidy in {"Yes", "No"}:
        name = feature_label(asset)
        return name if tidy == "Yes" else f"No {name}"

    return tidy


def tariff_label(tariff_class: Optional[str]) -> str:
    """Human-readable tariff-class name."""
    if tariff_class is None:
        return "All tariff classes"

    return tariff_class.capitalize()


def savings_x_axis_label() -> str:
    """Axis label for the configured savings x metric."""
    if x_metric == "volatility_savings":
        return "Volatility reduction vs reference (positive = steadier)"

    return "Mean Bill Volatility"


# =============================================================================
# DISCRETE COLOR MAP
# =============================================================================

def build_mult_color_map(mult_values, cmap_name: str, reverse: bool):
    """Build a discrete multiplier color map, normalization, and boundaries."""
    mult_values = sorted(mult_values)
    n_colors = len(mult_values)

    cmap_name_final = cmap_name + ("_r" if reverse else "")

    try:
        base_cmap = mpl.colormaps[cmap_name_final]
    except KeyError:
        print(f"Colormap {cmap_name_final!r} not found; using viridis.")
        base_cmap = mpl.colormaps["viridis"]

    cmap = base_cmap.resampled(n_colors)
    colors = [cmap(index) for index in range(n_colors)]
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


cmap, mult_to_color, mult_norm, mult_boundaries = build_mult_color_map(
    bl_mult_list,
    cmap_name=COLORBREWER_CMAP_NAME,
    reverse=COLORBREWER_REVERSE,
)


def add_multiplier_colorbar(fig, target_axes):
    """Attach the shared discrete multiplier colorbar."""
    scalar_map = ScalarMappable(norm=mult_norm, cmap=cmap)
    scalar_map.set_array([])

    colorbar = fig.colorbar(
        scalar_map,
        ax=target_axes,
        pad=0.02,
        boundaries=mult_boundaries,
        ticks=bl_mult_list,
        spacing="proportional",
    )

    colorbar.set_label("Baseline demand multiplier")

    return colorbar


# =============================================================================
# LOAD SUBSCRIPTION DATA ONCE
# =============================================================================

if not base_dir.exists():
    raise FileNotFoundError(f"Base directory not found:\n{base_dir}")

output_root.mkdir(parents=True, exist_ok=True)

if not (RUN_PARETO or RUN_ASSET_IMPACT or RUN_SAVINGS):
    raise RuntimeError(
        "All three plot families are disabled. Enable at least one of "
        "RUN_PARETO, RUN_ASSET_IMPACT, or RUN_SAVINGS."
    )

print(f"Base directory:\n  {base_dir}")
print(
    "Families enabled: "
    f"Pareto={RUN_PARETO}, "
    f"Comparison={RUN_ASSET_IMPACT}, "
    f"Savings={RUN_SAVINGS}"
)

if RUN_ASSET_IMPACT and comparison_mult not in bl_mult_list:
    print(
        f"\n[WARN] comparison_mult={comparison_mult} is not in "
        "bl_mult_list; it will be loaded on its own."
    )

load_mults = list(bl_mult_list)

if RUN_ASSET_IMPACT and comparison_mult not in load_mults:
    load_mults.append(comparison_mult)

print()

data: dict[str, dict[float, pd.DataFrame]] = {}
missing_cases = []

for case in cases_to_compare:
    data[case] = {}

    for mult in load_mults:
        csv_path = find_case_csv(case, mult)

        if csv_path is None:
            missing_cases.append((case, mult))
            print(f"[MISSING] {case} @ mult={mult}")
            continue

        try:
            df_case = read_case_csv(csv_path, assets)
        except Exception as error:
            print(f"[ERROR] {csv_path}: {error}")
            continue

        if df_case.empty:
            print(f"[EMPTY] {case} @ mult={mult}: {csv_path}")
            continue

        data[case][mult] = df_case
        print(f"[LOADED] {case} @ mult={mult}: {len(df_case):,} rows")

if not any(data[case] for case in data):
    raise RuntimeError(
        "No subscription data loaded. Check base_dir, folder names, "
        "cases_to_compare, and bl_mult_list."
    )

available_features = [
    asset for asset in assets
    if any(
        asset in df.columns
        for case_data in data.values()
        for df in case_data.values()
    )
]

missing_features = [
    asset for asset in assets
    if asset not in available_features
]

if missing_features:
    print(f"\n[WARN] Features not found in any CSV: {missing_features}")

if not available_features:
    raise RuntimeError("None of the requested assets exist in the data.")


# =============================================================================
# LOAD REFERENCE RATES ONCE
# =============================================================================

def load_reference_file(path: Path, label: str) -> Optional[pd.DataFrame]:
    """Load a reference-rate CSV with the DSO filter only."""
    if not path.exists():
        print(f"[WARN] {label} CSV not found: {path}")
        return None

    try:
        df_ref = read_case_csv(path, assets)
    except Exception as error:
        print(f"[WARN] Could not read {label} CSV: {error}")
        return None

    if df_ref.empty:
        print(f"[WARN] {label} CSV has no rows for dso == {dso_filter}.")
        return None

    print(f"[LOADED] {label} reference: {len(df_ref):,} rows")
    return df_ref


print()
flat_rate_all = load_reference_file(flat_rate_csv, "Flat rate")
transactive_rate_all = load_reference_file(
    transactive_rate_csv,
    "Transactive rate",
)

if RUN_SAVINGS and flat_rate_all is None and transactive_rate_all is None:
    print(
        "\n[WARN] Neither reference rate loaded, so the savings family "
        "will be skipped."
    )


# ---- Family B asset colors ----------------------------------------------

feature_to_color = {}
fallback_index = 0

for asset in available_features:
    if asset in FEATURE_COLORS:
        feature_to_color[asset] = FEATURE_COLORS[asset]
    else:
        feature_to_color[asset] = FEATURE_FALLBACK_COLORS[
            fallback_index % len(FEATURE_FALLBACK_COLORS)
        ]
        fallback_index += 1

        print(
            f"[INFO] No explicit color for {asset!r}; using "
            f"{feature_to_color[asset]}. Add it to FEATURE_COLORS "
            "to pin it down."
        )


# =============================================================================
# FAMILY A: PER-ASSET PARETO, ALL MULTIPLIERS
# =============================================================================

def plot_pareto_feature(
    case: str,
    pool_key: Optional[str],
    tariff_class: Optional[str],
    asset: str,
) -> list[dict]:
    """Draw one per-asset Pareto figure across all multipliers."""
    case_data = data.get(case, {})

    subscription_frames: dict[float, pd.DataFrame] = {}

    for mult in sorted(bl_mult_list):
        df_mult = case_data.get(mult)

        if df_mult is None or asset not in df_mult.columns:
            continue

        df_subset = apply_plot_filters(df_mult, pool_key, tariff_class)
        df_subset = df_subset.dropna(subset=[asset])

        if df_subset.empty:
            continue

        subscription_frames[mult] = df_subset

    if not subscription_frames:
        return []

    categories = sort_categories(
        value
        for df_subset in subscription_frames.values()
        for value in df_subset[asset].dropna().unique()
    )

    if not categories:
        return []

    if len(categories) > max_feature_categories:
        print(
            f"[SKIP] {asset}: {len(categories)} categories exceeds "
            f"max_feature_categories={max_feature_categories}"
        )
        return []

    marker_map = build_marker_map(categories)

    reference_mult = next(iter(subscription_frames))
    reference_ids = (
        subscription_frames[reference_mult]["customer_key"]
        .dropna()
        .unique()
    )

    reference_specs = []

    for df_all, face_color, label in [
        (flat_rate_all, FLAT_RATE_COLOR, "Flat rate"),
        (transactive_rate_all, TRANSACTIVE_COLOR, "Transactive rate"),
    ]:
        if df_all is None or asset not in df_all.columns:
            continue

        # Reference rows are matched by customer ID, so the pool filter is
        # intentionally not applied here.
        df_ref = apply_plot_filters(df_all, None, tariff_class)
        df_ref = subset_by_customer_ids(df_ref, reference_ids)
        df_ref = df_ref.dropna(subset=[asset])

        if df_ref.empty:
            print(
                f"[WARN] No matching {label} customers for "
                f"{case} | {pool_key} | {tariff_label(tariff_class)} | "
                f"{asset}"
            )
            continue

        reference_specs.append((df_ref, face_color, label))

    fig, ax = plt.subplots(figsize=PARETO_FIG_SIZE)

    rows = []

    # ---- Multiplier progression paths -------------------------------------
    progression_drawn = False

    for category in categories:
        path_x = []
        path_y = []

        for mult in sorted(subscription_frames):
            group = subscription_frames[mult]
            group = group[group[asset] == category]

            if len(group) < min_group_size:
                continue

            x, y = means(group)
            path_x.append(x)
            path_y.append(y)

        if show_progression_lines and len(path_x) >= 2:
            ax.plot(
                path_x,
                path_y,
                color=PROGRESSION_COLOR,
                linestyle="--",
                linewidth=1.4,
                dashes=(5, 4),
                alpha=0.75,
                zorder=2,
            )

            progression_drawn = True

    # ---- Subscription markers ---------------------------------------------
    for mult in sorted(subscription_frames):
        df_subset = subscription_frames[mult]

        for category in categories:
            group = df_subset[df_subset[asset] == category]

            if len(group) < min_group_size:
                continue

            x, y = means(group)

            ax.scatter(
                x,
                y,
                s=150,
                marker=marker_map[category],
                facecolors=mult_to_color.get(mult, "0.6"),
                edgecolors="black",
                linewidths=1.3,
                alpha=0.97,
                zorder=4,
            )

            rows.append({
                "group": "subscription",
                "case": case,
                "pool": pool_key or "all",
                "tariff_class": tariff_class or "all",
                "asset": asset,
                "feature_value": category,
                "multiplier": mult,
                "mean_bill_volatility": x,
                "mean_bills": y,
                "n_customers": len(group),
            })

    # ---- Reference markers, per category ----------------------------------
    reference_points: dict[str, dict[str, tuple[float, float]]] = {}

    for df_ref, face_color, label in reference_specs:
        for category in categories:
            group = df_ref[df_ref[asset] == category]

            if len(group) < min_group_size:
                continue

            x, y = means(group)

            reference_points.setdefault(category, {})[label] = (x, y)

            if show_reference_by_category:
                ax.scatter(
                    x,
                    y,
                    s=165,
                    marker=marker_map[category],
                    facecolor=face_color,
                    edgecolor="white",
                    linewidth=1.6,
                    alpha=0.98,
                    zorder=6,
                )

            rows.append({
                "group": "reference_by_category",
                "case": safe_name(label),
                "pool": "all",
                "tariff_class": tariff_class or "all",
                "asset": asset,
                "feature_value": category,
                "multiplier": np.nan,
                "mean_bill_volatility": x,
                "mean_bills": y,
                "n_customers": len(group),
            })

    # ---- Links between the paired reference points ------------------------
    pair_link_drawn = False

    if show_reference_pair_links:
        for category in categories:
            pair = reference_points.get(category, {})

            if "Flat rate" not in pair or "Transactive rate" not in pair:
                continue

            flat_x, flat_y = pair["Flat rate"]
            trans_x, trans_y = pair["Transactive rate"]

            ax.plot(
                [flat_x, trans_x],
                [flat_y, trans_y],
                color=REFERENCE_LINK_COLOR,
                linestyle=":",
                linewidth=1.8,
                dashes=(1, 2),
                alpha=0.9,
                zorder=5,
            )

            pair_link_drawn = True

            rows.append({
                "group": "reference_pair_gap",
                "case": "flat_vs_transactive",
                "pool": "all",
                "tariff_class": tariff_class or "all",
                "asset": asset,
                "feature_value": category,
                "multiplier": np.nan,
                "mean_bill_volatility": trans_x - flat_x,
                "mean_bills": trans_y - flat_y,
                "n_customers": np.nan,
            })

    # ---- Reference aggregates ---------------------------------------------
    aggregate_drawn = []
    aggregate_points: dict[str, tuple[float, float]] = {}

    for df_ref, face_color, label in reference_specs:
        if not show_reference_aggregate:
            break

        aggregate_marker = "X" if label == "Flat rate" else "*"
        aggregate_size = 340 if label == "Flat rate" else 460

        x, y = means(df_ref)
        aggregate_points[label] = (x, y)

        ax.scatter(
            x,
            y,
            s=aggregate_size,
            marker=aggregate_marker,
            facecolor=face_color,
            edgecolor="white",
            linewidth=1.8,
            alpha=1.0,
            zorder=8,
        )

        aggregate_drawn.append((aggregate_marker, face_color, label))

        rows.append({
            "group": "reference_aggregate",
            "case": safe_name(label),
            "pool": "all",
            "tariff_class": tariff_class or "all",
            "asset": asset,
            "feature_value": "all",
            "multiplier": np.nan,
            "mean_bill_volatility": x,
            "mean_bills": y,
            "n_customers": len(df_ref),
        })

    if (
        show_aggregate_pair_link
        and "Flat rate" in aggregate_points
        and "Transactive rate" in aggregate_points
    ):
        flat_x, flat_y = aggregate_points["Flat rate"]
        trans_x, trans_y = aggregate_points["Transactive rate"]

        ax.plot(
            [flat_x, trans_x],
            [flat_y, trans_y],
            color=REFERENCE_LINK_COLOR,
            linestyle=":",
            linewidth=2.6,
            dashes=(1, 1.8),
            alpha=0.95,
            zorder=7,
        )

    if not rows:
        plt.close(fig)
        return []

    # ---- Axes --------------------------------------------------------------
    ax.set_xlabel("Mean Bill Volatility")
    ax.set_ylabel("Mean Bills ($/MWh)")
    ax.set_title(
        f"2D Pareto | {case} | {pool_label(pool_key)} | "
        f"{tariff_label(tariff_class)} | {feature_label(asset)}"
    )

    ax.grid(True, which="major", color="gray", alpha=0.45, linewidth=0.8)
    ax.set_axisbelow(True)

    add_multiplier_colorbar(fig, ax)

    # ---- Legend 1: category shapes ----------------------------------------
    shape_handles = [
        Line2D(
            [],
            [],
            linestyle="None",
            marker=marker_map[category],
            markerfacecolor="white",
            markeredgecolor="black",
            markeredgewidth=1.3,
            markersize=9,
            label=category_label(category),
        )
        for category in categories
    ]

    if progression_drawn:
        low_mult = multiplier_text(min(subscription_frames))
        high_mult = multiplier_text(max(subscription_frames))

        shape_handles.append(
            Line2D(
                [],
                [],
                color=PROGRESSION_COLOR,
                linestyle="--",
                linewidth=1.4,
                dashes=(5, 4),
                label=f"Multiplier path ({low_mult} to {high_mult})",
            )
        )

    shape_legend = ax.legend(
        handles=shape_handles,
        title=(
            f"{feature_label(asset)}\n"
            "(shape = category, fill = multiplier)"
        ),
        fontsize=8,
        title_fontsize=8,
        loc="upper right",
        frameon=True,
        framealpha=0.92,
    )

    ax.add_artist(shape_legend)

    # ---- Legend 2: reference rates ----------------------------------------
    reference_handles = []

    for marker, face_color, label in aggregate_drawn:
        reference_handles.append(
            Line2D(
                [],
                [],
                linestyle="None",
                marker=marker,
                markerfacecolor=face_color,
                markeredgecolor="white",
                markeredgewidth=1.4,
                markersize=14 if marker == "*" else 12,
                label=f"{label}, all {feature_label(asset).lower()}",
            )
        )

    if show_reference_by_category:
        for _, face_color, label in reference_specs:
            reference_handles.append(
                Line2D(
                    [],
                    [],
                    linestyle="None",
                    marker="o",
                    markerfacecolor=face_color,
                    markeredgecolor="white",
                    markeredgewidth=1.4,
                    markersize=10,
                    label=f"{label}, by category",
                )
            )

    if pair_link_drawn:
        reference_handles.append(
            Line2D(
                [],
                [],
                color=REFERENCE_LINK_COLOR,
                linestyle=":",
                linewidth=1.8,
                dashes=(1, 2),
                label="Flat to transactive, same category",
            )
        )

    if reference_handles:
        ax.legend(
            handles=reference_handles,
            title="Reference rates",
            fontsize=8,
            title_fontsize=8,
            loc="lower left",
            frameon=True,
            framealpha=0.92,
        )

    # ---- Save --------------------------------------------------------------
    out_png = (
        pareto_dir
        / safe_name(asset)
        / (
            f"pareto__{safe_name(case)}"
            f"__{safe_name(pool_key or 'all')}"
            f"__{safe_name(tariff_class or 'all')}"
            f"__{safe_name(asset)}.png"
        )
    )

    out_png.parent.mkdir(parents=True, exist_ok=True)

    fig.tight_layout()
    fig.savefig(out_png, dpi=FIG_DPI, bbox_inches="tight")
    plt.close(fig)

    print(f"[SAVED] {out_png}")

    return rows


# =============================================================================
# FAMILY B: CROSS-ASSET COMPARISON AT ONE MULTIPLIER
# =============================================================================

def plot_asset_impact(
    case: str,
    pool_key: Optional[str],
    tariff_class: Optional[str],
) -> list[dict]:
    """Draw one cross-asset comparison figure at comparison_mult."""
    df_case = data.get(case, {}).get(comparison_mult)

    if df_case is None:
        print(
            f"[SKIP] {case} has no data at mult={comparison_mult}, so the "
            "comparison figure cannot be drawn."
        )
        return []

    df_pool = apply_plot_filters(df_case, pool_key, tariff_class)

    if df_pool.empty:
        return []

    # ---- Per-asset level groups -----------------------------------------
    plot_specs = []

    for asset in available_features:
        if asset not in df_pool.columns:
            continue

        df_feature = df_pool.dropna(subset=[asset])

        if df_feature.empty:
            continue

        levels = sort_categories(df_feature[asset].unique())

        if len(levels) < 2:
            continue

        if len(levels) > max_feature_categories:
            print(
                f"[SKIP] {asset}: {len(levels)} levels exceeds "
                f"max_feature_categories={max_feature_categories}"
            )
            continue

        points = []

        for level in levels:
            group = df_feature[df_feature[asset] == level]

            if len(group) < min_group_size:
                continue

            x, y = means(group)

            points.append({
                "level": level,
                "x": x,
                "y": y,
                "n": len(group),
            })

        if len(points) < 2:
            continue

        plot_specs.append({
            "asset": asset,
            "levels": [point["level"] for point in points],
            "points": points,
        })

    if not plot_specs:
        return []

    fig, ax = plt.subplots(figsize=COMPARISON_FIG_SIZE)

    rows = []

    # ---- Population means, from the subscription data ---------------------
    population_specs = [
        (
            "all_participating",
            apply_plot_filters(df_case, "p", tariff_class),
            "h",
            ALL_PARTICIPATING_COLOR,
            "All participating mean",
        ),
        (
            "all_customers",
            apply_plot_filters(df_case, None, tariff_class),
            "H",
            ALL_CUSTOMERS_COLOR,
            "All customer mean",
        ),
    ]

    drawn_populations = []

    for key, df_population, marker, face, label in population_specs:
        if df_population.empty:
            continue

        pop_x, pop_y = means(df_population)

        if show_population_markers:
            ax.scatter(
                pop_x,
                pop_y,
                s=260,
                marker=marker,
                facecolor=face,
                edgecolor="black",
                linewidth=1.2,
                alpha=0.95,
                zorder=5,
            )

            drawn_populations.append((marker, face, label))

        rows.append({
            "group": "population",
            "case": case,
            "multiplier": comparison_mult,
            "pool": "p" if key == "all_participating" else "all",
            "tariff_class": tariff_class or "all",
            "asset": key,
            "feature_value": "all",
            "level_position": np.nan,
            "mean_bill_volatility": pop_x,
            "mean_bills": pop_y,
            "n_customers": len(df_population),
            "delta_volatility_vs_base": np.nan,
            "delta_bills_vs_base": np.nan,
        })

    # ---- Asset levels ----------------------------------------------------
    for spec in plot_specs:
        asset = spec["asset"]
        points = spec["points"]
        color = feature_to_color[asset]

        if show_level_guide and len(points) >= 2:
            ax.plot(
                [point["x"] for point in points],
                [point["y"] for point in points],
                color=color,
                linestyle="--",
                linewidth=1.3,
                alpha=0.45,
                dashes=(4, 3),
                zorder=2,
            )

        base_point = points[0]

        for index, point in enumerate(points):
            marker, fill_alpha = level_style(index)

            ax.scatter(
                point["x"],
                point["y"],
                s=150,
                marker=marker,
                facecolors=level_face_color(color, fill_alpha),
                edgecolors=color,
                linewidths=2.0,
                alpha=0.95,
                zorder=4,
            )

            rows.append({
                "group": "feature_level",
                "case": case,
                "multiplier": comparison_mult,
                "pool": pool_key or "all",
                "tariff_class": tariff_class or "all",
                "asset": asset,
                "feature_value": point["level"],
                "level_position": index + 1,
                "mean_bill_volatility": point["x"],
                "mean_bills": point["y"],
                "n_customers": point["n"],
                "delta_volatility_vs_base": point["x"] - base_point["x"],
                "delta_bills_vs_base": point["y"] - base_point["y"],
            })

    # ---- Rate references ---------------------------------------------------
    reference_ids = df_pool["customer_key"].dropna().unique()

    reference_styles = [
        (flat_rate_all, "X", FLAT_RATE_COLOR, "Flat Rate", 6),
        (transactive_rate_all, "*", TRANSACTIVE_COLOR, "Transactive Rate", 7),
    ]

    drawn_references = []

    for df_all, marker, face, label, z_order in reference_styles:
        if df_all is None or not show_rate_references:
            continue

        df_ref = apply_plot_filters(df_all, None, tariff_class)
        df_ref = subset_by_customer_ids(df_ref, reference_ids)

        if df_ref.empty:
            print(
                f"[WARN] No matching {label} customers for "
                f"{case} | {pool_key} | {tariff_label(tariff_class)}"
            )
            continue

        ref_x, ref_y = means(df_ref)

        ax.scatter(
            ref_x,
            ref_y,
            s=300,
            marker=marker,
            facecolor=face,
            edgecolor="white",
            linewidth=1.6,
            alpha=0.98,
            zorder=z_order,
        )

        drawn_references.append((marker, face, label))

        rows.append({
            "group": "reference",
            "case": safe_name(label),
            "multiplier": np.nan,
            "pool": "all",
            "tariff_class": tariff_class or "all",
            "asset": "all_customers",
            "feature_value": "all",
            "level_position": np.nan,
            "mean_bill_volatility": ref_x,
            "mean_bills": ref_y,
            "n_customers": len(df_ref),
            "delta_volatility_vs_base": np.nan,
            "delta_bills_vs_base": np.nan,
        })

    # ---- Axes --------------------------------------------------------------
    ax.set_xlabel("Mean Bill Volatility")
    ax.set_ylabel("Mean Bills ($/MWh)")
    ax.set_title(
        f"Asset effects | {case} | mult = "
        f"{multiplier_text(comparison_mult)} | "
        f"{pool_label(pool_key)} | {tariff_label(tariff_class)}"
    )

    ax.grid(True, which="major", color="gray", alpha=0.45, linewidth=0.8)
    ax.set_axisbelow(True)

    # ---- Legend 1: assets by color --------------------------------------
    ARROW = " \u2192 "

    feature_handles = []

    for spec in plot_specs:
        color = feature_to_color[spec["asset"]]
        level_text = ARROW.join(
            category_label(level) for level in spec["levels"]
        )
        handle_label = f"{feature_label(spec['asset'])}  ({level_text})"

        feature_handles.append(
            Line2D(
                [],
                [],
                color=color,
                linestyle="--",
                linewidth=1.6,
                dashes=(4, 3),
                marker="o",
                markerfacecolor=color,
                markeredgecolor=color,
                markersize=7,
                label=handle_label,
            )
        )

    feature_legend = ax.legend(
        handles=feature_handles,
        title="Asset Impact",
        fontsize=8,
        title_fontsize=8,
        loc="upper right",
        frameon=True,
        framealpha=0.92,
    )

    ax.add_artist(feature_legend)

    # ---- Legend 2: level encoding, populations, references ----------------
    max_levels = max(len(spec["points"]) for spec in plot_specs)

    encoding_handles = []

    for index in range(max_levels):
        marker, fill_alpha = level_style(index)

        if fill_alpha == 0.0:
            face = "white"
        else:
            face = (0.25, 0.25, 0.25, fill_alpha)

        encoding_handles.append(
            Line2D(
                [],
                [],
                linestyle="None",
                marker=marker,
                markerfacecolor=face,
                markeredgecolor="0.25",
                markeredgewidth=2.0,
                markersize=9,
                label=level_ordinal(index),
            )
        )

    if show_level_guide:
        encoding_handles.append(
            Line2D(
                [],
                [],
                color="0.35",
                linestyle="--",
                linewidth=1.3,
                dashes=(4, 3),
                label="Level progression",
            )
        )

    for marker, face, label in drawn_populations:
        encoding_handles.append(
            Line2D(
                [],
                [],
                linestyle="None",
                marker=marker,
                markerfacecolor=face,
                markeredgecolor="black",
                markersize=10,
                label=label,
            )
        )

    for marker, face, label in drawn_references:
        encoding_handles.append(
            Line2D(
                [],
                [],
                linestyle="None",
                marker=marker,
                markerfacecolor=face,
                markeredgecolor="white",
                markeredgewidth=1.4,
                markersize=13 if marker == "*" else 11,
                label=label,
            )
        )

    ax.legend(
        handles=encoding_handles,
        title="Encoding",
        fontsize=8,
        title_fontsize=8,
        loc="lower left",
        frameon=True,
        framealpha=0.92,
    )

    # ---- Save --------------------------------------------------------------
    out_png = comparison_dir / (
        f"asset_impact__{safe_name(case)}"
        f"__mult{safe_name(multiplier_text(comparison_mult))}"
        f"__{safe_name(pool_key or 'all')}"
        f"__{safe_name(tariff_class or 'all')}.png"
    )

    out_png.parent.mkdir(parents=True, exist_ok=True)

    fig.tight_layout()
    fig.savefig(out_png, dpi=FIG_DPI, bbox_inches="tight")
    plt.close(fig)

    print(f"[SAVED] {out_png}")

    return rows


# =============================================================================
# FAMILY C: BILL SAVINGS VS REFERENCE RATES
# =============================================================================

def plot_savings_feature(
    case: str,
    pool_key: Optional[str],
    tariff_class: Optional[str],
    asset: str,
) -> list[dict]:
    """Draw one two-panel savings figure for a asset."""
    case_data = data.get(case, {})

    reference_specs = [
        (flat_rate_all, "Flat rate", FLAT_RATE_COLOR),
        (transactive_rate_all, "Transactive rate", TRANSACTIVE_COLOR),
    ]

    reference_specs = [
        spec for spec in reference_specs
        if spec[0] is not None and asset in spec[0].columns
    ]

    if not reference_specs:
        return []

    # points[reference_label][category][multiplier] = summary dict
    points: dict[str, dict[str, dict[float, dict]]] = {
        label: {} for _, label, _ in reference_specs
    }

    all_categories = set()

    for mult in sorted(bl_mult_list):
        df_mult = case_data.get(mult)

        if df_mult is None or asset not in df_mult.columns:
            continue

        df_subset = apply_plot_filters(df_mult, pool_key, tariff_class)
        df_subset = df_subset.dropna(subset=[asset])

        if df_subset.empty:
            continue

        for df_reference, label, _ in reference_specs:
            # The reference run is filtered by tariff class only; the pool
            # identity and the category both come from the subscription
            # side through the per-customer join.
            df_ref = apply_plot_filters(df_reference, None, tariff_class)

            merged = build_savings_frame(df_subset, df_ref, asset)

            if merged.empty:
                continue

            for category, group in merged.groupby(asset):
                if len(group) < min_group_size:
                    continue

                category = str(category)
                all_categories.add(category)

                points[label].setdefault(category, {})[mult] = (
                    savings_point(group)
                )

    if not all_categories:
        print(
            f"[WARN] No matched customers for {case} | {pool_key} | "
            f"{tariff_label(tariff_class)} | {asset}. Check that the "
            "reference CSVs share Customer ID values with the "
            "subscription runs."
        )
        return []

    categories = sort_categories(all_categories)

    if len(categories) > max_feature_categories:
        print(
            f"[SKIP] {asset}: {len(categories)} categories exceeds "
            f"max_feature_categories={max_feature_categories}"
        )
        return []

    marker_map = build_marker_map(categories)

    fig, axes = plt.subplots(
        1,
        len(reference_specs),
        figsize=SAVINGS_FIG_SIZE,
        sharey=share_savings_y_axis,
        squeeze=False,
    )

    axes = axes[0]

    rows = []
    progression_drawn = False

    for axis, (_, label, accent) in zip(axes, reference_specs):
        label_points = points[label]

        for category in categories:
            by_mult = label_points.get(category, {})

            if not by_mult:
                continue

            ordered_mults = sorted(by_mult)

            if show_progression_lines and len(ordered_mults) >= 2:
                axis.plot(
                    [by_mult[mult]["x"] for mult in ordered_mults],
                    [by_mult[mult]["y"] for mult in ordered_mults],
                    color=PROGRESSION_COLOR,
                    linestyle="--",
                    linewidth=1.4,
                    dashes=(5, 4),
                    alpha=0.75,
                    zorder=2,
                )

                progression_drawn = True

        for category in categories:
            by_mult = label_points.get(category, {})

            for mult in sorted(by_mult):
                point = by_mult[mult]

                axis.scatter(
                    point["x"],
                    point["y"],
                    s=150,
                    marker=marker_map[category],
                    facecolors=mult_to_color.get(mult, "0.6"),
                    edgecolors="black",
                    linewidths=1.3,
                    alpha=0.97,
                    zorder=4,
                )

                rows.append({
                    "group": "savings",
                    "case": case,
                    "reference": label,
                    "pool": pool_key or "all",
                    "tariff_class": tariff_class or "all",
                    "asset": asset,
                    "feature_value": category,
                    "multiplier": mult,
                    "x_metric": x_metric,
                    "x_value": point["x"],
                    "mean_savings": point["y"],
                    "savings_std": point["savings_std"],
                    "win_rate": point["win_rate"],
                    "mean_sub_bills": point["mean_sub_bills"],
                    "mean_ref_bills": point["mean_ref_bills"],
                    "mean_sub_volatility": point["mean_sub_volatility"],
                    "mean_ref_volatility": point["mean_ref_volatility"],
                    "n_customers": point["n"],
                })

        axis.set_xlabel(savings_x_axis_label())
        axis.set_title(
            f"Savings vs {label}",
            color=accent,
            fontweight="bold",
        )

        axis.grid(True, which="major", color="gray", alpha=0.4, linewidth=0.8)
        axis.set_axisbelow(True)

    if not rows:
        plt.close(fig)
        return []

    axes[0].set_ylabel(
        "Mean bill savings ($/MWh)\n"
        "positive = subscription cheaper than reference"
    )

    fig.suptitle(
        f"Bill savings | {case} | {pool_label(pool_key)} | "
        f"{tariff_label(tariff_class)} | {feature_label(asset)}",
        fontsize=12,
    )

    add_multiplier_colorbar(fig, list(axes))

    # ---- Legend on the first panel ----------------------------------------
    shape_handles = [
        Line2D(
            [],
            [],
            linestyle="None",
            marker=marker_map[category],
            markerfacecolor="white",
            markeredgecolor="black",
            markeredgewidth=1.3,
            markersize=9,
            label=named_category_label(asset, category),
        )
        for category in categories
    ]

    if progression_drawn:
        available_mults = sorted(
            {
                mult
                for label_points in points.values()
                for by_mult in label_points.values()
                for mult in by_mult
            }
        )

        if len(available_mults) >= 2:
            shape_handles.append(
                Line2D(
                    [],
                    [],
                    color=PROGRESSION_COLOR,
                    linestyle="--",
                    linewidth=1.4,
                    dashes=(5, 4),
                    label=(
                        "Multiplier path "
                        f"({multiplier_text(available_mults[0])} to "
                        f"{multiplier_text(available_mults[-1])})"
                    ),
                )
            )

    axes[0].legend(
        handles=shape_handles,
        title=(
            f"{feature_label(asset)}\n"
            "(shape = category, fill = multiplier)"
        ),
        fontsize=8,
        title_fontsize=8,
        loc="best",
        frameon=True,
        framealpha=0.92,
    )

    # ---- Save --------------------------------------------------------------
    out_png = (
        savings_dir
        / safe_name(asset)
        / (
            f"savings__{safe_name(case)}"
            f"__{safe_name(pool_key or 'all')}"
            f"__{safe_name(tariff_class or 'all')}"
            f"__{safe_name(asset)}.png"
        )
    )

    out_png.parent.mkdir(parents=True, exist_ok=True)

    fig.savefig(out_png, dpi=FIG_DPI, bbox_inches="tight")
    plt.close(fig)

    print(f"[SAVED] {out_png}")

    return rows


# =============================================================================
# RUN
# =============================================================================

pareto_rows = []
comparison_rows = []
savings_rows = []

pareto_count = 0
comparison_count = 0
savings_count = 0

skipped = []

for case in cases_to_compare:
    if not data.get(case):
        print(f"\n[SKIP] No data loaded for case: {case}")
        continue

    print(f"\n{'=' * 78}\nCASE: {case}\n{'=' * 78}")

    for pool_key in pool_keys:
        for tariff_class in tariff_classes:

            # ---- Family A ------------------------------------------------
            if RUN_PARETO:
                for asset in available_features:
                    rows = plot_pareto_feature(
                        case=case,
                        pool_key=pool_key,
                        tariff_class=tariff_class,
                        asset=asset,
                    )

                    if rows:
                        pareto_rows.extend(rows)
                        pareto_count += 1
                    else:
                        skipped.append(
                            (
                                "pareto",
                                case,
                                pool_key,
                                tariff_class or "all",
                                asset,
                            )
                        )

            # ---- Family B ------------------------------------------------
            if RUN_ASSET_IMPACT:
                rows = plot_asset_impact(
                    case=case,
                    pool_key=pool_key,
                    tariff_class=tariff_class,
                )

                if rows:
                    comparison_rows.extend(rows)
                    comparison_count += 1
                else:
                    skipped.append(
                        (
                            "comparison",
                            case,
                            pool_key,
                            tariff_class or "all",
                            "all assets",
                        )
                    )

            # ---- Family C ------------------------------------------------
            if RUN_SAVINGS:
                for asset in available_features:
                    rows = plot_savings_feature(
                        case=case,
                        pool_key=pool_key,
                        tariff_class=tariff_class,
                        asset=asset,
                    )

                    if rows:
                        savings_rows.extend(rows)
                        savings_count += 1
                    else:
                        skipped.append(
                            (
                                "savings",
                                case,
                                pool_key,
                                tariff_class or "all",
                                asset,
                            )
                        )


# =============================================================================
# SUMMARY
# =============================================================================

print(f"\n{'=' * 78}\nSUMMARY\n{'=' * 78}")
print(f"Pareto figures:      {pareto_count}")
print(f"Comparison figures:  {comparison_count}")
print(f"Savings figures:     {savings_count}")
print(f"Output folder:       {output_root}")
print("\nSavings convention: reference_bill - subscription_bill")
print("  positive = the subscription design is cheaper")

if missing_cases:
    print(f"\nMissing case/multiplier folders: {len(missing_cases)}")

    for case, mult in missing_cases[:20]:
        print(f"  {case} @ mult={mult}")

    if len(missing_cases) > 20:
        print(f"  ... plus {len(missing_cases) - 20} more")

if skipped:
    print(f"\nSkipped combinations: {len(skipped)}")

    for family, case, pool_key, tariff, asset in skipped[:20]:
        print(f"  [{family}] {case} | {pool_key} | {tariff} | {asset}")

    if len(skipped) > 20:
        print(f"  ... plus {len(skipped) - 20} more")


# ---- Family A values -------------------------------------------------------

if pareto_rows:
    pareto_df = pd.DataFrame(pareto_rows).sort_values(
        [
            "asset",
            "case",
            "pool",
            "tariff_class",
            "feature_value",
            "multiplier",
        ],
        na_position="last",
    )

    pareto_csv.parent.mkdir(parents=True, exist_ok=True)
    pareto_df.to_csv(pareto_csv, index=False)

    print(f"\nPareto values written to:\n  {pareto_csv}")

    subscription = pareto_df[pareto_df["group"] == "subscription"].copy()

    if not subscription.empty:
        group_columns = [
            "asset",
            "case",
            "pool",
            "tariff_class",
            "feature_value",
        ]

        ordered = subscription.sort_values("multiplier")

        first_rows = ordered.groupby(group_columns, as_index=False).first()
        last_rows = ordered.groupby(group_columns, as_index=False).last()

        movement = first_rows.merge(
            last_rows,
            on=group_columns,
            suffixes=("_low", "_high"),
        )

        movement["delta_volatility"] = (
            movement["mean_bill_volatility_high"]
            - movement["mean_bill_volatility_low"]
        )

        movement["delta_bills"] = (
            movement["mean_bills_high"] - movement["mean_bills_low"]
        )

        movement["path_length"] = np.hypot(
            movement["delta_volatility"],
            movement["delta_bills"],
        )

        movement = movement.sort_values(
            ["asset", "path_length"],
            ascending=[True, False],
        )

        print("\nMULTIPLIER PATH MOVEMENT (lowest to highest multiplier):")
        print(
            movement[
                group_columns
                + [
                    "multiplier_low",
                    "multiplier_high",
                    "delta_volatility",
                    "delta_bills",
                    "path_length",
                ]
            ].to_string(index=False)
        )

    gaps = pareto_df[pareto_df["group"] == "reference_pair_gap"].copy()

    if not gaps.empty:
        gaps["gap_magnitude"] = np.hypot(
            gaps["mean_bill_volatility"],
            gaps["mean_bills"],
        )

        gaps = gaps.rename(columns={
            "mean_bill_volatility": "delta_volatility",
            "mean_bills": "delta_bills",
        })

        gaps = gaps.sort_values(
            ["asset", "gap_magnitude"],
            ascending=[True, False],
        )

        print("\nFLAT TO TRANSACTIVE GAP (transactive minus flat):")
        print(
            gaps[
                [
                    "asset",
                    "feature_value",
                    "tariff_class",
                    "delta_volatility",
                    "delta_bills",
                    "gap_magnitude",
                ]
            ].to_string(index=False)
        )


# ---- Family B values -------------------------------------------------------

if comparison_rows:
    comparison_df = pd.DataFrame(comparison_rows).sort_values(
        [
            "case",
            "pool",
            "tariff_class",
            "group",
            "asset",
            "level_position",
            "feature_value",
        ],
        na_position="last",
    )

    comparison_csv.parent.mkdir(parents=True, exist_ok=True)
    comparison_df.to_csv(comparison_csv, index=False)

    print(f"\nComparison values written to:\n  {comparison_csv}")

    effects = comparison_df[
        comparison_df["group"] == "feature_level"
    ].copy()

    if not effects.empty:
        effects["effect_magnitude"] = np.hypot(
            effects["delta_volatility_vs_base"].fillna(0.0),
            effects["delta_bills_vs_base"].fillna(0.0),
        )

        group_columns = ["case", "pool", "tariff_class", "asset"]

        largest_index = effects.groupby(
            group_columns
        )["effect_magnitude"].idxmax()

        ranked = effects.loc[largest_index].sort_values(
            "effect_magnitude",
            ascending=False,
        )

        print(
            f"\nRANKED ASSET EFFECTS at mult="
            f"{multiplier_text(comparison_mult)} "
            "(largest contrast per asset):"
        )
        print(
            ranked[
                [
                    "case",
                    "pool",
                    "tariff_class",
                    "asset",
                    "feature_value",
                    "level_position",
                    "delta_volatility_vs_base",
                    "delta_bills_vs_base",
                    "n_customers",
                ]
            ].to_string(index=False)
        )


# ---- Family C values -------------------------------------------------------

if savings_rows:
    savings_df = pd.DataFrame(savings_rows).sort_values(
        [
            "asset",
            "case",
            "reference",
            "pool",
            "tariff_class",
            "feature_value",
            "multiplier",
        ],
        na_position="last",
    )

    savings_csv.parent.mkdir(parents=True, exist_ok=True)
    savings_df.to_csv(savings_csv, index=False)

    print(f"\nSavings values written to:\n  {savings_csv}")

    print("\nMEAN SAVINGS BY CATEGORY AND MULTIPLIER:")
    print(
        savings_df[
            [
                "asset",
                "feature_value",
                "reference",
                "multiplier",
                "mean_savings",
                "savings_std",
                "win_rate",
                "n_customers",
            ]
        ].to_string(index=False)
    )

    gap_records = []

    group_columns = [
        "asset",
        "case",
        "reference",
        "pool",
        "tariff_class",
        "multiplier",
    ]

    for keys, frame in savings_df.groupby(group_columns):
        if len(frame) < 2:
            continue

        ordered = frame.set_index("feature_value")
        available = sort_categories(ordered.index)

        low_category = available[0]
        high_category = available[-1]

        record = dict(zip(group_columns, keys))
        record["low_category"] = low_category
        record["high_category"] = high_category
        record["savings_low"] = ordered.loc[low_category, "mean_savings"]
        record["savings_high"] = ordered.loc[high_category, "mean_savings"]
        record["savings_gap"] = (
            record["savings_high"] - record["savings_low"]
        )

        gap_records.append(record)

    if gap_records:
        gaps = pd.DataFrame(gap_records).sort_values(
            ["asset", "reference", "multiplier"]
        )

        print(
            "\nSAVINGS GAP BETWEEN CATEGORIES "
            "(high category minus low category):"
        )
        print(
            gaps[
                [
                    "asset",
                    "reference",
                    "multiplier",
                    "low_category",
                    "high_category",
                    "savings_low",
                    "savings_high",
                    "savings_gap",
                ]
            ].to_string(index=False)
        )

if not (pareto_rows or comparison_rows or savings_rows):
    print("\n[WARN] Nothing was plotted.")