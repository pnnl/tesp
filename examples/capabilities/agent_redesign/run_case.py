# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: run_case.py
"""Runs a case written by prepare_case.py.

One DSO is built from the three redesigned entities:

- DistributionSystemOperator (DO, agent_redesign/dso.py): meters the houses
  and the substation, owns capacity and the network price adder.
- DistributionMarketOperator (MO, agent_redesign/dmo.py): runs the retail
  day-ahead (DA) and real-time (RT) markets.
- LoadServingEntity (LSE, agent_redesign/lse.py): prices energy from its
  wholesale price forecast, bids the non-participating ("other") load, offers
  the supply curve, forms wholesale bids, and bills customers.

Each house has an HVAC agent and an EV agent, both participating, both
simulated with their physics stubs. The loop replaces substation.py:

    every hour (DA, 48-hour window):
        agents formulate DA bids -> MO; LSE bids the other load -> MO
        LSE trial-clears each hour and offers supply curves -> MO clears
        the cleared DA prices become the agents' price forecast
        at 10:00 the LSE forms the next-day wholesale bid
    every 5 minutes (RT):
        agents observe their stub device and bid -> MO; LSE bids the other load
        LSE trial-clears and offers a supply curve -> MO clears
        agents turn the cleared price into setpoints on their stub device
        DO meters the previous interval; LSE bills it and forms the RT wholesale bid

There is no wholesale market federate, so the LSE prices energy from its
own wholesale forecast throughout (DSO+T without AMES).

Usage:
    python run_case.py example_case
Writes CSV results to <case>/results/.
"""
import argparse
import datetime as dt
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from tesp_support.agent_redesign import bid_formulation as bidding
from tesp_support.agent_redesign import preference_curve as pc
from tesp_support.agent_redesign.dmo import DistributionMarketOperator
from tesp_support.agent_redesign.dso import DistributionSystemOperator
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
from tesp_support.agent_redesign.lse import LoadServingEntity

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
    """A house: HVAC agent + EV agent on physics stubs, plus a non-bidding plug load."""

    def __init__(self, cfg: dict, weather: WeatherForecast, start: dt.datetime, hours: int,
                 rng: np.random.Generator):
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
            bidding.BidConfig.from_config(hvac_cfg)))

        # EV agent on a physics stub vehicle
        ev_cfg = cfg["ev"]
        ev_def = EVDefinition.config(ev_cfg)
        self.ev_stub = MeteredEVStub(ev_def, start, initial_soc=ev_cfg["initial_soc"])
        self.ev = EVAgentStub(f"{self.name}_ev", ev_def, self.ev_stub, bidder=bidding.PreferenceBidder(
            pc.PreferenceParameters.from_config(ev_cfg, default_k=ev_def.slider),
            bidding.BidConfig.from_config(ev_cfg)))

        self._hvac_mark = 0.0
        self._ev_mark = 0.0
        self.other_kw_now = 0.0

    def other_actual_kw(self, t: dt.datetime, start: dt.datetime) -> float:
        """Actual plug load for the RT interval starting at t (forecast with noise)."""
        hour = int((t - start) // HOUR)
        return max(0.0, self.other_forecast_kw[hour] * (1.0 + self.rng.normal(0.0, self.other_noise)))

    def meter_interval(self, hours: float) -> tuple[float, float]:
        """Average HVAC and EV power since the last call [kW]."""
        hvac_kw = (self.hvac_stub.energy_kwh - self._hvac_mark) / hours
        ev_kw = (self.ev_stub.energy_kwh - self._ev_mark) / hours
        self._hvac_mark, self._ev_mark = self.hvac_stub.energy_kwh, self.ev_stub.energy_kwh
        return hvac_kw, ev_kw


# ---------------------------------------------------------------- simulation
def run_case(case_dir: Path) -> Path:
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
    houses = [House(h, weather, start, hours, rng) for h in cfg["houses"].values()]

    # ---- the three DSO entities
    do = DistributionSystemOperator.from_dsot_config("Substation_1", dso_cfg, retail_cfg, cfg["site_agent"])
    mo = DistributionMarketOperator.from_dsot_config("Retail_1", retail_cfg, default_weight=do.population.scale)
    lse = LoadServingEntity.from_dsot_config("LSE_1", dso_cfg, retail_cfg)
    for h in houses:
        mo.register(h.hvac.name, meter_id=h.meter)
        mo.register(h.ev.name, meter_id=h.meter)
    window = mo.window_length

    # Before the first DA clearing, agents use the LSE's wholesale forecast at
    # half of capacity, converted to retail, as their price forecast.
    initial_forecast = [float(lse.tariff.retail(lse.forecaster.price(0.5 * do.capacity_kw, t.weekday(), t.hour)))
                        for t in (start + i * HOUR for i in range(window))]

    rt_rows, device_rows, da_rows, da_wholesale = [], [], [], []
    prev = None          # (rt_row index, device row indices, interval price) of the previous interval
    da_prices: list[float] = []
    t = start
    wall = time.perf_counter()

    while t <= end:
        # ---- close the previous RT interval: meter, bill, record actuals
        if prev is not None:
            row_i, dev_i, price = prev
            totals = {"hvac": 0.0, "ev": 0.0, "other": 0.0}
            energy = {}
            for h, di in zip(houses, dev_i):
                h.hvac_stub.advance_to(t)
                h.ev_stub.advance_to(t)
                hvac_kw, ev_kw = h.meter_interval(rt_h)
                kw = hvac_kw + ev_kw + h.other_kw_now
                do.read_meter(h.meter, kw, rt_h)
                device_rows[di].update(hvac_actual_kw=hvac_kw, ev_actual_kw=ev_kw, other_actual_kw=h.other_kw_now)
                totals["hvac"] += hvac_kw
                totals["ev"] += ev_kw
                totals["other"] += h.other_kw_now
            do.set_substation_load(sum(totals.values()))
            do.sample_substation_load()
            energy = do.reset_energy()
            lse.settle(energy, price)
            rt_rows[row_i].update(measured_kw=sum(totals.values()), hvac_actual_kw=totals["hvac"],
                                  ev_actual_kw=totals["ev"], other_actual_kw=totals["other"])
        if t >= end:
            break

        # ---- DA market at the top of every hour
        if (t - start) % HOUR == dt.timedelta(0):
            forecast = mo.price_forecast.forecast or initial_forecast
            mo.open_da(t)
            for h in houses:
                mo.submit_bids_da(h.hvac.name, h.hvac.formulate_bid_da(t, weather, h.house_forecast, forecast))
                mo.submit_bids_da(h.ev.name, h.ev.formulate_bid_da(t, forecast))
            k = int((t - start) / HOUR)
            other = lse.inflexible.estimate_da(
                loads={h.name: h.other_forecast_kw[k:k + window] for h in houses},
                meter_of={h.name: h.meter for h in houses})
            mo.submit_inflexible_da("other_load", other, weight=do.population.scale)
            demands = mo.demand_curves_da()
            lse.trial_clear_da(demands, t, do.capacity_kw)
            results = mo.clear_da(lse.supply_curves_da(do, t))
            da_prices = [r.price for r in results]
            for h in houses:
                h.hvac.clear_da(da_prices)
                h.ev.clear_da(da_prices)
            for i, r in enumerate(results):
                da_rows.append(dict(window_start=t, interval_start=r.start, index=i, price=r.price,
                                    quantity_kw=r.quantity, clear_type=r.clear_type.name))
            if t.hour == 10:
                payload = lse.wholesale_bid_da(demands, [r.quantity for r in results], t, do.supply_limit_kw)
                da_wholesale.append({"window_start": t.strftime(TIME_FORMAT), **payload})

        # ---- RT market
        mo.open_rt(t)
        for h in houses:
            mo.submit_bid_rt(h.hvac.name, h.hvac.formulate_bid_rt(t, weather, h.house_forecast))
            mo.submit_bid_rt(h.ev.name, h.ev.formulate_bid_rt(t))
            h.other_kw_now = h.other_actual_kw(t, start)
        other_rt = lse.inflexible.next_rt()
        mo.submit_inflexible_rt("other_load", other_rt, weight=do.population.scale)
        demand = mo.demand_curve_rt()
        trial = lse.trial_clear_rt(demand, t, do.capacity_kw)
        supply = lse.supply_curve_rt(do, t)
        result = mo.clear_rt(supply)
        ws_bid = lse.wholesale_bid_rt(demand, result.quantity,
                                      measured_kw=do.substation_load_mean_kw * do.population.scale,
                                      limit_kw=do.supply_limit_kw)

        dev_i = []
        for h in houses:
            hvac_cmd = h.hvac.clear_rt(result.price)
            ev_cmd = h.ev.clear_rt(result.price)
            hobs, eobs = h.hvac.observation, h.ev.observation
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
                ev_plugged=eobs.plugged_in, ev_soc=eobs.soc,
                ev_cleared_kw=mo.cleared_quantity_rt(h.ev.name), ev_rate_kw=ev_cmd.charge_rate_kw,
                outdoor_temp_f=weather.at(t).outdoor_air_temp))
        rt_rows.append(dict(
            time=t, price=result.price, da_price=da_prices[0] if da_prices else np.nan,
            cleared_kw=result.quantity, clear_type=result.clear_type.name,
            congestion_surcharge=result.congestion_surcharge,
            wholesale_price=trial.price, supply_base_price=supply.base_price,
            other_bid_kw=other_rt, capacity_kw=do.capacity_kw,
            ws_unresp_mw=ws_bid.unresp_mw, ws_resp_max_mw=ws_bid.resp_max_mw))
        prev = (len(rt_rows) - 1, dev_i, result.price)

        if (t - start) % dt.timedelta(hours=6) == dt.timedelta(0):
            print(f"  {t:%a %H:%M}  price {result.price:.4f} $/kWh  cleared {result.quantity:6.1f} kW  "
                  f"{result.clear_type.name}")
        t += rt

    out = case_dir / "results"
    out.mkdir(exist_ok=True)
    pd.DataFrame(rt_rows).to_csv(out / "rt_market.csv", index=False)
    pd.DataFrame(device_rows).to_csv(out / "rt_devices.csv", index=False)
    pd.DataFrame(da_rows).to_csv(out / "da_market.csv", index=False)
    bills = pd.DataFrame([{"meter": m, "bill_usd": b} for m, b in lse.bills.items()])
    bills.to_csv(out / "bills.csv", index=False)
    (out / "da_wholesale_bids.json").write_text(json.dumps(da_wholesale, indent=2))
    (out / "summary.json").write_text(json.dumps({
        "case_name": cfg["case_name"], "start": cfg["StartTime"], "end": cfg["EndTime"],
        "houses": len(houses), "capacity_kw": do.capacity_kw, "supply_limit_kw": do.supply_limit_kw,
        "transformer_degradation": do.transformer_degradation,
        "transformer_pricing": do.transformer_pricing, "congestion_price": do.congestion_price,
        "tariff": {"energy_scale": lse.tariff.energy_scale, "distribution_charge": lse.tariff.distribution_charge},
        "retail_price_cap": mo.price_cap, "rated_kw": cfg["rated_kw"],
        "runtime_s": round(time.perf_counter() - wall, 1),
    }, indent=2))
    print(f"Wrote results to {out} in {time.perf_counter() - wall:.1f} s")
    return out


def main():
    parser = argparse.ArgumentParser(description="Run a case prepared by prepare_case.py")
    parser.add_argument("case", nargs="?", default="example_case", help="case folder")
    run_case(Path(parser.parse_args().case))


if __name__ == "__main__":
    main()
