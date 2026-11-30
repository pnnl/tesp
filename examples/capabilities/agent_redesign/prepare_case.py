# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: prepare_case.py
"""Prepares a small transactive case for the redesigned agents and DSO.

A handful of houses, each with a participating HVAC system and a
participating EV, are served by one DSO made of the three redesigned
entities (agent_redesign/dso.py, dmo.py, lse.py). The devices are simulated
with the physics stubs (PhysicsStubHVACObserver, PhysicsStubEVObserver), so
no GridLAB-D or HELICS is needed.

The case file follows the DSO+T agent dictionary layout where it can
('markets' with 'DSO_1' and 'Retail_1', 'site_agent'), so the entities are
built with their ``from_dsot_config`` constructors.

Usage:
    python prepare_case.py                       # 5 houses, 48 hours -> ./example_case
    python prepare_case.py --houses 8 --hours 24 --capacity-fraction 0.4 --name my_case

Then:
    python run_case.py example_case
    python dashboard.py example_case
"""
import argparse
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np

from tesp_support.agent_redesign.ev_agent_stub import EVDefinition
from tesp_support.agent_redesign.hvac_agent_stub import KW_TO_BTU_PER_HR, HVACDefinition

START = dt.datetime(2016, 8, 10)     # a Wednesday in August (cooling season)
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
DA_WINDOW_HOURS = 48
RETAIL_PRICE_CAP = 0.50              # $/kWh
WHOLESALE_PRICE_CAP = 0.30           # $/kWh

# House from the DSO+T hvac_agent.py test(), varied per house below
BASE_HOUSE = {
    "sqft": 1800.0, "stories": 1, "doors": 3,
    "cooling": "ELECTRIC", "heating": "HEAT_PUMP",
    "Rroof": 30.0, "Rwall": 13.0, "Rfloor": 19.0, "Rdoors": 3.0,
    "airchange_per_hour": 0.5, "ceiling_height": 8,
    "thermal_mass_per_floor_area": 2.5, "aspect_ratio": 1.5,
    "exterior_wall_fraction": 1.0, "exterior_floor_fraction": 1.0, "exterior_ceiling_fraction": 1.0,
    "window_exterior_transmission_coefficient": 0.6,
    "glazing_layers": 2, "glass_type": 1, "window_frame": 1, "glazing_treatment": 1,
    "cooling_COP": 4.0, "over_sizing_factor": 0.2,
}

# DSO+T thermostat schedule (decimal hours and degF), varied per house below
BASE_HVAC = {
    "wakeup_start": 6.5, "daylight_start": 8.5, "evening_start": 17.5, "night_start": 22.5,
    "weekend_day_start": 8.0, "weekend_night_start": 22.5,
    "wakeup_set_cool": 74.0, "daylight_set_cool": 77.0, "evening_set_cool": 74.0, "night_set_cool": 73.0,
    "weekend_day_set_cool": 75.0, "weekend_night_set_cool": 73.0,
    "wakeup_set_heat": 68.0, "daylight_set_heat": 65.0, "evening_set_heat": 68.0, "night_set_heat": 66.0,
    "weekend_day_set_heat": 67.0, "weekend_night_set_heat": 66.0,
    "deadband": 2.0, "range_high_limit": 5.0, "range_low_limit": 3.0,
    "cooling_participating": True, "heating_participating": True,
}

# DSO+T transformer owning-cost parameters (TOC_dict); P_Rated is set from capacity
BASE_TOC = {
    "OperatingPeriod": 1440, "timeStep": 1, "Tamb": 30, "delta_T_TO_init": 25, "delta_T_W_init": 25,
    "BP": 100000, "toc_A": 1, "toc_B": 1, "Base_Year": 180000 / 8760, "Sec_V": 69000,
    "NLL_rate": 0.3, "LL_rate": 1.0, "TOU_TOR": 75, "TOU_GR": 5, "Oil_n": 0.8, "Wind_m": 0.8,
    "delta_T_TOR": 55, "delta_T_ave_wind_R": 65,
}

