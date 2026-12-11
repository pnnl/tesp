"""
=============================================================================
DSO BASELINE DEMAND — REPRESENTATIVE VALUES & DIRECT H5 PLOTTING
=============================================================================

PART 1 — GENERATE H5
--------------------
Reads:
    <month>/Substation_<dso>/
        Substation_<dso>_baseline_demand_by_meter.h5
    <jan>/DSO_<dso>/Substation_<dso>_glm_dict.json
    Master_Customer_DataFrame.csv

Writes:
    <month>/Substation_<dso>/
        Substation_<dso>_baseline_demand_by_meter_<suffix>.h5

Representative-value definition
-------------------------------
Every known meter in a metadata group receives the same value at each
timestamp. That value is the pooled mean of the baseline observations in the
group and temporal bucket:

    monthly  : one scalar per group per month
    seasonal : one scalar per group per season
    yearly   : one scalar per group for the year

With weekday/weekend splitting, each period has separate weekday and weekend
values. There is NO time-of-day dimension.

Metadata groups:
    tariff_class
    tariff_class + building_type

Meters missing any required group field are left unchanged.

PART 2 — PLOTS
--------------
Plot functions select one sample meter matching the requested metadata
criteria and plot that meter's stored H5 values directly. No averaging across
meters, resampling, interpolation, or other transformations of demand values
are performed by the plotting code.

The PPT comparison plots retain their original figure styling and output
filenames. A reproducible sample meter is selected using RANDOM_SEED.

To overwrite existing generated case files:
    GENERATE = True
    SKIP_EXISTING = False

After generation, set GENERATE = False to make plots without rebuilding H5s.
=============================================================================
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable, Sequence

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import MaxNLocator
from pathlib import Path



# =============================================================================
# 1. CONFIGURATION
# =============================================================================
# --------------------------------------------------------------------------
#   <PROJECT_ROOT>/                     e.g. C:\Rate Ananlysis Work\Sub
#     tesp/examples/analysis/dsot/code/<this file>
#     Rates_Scenario/flat-rate/post/    <- baseline H5 in AND generated H5 out
#     Rates_Scenario/Subscription/plot/ <- figures and metadata dumps
# --------------------------------------------------------------------------
SCRIPT_DIR   = Path(__file__).resolve().parent      # .../dsot/code
DSOT_DIR     = SCRIPT_DIR.parent                    # .../analysis/dsot
PROJECT_ROOT = SCRIPT_DIR.parents[4]                # .../Sub

RATES_ROOT = Path(os.environ.get("RATES_SCENARIO_DIR",
                                 PROJECT_ROOT / "Rates_Scenario"))

# --- INPUT and OUTPUT H5: both live in the flat-rate case ---
# Monthly folders 8_2016_MM_pv_bt_fl_ev are read from here, and the
# generated <suffix>.h5 files are written back alongside them.
ROOT_DIR = str(RATES_ROOT / "flat-rate" / "post")
BASE_MONTH_DIR = os.path.join(ROOT_DIR, "8_2016_01_pv_bt_fl_ev")

# --- OUTPUT: figures, metadata dumps, optional full-year CSVs ---
PLOT_ROOT = str(RATES_ROOT / "Subscription" / "plot")


def _resolve_part_csv() -> str:
    """Locate Master_Customer_Dataframe.csv in the flat-rate case.

    The runner writes it into the per-scenario output folder
    (e.g. flat-rate/post/fixed0/), not into post/ directly. Only the
    meter_id -> cust_participating mapping is used, so any completed run
    will do.
    """
    candidates = [os.path.join(ROOT_DIR, "Master_Customer_Dataframe.csv")]
    candidates += sorted(
        str(p / "Master_Customer_Dataframe.csv")
        for p in Path(ROOT_DIR).glob("fixed*")
        if p.is_dir()
    )
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(
        "Master_Customer_Dataframe.csv not found. Looked in:\n  "
        + "\n  ".join(candidates)
    )


PART_CSV = _resolve_part_csv()


def plot_dir(dso: int) -> str:
    """Return (and create) the per-DSO output folder, e.g. .../plot/DSO1."""
    path = os.path.join(PLOT_ROOT, f"DSO{dso}")
    os.makedirs(path, exist_ok=True)
    return path

def plot_dir(dso: int) -> str:
    """Return (and create) the per-DSO output folder, e.g. .../plot/DSO1."""
    path = os.path.join(PLOT_ROOT, f"DSO{dso}")
    os.makedirs(path, exist_ok=True)
    return path


H5_KEY = "demand"
MONTH_DIR_PATTERN = re.compile(r"^8_2016_(\d{2})_pv_bt_fl_ev$")


SEASON_OF_MONTH = {
    12: "winter", 1: "winter", 2: "winter",
    3: "spring", 4: "spring", 5: "spring",
    6: "summer", 7: "summer", 8: "summer",
    9: "fall", 10: "fall", 11: "fall",
}
SEASON_CODE = {"winter": 1, "spring": 2, "summer": 3, "fall": 4}

# Optional dates to classify as weekend in weekday/weekend-split cases.
EXTRA_WEEKEND_DATES: set[pd.Timestamp] = set()

UNKNOWN_TOKENS = {"", "unknown", "none", "nan", "null"}
RANDOM_SEED = 42



# =============================================================================
# 2. CASE REGISTRY
# =============================================================================

TIME_SCHEMES = ("monthly", "seasonal", "yearly")

GROUPINGS: dict[str, tuple[str, ...]] = {
    "tariff_class": ("tariff_class",),
    "tariff_class_building_type": ("tariff_class", "building_type"),
}


@dataclass(frozen=True)
class CaseSpec:
    """Definition of one generated case."""

    time_scheme: str
    grouping: str
    split_daytype: bool = False

    def __post_init__(self):
        if self.time_scheme not in TIME_SCHEMES:
            raise ValueError(f"time_scheme must be one of {TIME_SCHEMES}")
        if self.grouping not in GROUPINGS:
            raise ValueError(f"grouping must be one of {sorted(GROUPINGS)}")

    @property
    def group_fields(self) -> tuple[str, ...]:
        return GROUPINGS[self.grouping]

    @property
    def suffix(self) -> str:
        parts = [self.time_scheme]
        if self.split_daytype:
            parts.append("weekday_weekend")
        parts.append(self.grouping)
        return "_".join(parts)


def all_cases(
    time_schemes: Sequence[str] = TIME_SCHEMES,
    groupings: Sequence[str] = tuple(GROUPINGS),
    daytype_splits: Sequence[bool] = (False, True),
) -> list[CaseSpec]:
    """Return the Cartesian product; defaults to 12 cases."""
    return [
        CaseSpec(time_scheme, grouping, split_daytype)
        for time_scheme in time_schemes
        for split_daytype in daytype_splits
        for grouping in groupings
    ]


# =============================================================================
# 3. PATHS & UTILITIES
# =============================================================================

def find_month_dirs(root: str = ROOT_DIR) -> list[str]:
    """Return matching monthly folders in chronological order."""
    found = []

    for name in os.listdir(root):
        match = MONTH_DIR_PATTERN.match(name)
        if match:
            found.append(
                (int(match.group(1)), os.path.join(root, name))
            )

    if not found:
        raise FileNotFoundError(f"No monthly folders found under {root}")

    return [path for _, path in sorted(found)]


def h5_path(month_dir: str, dso: int, suffix: str | None = None) -> str:
    """Return baseline path when suffix is None; otherwise return case path."""
    stem = f"Substation_{dso}_baseline_demand_by_meter"
    if suffix:
        stem += f"_{suffix}"

    return os.path.join(
        month_dir,
        f"Substation_{dso}",
        f"{stem}.h5",
    )


def is_unknown(value) -> bool:
    """True for NaN, blank, or a recognized unknown token."""
    if pd.isna(value):
        return True
    return str(value).strip().lower() in UNKNOWN_TOKENS


def normalized_text(value) -> str:
    return str(value).strip().lower()


def parse_participating(value):
    """Return True, False, or None ('all')."""
    if value is None or str(value).strip().lower() == "all":
        return None
    if isinstance(value, bool):
        return value

    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "y", "t"}:
        return True
    if text in {"false", "0", "no", "n", "f"}:
        return False

    raise ValueError("participating must be True, False, or 'all'")


def read_h5(path: str, key: str = H5_KEY) -> pd.DataFrame:
    """Read an H5 frame and ensure its index is datetime."""
    frame = pd.read_hdf(path, key=key)
    frame.index = pd.to_datetime(frame.index)
    return frame


# =============================================================================
# 4. METADATA
# =============================================================================

def load_participation_map(csv_path: str = PART_CSV) -> pd.Series:
    """Return meter_id -> participating; duplicate meter IDs collapse with OR."""
    data = pd.read_csv(csv_path)
    data.columns = [
        column.strip().lower().replace(" ", "_")
        for column in data.columns
    ]

    required = {"meter_id", "cust_participating"}
    missing = required - set(data.columns)
    if missing:
        raise KeyError(f"Missing required CSV columns: {sorted(missing)}")

    part = data[["meter_id", "cust_participating"]].dropna(
        subset=["meter_id"]
    ).copy()

    part["meter_id"] = part["meter_id"].astype(str).str.strip()
    part["cust_participating"] = (
        part["cust_participating"]
        .astype(str)
        .str.strip()
        .str.lower()
        .isin({"true", "1", "yes", "y", "t"})
    )

    return (
        part.groupby("meter_id")["cust_participating"]
        .max()
        .rename("participating")
    )


@lru_cache(maxsize=None)
def _load_meter_metadata_cached(dso: int) -> pd.DataFrame:
    """Load and cache meter metadata for one DSO."""
    glm_path = os.path.join(
        BASE_MONTH_DIR,
        f"DSO_{dso}",
        f"Substation_{dso}_glm_dict.json",
    )
    if not os.path.exists(glm_path):
        raise FileNotFoundError(glm_path)

    with open(glm_path, "r") as file:
        billing_meters = json.load(file).get("billingmeters", {})

    metadata = pd.DataFrame.from_dict(
        {
            meter: {
                "tariff_class": info.get("tariff_class", "unknown"),
                "building_type": info.get("building_type", "unknown"),
            }
            for meter, info in billing_meters.items()
        },
        orient="index",
    )
    metadata.index.name = "meter"

    january_path = h5_path(BASE_MONTH_DIR, dso)
    if not os.path.exists(january_path):
        raise FileNotFoundError(january_path)

    january_columns = read_h5(january_path).columns
    metadata = metadata.reindex(january_columns)
    metadata["tariff_class"] = metadata["tariff_class"].fillna("unknown")
    metadata["building_type"] = metadata["building_type"].fillna("unknown")

    participation_map = load_participation_map()
    matched = metadata.index.astype(str).str.strip().map(participation_map)
    metadata["participating"] = matched.fillna(False).astype(bool).to_numpy()

    match_rate = float(matched.notna().mean())
    if match_rate < 0.5:
        print(
            f"[WARN] Only {match_rate:.1%} of DSO {dso} meters matched "
            f"{os.path.basename(PART_CSV)}; participation flags may be wrong."
        )

    tariff = metadata["tariff_class"].astype(str).str.strip().str.lower()
    metadata["load_class"] = "other"
    metadata.loc[tariff.str.startswith("res"), "load_class"] = "res"
    metadata.loc[tariff.str.startswith("com"), "load_class"] = "comm"
    metadata.loc[tariff.str.startswith("ind"), "load_class"] = "ind"

    return metadata


def load_meter_metadata(
    dso: int,
    save_csv: bool = False,
    display_table: bool = False,
) -> pd.DataFrame:
    """Return meter metadata, optionally saving or displaying summaries."""
    metadata = _load_meter_metadata_cached(dso).copy()

    if display_table:
        print(f"\n========== DSO {dso} ==========")
        print(f"Total meters: {len(metadata)}")
        print("\nTariff class x building type:")
        print(pd.crosstab(
            metadata["tariff_class"],
            metadata["building_type"],
            dropna=False,
        ))
        print("\nLoad class x participating:")
        print(pd.crosstab(
            metadata["load_class"],
            metadata["participating"],
        ))

    if save_csv:
        out = os.path.join(
            plot_dir(dso),
            f"Substation_{dso}_baseline_meter_metadata.csv",
        )
        metadata.reset_index().to_csv(out, index=False)
        print(f"Saved metadata: {out}")

    return metadata


# =============================================================================
# 5. TEMPORAL BUCKET KEYS
# =============================================================================

def make_time_keys(
    index: pd.DatetimeIndex,
    time_scheme: str,
    split_daytype: bool,
) -> np.ndarray:
    """
    Return one bucket ID per timestamp, with no time-of-day dimension.

        monthly  -> one bucket per month
        seasonal -> one bucket per season
        yearly   -> one bucket for the year

    If split_daytype=True, each period has separate weekday and weekend buckets.
    """
    index = pd.DatetimeIndex(index)
    month = np.asarray(index.month, dtype=np.int64)

    if time_scheme == "monthly":
        period = month
    elif time_scheme == "seasonal":
        period = np.array(
            [SEASON_CODE[SEASON_OF_MONTH[m]] for m in month],
            dtype=np.int64,
        )
    elif time_scheme == "yearly":
        period = np.zeros(len(index), dtype=np.int64)
    else:
        raise ValueError(f"Unknown time_scheme: {time_scheme}")

    if not split_daytype:
        return period

    dayofweek = np.asarray(index.dayofweek, dtype=np.int64)
    daytype = (dayofweek >= 5).astype(np.int64)

    if EXTRA_WEEKEND_DATES:
        extra_weekend = np.asarray(
            index.normalize().isin(list(EXTRA_WEEKEND_DATES)),
            dtype=bool,
        )
        daytype = np.where(extra_weekend, 1, daytype)

    # Separate weekday/weekend buckets within each period.
    return period * 2 + daytype


# =============================================================================
# 6. GENERATION ENGINE
# =============================================================================

def _group_assignment(
    metadata: pd.DataFrame,
    columns: pd.Index,
    fields: Sequence[str],
):
    """
    Return (groups, unchanged_meters).

    A meter is assigned to a group only if every requested metadata field
    is known. Unknown-metadata meters remain untouched.
    """
    month_meta = metadata.reindex(columns)

    valid = pd.Series(True, index=columns)
    for field in fields:
        valid &= ~month_meta[field].apply(is_unknown)

    valid_meters = columns[valid.to_numpy()]
    unchanged = columns[~valid.to_numpy()]

    if len(valid_meters) == 0:
        return {}, unchanged

    labels = month_meta.loc[valid_meters, list(fields)].apply(
        lambda row: "__".join(
            normalized_text(row[field]) for field in fields
        ),
        axis=1,
    )

    groups = {
        label: valid_meters[(labels == label).to_numpy()]
        for label in pd.unique(labels)
    }
    return groups, unchanged


def build_case(
    dso: int,
    case: CaseSpec,
    key: str = H5_KEY,
    save_csv: bool = False,
    verbose: bool = True,
) -> None:
    """
    Generate and overwrite the monthly H5 files for one case.

    For each metadata group and temporal bucket, the scalar is the pooled mean
    across all non-NaN baseline observations in that group and bucket.
    """
    metadata = load_meter_metadata(dso)
    month_dirs = find_month_dirs()

    # Pass 1: accumulate pooled sums and counts by group and time bucket.
    sums: dict[str, pd.Series] = {}
    counts: dict[str, pd.Series] = {}

    for month_dir in month_dirs:
        path = h5_path(month_dir, dso)
        if not os.path.exists(path):
            raise FileNotFoundError(path)

        baseline = read_h5(path, key)
        keys = make_time_keys(
            baseline.index,
            case.time_scheme,
            case.split_daytype,
        )
        groups, _ = _group_assignment(
            metadata,
            baseline.columns,
            case.group_fields,
        )

        for label, meters in groups.items():
            block = baseline.loc[:, meters]
            row_sum = block.sum(axis=1).to_numpy()
            row_count = block.notna().sum(axis=1).to_numpy()

            bucket_sum = pd.Series(row_sum).groupby(keys).sum()
            bucket_count = pd.Series(row_count).groupby(keys).sum()

            if label not in sums:
                sums[label] = bucket_sum
                counts[label] = bucket_count
            else:
                sums[label] = sums[label].add(bucket_sum, fill_value=0.0)
                counts[label] = counts[label].add(bucket_count, fill_value=0.0)

        del baseline

    group_mean = {
        label: sums[label] / counts[label].replace(0, np.nan)
        for label in sums
    }

    if verbose:
        average_buckets = (
            int(np.mean([len(series) for series in group_mean.values()]))
            if group_mean else 0
        )
        print(
            f"\n[{case.suffix}] groups={len(group_mean)} | "
            f"average buckets per group={average_buckets}"
        )

    # Pass 2: broadcast each scalar back onto the group's meters and write.
    full_year: list[pd.DataFrame] = []

    for month_dir in month_dirs:
        in_path = h5_path(month_dir, dso)
        out_path = h5_path(month_dir, dso, case.suffix)

        baseline = read_h5(in_path, key)
        keys = make_time_keys(
            baseline.index,
            case.time_scheme,
            case.split_daytype,
        )
        groups, unchanged = _group_assignment(
            metadata,
            baseline.columns,
            case.group_fields,
        )

        output = baseline.copy()

        for label, meters in groups.items():
            values = group_mean[label].reindex(keys).to_numpy()

            if np.isnan(values).any():
                raise AssertionError(
                    f"Unmapped time bucket for group '{label}' in "
                    f"{os.path.basename(month_dir)}"
                )

            output.loc[:, meters] = np.repeat(
                values[:, None],
                len(meters),
                axis=1,
            )

        month_name = os.path.basename(month_dir)

        if output.shape != baseline.shape:
            raise AssertionError(f"Shape changed in {month_name}")
        if not output.index.equals(baseline.index):
            raise AssertionError(f"Time index changed in {month_name}")
        if not output.columns.equals(baseline.columns):
            raise AssertionError(f"Meter columns changed in {month_name}")
        if len(unchanged) and not output[unchanged].equals(baseline[unchanged]):
            raise AssertionError(
                f"Meters with unknown metadata changed in {month_name}"
            )

        # mode="w" overwrites the existing case H5 file.
        output.to_hdf(out_path, key=key, mode="w", format="table")

        if verbose:
            averaged_meters = sum(len(meters) for meters in groups.values())
            print(
                f"Saved: {out_path}\n"
                f"  rows={len(output)} | averaged meters={averaged_meters} "
                f"| unchanged unknown meters={len(unchanged)}"
            )

        if save_csv:
            full_year.append(output)

        del baseline, output

    if save_csv:
        combined = pd.concat(full_year, axis=0)
        csv_path = os.path.join(
            plot_dir(dso),
            f"dso{dso}_baseline_{case.suffix}_full_year.csv",
        )
        combined.to_csv(csv_path)
        print(f"Saved CSV: {csv_path} (rows={len(combined)})")

    audit_parity(dso, case.suffix, key=key, verbose=verbose)


def build_cases(
    dso: int,
    cases: Iterable[CaseSpec],
    key: str = H5_KEY,
    save_csv: bool = False,
    skip_existing: bool = False,
    stop_on_error: bool = False,
) -> pd.DataFrame:
    """Build cases and return a per-case status report."""
    month_dirs = find_month_dirs()
    records = []

    for case in cases:
        if skip_existing and all(
            os.path.exists(h5_path(month_dir, dso, case.suffix))
            for month_dir in month_dirs
        ):
            print(f"[SKIP] {case.suffix} already complete for DSO {dso}")
            records.append({
                "case": case.suffix,
                "status": "SKIPPED",
                "error": "",
            })
            continue

        print(f"\n===== BUILD dso={dso} case={case.suffix} =====")

        try:
            build_case(
                dso=dso,
                case=case,
                key=key,
                save_csv=save_csv,
            )
            records.append({
                "case": case.suffix,
                "status": "OK",
                "error": "",
            })
        except Exception as err:
            print(f"[FAIL] {case.suffix}: {type(err).__name__}: {err}")
            records.append({
                "case": case.suffix,
                "status": "FAILED",
                "error": f"{type(err).__name__}: {err}",
            })
            if stop_on_error:
                raise

    report = pd.DataFrame(records)
    print(f"\n===== BUILD SUMMARY dso={dso} =====")
    print(report.to_string(index=False))
    return report


# =============================================================================
# 7. READERS & AUDITS
# =============================================================================

def load_full_year_case(
    dso: int,
    suffix: str | None = None,
    key: str = H5_KEY,
) -> pd.DataFrame:
    """Concatenate monthly H5 files without resampling or changing values."""
    frames = []

    for month_dir in find_month_dirs():
        path = h5_path(month_dir, dso, suffix)
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        frames.append(read_h5(path, key))

    return pd.concat(frames, axis=0)


def audit_parity(
    dso: int,
    suffix: str,
    key: str = H5_KEY,
    verbose: bool = True,
) -> pd.DataFrame:
    """Check transformed files have the same structure as their baselines."""
    records = []

    for month_dir in find_month_dirs():
        baseline_path = h5_path(month_dir, dso)
        transformed_path = h5_path(month_dir, dso, suffix)

        for path in (baseline_path, transformed_path):
            if not os.path.exists(path):
                raise FileNotFoundError(path)

        baseline = read_h5(baseline_path, key)
        transformed = read_h5(transformed_path, key)
        month_name = os.path.basename(month_dir)

        if len(baseline) != len(transformed):
            raise AssertionError(f"Row mismatch in {month_name}")
        if not baseline.index.equals(transformed.index):
            raise AssertionError(f"Index mismatch in {month_name}")
        if not baseline.columns.equals(transformed.columns):
            raise AssertionError(f"Column mismatch in {month_name}")

        records.append({
            "month": month_name,
            "baseline_rows": len(baseline),
            "new_rows": len(transformed),
            "rows_equal": True,
            "index_equal": True,
            "columns_equal": True,
        })

    report = pd.DataFrame(records)

    if verbose:
        print(f"\nParity audit: {suffix}")
        print(report.to_string(index=False))
        print(
            f"Parity OK - baseline rows={report['baseline_rows'].sum()}, "
            f"new rows={report['new_rows'].sum()}"
        )

    return report


# =============================================================================
# 8. PLOTTING — DIRECT METER VALUES FROM H5
# =============================================================================

PPT_COLORS = {
    "Monthly": "#0072B2",
    "Seasonal": "#D55E00",
    "Yearly": "#009E73",
}


def _load_meter_series(
    dso: int,
    suffix: str | None,
    meter_id: str,
    key: str = H5_KEY,
) -> pd.Series:
    """Read one meter's stored values from the specified H5 case."""
    frames = []

    for month_dir in find_month_dirs():
        path = h5_path(month_dir, dso, suffix)
        if not os.path.exists(path):
            raise FileNotFoundError(path)

        frame = read_h5(path, key)
        if meter_id not in frame.columns:
            raise KeyError(f"Meter {meter_id!r} is missing from {path}")

        frames.append(frame[meter_id])

    return pd.concat(frames, axis=0)


