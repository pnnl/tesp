# Mapping
# Side-by-side of the agent_redesign abstractions and the curve_and_agent
# abstractions they correspond to (see abstractions_vs_curve_and_agent.md).
#
# Layout: each agent_redesign definition is copied as it is in agent_redesign,
# followed by an indented block with
#   - the relation (Adapted, Replaced, Superseded, New) and the curve_and_agent file,
#   - what changed, from the tables in abstractions_vs_curve_and_agent.md,
#   - the curve_and_agent definition, copied as it is in curve_and_agent.
# Large concrete classes are shown with signatures and docstrings only ("...").
#
# For reading only: this file is not meant to import or run, and the copies go
# stale when either package changes.

# agent_redesign imports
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

# planner.py imports
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence
import pyomo.environ as pyo

# dso.py imports
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol
from tesp_support.agent_redesign.do import CapacityCheck, DistributionOwner
from tesp_support.agent_redesign.lse import LoadServingEntity, TrialClearing, WholesaleBid
from tesp_support.agent_redesign.mo import ClearingResult, DemandCurve, MarketOperator, SupplyCurve

# preference_curve.py imports
import math
from typing import Any, Dict, List, Optional, Protocol, Sequence

# bid_formulation.py imports
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple
from . import preference_curve as pc

# mo.py imports
from enum import IntEnum
from typing import Callable, Dict, List, Optional, Sequence

# lse.py imports
import json
from dataclasses import dataclass, asdict
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from tesp_support.agent_redesign.mo import ClearingType, DemandCurve, SupplyCurve, clear_curves
from tesp_support.agent_redesign.do import DistributionOwner

logger = logging.getLogger(__name__)
ObsT = TypeVar("ObsT")
DefT = TypeVar("DefT")
CmdT = TypeVar("CmdT")
IntT = TypeVar("IntT", bound="IntervalFlexibility")
FlexT = TypeVar("FlexT", bound="DeviceFlexibility")


# ============================================================================
# abstractions.py: shared types
# ============================================================================


class ObservationMode(Enum):
    GRIDLABD = "gridlabd"
    PHYSICS_STUB = "physics_stub"
    STATISTICAL_STUB = "statistical_stub"


    # New in agent_redesign (no curve_and_agent equivalent)
    # - Which observer produced an observation: GridLAB-D, the physics stub or a
    #   statistical stub.
    # - curve_and_agent states carry a DeviceType instead
    #   (AbstractDeviceState.device_type).
    #
    # TDH: 
    #   - I assume we would support adding other enumerations?
    #   - I think of this as more binary: we have an external model that is defining the physical reality or we are using the internal model to represent that reality. Is there value in noting in code which specific implementation was used?
    # JK: later on, this is likely to be more like a config assignment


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


    # New in agent_redesign (no curve_and_agent equivalent)
    # - The intervals flexibility is defined over (day_ahead, real_time).
    # - curve_and_agent passes interval_duration and planning_horizon as float seconds
    #   (e.g. AbstractDeviceModel.estimate_flexibility, AbstractPlanningOptimizer.solve).


@dataclass(frozen=True)
class ClearedInterval:
    """Day-ahead cleared quantity for one interval."""
    start: dt.datetime
    end: dt.datetime
    cleared_kw: float


    # New in agent_redesign (no curve_and_agent equivalent)
    # - One interval of a cleared DA schedule (DeviceAgent.clear_da).


@dataclass
class AmenityPoint:
    """One power level and its amenity value."""
    q_kw: float
    amenity: float


    # New in agent_redesign (no curve_and_agent equivalent)
    # - One power level and its amenity value: a point of the amenity map the flexibility
    #   output carries.


class GridLABDConnection(Protocol):
    """Co-simulation connection (HELICS, FNCS, or direct API adapter).

    Keys use the TESP "object#property" convention.
    """
    def get_value(self, key: str) -> Any: ...


    # Adapted from the opaque `connection` argument of AbstractSimulatorInterface
    # ../curve_and_agent/abstractions/simulator_interface.py
    # - curve_and_agent: the constructor takes an opaque connection, object_name and
    #   device_type.
    # - agent_redesign: each implementation takes what it needs; GridLAB-D observers and
    #   actuators use these protocols (get_value / set_value with "object#property" keys).

    # excerpt: AbstractSimulatorInterface.__init__
    #
    # TDH:
    #   - Would we expect to write new versions of these kinds of classes for each external simulator used?
    #   - If this is only getting the state of the objects in GLD, I propose we call this "GridLABDReader".
    #   - Is there a reason to split the Reader and Writer into separate classes? We would expect to a single agent to be interacting with a single GLD instance, right?
    # JK: Rename makes sense, and splitting let's someone observe without modifying, if that is useful
    def __init__(
        self,
        connection: Any,
        object_name: str,
        device_type: DeviceType,
    ):
        self._connection = connection
        self._object_name = object_name
        self._device_type = device_type


class GridLABDWriter(Protocol):
    """Co-simulation connection that can write GridLAB-D properties."""
    def set_value(self, key: str, value: Any) -> None: ...


    # Adapted from the opaque `connection` argument of AbstractSimulatorInterface
    # ../curve_and_agent/abstractions/simulator_interface.py
    # - The write side of GridLABDConnection (see above).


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


    # Adapted from AbstractDeviceState
    # ../curve_and_agent/abstractions/device_state.py
    # - Measurements only; configuration moved to device definitions. power_draw ->
    #   power_kw; no device_type; adds timestamp, source, uncertainty.
    # - curve_and_agent: an ABC with abstract properties power_draw and device_type; every
    #   state must inherit it.
    # - agent_redesign: a Protocol; a dataclass satisfies it without inheriting.
    #   HVACObservation.power_kw is a property returning hvac_kw.
    # - curve_and_agent's concrete states (HVACState below) hold measurements and
    #   configuration (UA, capacitances, COPs, rated capacities, deadband, gain
    #   fractions). agent_redesign's observations (HVACObservation, EVObservation) hold
    #   measurements only; fixed parameters are in HVACDefinition / EVDefinition, so a
    #   statistical stub doesn't have to invent UA values.
    # - No device type: the class says what the device is; source records which observer
    #   produced it.
    # 
    # TDH: 
    #   - What is "uncertainty" in the context of observations?
    #   - Separating the device state from its parameters (configuration) seems like a good idea.
    #   - When implemented, how do these class parameter values get filled?
    # JK: important for statistical stub, suggest revisit when that option is explored more


    from abc import ABC, abstractmethod
    from enums_and_constants import DeviceType

    class AbstractDeviceState(ABC):
        """Abstract base for all device state representations.

        A device state is a snapshot of all physical variables that the agent
        needs to observe from the simulator at a single point in time.  Each
        device type defines its own concrete state class (HVACState,
        WaterHeaterState, EVChargerState, BatteryState, and future types
        such as GeneratorState).

        Concrete implementations are plain data containers (typically
        ``@dataclass``).  This ABC requires only that every state can
        report the instantaneous electrical power being consumed or
        produced, since that quantity is needed by every downstream
        function regardless of device type.
        """

        @property
        @abstractmethod
        def power_draw(self) -> float:
            """Current electrical power (kW).

            Sign convention:
                Positive = consuming from grid (load).
                Negative = exporting to grid (generation / battery discharge).

            Returns:
                Instantaneous electrical power in kW.
            """
            ...

        @property
        @abstractmethod
        def device_type(self) -> DeviceType:
            """The type of device this state represents.

            Returns:
                A ``DeviceType`` enum member.
            """
            ...

    from collections.abc import Callable
    from dataclasses import dataclass, field
    from typing import Any
    from .enums_and_constants import (
        CommitmentStatus,
        DeviceType,
        IterationType,
        MarketType,
        ProductType,
    )

    @dataclass
    class HVACState:
        """Current physical state of an HVAC system, read from GridLAB-D.
    
        GridLAB-D Interface:
            All fields are read from the GridLAB-D house/HVAC object properties.
            Specific property names depend on the GridLAB-D model version.
    
        Attributes:
            indoor_air_temp: Current indoor air temperature (°F).
            outdoor_air_temp: Current outdoor air temperature (°F).
                SOURCE: GridLAB-D climate object.
            thermostat_setpoint: Current thermostat setpoint (°F).
            hvac_mode: Current operating mode ('heating', 'cooling', 'off').
            power_draw: Current electrical power consumption (kW).
            hvac_on: Whether the HVAC unit is currently running.
            thermal_mass_temp: Temperature of the building thermal mass (°F).
                Represents the effective temperature of walls, furniture, etc.
            air_mass: Thermal capacitance of the indoor air (Btu/°F).
            thermal_mass: Thermal capacitance of the building mass (Btu/°F).
            UA_envelope: Overall heat transfer coefficient of the building
                envelope (Btu/hr·°F). Determines heat loss/gain rate.
            UA_mass: Heat transfer coefficient between air and thermal mass
                (Btu/hr·°F).
            cooling_COP: Coefficient of performance in cooling mode.
            heating_COP: Coefficient of performance in heating mode.
            rated_cooling_capacity: Maximum cooling output (Btu/hr).
            rated_heating_capacity: Maximum heating output (Btu/hr).
            has_heat_pump: Whether heating is provided by heat pump (True)
                or resistive/gas backup only (False).
            solar_gain: Current solar heat gain into the building (Btu/hr).
                SOURCE: GridLAB-D house object, derived from climate.
            internal_gain: Current internal heat gain from occupants,
                appliances, etc. (Btu/hr).
            humidity: Current relative humidity (fraction 0.0–1.0).
                Used for latent load fraction calculation.
            deadband: Thermostat deadband width (°F). Temperature must
                deviate this far from setpoint before toggling HVAC on/off.
            heating_system_type: Type of heating system ('HEAT_PUMP' or
                'ELECTRIC'). Determines whether heating participates in
                market bidding.
            mass_internal_gain_fraction: Fraction of internal gains
                absorbed by thermal mass (dimensionless, typically 0.5).
            mass_solar_gain_fraction: Fraction of solar gains absorbed
                by thermal mass (dimensionless, typically 0.5).
            solar_heatgain_factor: Product of window area, glazing
                transmittance, and exterior transmission coefficient
                (sq ft, dimensionless combined). Converts incident solar
                flux density to total solar heat gain.
        """
        indoor_air_temp: float = 72.0
        outdoor_air_temp: float = 85.0
        thermostat_setpoint: float = 72.0
        hvac_mode: str = "cooling"
        power_draw: float = 0.0
        hvac_on: bool = False
        thermal_mass_temp: float = 72.0
        air_mass: float = 1500.0
        thermal_mass: float = 5000.0
        UA_envelope: float = 500.0
        UA_mass: float = 1500.0
        cooling_COP: float = 3.5
        heating_COP: float = 3.0
        rated_cooling_capacity: float = 36000.0
        rated_heating_capacity: float = 36000.0
        has_heat_pump: bool = False
        solar_gain: float = 0.0
        internal_gain: float = 0.0
        humidity: float = 0.5
        deadband: float = 2.0
        heating_system_type: str = "HEAT_PUMP"
        mass_internal_gain_fraction: float = 0.5
        mass_solar_gain_fraction: float = 0.5
        solar_heatgain_factor: float = 40.0