# Typical residential plug and appliance load shape by hour (fraction of the house's peak)
OTHER_LOAD_SHAPE = [0.35, 0.30, 0.28, 0.27, 0.28, 0.35, 0.55, 0.70, 0.60, 0.50, 0.48, 0.50,
                    0.52, 0.50, 0.50, 0.55, 0.65, 0.85, 1.00, 0.95, 0.85, 0.70, 0.55, 0.42]


def hhmm(minutes: float) -> float:
    """Minutes after midnight -> DSO+T HHMM time of day."""
    minutes = int(round(minutes)) % 1440
    return float(100 * (minutes // 60) + minutes % 60)


def weather_series(hours: int, rng: np.random.Generator) -> dict:
    """Hourly synthetic summer weather: daily temperature cycle peaking mid-afternoon."""
    temp, humidity, solar = [], [], []
    for i in range(hours):
        h = (START.hour + i) % 24
        day = i // 24
        mean = 86.0 + 1.5 * day                       # each day a little hotter
        temp.append(round(mean + 11.0 * math.sin(2 * math.pi * (h - 9) / 24) + rng.normal(0, 0.6), 2))
        humidity.append(round(0.55 - 0.15 * math.sin(2 * math.pi * (h - 9) / 24), 3))
        solar.append(round(max(0.0, 75.0 * math.sin(math.pi * (h - 6) / 13)), 2))
    return {"start": START.strftime(TIME_FORMAT), "step_hours": 1,
            "outdoor_air_temp": temp, "humidity": humidity, "solar_flux": solar}


def wholesale_curves(capacity_kw: float) -> dict:
    """7x24 coefficients of the LSE's wholesale price forecast, P = a*Q^2 + b*Q + c [$/kWh].

    c follows a daily price shape with an afternoon/evening peak; b and a add
    about 0.03 and 0.02 $/kWh at full substation capacity.
    """
    c_day = [round(0.025 + 0.035 * math.exp(-((h - 18) / 2.5) ** 2) + 0.008 * math.exp(-((h - 8) / 1.5) ** 2), 5)
             for h in range(24)]
    return {"curve_a": [[0.02 / capacity_kw ** 2] * 24 for _ in range(7)],
            "curve_b": [[0.03 / capacity_kw] * 24 for _ in range(7)],
            "curve_c": [c_day for _ in range(7)]}


def make_house(i: int, rng: np.random.Generator) -> dict:
    name = f"house_{i + 1}"
    house = dict(BASE_HOUSE)
    house.update({
        "sqft": round(float(rng.uniform(1300, 2600)), 0),
        "Rwall": round(float(rng.uniform(11, 19)), 1),
        "Rroof": round(float(rng.uniform(25, 40)), 1),
        "airchange_per_hour": round(float(rng.uniform(0.35, 0.8)), 2),
        "cooling_COP": round(float(rng.uniform(3.4, 4.6)), 2),
        "over_sizing_factor": round(float(rng.uniform(0.1, 0.3)), 3),
    })
    offset = float(rng.choice([-1.0, 0.0, 0.0, 1.0]))
    hvac = dict(BASE_HVAC)
    for key in hvac:
        if key.endswith("_set_cool") or key.endswith("_set_heat"):
            hvac[key] += offset
    hvac.update({"slider_setting": round(float(rng.uniform(0.3, 0.85)), 3),
                 "price_cap": RETAIL_PRICE_CAP, "price_floor": 1e-3})

    arrival = float(rng.uniform(16.75, 19.5)) * 60                   # minutes after midnight
    departure = float(rng.uniform(6.5, 8.5)) * 60
    ev = {
        "max_charge": float(rng.choice([7200.0, 9600.0])), "ev_mode": "V1G", "efficiency": 0.9,
        "range_miles": float(rng.choice([220.0, 260.0, 300.0])), "miles_per_kWh": 3.3,
        "daily_miles": round(float(rng.uniform(25, 60)), 1),
        "arrival_home": hhmm(arrival), "home_duration": round((departure + 1440 - arrival) * 60.0, 0),
        "slider_setting": round(float(rng.uniform(0.4, 0.9)), 3), "boundary_cond": "slider_based",
        "participating": True, "charge_curve": "generic_taper",
        "price_cap": RETAIL_PRICE_CAP, "price_floor": 1e-3,
        "initial_soc": round(float(rng.uniform(0.45, 0.8)), 3),
    }
    other_peak_kw = round(float(rng.uniform(1.2, 2.2)), 2)
    return {
        "name": name,
        "meter": f"{name}_meter",
        "house": house,
        "hvac": hvac,
        "initial_air_temp": hvac["night_set_cool"] + float(rng.uniform(-0.5, 0.5)),
        "ev": ev,
        "other_load_peak_kw": other_peak_kw,
        "other_load_shape": OTHER_LOAD_SHAPE,
        "other_load_noise": 0.08,                        # relative std of the actual vs. forecast
    }


def rated_kw(house: dict) -> dict:
    """Rated electrical demand of each end use [kW], used to size the substation."""
    definition = HVACDefinition.config(house["house"], house["hvac"])
    hvac_kw = definition.design_cooling_capacity / (definition.cooling_COP * KW_TO_BTU_PER_HR)
    ev_kw = EVDefinition.config(house["ev"]).max_charge_kw
    return {"hvac": hvac_kw, "ev": ev_kw, "other": house["other_load_peak_kw"]}


def prepare_case(name: str, houses: int, hours: int, seed: int, capacity_fraction: float) -> Path:
    rng = np.random.default_rng(seed)
    case = [make_house(i, rng) for i in range(houses)]
    rated = [rated_kw(h) for h in case]
    total_rated = sum(sum(r.values()) for r in rated)
    capacity_kw = round(capacity_fraction * total_rated, 1)

    dso = {
        "bus": 1, "unit": "kW", "windowLength": DA_WINDOW_HOURS, "pricecap": WHOLESALE_PRICE_CAP,
        "num_samples": 1000, "DSO_Q_max": capacity_kw,
        "transformer_degradation": False,     # True -> transformer aging adder instead of congestion ramp
        "transformer_pricing": "average",     # 'average' (DSO+T) or 'marginal'
        "congestion_price": 0.01,             # $/kWh per kW above capacity
        "distribution_charge_rate": 0.04, "dso_retail_scaling": 1.25,
        # one real customer per simulated house, so the population scale is 1
        "number_of_customers": houses, "number_of_gld_homes": houses,
        "RCI_customer_count_mix": {"residential": 1.0, "commercial": 0.0, "industrial": 0.0},
        "quadratic": True, **wholesale_curves(capacity_kw),
    }
    retail = {
        "unit": "kW", "pricecap": RETAIL_PRICE_CAP, "num_samples": 1000, "windowLength": DA_WINDOW_HOURS,
        "period_da": 3600, "period_rt": 300, "Q_max": capacity_kw, "maxPuLoading": 1.5,
        **BASE_TOC, "P_Rated": capacity_kw * 1000.0,
    }
    config = {
        "case_name": name,
        "seed": seed,
        "StartTime": START.strftime(TIME_FORMAT),
        "EndTime": (START + dt.timedelta(hours=hours)).strftime(TIME_FORMAT),
        "rt_period_s": 300,
        "markets": {"DSO_1": dso, "Retail_1": retail},
        "site_agent": {h["meter"]: {"participating": True} for h in case},
        # the DA window needs forecasts 48 h past the last hour
        "weather": weather_series(hours + DA_WINDOW_HOURS + 1, rng),
        "houses": {h["name"]: h for h in case},
        "rated_kw": {h["name"]: {k: round(v, 2) for k, v in r.items()} for h, r in zip(case, rated)},
    }

    folder = Path(name)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "case_config.json"
    path.write_text(json.dumps(config, indent=2))
    print(f"Wrote {path}: {houses} houses, {hours} h from {config['StartTime']}, "
          f"substation capacity {capacity_kw} kW ({capacity_fraction:.0%} of {total_rated:.1f} kW rated)")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--name", default="example_case", help="case folder to create")
    parser.add_argument("--houses", type=int, default=5)
    parser.add_argument("--hours", type=int, default=48, help="simulated hours (whole hours)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--capacity-fraction", type=float, default=0.45,
                        help="substation capacity as a fraction of the summed rated demand")
    args = parser.parse_args()
    prepare_case(args.name, args.houses, args.hours, args.seed, args.capacity_fraction)


if __name__ == "__main__":
    main()