def _select_plot_meter(
    dso: int,
    group_values: dict[str, str],
    load: str = "res",
    participating="all",
    random_state: int = RANDOM_SEED,
) -> str:
    """
    Choose one reproducible meter matching the requested metadata fields.

    group_values can specify tariff class alone or more fields, for example:
        {"tariff_class": "residential"}
        {"tariff_class": "residential", "building_type": "single_family"}
    """
    metadata = load_meter_metadata(dso)
    mask = pd.Series(True, index=metadata.index)

    for field, value in group_values.items():
        if field not in metadata.columns:
            raise KeyError(f"Unknown metadata field: {field}")

        mask &= metadata[field].map(normalized_text).eq(normalized_text(value))
        mask &= ~metadata[field].apply(is_unknown)

    load = str(load).strip().lower()
    if load not in {"res", "comm", "ind", "other", "all"}:
        raise ValueError("load must be 'res', 'comm', 'ind', 'other', or 'all'")

    if load != "all":
        mask &= metadata["load_class"].eq(load)

    participation_filter = parse_participating(participating)
    if participation_filter is not None:
        mask &= metadata["participating"].eq(participation_filter)

    # Select only meters present in every baseline monthly file.
    available_meters = None
    for month_dir in find_month_dirs():
        path = h5_path(month_dir, dso)
        if not os.path.exists(path):
            raise FileNotFoundError(path)

        columns = set(read_h5(path).columns)
        available_meters = (
            columns if available_meters is None
            else available_meters.intersection(columns)
        )

    candidates = [
        meter for meter in metadata.index[mask]
        if meter in available_meters
    ]

    if not candidates:
        raise ValueError(
            f"No meters match group_values={group_values}, "
            f"load={load}, participating={participating}"
        )

    rng = np.random.default_rng(random_state)
    return candidates[int(rng.integers(len(candidates)))]


