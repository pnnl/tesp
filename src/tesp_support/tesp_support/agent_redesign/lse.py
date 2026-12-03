# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: lse.py
"""Load-Serving Entity (LSE) for the redesigned DSO.

The LSE is the energy retailer. The primary role of the LSE is to procure energy
 to meet the demand of its enrolled customers. In the DSO+T study, all energy 
 that was retailed was purchased from the wholesale market but you can imagine 
 cases in which that energy could be purchased from distributed energy resources
 DERs). The LSE also determines the tariff structure it uses with its customers 
 which may or may not involve a market mechanism and a market operator (MO). 
 When procuring energy from the wholesale market, it is responsible for 
 interacting with said market in an appropriate manner which may involve 
 estimating loads and forming bids. It procures energy for its customers and 
 sets the retail price:

- the tariff that converts wholesale prices to retail prices,
- a wholesale price forecast and a *trial* clearing of the retail demand
  against it, used until (and between) wholesale market results,
- the estimate of inflexible load (non-participating devices, other loads,
  minus uncontrolled generation, plus industrial load), bid into the retail
  market as vertical demand,
- the supply curve offered to the retail market: retail price of energy plus
  the DO's network price adder,
- the wholesale bids built from the retail demand, including the real-time
  correction against measured load,
- receipt of wholesale results (LMPs and cleared quantities), and
- billing customers from DO meter data.

Data flow for one market interval::

    MO.demand_curve_rt() --> LSE.trial_clear_rt() --> LSE.supply_curve_rt(DO) --> MO.clear_rt()
    MO.demand_curve_rt() --> LSE.wholesale_bid_rt(...) --> wholesale market
    wholesale results    --> LSE.set_lmp_rt / set_cleared_q_rt (used by the next trial clearing)

Where the DSO+T functionality came from:

===============================================  ============================================
DSO+T                                            Here
===============================================  ============================================
``DSOMarket.retail_rate`` / ``retail_rate_inverse``  ``Tariff.retail`` / ``Tariff.wholesale``
``DSOMarket.curve_a/b/c``, quadratic fallback,   ``WholesalePriceForecaster``
``update_wholesale_node_curve``
``DSOMarket.trial_wholesale_clearing``,          ``trial_clear_rt`` / ``trial_clear_da``
``set_Pwclear_RT/DA``
``DSOMarket.substation_supply_curve_RT/DA``      ``supply_curve`` / ``supply_curve_rt`` / ``supply_curves_da``
``rate == 'TOU'`` (schedule server price)        ``rate='TOU'`` with a ``tou_price`` callable
uncontrollable load (``substation.py`` DA bid,   ``InflexibleLoadEstimator``
``load_base`` / ``load_diff`` RT interpolation)
industrial load forecast (``set_ind_load_da``)   ``set_industrial_load_forecast``
reference load mode (``set_ref_load_da``,        ``set_reference_load_forecast``,
roll + 5% error)                                 ``InflexibleLoadEstimator.estimate_from_reference``
``RetailMarket.curve_aggregator_AMES_RT/DA``,    ``quadratic_wholesale_bid``,
``convert_2_AMES_quadratic_BID``                 ``wholesale_bid_rt`` / ``wholesale_bid_da``
RT bid correction                                 ``wholesale_bid_rt(measured_kw=...)``
(``retail_cleared_quantity_diff_observed``)
next-day hours of the DA bid (``offset = 14``)   ``wholesale_bid_da`` (computed from the window start)
``Forecasting.correcting_Q_forecast_10_AM``      ``da_quantity_correction`` hook
``DSOMarket.set_lmp_*``, ``set_cleared_q_*``     ``set_lmp_*``, ``set_cleared_q_*``
===============================================  ============================================

Differences from DSO+T, on purpose:

- The wholesale curve ``P = a*Q^2 + b*Q + c`` is evaluated directly instead of
  being sampled up to ``DSO_Q_max``, so the forecaster never needs to grow
  its quantity range.
- Industrial load is forecast per hour. DSO+T added the first hour's value
  (``forecast_load_ind[0]``) to every hour of the DA window.
- Wholesale bids convert retail prices with the tariff. DSO+T's wholesale bid
  divided retail prices by a hard-coded 1.25 and ignored the distribution charge.
- Retail supply prices are capped at the retail price cap. DSO+T capped the
  congestion ramp at the wholesale cap.

Units: power in kW and prices in $/kWh, except wholesale-market messages,
which are in MW and $/MWh as in DSO+T.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
from dataclasses import dataclass, asdict
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import numpy as np

from tesp_support.agent_redesign.mo import ClearingType, DemandCurve, SupplyCurve, clear_curves
from tesp_support.agent_redesign.do import DistributionSystemOperator

__all__ = [
    "Tariff", "WholesalePriceForecaster", "TrialClearing", "InflexibleLoadEstimator",
    "WholesaleBid", "quadratic_wholesale_bid", "LoadServingEntity",
]

logger = logging.getLogger(__name__)

_TOL = 1e-9


# ============================================================== tariff
@dataclass(frozen=True)
class Tariff:
    """Linear retail tariff: ``retail = wholesale * energy_scale + distribution_charge``.

    Attributes:
        energy_scale: Multiplier on the wholesale energy price (DSO+T ``dso_retail_scaling``).
        distribution_charge: Fixed adder [$/kWh] (DSO+T ``distribution_charge_rate``).
    """
    energy_scale: float = 1.25
    distribution_charge: float = 0.04

    def __post_init__(self):
        if self.energy_scale <= 0.0:
            raise ValueError(f"energy_scale must be > 0, got {self.energy_scale}")

    def retail(self, wholesale_price):
        """Wholesale -> retail price [$/kWh] (scalar or array)."""
        return np.asarray(wholesale_price) * self.energy_scale + self.distribution_charge

    def wholesale(self, retail_price):
        """Retail -> wholesale price [$/kWh] (scalar or array)."""
        return (np.asarray(retail_price) - self.distribution_charge) / self.energy_scale


# ============================================================== wholesale price forecast
@dataclass(frozen=True)
class TrialClearing:
    """Result of a trial clearing against the wholesale price forecast.

    Attributes:
        price: Wholesale price [$/kWh].
        quantity: Quantity [kW].
        clear_type: CONGESTED when the quantity exceeds substation capacity.
    """
    price: float
    quantity: float
    clear_type: ClearingType


class WholesalePriceForecaster:
    """Wholesale price at the DSO's node as ``P = a*Q^2 + b*Q + c`` [$/kWh, Q in kW].

    One set of coefficients per day of week (Monday = 0, matching
    ``datetime.weekday()``) and hour of day.

    Args:
        curve_a, curve_b, curve_c: 7x24 coefficient arrays.
        price_cap: Highest wholesale price [$/kWh].
    """

    def __init__(self, curve_a, curve_b, curve_c, price_cap: float):
        self.curve_a, self.curve_b, self.curve_c = (np.asarray(c, dtype=float) for c in (curve_a, curve_b, curve_c))
        for c in (self.curve_a, self.curve_b, self.curve_c):
            if c.shape != (7, 24):
                raise ValueError(f"coefficient arrays must be 7x24, got {c.shape}")
        self.price_cap = float(price_cap)

    @classmethod
    def from_dsot_config(cls, dso_config: Mapping[str, Any]) -> "WholesalePriceForecaster":
        """From a DSO+T ``DSO_<n>`` market configuration.

        Uses ``curve_a/b/c`` when ``quadratic`` is true and they are present.
        Otherwise falls back to the DSO+T fit of ERCOT 2016 price and load,
        which was made for a ~70 GW system and is rescaled to ``DSO_Q_max``.
        """
        if dso_config.get("quadratic") and all(k in dso_config for k in ("curve_a", "curve_b", "curve_c")):
            return cls(dso_config["curve_a"], dso_config["curve_b"], dso_config["curve_c"], dso_config["pricecap"])
        q_scale = 70.0e6 / float(dso_config["DSO_Q_max"])
        # rows 0-4 weekdays, rows 5-6 weekend
        a = np.vstack([np.full((5, 24), 1.68315e-17), np.full((2, 24), 1.67717e-17)]) * q_scale ** 2
        b = np.vstack([np.full((5, 24), -4.94365e-10), np.full((2, 24), -3.994630e-10)]) * q_scale
        c = np.full((7, 24), 0.024)
        logger.info("Using the hard-coded ERCOT 2016 wholesale price curve")
        return cls(a, b, c, dso_config["pricecap"])

    def price(self, quantity_kw, day_of_week: int, hour: int) -> np.ndarray:
        """Wholesale price at a quantity [$/kWh] (scalar or array)."""
        q = np.asarray(quantity_kw, dtype=float)
        return self.curve_a[day_of_week, hour] * q * q + self.curve_b[day_of_week, hour] * q + self.curve_c[day_of_week, hour]

    def trial_clear(self, demand_wholesale: DemandCurve, day_of_week: int, hour: int,
                    capacity_kw: float = math.inf) -> TrialClearing:
        """Clears a demand curve in wholesale prices against the forecast curve."""
        price, quantity, _ = clear_curves(demand_wholesale, lambda q: self.price(q, day_of_week, hour),
                                          price_cap=self.price_cap)
        clear_type = ClearingType.CONGESTED if quantity > capacity_kw + _TOL else ClearingType.UNCONGESTED
        return TrialClearing(price, quantity, clear_type)


# ============================================================== inflexible load
class InflexibleLoadEstimator:
    """Forecast of the load that doesn't bid (DSO+T "uncontrollable load").

    DA: one value per hour of the window, from the baselines of
    non-participating devices plus other loads (e.g. ZIP loads) minus
    uncontrolled generation (e.g. PV). The same totals are kept per billing
    meter when a meter id is given.

    RT: starts at the forecast for the first hour of the window and moves
    1/``rt_steps_per_hour`` of the way to the next hour's forecast on every
    RT interval (DSO+T's ``load_base += load_diff``, which smooths the step
    between hourly values).

    Quantities are at modeled (GridLAB-D) scale; the market operator applies
    the population weight.
    """

    def __init__(self, window_length: int = 48, rt_steps_per_hour: int = 12):
        self.window_length = window_length
        self.rt_steps_per_hour = rt_steps_per_hour
        self.hourly_kw: List[float] = [0.0] * window_length
        self.by_meter_kw: Dict[str, np.ndarray] = {}
        self.rt_kw = 0.0
        self._rt_step = 0.0
        self._reference: Optional[np.ndarray] = None

    def set_hourly(self, hourly_kw: Sequence[float]) -> List[float]:
        """Sets the DA forecast and restarts the RT interpolation from its first hour."""
        h = [float(x) for x in hourly_kw]
        if len(h) != self.window_length:
            raise ValueError(f"{len(h)} values for a {self.window_length}-hour window")
        self.hourly_kw = h
        self.rt_kw = h[0]
        self._rt_step = (h[1] - h[0]) / self.rt_steps_per_hour if len(h) > 1 else 0.0
        return h

    def estimate_da(self,
                    loads: Mapping[str, Sequence[float]] | Sequence[Sequence[float]] = (),
                    generation: Mapping[str, Sequence[float]] | Sequence[Sequence[float]] = (),
                    meter_of: Optional[Mapping[str, str]] = None) -> List[float]:
        """DA forecast = sum of load profiles - sum of generation profiles [kW].

        Args:
            loads: Hourly profiles of non-participating devices (their
                baseline flexibility) and other non-bidding loads, by name or
                as a list.
            generation: Hourly profiles of uncontrolled generation, by name or
                as a list.
            meter_of: Billing meter of each named profile, to keep per-meter
                totals in ``by_meter_kw``.
        """
        total = np.zeros(self.window_length)
        self.by_meter_kw = {}
        for profiles, sign in ((loads, 1.0), (generation, -1.0)):
            items = profiles.items() if isinstance(profiles, Mapping) else enumerate(profiles)
            for name, profile in items:
                p = sign * np.asarray(profile, dtype=float)[:self.window_length]
                if len(p) != self.window_length:
                    raise ValueError(f"profile '{name}' has {len(p)} values for a {self.window_length}-hour window")
                total += p
                if meter_of and name in meter_of:
                    meter = meter_of[name]
                    self.by_meter_kw[meter] = self.by_meter_kw.get(meter, np.zeros(self.window_length)) + p
        return self.set_hourly(total)

    def next_rt(self) -> float:
        """Inflexible load for the next RT interval [kW]; call once per RT bid."""
        self.rt_kw += self._rt_step
        return self.rt_kw

    # ---- reference-load mode (simulation scaffolding) ----------------------
    def set_reference(self, profile_kw: Sequence[float]) -> None:
        """Stores a reference (base case) load profile for reference-load mode."""
        self._reference = np.asarray(profile_kw, dtype=float)

    def estimate_from_reference(self, error_std: float = 0.05,
                                rng: Optional[np.random.Generator] = None) -> List[float]:
        """DSO+T reference-load mode: advance the reference profile one hour
        and apply one normally distributed relative error to every hour."""
        if self._reference is None:
            raise RuntimeError("no reference load profile")
        self._reference = np.roll(self._reference, -1)
        error = (rng or np.random.default_rng()).normal() if error_std else 0.0
        forecast = self._reference * (1.0 + error_std * error)
        return self.set_hourly(np.resize(forecast, self.window_length))


# ============================================================== wholesale bids
@dataclass(frozen=True)
class WholesaleBid:
    """Wholesale (AMES) demand bid: an unresponsive quantity plus a responsive
    block priced by ``c2*Q^2 + c1*Q + c0`` (MW and $/MWh)."""
    unresp_mw: float
    resp_max_mw: float = 0.0
    resp_c2: float = 0.0
    resp_c1: float = 0.0
    resp_c0: float = 0.0
    resp_deg: int = 2

    def to_dict(self) -> Dict[str, float]:
        return asdict(self)


def quadratic_wholesale_bid(quantities_kw: Sequence[float],
                            wholesale_prices: Sequence[float],
                            cleared_kw: float,
                            responsive: bool = True) -> WholesaleBid:
    """Fits a demand curve to the wholesale quadratic bid format.

    Port of DSO+T ``RetailMarket.convert_2_AMES_quadratic_BID``. A line is
    fitted to the middle 90% of the curve's quantity range; its intercept and
    slope give the linear and quadratic coefficients of the responsive block.
    If the bid shouldn't be responsive, the curve has no flexibility, or the
    fit isn't a valid downward-sloping demand, the whole cleared quantity is
    bid as unresponsive.

    Args:
        quantities_kw: Demand curve quantities, increasing [kW].
        wholesale_prices: Matching prices, decreasing [$/kWh].
        cleared_kw: Quantity expected to clear [kW]; the unresponsive bid
            when there is no valid responsive block.
        responsive: False always gives an unresponsive bid.
    """
    q = np.asarray(quantities_kw, dtype=float) / 1000.0
    p = np.asarray(wholesale_prices, dtype=float) * 1000.0
    cleared_mw = cleared_kw / 1000.0
    if not responsive or len(q) <= 5 or q.max() <= q.min():
        return WholesaleBid(cleared_mw)

    q_range = q[-1] - q[0]
    index = np.where((q >= q[0] + 0.05 * q_range) & (q <= q[-1] - 0.05 * q_range))[0]
    if len(index) < 2:
        return WholesaleBid(cleared_mw)
    unresp_mw = q[index[0]]
    x = q - unresp_mw
    slope, intercept = np.polyfit(x[index], p[index], deg=1)
    c1, c2 = intercept, -0.5 * slope
    if c1 - 2.0 * x[-1] * c2 >= 0.0 and c2 > 0.0 and c1 > 0.0:
        return WholesaleBid(float(unresp_mw), float(x[-1]), float(c2), float(c1), 0.0)
    logger.info("quadratic wholesale bid fit failed (c2=%g, c1=%g); bidding %.3f MW unresponsive",
                c2, c1, cleared_mw)
    return WholesaleBid(cleared_mw)


# ============================================================== LSE
class LoadServingEntity:
    """Load-Serving Entity (LSE): procures energy and prices it for customers.

    Args:
        name: Identifier.
        tariff: Wholesale -> retail price conversion.
        forecaster: Wholesale price forecast for trial clearing.
        retail_price_cap: Highest retail price in the supply curve [$/kWh].
        window_length: DA window (hours).
        num_samples: Points in each supply curve.
        rate: 'flat' (wholesale-based) or 'TOU'.
        tou_price: Time-of-use retail price at a time [$/kWh]; required when rate is 'TOU'.
        responsive_wholesale_bids: False bids all RT load as unresponsive
            (DSO+T base case, or no price-sensitive load).
        price_source: How the wholesale price is set once wholesale RT
            results arrive. 'curve' (DSO+T) prices the wholesale-cleared
            quantity on the forecast curve; 'lmp' uses the LMP itself.
        da_quantity_correction: Optional ``f(unresp_mw, offset, day_of_week)``
            applied to the next-day unresponsive DA quantities before they're
            sent (DSO+T ``Forecasting.correcting_Q_forecast_10_AM``).

    Attributes:
        inflexible: Inflexible load forecast.
        trial_rt, trial_da: Latest trial clearing results.
        rt_bid_correction_kw: Latest RT correction (cleared minus measured load).
        bills: Accumulated customer bills by meter [$].
    """

    def __init__(self,
                 name: str,
                 tariff: Tariff,
                 forecaster: WholesalePriceForecaster,
                 retail_price_cap: float,
                 *,
                 window_length: int = 48,
                 num_samples: int = 1000,
                 rate: str = "flat",
                 tou_price: Optional[Callable[[Optional[dt.datetime]], float]] = None,
                 responsive_wholesale_bids: bool = True,
                 price_source: str = "curve",
                 da_quantity_correction: Optional[Callable[[List[float], int, int], List[float]]] = None):
        if rate not in ("flat", "TOU"):
            raise ValueError(f"rate must be 'flat' or 'TOU', got {rate!r}")
        if rate == "TOU" and tou_price is None:
            raise ValueError("rate 'TOU' needs a tou_price function")
        if price_source not in ("curve", "lmp"):
            raise ValueError(f"price_source must be 'curve' or 'lmp', got {price_source!r}")
        self.name = name
        self.tariff = tariff
        self.forecaster = forecaster
        self.retail_price_cap = float(retail_price_cap)
        self.window_length = window_length
        self.num_samples = num_samples
        self.rate = rate
        self.tou_price = tou_price
        self.responsive_wholesale_bids = responsive_wholesale_bids
        self.price_source = price_source
        self.da_quantity_correction = da_quantity_correction

        self.inflexible = InflexibleLoadEstimator(window_length)
        self.industrial_forecast_kw: Optional[np.ndarray] = None

        # wholesale market results (HELICS callbacks), in MW and $/MWh
        self.lmp_rt: Optional[float] = None
        self.lmp_da: Optional[List[float]] = None
        self.cleared_q_rt_mw: Optional[float] = None
        self.cleared_q_da_mw: Optional[List[float]] = None

        self.trial_rt: Optional[TrialClearing] = None
        self.trial_da: List[TrialClearing] = []
        self.default_lmp = 0.0
        self.rt_bid_correction_kw = 0.0
        self.bills: Dict[str, float] = {}

    @classmethod
    def from_dsot_config(cls,
                         name: str,
                         dso_config: Mapping[str, Any],
                         retail_config: Mapping[str, Any],
                         with_market: bool = True,
                         price_sensitive_load: bool = True,
                         **kwargs) -> "LoadServingEntity":
        """From the DSO+T ``DSO_<n>`` and ``Retail_<n>`` market configurations."""
        tariff = Tariff(float(dso_config["dso_retail_scaling"]), float(dso_config["distribution_charge_rate"]))
        rate = "TOU" if dso_config.get("rate", "") == "TOU" else "flat"
        return cls(name, tariff, WholesalePriceForecaster.from_dsot_config(dso_config),
                   float(retail_config["pricecap"]),
                   window_length=int(retail_config.get("windowLength", 48)),
                   num_samples=int(retail_config.get("num_samples", 1000)),
                   rate=rate,
                   responsive_wholesale_bids=with_market and price_sensitive_load,
                   **kwargs)

    # ---- HELICS subscription callbacks -------------------------------------
    def set_lmp_rt(self, val: str) -> None:
        """RT LMP for this bus [$/MWh] (JSON number or one-element list)."""
        self.lmp_rt = _first(json.loads(val))

    def set_lmp_da(self, val: str) -> None:
        """Hourly DA LMPs for this bus [$/MWh] (JSON list)."""
        self.lmp_da = [float(x) for x in json.loads(val)]

    def set_cleared_q_rt(self, val: str) -> None:
        """RT quantity cleared for this DSO by the wholesale market [MW]."""
        self.cleared_q_rt_mw = _first(json.loads(val))

    def set_cleared_q_da(self, val: str) -> None:
        """Hourly DA quantities cleared for this DSO by the wholesale market [MW]."""
        self.cleared_q_da_mw = [float(x) for x in json.loads(val)]

    def set_industrial_load_forecast(self, val: str) -> None:
        """Industrial load forecast for the DA window (JSON list in MW)."""
        self.industrial_forecast_kw = np.asarray(json.loads(val), dtype=float) * 1000.0

    def set_reference_load_forecast(self, val: str) -> None:
        """Reference (base case) load forecast for reference-load mode (JSON list in MW)."""
        self.inflexible.set_reference(np.asarray(json.loads(val), dtype=float) * 1000.0)

    # ---- industrial load ---------------------------------------------------
    def industrial_da_kw(self) -> List[float]:
        """Industrial load for each hour of the DA window [kW] (0 if no forecast)."""
        if self.industrial_forecast_kw is None:
            return [0.0] * self.window_length
        return np.resize(self.industrial_forecast_kw, self.window_length).tolist()

    def industrial_rt_kw(self) -> float:
        """Industrial load for the current RT interval [kW] (first forecast hour)."""
        return self.industrial_da_kw()[0]

    # ---- procurement price (trial clearing) --------------------------------
    @property
    def has_wholesale_rt_result(self) -> bool:
        return self.cleared_q_rt_mw is not None and self.lmp_rt is not None

    def trial_clear_rt(self, demand: DemandCurve, time: dt.datetime, capacity_kw: float = math.inf) -> TrialClearing:
        """Wholesale price for the RT interval.

        Before wholesale RT results exist, the full-DSO retail demand
        (converted to wholesale prices) is cleared against the forecast curve
        and the price is kept as ``default_lmp``. Afterwards the
        wholesale-cleared quantity sets the price (see ``price_source``).
        """
        day, hour = time.weekday(), time.hour
        if self.has_wholesale_rt_result:
            q = self.cleared_q_rt_mw * 1000.0
            price = (float(self.forecaster.price(q, day, hour)) if self.price_source == "curve"
                     else self.lmp_rt / 1000.0)
            ctype = ClearingType.CONGESTED if q > capacity_kw + _TOL else ClearingType.UNCONGESTED
            self.trial_rt = TrialClearing(price, q, ctype)
        else:
            self.trial_rt = self.forecaster.trial_clear(
                demand.with_prices(self.tariff.wholesale(demand.prices)), day, hour, capacity_kw)
            self.default_lmp = self.trial_rt.price
        return self.trial_rt

    def trial_clear_da(self, demands: Sequence[DemandCurve], window_start: dt.datetime,
                       capacity_kw: float = math.inf) -> List[TrialClearing]:
        """Wholesale price for each hour of the DA window (DSO+T ``set_Pwclear_DA``)."""
        self.trial_da = []
        for idx, demand in enumerate(demands):
            t = window_start + dt.timedelta(hours=idx)
            self.trial_da.append(self.forecaster.trial_clear(
                demand.with_prices(self.tariff.wholesale(demand.prices)), t.weekday(), t.hour, capacity_kw))
        return self.trial_da

    def retail_price_estimate(self, start: dt.datetime, hours: int, quantity_kw: float) -> List[float]:
        """Retail energy price for each hour from ``start`` at a fixed load
        [$/kWh]: the tariff on the wholesale price forecast (or the TOU price).
        A price forecast for agents before any DA market has cleared."""
        times = [start + dt.timedelta(hours=i) for i in range(hours)]
        if self.rate == "TOU":
            return [float(self.tou_price(t)) for t in times]
        return [float(self.tariff.retail(self.forecaster.price(quantity_kw, t.weekday(), t.hour))) for t in times]

    # ---- LSE -> MO ---------------------------------------------------------
    def supply_curve(self, wholesale_price: float, do: DistributionSystemOperator,
                     time: Optional[dt.datetime] = None) -> SupplyCurve:
        """Supply offered to the retail market for one interval.

        Price = retail energy price (tariff on the wholesale price, or the TOU
        price) + the DO's network price adder, capped at the retail price cap,
        from 0 to the DO's supply limit.
        """
        base = self.tou_price(time) if self.rate == "TOU" else float(self.tariff.retail(wholesale_price))
        q = np.linspace(0.0, do.supply_limit_kw, self.num_samples)
        prices = np.minimum(base + do.network_price_adder(q), max(self.retail_price_cap, base))
        return SupplyCurve(q, prices, do.capacity_kw, base)

    def supply_curve_rt(self, do: DistributionSystemOperator, time: Optional[dt.datetime] = None) -> SupplyCurve:
        """Supply curve for the RT interval, from the latest RT trial clearing."""
        if self.trial_rt is None:
            raise RuntimeError(f"{self.name}: trial_clear_rt() must run before supply_curve_rt()")
        return self.supply_curve(self.trial_rt.price, do, time)

    def supply_curves_da(self, do: DistributionSystemOperator, window_start: dt.datetime) -> List[SupplyCurve]:
        """Supply curve for each DA hour, from the latest DA trial clearing."""
        if not self.trial_da:
            raise RuntimeError(f"{self.name}: trial_clear_da() must run before supply_curves_da()")
        return [self.supply_curve(tc.price, do, window_start + dt.timedelta(hours=i))
                for i, tc in enumerate(self.trial_da)]

    # ---- LSE -> wholesale market -------------------------------------------
    def wholesale_bid_rt(self,
                         demand: DemandCurve,
                         retail_cleared_kw: float,
                         measured_kw: Optional[float] = None,
                         industrial_kw: float = 0.0,
                         limit_kw: float = math.inf) -> WholesaleBid:
        """RT wholesale bid from the full-DSO retail demand.

        When the measured load is known, the bid is shifted by the error of
        the last retail clearing, ``retail_cleared - measured - industrial``,
        so the wholesale market sees the load actually being drawn.

        Args:
            demand: Full-DSO retail demand curve.
            retail_cleared_kw: Last RT retail cleared quantity [kW].
            measured_kw: Measured load scaled to the full DSO (e.g. DO rolling
                mean * population scale) [kW]; None in reference-load mode.
            industrial_kw: Industrial load included in the retail clearing [kW].
            limit_kw: Demand above this is truncated (DO supply limit).
        """
        self.rt_bid_correction_kw = 0.0 if measured_kw is None else retail_cleared_kw - measured_kw - industrial_kw
        shifted = demand.shifted(-self.rt_bid_correction_kw)
        return quadratic_wholesale_bid(np.minimum(shifted.quantities, limit_kw),
                                       self.tariff.wholesale(shifted.prices),
                                       retail_cleared_kw - self.rt_bid_correction_kw,
                                       responsive=self.responsive_wholesale_bids)

    def wholesale_bid_da(self,
                         demands: Sequence[DemandCurve],
                         cleared_kw: Sequence[float],
                         window_start: dt.datetime,
                         limit_kw: float = math.inf) -> Dict[str, List[float]]:
        """DA wholesale bid for the next calendar day, as the DSO+T ``da_bid`` payload.

        Picks the 24 window hours that fall on the day after
        ``window_start`` (indices 14-37 for a 10:00 window, as in DSO+T).
        DA bids are unresponsive, as in DSO+T.

        Args:
            demands: Full-DSO retail demand for each window hour.
            cleared_kw: Retail cleared quantity for each window hour [kW].
            window_start: Start of the DA window.
            limit_kw: Demand above this is truncated.
        """
        offset = 24 - window_start.hour
        if offset + 24 > len(demands):
            raise ValueError(f"a {len(demands)}-hour window starting at {window_start:%H:%M} "
                             f"doesn't cover the next day")
        bids = [quadratic_wholesale_bid(np.minimum(demands[i].quantities, limit_kw),
                                        self.tariff.wholesale(demands[i].prices),
                                        cleared_kw[i], responsive=False)
                for i in range(offset, offset + 24)]
        payload: Dict[str, List[float]] = {key: [getattr(b, key) for b in bids]
                                           for key in WholesaleBid.__dataclass_fields__}
        if self.da_quantity_correction is not None:
            payload["unresp_mw"] = list(self.da_quantity_correction(payload["unresp_mw"], offset,
                                                                    window_start.weekday()))
        return payload

    # ---- billing -----------------------------------------------------------
    def settle(self, energy_kwh: Mapping[str, float], retail_price: float) -> Dict[str, float]:
        """Adds one period's energy charges to each customer's bill [$].

        Args:
            energy_kwh: Energy by meter for the period (DO ``reset_energy``).
            retail_price: Price for the period [$/kWh].
        """
        for meter_id, kwh in energy_kwh.items():
            self.bills[meter_id] = self.bills.get(meter_id, 0.0) + kwh * retail_price
        return self.bills

    def __repr__(self) -> str:
        return f"LoadServingEntity({self.name!r}, rate={self.rate!r}, tariff={self.tariff})"


def _first(value: Any) -> float:
    """A JSON number or the first element of a JSON list, as a float."""
    return float(value[0] if isinstance(value, (list, tuple)) else value)