# ============================================================================
# abstractions.py: forecasts
# ============================================================================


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


    # Adapted from AbstractContinuousForecast (and its base AbstractForecast)
    # ../curve_and_agent/abstractions/data_streams.py
    # - curve_and_agent: get_at, get_series, get_expected_at and get_uncertainty_at, one
    #   stream per string id.
    # - agent_redesign: at(time) and mean_over(t0, t1) (time-weighted average over a
    #   market interval). WeatherForecast and HouseForecast (HVAC stub) subclass it.
    # - No uncertainty yet (AbstractUncertaintyModel is not used yet).
    #
    # TDH: What motivated the changes from the curve_and_agent abstractions to the agent_redesign abstractions?
    # 
    # Agent: Market bids need the average over a market interval, which mean_over provides and point lookups don't. 
    # A typed bundle that every agent keeps by default lets the DSO call any agent without knowing which 
    # forecasts it uses. And nothing uses uncertainty yet, so get_uncertainty_at was dropped for now 

    from abc import ABC, abstractmethod
    from typing import Any, Dict, List, Optional, Tuple
    from data_types import ContinuousDataPoint, QuantilePoint, UncertaintyEnvelope
    from enums_and_constants import ForecastParadigm

    class AbstractForecast(ABC):
        """Abstract base for all forward-looking data streams, whether
        continuous-process or event-process.

        Every forecast can report its paradigm, return an expected value at
        a future time, and provide a full uncertainty envelope.
        """

        @property
        @abstractmethod
        def paradigm(self) -> ForecastParadigm:
            """Whether this is a CONTINUOUS, EVENT, or HYBRID forecast.

            Returns:
                ``ForecastParadigm`` enum member.
            """
            ...

        @abstractmethod
        def get_expected_at(self, timestamp: float) -> float:
            """Point estimate (mean) at a future time.

            Args:
                timestamp: Simulation time to query.

            Returns:
                Expected value of the forecasted variable.
            """
            ...

        @abstractmethod
        def get_uncertainty_at(self, timestamp: float) -> UncertaintyEnvelope:
            """Full distributional information at a future time.

            Args:
                timestamp: Simulation time to query.

            Returns:
                ``UncertaintyEnvelope`` with expected value, sigma, and
                quantiles.
            """
            ...

    class AbstractContinuousForecast(AbstractForecast):
        """Abstract base for forecasts of continuously varying quantities
        (temperature, price, irradiance, …).

        Provides a time series of point forecasts with horizon-dependent
        uncertainty envelopes governed by an ``AbstractUncertaintyModel``.
        """

        @property
        def paradigm(self) -> ForecastParadigm:
            return ForecastParadigm.CONTINUOUS

        @abstractmethod
        def update(self, new_series: List[ContinuousDataPoint]) -> None:
            """Replace the forecast series with updated data.

            Args:
                new_series: New forecast data points.
                    EXTERNAL: From weather service, price model, or
                    informational market clear.
            """
            ...

        @abstractmethod
        def get_at(self, timestamp: float) -> ContinuousDataPoint:
            """Interpolate the forecast at a specific time.

            Args:
                timestamp: Simulation time to query.

            Returns:
                ``ContinuousDataPoint`` with value, sigma, and quantiles.
            """
            ...

        @abstractmethod
        def get_series(
            self,
            t_start: float,
            t_end: float,
            resolution: Optional[float] = None,
        ) -> List[ContinuousDataPoint]:
            """Return the forecast series over an interval.

            Args:
                t_start: Start of interval.
                t_end: End of interval.
                resolution: Optional resampling interval (seconds).

            Returns:
                List of ``ContinuousDataPoint`` covering the interval.
            """
            ...


@dataclass
class WeatherPoint:
    outdoor_air_temp: float
    humidity: float
    solar_flux: float


    # Adapted from ContinuousDataPoint (data type)
    # ../curve_and_agent/data_types.py
    # - curve_and_agent: one value per stream per time, with lead time, sigma and
    #   quantiles.
    # - agent_redesign: every weather series at one time; no uncertainty.

    from collections.abc import Callable
    from dataclasses import dataclass, field
    from typing import Any
    from .enums_and_constants import (
        CommitmentStatus,
        DeviceType,
        IterationType,
        MarketType,
        ProductType,
    )

    @dataclass
    class ContinuousDataPoint:
        """A single point in a continuous-process forecast.
    
        Attributes:
            timestamp: Time this point refers to (seconds, simulation time).
            lead_time: How far ahead of current time this point is (seconds).
            value: Point forecast value.
            sigma: Standard deviation from the uncertainty model.
            quantiles: Mapping of quantile level to value. 
                E.g., {0.05: 78.2, 0.50: 83.5, 0.95: 88.8}.
        """
        timestamp: float = 0.0
        lead_time: float = 0.0
        value: float = 0.0
        sigma: float = 0.0
        quantiles: dict[float, float] = field(default_factory=dict)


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


    # Corresponds to the continuous streams registered in AbstractDataStreamManager
    # ../curve_and_agent/abstractions/data_streams.py
    # - curve_and_agent registers one ContinuousForecast per variable
    #   (register_continuous_stream('outdoor_air_temp', ...)).
    # - agent_redesign: one forecast with every weather series, shared by all devices at a
    #   location.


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


    # Partly replaces AbstractDataStreamManager
    # ../curve_and_agent/abstractions/data_streams.py
    # - A typed bundle instead of a string-keyed registry. No uncertainty, no event
    #   forecasts.
    # - curve_and_agent: a registry of continuous streams, event streams, schedules and
    #   constraints by string id, with get_forecast_bundle(t0, t1) -> Dict[str, Any].
    # - agent_redesign: a frozen dataclass with named, typed fields (weather, house) and
    #   require(name). Each agent keeps a default bundle, so the DSO can bid for every
    #   agent without knowing which forecasts it uses.
    # - Schedules: the thermostat schedule becomes the house forecast's setpoints
    #   (HouseForecast.from_schedule); the EV's travel schedule is deterministic
    #   (EVTravelSchedule in the definition).
    # - Constraints (AbstractConstraintStream): see FlexibilityEnvelope below.

    from abc import ABC, abstractmethod
    from typing import Any, Dict, List, Optional, Tuple
    from data_types import ContinuousDataPoint, QuantilePoint, UncertaintyEnvelope
    from enums_and_constants import ForecastParadigm

    class AbstractDataStreamManager(ABC):
        """Abstract base for the central registry and access point for all
        exogenous data streams (forecasts, schedules, constraints).

        All data *content* must be provided by external sources.  The
        manager handles storage, interpolation, and bundled access.
        """

        @abstractmethod
        def register_continuous_stream(
            self,
            stream_id: str,
            forecast: AbstractContinuousForecast,
        ) -> None:
            """Register a continuous-process forecast stream.

            Args:
                stream_id: Unique identifier (e.g., ``'outdoor_air_temp'``).
                forecast: The forecast object.
                    EXTERNAL: Content must be populated from an external source.
            """
            ...

        @abstractmethod
        def register_event_stream(
            self,
            stream_id: str,
            forecast: AbstractEventForecast,
        ) -> None:
            """Register an event-process forecast stream.

            Args:
                stream_id: Unique identifier (e.g., ``'hot_water_draw'``).
                forecast: The forecast object.
                    EXTERNAL: Intensity functions learned from historical data.
            """
            ...

        @abstractmethod
        def register_constraint(
            self,
            stream_id: str,
            constraint: AbstractConstraintStream,
        ) -> None:
            """Register a constraint stream.

            Args:
                stream_id: Unique identifier.
                constraint: The constraint object.
                    EXTERNAL: Values from customer input.
            """
            ...

        @abstractmethod
        def register_schedule(
            self,
            stream_id: str,
            schedule: AbstractContinuousForecast,
        ) -> None:
            """Register a customer schedule stream.

            Args:
                stream_id: Unique identifier.
                schedule: Schedule represented as a low-uncertainty forecast.
                    EXTERNAL: From customer thermostat program, EV app, etc.
            """
            ...

        @abstractmethod
        def update_stream(self, stream_id: str, new_data: Any) -> None:
            """Push new data to an existing stream.

            Args:
                stream_id: Which stream to update.
                new_data: The new data (format depends on stream type).
                    EXTERNAL: Caller provides correctly formatted data.
            """
            ...

        @abstractmethod
        def get_all_constraints(
            self,
            t_start: float,
            t_end: float,
        ) -> List[AbstractConstraintStream]:
            """Get all constraints active over a time interval.

            Args:
                t_start: Start of interval.
                t_end: End of interval.

            Returns:
                List of active constraint streams.
            """
            ...

        @abstractmethod
        def get_forecast_bundle(
            self,
            t_start: float,
            t_end: float,
        ) -> Dict[str, Any]:
            """Package all forecast streams for a time interval.

            Returns:
                Dictionary mapping stream IDs to their data.
            """
            ...




# ============================================================================
# abstractions.py: observe and actuate
# ============================================================================


class Observer(ABC, Generic[ObsT]):
    """Produces observations from some source of device state: GridLAB-D
    (physics-based, full), a physics stub, or a statistical stub."""
    source: ObservationMode

    @abstractmethod
    def observe(self, sim_time: dt.datetime) -> ObsT:
        """Returns the device state at the simulation time."""


    # Adapted (split) from AbstractSimulatorInterface: the read half
    # ../curve_and_agent/abstractions/simulator_interface.py
    # - Read and write are separate, so observers (GridLAB-D, physics stub, statistical
    #   stub) and actuators can be swapped independently. Time is passed in, not read from
    #   the simulator.
    # - curve_and_agent: one class with read_device_state(), write_device_command(command)
    #   -> bool and read_simulation_time().
    # - agent_redesign: Observer.observe(sim_time) and Actuator.apply(command), generic in
    #   the observation and command types. The caller passes the time in; the DSO (or a
    #   script) owns the clock.
    # - curve_and_agent's GridLABDInterface (below) is a stub raising NotImplementedError;
    #   the concrete simulators/gridlabd_interface.py divides hvac_load (already kW) by
    #   1000, derives the mode from power_state (only ON/OFF) and reads capacitances under
    #   the wrong property names. agent_redesign implements GridLABDHVACObserver,
    #   GridLABDHVACActuator, GridLABDEVObserver and GridLABDEVActuator.
    # - Kept: one read point and one write point per agent. Changed: a physics stub is
    #   both observer and actuator, and an observer can be swapped without touching the
    #   actuator.

    from abc import ABC, abstractmethod
    from typing import Any
    from abstractions.device_state import AbstractDeviceState
    from data_types import DeviceCommand
    from enums_and_constants import DeviceType

    class AbstractSimulatorInterface(ABC):
        """Abstract base for the boundary between the agent and the physics
        simulator that represents "reality."

        In the reference implementation the simulator is GridLAB-D, but
        this ABC allows substitution of any simulator (e.g., a
        transmission-level tool for bulk generators, a hardware-in-the-loop
        testbed, or a lightweight analytical model for unit testing).

        **Only two operations cross this boundary:**
            * **read** — observe the current device state (F1).
            * **write** — actuate a control command on the device (F9).

        No other module in the agent should read from or write to the
        simulator directly.

        Args:
            connection: Opaque handle to the simulator.
                EXTERNAL: Provided by the simulation harness.
            object_name: Identifier of the simulated object.
                EXTERNAL: Must match the simulator model.
            device_type: The kind of device being managed.
        """

        def __init__(
            self,
            connection: Any,
            object_name: str,
            device_type: DeviceType,
        ):
            self._connection = connection
            self._object_name = object_name
            self._device_type = device_type

        # -- F1: State Observation -----------------------------------------------

        @abstractmethod
        def read_device_state(self) -> AbstractDeviceState:
            """Read the current physical state of the device from the simulator.

            This is the **only** read path into the simulator.  All downstream
            agent functions receive device state through the return value of
            this method.

            Returns:
                A concrete ``AbstractDeviceState`` subclass populated from
                the simulator's current object properties.
            """
            ...
        
        # -- F9: Control Actuation -----------------------------------------------

        @abstractmethod
        def write_device_command(self, command: DeviceCommand) -> bool:
            """Write a control command to the device in the simulator.

            This is the **only** write path into the simulator.  Only the
            ``CommandArbiter`` should call this method; no individual market
            handler actuates directly.

            Args:
                command: The device-specific control command.
                    INTERNAL: Produced by the Command Arbiter after dispatch
                    optimization.

            Returns:
                ``True`` if the write was acknowledged by the simulator.
            """
            ...

        # -- Time ----------------------------------------------------------------

        @abstractmethod
        def read_simulation_time(self) -> float:
            """Read the current simulation clock.

            Returns:
                Current simulation time in seconds since the simulation epoch.
            """
            ...

    class GridLABDInterface(AbstractSimulatorInterface):
        """Concrete GridLAB-D simulator interface.

        Implements AbstractSimulatorInterface for the GridLAB-D distribution
        system simulator via FNCS, HELICS, or direct Python API.
        """

        def read_device_state(self) -> AbstractDeviceState:
            """Read from GridLAB-D object properties.

            Dispatches internally to device-type-specific read logic.

            GridLAB-D Properties Read (varies by device_type):
                HVAC: air_temperature, outdoor_temperature, cooling_setpoint,
                      heating_setpoint, system_mode, hvac_power, mass_temperature,
                      Ua, Hm, Ca, Cm, cooling_COP, heating_COP,
                      design_cooling_capacity, design_heating_capacity,
                      solar_heatgain, internal_heatgain
                WH:   temperature, Tset, is_waterheater_on, waterheater_power,
                      tank_volume, tank_UA, heating_element_capacity,
                      inlet_water_temperature, water_demand
                EV:   battery_SOC, charge_rate, battery_capacity,
                      max_charge_rate, charger_efficiency, vehicle_connected
                Batt: state_of_charge, battery_capacity, rated_power,
                      round_trip_efficiency, (inverter) power_out
            """
            raise NotImplementedError

        def write_device_command(self, command: DeviceCommand) -> bool:
            """Write to GridLAB-D object properties.

            GridLAB-D Properties Written (varies by device_type):
                HVAC: cooling_setpoint, heating_setpoint
                WH:   Tset (or re_override ON/OFF)
                EV:   charge_rate (or charger_state ON/OFF)
                Batt: (inverter) power_out
            """
            raise NotImplementedError

        def read_simulation_time(self) -> float:
            raise NotImplementedError