def plot_case(
    dso: int,
    suffix: str | None,
    group_values: dict[str, str],
    meter_id: str | None = None,
    load: str = "all",
    participating="all",
    random_state: int = RANDOM_SEED,
    color: str = "black",
    save: bool = True,
    show: bool = False,
):
    """Plot a single selected meter's stored H5 values for one case."""
    if meter_id is None:
        meter_id = _select_plot_meter(
            dso=dso,
            group_values=group_values,
            load=load,
            participating=participating,
            random_state=random_state,
        )

    values = _load_meter_series(dso, suffix, meter_id)
    case_name = "baseline" if suffix is None else suffix

    fig, ax = plt.subplots(figsize=(15, 5))
    ax.plot(
        values.index,
        values.to_numpy(),
        color=color,
        linewidth=1.2,
        label=case_name,
    )

    ax.set_title(
        f"DSO {dso} — {case_name} | "
        f"group={group_values} | meter={meter_id}"
    )
    ax.set_xlabel("Time")
    ax.set_ylabel("Demand (kW)")
    ax.grid(alpha=0.3)
    ax.legend()
    ax.set_xmargin(0)
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
    fig.tight_layout()

    if save:
        group_tag = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(group_values))
        out_path = os.path.join(
            plot_dir(dso),
            f"dso{dso}_{case_name}_{group_tag}_meter-{meter_id}.png",
        )
        fig.savefig(out_path, dpi=150, bbox_inches="tight")
        print(f"Saved plot: {out_path}")

    if show:
        plt.show()
    else:
        plt.close(fig)

    return fig, ax, meter_id


