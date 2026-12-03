# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: abstractions.py
"""Shared building blocks for the redesigned device agents.

Every device agent does the same things in the same order::

    Observer          -> observation          Task 1: Observe
    FlexibilityModel  -> DeviceFlexibility    Task 2: Define Flexibility
    PreferenceBidder  -> bids                 preference_curve + bid_formulation
    Controller        -> command              cleared quantity -> device setpoint
    Actuator          -> device

This module holds everything that doesn't depend on the device:

- Shared types: ``MarketHorizon``, ``ClearedInterval``, ``ObservationMode``,
  ``AmenityPoint``, the GridLAB-D connection protocols, and step-wise
  forecasts (``StepForecast``, ``WeatherForecast``) carried to the flexibility
  model in a ``ForecastBundle``.
- The interfaces each device implements: ``Observer``, ``Actuator``,
  ``AmenityMetric``, ``FlexibilityModel``, ``Controller`` and the
  ``IntervalFlexibility`` contract, which produces ``bid_formulation.Flexibility``.
- ``DeviceAgent``: a concrete agent that composes those parts and runs the
  market cycle (bid, clear, dispatch, release).

A new device needs an observation type, a definition, an
``IntervalFlexibility`` dataclass, a ``FlexibilityModel``, a ``Controller``
with its command type, and observers/actuators. ``hvac_agent_stub.py`` and
``ev_agent_stub.py`` are the worked examples.
"""
from __future__ import annotations

import datetime as dt
import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Generic, Protocol, TypeVar

import numpy as np

from tesp_support.agent_redesign import bid_formulation as bidding

__all__ = [
    "ObservationMode", "MarketHorizon", "ClearedInterval", "AmenityPoint",
    "GridLABDConnection", "GridLABDWriter", "DeviceObservation",
    "StepForecast", "WeatherPoint", "WeatherForecast", "ForecastBundle",
    "Observer", "Actuator", "scaled_definition",
    "AmenityMetric", "resolve_amenity_metric",
    "IntervalFlexibility", "DeviceFlexibility", "FlexibilityModel", "Controller",
    "DeviceAgent",
]

logger = logging.getLogger(__name__)

ObsT = TypeVar("ObsT")
DefT = TypeVar("DefT")
CmdT = TypeVar("CmdT")
IntT = TypeVar("IntT", bound="IntervalFlexibility")
FlexT = TypeVar("FlexT", bound="DeviceFlexibility")


# ---------------------------------------------------------------------------
# Shared types
# ---------------------------------------------------------------------------

class ObservationMode(Enum):
    GRIDLABD = "gridlabd"
    PHYSICS_STUB = "physics_stub"
    STATISTICAL_STUB = "statistical_stub"


@dataclass(frozen=True)
class MarketHorizon:
    """Sequence of market intervals for which flexibility is defined."""
    start: dt.datetime
    interval: dt.timedelta
    n_intervals: int

    @classmethod
    def day_ahead(cls, start: dt.datetime, hours: int = 48) -> MarketHorizon:
        return cls(start, dt.timedelta(hours=1), hours)

    @classmethod
    def real_time(cls, start: dt.datetime, minutes: int = 5) -> MarketHorizon:
        return cls(start, dt.timedelta(minutes=minutes), 1)

    @property
    def end(self) -> dt.datetime:
        return self.start + self.interval * self.n_intervals

    def intervals(self) -> list[tuple[dt.datetime, dt.datetime]]:
        return [(self.start + i * self.interval, self.start + (i + 1) * self.interval)
                for i in range(self.n_intervals)]


@dataclass(frozen=True)
class ClearedInterval:
    """Day-ahead cleared quantity for one interval."""
    start: dt.datetime
    end: dt.datetime
    cleared_kw: float


@dataclass
class AmenityPoint:
    """One power level and its amenity value."""
    q_kw: float
    amenity: float


class GridLABDConnection(Protocol):
    """Co-simulation connection (HELICS, FNCS, or direct API adapter).

    Keys use the TESP "object#property" convention.
    """
    def get_value(self, key: str) -> Any: ...


class GridLABDWriter(Protocol):
    """Co-simulation connection that can write GridLAB-D properties."""
    def set_value(self, key: str, value: Any) -> None: ...