class Actuator(ABC, Generic[CmdT]):
    """Writes a controller's command to a device."""

    @abstractmethod
    def apply(self, command: CmdT) -> None:
        """Writes the command to the device."""


    # Adapted (split) from AbstractSimulatorInterface: the write half
    # ../curve_and_agent/abstractions/simulator_interface.py
    # - write_device_command(command) -> bool (acknowledged) becomes apply(command) ->
    #   None, typed by the device's command (HVACSetpointCommand, EVChargeCommand).
    # - The full curve_and_agent class is under Observer above.

    # excerpt: AbstractSimulatorInterface.write_device_command
    @abstractmethod
    def write_device_command(self, command: DeviceCommand) -> bool:
        """Write a control command to the device in the simulator.

        This is the **only** write path into the simulator.  Only the
        ``CommandArbiter`` should call this method; no individual market
        handler actuates directly.

        Args:
            command: The device-specific control command.
                INTERNAL: Produced by the Command Arbiter after dispatch
                optimization.

        Returns:
            ``True`` if the write was acknowledged by the simulator.
        """
        ...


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


    # New in agent_redesign (no curve_and_agent equivalent)
    # - Lets a physics stub differ from the agent's model (e.g. {"UA": 1.1}); both stubs
    #   had copies of this code.




# ============================================================================
# abstractions.py: define flexibility
# ============================================================================


class AmenityMetric(ABC):
    """Base for amenity metrics: what the customer gets at a power level
    (comfort, state of charge at departure, ...).

    Each device module subclasses this with abstract methods that take that
    device's state; this base only names the metric.
    """
    name: str = ""
    unit: str = ""


    # New in agent_redesign; takes over the amenity cost from AbstractPreferenceCurve.get_amenity_cost
    # ../curve_and_agent/abstractions/preference_curve.py
    # - Pluggable amenity metrics per device (HVAC end-of-interval deviation or degree-
    #   minutes; EV departure SoC or energy buffer). The flexibility output carries an
    #   amenity map.
    # - curve_and_agent: the amenity cost is a method of the preference curve, in $ per
    #   timestep. agent_redesign: each device defines what amenity means, and the planner
    #   prices the comfort deviation.

    # excerpt: AbstractPreferenceCurve.get_amenity_cost
    @abstractmethod
    def get_amenity_cost(
        self,
        Q_actual: float,
        Q_preferred: float,
    ) -> float:
        """Compute the amenity (or opportunity) cost of deviating from the
        preferred operating point.

        For demand-side devices this represents comfort degradation.
        For generators this may represent wear, efficiency loss, or
        opportunity cost of not running at the economic optimum.

        Args:
            Q_actual: Actual operating point (kW).
            Q_preferred: Preferred (amenity-tracking) operating point (kW).
                INTERNAL: From ``FlexibilityEnvelope.Q_baseline``.

        Returns:
            Cost in $/timestep.
        """
        ...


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


    # New in agent_redesign (no curve_and_agent equivalent)
    # - Looks up a device's amenity metric by name, or accepts an instance.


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


    # Adapted from FlexibilityEnvelope (data type)
    # ../curve_and_agent/data_types.py
    # - NAME CLASH: curve_and_agent's FlexibilityEnvelope is one interval's flexibility,
    #   which is this class; agent_redesign's FlexibilityEnvelope (below) is the multi-
    #   period flexibility over a horizon.
    # - Q_min, Q_max, Q_baseline -> q_min_kw, q_max_kw, q_baseline_kw.
    # - Q_min_p50, Q_min_p90, Q_min_p99: not yet; add when the statistical stubs supply
    #   uncertainty.
    # - interval_start, interval_end (float seconds) -> start, end (datetime).
    # - Added: q_capacity_kw, amenity_map (power -> amenity), baseline_amenity,
    #   is_transactive(), amenity_at(), market_flexibility() -> bidding.Flexibility.
    # - An ABC that device dataclasses subclass, not one shared dataclass, so each device
    #   carries what its controller needs (HVAC: mode, comfort band, the response for
    #   control; EV: plugged-in hours, departure target).

    from collections.abc import Callable
    from dataclasses import dataclass, field
    from typing import Any
    from .enums_and_constants import (
        CommitmentStatus,
        DeviceType,
        IterationType,
        MarketType,
        ProductType,
    )

    @dataclass
    class FlexibilityEnvelope:
        """Feasible operating range for a device over a time interval.
    
        Attributes:
            Q_min: Minimum feasible power consumption (kW).
                For loads, this is the power if the device is off or at
                minimum operating point. For batteries, may be negative
                (discharge).
            Q_max: Maximum feasible power consumption (kW).
            Q_baseline: Power consumption if tracking customer amenity
                setpoint with no price consideration (kW).
            Q_min_p50: Minimum power with 50% confidence of maintaining
                amenity constraints. Used for aggressive bidding.
            Q_min_p90: Minimum power with 90% confidence. Balanced.
            Q_min_p99: Minimum power with 99% confidence. Conservative.
            interval_start: Start time of the interval this envelope covers.
            interval_end: End time of the interval.
        """
        Q_min: float = 0.0
        Q_max: float = 5.0
        Q_baseline: float = 3.0
        Q_min_p50: float = 0.0
        Q_min_p90: float = 0.5
        Q_min_p99: float = 1.0
        interval_start: float = 0.0
        interval_end: float = 300.0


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


    # Adapted from FlexibilityEnvelope (data type), over a horizon
    # ../curve_and_agent/data_types.py
    # - curve_and_agent estimates one FlexibilityEnvelope per interval and has no
    #   container for a horizon (see IntervalFlexibility above).
    # - agent_redesign: one IntervalFlexibility per market interval (48 for DA, 1 for RT),
    #   with the observation and the amenity metric.