def plot_baseline_vs_case(
    dso: int,
    case: CaseSpec,
    group_values: dict[str, str],
    meter_id: str | None = None,
    load: str = "all",
    participating="all",
    random_state: int = RANDOM_SEED,
    save: bool = True,
    show: bool = False,
):
    """Overlay one meter's baseline and modified H5 values directly."""
    if meter_id is None:
        meter_id = _select_plot_meter(
            dso=dso,
            group_values=group_values,
            load=load,
            participating=participating,
            random_state=random_state,
        )

    baseline = _load_meter_series(dso, None, meter_id)
    modified = _load_meter_series(dso, case.suffix, meter_id)

    if not baseline.index.equals(modified.index):
        raise AssertionError("Baseline and modified timestamps do not match.")

    fig, ax = plt.subplots(figsize=(15, 5))
    ax.plot(
        baseline.index,
        baseline.to_numpy(),
        color="black",
        linewidth=0.8,
        label="Baseline",
    )
    ax.plot(
        modified.index,
        modified.to_numpy(),
        color="#D55E00",
        linewidth=1.3,
        label=f"Modified ({case.suffix})",
    )

    ax.set_title(
        f"DSO {dso} — Baseline vs Modified | "
        f"group={group_values} | meter={meter_id}"
    )
    ax.set_xlabel("Time")
    ax.set_ylabel("Demand (kW)")
    ax.grid(alpha=0.3)
    ax.legend()
    ax.set_xmargin(0)
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
    fig.tight_layout()

    if save:
        group_tag = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(group_values))
        out_path = os.path.join(
            plot_dir(dso),
            f"dso{dso}_baseline_vs_{case.suffix}_"
            f"{group_tag}_meter-{meter_id}.png",
        )
        fig.savefig(out_path, dpi=150, bbox_inches="tight")
        print(f"Saved plot: {out_path}")

    if show:
        plt.show()
    else:
        plt.close(fig)

    return fig, ax, meter_id


