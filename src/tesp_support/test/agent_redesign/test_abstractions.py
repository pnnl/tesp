# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
"""Tests for agent_redesign/abstractions.py.

Covers the shared types, the DeviceAgent market cycle on a toy device (so
the tests exercise the base class, not a device model), and the EV agent
built on DeviceAgent.
"""

import datetime as dt
import logging
from dataclasses import dataclass, field

import pytest

from tesp_support.agent_redesign import bid_formulation as bidding
from tesp_support.agent_redesign import preference_curve as pc
from tesp_support.agent_redesign.abstractions import (
    Actuator,
    AmenityMetric,
    AmenityPoint,
    ClearedInterval,
    Controller,
    DeviceAgent,
    DeviceFlexibility,
    FlexibilityModel,
    ForecastBundle,
    IntervalFlexibility,
    MarketHorizon,
    ObservationMode,
    Observer,
    WeatherForecast,
    resolve_amenity_metric,
    scaled_definition,
)
from tesp_support.agent_redesign.ev_agent_stub import (
    EVAgentStub,
    EVChargeCommand,
    EVDefinition,
    PhysicsStubEVObserver,
)

START = dt.datetime(2016, 8, 10, 0)   # a Wednesday
HOUR = dt.timedelta(hours=1)
PRICES = [0.05 + 0.002 * i for i in range(48)]


# ---------------------------------------------------------------------------
# A toy device: flexibility [0, q_max] with the baseline at half
# ---------------------------------------------------------------------------

@dataclass
class ToyObservation:
    timestamp: dt.datetime
    power_kw: float
    source: ObservationMode = ObservationMode.PHYSICS_STUB
    uncertainty: dict = field(default_factory=dict)


@dataclass
class ToyDefinition:
    q_max_kw: float = 2.0
    efficiency: float = 0.9
    flexible: bool = True
    label: str = "toy"


@dataclass
class ToyInterval(IntervalFlexibility):
    start: dt.datetime
    end: dt.datetime
    q_min_kw: float
    q_max_kw: float
    q_baseline_kw: float
    q_capacity_kw: float
    amenity_map: list
    baseline_amenity: float

    def is_transactive(self, tol: float = 1e-9) -> bool:
        return self.q_max_kw - self.q_min_kw > tol


class ToyFlexibility(DeviceFlexibility[ToyObservation, ToyInterval]):
    pass


class ToyMetric(AmenityMetric):
    name = "power"
    unit = "kW"


class ToyModel(FlexibilityModel[ToyObservation, ToyDefinition, ToyFlexibility]):
    def __init__(self):
        self.metric = ToyMetric()
        self.forecasts_seen = []

    def define_flexibility(self, observation, definition, horizon, forecasts):
        self.forecasts_seen.append(forecasts)
        base = definition.q_max_kw / 2.0
        q_min, q_max = (0.0, definition.q_max_kw) if definition.flexible else (base, base)
        intervals = [ToyInterval(t0, t1, q_min, q_max, base, definition.q_max_kw,
                                 [AmenityPoint(q, q) for q in sorted({q_min, base, q_max})], base)
                     for t0, t1 in horizon.intervals()]
        return ToyFlexibility(observation, horizon, self.metric.name, self.metric.unit, intervals)


@dataclass(frozen=True)
class ToyCommand:
    kind: str
    cleared_kw: float


class ToyController(Controller[ToyInterval, ToyCommand]):
    def command(self, interval, cleared_kw):
        return ToyCommand("market", cleared_kw)

    def customer_command(self, interval, cleared_kw=None):
        return ToyCommand("customer", interval.q_baseline_kw if cleared_kw is None else cleared_kw)


class ToyDevice(Observer[ToyObservation], Actuator[ToyCommand]):
    source = ObservationMode.PHYSICS_STUB

    def __init__(self):
        self.applied = []

    def observe(self, sim_time):
        return ToyObservation(sim_time, 1.0)

    def apply(self, command):
        self.applied.append(command)


class ToyObserverOnly(Observer[ToyObservation]):
    source = ObservationMode.GRIDLABD

    def observe(self, sim_time):
        return ToyObservation(sim_time, 1.0, self.source)


def make_bidder():
    return bidding.PreferenceBidder(pc.PreferenceParameters(k=0.5), bidding.BidConfig(price_cap=1.0))


def toy_agent(definition=None, observer=None, bidder=True, agent_cls=DeviceAgent, **kwargs):
    return agent_cls("toy_1", definition or ToyDefinition(), observer or ToyDevice(), ToyModel(),
                     ToyController(), bidder=make_bidder() if bidder else None, **kwargs)


def make_weather(hours=3):
    return WeatherForecast(START, HOUR, [70.0 + 10.0 * i for i in range(hours)],
                           [0.5] * hours, [100.0 * i for i in range(hours)])


# ---------------------------------------------------------------------------
# Shared types
# ---------------------------------------------------------------------------

