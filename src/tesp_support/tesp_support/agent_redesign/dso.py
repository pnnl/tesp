# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: dso.py
"""DSO container: coordinates the DO, MO and LSE of the redesigned DSO.

The DSO composes the three entities of the DSO redesign and runs their market
cycle in order, the job ``substation.py`` did in DSO+T:

- ``do.py``: Distribution System Owner/Operator (DO)
- ``mo.py``: Distribution Market Operator (MO)
- ``lse.py``: Load-Serving Entity (LSE)

It also hosts the retail market participants (device agents), as the DSO+T
substation federate did to keep memory use down. The DSO reaches them only
through the ``MarketParticipant`` protocol (``abstractions.DeviceAgent``
satisfies it), so a participant could later be a proxy for an agent in
another federate.

Each market, day-ahead (DA) and real-time (RT), moves through explicit
phases, so the ordering DSO+T guaranteed only by the order of its code is
enforced::

    IDLE --open--> OPEN --clear--> CLEARED --dispatch--> IDLE

    open:     participants bid; the LSE bids the inflexible load (weighted by
              the population scale) and the industrial load (unweighted)
    clear:    the LSE trial-clears and offers supply curves, the MO clears,
              and the LSE forms the wholesale bid. DA: the DO checks the
              cleared schedule against its limits.
    dispatch: cleared prices go to the participants

``run_da`` and ``run_rt`` run all three steps. Calling them separately lets a
co-simulation close the gate before the interval boundary (DSO+T collected
RT bids 30 s and DA bids 60 s early) and clear on the boundary. Run the first
DA market before the first RT market: agents take their RT reference prices
from their DA bids. ``settle_rt`` meters and bills the last cleared RT
interval.

Simulation scaffolding stays outside: the caller supplies the inflexible load
profiles and the meter readings.

Not yet: several LSE/MO pairs per DSO (the DO's capacity would have to be
allocated among them), an LSE without an MO, HELICS wiring, and
reference-load mode.

Units: power in kW, energy in kWh, prices in $/kWh.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Protocol

from tesp_support.agent_redesign import bid_formulation as bidding
from tesp_support.agent_redesign.do import CapacityCheck, DistributionSystemOperator
from tesp_support.agent_redesign.lse import LoadServingEntity, TrialClearing, WholesaleBid
from tesp_support.agent_redesign.mo import ClearingResult, DemandCurve, DistributionMarketOperator, SupplyCurve

__all__ = ["MarketParticipant", "MarketPhase", "DAOutcome", "RTOutcome", "DSO",
           "INFLEXIBLE_SOURCE", "INDUSTRIAL_SOURCE"]

INFLEXIBLE_SOURCE = "inflexible_load"   # MO source id of the LSE's inflexible-load bid
INDUSTRIAL_SOURCE = "industrial_load"   # MO source id of the industrial-load bid


class MarketParticipant(Protocol):
    """What the DSO needs from a retail market participant.

    Participants bid in the ``bid_formulation`` format and turn cleared
    prices into their own quantities and setpoints.
    """
    name: str

    def formulate_bid_da(self, sim_time: dt.datetime, price_forecast: Sequence[float],
                         hours: int = 48) -> List[bidding.Bid]: ...

    def formulate_bid_rt(self, sim_time: dt.datetime, minutes: int = 5) -> bidding.Bid: ...

    def clear_da(self, prices: Sequence[float]) -> Any: ...

    def clear_rt(self, price: float) -> Any: ...


class MarketPhase(Enum):
    IDLE = "idle"          # no market open (initially, and after dispatch)
    OPEN = "open"          # collecting bids
    CLEARED = "cleared"    # cleared; results not yet sent to participants


@dataclass
class DAOutcome:
    """One DA market, filled in as it moves through its phases.

    Attributes:
        start: Window start.
        price_forecast: Retail price forecast the participants bid against.
        inflexible_kw: Inflexible load the LSE bid per hour, modeled scale [kW].
        demands: Aggregated retail demand per hour (full DSO).
        trials: LSE trial clearing per hour.
        supplies: Supply curve per hour.
        results: MO clearing result per hour.
        capacity_checks: DO check of each cleared quantity.
        wholesale_bid: Next-day wholesale DA bid payload, at the
            wholesale_da_hour window only.
        schedules: Each participant's response to the cleared prices.
    """
    start: dt.datetime
    price_forecast: List[float]
    inflexible_kw: List[float]
    demands: List[DemandCurve] = field(default_factory=list)
    trials: List[TrialClearing] = field(default_factory=list)
    supplies: List[SupplyCurve] = field(default_factory=list)
    results: List[ClearingResult] = field(default_factory=list)
    capacity_checks: List[CapacityCheck] = field(default_factory=list)
    wholesale_bid: Optional[Dict[str, List[float]]] = None
    schedules: Dict[str, Any] = field(default_factory=dict)

    @property
    def prices(self) -> List[float]:
        return [r.price for r in self.results]


@dataclass
class RTOutcome:
    """One RT market interval, filled in as it moves through its phases.

    Attributes:
        start: Interval start.
        inflexible_kw: Inflexible load the LSE bid, modeled scale [kW].
        demand: Aggregated retail demand (full DSO).
        trial: LSE trial clearing (wholesale price).
        supply: Supply curve the LSE offered.
        result: MO clearing result.
        measured_kw: Measured load used to correct the wholesale bid (None:
            no correction).
        wholesale_bid: RT wholesale bid.
        commands: Each participant's response to the cleared price.
    """
    start: dt.datetime
    inflexible_kw: float
    demand: Optional[DemandCurve] = None
    trial: Optional[TrialClearing] = None
    supply: Optional[SupplyCurve] = None
    result: Optional[ClearingResult] = None
    measured_kw: Optional[float] = None
    wholesale_bid: Optional[WholesaleBid] = None
    commands: Dict[str, Any] = field(default_factory=dict)


class DSO:
    """Distribution System Operator: one DO, MO and LSE, and the retail
    market participants they serve.

    Args:
        name: Identifier.
        do: Distribution System Owner/Operator.
        mo: Distribution Market Operator. Its default participant weight
            should be the DO's population scale.
        lse: Load-Serving Entity.
        rt_interval: RT market interval.
        wholesale_da_hour: Hour of the DA window whose clearing produces the
            next-day wholesale DA bid (DSO+T: 10).
        initial_forecast_load_pu: Before the first DA clearing, participants
            bid against the LSE's retail price estimate at this fraction of
            substation capacity.

    Attributes:
        participants: Hosted participants by name.
        da_phase, rt_phase: Phase of each market.
        last_da, last_rt: Latest cleared market of each kind.
    """

    def __init__(self,
                 name: str,
                 do: DistributionSystemOperator,
                 mo: DistributionMarketOperator,
                 lse: LoadServingEntity,
                 *,
                 rt_interval: dt.timedelta = dt.timedelta(minutes=5),
                 wholesale_da_hour: int = 10,
                 initial_forecast_load_pu: float = 0.5):
        if mo.window_length != lse.window_length:
            raise ValueError(f"MO window ({mo.window_length} h) and LSE window ({lse.window_length} h) differ")
        if rt_interval <= dt.timedelta(0) or rt_interval % dt.timedelta(minutes=1):
            raise ValueError(f"rt_interval must be a positive whole number of minutes, got {rt_interval}")
        self.name = name
        self.do = do
        self.mo = mo
        self.lse = lse
        self.rt_interval = rt_interval
        self.wholesale_da_hour = wholesale_da_hour
        self.initial_forecast_load_pu = initial_forecast_load_pu

        self.participants: Dict[str, MarketParticipant] = {}
        self.da_phase = MarketPhase.IDLE
        self.rt_phase = MarketPhase.IDLE
        self.last_da: Optional[DAOutcome] = None
        self.last_rt: Optional[RTOutcome] = None
        self._da: Optional[DAOutcome] = None    # market in progress
        self._rt: Optional[RTOutcome] = None

    @classmethod
    def from_dsot_config(cls,
                         name: str,
                         dso_config: Mapping[str, Any],
                         retail_config: Mapping[str, Any],
                         site_agents: Optional[Mapping[str, Mapping[str, Any]]] = None,
                         lse_options: Optional[Mapping[str, Any]] = None,
                         **kwargs) -> "DSO":
        """Builds the DO, MO and LSE from the DSO+T agent dictionary
        (``config['markets']['DSO_<n>']``, ``config['markets']['Retail_<n>']``
        and ``config['site_agent']``). ``lse_options`` go to
        ``LoadServingEntity.from_dsot_config``, other keywords to the DSO."""
        do = DistributionSystemOperator.from_dsot_config(f"{name}_DO", dso_config, retail_config, site_agents)
        mo = DistributionMarketOperator.from_dsot_config(f"{name}_MO", retail_config,
                                                         default_weight=do.population.scale)
        lse = LoadServingEntity.from_dsot_config(f"{name}_LSE", dso_config, retail_config, **(lse_options or {}))
        return cls(name, do, mo, lse, **kwargs)

    @property
    def scale(self) -> float:
        """Real customers each modeled participant represents."""
        return self.do.population.scale

    @property
    def window_length(self) -> int:
        """DA window (hours)."""
        return self.mo.window_length

    # ---- participants ------------------------------------------------------
    def add_participant(self, participant: MarketParticipant, meter_id: Optional[str] = None,
                        weight: Optional[float] = None) -> None:
        """Hosts a participant and registers it with the MO (weight defaults
        to the population scale)."""
        if participant.name in self.participants:
            raise ValueError(f"{self.name}: participant '{participant.name}' already added")
        self.mo.register(participant.name, weight, meter_id)
        self.participants[participant.name] = participant

    def remove_participant(self, name: str) -> None:
        self.participants.pop(name, None)
        self.mo.unregister(name)

    # ---- day-ahead ---------------------------------------------------------
    def price_forecast(self, window_start: dt.datetime) -> List[float]:
        """Retail price forecast participants bid their DA window against:
        the MO's forecast once a DA market has cleared, before that the
        LSE's estimate at initial_forecast_load_pu of capacity."""
        if self.mo.price_forecast.forecast is not None:
            return list(self.mo.price_forecast.forecast)
        return self.lse.retail_price_estimate(window_start, self.window_length,
                                              self.initial_forecast_load_pu * self.do.capacity_kw)

    def open_da(self,
                window_start: dt.datetime,
                loads: Mapping[str, Sequence[float]] | Sequence[Sequence[float]] = (),
                generation: Mapping[str, Sequence[float]] | Sequence[Sequence[float]] = (),
                meter_of: Optional[Mapping[str, str]] = None) -> DAOutcome:
        """Opens the DA market for the window starting at window_start and
        collects the hosted participants' bids and the LSE's load bids.

        Args:
            window_start: Start of the DA window (on the hour).
            loads, generation, meter_of: Hourly profiles of the load that
                doesn't bid, at modeled scale, for the LSE's inflexible-load
                estimate (see ``InflexibleLoadEstimator.estimate_da``).
        """
        self._require("DA", self.da_phase, MarketPhase.IDLE, "open_da")
        forecast = self.price_forecast(window_start)
        self.mo.open_da(window_start)
        for p in self.participants.values():
            self.mo.submit_bids_da(p.name, p.formulate_bid_da(window_start, forecast, hours=self.window_length))
        inflexible = self.lse.inflexible.estimate_da(loads=loads, generation=generation, meter_of=meter_of)
        self.mo.submit_inflexible_da(INFLEXIBLE_SOURCE, inflexible, weight=self.scale)
        self.mo.submit_inflexible_da(INDUSTRIAL_SOURCE, self.lse.industrial_da_kw())
        self._da = DAOutcome(window_start, forecast, inflexible)
        self.da_phase = MarketPhase.OPEN
        return self._da

    def clear_da(self) -> DAOutcome:
        """Prices and clears every hour of the open DA window."""
        self._require("DA", self.da_phase, MarketPhase.OPEN, "clear_da")
        da = self._da
        da.demands = self.mo.demand_curves_da()
        da.trials = self.lse.trial_clear_da(da.demands, da.start, self.do.capacity_kw)
        da.supplies = self.lse.supply_curves_da(self.do, da.start)
        da.results = self.mo.clear_da(da.supplies)      # also updates the MO's price forecast
        da.capacity_checks = self.do.validate_schedule([r.quantity for r in da.results])
        if da.start.hour == self.wholesale_da_hour:
            da.wholesale_bid = self.lse.wholesale_bid_da(da.demands, [r.quantity for r in da.results],
                                                         da.start, self.do.supply_limit_kw)
        self.last_da = da
        self.da_phase = MarketPhase.CLEARED
        return da

    def dispatch_da(self) -> DAOutcome:
        """Sends the cleared DA prices to the participants."""
        self._require("DA", self.da_phase, MarketPhase.CLEARED, "dispatch_da")
        prices = self.last_da.prices
        self.last_da.schedules = {name: p.clear_da(prices) for name, p in self.participants.items()}
        self.da_phase = MarketPhase.IDLE
        return self.last_da

    def run_da(self,
               window_start: dt.datetime,
               loads: Mapping[str, Sequence[float]] | Sequence[Sequence[float]] = (),
               generation: Mapping[str, Sequence[float]] | Sequence[Sequence[float]] = (),
               meter_of: Optional[Mapping[str, str]] = None) -> DAOutcome:
        """Opens, clears and dispatches the DA market (see open_da)."""
        self.open_da(window_start, loads, generation, meter_of)
        self.clear_da()
        return self.dispatch_da()

    # ---- real-time ---------------------------------------------------------
    def open_rt(self, start: dt.datetime) -> RTOutcome:
        """Opens the RT market for the interval starting at start and
        collects the hosted participants' bids and the LSE's load bids."""
        self._require("RT", self.rt_phase, MarketPhase.IDLE, "open_rt")
        minutes = self.rt_interval // dt.timedelta(minutes=1)
        self.mo.open_rt(start)
        for p in self.participants.values():
            self.mo.submit_bid_rt(p.name, p.formulate_bid_rt(start, minutes=minutes))
        inflexible = self.lse.inflexible.next_rt()
        self.mo.submit_inflexible_rt(INFLEXIBLE_SOURCE, inflexible, weight=self.scale)
        self.mo.submit_inflexible_rt(INDUSTRIAL_SOURCE, self.lse.industrial_rt_kw())
        self._rt = RTOutcome(start, inflexible)
        self.rt_phase = MarketPhase.OPEN
        return self._rt

    def clear_rt(self) -> RTOutcome:
        """Prices and clears the open RT interval and forms the RT wholesale bid."""
        self._require("RT", self.rt_phase, MarketPhase.OPEN, "clear_rt")
        rt = self._rt
        rt.demand = self.mo.demand_curve_rt()
        rt.trial = self.lse.trial_clear_rt(rt.demand, rt.start, self.do.capacity_kw)
        rt.supply = self.lse.supply_curve_rt(self.do, rt.start)
        rt.result = self.mo.clear_rt(rt.supply)
        rt.measured_kw = self.measured_load_kw()
        rt.wholesale_bid = self.lse.wholesale_bid_rt(rt.demand, rt.result.quantity,
                                                     measured_kw=rt.measured_kw,
                                                     industrial_kw=self.lse.industrial_rt_kw(),
                                                     limit_kw=self.do.supply_limit_kw)
        self.last_rt = rt
        self.rt_phase = MarketPhase.CLEARED
        return rt

    def dispatch_rt(self) -> RTOutcome:
        """Sends the cleared RT price to the participants."""
        self._require("RT", self.rt_phase, MarketPhase.CLEARED, "dispatch_rt")
        price = self.last_rt.result.price
        self.last_rt.commands = {name: p.clear_rt(price) for name, p in self.participants.items()}
        self.rt_phase = MarketPhase.IDLE
        return self.last_rt

    def run_rt(self, start: dt.datetime) -> RTOutcome:
        """Opens, clears and dispatches the RT market."""
        self.open_rt(start)
        self.clear_rt()
        return self.dispatch_rt()

    def measured_load_kw(self) -> Optional[float]:
        """Measured substation load scaled to the full DSO [kW]: the DO's
        rolling mean times the population scale. None before the first
        measurement and in reference-load mode (no feeders), where the RT
        wholesale bid isn't corrected."""
        if not self.do.population.has_feeders or self.do.load_sample_count == 0:
            return None
        return self.do.substation_load_mean_kw * self.scale

    # ---- metering and billing ----------------------------------------------
    def settle_rt(self,
                  meter_kw: Mapping[str, float],
                  hours: Optional[float] = None,
                  substation_kw: Optional[float] = None) -> Dict[str, float]:
        """Meters the last cleared RT interval and bills it at its price.

        Args:
            meter_kw: Average power at each billing meter over the interval [kW].
            hours: Interval length [h]; defaults to rt_interval.
            substation_kw: Measured substation load [kW]; defaults to the sum
                of the meters.

        Returns:
            Energy by meter for the interval [kWh].
        """
        if self.last_rt is None:
            raise RuntimeError(f"{self.name}: no RT interval has cleared")
        h = self.rt_interval / dt.timedelta(hours=1) if hours is None else hours
        for meter_id, kw in meter_kw.items():
            self.do.read_meter(meter_id, kw, h)
        self.do.set_substation_load(sum(meter_kw.values()) if substation_kw is None else substation_kw)
        self.do.sample_substation_load()
        energy = self.do.reset_energy()
        self.lse.settle(energy, self.last_rt.result.price)
        return energy

    # ---- helpers -----------------------------------------------------------
    def _require(self, market: str, phase: MarketPhase, expected: MarketPhase, action: str) -> None:
        if phase != expected:
            raise RuntimeError(f"{self.name}: {action}() needs the {market} market {expected.value}, "
                               f"but it is {phase.value}")

    def __repr__(self) -> str:
        return (f"DSO({self.name!r}, participants={len(self.participants)}, "
                f"DA {self.da_phase.value}, RT {self.rt_phase.value})")