def plot_case_comparison(
    *,
    dso: int,
    suffixes: Sequence[str],
    labels: Sequence[str],
    title: str,
    out_name: str,
    group_values: dict[str, str],
    meter_id: str | None = None,
    load: str = "res",
    participating="all",
    random_state: int = RANDOM_SEED,
    show: bool = False,
):
    """
    PPT-sized overlay of one sample meter's stored values from several cases.

    Demand values are read directly from H5. No averaging, resampling,
    interpolation, or other demand-value transformations are performed.
    """
    if len(suffixes) != len(labels):
        raise ValueError("suffixes and labels must have the same length.")

    if meter_id is None:
        meter_id = _select_plot_meter(
            dso=dso,
            group_values=group_values,
            load=load,
            participating=participating,
            random_state=random_state,
        )

    fig, ax = plt.subplots(figsize=(6.6, 3.7))
    plotted_any = False

    for suffix, label in zip(suffixes, labels):
        try:
            values = _load_meter_series(
                dso=dso,
                suffix=suffix,
                meter_id=meter_id,
            )
        except FileNotFoundError as err:
            print(f"[SKIP] Missing H5 for suffix='{suffix}': {err}")
            continue

        if values.empty:
            print(f"[SKIP] No values for suffix='{suffix}'")
            continue

        plotted_any = True

        # Direct plot of this meter's H5 values. No resampling or averaging.
        ax.plot(
            values.index,
            values.to_numpy(),
            color=PPT_COLORS.get(label, "black"),
            linewidth=2.2,
            label=label,
            solid_capstyle="round",
        )

    if not plotted_any:
        print(f"[WARN] Nothing plotted for: {out_name}")
        plt.close(fig)
        return None, None, meter_id

    # Original PPT styling retained.
    ax.set_title(title, fontsize=11)
    ax.set_xlabel("")
    ax.set_ylabel("Demand (kW)", fontsize=10)
    ax.grid(True, axis="y", alpha=0.25, linewidth=0.8)
    ax.grid(False, axis="x")
    ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
    ax.tick_params(axis="both", labelsize=9)

    ax.set_xmargin(0)
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))

    ax.legend(
        loc="best",
        frameon=True,
        framealpha=0.9,
        fontsize=9,
        title=None,
    )

    fig.tight_layout()
    out_path = os.path.join(plot_dir(dso), out_name)
    fig.savefig(out_path, dpi=300, bbox_inches="tight")
    print(f"Saved PPT plot: {out_path} | sample meter={meter_id}")

    if show:
        plt.show()
    else:
        plt.close(fig)

    return fig, ax, meter_id