@dataclass(frozen=True)
class PowerCut:
    """State-dependent power limit for one interval: ``q_t <= c + d @ x_t``,
    with x_t the state at the start of the interval (e.g. an EV's charge
    taper: the fuller the battery, the less it can take)."""
    interval: int
    c: float
    d: np.ndarray


    # New in agent_redesign (no curve_and_agent equivalent)
    # - A state-dependent power limit in the envelope, e.g. the EV charge-curve taper: q_t
    #   <= c + d @ x_t.
    # - In curve_and_agent the BMS taper is inside EVChargerModel.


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


    # New in agent_redesign (multi-period flexibility); replaces AbstractConstraintStream
    # ../curve_and_agent/abstractions/data_streams.py
    # - NAME CLASH: not curve_and_agent's FlexibilityEnvelope (one interval; see
    #   IntervalFlexibility above).
    # - Multi-period flexibility: x_{t+1} = A x_t + B q_t + w, with power limits, hard
    #   physical limits, soft customer requirements on an output y = C x, and state-
    #   dependent power limits. Built by FlexibilityModel.define_envelope; any planner,
    #   bidder or aggregator can work from it.
    # - Constraints are part of the device model (comfort band from the slider, departure
    #   target) and appear here as the envelope's limits, not as separate constraint
    #   streams.

    from abc import ABC, abstractmethod
    from typing import Any, Dict, List, Optional, Tuple
    from data_types import ContinuousDataPoint, QuantilePoint, UncertaintyEnvelope
    from enums_and_constants import ForecastParadigm

    class AbstractConstraintStream(ABC):
        """Abstract base for hard constraints the agent must not violate.

        Constraints may be continuous (all times) or deadline-based
        (by a specific time).

        Args:
            constraint_id: Unique identifier.
            variable: What variable is constrained (e.g., ``'soc'``).
            constraint_type: ``'minimum'``, ``'maximum'``, ``'equality'``,
                or ``'by_time'``.
        """

        def __init__(
            self,
            constraint_id: str,
            variable: str,
            constraint_type: str,
        ):
            self._constraint_id = constraint_id
            self._variable = variable
            self._constraint_type = constraint_type

        @abstractmethod
        def is_feasible(self, value_at_time: float, timestamp: float) -> bool:
            """Check whether a value satisfies this constraint at a given time.

            Args:
                value_at_time: Current or projected variable value.
                timestamp: Simulation time.

            Returns:
                ``True`` if the constraint is satisfied.
            """
            ...

        @abstractmethod
        def feasibility_margin(
            self,
            value_at_time: float,
            timestamp: float,
        ) -> float:
            """How much slack exists.

            Args:
                value_at_time: Current or projected value.
                timestamp: Simulation time.

            Returns:
                Positive = feasible with room.  Negative = violated.
            """
            ...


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


    # Adapted (split) from AbstractDeviceModel: the flexibility half
    # ../curve_and_agent/abstractions/device_model.py
    # - estimate_flexibility(state, forecasts: Dict, constraints: List, interval_duration)
    #   -> one interval's FlexibilityEnvelope becomes define_flexibility(observation,
    #   definition, horizon, forecasts) -> DeviceFlexibility, one IntervalFlexibility per
    #   market interval.
    # - Added: define_envelope(flexibility, definition, forecasts) -> the multi-period
    #   FlexibilityEnvelope for planning; it defaults to NotImplementedError, so devices
    #   without one still work without a planner.
    # - Constraints are part of the definition and the envelope's limits, not a separate
    #   list argument.
    # - The control half (translate_power_to_command) is Controller below; no device_type
    #   property.

    from abc import ABC, abstractmethod
    from typing import Any, Dict, List
    from abstractions.device_state import AbstractDeviceState
    from data_types import DeviceCommand, FlexibilityEnvelope
    from enums_and_constants import DeviceType

    class AbstractDeviceModel(ABC):
        """Abstract base for the agent's internal physics model of a device.

        The device model is the agent's *belief* about how the device
        responds to control actions and exogenous conditions.  It need not
        be high fidelity — the ground truth lives in the simulator.

        Every device model must support two core operations:

        1. **Flexibility estimation (F2):** Given the current state and
           forecasts, compute the feasible power range and the baseline
           (amenity-tracking) operating point for an upcoming market
           interval.

        2. **Control translation (F8):** Given a target power from the
           dispatch optimizer, compute the device-specific control command
           (setpoint, charge rate, etc.) that achieves approximately that
           power.

        Concrete subclasses add device-specific prediction methods (e.g.,
        ``predict_temperature`` for HVAC, ``predict_soc`` for EV/battery).
        """

        @property
        @abstractmethod
        def device_type(self) -> DeviceType:
            """The device type this model represents.

            Returns:
                A ``DeviceType`` enum member.
            """
            ...

    # -- F2: Flexibility Estimation ------------------------------------------

        @abstractmethod
        def estimate_flexibility(
            self,
            state: AbstractDeviceState,
            forecasts: Dict[str, Any],
            constraints: List[Any],
            interval_duration: float,
        ) -> FlexibilityEnvelope:
            """Estimate the feasible operating range for an upcoming interval.

            Args:
                state: Current device state from the simulator (F1 output).
                    INTERNAL: From ``AbstractSimulatorInterface.read_device_state()``.
                forecasts: Relevant forecast data keyed by stream ID.
                    INTERNAL: From ``AbstractDataStreamManager.get_forecast_bundle()``.
                    Content varies by device type (weather for HVAC, draws
                    for water heater, prices for battery, etc.).
                constraints: Active constraints for this interval.
                    INTERNAL: From ``AbstractDataStreamManager.get_all_constraints()``.
                    EXTERNAL origin: Customer input, building codes, BMS limits.
                interval_duration: Length of the market interval in seconds.

            Returns:
                ``FlexibilityEnvelope`` with Q_min, Q_max, Q_baseline, and
                confidence-level variants (p50, p90, p99).
            """
            ...

        # -- F8: Control Translation ---------------------------------------------

        @abstractmethod
        def translate_power_to_command(
            self,
            target_power: float,
            state: AbstractDeviceState,
            interval_duration: float,
        ) -> DeviceCommand:
            """Convert a target power level to a device-specific control command.

            This is the inverse of the flexibility model: given that we want
            the device to consume (or produce) ``target_power`` kW over the
            interval, what control command achieves that?

            Args:
                target_power: Desired electrical power (kW).
                    Positive = consume, negative = produce (batteries/generators).
                    INTERNAL: From dispatch optimizer (F16) or price response (F7).
                state: Current device state.
                    INTERNAL: From F1.
                interval_duration: Market interval length (seconds).

            Returns:
                ``DeviceCommand`` ready to be sent to the simulator via
                ``AbstractSimulatorInterface.write_device_command()``.
            """
            ...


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


    # Adapted (split) from AbstractDeviceModel: the control half (translate_power_to_command)
    # ../curve_and_agent/abstractions/device_model.py
    # - translate_power_to_command(target_power, state, interval_duration) -> a generic
    #   DeviceCommand (setpoint, mode, power target, auxiliary dict) becomes
    #   command(interval, cleared_kw) -> a device-specific command (HVACSetpointCommand,
    #   EVChargeCommand).
    # - It reads the thermal or charging response the flexibility model stored on the
    #   interval, so control uses the same physics as the bid (the review's "separate
    #   control-translation module").
    # - Added: customer_command(interval, cleared_kw=None), the command that leaves the
    #   device to the customer (non-transactive intervals, release()).

    # excerpt: AbstractDeviceModel.translate_power_to_command
    @abstractmethod
    def translate_power_to_command(
        self,
        target_power: float,
        state: AbstractDeviceState,
        interval_duration: float,
    ) -> DeviceCommand:
        """Convert a target power level to a device-specific control command.

        This is the inverse of the flexibility model: given that we want
        the device to consume (or produce) ``target_power`` kW over the
        interval, what control command achieves that?

        Args:
            target_power: Desired electrical power (kW).
                Positive = consume, negative = produce (batteries/generators).
                INTERNAL: From dispatch optimizer (F16) or price response (F7).
            state: Current device state.
                INTERNAL: From F1.
            interval_duration: Market interval length (seconds).

        Returns:
            ``DeviceCommand`` ready to be sent to the simulator via
            ``AbstractSimulatorInterface.write_device_command()``.
        """
        ...

    from collections.abc import Callable
    from dataclasses import dataclass, field
    from typing import Any
    from .enums_and_constants import (
        CommitmentStatus,
        DeviceType,
        IterationType,
        MarketType,
        ProductType,
    )

    @dataclass
    class DeviceCommand:
        """A device-specific control command to be sent to GridLAB-D.
    
        GridLAB-D Interface:
            This structure is translated into GridLAB-D property writes.
            The specific properties depend on the device type.
    
        Attributes:
            device_type: Which kind of device this command targets.
            setpoint: New setpoint value (°F for HVAC/WH, fraction for 
                SOC targets, kW for charge/discharge rates).
            mode: Operating mode to set (e.g., 'cooling', 'heating', 'off').
            power_target: Target power consumption/production (kW).
            auxiliary: Any device-specific additional parameters.
        """
        device_type: DeviceType = DeviceType.HVAC_AC_ONLY
        setpoint: float = 72.0
        mode: str = ""
        power_target: float = 0.0
        auxiliary: dict[str, Any] = field(default_factory=dict)




# ============================================================================
# abstractions.py: agent
# ============================================================================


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


    # Adapted (concrete) from AbstractDeviceAgent
    # ../curve_and_agent/abstractions/device_agent.py
    # - A concrete composition, not an 11-method ABC. No step(): the DSO drives market
    #   timing. Energy markets only.
    # - curve_and_agent: initialize, register_market, spawn_market_cycle,
    #   observe_device_state, estimate_flexibility, generate_preference_curve,
    #   formulate_bid, evaluate_price_response, translate_to_control, log_performance,
    #   reconcile, plus step(current_time).
    # - agent_redesign: composes an observer, a flexibility model, a controller, a bidder,
    #   an actuator, default forecasts and an optional planner. The HVAC and EV agents are
    #   short constructors on top of it.
    # - Constructor (agent_id, device_type, simulator, customer_preference_k,
    #   data_stream_manager) becomes (name, definition, observer, flexibility_model,
    #   controller, bidder, actuator, forecasts, planner). The preference factor k lives
    #   in the bidder's PreferenceParameters; the slider lives in the definition.
    # - The DSO drives the agent through formulate_bid_da/rt and clear_da/rt (dso.py); the
    #   agent has no clock and no market objects. Several markets and products per agent
    #   (register_market, penalty models, a flexibility ledger) become one retail DA and
    #   one RT energy market.
    # - Performance logging and settlement (log_performance, reconcile): not implemented;
    #   the LSE bills from DO meter readings.
    # - Added: the dispatch_target hook (the EV never dispatches below its current Q_min).

    from abc import ABC, abstractmethod
    from typing import Any, Dict, List, Optional
    from abstractions.data_streams import AbstractDataStreamManager
    from abstractions.device_state import AbstractDeviceState
    from abstractions.market_communication import AbstractMarketCommunication
    from abstractions.market_object import AbstractMarketObject
    from abstractions.penalty_model import AbstractPenaltyModel
    from abstractions.preference_curve import AbstractPreferenceCurve
    from abstractions.simulator_interface import AbstractSimulatorInterface
    from data_types import (
        BidCurve,
        DeviceCommand,
        FlexibilityEnvelope,
        FulfillmentRecord,
        MarketTimingParams,
        SettlementRecord,
    )
    from enums_and_constants import DeviceType, MarketType, OperatingMode

    class AbstractDeviceAgent(ABC):
        """Abstract base for the top-level device agent.

        Orchestrates all agent functions and manages the collection of
        ``MarketObject`` instances.  This is the class that the simulation
        harness instantiates and calls ``step()`` on every timestep.

        The ABC defines the interface that any agent — whether managing a
        residential HVAC or a 500 MW combined-cycle plant — must implement.

        Args:
            agent_id: Unique identifier.
            device_type: Type of device managed.
            simulator: Simulator interface (GridLAB-D, transmission tool, etc.).
                EXTERNAL: Provided by simulation harness.
            customer_preference_k: Preference factor (0=amenity, 1=financial).
                EXTERNAL: Customer / operator configuration.
            data_stream_manager: Manager for exogenous data.
                EXTERNAL: Must be populated with forecast data.
        """

        def __init__(
            self,
            agent_id: str,
            device_type: DeviceType,
            simulator: AbstractSimulatorInterface,
            customer_preference_k: float,
            data_stream_manager: AbstractDataStreamManager,
        ):
            self._agent_id = agent_id
            self._device_type = device_type
            self._simulator = simulator
            self._k = customer_preference_k
            self._data_streams = data_stream_manager

        # -- Initialization ------------------------------------------------------

        @abstractmethod
        def initialize(self, device_params: Dict[str, Any]) -> None:
            """Initialize the agent with device parameters and create
            shared components (ledger, arbiter, optimizer, etc.).

            Must be called before the simulation loop starts.

            Args:
                device_params: Device-specific configuration.
                    EXTERNAL: From device specifications.
            """
            ...

        @abstractmethod
        def register_market(
            self,
            market_type: MarketType,
            timing_params: MarketTimingParams,
            operating_mode: OperatingMode,
            penalty_model: AbstractPenaltyModel,
            communication: AbstractMarketCommunication,
            iteration_protocol: str = "mo_signaled",
            n_informational: Optional[int] = None,
        ) -> None:
            """Register participation in a market product.

            Args:
                market_type: Type of market.
                timing_params: Phase timing.
                    EXTERNAL: From MO market rules.
                operating_mode: Bidding, price-responsive, or override.
                    EXTERNAL: Agent configuration.
                penalty_model: Non-delivery penalty structure.
                    EXTERNAL: From MO market rules.
                communication: Communication interface to the MO.
                    EXTERNAL: From simulation harness.
                iteration_protocol: How informational iterations work.
                n_informational: Number of informational iterations (if fixed).
            """
            ...

        @abstractmethod
        def spawn_market_cycle(
            self,
            market_type: MarketType,
            clearing_time: float,
        ) -> str:
            """Create a new ``MarketObject`` for an upcoming cycle.

            Args:
                market_type: Type of market.
                clearing_time: When this cycle clears (simulation time).

            Returns:
                market_id of the new ``MarketObject``.
            """
            ...

        # -- F1: State Observation -----------------------------------------------

        @abstractmethod
        def observe_device_state(self) -> AbstractDeviceState:
            """Read current device state from the simulator.

            Returns:
                Concrete device state.
            """
            ...

        # -- F2: Flexibility Estimation ------------------------------------------

        @abstractmethod
        def estimate_flexibility(
            self,
            state: AbstractDeviceState,
            interval_duration: float,
        ) -> FlexibilityEnvelope:
            """Estimate feasible operating range for the upcoming interval.

            Args:
                state: Current device state from F1.
                interval_duration: Market interval (seconds).

            Returns:
                ``FlexibilityEnvelope``.
            """
            ...

        # -- F3: Preference Curve ------------------------------------------------

        @abstractmethod
        def generate_preference_curve(
            self,
            flexibility: FlexibilityEnvelope,
        ) -> AbstractPreferenceCurve:
            """Generate the customer / operator preference curve.

            Args:
                flexibility: From F2.

            Returns:
                Concrete ``AbstractPreferenceCurve`` subclass.
            """
            ...

        # -- F4: Bid Formulation -------------------------------------------------

        @abstractmethod
        def formulate_bid(
            self,
            market_obj: AbstractMarketObject,
            flexibility: FlexibilityEnvelope,
            preference_curve: AbstractPreferenceCurve,
        ) -> BidCurve:
            """Formulate a bid curve for a specific market.

            Args:
                market_obj: The market being bid into.
                flexibility: Available flexibility.
                preference_curve: Customer preference curve.

            Returns:
                ``BidCurve``.
            """
            ...

        # -- F7: Price Response --------------------------------------------------

        @abstractmethod
        def evaluate_price_response(
            self,
            price: float,
            curve: Any,
        ) -> float:
            """Determine desired operating point from a price signal.

            Args:
                price: Cleared or observed price ($/kWh).
                curve: Bid curve (bidding mode) or preference curve
                    (price-responsive mode).

            Returns:
                Desired power (kW).
            """
            ...

        # -- F8: Control Translation ---------------------------------------------

        @abstractmethod
        def translate_to_control(
            self,
            target_power: float,
            state: AbstractDeviceState,
        ) -> DeviceCommand:
            """Convert target power to device-specific control command.

            Args:
                target_power: Desired power (kW).
                state: Current device state.

            Returns:
                ``DeviceCommand``.
            """
            ...

        # -- F12: Performance Monitoring -----------------------------------------

        @abstractmethod
        def log_performance(
            self,
            market_obj: AbstractMarketObject,
            fulfillment: FulfillmentRecord,
            timestamp: float,
        ) -> None:
            """Log delivery performance for a market.

            Args:
                market_obj: The market being delivered.
                fulfillment: From Command Arbiter.
                timestamp: Current simulation time.
            """
            ...

        # -- F13: Reconciliation -------------------------------------------------

        @abstractmethod
        def reconcile(
            self,
            market_obj: AbstractMarketObject,
        ) -> SettlementRecord:
            """Compute settlement for a completed delivery.

            Args:
                market_obj: The market to reconcile.

            Returns:
                ``SettlementRecord``.
            """
            ...

        # -- F11: Main Loop ------------------------------------------------------

        @abstractmethod
        def step(self, current_time: float) -> None:
            """Execute one simulation timestep.

            This is the main entry point called by the simulation harness
            every timestep.

            Args:
                current_time: Current simulation time.
                    EXTERNAL: From simulation harness.
            """
            ...