class DeviceObservation(Protocol):
    """What every observation carries, whatever the device. Device
    observations add their own state (temperatures, state of charge, ...)."""
    timestamp: dt.datetime
    source: ObservationMode
    uncertainty: dict[str, float]

    @property
    def power_kw(self) -> float:
        """Measured real power [kW], consumption positive."""
        ...


# ---------------------------------------------------------------------------
# Forecasts
# ---------------------------------------------------------------------------

class StepForecast:
    """Base for step-wise forecasts.

    Subclasses are dataclasses with ``start`` and ``step`` fields plus the
    series named in ``_series``. Value i of each series is the average over
    [start + i * step, start + (i + 1) * step). ``at`` and ``mean_over``
    return a ``_point_type`` holding one value per series.
    """
    start: dt.datetime
    step: dt.timedelta
    _series: tuple[str, ...] = ()
    _point_type: type = object

    def _validate(self) -> None:
        if self.step <= dt.timedelta(0):
            raise ValueError(f"{type(self).__name__}: step must be positive")
        lengths = {name: len(getattr(self, name)) for name in self._series}
        if len(set(lengths.values())) != 1 or 0 in lengths.values():
            raise ValueError(f"{type(self).__name__}: series must be non-empty and "
                             f"equal length, got {lengths}")

    @property
    def end(self) -> dt.datetime:
        return self.start + self.step * len(getattr(self, self._series[0]))

    def at(self, time: dt.datetime):
        """Returns the forecast values for the step containing a time."""
        if not self.start <= time < self.end:
            raise ValueError(f"{type(self).__name__}: {time} is outside forecast "
                             f"coverage [{self.start}, {self.end})")
        i = (time - self.start) // self.step
        return self._point_type(**{name: getattr(self, name)[i] for name in self._series})

    def mean_over(self, t0: dt.datetime, t1: dt.datetime):
        """Returns time-weighted average forecast values over [t0, t1)."""
        if not (self.start <= t0 < t1 <= self.end):
            raise ValueError(f"{type(self).__name__}: interval [{t0}, {t1}) is outside "
                             f"forecast coverage [{self.start}, {self.end})")
        weights = []
        i = (t0 - self.start) // self.step
        while self.start + i * self.step < t1:
            seg_start = max(t0, self.start + i * self.step)
            seg_end = min(t1, self.start + (i + 1) * self.step)
            weights.append((i, (seg_end - seg_start) / (t1 - t0)))
            i += 1
        return self._point_type(**{
            name: sum(w * getattr(self, name)[i] for i, w in weights)
            for name in self._series})


@dataclass
class WeatherPoint:
    outdoor_air_temp: float
    humidity: float
    solar_flux: float


@dataclass
class WeatherForecast(StepForecast):
    """Weather over the forecast horizon, shared by all devices at a location.

    Attributes:
        start: Time of the first forecast step.
        step: Forecast step length (e.g. one hour).
        outdoor_air_temp: Outdoor air temperature [F].
        humidity: Outdoor relative humidity as a fraction [0-1].
        solar_flux: Average incident solar radiation on the house
            [Btu/(h*sqft)], equivalent to GridLAB-D's incident_solar_radiation.
    """
    start: dt.datetime
    step: dt.timedelta
    outdoor_air_temp: list[float]
    humidity: list[float]
    solar_flux: list[float]
    _series = ("outdoor_air_temp", "humidity", "solar_flux")
    _point_type = WeatherPoint

    def __post_init__(self):
        self._validate()


@dataclass(frozen=True)
class ForecastBundle:
    """Exogenous forecasts handed to a flexibility model.

    Each model reads only the forecasts it needs: the HVAC model needs
    weather and house, the EV model none. Forecasts must cover the market
    horizon (48 hours from the bid time for the day-ahead market).

    Attributes:
        weather: Weather at the device's location.
        house: Conditions inside the house (``hvac_agent_stub.HouseForecast``).
    """
    weather: WeatherForecast | None = None
    house: StepForecast | None = None

    def require(self, name: str) -> Any:
        """The named forecast; raises ValueError if it is missing."""
        value = getattr(self, name)
        if value is None:
            raise ValueError(f"the flexibility model needs a '{name}' forecast in its ForecastBundle")
        return value