def plot_time_scheme_comparison(
    *,
    dso: int,
    grouping: str,
    split_daytype: bool,
    title: str,
    out_name: str,
    group_values: dict[str, str],
    meter_id: str | None = None,
    load: str = "res",
    participating="all",
    random_state: int = RANDOM_SEED,
    show: bool = False,
):
    """Compare Monthly, Seasonal, and Yearly H5 values for one sample meter."""
    specs = [
        CaseSpec(time_scheme, grouping, split_daytype)
        for time_scheme in ("monthly", "seasonal", "yearly")
    ]

    return plot_case_comparison(
        dso=dso,
        suffixes=[spec.suffix for spec in specs],
        labels=["Monthly", "Seasonal", "Yearly"],
        title=title,
        out_name=out_name,
        group_values=group_values,
        meter_id=meter_id,
        load=load,
        participating=participating,
        random_state=random_state,
        show=show,
    )


# =============================================================================
# 9. ENTRY POINT
# =============================================================================

if __name__ == "__main__":

    DSOS = [1, 2, 3, 4, 5, 6, 7, 8]

    # True: generate H5 files. False: plot existing H5 files only.
    GENERATE = True

    # False: rebuild selected cases and overwrite their existing H5 files.
    SKIP_EXISTING = False

    SAVE_FULL_YEAR_CSV = False
    PARTICIPATING_MODE = "all"

    # All 12 cases: 3 time schemes x 2 daytype settings x 2 groupings.
    CASES = all_cases()

    # Use the exact tariff-class value shown by load_meter_metadata().
    RESIDENTIAL_GROUP = {"tariff_class": "residential"}

    for dso in DSOS:
        load_meter_metadata(
            dso,
            save_csv=True,
            display_table=True,
        )

        if GENERATE:
            build_cases(
                dso=dso,
                cases=CASES,
                save_csv=SAVE_FULL_YEAR_CSV,
                skip_existing=SKIP_EXISTING,
            )

        # Select one reproducible meter and reuse it for the checks/comparisons.
        sample_meter = _select_plot_meter(
            dso=dso,
            group_values=RESIDENTIAL_GROUP,
            load="res",
            participating=PARTICIPATING_MODE,
            random_state=RANDOM_SEED,
        )
        print(f"Selected residential sample meter for DSO {dso}: {sample_meter}")

        # Baseline versus monthly modified H5 values for that exact meter.
        plot_baseline_vs_case(
            dso=dso,
            case=CaseSpec("monthly", "tariff_class"),
            group_values=RESIDENTIAL_GROUP,
            meter_id=sample_meter,
            load="res",
            participating=PARTICIPATING_MODE,
            save=True,
            show=False,
        )

        # -----------------------------------------------------------------
        # PPT plot 1: Monthly vs Seasonal vs Yearly, tariff-class grouping.
        # Original title, filename, dimensions, colors, and styling retained.
        # -----------------------------------------------------------------
        plot_time_scheme_comparison(
            dso=dso,
            grouping="tariff_class",
            split_daytype=False,
            title="Residential Average Demand | Tariff class aggregation",
            out_name="ppt_half_res_tariff_class_monthly_seasonal_yearly.png",
            group_values=RESIDENTIAL_GROUP,
            meter_id=sample_meter,
            load="res",
            participating=PARTICIPATING_MODE,
            random_state=RANDOM_SEED,
            show=False,
        )

        # -----------------------------------------------------------------
        # PPT plot 2: Monthly vs Seasonal vs Yearly,
        # tariff-class + building-type H5 cases.
        #
        # The sample is still selected from the residential tariff class.
        # In this case, its building_type determines its subgroup in the H5.
        # -----------------------------------------------------------------
        plot_time_scheme_comparison(
            dso=dso,
            grouping="tariff_class_building_type",
            split_daytype=False,
            title="Residential Average Demand | Tariff class + building type",
            out_name=(
                "ppt_half_res_tariff_class_building_type_"
                "monthly_seasonal_yearly.png"
            ),
            group_values=RESIDENTIAL_GROUP,
            meter_id=sample_meter,
            load="res",
            participating=PARTICIPATING_MODE,
            random_state=RANDOM_SEED,
            show=False,
        )

        # -----------------------------------------------------------------
        # PPT plot 3: Monthly vs Seasonal vs Yearly,
        # weekday/weekend tariff-class cases.
        # -----------------------------------------------------------------
        plot_time_scheme_comparison(
            dso=dso,
            grouping="tariff_class",
            split_daytype=True,
            title="Residential Average Demand | Weekday/Weekend tariff class",
            out_name="ppt_half_res_weekday_weekend_monthly_seasonal_yearly.png",
            group_values=RESIDENTIAL_GROUP,
            meter_id=sample_meter,
            load="res",
            participating=PARTICIPATING_MODE,
            random_state=RANDOM_SEED,
            show=False,
        )
