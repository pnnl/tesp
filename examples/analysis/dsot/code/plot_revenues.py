"""
=============================================================================
DSO Revenue Recovery -- Subscription / Options stacked bar plots
=============================================================================

WHAT THIS SCRIPT DOES
---------------------
Reads DSO{n}_Revenues_and_Energy_Sales.json from each mult*_* case folder and
produces nine stacked bar charts of revenue recovery, plus a detailed CSV:

  3 x  multipliers on the x-axis, stacked by Res / Comm / Ind
  3 x  tariff designs on the x-axis, stacked by Res / Comm / Ind
  3 x  multipliers on the x-axis, stacked by Flat vs scenario revenue

A red dashed line marks the required revenue.

PATHS
-----
All locations derive from this file's position on disk:

    <PROJECT_ROOT>/                      e.g. C:\\Rate Ananlysis Work\\Sub
      tesp/examples/analysis/dsot/code/<this file>
      Rates_Scenario/<SCENARIO>/<RESULTS_SUBFOLDER>/   <- mult*_* case folders
      Rates_Scenario/<SCENARIO>/<RESULTS_SUBFOLDER>/plot/revenue_recovery_plots/

Set RATES_SCENARIO_DIR to override the Rates_Scenario location. Note that this
environment variable wins over the default, so if the printed base_dir is not
what you expect, check whether it is set.

SCENARIO SELECTION
------------------
SCENARIO picks both the folder AND the JSON schema, because DSO_rate_making
writes a different RetailSales sub-tree per rate scenario:

    Subscription -> SubscriptionSales, with energy / demand / fixed /
                    net-deviation charges
    Options      -> OptionSales, with market / payoff-credit / fixed charges

SCENARIO_SCHEMA holds that mapping, so the extraction code is shared.

NOTE: OptionPayoffCredits is stored as a negative number (it is a credit to
the customer), so for the Options scenario that component reduces the summed
revenue and will render as a downward bar segment.

FOLDER NAMING
-------------
cases_to_compare holds BARE case names. For each case and multiplier, several
candidate folder names are tried and the first that exists wins:

    mult0.2_case_fixed0     current runner convention
    mult_0.2_case_fixed0
    mult0.2_case            older trees, no fixed-charge suffix
    mult_0.2_case

fixed_charge_factor_list controls which suffixes are attempted; None means
"also try the bare name". Integer multipliers are tried as both 1 and 1.0.
The folder actually used is recorded in the "Folder" column of the CSV.

If a tree happens to contain both mult0_case and mult0_case_fixed0, the order
of fixed_charge_factor_list decides which one is read.

CAVEATS
-------
* The required-revenue line uses the first loaded row's RequiredRevenue for
  the whole figure. That value actually varies per case and multiplier, so
  the line is strictly correct for one bar group only.
* Results trees generated before the SubscriptionNetDeviationCharges fix
  report that field as a copy of SubscriptionFixedCharges. If those two
  numbers are identical in the JSON, the tree predates the fix and the
  net-deviation component shown here is wrong.
=============================================================================
"""

import os
import json
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from matplotlib.lines import Line2D

# =========================
# Paths
# =========================
SCRIPT_DIR = Path(__file__).resolve().parent         # .../dsot/code
PROJECT_ROOT = SCRIPT_DIR.parents[4]                 # .../Sub

RATES_ROOT = Path(os.environ.get("RATES_SCENARIO_DIR",
                                 PROJECT_ROOT / "Rates_Scenario_old"))

# ---- USER CHOICE --------------------------------------------------------
# SCENARIO must be a folder under Rates_Scenario ("Subscription" or "Options").
# RESULTS_SUBFOLDER is the folder inside it holding the mult*_* case dirs.
SCENARIO = "Subscription"                            # or "Options"
RESULTS_SUBFOLDER = "Subscription_deliverable_results_sept"

dso_num = 1

base_dir = str(RATES_ROOT / SCENARIO / RESULTS_SUBFOLDER)

out_dir = os.path.join(base_dir, "plot", "revenue_recovery_plots")
os.makedirs(out_dir, exist_ok=True)

filename = f"DSO{dso_num}_Revenues_and_Energy_Sales.json"

# =========================
# Case / scenario definition
# =========================
bl_mult_list = [0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2]