# ---------------------------------------------------------------------------
# Task 1: observe (and the actuator, the agent's only write point)
# ---------------------------------------------------------------------------

class Observer(ABC, Generic[ObsT]):
    """Produces observations from some source of device state: GridLAB-D
    (physics-based, full), a physics stub, or a statistical stub."""
    source: ObservationMode

    @abstractmethod
    def observe(self, sim_time: dt.datetime) -> ObsT:
        """Returns the device state at the simulation time."""


class Actuator(ABC, Generic[CmdT]):
    """Writes a controller's command to a device."""

    @abstractmethod
    def apply(self, command: CmdT) -> None:
        """Writes the command to the device."""


def scaled_definition(definition: DefT, scaling: Mapping[str, float] | None = None, **replacements) -> DefT:
    """Copy of a dataclass device definition with numeric fields multiplied
    by ``scaling`` (e.g. ``{"UA": 1.1}``) and other fields replaced.

    Physics stubs use it so the simulated device can differ from the agent's
    model of it.

    Raises:
        AttributeError: ``scaling`` names a field the definition doesn't have.
        TypeError: ``scaling`` names a non-numeric field.
    """
    scaled = {}
    for name, factor in (scaling or {}).items():
        value = getattr(definition, name)  # raises AttributeError for unknown names
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"Cannot scale non-numeric {type(definition).__name__} field '{name}'")
        scaled[name] = value * factor
    return replace(definition, **scaled, **replacements)


# ---------------------------------------------------------------------------
# Task 2: define flexibility
# ---------------------------------------------------------------------------

class AmenityMetric(ABC):
    """Base for amenity metrics: what the customer gets at a power level
    (comfort, state of charge at departure, ...).

    Each device module subclasses this with abstract methods that take that
    device's state; this base only names the metric.
    """
    name: str = ""
    unit: str = ""


def resolve_amenity_metric(metric: str | AmenityMetric,
                           registry: Mapping[str, type],
                           base: type) -> AmenityMetric:
    """A metric instance from a name in ``registry`` or an instance of ``base``."""
    if isinstance(metric, base):
        return metric
    if isinstance(metric, str) and metric in registry:
        return registry[metric]()
    raise ValueError(f"Unknown amenity metric '{metric}'; choose one of "
                     f"{sorted(registry)} or pass a {base.__name__} instance")


class IntervalFlexibility(ABC):
    """Contract for a device's flexibility over one market interval.

    Device modules subclass this as a dataclass with at least the attributes
    below; they're annotated here for documentation and type checkers, not as
    dataclass fields.

    Attributes:
        start, end: Interval times.
        q_min_kw: Minimum feasible average power [kW].
        q_max_kw: Maximum feasible average power [kW].
        q_baseline_kw: Average power with no price consideration [kW].
        q_capacity_kw: Rated power [kW].
        amenity_map: Amenity at power levels in increasing order of power,
            including q_min, q_baseline and q_max.
        baseline_amenity: Amenity at the baseline power.
    """
    start: dt.datetime
    end: dt.datetime
    q_min_kw: float
    q_max_kw: float
    q_baseline_kw: float
    q_capacity_kw: float
    amenity_map: list[AmenityPoint]
    baseline_amenity: float

    @abstractmethod
    def is_transactive(self, tol: float = 1e-9) -> bool:
        """Whether the interval offers flexibility to the market."""

    def amenity_at(self, q_kw: float) -> float:
        """Amenity at any power level, interpolated from the amenity map.
        Exact where the amenity is linear in power between map points."""
        return float(np.interp(q_kw, [p.q_kw for p in self.amenity_map],
                               [p.amenity for p in self.amenity_map]))

    def market_flexibility(self, tol: float = 1e-9) -> bidding.Flexibility:
        """Device-agnostic view of the interval for preference and bid formulation."""
        return bidding.Flexibility(q_min=self.q_min_kw, q_max=self.q_max_kw, q_base=self.q_baseline_kw,
                                   transactive=self.is_transactive(tol),
                                   q_capacity=self.q_capacity_kw, start=self.start, end=self.end)