# ============================================================================
# planner.py
# ============================================================================


@dataclass
class DevicePlan:
    """A device's day-ahead plan and the jointly feasible box around it.

    Attributes:
        envelope: The envelope planned over.
        prices: Price forecast used [$/kWh].
        q: Planned average power per interval [kW].
        lo, hi: Jointly feasible range around the plan per interval [kW].
        y: Output at the end of each interval under the plan.
        optimal: False if a solve failed and a fallback was used.
    """
    envelope: FlexibilityEnvelope
    prices: np.ndarray
    q: np.ndarray
    lo: np.ndarray
    hi: np.ndarray
    y: np.ndarray
    optimal: bool

    def market_flexibility(self, tol: float = _TOL) -> List[bidding.Flexibility]:
        """One bidding.Flexibility per interval: the box as the range and the
        plan as the anchor quantity (pair it with the forecast price as the
        reference price)."""
        return [bidding.Flexibility(q_min=float(lo), q_max=float(hi), q_base=float(q),
                                    transactive=bool(hi - lo > tol), q_capacity=float(cap),
                                    start=t0, end=t1)
                for (t0, t1), q, lo, hi, cap in zip(self.envelope.horizon.intervals(), self.q, self.lo,
                                                    self.hi, self.envelope.q_capacity)]

    def quantity_at(self, time: dt.datetime) -> Optional[float]:
        """Planned power for the interval containing a time [kW], or None."""
        for (t0, t1), q in zip(self.envelope.horizon.intervals(), self.q):
            if t0 <= time < t1:
                return float(q)
        return None


    # Adapted from PlanningResult (data type)
    # ../curve_and_agent/data_types.py
    # - PlanningResult: per-interval (t0, t1, target Q, target amenity), V_stored, total
    #   cost and revenue, cycles.
    # - DevicePlan: planned q, the jointly feasible box lo/hi, planned outputs y, and
    #   whether it solved. market_flexibility() turns it into bids anchored at (forecast
    #   price, planned quantity).
    # - V_stored (marginal value of stored energy, batteries): not computed; it is the
    #   dual of the envelope's state constraints and could be read from the LP when
    #   batteries are added.

    from collections.abc import Callable
    from dataclasses import dataclass, field
    from typing import Any
    from .enums_and_constants import (
        CommitmentStatus,
        DeviceType,
        IterationType,
        MarketType,
        ProductType,
    )

    @dataclass
    class PlanningResult:
        """Output of the multi-interval planning optimizer.
    
        Attributes:
            intervals: List of (t_start, t_end, target_Q, target_amenity).
            V_stored: For batteries, marginal value of stored energy at
                each interval ($/kWh). Shadow price of SOC constraint.
            total_cost: Expected total cost over planning horizon ($).
            total_revenue: Expected total revenue ($).
            cycles_consumed: For batteries, equivalent full cycles used.
        """
        intervals: list[tuple[float, float, float, float]] = field(
            default_factory=list)
        V_stored: list[float] = field(default_factory=list)
        total_cost: float = 0.0
        total_revenue: float = 0.0
        cycles_consumed: float = 0.0