# BARE case names. The _fixed{factor} suffix is handled below, so this same
# list works for both naming conventions.
cases_to_compare = [
    "time_varying",
    "monthly_tariff_class",
    "seasonal_tariff_class",
    "yearly_tariff_class",
    "monthly_tariff_class_building_type",
    "seasonal_tariff_class_building_type",
    "yearly_tariff_class_building_type",
]

# Fixed-charge factors to try, matching the runner's
#   folder = f"mult{bl_mult}_{mult_case}_fixed{factor}"
# None means "also try the bare name with no _fixed suffix", which is what
# the older results trees use. Order matters: the first match wins.
fixed_charge_factor_list = [0, None]

# When True, list every mult* folder found under base_dir before loading.
LIST_AVAILABLE_FOLDERS = True


def fmt_factor(fac):
    """Format a fixed factor the way the folders do (0.0 -> '0')."""
    return f"{float(fac):g}"


def multiplier_text(value):
    """Format a multiplier the way the folders do (1.0 -> '1')."""
    value = float(value)
    return str(int(value)) if value.is_integer() else str(value)


def possible_case_directories(case, multiplier):
    """Candidate folder names for one case/multiplier combination."""
    names = []
    for mult_text in dict.fromkeys([multiplier_text(multiplier),
                                    str(multiplier)]):
        for prefix in (f"mult{mult_text}", f"mult_{mult_text}"):
            stem = f"{prefix}_{case}"
            for factor in fixed_charge_factor_list:
                if factor is None:
                    names.append(stem)
                else:
                    names.append(f"{stem}_fixed{fmt_factor(factor)}")
    return list(dict.fromkeys(names))


def find_case_json(case, multiplier):
    """Return (folder_name, json_path) for the first candidate that exists."""
    for name in possible_case_directories(case, multiplier):
        path = os.path.join(base_dir, name, filename)
        if os.path.exists(path):
            return name, path
    return None, None


# =========================
# Scenario-specific JSON schema
# =========================
SCENARIO_SCHEMA = {
    "Subscription": {
        "node": "SubscriptionSales",
        "prefix": "SubscriptionSales",
        "components": [
            "SubscriptionEnergyCharges",
            "SubscriptionDemandCharges",
            "SubscriptionFixedCharges",
            "SubscriptionNetDeviationCharges",
        ],
        "label": "Subscription",
    },
    "Options": {
        "node": "OptionSales",
        "prefix": "OptionSales",
        "components": [
            "OptionMarketCharges",
            "OptionPayoffCredits",   # negative; a credit to the customer
            "OptionFixedCharges",
        ],
        "label": "Option",
    },
}

if SCENARIO not in SCENARIO_SCHEMA:
    raise ValueError(
        f"SCENARIO must be one of {sorted(SCENARIO_SCHEMA)}; got {SCENARIO!r}")

schema = SCENARIO_SCHEMA[SCENARIO]


def flat_revenue(data, class_suffix):
    """Sum the flat-rate charge components for one customer class."""
    node = data["RetailSales"]["FlatSales"]["FlatSales" + class_suffix]
    return sum(
        node["Flat" + component + class_suffix]
        for component in ("EnergyCharges", "DemandCharges", "FixedCharges")
    )


def scenario_revenue(data, class_suffix):
    """Sum the active scenario's charge components for one customer class."""
    node = data["RetailSales"][schema["node"]][schema["prefix"] + class_suffix]
    return sum(
        node[component + class_suffix] for component in schema["components"]
    )


# =========================
# Labels / colors
# =========================
case_labels = {
    "time_varying": "Time Varying",
    "monthly_tariff_class": "Monthly | Tariff class",
    "seasonal_tariff_class": "Seasonal | Tariff class",
    "yearly_tariff_class": "Yearly | Tariff class",
    "monthly_tariff_class_building_type":
        "Monthly | Tariff class + building type",
    "seasonal_tariff_class_building_type":
        "Seasonal | Tariff class + building type",
    "yearly_tariff_class_building_type":
        "Yearly | Tariff class + building type",
}

case_colors = {
    "time_varying": "#9467bd",                         # Purple
    "monthly_tariff_class": "#1f77b4",                 # Blue
    "seasonal_tariff_class": "#17becf",                # Cyan/Teal
    "yearly_tariff_class": "#2ca02c",                  # Green
    "monthly_tariff_class_building_type": "#ff7f0e",   # Orange
    "seasonal_tariff_class_building_type": "#d62728",  # Red
    "yearly_tariff_class_building_type": "#8c564b",    # Brown
}

