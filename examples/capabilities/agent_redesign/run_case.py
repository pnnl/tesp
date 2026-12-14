# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: run_case.py
"""Runs a case written by prepare_case.py.

One DSO (agent_redesign/dso.py) coordinates the three redesigned entities:

- DistributionOwner (DO, agent_redesign/do.py): meters the houses
  and the substation, owns capacity and the network price adder.
- MarketOperator (MO, agent_redesign/mo.py): runs the retail
  day-ahead (DA) and real-time (RT) markets.
- LoadServingEntity (LSE, agent_redesign/lse.py): prices energy from its
  wholesale price forecast, bids the non-participating ("other") load, offers
  the supply curve, forms wholesale bids, and bills customers.

Each house has an HVAC agent, and an EV agent if the house has an EV, both 
participating, both simulated with their physics stubs, and hosted by the DSO. 
The loop replaces substation.py:

    every 5 minutes, first: the DSO meters the previous interval; LSE bills it
    every hour (DA, 48-hour window): dso.run_da()
        agents formulate DA bids -> MO; LSE bids the other load -> MO
        LSE trial-clears each hour and offers supply curves -> MO clears
        the cleared DA prices become the agents' price forecast
        at 10:00 the LSE forms the next-day wholesale bid
    every 5 minutes (RT): dso.run_rt()
        agents observe their stub device and bid -> MO; LSE bids the other load
        LSE trial-clears and offers a supply curve -> MO clears
        LSE forms the RT wholesale bid
        agents turn the cleared price into setpoints on their stub device

There is no wholesale market federate, so the LSE prices energy from its
own wholesale forecast throughout (DSO+T without AMES).

With --planner, every agent plans its DA bids over its flexibility envelope
(agent_redesign/planner.py) instead of bidding its per-interval flexibility,
and the results go to <case>/results_planner/ for comparison.

Usage:
    python run_case.py example_case [--planner]
Writes CSV results to <case>/results/ (or results_planner/).
"""
import argparse
import datetime as dt
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from tesp_support.agent_redesign import bid_formulation as bidding
from tesp_support.agent_redesign import preference_curve as pc
from tesp_support.agent_redesign.abstractions import ForecastBundle
from tesp_support.agent_redesign.dso import DSO
from tesp_support.agent_redesign.planner import Planner
from tesp_support.agent_redesign.ev_agent_stub import EVAgentStub, EVDefinition, PhysicsStubEVObserver
from tesp_support.agent_redesign.hvac_agent_stub import (
    KW_TO_BTU_PER_HR,
    HouseForecast,
    HVACAgentStub,
    HVACDefinition,
    PhysicsStubHVACObserver,
    ThermostatSchedule,
    WeatherForecast,
)

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
HOUR = dt.timedelta(hours=1)
OCCUPANT_GAIN_BTUH = 400.0      # internal gain beyond the plug loads


# ---------------------------------------------------------------- metered stubs
class MeteredHVACStub(PhysicsStubHVACObserver):
    """Physics stub house that also accumulates the HVAC energy it uses [kWh]
    (what a GridLAB-D meter would report)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.energy_kwh = 0.0

    def _step(self, step: dt.timedelta) -> None:
        super()._step(step)
        self.energy_kwh += self._hvac_kw * step.total_seconds() / 3600.0


class MeteredEVStub(PhysicsStubEVObserver):
    """Physics stub vehicle that also accumulates its grid energy [kWh]."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.energy_kwh = 0.0

    def _step(self, step: dt.timedelta) -> None:
        super()._step(step)
        self.energy_kwh += self._power_kw * step.total_seconds() / 3600.0


