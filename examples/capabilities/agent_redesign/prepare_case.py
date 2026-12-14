#!/usr/bin/env python3
"""
Prepare a small standalone physics-stub case.

This script does NOT generate a GridLAB-D model or require HELICS. It writes
case_config.json for the redesigned physics-stub simulation.

Configuration is split in the style of the full DSOT workflow:

  case_config.json5   Case-specific dates, population, building and DER inputs
  system_config.json5 Shared market assumptions and capacity basis

The supported JSON5 reader is pyjson5. Strict JSON files work with Python's
built-in json module.

Capacity modes:
  - "coincident_estimate": estimate hourly aggregate load from sampled homes.
    This is a transparent planning estimate, not a feeder thermal study.
  - "upstream_transformer": use a supplied upstream transformer kVA rating,
    power factor, and operating fraction.
  - "stress_fraction": explicit stress-test override applied to estimated peak.
    This retains the old fraction-style behavior, but names and records it.

Population sampling here uses distributions supplied in the case config. To
match the full feeder generator's RECS behavior more closely, replace those
distributions with metadata-derived distributions from the desired RECS or
DSOT population files. This script deliberately does not instantiate the
GridLAB-D Feeder class.

To run, either:

python prepare_case.py \
  --case-config case_config.json5 \
  --system-config system_config.json5

or

python prepare_case.py --output example_case



"""

import argparse
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np

from tesp_support.agent_redesign.ev_agent_stub import EVDefinition
from tesp_support.agent_redesign.hvac_agent_stub import (
    HVACDefinition,
    KW_TO_BTU_PER_HR,
)


TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
DA_WINDOW_HOURS = 48


# ---------------------------------------------------------------------------
# Example configurations
# ---------------------------------------------------------------------------

DEFAULT_CASE_CONFIG = {
    "case_name": "example_case",
    "seed": 42,
    "start_time": "2016-08-10 00:00:00",
    "hours": 48,
    "population": {
        "households": 5,
        "customer_count_mix": {
            "residential": 1.0,
            "commercial": 0.0,
            "industrial": 0.0,
        },
        "house_type_weights": {
            "single_family_detached": 0.75,
            "single_family_attached": 0.10,
            "apartment": 0.10,
            "mobile_home": 0.05,
        },
        "income_weights": {
            "Low": 0.30,
            "Middle": 0.45,
            "Upper": 0.25,
        },
        "thermal_integrity_weights": {
            "Low": 0.25,
            "Average": 0.50,
            "High": 0.25,
        },
        "thermal_bins": {
            "Low":    {"Rwall": [9, 14],  "Rroof": [19, 29], "airchange": [0.55, 0.90]},
            "Average":{"Rwall": [13, 20], "Rroof": [25, 40], "airchange": [0.35, 0.70]},
            "High":   {"Rwall": [18, 25], "Rroof": [35, 50], "airchange": [0.20, 0.50]},
        },
    },
    "der": {
        # Marginal ownership targets. For a small sample, actual counts vary.
        "ev_deployment": 0.25,
        "solar_deployment": 0.15,
        "storage_deployment": 0.05,
        "income_weights": {
            "ev": {"Low": 0.10, "Middle": 0.30, "Upper": 0.60},
            "solar": {"Low": 0.12, "Middle": 0.30, "Upper": 0.58},
            "storage": {"Low": 0.12, "Middle": 0.30, "Upper": 0.58},
        },
        "solar_allowed_house_types": [
            "single_family_detached",
            "single_family_attached",
        ],
        "storage_requires_solar": True,
        "ev": {
            "max_charge_w": [7200, 9600],
            "efficiency": 0.90,
            "range_miles": [220, 260, 300],
            "miles_per_kwh": 3.3,
            "daily_miles_range": [25, 60],
            "initial_soc_range": [0.45, 0.80],
        },
        "solar": {"rated_kw_range": [3.0, 8.0]},
        "storage": {
            "capacity_kwh_range": [5.0, 15.0],
            "max_power_kw_range": [2.5, 7.5],
        },
    },
    "building": {
        "sqft_range": [1300, 2600],
        "cooling_cop_range": [3.4, 4.6],
        "stories": [1, 2],
        "cooling": "ELECTRIC",
        "heating": "HEAT_PUMP",
        "Rfloor": 19.0,
        "Rdoors": 3.0,
        "ceiling_height": 8.0,
        "thermal_mass_per_floor_area": 2.5,
        "aspect_ratio": 1.5,
        "over_sizing_factor": 0.2,
    },
    "hvac": {
        "participation": 1.0,
        "cool_setpoint_f": 74.0,
        "heat_setpoint_f": 67.0,
        "deadband_f": 2.0,
        "slider_range": [0.3, 0.85],
    },
    "other_load": {
        "peak_kw_range": [1.2, 2.2],
        "hourly_shape": [
            0.35, 0.30, 0.28, 0.27, 0.28, 0.35, 0.55, 0.70,
            0.60, 0.50, 0.48, 0.50, 0.52, 0.50, 0.50, 0.55,
            0.65, 0.85, 1.00, 0.95, 0.85, 0.70, 0.55, 0.42,
        ],
    },
}