# Colors for multipliers (BrBG-style, brown -> teal)
mult_colors = {
    0: "#543005",
    0.2: "#8c510a",
    0.4: "#bf812d",
    0.6: "#dfc27d",
    0.8: "#c7eae5",
    1.0: "#5ab4ac",
    1.2: "#01665e",
}

hatch_patterns = {"Res": "", "Comm": "//", "Ind": "xx"}
hatch_flat_sub = {"Flat": "", "Sub": "//"}

# =========================
# Report configuration and what is on disk
# =========================
print(f"PROJECT_ROOT : {PROJECT_ROOT}")
print(f"env override : {os.environ.get('RATES_SCENARIO_DIR')}")
print(f"SCENARIO     : {SCENARIO} -> {schema['node']}")
print(f"base_dir     : {base_dir}  exists={os.path.isdir(base_dir)}")
print(f"out_dir      : {out_dir}")
print(f"JSON file    : {filename}")
print(f"cases        : {len(cases_to_compare)}")
print()

if not os.path.isdir(base_dir):
    raise FileNotFoundError(f"base_dir does not exist:\n  {base_dir}")

if LIST_AVAILABLE_FOLDERS:
    print("Folders under base_dir starting with 'mult':")
    present = sorted(
        p.name for p in Path(base_dir).iterdir()
        if p.is_dir() and p.name.startswith("mult")
    )
    for name in present:
        has_json = (Path(base_dir) / name / filename).is_file()
        print(f"  {'OK     ' if has_json else 'no JSON'} {name}")
    if not present:
        print("  [WARN] none found")
    print()

# =========================
# Collect data
# =========================
results = []
missing = []

for bl_mult in bl_mult_list:
    for mult_case in cases_to_compare:
        folder_name, filepath = find_case_json(mult_case, bl_mult)

        if filepath is None:
            expected = [
                os.path.join(base_dir, name, filename)
                for name in possible_case_directories(mult_case, bl_mult)
            ]
            missing.append((mult_case, bl_mult, expected))
            print(f"[MISSING] {mult_case} @ mult={bl_mult}")
            continue

        with open(filepath, "r") as f:
            data = json.load(f)

        try:
            res_flat_rev = flat_revenue(data, "Res")
            comm_flat_rev = flat_revenue(data, "Comm")
            ind_flat_rev = flat_revenue(data, "Ind")

            res_sub_rev = scenario_revenue(data, "Res")
            comm_sub_rev = scenario_revenue(data, "Comm")
            ind_sub_rev = scenario_revenue(data, "Ind")
        except KeyError as err:
            print(
                f"[ERROR] {filepath}\n"
                f"  Missing key {err}. This file may have been written for a "
                f"different rate scenario than SCENARIO={SCENARIO!r}."
            )
            continue

        required_rev = data["RequiredRevenue"]

        print(f"[LOADED]  {folder_name}")

        results.append({
            "BL_Mult": bl_mult,
            "Case": mult_case,
            "Case_Label": case_labels.get(mult_case, mult_case),
            "Folder": folder_name,
            "Res_Flat_Rev": res_flat_rev,
            "Res_Sub_Rev": res_sub_rev,
            "Res_Total_Rev": res_flat_rev + res_sub_rev,
            "Comm_Flat_Rev": comm_flat_rev,
            "Comm_Sub_Rev": comm_sub_rev,
            "Comm_Total_Rev": comm_flat_rev + comm_sub_rev,
            "Ind_Flat_Rev": ind_flat_rev,
            "Ind_Sub_Rev": ind_sub_rev,
            "Ind_Total_Rev": ind_flat_rev + ind_sub_rev,
            "Total_Flat_Rev": res_flat_rev + comm_flat_rev + ind_flat_rev,
            "Total_Sub_Rev": res_sub_rev + comm_sub_rev + ind_sub_rev,
            "Total_Rev": (res_flat_rev + res_sub_rev + comm_flat_rev +
                          comm_sub_rev + ind_flat_rev + ind_sub_rev),
            "Required_Rev": required_rev,
        })

# =========================
# DataFrame
# =========================
df = pd.DataFrame(results)

if df.empty:
    raise SystemExit(
        f"\nNo data found under:\n  {base_dir}\n"
        f"Checked {len(missing)} case/multiplier combination(s). Verify "
        f"SCENARIO, RESULTS_SUBFOLDER, bl_mult_list, cases_to_compare, and "
        f"fixed_charge_factor_list against the folder names listed above."
    )