# ---------------------------------------------------------------- one house
class House:
    """A house: HVAC agent + optional EV agent on physics stubs, plus a non-bidding plug load."""

    def __init__(self, cfg: dict, weather: WeatherForecast, start: dt.datetime, hours: int,
                 rng: np.random.Generator, planner: Planner | None = None):
        self.name = cfg["name"]
        self.meter = cfg["meter"]
        n = len(weather.outdoor_air_temp)
        shape = cfg["other_load_shape"]
        self.other_forecast_kw = [cfg["other_load_peak_kw"] * shape[(start.hour + i) % 24] for i in range(n)]
        self.other_noise = cfg["other_load_noise"]
        self.rng = rng

        # HVAC agent on a physics stub house
        hvac_cfg = cfg["hvac"]
        self.house_forecast = HouseForecast.from_schedule(
            ThermostatSchedule.config(hvac_cfg),
            [OCCUPANT_GAIN_BTUH + kw * KW_TO_BTU_PER_HR for kw in self.other_forecast_kw], start, HOUR)
        hvac_def = HVACDefinition.config(cfg["house"], hvac_cfg)
        self.hvac_stub = MeteredHVACStub(hvac_def, weather, self.house_forecast, start,
                                         initial_air_temp=cfg["initial_air_temp"],
                                         substep=dt.timedelta(seconds=10))
        self.hvac = HVACAgentStub(f"{self.name}_hvac", hvac_def, self.hvac_stub, bidder=bidding.PreferenceBidder(
            pc.PreferenceParameters.from_config(hvac_cfg, default_k=hvac_def.slider),
            bidding.BidConfig.from_config(hvac_cfg)),
            forecasts=ForecastBundle(weather=weather, house=self.house_forecast), planner=planner)

                # EV agent on a physics stub vehicle. Optional: prepare_case assigns
        # EVs by deployment probability, so many houses have "ev": null.
        ev_cfg = cfg.get("ev")
        self.ev_stub = None
        self.ev = None
        if ev_cfg is not None:
            ev_def = EVDefinition.config(ev_cfg)
            self.ev_stub = MeteredEVStub(ev_def, start, initial_soc=ev_cfg["initial_soc"])
            self.ev = EVAgentStub(f"{self.name}_ev", ev_def, self.ev_stub, bidder=bidding.PreferenceBidder(
                pc.PreferenceParameters.from_config(ev_cfg, default_k=ev_def.slider),
                bidding.BidConfig.from_config(ev_cfg)), planner=planner)

        self._hvac_mark = 0.0
        self._ev_mark = 0.0
        self.other_kw_now = 0.0

    @property
    def agents(self) -> list:
        """The bidding agents this house hosts."""
        return [a for a in (self.hvac, self.ev) if a is not None]

    def advance_to(self, t: dt.datetime) -> None:
        """Advance every physics stub in the house to time t."""
        self.hvac_stub.advance_to(t)
        if self.ev_stub is not None:
            self.ev_stub.advance_to(t)

    def other_actual_kw(self, t: dt.datetime, start: dt.datetime) -> float:
        """Actual plug load for the RT interval starting at t (forecast with noise)."""
        hour = int((t - start) // HOUR)
        return max(0.0, self.other_forecast_kw[hour] * (1.0 + self.rng.normal(0.0, self.other_noise)))

    def meter_interval(self, hours: float) -> tuple[float, float]:
        """Average HVAC and EV power since the last call [kW]. EV is 0 without an EV."""
        hvac_kw = (self.hvac_stub.energy_kwh - self._hvac_mark) / hours
        self._hvac_mark = self.hvac_stub.energy_kwh
        ev_kw = 0.0
        if self.ev_stub is not None:
            ev_kw = (self.ev_stub.energy_kwh - self._ev_mark) / hours
            self._ev_mark = self.ev_stub.energy_kwh
        return hvac_kw, ev_kw

    def ev_columns(self, t: dt.datetime, rt_out, mo) -> dict:
        """EV fields for the device row; NaN placeholders keep the CSV columns
        the same for houses without an EV."""
        if self.ev is None:
            return dict(has_ev=False, ev_plugged=np.nan, ev_soc=np.nan,
                        ev_cleared_kw=np.nan, ev_rate_kw=np.nan, ev_plan_kw=np.nan,
                        ev_q_min_kw=np.nan, ev_baseline_kw=np.nan, ev_q_max_kw=np.nan)
        obs = self.ev.observation
        cmd = rt_out.commands[self.ev.name]
        iv = self.ev.rt_flexibility.intervals[0]
        return dict(has_ev=True, ev_plugged=obs.plugged_in, ev_soc=obs.soc,
                    ev_cleared_kw=mo.cleared_quantity_rt(self.ev.name),
                    ev_rate_kw=cmd.charge_rate_kw, ev_plan_kw=planned(self.ev, t),
                    ev_q_min_kw=iv.q_min_kw, ev_baseline_kw=iv.q_baseline_kw, ev_q_max_kw=iv.q_max_kw)


# ---------------------------------------------------------------- simulation
def planned(agent, t: dt.datetime) -> float:
    """The agent's DA plan for time t [kW], or nan without a planner."""
    q = agent.da_plan.quantity_at(t) if agent.da_plan is not None else None
    return np.nan if q is None else q


def run_case(case_dir: Path, planner: Planner | None = None) -> Path:
    cfg = json.loads((case_dir / "case_config.json").read_text())
    start = dt.datetime.strptime(cfg["StartTime"], TIME_FORMAT)
    end = dt.datetime.strptime(cfg["EndTime"], TIME_FORMAT)
    rt = dt.timedelta(seconds=cfg["rt_period_s"])
    rt_h = rt.total_seconds() / 3600.0
    dso_cfg, retail_cfg = cfg["markets"]["DSO_1"], cfg["markets"]["Retail_1"]
    rng = np.random.default_rng(cfg["seed"])

    w = cfg["weather"]
    weather = WeatherForecast(dt.datetime.strptime(w["start"], TIME_FORMAT), dt.timedelta(hours=w["step_hours"]),
                              w["outdoor_air_temp"], w["humidity"], w["solar_flux"])
    hours = int((end - start) / HOUR)
    houses = [House(h, weather, start, hours, rng, planner) for h in cfg["houses"].values()]

    # ---- the DSO: DO, MO and LSE, hosting every agent
    dso = DSO.from_dsot_config("DSO_1", dso_cfg, retail_cfg, cfg["site_agent"], rt_interval=rt)
    for h in houses:
        for agent in h.agents:
            dso.add_participant(agent, meter_id=h.meter)
    do, mo, lse = dso.do, dso.mo, dso.lse
    window = dso.window_length

    rt_rows, device_rows, da_rows, da_wholesale = [], [], [], []
    prev = None          # (rt_row index, device row indices) of the previous interval
    da_prices: list[float] = []
    da_plans = {}        # (agent name, window start) -> DevicePlan, with --planner
    t = start
    wall = time.perf_counter()

    while t <= end:
        # ---- close the previous RT interval: meter, bill, record actuals
        if prev is not None:
            row_i, dev_i = prev
            totals = {"hvac": 0.0, "ev": 0.0, "other": 0.0}
            meter_kw = defaultdict(float)
            for h, di in zip(houses, dev_i):
                h.advance_to(t)
                hvac_kw, ev_kw = h.meter_interval(rt_h)
                meter_kw[h.meter] += hvac_kw + ev_kw + h.other_kw_now
                # other_kw_now still holds the plug load drawn when this interval opened
                device_rows[di].update(hvac_actual_kw=hvac_kw, ev_actual_kw=ev_kw, other_actual_kw=h.other_kw_now)
                totals["hvac"] += hvac_kw
                totals["ev"] += ev_kw
                totals["other"] += h.other_kw_now
            dso.settle_rt(meter_kw, rt_h, substation_kw=sum(totals.values()))
            rt_rows[row_i].update(measured_kw=sum(totals.values()), hvac_actual_kw=totals["hvac"],
                                  ev_actual_kw=totals["ev"], other_actual_kw=totals["other"])
        if t >= end:
            break

        # ---- DA market at the top of every hour
        if (t - start) % HOUR == dt.timedelta(0):
            k = int((t - start) / HOUR)
            da = dso.run_da(t, loads={h.name: h.other_forecast_kw[k:k + window] for h in houses},
                            meter_of={h.name: h.meter for h in houses})
            if planner is not None:
                for h in houses:
                    for agent in h.agents:
                        if agent.da_plan is not None:
                            da_plans[(agent.name, t)] = agent.da_plan
            da_prices = da.prices
            for i, r in enumerate(da.results):
                da_rows.append(dict(window_start=t, interval_start=r.start, index=i, price=r.price,
                                    quantity_kw=r.quantity, clear_type=r.clear_type.name))
            if da.wholesale_bid is not None:
                da_wholesale.append({"window_start": t.strftime(TIME_FORMAT), **da.wholesale_bid})

        # ---- RT market
        # Draw the plug load for the interval [t, t + rt); it is metered when that interval closes
        for h in houses:
            h.other_kw_now = h.other_actual_kw(t, start)
        rt_out = dso.run_rt(t)
        result, ws_bid = rt_out.result, rt_out.wholesale_bid

        dev_i = []
        for h in houses:
            hvac_cmd = rt_out.commands[h.hvac.name]
            hobs = h.hvac.observation
            iv = h.hvac.rt_flexibility.intervals[0]
            customer = h.house_forecast.at(t)
            dev_i.append(len(device_rows))
            device_rows.append(dict(
                time=t, house=h.name,
                indoor_temp_f=hobs.indoor_air_temp, hvac_mode=iv.mode.value,
                customer_cooling_setpoint_f=customer.cooling_setpoint,
                cooling_setpoint_f=hvac_cmd.cooling_setpoint,
                comfort_low_f=iv.comfort_band.lower, comfort_high_f=iv.comfort_band.upper,
                hvac_q_min_kw=iv.q_min_kw, hvac_q_max_kw=iv.q_max_kw, hvac_baseline_kw=iv.q_baseline_kw,
                hvac_cleared_kw=mo.cleared_quantity_rt(h.hvac.name),
                hvac_plan_kw=planned(h.hvac, t),
                **h.ev_columns(t, rt_out, mo),
                outdoor_temp_f=weather.at(t).outdoor_air_temp))
        rt_rows.append(dict(
            time=t, price=result.price, da_price=da_prices[0] if da_prices else np.nan,
            cleared_kw=result.quantity, clear_type=result.clear_type.name,
            congestion_surcharge=result.congestion_surcharge,
            wholesale_price=rt_out.trial.price, supply_base_price=rt_out.supply.base_price,
            other_bid_kw=rt_out.inflexible_kw, capacity_kw=do.capacity_kw,
            ws_unresp_mw=ws_bid.unresp_mw, ws_resp_max_mw=ws_bid.resp_max_mw))
        prev = (len(rt_rows) - 1, dev_i)

        if (t - start) % dt.timedelta(hours=6) == dt.timedelta(0):
            print(f"  {t:%a %H:%M}  price {result.price:.4f} $/kWh  cleared {result.quantity:6.1f} kW  "
                  f"{result.clear_type.name}")
        t += rt

    out = case_dir / ("results_planner" if planner is not None else "results")
    out.mkdir(exist_ok=True)
    pd.DataFrame(rt_rows).to_csv(out / "rt_market.csv", index=False)
    pd.DataFrame(device_rows).to_csv(out / "rt_devices.csv", index=False)
    pd.DataFrame(da_rows).to_csv(out / "da_market.csv", index=False)
    bills = pd.DataFrame([{"meter": m, "bill_usd": b} for m, b in lse.bills.items()])
    bills.to_csv(out / "bills.csv", index=False)
    (out / "da_wholesale_bids.json").write_text(json.dumps(da_wholesale, indent=2))
    (out / "summary.json").write_text(json.dumps({
        "case_name": cfg["case_name"], "start": cfg["StartTime"], "end": cfg["EndTime"],
        "houses": len(houses), "evs": sum(h.ev is not None for h in houses), "capacity_kw": do.capacity_kw, "supply_limit_kw": do.supply_limit_kw,
        "transformer_degradation": do.transformer_degradation,
        "transformer_pricing": do.transformer_pricing, "congestion_price": do.congestion_price,
        "tariff": {"energy_scale": lse.tariff.energy_scale, "distribution_charge": lse.tariff.distribution_charge},
        "retail_price_cap": mo.price_cap, "rated_kw": cfg["rated_kw"],
        "runtime_s": round(time.perf_counter() - wall, 1),
    }, indent=2))
    print(f"Wrote results to {out} in {time.perf_counter() - wall:.1f} s")

    if planner is not None:
        import pickle
        with (out / "da_plans.pkl").open("wb") as f:
            pickle.dump(da_plans, f)
            
    return out


def main():
    parser = argparse.ArgumentParser(description="Run a case prepared by prepare_case.py")
    parser.add_argument("case", nargs="?", default="example_case", help="case folder")
    parser.add_argument("--planner", action="store_true",
                        help="plan DA bids over each agent's flexibility envelope")
    args = parser.parse_args()
    run_case(Path(args.case), Planner() if args.planner else None)


if __name__ == "__main__":
    main()