DEFAULT_SYSTEM_CONFIG = {
    "simulation": {
        "rt_period_s": 300,
        "da_window_hours": DA_WINDOW_HOURS,
        "weather_start": "2016-08-10 00:00:00",
    },
    "market": {
        "bus": 1,
        "unit": "kW",
        "wholesale_price_cap": 0.30,
        "retail_price_cap": 0.50,
        "retail_price_floor": 1e-3,
        "num_samples": 1000,
        "distribution_charge_rate": 0.04,
        "dso_retail_scaling": 1.25,
        "transformer_degradation": False,
        "transformer_pricing": "average",
        "congestion_price": 0.01,
    },
    "capacity": {
        "mode": "coincident_estimate",
        # Used only for upstream_transformer mode:
        "upstream_transformer_kva": None,
        "power_factor": 0.95,
        "operating_fraction": 0.90,
        # Used only for stress_fraction mode:
        "stress_fraction": 0.45,
        # Recorded as an explicit modeling assumption in either estimate mode.
        "hvac_coincidence_factor": 0.65,
        "ev_coincidence_factor": 0.35,
        "include_solar_offset": False,
    },
    "weather": {
        "mean_temperature_f": 86.0,
        "daily_mean_rise_f": 1.5,
        "daily_temperature_swing_f": 11.0,
    },
}


# ---------------------------------------------------------------------------
# Config loading and sampling helpers
# ---------------------------------------------------------------------------

def load_config(path: str | None, defaults: dict) -> dict:
    """Load JSON or JSON5, falling back to the documented defaults."""
    if path is None:
        return defaults

    text = Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            import pyjson5
        except ImportError as exc:
            raise RuntimeError(
                f"{path} is JSON5; install pyjson5 or convert it to strict JSON."
            ) from exc
        return pyjson5.loads(text)


def weighted_choice(rng: np.random.Generator, weights: dict) -> str:
    """Choose a key using nonnegative weights."""
    keys = list(weights)
    values = np.asarray([float(weights[k]) for k in keys], dtype=float)
    if not keys or np.any(values < 0) or values.sum() <= 0:
        raise ValueError(f"Invalid probability weights: {weights}")
    return keys[int(rng.choice(len(keys), p=values / values.sum()))]


def uniform_range(rng: np.random.Generator, bounds) -> float:
    return float(rng.uniform(float(bounds[0]), float(bounds[1])))


