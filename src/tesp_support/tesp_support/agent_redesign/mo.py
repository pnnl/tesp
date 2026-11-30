# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: dmo.py
"""Distribution Market Operator (MO) for the redesigned DSO.

The market operator is responsible for implementing and running the retail market
 for all participating customers in the distribution system being managed by the 
 DSO. The nature of this work depends on the transactive system itself but 
 generally includes sending and receiving market signals with all retail market participants. The MO is responsible for providing an estimated load quantity 
 and expressing any price-sensitivity in that load (e.g. a demand curve) for use
 in the wholesale market. The market is thus also responsible for maintaining 
 a list of who are its participants.

- keeps the list of market participants and the weight each bid carries,
- collects device-agent bids for the real-time (RT) interval and the
  day-ahead (DA) window, plus vertical (inflexible) bids from the LSE,
- aggregates them into one demand curve per interval,
- clears each interval against the supply curve offered by the LSE,
- reports the cleared price and each participant's cleared quantity, and
- publishes a smoothed retail price forecast built from DA clearing results.

The MO never sets prices itself and knows nothing about the wholesale market
or the physical system; both reach it through the LSE's ``SupplyCurve``.

Bids use the device-agnostic format of ``bid_formulation``: ``[[Q, P], ...]``
with Q (kW, consumption positive) non-decreasing and P ($/kWh) non-increasing,
read as a piecewise-linear demand curve with any number of points.

Where the DSO+T functionality came from:

==========================================  =====================================
DSO+T (``RetailMarket`` / ``substation.py``)  Here
==========================================  =====================================
``clean_bids_RT`` / ``clean_bids_DA``       ``open_rt`` / ``open_da``
``curve_aggregator_RT/DA('Buyer', ...)``    ``submit_bid_rt`` / ``submit_bids_da``
uncontrollable-load vertical bid            ``submit_inflexible_rt/da``
in-place scaling of buyer curves            participant ``weight``
(customers / GLD homes)
``clear_market``, ``clear_market_RT/DA``    ``clear_rt`` / ``clear_da``
``congestion_surcharge_RT/DA``              ``ClearingResult.congestion_surcharge``
``inform_bid`` / ``set_da_cleared_quantity``  ``cleared_quantity_rt`` / ``cleared_quantities_da``
(price -> device quantity)
``Forecasting.set_retail_price_forecast``   ``RetailPriceForecast``
``update_price_CA``                         ``update_price_range``
``MarketClearingType``                      ``ClearingType`` (same values)
==========================================  =====================================

Differences from DSO+T, on purpose:

- Every bid is evaluated on the price grid with linear interpolation, for any
  number of points. DSO+T sorted and clipped 4-point bids before sampling.
- One intersection routine (``clear_curves``) covers the inflexible-only case
  that DSO+T handled separately: a vertical demand clears at the supply price
  at that quantity.
- Population scaling is a per-participant weight, not a rescaling of the
  aggregated curve, so each bid states how many customers it represents.

Units: power in kW, prices in $/kWh.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from tesp_support.agent_redesign import bid_formulation as bidding

__all__ = [
    "ClearingType", "DemandCurve", "SupplyCurve", "ClearingResult", "Participant",
    "clear_curves", "RetailPriceForecast", "DistributionMarketOperator",
]

logger = logging.getLogger(__name__)

_TOL = 1e-9


# ============================================================== market types
class ClearingType(IntEnum):
    """Result of a clearing (values match DSO+T ``MarketClearingType``)."""
    UNCONGESTED = 0
    CONGESTED = 1
    FAILURE = 2


@dataclass(frozen=True)
class DemandCurve:
    """Aggregated demand sampled on a price grid.

    Attributes:
        prices: Strictly decreasing prices [$/kWh].
        quantities: Demand at each price [kW], non-decreasing.
    """
    prices: np.ndarray
    quantities: np.ndarray

    def quantity_at(self, price: float | np.ndarray) -> float | np.ndarray:
        """Demand at a price; flat beyond the ends of the grid."""
        return np.interp(price, self.prices[::-1], self.quantities[::-1])

    @property
    def is_flexible(self) -> bool:
        """False if the demand is the same at every price (vertical curve)."""
        return float(self.quantities[-1] - self.quantities[0]) > _TOL

    def with_prices(self, prices: np.ndarray) -> "DemandCurve":
        """Same quantities on a different price axis (e.g. wholesale prices)."""
        return DemandCurve(np.asarray(prices, dtype=float), self.quantities)

    def shifted(self, offset_kw: float) -> "DemandCurve":
        """Same prices with every quantity shifted by ``offset_kw``."""
        return DemandCurve(self.prices, self.quantities + offset_kw)


@dataclass(frozen=True)
class SupplyCurve:
    """Supply offered to the retail market by the LSE.

    Attributes:
        quantities: Increasing quantities from 0 to the supply limit [kW].
        prices: Retail price at each quantity [$/kWh], non-decreasing.
        capacity_kw: Above this quantity the result is CONGESTED.
        base_price: Uncongested price; the congestion surcharge is measured
            from it.
    """
    quantities: np.ndarray
    prices: np.ndarray
    capacity_kw: float
    base_price: float

    def __post_init__(self):
        if len(self.quantities) != len(self.prices) or len(self.quantities) < 2:
            raise ValueError("supply curve needs at least 2 points and matching quantities/prices")
        if np.any(np.diff(self.quantities) <= 0.0):
            raise ValueError("supply quantities must increase")
        if np.any(np.diff(self.prices) < -_TOL):
            raise ValueError("supply prices must not decrease")

    @property
    def limit_kw(self) -> float:
        """Most the supply can deliver [kW]."""
        return float(self.quantities[-1])

    def price_at(self, quantity: float | np.ndarray) -> np.ndarray:
        """Price at a quantity; the first price below 0 kW, infinite above the limit."""
        return np.interp(quantity, self.quantities, self.prices, right=math.inf)

    @classmethod
    def flat(cls, price: float, limit_kw: float, capacity_kw: Optional[float] = None) -> "SupplyCurve":
        """A constant price up to ``limit_kw``."""
        return cls(np.array([0.0, limit_kw]), np.array([price, price]),
                   capacity_kw if capacity_kw is not None else limit_kw, price)


@dataclass(frozen=True)
class ClearingResult:
    """Clearing outcome for one market interval.

    Attributes:
        start: Interval start time.
        price: Cleared retail price [$/kWh].
        quantity: Cleared total quantity [kW] (all participants, weighted).
        clear_type: UNCONGESTED, CONGESTED or FAILURE.
        congestion_surcharge: Cleared price minus the uncongested price when
            congested [$/kWh].
    """
    start: Optional[dt.datetime]
    price: float
    quantity: float
    clear_type: ClearingType
    congestion_surcharge: float = 0.0


@dataclass
class Participant:
    """A registered retail market participant.

    Attributes:
        participant_id: Device agent name.
        weight: Customers this participant's bid represents (population scale).
        meter_id: Billing meter the device sits behind, if known.
    """
    participant_id: str
    weight: float = 1.0
    meter_id: Optional[str] = None


# ============================================================== clearing
def clear_curves(demand: DemandCurve,
                 supply_price: Callable[[np.ndarray], np.ndarray],
                 supply_limit_kw: float = math.inf,
                 price_cap: float = math.inf) -> tuple[float, float, bool]:
    """Intersects a sampled demand curve with a supply price function.

    Walks the demand grid from the highest price down and finds where the
    demand price first drops to the supply price at the demanded quantity,
    interpolating linearly between grid points. Outside the grid the demand
    is flat, so a vertical (inflexible) demand clears at the supply price at
    that quantity.

    Args:
        demand: Aggregated demand.
        supply_price: Supply price at an array of quantities [$/kWh].
        supply_limit_kw: Most the supply can deliver [kW].
        price_cap: Highest price the result may take [$/kWh].

    Returns:
        (price, quantity, limited): ``limited`` is True when the supply limit,
        not the price, set the quantity.
    """
    def s_at(q: float) -> float:
        return float(supply_price(np.atleast_1d(q))[0])

    p, d = demand.prices, demand.quantities
    over = d > supply_limit_kw + _TOL
    g = np.where(over, -math.inf, p - supply_price(np.minimum(d, supply_limit_kw)))

    if g[0] <= 0.0:
        # Supply costs at least the highest demand price: demand is vertical here.
        if over[0]:
            # even the least price-sensitive demand exceeds the supply limit: scarcity
            scarcity_price = price_cap if math.isfinite(price_cap) else float(p[0])
            return scarcity_price, supply_limit_kw, True
        return min(s_at(d[0]), price_cap), float(d[0]), False
    if g[-1] > 0.0:
        # Demand is willing to pay more than supply everywhere: it's vertical below the grid.
        return min(s_at(d[-1]), price_cap), float(d[-1]), False

    k = int(np.argmax(g <= 0.0))
    if over[k]:
        # Demand crosses the supply limit between k-1 and k.
        span = d[k] - d[k - 1]
        frac_l = (supply_limit_kw - d[k - 1]) / span if span > _TOL else 0.0
        p_l = p[k - 1] + frac_l * (p[k] - p[k - 1])
        g_l = p_l - s_at(supply_limit_kw)
        if g_l > 0.0:
            return min(float(p_l), price_cap), supply_limit_kw, True
        frac = g[k - 1] / (g[k - 1] - g_l)
        return (min(float(p[k - 1] + frac * (p_l - p[k - 1])), price_cap),
                float(d[k - 1] + frac * (supply_limit_kw - d[k - 1])), False)
    frac = g[k - 1] / (g[k - 1] - g[k])
    return (min(float(p[k - 1] + frac * (p[k] - p[k - 1])), price_cap),
            float(d[k - 1] + frac * (d[k] - d[k - 1])), False)


# ============================================================== price forecast
class RetailPriceForecast:
    """Retail price forecast published to device agents.

    Ported from DSO+T ``Forecasting.set_retail_price_forecast``. After each DA
    clearing, every hour of the old forecast moves toward the new cleared
    price by ``gain / sqrt(k)``, with k counting down from the window length
    to 1 (so later hours adapt faster). The result is shifted one hour so
    index 0 is the next DA interval. The first clearing is used as is.
    """

    def __init__(self, window_length: int = 48, gain: float = 0.2,
                 initial: Optional[Sequence[float]] = None):
        self.window_length = window_length
        self.gain = gain
        self.forecast: Optional[List[float]] = list(initial) if initial is not None else None

    def update(self, cleared_prices: Sequence[float]) -> List[float]:
        new = np.asarray(cleared_prices, dtype=float)
        if len(new) != self.window_length:
            raise ValueError(f"{len(new)} prices for a {self.window_length}-interval window")
        if self.forecast is None:
            smoothed = new
        else:
            old = np.asarray(self.forecast, dtype=float)
            alpha = self.gain / np.sqrt(np.arange(self.window_length, 0, -1))
            smoothed = old - alpha * (old - new)
        self.forecast = np.roll(smoothed, -1).tolist()
        return self.forecast


# ============================================================== MO
@dataclass
class _Book:
    """Bids for one RT interval or one DA window."""
    start: Optional[dt.datetime] = None
    n_intervals: int = 1
    is_open: bool = False
    bids: Dict[str, List[bidding.Bid]] = field(default_factory=dict)
    inflexible: Dict[str, tuple[List[float], float]] = field(default_factory=dict)
    results: List[ClearingResult] = field(default_factory=list)


class DistributionMarketOperator:
    """Distribution Market Operator (MO): runs the retail market.

    Market cycle (both horizons)::

        open_rt(start)                          open_da(window_start)
        submit_bid_rt(id, bid)        ...       submit_bids_da(id, bids)     ...
        submit_inflexible_rt(src, kW)           submit_inflexible_da(src, kWs)
        demand_curve_rt()        -> LSE         demand_curves_da()     -> LSE
        clear_rt(supply)         <- LSE         clear_da(supplies)     <- LSE
        cleared_quantity_rt(id)  -> agent       cleared_quantities_da(id) -> agent

    Args:
        name: Identifier.
        price_cap: Highest retail price [$/kWh].
        price_floor: Lowest retail price [$/kWh].
        num_samples: Points on the price grid used to aggregate demand.
        window_length: DA intervals per window (hours).
        default_weight: Weight given to participants registered without one
            (set this to ``PopulationModel.scale``).

    Attributes:
        participants: Registered participants by id.
        price_forecast: Retail price forecast updated after each DA clearing.
        rt_result: Latest RT clearing result.
        da_results: Latest DA clearing results, one per interval.
    """

    def __init__(self,
                 name: str,
                 price_cap: float,
                 *,
                 price_floor: float = 0.0,
                 num_samples: int = 1000,
                 window_length: int = 48,
                 default_weight: float = 1.0):
        if not price_floor < price_cap:
            raise ValueError(f"need price_floor < price_cap, got {price_floor}, {price_cap}")
        if num_samples < 2:
            raise ValueError(f"num_samples must be >= 2, got {num_samples}")
        self.name = name
        self.price_cap = float(price_cap)
        self.price_floor = float(price_floor)
        self.num_samples = num_samples
        self.window_length = window_length
        self.default_weight = float(default_weight)
        # Price range of the aggregation grid (DSO+T U/L_price_cap_CA); narrowed
        # around the price forecast after each DA clearing.
        self.upper_price = self.price_cap
        self.lower_price = self.price_floor

        self.participants: Dict[str, Participant] = {}
        self.price_forecast = RetailPriceForecast(window_length)
        self._rt = _Book(n_intervals=1)
        self._da = _Book(n_intervals=window_length)

    @classmethod
    def from_dsot_config(cls, name: str, retail_config: dict, default_weight: float = 1.0) -> "DistributionMarketOperator":
        """From a DSO+T ``Retail_<n>`` market configuration."""
        return cls(name, float(retail_config["pricecap"]),
                   num_samples=int(retail_config.get("num_samples", 1000)),
                   window_length=int(retail_config.get("windowLength", 48)),
                   default_weight=default_weight)

    # ---- participants ------------------------------------------------------
    def register(self, participant_id: str, weight: Optional[float] = None,
                 meter_id: Optional[str] = None) -> Participant:
        """Adds (or updates) a participant. Only registered participants may bid."""
        w = self.default_weight if weight is None else float(weight)
        if w < 0.0:
            raise ValueError(f"weight must be >= 0, got {w}")
        participant = Participant(participant_id, w, meter_id)
        self.participants[participant_id] = participant
        return participant

    def unregister(self, participant_id: str) -> None:
        self.participants.pop(participant_id, None)

    # ---- price grid --------------------------------------------------------
    @property
    def price_grid(self) -> np.ndarray:
        """Decreasing prices at which demand is aggregated [$/kWh]."""
        return np.linspace(self.upper_price, self.lower_price, self.num_samples)

    def update_price_range(self, forecast: Sequence[float]) -> None:
        """Narrows the aggregation grid to the forecast range widened by its
        spread on each side, within [price_floor, price_cap] (DSO+T ``update_price_CA``)."""
        f = np.asarray(forecast, dtype=float)
        spread = float(f.max() - f.min())
        upper = min(self.price_cap, float(f.max()) + spread)
        lower = max(self.price_floor, float(f.min()) - spread)
        if upper - lower <= _TOL:   # flat forecast: keep the full range
            upper, lower = self.price_cap, self.price_floor
        self.upper_price, self.lower_price = upper, lower

    # ---- RT market ---------------------------------------------------------
    def open_rt(self, start: Optional[dt.datetime] = None) -> None:
        """Starts collecting bids for the RT interval beginning at ``start``."""
        self._rt = _Book(start=start, n_intervals=1, is_open=True)

    def submit_bid_rt(self, participant_id: str, bid: bidding.Bid) -> None:
        """Accepts a participant's RT bid (replaces an earlier one)."""
        self._submit(self._rt, participant_id, [bid])

    def submit_inflexible_rt(self, source_id: str, quantity_kw: float, weight: float = 1.0) -> None:
        """Accepts an inflexible (price-independent) RT quantity, e.g. the
        LSE's forecast of non-participating load."""
        self._submit_inflexible(self._rt, source_id, [quantity_kw], weight)

    def demand_curve_rt(self) -> DemandCurve:
        """Aggregated RT demand (weighted participants + inflexible load)."""
        return self._aggregate(self._rt, 0)

    def clear_rt(self, supply: SupplyCurve) -> ClearingResult:
        """Clears the RT interval against the LSE's supply curve."""
        result = self._clear(self._aggregate(self._rt, 0), supply, self._rt.start)
        self._rt.results = [result]
        self._rt.is_open = False
        return result

    @property
    def rt_result(self) -> Optional[ClearingResult]:
        return self._rt.results[0] if self._rt.results else None

    def cleared_quantity_rt(self, participant_id: str) -> float:
        """One device's cleared RT quantity [kW] (its own bid, unweighted)."""
        if self.rt_result is None:
            raise RuntimeError(f"{self.name}: RT market not cleared")
        return self._participant_quantity(self._rt, participant_id, 0, self.rt_result.price)

    # ---- DA market ---------------------------------------------------------
    def open_da(self, window_start: Optional[dt.datetime] = None) -> None:
        """Starts collecting bids for the DA window beginning at ``window_start``."""
        self._da = _Book(start=window_start, n_intervals=self.window_length, is_open=True)

    def submit_bids_da(self, participant_id: str, bids: Sequence[bidding.Bid]) -> None:
        """Accepts one bid per DA interval from a participant."""
        self._submit(self._da, participant_id, list(bids))

    def submit_inflexible_da(self, source_id: str, quantities_kw: Sequence[float], weight: float = 1.0) -> None:
        """Accepts one inflexible quantity per DA interval."""
        self._submit_inflexible(self._da, source_id, list(quantities_kw), weight)

    def demand_curves_da(self) -> List[DemandCurve]:
        """Aggregated demand for each DA interval."""
        return [self._aggregate(self._da, i) for i in range(self._da.n_intervals)]

    def clear_da(self, supplies: Sequence[SupplyCurve]) -> List[ClearingResult]:
        """Clears every DA interval against its supply curve, then updates the
        retail price forecast and the aggregation price range."""
        if len(supplies) != self._da.n_intervals:
            raise ValueError(f"{len(supplies)} supply curves for {self._da.n_intervals} DA intervals")
        demands = self.demand_curves_da()
        self._da.results = [self._clear(dc, sc, self._interval_start(self._da, i))
                            for i, (dc, sc) in enumerate(zip(demands, supplies))]
        self._da.is_open = False
        self.update_price_range(self.price_forecast.update([r.price for r in self._da.results]))
        return self._da.results

    @property
    def da_results(self) -> List[ClearingResult]:
        return list(self._da.results)

    def cleared_quantities_da(self, participant_id: str) -> List[float]:
        """One device's cleared quantity in every DA interval [kW]."""
        if not self._da.results:
            raise RuntimeError(f"{self.name}: DA market not cleared")
        return [self._participant_quantity(self._da, participant_id, i, r.price)
                for i, r in enumerate(self._da.results)]

    # ---- shared ------------------------------------------------------------
    def cleared_flexible_kw(self, horizon: str = "rt") -> List[float]:
        """Weighted total cleared by participants (excluding inflexible bids)
        in each interval [kW]; lets the LSE avoid double-counting when it
        re-estimates inflexible load."""
        book = self._rt if horizon == "rt" else self._da
        return [sum(self.participants[pid].weight * bidding.bid_to_quantity(bids[i], r.price)
                    for pid, bids in book.bids.items())
                for i, r in enumerate(book.results)]

    def _submit(self, book: _Book, participant_id: str, bids: List[bidding.Bid]) -> None:
        if not book.is_open:
            raise RuntimeError(f"{self.name}: market is not open for bids")
        if participant_id not in self.participants:
            raise KeyError(f"{self.name}: '{participant_id}' is not a registered participant")
        if len(bids) != book.n_intervals:
            raise ValueError(f"{participant_id}: {len(bids)} bids for {book.n_intervals} intervals")
        for bid in bids:
            bidding.validate_bid(bid)
        book.bids[participant_id] = bids

    def _submit_inflexible(self, book: _Book, source_id: str, quantities: List[float], weight: float) -> None:
        if not book.is_open:
            raise RuntimeError(f"{self.name}: market is not open for bids")
        if len(quantities) != book.n_intervals:
            raise ValueError(f"{source_id}: {len(quantities)} quantities for {book.n_intervals} intervals")
        book.inflexible[source_id] = ([float(q) for q in quantities], float(weight))

    def _aggregate(self, book: _Book, interval: int) -> DemandCurve:
        grid = self.price_grid
        total = np.zeros_like(grid)
        for pid, bids in book.bids.items():
            pts = np.asarray(bids[interval], dtype=float)
            # bid prices decrease along the bid; np.interp needs them increasing
            total += self.participants[pid].weight * np.interp(grid, pts[::-1, bidding.P], pts[::-1, bidding.Q])
        total += sum(w * qs[interval] for qs, w in book.inflexible.values())
        return DemandCurve(grid, total)

    def _clear(self, demand: DemandCurve, supply: SupplyCurve, start: Optional[dt.datetime]) -> ClearingResult:
        price, quantity, limited = clear_curves(demand, supply.price_at, supply.limit_kw, self.price_cap)
        if not (math.isfinite(price) and math.isfinite(quantity)):
            logger.warning("%s: clearing failed at %s", self.name, start)
            return ClearingResult(start, math.inf, math.inf, ClearingType.FAILURE, math.inf)
        if limited:
            logger.warning("%s: demand at %s exceeds the %.1f kW supply limit", self.name, start, supply.limit_kw)
        if limited or quantity > supply.capacity_kw + _TOL:
            surcharge = min(max(price - supply.base_price, 0.0), self.price_cap)
            return ClearingResult(start, price, quantity, ClearingType.CONGESTED, surcharge)
        return ClearingResult(start, price, quantity, ClearingType.UNCONGESTED)

    def _participant_quantity(self, book: _Book, participant_id: str, interval: int, price: float) -> float:
        bids = book.bids.get(participant_id)
        if bids is None:
            raise KeyError(f"{self.name}: no bid from '{participant_id}'")
        return bidding.bid_to_quantity(bids[interval], price)

    @staticmethod
    def _interval_start(book: _Book, interval: int) -> Optional[dt.datetime]:
        return None if book.start is None else book.start + dt.timedelta(hours=interval)

    def __repr__(self) -> str:
        return (f"DistributionMarketOperator({self.name!r}, participants={len(self.participants)}, "
                f"price_cap={self.price_cap})")