@dataclass
class DeviceFlexibility(Generic[ObsT, IntT]):
    """Flexibility of a device over a market horizon (Task 2 output)."""
    observation: ObsT
    horizon: MarketHorizon
    amenity_metric: str
    amenity_unit: str
    intervals: list[IntT]

    @property
    def q_min_kw(self) -> list[float]:
        return [i.q_min_kw for i in self.intervals]

    @property
    def q_max_kw(self) -> list[float]:
        return [i.q_max_kw for i in self.intervals]

    @property
    def q_baseline_kw(self) -> list[float]:
        return [i.q_baseline_kw for i in self.intervals]

    def interval_at(self, time: dt.datetime) -> IntT:
        for interval in self.intervals:
            if interval.start <= time < interval.end:
                return interval
        raise ValueError(f"{time} is outside the flexibility horizon")

    def market_flexibility(self, tol: float = 1e-9) -> list[bidding.Flexibility]:
        """Device-agnostic view for preference and bid formulation. Intervals
        with no flexibility are marked non-transactive."""
        return [i.market_flexibility(tol) for i in self.intervals]


class FlexibilityModel(ABC, Generic[ObsT, DefT, FlexT]):
    """Defines a device's flexibility over a market horizon from an
    observation, with the model's own light physics whichever observer
    produced the state.

    Attributes:
        metric: Metric the amenity maps are expressed in.
    """
    metric: AmenityMetric

    @abstractmethod
    def define_flexibility(self,
                           observation: ObsT,
                           definition: DefT,
                           horizon: MarketHorizon,
                           forecasts: ForecastBundle) -> FlexT:
        """Flexibility for every interval of the horizon."""


# ---------------------------------------------------------------------------
# Control translation: cleared quantity -> device command
# ---------------------------------------------------------------------------

class Controller(ABC, Generic[IntT, CmdT]):
    """Turns a cleared quantity into a device command, using what the
    flexibility model stored about the interval."""

    @abstractmethod
    def command(self, interval: IntT, cleared_kw: float) -> CmdT:
        """Command that realizes a cleared average power over the interval."""

    @abstractmethod
    def customer_command(self, interval: IntT, cleared_kw: float | None = None) -> CmdT:
        """Command that leaves the device to the customer, with no market
        override. Used for non-transactive intervals and release().
        ``cleared_kw`` is only recorded; None records the baseline."""


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------