def ownership_probabilities(houses: list, target_rate: float,
                            income_weights: dict, eligible) -> dict:
    """
    Give eligible homes income-weighted ownership probabilities whose expected
    count is target_rate * total households, capped at probability 1.

    This normalizes weights over the sampled eligible population. Consequently,
    it is a small-case allocation rule, not a claim that a tiny sample exactly
    reproduces a survey's population-level conditional probabilities.
    """
    eligible_houses = [h for h in houses if eligible(h)]
    target_count = max(0.0, float(target_rate)) * len(houses)
    if not eligible_houses or target_count <= 0:
        return {}

    raw = [
    float(income_weights.get(h["population"]["income"], 1.0))
    for h in eligible_houses
]
    if sum(raw) <= 0:
        return {}

    # Iteratively allocate expected ownership while respecting p <= 1.
    probs = {}
    remaining = target_count
    active = list(zip(eligible_houses, raw))
    while active and remaining > 0:
        denom = sum(w for _, w in active)
        capped = []
        for house, weight in active:
            p = remaining * weight / denom
            if p >= 1:
                probs[house["name"]] = 1.0
                remaining -= 1.0
                capped.append(house["name"])
        if not capped:
            for house, weight in active:
                probs[house["name"]] = min(1.0, remaining * weight / denom)
            break
        active = [(h, w) for h, w in active if h["name"] not in capped]
    return probs


def make_weather(hours: int, start: dt.datetime, weather_cfg: dict,
                 rng: np.random.Generator) -> dict:
    temps, humidity, solar = [], [], []
    for i in range(hours):
        hour = (start.hour + i) % 24
        day = i // 24
        mean = (
            float(weather_cfg["mean_temperature_f"])
            + float(weather_cfg["daily_mean_rise_f"]) * day
        )
        swing = float(weather_cfg["daily_temperature_swing_f"])
        temp = mean + swing * math.sin(2 * math.pi * (hour - 9) / 24)
        temps.append(round(temp + float(rng.normal(0, 0.6)), 2))
        humidity.append(round(0.55 - 0.15 * math.sin(2 * math.pi * (hour - 9) / 24), 3))
        solar.append(round(max(0.0, 75.0 * math.sin(math.pi * (hour - 6) / 13)), 2))
    return {
        "start": start.strftime(TIME_FORMAT),
        "step_hours": 1,
        "outdoor_air_temp": temps,
        "humidity": humidity,
        "solar_flux": solar,
    }