class Planner:
    """Plans a device's day-ahead schedule over its envelope and the jointly
    feasible box around it (see the module notes).

    Args:
        comfort_gain: Weight of the normalized comfort deviation (DSO+T: 0.1).
            Relative to the price term, comfort weighs comfort_gain / slider.
        violation_penalty: Weight of normalized soft-limit violations; keeps
            the plan inside the comfort band and departure targets when it can.
        flexibility_weight: Value of room around the plan for the market; 0
            plans for the forecast alone.
        solver: Pyomo solver name; defaults to PSST_SOLVER, then "cbc".
        solver_options: Options passed to the solver.
    """

    # (fraction of the power range, value per unit fraction), filled in order
    TIERS = ((0.1, 4.0), (0.2, 2.0), (0.7, 1.0))

    def __init__(self,
                 comfort_gain: float = 0.1,
                 violation_penalty: float = 10.0,
                 flexibility_weight: float = 0.05,
                 solver: Optional[str] = None,
                 solver_options: Optional[Mapping[str, Any]] = None):
        if min(comfort_gain, violation_penalty, flexibility_weight) < 0.0:
            raise ValueError("comfort_gain, violation_penalty and flexibility_weight must be >= 0")
        self.comfort_gain = float(comfort_gain)
        self.violation_penalty = float(violation_penalty)
        self.flexibility_weight = float(flexibility_weight)
        self.solver = solver or os.environ.get("PSST_SOLVER", "cbc")
        self.solver_options: Dict[str, Any] = dict(solver_options or {})

    def plan(self, envelope: FlexibilityEnvelope, prices: Sequence[float]) -> DevicePlan:
        """Plans the window and the jointly feasible box around the plan."""
        p = np.asarray(prices, dtype=float)
        if len(p) != envelope.n_intervals:
            raise ValueError(f"{len(p)} prices for {envelope.n_intervals} intervals")
        solved = self._plan_lp(envelope, p)
        optimal = solved is not None
        if solved is None:
            logger.warning("planning failed; falling back to the baseline")
            q = np.clip(envelope.q_base, envelope.q_lo, envelope.q_hi)
            box = None
        else:
            q, box = solved[0], solved[1:]
            if not self.box_is_valid(envelope, q, *box):
                logger.info("box from the combined LP didn't verify; recomputing it around the plan")
                box = None
        if box is None:
            box = self.feasible_box(envelope, q)
        if box is None:
            logger.warning("feasible box failed; bidding the plan without flexibility")
            optimal, box = False, (q.copy(), q.copy())
        return DevicePlan(envelope, p, q, box[0], box[1], envelope.outputs(q), optimal)

    @staticmethod
    def box_is_valid(env: FlexibilityEnvelope, q: np.ndarray, lo: np.ndarray, hi: np.ndarray,
                     tol: float = 1e-4) -> bool:
        """Whether every schedule in the box meets every limit the plan meets,
        and violates the others no more than the plan does."""
        M, b = env.constraints(soft=True)
        b = np.maximum(b, M @ q)
        return bool(np.all(lo <= q + tol) and np.all(q <= hi + tol)
                    and np.all(lo >= env.q_lo - tol) and np.all(hi <= env.q_hi + tol)
                    and np.all(env.worst_case(M, lo, hi) <= b + tol * (1.0 + np.abs(b))))

    # ---- the combined LP: plan and box -------------------------------------
    def _plan_lp(self, env: FlexibilityEnvelope,
                 prices: np.ndarray) -> Optional[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """(q, lo, hi), or None if the solve failed."""
        T = env.n_intervals
        spread = float(prices.max() - prices.min())
        price_norm = (prices - prices.min()) / spread if spread > 0.0 else np.zeros(T)
        cap = np.where(env.q_capacity > _TOL, env.q_capacity, 1.0)
        dt_h = env.dt_h
        span = env.q_hi - env.q_lo
        controllable = [t for t in range(T) if span[t] > _TOL]
        urgency = 1.0 + (T - 1 - np.arange(T)) / max(T - 1, 1)
        y0, G, _, _ = env.affine()
        G_pos, G_neg = np.maximum(G, 0.0), np.maximum(-G, 0.0)
        M, b = env.constraints(soft=False)
        # a physical limit the device can't meet at all (e.g. already above it) is
        # relaxed to the closest it can get
        b = np.maximum(b, -env.worst_case(-M, env.q_lo, env.q_hi) + _TOL)
        M_pos, M_neg = np.maximum(M, 0.0), np.maximum(-M, 0.0)

        m = pyo.ConcreteModel()
        m.T = pyo.RangeSet(0, T - 1)
        m.K = pyo.RangeSet(0, len(self.TIERS) - 1)
        m.q = pyo.Var(m.T, bounds=lambda _, t: (env.q_lo[t], env.q_hi[t]))
        m.lo = pyo.Var(m.T, bounds=lambda _, t: (env.q_lo[t], env.q_hi[t]))
        m.hi = pyo.Var(m.T, bounds=lambda _, t: (env.q_lo[t], env.q_hi[t]))
        m.tier = pyo.Var(m.T, m.K, bounds=lambda _, t, k: (0.0, self.TIERS[k][0]))
        m.dev_up = pyo.Var(m.T, within=pyo.NonNegativeReals)
        m.dev_dn = pyo.Var(m.T, within=pyo.NonNegativeReals)
        m.over = pyo.Var(m.T, within=pyo.NonNegativeReals)
        m.under = pyo.Var(m.T, within=pyo.NonNegativeReals)
        m.cons = pyo.ConstraintList()

        def lin(row, var, upto):
            return sum(row[s] * var[s] for s in range(upto) if row[s] != 0.0)

        for t in range(T):
            m.cons.add(m.lo[t] <= m.q[t])
            m.cons.add(m.q[t] <= m.hi[t])
            if t in controllable:
                m.cons.add(sum(m.tier[t, k] for k in m.K) <= (m.hi[t] - m.lo[t]) / span[t])
            else:
                for k in m.K:
                    m.tier[t, k].fix(0.0)
            if np.isfinite(env.y_ref[t]):
                m.cons.add(y0[t] + lin(G[t], m.q, t + 1) - env.y_ref[t] == m.dev_up[t] - m.dev_dn[t])
            else:
                m.dev_up[t].fix(0.0)
                m.dev_dn[t].fix(0.0)
            # soft limits at the worst corner of the box
            if np.isfinite(env.soft_hi[t]):
                m.cons.add(y0[t] + lin(G_pos[t], m.hi, t + 1) - lin(G_neg[t], m.lo, t + 1)
                           <= env.soft_hi[t] + m.over[t])
            else:
                m.over[t].fix(0.0)
            if np.isfinite(env.soft_lo[t]):
                m.cons.add(y0[t] + lin(G_pos[t], m.lo, t + 1) - lin(G_neg[t], m.hi, t + 1)
                           >= env.soft_lo[t] - m.under[t])
            else:
                m.under[t].fix(0.0)
        for k in range(len(b)):   # physical limits and power cuts at the worst corner
            m.cons.add(lin(M_pos[k], m.hi, T) - lin(M_neg[k], m.lo, T) <= b[k])

        m.obj = pyo.Objective(expr=sum(
            env.price_weight * price_norm[t] * dt_h[t] * m.q[t] / cap[t]
            + (self.comfort_gain * (m.dev_up[t] + m.dev_dn[t])
               + self.violation_penalty * (m.over[t] + m.under[t])) / env.y_scale[t]
            - self.flexibility_weight * urgency[t] * sum(self.TIERS[k][1] * m.tier[t, k] for k in m.K)
            for t in range(T)))
        if not self._solve(m):
            return None
        q, lo, hi = (np.array([pyo.value(v[t]) for t in range(T)]) for v in (m.q, m.lo, m.hi))
        q = np.clip(q, env.q_lo, env.q_hi)
        return q, np.minimum(lo, q), np.maximum(hi, q)

    # ---- the box around a given plan ---------------------------------------
    def feasible_box(self, env: FlexibilityEnvelope,
                     q_plan: Sequence[float]) -> Optional[tuple[np.ndarray, np.ndarray]]:
        """The widest box lo <= q_plan <= hi in which every schedule meets every
        limit the plan meets (and violates the others no more than the plan
        does), or None if the solve failed. Width is valued as in the combined
        LP."""
        T = env.n_intervals
        q_plan = np.clip(np.asarray(q_plan, dtype=float), env.q_lo, env.q_hi)
        span = env.q_hi - env.q_lo
        controllable = [t for t in range(T) if span[t] > _TOL]
        if not controllable:
            return q_plan.copy(), q_plan.copy()
        urgency = 1.0 + (T - 1 - np.arange(T)) / max(T - 1, 1)
        M, b = env.constraints(soft=True)
        b = np.maximum(b, M @ q_plan) + _TOL * (1.0 + np.abs(b))
        M_pos, M_neg = np.maximum(M, 0.0), np.maximum(-M, 0.0)

        m = pyo.ConcreteModel()
        m.T = pyo.RangeSet(0, T - 1)
        m.K = pyo.RangeSet(0, len(self.TIERS) - 1)
        m.lo = pyo.Var(m.T, bounds=lambda _, t: (env.q_lo[t], q_plan[t]))
        m.hi = pyo.Var(m.T, bounds=lambda _, t: (q_plan[t], env.q_hi[t]))
        m.tier = pyo.Var(m.T, m.K, bounds=lambda _, t, k: (0.0, self.TIERS[k][0]))
        m.cons = pyo.ConstraintList()
        for k in range(len(b)):
            terms = ([M_pos[k, s] * m.hi[s] for s in np.flatnonzero(M_pos[k])]
                     + [-M_neg[k, s] * m.lo[s] for s in np.flatnonzero(M_neg[k])])
            if terms:
                m.cons.add(sum(terms) <= b[k])
        for t in range(T):
            if t in controllable:
                m.cons.add(sum(m.tier[t, k] for k in m.K) <= (m.hi[t] - m.lo[t]) / span[t])
            else:
                for k in m.K:
                    m.tier[t, k].fix(0.0)
        m.obj = pyo.Objective(expr=sum(urgency[t] * sum(self.TIERS[k][1] * m.tier[t, k] for k in m.K)
                                       for t in controllable), sense=pyo.maximize)
        if not self._solve(m):
            return None
        lo = np.array([pyo.value(m.lo[t]) for t in range(T)])
        hi = np.array([pyo.value(m.hi[t]) for t in range(T)])
        return np.minimum(lo, q_plan), np.maximum(hi, q_plan)

    def _solve(self, model: pyo.ConcreteModel) -> bool:
        try:
            result = pyo.SolverFactory(self.solver).solve(model, options=self.solver_options,
                                                          load_solutions=False)
        except Exception as err:   # missing solver executable, solver crash
            logger.warning("solver %s failed: %s", self.solver, err)
            return False
        if result.solver.termination_condition != pyo.TerminationCondition.optimal:
            logger.warning("solver %s: %s", self.solver, result.solver.termination_condition)
            return False
        model.solutions.load_from(result)
        return True


    # Adapted (concrete) from AbstractPlanningOptimizer
    # ../curve_and_agent/abstractions/planning_optimizer.py
    # - Device-agnostic: plans over the envelope only. One LP also finds a jointly
    #   feasible box for bidding. Solved with PySO's solver (PSST_SOLVER, default CBC).
    # - curve_and_agent: an ABC with solve(current_state, price_trajectory, forecasts,
    #   constraints, interval_duration, planning_horizon, customer_preference_k, **kwargs)
    #   that holds the device model. Its concrete PlanningOptimizer
    #   (economics/planning_optimizer.py) branches by device: a greedy forward pass for
    #   batteries, dynamic programming on a 1-node ETP for HVAC, a price-ratio heuristic
    #   otherwise; no external solver.
    # - agent_redesign: Planner.plan(envelope, prices) sees only the FlexibilityEnvelope,
    #   so one implementation serves every device, with the exact 2-node HVAC model and
    #   the EV charge-curve taper from the envelope.
    # - Objective: k * normalized price * Q + (1 - k) * squared normalized comfort
    #   deviation + 0.001 * k * Q^2 (DSO+T) becomes slider * normalized price * Q + 0.1 *
    #   linear normalized comfort deviation + a penalty on soft-limit violations. The
    #   slider sets both the comfort band and the price weight; the comfort term is linear
    #   to keep an LP.
    # - Added: the joint-feasibility box, the widest per-hour range around the plan in
    #   which every combination of hourly quantities meets every limit, with a small value
    #   on width (flexibility_weight).

    from abc import ABC, abstractmethod
    from typing import Any, Dict, List, Tuple
    from abstractions.data_streams import AbstractConstraintStream
    from abstractions.device_model import AbstractDeviceModel
    from abstractions.device_state import AbstractDeviceState
    from data_types import PlanningResult
    from enums_and_constants import DeviceType

    class AbstractPlanningOptimizer(ABC):
        """Abstract base for multi-interval schedule optimization.

        Computes an optimal device operating schedule over a planning
        horizon.  For batteries this produces the marginal value of stored
        energy (V_stored) at each interval.  For generators this produces a
        unit commitment schedule.  For thermal loads it produces a
        pre-conditioning plan.

        Args:
            device_model: Device physics model.
            device_type: Type of device.
        """

        def __init__(
            self,
            device_model: AbstractDeviceModel,
            device_type: DeviceType,
        ):
            self._device_model = device_model
            self._device_type = device_type

        @abstractmethod
        def solve(
            self,
            current_state: AbstractDeviceState,
            price_trajectory: List[Tuple[Tuple[float, float], float]],
            forecasts: Dict[str, Any],
            constraints: List[AbstractConstraintStream],
            interval_duration: float,
            planning_horizon: float,
            customer_preference_k: float,
            **kwargs: Any,
        ) -> PlanningResult:
            """Solve the multi-interval planning optimization.

            Args:
                current_state: Current device state from F1.
                price_trajectory: List of ((t_start, t_end), price) tuples.
                    INTERNAL: From ``PriceForecastService.get_trajectory()``.
                forecasts: Forecast bundle from ``DataStreamManager``.
                constraints: Active constraints over the horizon.
                interval_duration: Planning interval length (seconds).
                planning_horizon: Total horizon length (seconds).
                customer_preference_k: Customer preference factor (0–1).
                    EXTERNAL: Customer setting.
                **kwargs: Device-specific parameters (e.g., degradation model
                    for batteries, startup costs for generators).

            Returns:
                ``PlanningResult`` with optimal schedule, V_stored (if
                applicable), expected costs, and expected revenues.
            """
            ...




# ============================================================================
# dso.py
# ============================================================================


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


    # Replaces AbstractMarketCommunication (in the other direction)
    # ../curve_and_agent/abstractions/market_communication.py
    # - The DSO calls the agent, as DSO+T's substation did; no transport, no
    #   reconciliation.
    # - curve_and_agent: the agent pushes to the MO (submit_bid, receive_clear,
    #   submit_reconciliation) over an injected transport.
    # - Agents running in other federates would need a proxy implementing
    #   MarketParticipant; curve_and_agent's transport contract is the reference.

    from abc import ABC, abstractmethod
    from typing import Any, Optional
    from data_types import BidCurve, ClearingResult, SettlementRecord
    from enums_and_constants import MarketType

    class AbstractMarketCommunication(ABC):
        """Abstract base for agent–MO communication (F5).

        Handles bid submission, clearing result reception, and
        reconciliation reporting.  The transport mechanism is injected
        at construction time and is opaque to the agent.

        Args:
            transport: Communication transport object.
                EXTERNAL: Provided by the simulation harness.
            agent_id: Unique identifier for this agent.
            market_type: Type of market this interface connects to.
        """

        def __init__(
            self,
            transport: Any,
            agent_id: str,
            market_type: MarketType,
        ):
            self._transport = transport
            self._agent_id = agent_id
            self._market_type = market_type

        @abstractmethod
        def submit_bid(
            self,
            bid: BidCurve,
            market_id: str,
            interval_id: str,
        ) -> bool:
            """Submit a bid curve to the Market Operator.

            Args:
                bid: The price-quantity bid curve.
                    INTERNAL: From bid formulation (F4).
                market_id: Market cycle identifier.
                interval_id: Delivery interval identifier.

            Returns:
                ``True`` if submission acknowledged.
            """
            ...

        @abstractmethod
        def receive_clear(self, market_id: str) -> Optional[ClearingResult]:
            """Receive a clearing result from the Market Operator.

            Args:
                market_id: Market cycle identifier.

            Returns:
                ``ClearingResult`` if available, ``None`` otherwise.
            """
            ...

        @abstractmethod
        def submit_reconciliation(
            self,
            market_id: str,
            settlement: SettlementRecord,
        ) -> bool:
            """Submit reconciliation / settlement data to the MO.

            Args:
                market_id: Market cycle identifier.
                settlement: Settlement record with performance data.
                    INTERNAL: From reconciliation function (F13).

            Returns:
                ``True`` if accepted.
            """
            ...


class MarketPhase(Enum):
    IDLE = "idle"          # no market open (initially, and after dispatch)
    OPEN = "open"          # collecting bids
    CLEARED = "cleared"    # cleared; results not yet sent to participants


    # Replaces AbstractMarketObject (on the DSO side)
    # ../curve_and_agent/abstractions/market_object.py
    # - Three phases per market in the DSO (IDLE -> OPEN -> CLEARED), not nine per agent
    #   market cycle.
    # - Overlapping cycles, informational iterations and settlement phases aren't
    #   represented. Reconciling these with PySO's MarketTiming is open (DSO Redesign
    #   doc).

    from abc import ABC, abstractmethod
    from typing import Optional
    from data_types import ClearingResult
    from enums_and_constants import (
        IterationType,
        MarketPhase,
        MarketType,
        OperatingMode,
    )

    class AbstractMarketObject(ABC):
        """Abstract base for the per-market-cycle state machine and data
        container.

        Each market product the agent participates in is represented by a
        ``MarketObject`` instance that owns its own state machine.  Multiple
        objects for the same market type may be alive simultaneously in
        different phases.
        """

        @property
        @abstractmethod
        def market_id(self) -> str:
            """Unique identifier for this market cycle."""
            ...

        @property
        @abstractmethod
        def market_type(self) -> MarketType:
            """Type of market product."""
            ...

        @property
        @abstractmethod
        def current_phase(self) -> MarketPhase:
            """Current state machine phase."""
            ...

        @property
        @abstractmethod
        def operating_mode(self) -> OperatingMode:
            """How the agent participates in this market."""
            ...

        @abstractmethod
        def transition_to(self, new_phase: MarketPhase) -> None:
            """Execute a state transition.

            Args:
                new_phase: Target phase.

            Raises:
                ValueError: If the transition is illegal from the current phase.
            """
            ...

        @abstractmethod
        def should_transition(
            self,
            current_time: float,
        ) -> Optional[MarketPhase]:
            """Check if a transition should occur at the current time.

            Args:
                current_time: Simulation time.

            Returns:
                Target phase if a transition is due, ``None`` otherwise.
            """
            ...

        @abstractmethod
        def is_informational_iteration(
            self,
            clearing_result: ClearingResult,
        ) -> bool:
            """Determine whether a clearing result is informational or binding.

            Args:
                clearing_result: From the MO.

            Returns:
                ``True`` if informational.
            """
            ...

    from enum import Enum, auto

    class MarketPhase(Enum):
        """States of the market object state machine.
    
        Lifecycle: INACTIVE -> ACTIVE -> NEGOTIATION -> MARKET_LEAD -> 
                   ASSESSMENT -> (loop back to ACTIVE if informational, 
                   or forward to DELIVERY_LEAD if binding) ->
                   DELIVERY_LEAD -> DELIVERY -> RECONCILE -> EXPIRED
        """
        INACTIVE = auto()
        ACTIVE = auto()
        NEGOTIATION = auto()
        MARKET_LEAD = auto()
        ASSESSMENT = auto()         # Decision point: informational vs binding
        DELIVERY_LEAD = auto()
        DELIVERY = auto()
        RECONCILE = auto()
        EXPIRED = auto()




# ============================================================================
# Superseded by concrete agent_redesign modules
# ============================================================================


@dataclass(frozen=True)
class IsoelasticCurve:
    """Q(P) = (q0 + q_shift) * (P / p0) ** -epsilon - q_shift.

    epsilon = 0 is vertical at q0. Quantities are not clamped here; the bid
    builder clamps them to the feasible range.
    """
    p0: float
    q0: float
    epsilon: float
    q_shift: float = 0.0

    def __post_init__(self):
        if self.p0 <= 0.0:
            raise ValueError(f"reference price must be > 0, got {self.p0}")
        if self.epsilon < 0.0 or self.q_shift < 0.0:
            raise ValueError("epsilon and q_shift must be >= 0")
        if self.epsilon > 0.0 and self.q0 + self.q_shift <= 0.0:
            raise ValueError("q0 + q_shift must be > 0 for an elastic curve")

    def quantity(self, price: float) -> float:
        """Desired average power at a price [kW]."""
        if self.epsilon == 0.0:
            return self.q0
        if price <= 0.0:
            return math.inf
        return (self.q0 + self.q_shift) * (price / self.p0) ** -self.epsilon - self.q_shift

    def price(self, quantity: float) -> float:
        """Inverse of quantity(): price at which this power is desired [$/kWh]."""
        if self.epsilon == 0.0:
            if quantity < self.q0:
                return math.inf
            return 0.0 if quantity > self.q0 else self.p0
        x = quantity + self.q_shift
        if x <= 0.0:
            return math.inf
        return self.p0 * (x / (self.q0 + self.q_shift)) ** (-1.0 / self.epsilon)


    # Supersedes AbstractPreferenceCurve (with PreferenceBidder below)
    # ../curve_and_agent/abstractions/preference_curve.py
    # - The isoelastic idea is kept, as a shifted isoelastic curve that handles Q0 = 0 and
    #   negative quantities.
    # - The ABC bundled four jobs; they are now split: evaluation (preference_curve.py),
    #   bid sampling (bid_formulation.py: BidConfig, any number of points), clamping
    #   (bidding.Flexibility.clamp), amenity cost (the device's AmenityMetric and the
    #   planner's comfort term).
    # - The bidirectional battery curve has not been ported.

    from abc import ABC, abstractmethod
    from typing import List, Optional
    from data_types import BidPoint

    class AbstractPreferenceCurve(ABC):
        """Abstract base for mapping prices to desired power quantities.

        For demand-side devices (HVAC, WH, EV), this is an isoelastic
        demand curve trading amenity for financial benefit.  For batteries,
        it is a bidirectional sigmoid with a degradation-driven dead band.
        For generators, it is a marginal-cost offer curve.

        Regardless of the underlying functional form, every preference
        curve must support evaluation at a given price and sampling into a
        discrete bid curve.

        Args:
            k: Customer (or operator) preference factor in [0, 1].
                0 = maximize amenity / minimize risk.
                1 = maximize financial return.
                EXTERNAL: Provided as a configuration input.
            P_0: Reference price used to anchor the curve ($/kWh).
                INTERNAL: From price forecast service or device economics.
            Q_0: Baseline quantity (kW) at the reference price.
                INTERNAL: From ``FlexibilityEnvelope.Q_baseline``.
        """

        def __init__(self, k: float, P_0: float, Q_0: float):
            self._k = k
            self._P_0 = P_0
            self._Q_0 = Q_0

        @property
        @abstractmethod
        def epsilon(self) -> float:
            """Effective elasticity parameter derived from *k*.

            Returns:
                Elasticity ε ≥ 0.
            """
            ...

        @abstractmethod
        def evaluate(self, price: float) -> float:
            """Evaluate the curve at a single price.

            Args:
                price: Market price ($/kWh).

            Returns:
                Desired power quantity (kW).
                Positive = consume, negative = produce.
            """
            ...

        @abstractmethod
        def evaluate_with_bounds(
            self,
            price: float,
            Q_min: float,
            Q_max: float,
        ) -> float:
            """Evaluate the curve, clamped to physical bounds.

            Args:
                price: Market price ($/kWh).
                Q_min: Minimum feasible power (kW).
                    INTERNAL: From ``FlexibilityEnvelope``.
                Q_max: Maximum feasible power (kW).
                    INTERNAL: From ``FlexibilityEnvelope``.

            Returns:
                Desired power clamped to [Q_min, Q_max].
            """
            ...

        @abstractmethod
        def get_amenity_cost(
            self,
            Q_actual: float,
            Q_preferred: float,
        ) -> float:
            """Compute the amenity (or opportunity) cost of deviating from the
            preferred operating point.

            For demand-side devices this represents comfort degradation.
            For generators this may represent wear, efficiency loss, or
            opportunity cost of not running at the economic optimum.

            Args:
                Q_actual: Actual operating point (kW).
                Q_preferred: Preferred (amenity-tracking) operating point (kW).
                    INTERNAL: From ``FlexibilityEnvelope.Q_baseline``.

            Returns:
                Cost in $/timestep.
            """
            ...

        @abstractmethod
        def sample_bid_curve(
            self,
            price_min: float,
            price_max: float,
            n_points: int,
            Q_min: float,
            Q_max: float,
            price_focus: Optional[float] = None,
        ) -> List[BidPoint]:
            """Discretize the curve into a list of bid points.

            Args:
                price_min: Lower bound of the price sample range ($/kWh).
                price_max: Upper bound of the price sample range ($/kWh).
                n_points: Number of points on the bid curve.
                Q_min: Minimum feasible power (kW).
                Q_max: Maximum feasible power (kW).
                price_focus: If given, concentrate sample density near this
                    price for better resolution around the expected clearing.
                    INTERNAL: From ``AdvisoryRecord.cleared_price``.

            Returns:
                List of ``BidPoint`` ordered by decreasing price.
            """
            ...


class PreferenceBidder:
    """Runs Function 3 and bid formulation for one device.

    Keeps DA and RT state separate: the DA bids and their reference prices
    stay available while RT bids are formed, so RT bids value amenity the same
    way as the DA bid for the same hour.

    Attributes:
        da_preference, da_bids: Latest DA preference and bids.
        rt_preference, rt_bid: Latest RT preference and bid.
        preference, bids: Latest of either (bids is a one-element list after RT).
    """

    def __init__(self, parameters: pc.PreferenceParameters, config: BidConfig):
        self.parameters = parameters
        self.config = config
        self.da_preference: Optional[pc.Preference] = None
        self.da_bids: Optional[List[Bid]] = None
        self.rt_preference: Optional[pc.Preference] = None
        self.rt_bid: Optional[Bid] = None
        self.preference: Optional[pc.Preference] = None
        self.bids: Optional[List[Bid]] = None
        self._da_reference: List[Tuple[dt.datetime, dt.datetime, float]] = []

    def bid(self, flex: Sequence[Flexibility],
            price_forecast: Optional[Sequence[float]] = None,
            reference_prices: Optional[Sequence[float]] = None) -> List[Bid]:
        """Builds preference curves and bids for any horizon (updates only
        preference/bids, not the DA or RT state)."""
        self.preference = pc.define_preference(flex, self.parameters, price_forecast, reference_prices)
        self.bids = formulate_preference_bids(flex, self.preference, self.config)
        return self.bids

    def bid_da(self, flex: Sequence[Flexibility], price_forecast: Sequence[float],
               reference_prices: Optional[Sequence[float]] = None) -> List[Bid]:
        """DA bids; remembers each interval's P0 for later RT bids.
        reference_prices overrides the configured P0 method (e.g. the forecast
        price of each hour, for bids anchored on a plan)."""
        bids = self.bid(flex, price_forecast=price_forecast, reference_prices=reference_prices)
        self.da_preference, self.da_bids = self.preference, bids
        self._da_reference = [(f.start, f.end, ip.curve.p0)
                              for f, ip in zip(flex, self.preference.intervals)
                              if f.start is not None and f.end is not None]
        return bids

    def bid_rt(self, flex: Flexibility,
               price_forecast: Optional[Sequence[float]] = None) -> Bid:
        """RT bid. P0 comes from the DA interval containing flex.start if
        available; otherwise from the configured method."""
        p0 = self.da_reference_price(flex.start) if flex.start is not None else None
        if (p0 is None and price_forecast is None
                and self.parameters.reference_price != pc.ReferencePrice.FIXED):
            raise RuntimeError(
                f"No reference price for the RT interval starting {flex.start}: no DA bid covers it "
                f"and no price_forecast was given (method '{self.parameters.reference_price.value}'). "
                f"Form a DA bid first or pass price_forecast.")
        bid = self.bid([flex], price_forecast, None if p0 is None else [p0])[0]
        self.rt_preference, self.rt_bid = self.preference, bid
        return bid

    def da_reference_price(self, time: dt.datetime) -> Optional[float]:
        for start, end, p0 in self._da_reference:
            if start <= time < end:
                return p0
        return None

    def to_market(self, bid: Bid) -> List[List[float]]:
        """The bid in this bidder's market format (see to_market)."""
        return to_market(bid, self.config)

    @staticmethod
    def quantity_at(bid: Bid, price: float) -> float:
        """Cleared quantity of a bid (internal format) at a price [kW]."""
        return bid_to_quantity(bid, price)

    def cleared_quantity(self, price: float, interval: int = 0) -> float:
        """Cleared quantity at a price for the latest bids of either market."""
        if self.bids is None:
            raise RuntimeError("no bids formed")
        return bid_to_quantity(self.bids[interval], price)


    # Supersedes AbstractPreferenceCurve.sample_bid_curve (with IsoelasticCurve above)
    # ../curve_and_agent/abstractions/preference_curve.py
    # - Bid sampling moved out of the preference curve: BidConfig sets the bid structure
    #   (any number of points, piecewise-linear or step bids) and the agent reads bids
    #   only through bid_to_quantity.
    # - The full curve_and_agent class is under IsoelasticCurve above.

    # excerpt: AbstractPreferenceCurve.sample_bid_curve
    @abstractmethod
    def sample_bid_curve(
        self,
        price_min: float,
        price_max: float,
        n_points: int,
        Q_min: float,
        Q_max: float,
        price_focus: Optional[float] = None,
    ) -> List[BidPoint]:
        """Discretize the curve into a list of bid points.

        Args:
            price_min: Lower bound of the price sample range ($/kWh).
            price_max: Upper bound of the price sample range ($/kWh).
            n_points: Number of points on the bid curve.
            Q_min: Minimum feasible power (kW).
            Q_max: Maximum feasible power (kW).
            price_focus: If given, concentrate sample density near this
                price for better resolution around the expected clearing.
                INTERNAL: From ``AdvisoryRecord.cleared_price``.

        Returns:
            List of ``BidPoint`` ordered by decreasing price.
        """
        ...


class MarketOperator:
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
        ...

    @classmethod
    def from_dsot_config(cls, name: str, retail_config: dict, default_weight: float = 1.0) -> "MarketOperator":
        """From a DSO+T ``Retail_<n>`` market configuration."""
        ...

    # ---- participants ------------------------------------------------------
    def register(self, participant_id: str, weight: Optional[float] = None,
                 meter_id: Optional[str] = None) -> Participant:
        """Adds (or updates) a participant. Only registered participants may bid."""
        ...

    def unregister(self, participant_id: str) -> None:
        ...

    # ---- price grid --------------------------------------------------------
    @property
    def price_grid(self) -> np.ndarray:
        """Decreasing prices at which demand is aggregated [$/kWh]."""
        ...

    def update_price_range(self, forecast: Sequence[float]) -> None:
        """Narrows the aggregation grid to the forecast range widened by its
        spread on each side, within [price_floor, price_cap] (DSO+T ``update_price_CA``)."""
        ...

    # ---- RT market ---------------------------------------------------------
    def open_rt(self, start: Optional[dt.datetime] = None) -> None:
        """Starts collecting bids for the RT interval beginning at ``start``."""
        ...

    def submit_bid_rt(self, participant_id: str, bid: bidding.Bid) -> None:
        """Accepts a participant's RT bid (replaces an earlier one)."""
        ...

    def submit_inflexible_rt(self, source_id: str, quantity_kw: float, weight: float = 1.0) -> None:
        """Accepts an inflexible (price-independent) RT quantity, e.g. the
        LSE's forecast of non-participating load."""
        ...

    def demand_curve_rt(self) -> DemandCurve:
        """Aggregated RT demand (weighted participants + inflexible load)."""
        ...

    def clear_rt(self, supply: SupplyCurve) -> ClearingResult:
        """Clears the RT interval against the LSE's supply curve."""
        ...

    @property
    def rt_result(self) -> Optional[ClearingResult]:
        ...

    def cleared_quantity_rt(self, participant_id: str) -> float:
        """One device's cleared RT quantity [kW] (its own bid, unweighted)."""
        ...

    # ---- DA market ---------------------------------------------------------
    def open_da(self, window_start: Optional[dt.datetime] = None) -> None:
        """Starts collecting bids for the DA window beginning at ``window_start``."""
        ...

    def submit_bids_da(self, participant_id: str, bids: Sequence[bidding.Bid]) -> None:
        """Accepts one bid per DA interval from a participant."""
        ...

    def submit_inflexible_da(self, source_id: str, quantities_kw: Sequence[float], weight: float = 1.0) -> None:
        """Accepts one inflexible quantity per DA interval."""
        ...

    def demand_curves_da(self) -> List[DemandCurve]:
        """Aggregated demand for each DA interval."""
        ...

    def clear_da(self, supplies: Sequence[SupplyCurve]) -> List[ClearingResult]:
        """Clears every DA interval against its supply curve, then updates the
        retail price forecast and the aggregation price range."""
        ...

    @property
    def da_results(self) -> List[ClearingResult]:
        ...

    def cleared_quantities_da(self, participant_id: str) -> List[float]:
        """One device's cleared quantity in every DA interval [kW]."""
        ...

    # ---- shared ------------------------------------------------------------
    def cleared_flexible_kw(self, horizon: str = "rt") -> List[float]:
        """Weighted total cleared by participants (excluding inflexible bids)
        in each interval [kW]; lets the LSE avoid double-counting when it
        re-estimates inflexible load."""
        ...

    def _submit(self, book: _Book, participant_id: str, bids: List[bidding.Bid]) -> None:
        ...

    def _submit_inflexible(self, book: _Book, source_id: str, quantities: List[float], weight: float) -> None:
        ...

    def _aggregate(self, book: _Book, interval: int) -> DemandCurve:
        ...

    def _clear(self, demand: DemandCurve, supply: SupplyCurve, start: Optional[dt.datetime]) -> ClearingResult:
        ...

    def _participant_quantity(self, book: _Book, participant_id: str, interval: int, price: float) -> float:
        ...

    @staticmethod
    def _interval_start(book: _Book, interval: int) -> Optional[dt.datetime]:
        ...

    def __repr__(self) -> str:
        ...


    # Supersedes AbstractMarketOperator
    # ../curve_and_agent/abstractions/market_operator.py
    # - The concrete retail market operator; see dso_structure.md.
    # - get_total_flexible_committed -> cleared_flexible_kw.

    from abc import ABC, abstractmethod
    from typing import Any, Dict, Optional, Tuple
    from data_types import BidCurve, ClearingResult
    from enums_and_constants import MarketType

    class AbstractMarketOperator(ABC):
        """Abstract base for the entity that clears the retail market.

        Receives bids from device agents and the DSO inflexible load bid,
        aggregates demand, intersects with supply, and propagates cleared
        prices.
        """

        @abstractmethod
        def submit_agent_bid(self, agent_id: str, bid: BidCurve) -> bool:
            """Receive a bid from a device agent.

            Args:
                agent_id: Submitting agent.
                bid: Price-quantity bid curve.

            Returns:
                ``True`` if accepted.
            """
            ...

        @abstractmethod
        def submit_dso_inflexible_bid(
            self,
            feeder_id: str,
            bid: Any,
        ) -> bool:
            """Receive the DSO's inflexible load bid.

            Args:
                feeder_id: Which feeder.
                bid: Inflexible load bid (perfectly inelastic demand).

            Returns:
                ``True`` if accepted.
            """
            ...

        @abstractmethod
        def clear_market(self) -> ClearingResult:
            """Clear the market.

            Returns:
                ``ClearingResult`` with clearing price and aggregate data.
            """
            ...

        @abstractmethod
        def propagate_results(self) -> Dict[str, ClearingResult]:
            """Compute and distribute per-agent clearing results.

            Returns:
                Dictionary mapping agent_id to ``ClearingResult``.
            """
            ...

        @abstractmethod
        def get_total_flexible_committed(self) -> float:
            """Sum of all agent cleared quantities.

            Used by the DSO to avoid double-counting when constructing the
            inflexible load bid for subsequent iterations.

            Returns:
                Total flexible kW committed.
            """
            ...

        @abstractmethod
        def step(
            self,
            current_time: float,
        ) -> Optional[Dict[str, ClearingResult]]:
            """Execute one MO timestep.

            Args:
                current_time: Simulation time.
                    EXTERNAL: From simulation harness.

            Returns:
                Per-agent results if a clearing occurred, ``None`` otherwise.
            """
            ...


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
        ...

    def set_hourly(self, hourly_kw: Sequence[float]) -> List[float]:
        """Sets the DA forecast and restarts the RT interpolation from its first hour."""
        ...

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
        ...

    def next_rt(self) -> float:
        """Inflexible load for the next RT interval [kW]; call once per RT bid."""
        ...

    # ---- reference-load mode (simulation scaffolding) ----------------------
    def set_reference(self, profile_kw: Sequence[float]) -> None:
        """Stores a reference (base case) load profile for reference-load mode."""
        ...

    def estimate_from_reference(self, error_std: float = 0.05,
                                rng: Optional[np.random.Generator] = None) -> List[float]:
        """DSO+T reference-load mode: advance the reference profile one hour
        and apply one normally distributed relative error to every hour."""
        ...


    # Supersedes AbstractDSOLoadEstimationEngine
    # ../curve_and_agent/abstractions/market_operator.py
    # - Inflexible-load estimation is the LSE's job (lse.py).
    # - update_with_metering (a multiplicative correction factor) ->
    #   LoadServingEntity.wholesale_bid_rt(measured_kw=...) (an additive correction, as in
    #   DSO+T).

    from abc import ABC, abstractmethod
    from typing import Any, Dict, Optional, Tuple
    from data_types import BidCurve, ClearingResult
    from enums_and_constants import MarketType

    class AbstractDSOLoadEstimationEngine(ABC):
        """Abstract base for the DSO's inflexible load estimation.

        Estimates aggregate inflexible load for a feeder or pricing zone by
        combining substation metering, weather-driven load forecasts, network
        loss models, and BTM solar generation estimates, then subtracting
        the flexible load covered by device agent bids.
        """

        @abstractmethod
        def estimate_inflexible_load(
            self,
            interval: Tuple[float, float],
            total_load_forecast: float,
            flexible_committed: float,
            btm_solar_forecast: float,
            loss_factor: float,
        ) -> Any:
            """Compute the inflexible load bid for a market interval.

            Args:
                interval: Time interval.
                total_load_forecast: Forecasted total feeder load (kW).
                    EXTERNAL: From substation metering + forecast model.
                flexible_committed: Sum of agent flexible commitments (kW).
                    INTERNAL: From MO's aggregation of agent bids/clears.
                btm_solar_forecast: Aggregate BTM solar generation (kW).
                    EXTERNAL: From solar forecast model.
                loss_factor: Distribution loss factor (fraction).
                    EXTERNAL: From network loss model.

            Returns:
                Inflexible load bid (concrete type is ``DSOInflexibleLoadBid``).
            """
            ...

        @abstractmethod
        def update_with_metering(
            self,
            substation_load_actual: float,
            flexible_actual: float,
            timestamp: float,
        ) -> None:
            """Update the model with real-time metering data.

            Args:
                substation_load_actual: Measured total feeder load (kW).
                    EXTERNAL: From substation SCADA.
                flexible_actual: Sum of actual device agent power (kW).
                    INTERNAL: From MO metering.
                timestamp: Measurement time.
            """
            ...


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


    # Takes the place of AbstractPriceForecastService (not used)
    # ../curve_and_agent/abstractions/price_forecast_service.py
    # - No per-agent price service and no informational clears: the MO keeps one retail
    #   price forecast, updated after each DA clearing, and the DSO hands it to every
    #   agent.

    from abc import ABC, abstractmethod
    from typing import List, Optional, Tuple
    from enums_and_constants import MarketType

    class AbstractPriceForecastService(ABC):
        """Abstract base for the central price forecast store.

        Maintains evolving price estimates updated by informational market
        clears and external forecast sources.  Consumed by bid formulation,
        risk assessment, preference curve calibration, and the planning
        optimizer.
        """

        @abstractmethod
        def update(
            self,
            market_type: MarketType,
            interval: Tuple[float, float],
            price: float,
            confidence: float,
            source: str,
            iteration: int = 0,
        ) -> None:
            """Update the price forecast for a market-interval pair.

            Args:
                market_type: Which market.
                interval: Time interval.
                price: Price estimate ($/kWh).
                    INTERNAL: From informational clearing result.
                    OR EXTERNAL: From wholesale data or MO forecast.
                confidence: Confidence in the estimate (0–1).
                source: Where this came from.
                iteration: Iteration number (for informational clears).
            """
            ...

        @abstractmethod
        def get_price(
            self,
            market_type: MarketType,
            interval: Tuple[float, float],
            default: float = 0.0,
        ) -> float:
            """Get the point estimate price for a market and interval.

            Args:
                market_type: Which market.
                interval: Time interval.
                default: Fallback value.

            Returns:
                Price estimate or *default*.
            """
            ...

        @abstractmethod
        def get_trajectory(
            self,
            market_type: MarketType,
            t_start: float,
            t_end: float,
            resolution: float = 3600.0,
        ) -> List[Tuple[Tuple[float, float], float]]:
            """Get a price trajectory over a planning horizon.

            Args:
                market_type: Which market.
                t_start: Start of horizon.
                t_end: End of horizon.
                resolution: Interval length (seconds).

            Returns:
                List of ((t_start, t_end), price_estimate) tuples.
            """
            ...




# ============================================================================
# curve_and_agent abstractions not used
# ============================================================================


# Not used yet (needed for statistical stubs and the water heater):
# - AbstractUncertaintyModel, AbstractEventForecast
#   ../curve_and_agent/abstractions/data_streams.py


# Not used (multi-product delivery with penalties; out of scope for energy-only markets):
# - AbstractPenaltyModel
#   ../curve_and_agent/abstractions/penalty_model.py
# - AbstractFlexibilityLedger
#   ../curve_and_agent/abstractions/flexibility_ledger.py
# - AbstractDispatchOptimizer, AbstractDeliveryValueCalculator
#   ../curve_and_agent/abstractions/dispatch_optimizer.py
# - AbstractCommandArbiter
#   ../curve_and_agent/abstractions/command_arbiter.py