print()
print(df.to_string(index=False))
csv_path = os.path.join(
    out_dir, f"revenue_comparison_detailed_{SCENARIO.lower()}.csv")
df.to_csv(csv_path, index=False)
print(f"\nCSV saved to: {csv_path}")


def _label(c):
    return case_labels.get(c, c)


def _color(c):
    return case_colors.get(c, "#7f7f7f")


# =========================
# PLOT 1: Multipliers on X-axis, cases as legend (stacked Res/Comm/Ind)
# =========================
def plot_by_multiplier(df, res_col, comm_col, ind_col, title, save_name):
    available_mults = sorted(df["BL_Mult"].unique())
    available_cases = [c for c in cases_to_compare if c in df["Case"].unique()]

    n_mults = len(available_mults)
    n_cases = max(len(available_cases), 1)

    fig, ax = plt.subplots(figsize=(16, 8))

    bar_width = 0.8 / n_cases          # auto-fit group width
    x_positions = np.arange(n_mults)

    for case_idx, case in enumerate(available_cases):
        case_data = df[df["Case"] == case].sort_values("BL_Mult")

        for _, row in case_data.iterrows():
            mult_idx = available_mults.index(row["BL_Mult"])
            x_pos = (x_positions[mult_idx]
                     + (case_idx - n_cases / 2 + 0.5) * bar_width)

            res_val = row[res_col] / 1e6
            comm_val = row[comm_col] / 1e6
            ind_val = row[ind_col] / 1e6
            color = _color(case)

            ax.bar(x_pos, res_val, bar_width, color=color, edgecolor="black",
                   linewidth=0.5, hatch=hatch_patterns["Res"])
            ax.bar(x_pos, comm_val, bar_width, bottom=res_val, color=color,
                   edgecolor="black", linewidth=0.5,
                   hatch=hatch_patterns["Comm"])
            ax.bar(x_pos, ind_val, bar_width, bottom=res_val + comm_val,
                   color=color, edgecolor="black", linewidth=0.5,
                   hatch=hatch_patterns["Ind"])

    req_rev = df["Required_Rev"].values[0] / 1e6
    ax.axhline(y=req_rev, color="red", linestyle="--", linewidth=2)

    ax.set_xticks(x_positions)
    ax.set_xticklabels(available_mults, fontsize=11)
    ax.set_xlabel("Baseline Demand Multiplier", fontsize=12)
    ax.set_ylabel("Revenue ($ Million)", fontsize=12)
    ax.set_title(title, fontsize=14)
    ax.grid(True, axis="y", alpha=0.3)

    case_handles = [
        Patch(facecolor=_color(c), edgecolor="black", label=_label(c))
        for c in available_cases
    ]
    hatch_handles = [
        Patch(facecolor="lightgray", edgecolor="black", hatch="",
              label="Residential"),
        Patch(facecolor="lightgray", edgecolor="black", hatch="//",
              label="Commercial"),
        Patch(facecolor="lightgray", edgecolor="black", hatch="xx",
              label="Industrial"),
    ]
    line_handle = [
        Line2D([0], [0], color="red", linestyle="--", linewidth=2,
               label="Required Revenue")
    ]

    legend1 = ax.legend(handles=case_handles, title="Tariff Design",
                        loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=9)
    ax.add_artist(legend1)
    ax.legend(handles=hatch_handles + line_handle, title="Customer Class",
              loc="upper left", bbox_to_anchor=(1.01, 0.45), fontsize=9)

    plt.tight_layout()
    plt.savefig(os.path.join(out_dir, save_name), dpi=300,
                bbox_inches="tight")
    plt.close(fig)
    print(f"Plot saved: {save_name}")