def make_households(case_cfg: dict, system_cfg: dict, rng: np.random.Generator) -> list:
    pop = case_cfg["population"]
    building_cfg = case_cfg["building"]
    hvac_cfg = case_cfg["hvac"]
    other_cfg = case_cfg["other_load"]

    market = system_cfg["market"]
    price_cap = float(market["retail_price_cap"])
    price_floor = float(market.get("retail_price_floor", 1e-3))

    houses = []
    for i in range(int(pop["households"])):
        name = f"house_{i + 1}"
        house_type = weighted_choice(rng, pop["house_type_weights"])
        income = weighted_choice(rng, pop["income_weights"])
        integrity = weighted_choice(rng, pop["thermal_integrity_weights"])
        thermal = pop["thermal_bins"][integrity]

        home = {
            "sqft": round(uniform_range(rng, building_cfg["sqft_range"])),
            "stories": int(rng.choice(building_cfg["stories"])),
            "doors": 3,
            "cooling": building_cfg["cooling"],
            "heating": building_cfg["heating"],
            "Rwall": round(uniform_range(rng, thermal["Rwall"]), 1),
            "Rroof": round(uniform_range(rng, thermal["Rroof"]), 1),
            "Rfloor": float(building_cfg["Rfloor"]),
            "Rdoors": float(building_cfg["Rdoors"]),
            "airchange_per_hour": round(uniform_range(rng, thermal["airchange"]), 2),
            "ceiling_height": float(building_cfg["ceiling_height"]),
            "thermal_mass_per_floor_area": float(building_cfg["thermal_mass_per_floor_area"]),
            "aspect_ratio": float(building_cfg["aspect_ratio"]),
            "exterior_wall_fraction": 1.0,
            "exterior_floor_fraction": 1.0,
            "exterior_ceiling_fraction": 1.0,
            "window_exterior_transmission_coefficient": 0.6,
            "glazing_layers": 2,
            "glass_type": 1,
            "window_frame": 1,
            "glazing_treatment": 1,
            "cooling_COP": round(uniform_range(rng, building_cfg["cooling_cop_range"]), 2),
            "over_sizing_factor": float(building_cfg["over_sizing_factor"]),
        }

        hvac = {
            "wakeup_start": 6.5, "daylight_start": 8.5,
            "evening_start": 17.5, "night_start": 22.5,
            "weekend_day_start": 8.0, "weekend_night_start": 22.5,
            "wakeup_set_cool": float(hvac_cfg["cool_setpoint_f"]),
            "daylight_set_cool": float(hvac_cfg["cool_setpoint_f"]) + 3.0,
            "evening_set_cool": float(hvac_cfg["cool_setpoint_f"]),
            "night_set_cool": float(hvac_cfg["cool_setpoint_f"]) - 1.0,
            "weekend_day_set_cool": float(hvac_cfg["cool_setpoint_f"]) + 1.0,
            "weekend_night_set_cool": float(hvac_cfg["cool_setpoint_f"]) - 1.0,
            "wakeup_set_heat": float(hvac_cfg["heat_setpoint_f"]),
            "daylight_set_heat": float(hvac_cfg["heat_setpoint_f"]) - 3.0,
            "evening_set_heat": float(hvac_cfg["heat_setpoint_f"]),
            "night_set_heat": float(hvac_cfg["heat_setpoint_f"]) - 2.0,
            "weekend_day_set_heat": float(hvac_cfg["heat_setpoint_f"]),
            "weekend_night_set_heat": float(hvac_cfg["heat_setpoint_f"]) - 2.0,
            "deadband": float(hvac_cfg["deadband_f"]),
            "range_high_limit": 5.0,
            "range_low_limit": 3.0,
            "cooling_participating": True,
            "heating_participating": True,
            "slider_setting": round(uniform_range(rng, hvac_cfg["slider_range"]), 3),
            "price_cap": price_cap,
            "price_floor": price_floor,
        }

        houses.append({
            "name": name,
            "meter": f"{name}_meter",
            "population": {
                "house_type": house_type,
                "income": income,
                "thermal_integrity": integrity,
            },
            "house": home,
            "hvac": hvac,
            "initial_air_temp": hvac["night_set_cool"] + float(rng.uniform(-0.5, 0.5)),
            "ev": None,
            "solar": None,
            "battery": None,
            "other_load_peak_kw": round(uniform_range(rng, other_cfg["peak_kw_range"]), 2),
            "other_load_shape": other_cfg["hourly_shape"],
            "other_load_noise": 0.08,
        })

    der = case_cfg["der"]
    type_allowed = set(der["solar_allowed_house_types"])
    ev_p = ownership_probabilities(
        houses, der["ev_deployment"], der["income_weights"]["ev"], lambda h: True
    )
    solar_p = ownership_probabilities(
        houses, der["solar_deployment"], der["income_weights"]["solar"],
        lambda h: h["population"]["house_type"] in type_allowed,
    )

    for h in houses:
        if rng.random() < ev_p.get(h["name"], 0.0):
            ev_cfg = der["ev"]
            arrival_hour = float(rng.uniform(16.75, 19.5))
            leave_hour = float(rng.uniform(6.5, 8.5))
            h["ev"] = {
                "max_charge": float(rng.choice(ev_cfg["max_charge_w"])),
                "ev_mode": "V1G",
                "efficiency": float(ev_cfg["efficiency"]),
                "range_miles": float(rng.choice(ev_cfg["range_miles"])),
                "miles_per_kWh": float(ev_cfg["miles_per_kwh"]),
                "daily_miles": round(uniform_range(rng, ev_cfg["daily_miles_range"]), 1),
                "arrival_home": 100 * int(arrival_hour) + int((arrival_hour % 1) * 60),
                "home_duration": int(((leave_hour + 24 - arrival_hour) % 24) * 3600),
                "slider_setting": round(float(rng.uniform(0.4, 0.9)), 3),
                "boundary_cond": "slider_based",
                "participating": True,
                "charge_curve": "generic_taper",
                "price_cap": price_cap,
                "price_floor": price_floor,
                "initial_soc": round(uniform_range(rng, ev_cfg["initial_soc_range"]), 3),
            }

        if rng.random() < solar_p.get(h["name"], 0.0):
            h["solar"] = {
                "rated_kw": round(uniform_range(rng, der["solar"]["rated_kw_range"]), 2),
                "participating": True,
            }

    # Storage deployment is marginal over households, but can be conditional
    # on solar ownership, as in a common behind-the-meter storage assumption.
    storage_eligible = lambda h: (
        h["solar"] is not None if der["storage_requires_solar"] else True
    )
    batt_p = ownership_probabilities(
        houses, der["storage_deployment"], der["income_weights"]["storage"],
        storage_eligible,
    )
    for h in houses:
        if rng.random() < batt_p.get(h["name"], 0.0):
            b = der["storage"]
            h["battery"] = {
                "capacity_kwh": round(uniform_range(rng, b["capacity_kwh_range"]), 2),
                "max_power_kw": round(uniform_range(rng, b["max_power_kw_range"]), 2),
                "participating": True,
                "price_cap": price_cap,
                "price_floor": price_floor,
            }

    return houses