class TestSharedTypes:
    def test_market_horizon(self):
        da = MarketHorizon.day_ahead(START)
        assert da.end == START + 48 * HOUR
        assert len(da.intervals()) == 48 and da.intervals()[1] == (START + HOUR, START + 2 * HOUR)
        rt = MarketHorizon.real_time(START, 5)
        assert rt.intervals() == [(START, START + dt.timedelta(minutes=5))]

    def test_weather_forecast_averages_partial_steps(self):
        weather = make_weather()
        mean = weather.mean_over(START + 0.5 * HOUR, START + 1.5 * HOUR)
        assert mean.outdoor_air_temp == pytest.approx(75.0)
        assert mean.solar_flux == pytest.approx(50.0)
        assert weather.at(START + HOUR).outdoor_air_temp == 80.0
        with pytest.raises(ValueError, match="outside forecast coverage"):
            weather.mean_over(START + 2 * HOUR, START + 4 * HOUR)
        with pytest.raises(ValueError, match="equal length"):
            WeatherForecast(START, HOUR, [70.0, 71.0], [0.5], [0.0, 0.0])

    def test_forecast_bundle_require(self):
        weather = make_weather()
        assert ForecastBundle(weather=weather).require("weather") is weather
        with pytest.raises(ValueError, match="'house' forecast"):
            ForecastBundle(weather=weather).require("house")

    def test_scaled_definition(self):
        d = ToyDefinition()
        stub = scaled_definition(d, {"q_max_kw": 1.5}, label="stub")
        assert stub.q_max_kw == pytest.approx(3.0) and stub.label == "stub"
        assert d.q_max_kw == 2.0 and d.label == "toy"
        with pytest.raises(TypeError, match="non-numeric ToyDefinition field 'flexible'"):
            scaled_definition(d, {"flexible": 2.0})
        with pytest.raises(TypeError, match="non-numeric"):
            scaled_definition(d, {"label": 2.0})
        with pytest.raises(AttributeError):
            scaled_definition(d, {"not_a_field": 2.0})

    def test_resolve_amenity_metric(self):
        registry = {"power": ToyMetric}
        assert isinstance(resolve_amenity_metric("power", registry, ToyMetric), ToyMetric)
        metric = ToyMetric()
        assert resolve_amenity_metric(metric, registry, ToyMetric) is metric
        with pytest.raises(ValueError, match="Unknown amenity metric"):
            resolve_amenity_metric("comfort_vibes", registry, ToyMetric)

    def test_interval_contract(self):
        flex = ToyModel().define_flexibility(ToyObservation(START, 1.0), ToyDefinition(),
                                             MarketHorizon.day_ahead(START, 2), ForecastBundle())
        interval = flex.intervals[0]
        assert interval.amenity_at(0.5) == pytest.approx(0.5)
        market = interval.market_flexibility()
        assert (market.q_min, market.q_max, market.q_base, market.q_capacity) == (0.0, 2.0, 1.0, 2.0)
        assert market.transactive and market.start == START and market.end == START + HOUR
        assert flex.q_baseline_kw == [1.0, 1.0]
        assert flex.interval_at(START + 1.5 * HOUR) is flex.intervals[1]
        assert [f.q_max for f in flex.market_flexibility()] == [2.0, 2.0]
        with pytest.raises(ValueError, match="outside the flexibility horizon"):
            flex.interval_at(START + 3 * HOUR)


# ---------------------------------------------------------------------------
# DeviceAgent
# ---------------------------------------------------------------------------