class DeviceAgent(Generic[DefT, ObsT, FlexT, CmdT]):
    """Device agent: Observe (Task 1), Define Flexibility (Task 2), and control.

    Composes the device's parts:

    - ``observer``: device state (Task 1).
    - ``flexibility_model``: flexibility over a market horizon (Task 2).
    - ``bidder``: customer preference and bid curves. Device-agnostic; the
      agent only passes it ``market_flexibility()``.
    - ``controller``: cleared quantity -> device command.
    - ``actuator``: writes the command. Defaults to the observer if it is
      also an Actuator (the physics stubs are).

    Market cycles:
        Real-time:      formulate_bid_rt() -> clear_rt(price), every interval.
        Day-ahead only: formulate_bid_da() hourly -> clear_da(prices) when the
                        DA market clears -> dispatch_da() every control step.
        Quantity-only:  apply_cleared_quantity(interval, kW) directly.

    The agent places no limit on the number of bid points: cleared bids are
    read only through quantity_at().

    Forecasts: every method that defines flexibility takes an optional
    ForecastBundle. Without one it uses the ``forecasts`` attribute, so a
    caller that bids for many devices (the DSO) needn't know which forecasts
    each device uses. Replace the attribute when new forecasts arrive.

    Args:
        name: Agent name (the market participant id).
        definition: Fixed device definition.
        observer: Source of device state.
        flexibility_model: Defines flexibility from observations.
        controller: Turns cleared quantities into commands.
        bidder: Required for bidding.
        actuator: Required to apply commands (see above for the default).
        forecasts: Default forecasts.
    """

    def __init__(self,
                 name: str,
                 definition: DefT,
                 observer: Observer[ObsT],
                 flexibility_model: FlexibilityModel[ObsT, DefT, FlexT],
                 controller: Controller[Any, CmdT],
                 bidder: bidding.PreferenceBidder | None = None,
                 actuator: Actuator[CmdT] | None = None,
                 forecasts: ForecastBundle | None = None):
        self.name = name
        self.definition = definition
        self.observer = observer
        self.flexibility_model = flexibility_model
        self.controller = controller
        self.bidder = bidder
        if actuator is None and isinstance(observer, Actuator):
            actuator = observer
        self.actuator = actuator
        self.forecasts = forecasts or ForecastBundle()

        self.observation: ObsT | None = None
        self.flexibility: FlexT | None = None   # latest, any horizon
        self.da_flexibility: FlexT | None = None
        self.da_bids: list[bidding.Bid] | None = None
        self.da_schedule: list[ClearedInterval] = []
        self.rt_flexibility: FlexT | None = None
        self.rt_bid: bidding.Bid | None = None
        self.last_command: CmdT | None = None

    # ---- Observe -----------------------------------------------------------
    def observe(self, sim_time: dt.datetime) -> ObsT:
        """Observe: retrieves the current device state."""
        self.observation = self.observer.observe(sim_time)
        return self.observation

    # ---- Define Flexibility ------------------------------------------------
    def define_flexibility(self, horizon: MarketHorizon, forecasts: ForecastBundle | None = None) -> FlexT:
        """Define Flexibility: based on the latest observation."""
        if self.observation is None:
            raise RuntimeError(f"{self.name}: observe() must be called before define_flexibility()")
        self.flexibility = self.flexibility_model.define_flexibility(
            self.observation, self.definition, horizon, forecasts or self.forecasts)
        return self.flexibility

    def update(self,
               sim_time: dt.datetime,
               horizon: MarketHorizon | None = None,
               forecasts: ForecastBundle | None = None) -> FlexT:
        """Observes, then defines flexibility over the horizon (default: the
        48-hour day-ahead horizon starting at sim_time)."""
        self.observe(sim_time)
        return self.define_flexibility(horizon or MarketHorizon.day_ahead(sim_time), forecasts)

    # ---- Bidding (hand-off to preference_curve + bid_formulation) ----------
    def formulate_bid_da(self,
                         sim_time: dt.datetime,
                         price_forecast: Sequence[float],
                         hours: int = 48,
                         forecasts: ForecastBundle | None = None) -> list[bidding.Bid]:
        """Tasks 1-2 over the day-ahead horizon, then the bidder. One bid per
        hour. Does not change the cleared DA schedule."""
        flexibility = self.update(sim_time, MarketHorizon.day_ahead(sim_time, hours), forecasts)
        self.da_flexibility = flexibility
        self.da_bids = self._require_bidder().bid_da(flexibility.market_flexibility(), price_forecast)
        return self.da_bids

    def formulate_bid_rt(self,
                         sim_time: dt.datetime,
                         minutes: int = 5,
                         price_forecast: Sequence[float] | None = None,
                         forecasts: ForecastBundle | None = None) -> bidding.Bid:
        """Tasks 1-2 over one real-time interval, then the bidder."""
        flexibility = self.update(sim_time, MarketHorizon.real_time(sim_time, minutes), forecasts)
        self.rt_flexibility = flexibility
        self.rt_bid = self._require_bidder().bid_rt(flexibility.market_flexibility()[0], price_forecast)
        return self.rt_bid

    @staticmethod
    def quantity_at(bid: bidding.Bid, price: float) -> float:
        """Cleared quantity of a bid at a price [kW]. The only place the agent
        reads a bid; works for any number of bid points."""
        return bidding.bid_to_quantity(bid, price)

    def bid_amenity(self, bid: bidding.Bid, interval: IntervalFlexibility) -> list[float]:
        """Amenity value at each point of a bid (any number of points)."""
        return [interval.amenity_at(point[bidding.Q]) for point in bid]

    # ---- Clearing -> commands ----------------------------------------------
    def clear_rt(self, price: float, apply: bool = True) -> CmdT:
        """Real-time clearing: price -> cleared kW -> command for this interval."""
        if self.rt_bid is None or self.rt_flexibility is None:
            raise RuntimeError(f"{self.name}: formulate_bid_rt() must be called before clear_rt()")
        cleared_kw = self.quantity_at(self.rt_bid, price)
        return self.apply_cleared_quantity(self.rt_flexibility.intervals[0], cleared_kw, apply=apply)

    def clear_da(self, prices: Sequence[float]) -> list[ClearedInterval]:
        """Day-ahead clearing: one cleared price per DA interval -> cleared
        schedule. Replaces any earlier schedule. Nothing is applied until
        dispatch_da()."""
        if self.da_bids is None or self.da_flexibility is None:
            raise RuntimeError(f"{self.name}: formulate_bid_da() must be called before clear_da()")
        if len(prices) != len(self.da_bids):
            raise ValueError(f"{self.name}: {len(prices)} prices for {len(self.da_bids)} DA bids")
        self.da_schedule = [ClearedInterval(iv.start, iv.end, self.quantity_at(bid, p))
                            for iv, bid, p in zip(self.da_flexibility.intervals, self.da_bids, prices)]
        return self.da_schedule

    def dispatch_da(self,
                    sim_time: dt.datetime,
                    control_interval: dt.timedelta | None = None,
                    apply: bool = True,
                    forecasts: ForecastBundle | None = None) -> CmdT:
        """Applies the cleared DA quantity for the hour containing sim_time.

        Re-observes the device and redefines flexibility from the current
        state over the next control_interval (default: the rest of the DA
        hour), so the command uses fresh state instead of the DA assumption
        that every earlier hour ran at baseline. The cleared hourly average
        power (see dispatch_target) is the target for each control interval.
        """
        entry = next((c for c in self.da_schedule if c.start <= sim_time < c.end), None)
        if entry is None:
            raise RuntimeError(f"{self.name}: no cleared DA quantity covers {sim_time}")
        remaining = entry.end - sim_time
        length = remaining if control_interval is None else min(control_interval, remaining)
        flexibility = self.update(sim_time, MarketHorizon(sim_time, length, 1), forecasts)
        interval = flexibility.intervals[0]
        return self.apply_cleared_quantity(interval, self.dispatch_target(entry.cleared_kw, interval), apply=apply)

    def dispatch_target(self, cleared_kw: float, interval: IntervalFlexibility) -> float:
        """Quantity dispatch_da() applies for a cleared DA quantity, given the
        interval redefined from fresh state. Override to protect a device
        requirement the DA plan may no longer meet."""
        return cleared_kw

    def apply_cleared_quantity(self, interval: IntervalFlexibility, cleared_kw: float,
                               apply: bool = True) -> CmdT:
        """Converts a cleared quantity into a command and (optionally) writes
        it. Intervals with no flexibility get the customer command."""
        if interval.is_transactive():
            command = self.controller.command(interval, cleared_kw)
        else:
            command = self.controller.customer_command(interval, cleared_kw)
            if abs(cleared_kw - interval.q_baseline_kw) > 1e-6:
                logger.warning("%s: cleared %.3f kW in a non-transactive interval (baseline %.3f kW); "
                               "leaving the device to the customer", self.name, cleared_kw, interval.q_baseline_kw)
        return self._send(command, apply)

    def release(self, apply: bool = True) -> CmdT:
        """Returns the device to the customer for the latest flexibility
        interval (e.g. when leaving the market)."""
        if self.flexibility is None:
            raise RuntimeError(f"{self.name}: define_flexibility() must be called before release()")
        return self._send(self.controller.customer_command(self.flexibility.intervals[0]), apply)

    def cleared_quantity(self, price: float, interval: int = 0) -> float:
        """Average power the customer accepts at a cleared price for the
        bidder's latest bids [kW]."""
        return self._require_bidder().cleared_quantity(price, interval)

    # ---- helpers -----------------------------------------------------------
    def _send(self, command: CmdT, apply: bool) -> CmdT:
        if apply:
            if self.actuator is None:
                raise RuntimeError(f"{self.name}: no actuator configured; pass apply=False to only "
                                   f"compute the command")
            self.actuator.apply(command)
        self.last_command = command
        return command

    def _require_bidder(self) -> bidding.PreferenceBidder:
        if self.bidder is None:
            raise RuntimeError(f"{self.name}: no bidder configured")
        return self.bidder

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.name!r})"