# =========================
# PLOT 2: Cases on X-axis, multipliers as legend (stacked Res/Comm/Ind)
# =========================
def plot_by_case(df, res_col, comm_col, ind_col, title, save_name):
    available_cases = [c for c in cases_to_compare if c in df["Case"].unique()]
    available_mults = sorted(df["BL_Mult"].unique())

    n_cases = len(available_cases)
    n_mults = max(len(available_mults), 1)

    fig, ax = plt.subplots(figsize=(18, 8))

    bar_width = 0.8 / n_mults
    x_positions = np.arange(n_cases)

    for mult_idx, mult in enumerate(available_mults):
        mult_data = df[df["BL_Mult"] == mult]

        for _, row in mult_data.iterrows():
            if row["Case"] not in available_cases:
                continue
            case_idx = available_cases.index(row["Case"])
            x_pos = (x_positions[case_idx]
                     + (mult_idx - n_mults / 2 + 0.5) * bar_width)

            res_val = row[res_col] / 1e6
            comm_val = row[comm_col] / 1e6
            ind_val = row[ind_col] / 1e6
            color = mult_colors.get(mult, "#7f7f7f")

            ax.bar(x_pos, res_val, bar_width, color=color, edgecolor="black",
                   linewidth=0.5, hatch=hatch_patterns["Res"])
            ax.bar(x_pos, comm_val, bar_width, bottom=res_val, color=color,
                   edgecolor="black", linewidth=0.5,
                   hatch=hatch_patterns["Comm"])
            ax.bar(x_pos, ind_val, bar_width, bottom=res_val + comm_val,
                   color=color, edgecolor="black", linewidth=0.5,
                   hatch=hatch_patterns["Ind"])

    req_rev = df["Required_Rev"].values[0] / 1e6
    ax.axhline(y=req_rev, color="red", linestyle="--", linewidth=2)

    ax.set_xticks(x_positions)
    ax.set_xticklabels([_label(c) for c in available_cases], rotation=45,
                       ha="right", fontsize=10)
    ax.set_xlabel("Tariff Design", fontsize=12)
    ax.set_ylabel("Revenue ($ Million)", fontsize=12)
    ax.set_title(title, fontsize=14)
    ax.grid(True, axis="y", alpha=0.3)

    mult_handles = [
        Patch(facecolor=mult_colors.get(m, "#7f7f7f"), edgecolor="black",
              label=f"Mult {m}")
        for m in available_mults
    ]
    hatch_handles = [
        Patch(facecolor="lightgray", edgecolor="black", hatch="",
              label="Residential"),
        Patch(facecolor="lightgray", edgecolor="black", hatch="//",
              label="Commercial"),
        Patch(facecolor="lightgray", edgecolor="black", hatch="xx",
              label="Industrial"),
    ]
    line_handle = [
        Line2D([0], [0], color="red", linestyle="--", linewidth=2,
               label="Required Revenue")
    ]

    legend1 = ax.legend(handles=mult_handles, title="Baseline Multiplier",
                        loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=9)
    ax.add_artist(legend1)
    ax.legend(handles=hatch_handles + line_handle, title="Customer Class",
              loc="upper left", bbox_to_anchor=(1.01, 0.5), fontsize=9)

    plt.tight_layout()
    plt.savefig(os.path.join(out_dir, save_name), dpi=300,
                bbox_inches="tight")
    plt.close(fig)
    print(f"Plot saved: {save_name}")


# =========================
# PLOT 3: Multipliers on X-axis, cases as legend (stacked Flat/Scenario)
# =========================
def plot_by_multiplier_flat_sub(df, flat_col, sub_col, title, save_name,
                                customer_class):
    available_mults = sorted(df["BL_Mult"].unique())
    available_cases = [c for c in cases_to_compare if c in df["Case"].unique()]

    n_mults = len(available_mults)
    n_cases = max(len(available_cases), 1)

    fig, ax = plt.subplots(figsize=(16, 8))

    bar_width = 0.8 / n_cases
    x_positions = np.arange(n_mults)

    for case_idx, case in enumerate(available_cases):
        case_data = df[df["Case"] == case].sort_values("BL_Mult")

        for _, row in case_data.iterrows():
            mult_idx = available_mults.index(row["BL_Mult"])
            x_pos = (x_positions[mult_idx]
                     + (case_idx - n_cases / 2 + 0.5) * bar_width)

            flat_val = row[flat_col] / 1e6
            sub_val = row[sub_col] / 1e6
            color = _color(case)

            ax.bar(x_pos, flat_val, bar_width, color=color, edgecolor="black",
                   linewidth=0.5, hatch=hatch_flat_sub["Flat"])
            ax.bar(x_pos, sub_val, bar_width, bottom=flat_val, color=color,
                   edgecolor="black", linewidth=0.5,
                   hatch=hatch_flat_sub["Sub"])

    ax.set_xticks(x_positions)
    ax.set_xticklabels(available_mults, fontsize=11)
    ax.set_xlabel("Baseline Demand Multiplier", fontsize=12)
    ax.set_ylabel("Revenue ($ Million)", fontsize=12)
    ax.set_title(title, fontsize=14)
    ax.grid(True, axis="y", alpha=0.3)

    case_handles = [
        Patch(facecolor=_color(c), edgecolor="black", label=_label(c))
        for c in available_cases
    ]
    hatch_handles = [
        Patch(facecolor="lightgray", edgecolor="black", hatch="",
              label="Flat Revenue"),
        Patch(facecolor="lightgray", edgecolor="black", hatch="//",
              label=f"{schema['label']} Revenue"),
    ]

    legend1 = ax.legend(handles=case_handles, title="Tariff Design",
                        loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=9)
    ax.add_artist(legend1)
    ax.legend(handles=hatch_handles, title="Revenue Type",
              loc="upper left", bbox_to_anchor=(1.01, 0.45), fontsize=9)

    plt.tight_layout()
    plt.savefig(os.path.join(out_dir, save_name), dpi=300,
                bbox_inches="tight")
    plt.close(fig)
    print(f"Plot saved: {save_name}")