class TestDeviceAgent:
    def test_actuator_defaults_to_observer(self):
        agent = toy_agent()
        assert agent.actuator is agent.observer
        assert toy_agent(observer=ToyObserverOnly()).actuator is None

    def test_flexibility_requires_observation(self):
        with pytest.raises(RuntimeError, match="observe"):
            toy_agent().define_flexibility(MarketHorizon.day_ahead(START))

    def test_forecasts_default_and_override(self):
        default, other = ForecastBundle(weather=make_weather()), ForecastBundle()
        agent = toy_agent(forecasts=default)
        agent.update(START)
        assert agent.flexibility_model.forecasts_seen[-1] is default
        agent.update(START, forecasts=other)
        assert agent.flexibility_model.forecasts_seen[-1] is other

    def test_bidding_requires_bidder(self):
        with pytest.raises(RuntimeError, match="no bidder"):
            toy_agent(bidder=False).formulate_bid_da(START, PRICES)

    def test_real_time_cycle(self):
        agent = toy_agent()
        with pytest.raises(RuntimeError, match="formulate_bid_rt"):
            agent.clear_rt(0.1)
        agent.formulate_bid_da(START, PRICES)
        bid = agent.formulate_bid_rt(START)
        command = agent.clear_rt(0.06)
        assert command == ToyCommand("market", bidding.bid_to_quantity(bid, 0.06))
        assert agent.observer.applied == [command] and agent.last_command is command
        assert agent.rt_flexibility.intervals[0].end == START + dt.timedelta(minutes=5)

    def test_day_ahead_clear_and_dispatch(self):
        agent = toy_agent()
        bids = agent.formulate_bid_da(START, PRICES)
        schedule = agent.clear_da(PRICES)
        assert len(bids) == len(schedule) == 48
        assert all(s.cleared_kw == pytest.approx(bidding.bid_to_quantity(b, p))
                   for s, b, p in zip(schedule, bids, PRICES))
        command = agent.dispatch_da(START + dt.timedelta(minutes=10))
        assert command == ToyCommand("market", schedule[0].cleared_kw)
        interval = agent.flexibility.intervals[0]   # redefined from fresh state
        assert (interval.start, interval.end) == (START + dt.timedelta(minutes=10), START + HOUR)
        with pytest.raises(ValueError, match="prices for 48 DA bids"):
            agent.clear_da(PRICES[:24])
        with pytest.raises(RuntimeError, match="no cleared DA quantity"):
            agent.dispatch_da(START + 48 * HOUR)

    def test_dispatch_target_hook(self):
        class FloorAgent(DeviceAgent):
            def dispatch_target(self, cleared_kw, interval):
                return max(cleared_kw, 1.5)

        agent = toy_agent(agent_cls=FloorAgent)
        agent.da_schedule = [ClearedInterval(START, START + HOUR, 0.2)]
        assert agent.dispatch_da(START).cleared_kw == 1.5

    def test_non_transactive_interval_gets_customer_command(self, caplog):
        agent = toy_agent(ToyDefinition(flexible=False))
        agent.formulate_bid_da(START, PRICES)
        agent.formulate_bid_rt(START)
        assert agent.clear_rt(0.5) == ToyCommand("customer", 1.0)   # vertical bid at the baseline
        with caplog.at_level(logging.WARNING):
            command = agent.apply_cleared_quantity(agent.rt_flexibility.intervals[0], 0.3)
        assert command == ToyCommand("customer", 0.3)
        assert "non-transactive" in caplog.text

    def test_release(self):
        agent = toy_agent()
        with pytest.raises(RuntimeError, match="define_flexibility"):
            agent.release()
        agent.update(START)
        assert agent.release() == ToyCommand("customer", 1.0)
        assert agent.observer.applied[-1] == ToyCommand("customer", 1.0)

    def test_apply_needs_actuator(self):
        agent = toy_agent(observer=ToyObserverOnly())
        agent.update(START)
        interval = agent.flexibility.intervals[0]
        with pytest.raises(RuntimeError, match="no actuator"):
            agent.apply_cleared_quantity(interval, 1.2)
        assert agent.apply_cleared_quantity(interval, 1.2, apply=False) == ToyCommand("market", 1.2)


# ---------------------------------------------------------------------------
# EV agent on DeviceAgent
# ---------------------------------------------------------------------------

EV_CONFIG = {
    "max_charge": 7200.0, "ev_mode": "V1G", "efficiency": 0.9, "range_miles": 260.0,
    "miles_per_kWh": 3.3, "daily_miles": 40.0, "arrival_home": 1800, "home_duration": 13 * 3600.0,
    "slider_setting": 0.6, "boundary_cond": "slider_based", "participating": True,
    "charge_curve": "generic_taper", "price_cap": 1.0, "price_floor": 1e-3,
}


def ev_agent(start=START, initial_soc=0.5, name="ev_1"):
    definition = EVDefinition.config(EV_CONFIG)
    bidder = bidding.PreferenceBidder(pc.PreferenceParameters.from_config(EV_CONFIG, default_k=definition.slider),
                                      bidding.BidConfig.from_config(EV_CONFIG))
    return EVAgentStub(name, definition, PhysicsStubEVObserver(definition, start, initial_soc), bidder=bidder)


class TestEVAgent:
    def test_market_cycle(self):
        agent = ev_agent()
        assert isinstance(agent, DeviceAgent) and agent.actuator is agent.observer
        assert len(agent.formulate_bid_da(START, PRICES)) == 48
        agent.clear_da(PRICES)
        assert isinstance(agent.dispatch_da(START), EVChargeCommand)
        agent.formulate_bid_rt(START)
        command = agent.clear_rt(0.05)
        assert 0.0 <= command.charge_rate_kw <= agent.definition.max_charge_kw
        assert agent.last_command is command and agent.observation.plugged_in

    def test_dispatch_never_below_q_min(self):
        # one hour before departure at low charge: the departure target needs charging now
        late = START + 6 * HOUR
        agent = ev_agent(start=late, initial_soc=0.25)
        agent.da_schedule = [ClearedInterval(late, late + HOUR, 0.0)]
        command = agent.dispatch_da(late)
        q_min = agent.flexibility.intervals[0].q_min_kw
        assert q_min > 0.0 and command.cleared_kw == pytest.approx(q_min)
