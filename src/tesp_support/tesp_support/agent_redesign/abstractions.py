# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: abstractions.py
"""Shared building blocks for the redesigned device agents.

Every device agent does the same things in the same order::

    Observer          -> observation          Observe
    FlexibilityModel  -> DeviceFlexibility    Define Flexibility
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
- ``FlexibilityEnvelope``: multi-period flexibility (a linear state model
  with power and output limits) for day-ahead planning, from
  ``FlexibilityModel.define_envelope``. ``planner.Planner`` plans over it.
- ``DeviceAgent``: a concrete agent that composes those parts and runs the
  market cycle (bid, clear, dispatch, release).

A new device needs an observation type, a definition, an
``IntervalFlexibility`` dataclass, a ``FlexibilityModel`` (with
``define_envelope`` to use a planner), a ``Controller`` with its command
type, and observers/actuators. ``hvac_agent_stub.py`` and
``ev_agent_stub.py`` are the worked examples.
"""
from __future__ import annotations

import datetime as dt
import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar

import numpy as np

from tesp_support.agent_redesign import bid_formulation as bidding

if TYPE_CHECKING:
    from tesp_support.agent_redesign.planner import DevicePlan, Planner

__all__ = [
    "ObservationMode", "MarketHorizon", "ClearedInterval", "AmenityPoint",
    "GridLABDConnection", "GridLABDWriter", "DeviceObservation",
    "StepForecast", "WeatherPoint", "WeatherForecast", "ForecastBundle",
    "Observer", "Actuator", "scaled_definition",
    "AmenityMetric", "resolve_amenity_metric",
    "IntervalFlexibility", "DeviceFlexibility", "PowerCut", "FlexibilityEnvelope",
    "FlexibilityModel", "Controller",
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
# Observe (and the actuator, the agent's only write point)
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
# Define flexibility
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
    """Flexibility of a device over a market horizon."""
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


@dataclass(frozen=True)
class PowerCut:
    """State-dependent power limit for one interval: ``q_t <= c + d @ x_t``,
    with x_t the state at the start of the interval (e.g. an EV's charge
    taper: the fuller the battery, the less it can take)."""
    interval: int
    c: float
    d: np.ndarray


@dataclass
class FlexibilityEnvelope:
    """Everything a device can do over a market horizon (multi-period flexibility).

    Interval t (0..T-1) has average power q_t [kW, consumption positive]. The
    device's state x (n components: indoor air and mass temperature, stored
    energy, ...) evolves linearly from x_0 = x0::

        x_{t+1} = A[t] @ x_t + B[t] * q_t + w[t]

    Requirements are expressed on the output y_t = C @ x_{t+1}, the state at
    the end of interval t (indoor temperature, stored energy)::

        q_lo[t]    <= q_t <= q_hi[t]          power limits
        hard_lo[t] <= y_t <= hard_hi[t]       physical limits (e.g. battery full)
        soft_lo[t] <= y_t <= soft_hi[t]       customer requirements (comfort band,
                                              departure target)
        q_t <= c + d @ x_t                    state-dependent limits (power_cuts)

    Unlike per-interval flexibility, the envelope couples the intervals: what
    a device can do in interval t depends on what it did before. Any schedule
    q that satisfies the constraints is feasible for the device, so planners,
    bidders and aggregators can all work from it.

    Attributes:
        horizon: Market intervals.
        x0: State at the start of the horizon, shape (n,).
        A, B, w: Dynamics, shapes (T, n, n), (T, n), (T, n).
        C: Output weights, shape (n,).
        q_lo, q_hi: Power limits [kW], shape (T,).
        q_base: Baseline (no price consideration) [kW], shape (T,).
        q_capacity: Rated power [kW], shape (T,); normalizes power in planning.
        hard_lo, hard_hi, soft_lo, soft_hi: Output limits, shape (T,); +-inf
            where there is none.
        y_ref: Output the customer prefers (the setpoint, or the output under
            uncontrolled operation), shape (T,); nan where there is no preference.
        y_scale: Normalization of output deviations (comfort band width,
            battery capacity), shape (T,).
        price_weight: Weight of price against comfort in planning (the
            customer's slider; 0 ignores price).
        output_name, output_unit: What y is.
        power_cuts: State-dependent power limits.
    """
    horizon: MarketHorizon
    x0: np.ndarray
    A: np.ndarray
    B: np.ndarray
    w: np.ndarray
    C: np.ndarray
    q_lo: np.ndarray
    q_hi: np.ndarray
    q_base: np.ndarray
    q_capacity: np.ndarray
    hard_lo: np.ndarray
    hard_hi: np.ndarray
    soft_lo: np.ndarray
    soft_hi: np.ndarray
    y_ref: np.ndarray
    y_scale: np.ndarray
    price_weight: float
    output_name: str = ""
    output_unit: str = ""
    power_cuts: list[PowerCut] = field(default_factory=list)

    def __post_init__(self):
        T = self.horizon.n_intervals
        self.x0 = np.atleast_1d(np.asarray(self.x0, dtype=float))
        n = len(self.x0)
        self.A = np.asarray(self.A, dtype=float).reshape(T, n, n)
        self.B = np.asarray(self.B, dtype=float).reshape(T, n)
        self.w = np.asarray(self.w, dtype=float).reshape(T, n)
        self.C = np.asarray(self.C, dtype=float).reshape(n)
        for name in ("q_lo", "q_hi", "q_base", "q_capacity", "hard_lo", "hard_hi",
                     "soft_lo", "soft_hi", "y_ref", "y_scale"):
            value = np.broadcast_to(np.asarray(getattr(self, name), dtype=float), (T,)).copy()
            setattr(self, name, value)
        if np.any(self.q_lo > self.q_hi + 1e-9):
            raise ValueError("q_lo must not exceed q_hi")
        if np.any(self.y_scale <= 0.0):
            raise ValueError("y_scale must be positive")
        self._affine: tuple | None = None

    @property
    def n_intervals(self) -> int:
        return self.horizon.n_intervals

    @property
    def dt_h(self) -> np.ndarray:
        """Interval lengths [h]."""
        return np.array([(t1 - t0).total_seconds() / 3600.0 for t0, t1 in self.horizon.intervals()])

    def simulate(self, q: Sequence[float]) -> np.ndarray:
        """States at every interval boundary for a schedule, shape (T + 1, n)."""
        q = np.asarray(q, dtype=float)
        x = np.empty((self.n_intervals + 1, len(self.x0)))
        x[0] = self.x0
        for t in range(self.n_intervals):
            x[t + 1] = self.A[t] @ x[t] + self.B[t] * q[t] + self.w[t]
        return x

    def outputs(self, q: Sequence[float]) -> np.ndarray:
        """Output at the end of every interval for a schedule, shape (T,)."""
        return self.simulate(q)[1:] @ self.C

    def affine(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """The outputs and states as affine functions of the schedule:
        ``y = y0 + G @ q`` and ``x_t = X0[t] + H[t] @ q`` (state at the start
        of interval t). Returns (y0, G, X0, H) with shapes (T,), (T, T),
        (T, n), (T, T, n)."""
        if self._affine is None:
            T = self.n_intervals
            free = self.simulate(np.zeros(T))
            responses = np.stack([self.simulate(np.eye(T)[s]) - free for s in range(T)], axis=1)  # (T+1, T, n)
            y0, G = free[1:] @ self.C, responses[1:] @ self.C
            self._affine = (y0, G, free[:-1], responses[:-1])
        return self._affine

    def constraints(self, soft: bool = True) -> tuple[np.ndarray, np.ndarray]:
        """The output limits and power cuts as linear constraints ``M @ q <= b``
        (power limits excluded). Soft requirements are included if ``soft``."""
        y0, G, X0, H = self.affine()
        rows, rhs = [], []
        bounds = [(self.hard_lo, self.hard_hi)] + ([(self.soft_lo, self.soft_hi)] if soft else [])
        for lo, hi in bounds:
            for t in range(self.n_intervals):
                if np.isfinite(hi[t]):
                    rows.append(G[t])
                    rhs.append(hi[t] - y0[t])
                if np.isfinite(lo[t]):
                    rows.append(-G[t])
                    rhs.append(y0[t] - lo[t])
        for cut in self.power_cuts:
            t, d = cut.interval, np.asarray(cut.d, dtype=float)
            row = -(H[t] @ d)
            row[t] += 1.0
            rows.append(row)
            rhs.append(cut.c + X0[t] @ d)
        if not rows:
            return np.zeros((0, self.n_intervals)), np.zeros(0)
        return np.array(rows), np.array(rhs)

    def worst_case(self, M: np.ndarray, lo: Sequence[float], hi: Sequence[float]) -> np.ndarray:
        """Largest value of each row of ``M @ q`` over the box lo <= q <= hi."""
        lo, hi = np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)
        return np.maximum(M, 0.0) @ hi - np.maximum(-M, 0.0) @ lo

    def box_is_feasible(self, lo: Sequence[float], hi: Sequence[float], soft: bool = True,
                        tol: float = 1e-6) -> bool:
        """Whether every schedule with lo <= q <= hi meets the constraints."""
        M, b = self.constraints(soft)
        return bool(np.all(np.asarray(lo) >= self.q_lo - tol) and np.all(np.asarray(hi) <= self.q_hi + tol)
                    and np.all(self.worst_case(M, lo, hi) <= b + tol * (1.0 + np.abs(b))))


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

    def define_envelope(self, flexibility: FlexT, definition: DefT,
                        forecasts: ForecastBundle) -> FlexibilityEnvelope:
        """The multi-period envelope over the same horizon as ``flexibility``
        (from define_flexibility), for planning. Devices without one can't use
        a Planner."""
        raise NotImplementedError(f"{type(self).__name__} doesn't define a flexibility envelope")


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
    """Device agent: Observe, Define Flexibility, and control.

    Composes the device's parts:

    - ``observer``: device state.
    - ``flexibility_model``: flexibility over a market horizon.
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

    Day-ahead planning: with a ``planner`` (``planner.Planner``), DA bids come
    from the device's FlexibilityEnvelope instead of the per-interval
    flexibility. The planner chooses a schedule against the price forecast and
    a jointly feasible box around it; each hour's bid passes through (forecast
    price, planned quantity) and stays within the box. RT bids then anchor on
    the plan's quantity for the current hour (clamped to the RT range) instead
    of the baseline, so real time doesn't undo the plan (e.g. pre-cooling).
    Without a planner, bids use the per-interval flexibility, whose hours
    aren't jointly feasible.

    Args:
        name: Agent name (the market participant id).
        definition: Fixed device definition.
        observer: Source of device state.
        flexibility_model: Defines flexibility from observations.
        controller: Turns cleared quantities into commands.
        bidder: Required for bidding.
        actuator: Required to apply commands (see above for the default).
        forecasts: Default forecasts.
        planner: Plans DA bids over the envelope (see above).

    Attributes:
        da_envelope, da_plan: Latest DA envelope and plan (with a planner).
    """

    def __init__(self,
                 name: str,
                 definition: DefT,
                 observer: Observer[ObsT],
                 flexibility_model: FlexibilityModel[ObsT, DefT, FlexT],
                 controller: Controller[Any, CmdT],
                 bidder: bidding.PreferenceBidder | None = None,
                 actuator: Actuator[CmdT] | None = None,
                 forecasts: ForecastBundle | None = None,
                 planner: Planner | None = None):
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
        self.planner = planner

        self.observation: ObsT | None = None
        self.flexibility: FlexT | None = None   # latest, any horizon
        self.da_flexibility: FlexT | None = None
        self.da_envelope: FlexibilityEnvelope | None = None
        self.da_plan: DevicePlan | None = None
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
        hour. Does not change the cleared DA schedule. With a planner, the
        bids come from the plan over the envelope (see the class notes)."""
        flexibility = self.update(sim_time, MarketHorizon.day_ahead(sim_time, hours), forecasts)
        self.da_flexibility = flexibility
        if self.planner is None:
            market, reference_prices = flexibility.market_flexibility(), None
        else:
            if len(price_forecast) != hours:
                raise ValueError(f"{self.name}: {len(price_forecast)} forecast prices for {hours} DA hours")
            self.da_envelope = self.flexibility_model.define_envelope(
                flexibility, self.definition, forecasts or self.forecasts)
            self.da_plan = self.planner.plan(self.da_envelope, price_forecast)
            market, reference_prices = self.da_plan.market_flexibility(), list(price_forecast)
        self.da_bids = self._require_bidder().bid_da(market, price_forecast, reference_prices=reference_prices)
        return self.da_bids

    def formulate_bid_rt(self,
                         sim_time: dt.datetime,
                         minutes: int = 5,
                         price_forecast: Sequence[float] | None = None,
                         forecasts: ForecastBundle | None = None) -> bidding.Bid:
        """Tasks 1-2 over one real-time interval, then the bidder. With a DA
        plan covering sim_time, the bid anchors on the planned quantity."""
        flexibility = self.update(sim_time, MarketHorizon.real_time(sim_time, minutes), forecasts)
        self.rt_flexibility = flexibility
        market = flexibility.market_flexibility()[0]
        planned = self.da_plan.quantity_at(sim_time) if self.da_plan is not None else None
        if planned is not None and market.transactive:
            market = replace(market, q_base=market.clamp(planned))
        self.rt_bid = self._require_bidder().bid_rt(market, price_forecast)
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