# =========================
# Generate all plots
# =========================
tag = SCENARIO.lower()
label = schema["label"]

print("\n" + "=" * 60)
print("Generating plots with MULTIPLIERS on X-axis "
      "(stacked by Res, Comm, Ind)...")
print("=" * 60)

plot_by_multiplier(df, "Res_Total_Rev", "Comm_Total_Rev", "Ind_Total_Rev",
                   "Total Revenue Recovery by Multiplier and Tariff Design",
                   f"revenue_total_by_mult_{tag}.png")

plot_by_multiplier(df, "Res_Flat_Rev", "Comm_Flat_Rev", "Ind_Flat_Rev",
                   "Flat Revenue by Multiplier and Tariff Design",
                   f"revenue_flat_by_mult_{tag}.png")

plot_by_multiplier(df, "Res_Sub_Rev", "Comm_Sub_Rev", "Ind_Sub_Rev",
                   f"{label} Revenue by Multiplier and Tariff Design",
                   f"revenue_{tag}_by_mult.png")

print("\n" + "=" * 60)
print("Generating plots with CASES on X-axis (stacked by Res, Comm, Ind)...")
print("=" * 60)

plot_by_case(df, "Res_Total_Rev", "Comm_Total_Rev", "Ind_Total_Rev",
             "Total Revenue Recovery by Tariff Design and Multiplier",
             f"revenue_total_by_case_{tag}.png")

plot_by_case(df, "Res_Flat_Rev", "Comm_Flat_Rev", "Ind_Flat_Rev",
             "Flat Revenue by Tariff Design and Multiplier",
             f"revenue_flat_by_case_{tag}.png")

plot_by_case(df, "Res_Sub_Rev", "Comm_Sub_Rev", "Ind_Sub_Rev",
             f"{label} Revenue by Tariff Design and Multiplier",
             f"revenue_{tag}_by_case.png")

print("\n" + "=" * 60)
print(f"Generating plots with MULTIPLIERS on X-axis "
      f"(stacked by Flat, {label})...")
print("=" * 60)

plot_by_multiplier_flat_sub(
    df, "Res_Flat_Rev", "Res_Sub_Rev",
    f"Residential Revenue (Flat vs {label}) by Multiplier",
    f"revenue_res_flat_sub_by_mult_{tag}.png", "Residential")

plot_by_multiplier_flat_sub(
    df, "Comm_Flat_Rev", "Comm_Sub_Rev",
    f"Commercial Revenue (Flat vs {label}) by Multiplier",
    f"revenue_comm_flat_sub_by_mult_{tag}.png", "Commercial")

plot_by_multiplier_flat_sub(
    df, "Ind_Flat_Rev", "Ind_Sub_Rev",
    f"Industrial Revenue (Flat vs {label}) by Multiplier",
    f"revenue_ind_flat_sub_by_mult_{tag}.png", "Industrial")

if missing:
    print(f"\nMissing case/multiplier combinations: {len(missing)}")
    for case, mult, expected in missing[:5]:
        print(f"\n  {case} @ mult={mult}; looked for:")
        for path in expected:
            print(f"    {path}")
    if len(missing) > 5:
        print(f"\n  ... plus {len(missing) - 5} more")

print("\n" + "=" * 60)
print("All plots generated successfully!")
print(f"Saved to: {out_dir}")
print("=" * 60)