# ---------------------------------------------------------------------------
# Load and capacity calculations
# ---------------------------------------------------------------------------

def rated_house_kw(house_record: dict) -> dict:
    """Return device nameplate kW for capacity diagnostics."""
    h = house_record
    hvac_def = HVACDefinition.config(h["house"], h["hvac"])
    hvac_kw = hvac_def.design_cooling_capacity / (
        h["house"]["cooling_COP"] * KW_TO_BTU_PER_HR
    )
    ev_kw = (
        float(h["ev"]["max_charge"]) / 1000.0
        if h["ev"] is not None else 0.0
    )
    return {"hvac": float(hvac_kw), "ev": ev_kw, "other": float(h["other_load_peak_kw"])}


def estimate_coincident_peak_kw(houses: list, weather: dict,
                                capacity_cfg: dict) -> tuple[float, list]:
    """
    Estimate a coincident peak from hourly component profiles.

    HVAC and EV diversity factors are explicit assumptions. This is suitable
    for a small synthetic case's market limit, not for equipment protection,
    planning certification, or a feeder load-flow study.
    """
    n = len(weather["outdoor_air_temp"])
    aggregate = np.zeros(n, dtype=float)
    hvac_div = float(capacity_cfg["hvac_coincidence_factor"])
    ev_div = float(capacity_cfg["ev_coincidence_factor"])

    for h in houses:
        rated = rated_house_kw(h)
        other_shape = h["other_load_shape"]
        for i in range(n):
            hour = i % 24
            outdoor = float(weather["outdoor_air_temp"][i])
            # A simple cooling-load proxy; capped at nameplate. This is an
            # estimate, not a thermal simulation of the stub HVAC observer.
            cooling_fraction = min(1.0, max(0.0, (outdoor - 68.0) / 24.0))
            hvac_kw = rated["hvac"] * cooling_fraction * hvac_div
            other_kw = rated["other"] * float(other_shape[hour])

            ev_kw = 0.0
            ev = h["ev"]
            if ev is not None:
                arrival = float(ev["arrival_home"])
                arr_hour = int(arrival // 100)
                leave_hour = int((arrival + float(ev["home_duration"]) / 3600) // 100) % 24
                at_home = (
                    hour >= arr_hour or hour < leave_hour
                    if arr_hour > leave_hour else arr_hour <= hour < leave_hour
                )
                if at_home:
                    ev_kw = rated["ev"] * ev_div

            # Solar offsets coincident demand in this simplified estimate.
            solar_kw = 0.0
            if (capacity_cfg.get("include_solar_offset", False)
                    and h["solar"] is not None and 6 <= hour <= 18):
                solar_kw = float(h["solar"]["rated_kw"]) * max(0.0, math.sin(math.pi * (hour - 6) / 12))

            aggregate[i] += max(0.0, hvac_kw + other_kw + ev_kw - solar_kw)

    return float(aggregate.max(initial=0.0)), aggregate.tolist()


def determine_capacity(houses: list, weather: dict, system_cfg: dict) -> dict:
    cfg = system_cfg["capacity"]
    peak_kw, hourly = estimate_coincident_peak_kw(houses, weather, cfg)
    mode = cfg["mode"]

    if mode == "coincident_estimate":
        capacity_kw = peak_kw
        basis = "maximum estimated hourly coincident net load"
    elif mode == "stress_fraction":
        capacity_kw = peak_kw * float(cfg["stress_fraction"])
        basis = (
            "estimated coincident peak multiplied by explicit stress_fraction "
            f"({cfg['stress_fraction']})"
        )
    elif mode == "upstream_transformer":
        kva = cfg.get("upstream_transformer_kva")
        if kva is None or float(kva) <= 0:
            raise ValueError(
                "upstream_transformer mode requires a positive "
                "capacity.upstream_transformer_kva"
            )
        capacity_kw = (
            float(kva)
            * float(cfg["power_factor"])
            * float(cfg["operating_fraction"])
        )
        basis = (
            "upstream transformer kVA × power factor × operating fraction"
        )
    else:
        raise ValueError(f"Unknown capacity mode: {mode}")

    if capacity_kw <= 0:
        raise ValueError("Calculated DSO capacity must be positive.")

    return {
        "mode": mode,
        "basis": basis,
        "DSO_Q_max_kw": round(capacity_kw, 3),
        "estimated_coincident_peak_kw": round(peak_kw, 3),
        "hourly_estimated_load_kw": [round(x, 3) for x in hourly],
        "assumptions": {
            "hvac_coincidence_factor": cfg["hvac_coincidence_factor"],
            "ev_coincidence_factor": cfg["ev_coincidence_factor"],
            "upstream_transformer_kva": cfg.get("upstream_transformer_kva"),
            "power_factor": cfg["power_factor"],
            "operating_fraction": cfg["operating_fraction"],
            "stress_fraction": cfg["stress_fraction"],
        },
    }


def wholesale_curves(capacity_kw: float) -> dict:
    """Small-case quadratic price curves, scaled to the selected capacity."""
    c = [
        round(
            0.025
            + 0.035 * math.exp(-((hour - 18) / 2.5) ** 2)
            + 0.008 * math.exp(-((hour - 8) / 1.5) ** 2),
            5,
        )
        for hour in range(24)
    ]
    return {
        "curve_a": [[0.02 / capacity_kw**2] * 24 for _ in range(7)],
        "curve_b": [[0.03 / capacity_kw] * 24 for _ in range(7)],
        "curve_c": [c for _ in range(7)],
    }


# ---------------------------------------------------------------------------
# Case preparation
# ---------------------------------------------------------------------------

def prepare_case(case_cfg: dict, system_cfg: dict, output_dir: str | None = None) -> Path:
    rng = np.random.default_rng(int(case_cfg["seed"]))
    start = dt.datetime.strptime(case_cfg["start_time"], TIME_FORMAT)
    hours = int(case_cfg["hours"])
    if hours <= 0:
        raise ValueError("hours must be positive")

    houses = make_households(case_cfg, system_cfg, rng)
    weather_hours = hours + int(system_cfg["simulation"]["da_window_hours"]) + 1
    weather = make_weather(
        weather_hours, start, system_cfg["weather"], rng
    )

    capacity = determine_capacity(houses, weather, system_cfg)
    capacity_kw = capacity["DSO_Q_max_kw"]
    market = system_cfg["market"]
    window = int(system_cfg["simulation"]["da_window_hours"])

    rated = {h["name"]: rated_house_kw(h) for h in houses}
    dso = {
        "bus": int(market["bus"]),
        "unit": market["unit"],
        "windowLength": window,
        "pricecap": float(market["wholesale_price_cap"]),
        "num_samples": int(market["num_samples"]),
        "DSO_Q_max": capacity_kw,
        "transformer_degradation": bool(market["transformer_degradation"]),
        "transformer_pricing": market["transformer_pricing"],
        "congestion_price": float(market["congestion_price"]),
        "distribution_charge_rate": float(market["distribution_charge_rate"]),
        "dso_retail_scaling": float(market["dso_retail_scaling"]),
        "number_of_customers": len(houses),
        "number_of_gld_homes": len(houses),
        "RCI_customer_count_mix": case_cfg["population"]["customer_count_mix"],
        "quadratic": True,
        **wholesale_curves(capacity_kw),
    }

    # These are the existing lightweight case's transformer aging parameters.
    # P_Rated is deliberately tied to the selected capacity basis and stored
    # in watts, while DSO_Q_max is in kW.
    retail = {
        "unit": market["unit"],
        "pricecap": float(market["retail_price_cap"]),
        "num_samples": int(market["num_samples"]),
        "windowLength": window,
        "period_da": 3600,
        "period_rt": int(system_cfg["simulation"]["rt_period_s"]),
        "Q_max": capacity_kw,
        "maxPuLoading": 1.5,
        "OperatingPeriod": 1440,
        "timeStep": 1,
        "Tamb": 30,
        "delta_T_TO_init": 25,
        "delta_T_W_init": 25,
        "BP": 100000,
        "toc_A": 1,
        "toc_B": 1,
        "Base_Year": 180000 / 8760,
        "Sec_V": 69000,
        "NLL_rate": 0.3,
        "LL_rate": 1.0,
        "TOU_TOR": 75,
        "TOU_GR": 5,
        "Oil_n": 0.8,
        "Wind_m": 0.8,
        "delta_T_TOR": 55,
        "delta_T_ave_wind_R": 65,
        "P_Rated": capacity_kw * 1000.0,
    }

    end = start + dt.timedelta(hours=hours)
    output = {
        "case_name": case_cfg["case_name"],
        "seed": int(case_cfg["seed"]),
        "StartTime": start.strftime(TIME_FORMAT),
        "EndTime": end.strftime(TIME_FORMAT),
        "rt_period_s": int(system_cfg["simulation"]["rt_period_s"]),
        "markets": {"DSO_1": dso, "Retail_1": retail},
        "site_agent": {
            h["meter"]: {"participating": True} for h in houses
        },
        "weather": weather,
        "houses": {h["name"]: h for h in houses},
        "rated_kw": rated,
        "capacity_diagnostics": capacity,
        "population_diagnostics": {
            "requested_households": int(case_cfg["population"]["households"]),
            "actual_ev_count": sum(h["ev"] is not None for h in houses),
            "actual_solar_count": sum(h["solar"] is not None for h in houses),
            "actual_battery_count": sum(h["battery"] is not None for h in houses),
            "house_type_counts": {
                t: sum(h["population"]["house_type"] == t for h in houses)
                for t in case_cfg["population"]["house_type_weights"]
            },
            "income_counts": {
                income: sum(h["population"]["income"] == income for h in houses)
                for income in case_cfg["population"]["income_weights"]
            },
        },
    }

    folder = Path(output_dir or case_cfg["case_name"])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "case_config.json"
    path.write_text(json.dumps(output, indent=2), encoding="utf-8")

    print(f"Wrote {path}")
    print(
        f"Homes={len(houses)}, EVs={output['population_diagnostics']['actual_ev_count']}, "
        f"solar={output['population_diagnostics']['actual_solar_count']}, "
        f"batteries={output['population_diagnostics']['actual_battery_count']}"
    )
    print(
        f"DSO_Q_max={capacity_kw:.2f} kW "
        f"(basis: {capacity['basis']}; estimated peak "
        f"{capacity['estimated_coincident_peak_kw']:.2f} kW)"
    )
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-config", help="case/population JSON or JSON5 file")
    parser.add_argument("--system-config", help="system/market JSON or JSON5 file")
    parser.add_argument("--output", help="output folder; defaults to case_name")
    args = parser.parse_args()

    case_cfg = load_config(args.case_config, DEFAULT_CASE_CONFIG)
    system_cfg = load_config(args.system_config, DEFAULT_SYSTEM_CONFIG)
    prepare_case(case_cfg, system_cfg, args.output)


if __name__ == "__main__":
    main()