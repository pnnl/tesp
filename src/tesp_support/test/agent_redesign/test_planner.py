# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
"""Tests for the flexibility envelope (abstractions.FlexibilityEnvelope), the
day-ahead planner (planner.py), and the HVAC and EV envelopes.

The planner tests need the solver PySO uses (PSST_SOLVER, default cbc) and are
skipped without it.
"""

import datetime as dt
import math

import numpy as np
import pyomo.environ as pyo
import pytest

from tesp_support.agent_redesign import bid_formulation as bidding
from tesp_support.agent_redesign import preference_curve as pc
from tesp_support.agent_redesign.abstractions import (
    ClearedInterval,
    FlexibilityEnvelope,
    ForecastBundle,
    MarketHorizon,
    PowerCut,
)
from tesp_support.agent_redesign.ev_agent_stub import EVDefinition, EVFlexibilityModel
from tesp_support.agent_redesign.hvac_agent_stub import (
    ETPModel,
    HVACAgentStub,
    HVACFlexibilityModel,
    PhysicsStubHVACObserver,
)
from tesp_support.agent_redesign.planner import Planner

from test_abstractions import EV_CONFIG, ev_agent
from test_hvac_agent_stub import (  # noqa: F401  (fixtures)
    START,
    definition,
    house_config,
    hvac_config,
    make_house,
    make_observation,
    make_weather,
)

HOUR = dt.timedelta(hours=1)
solver = Planner().solver
needs_solver = pytest.mark.skipif(not pyo.SolverFactory(solver).available(exception_flag=False),
                                  reason=f"solver {solver} not available")


def storage_envelope(T=6, capacity=10.0, target=6.0, rate=4.0, x0=2.0, price_weight=1.0):
    """A battery that must hold `target` kWh at the end: E += q (1 h steps)."""
    soft_lo = np.full(T, -np.inf)
    soft_lo[-1] = target
    return FlexibilityEnvelope(
        horizon=MarketHorizon.day_ahead(START, T), x0=[x0], A=np.ones(T), B=np.ones(T), w=np.zeros(T),
        C=[1.0], q_lo=0.0, q_hi=rate, q_base=[rate, 0.0, 0.0, 0.0, 0.0, 0.0][:T], q_capacity=rate,
        hard_lo=-np.inf, hard_hi=capacity, soft_lo=soft_lo, soft_hi=np.inf,
        y_ref=np.nan, y_scale=capacity, price_weight=price_weight)


def random_corners(lo, hi, n=500, seed=0):
    rng = np.random.default_rng(seed)
    return (np.where(rng.random(len(lo)) < 0.5, lo, hi) for _ in range(n))


# ---------------------------------------------------------------------------
# FlexibilityEnvelope
# ---------------------------------------------------------------------------

class TestEnvelope:
    def test_affine_matches_simulation(self):
        T = 5
        env = FlexibilityEnvelope(
            horizon=MarketHorizon.day_ahead(START, T), x0=[70.0, 72.0],
            A=[[[0.8, 0.1], [0.05, 0.9]]] * T, B=[[-1.5, -0.2]] * T, w=[[14.0, 5.0]] * T, C=[1.0, 0.0],
            q_lo=0.0, q_hi=3.0, q_base=1.0, q_capacity=3.0, hard_lo=-np.inf, hard_hi=np.inf,
            soft_lo=68.0, soft_hi=76.0, y_ref=72.0, y_scale=4.0, price_weight=0.5)
        y0, G, X0, H = env.affine()
        q = np.array([0.5, 2.0, 0.0, 3.0, 1.0])
        x = env.simulate(q)
        assert np.allclose(y0 + G @ q, env.outputs(q))
        assert np.allclose(X0 + np.einsum("tsn,s->tn", H, q), x[:-1])
        assert np.allclose(np.triu(G, 1), 0.0)       # no output depends on later power

    def test_constraints_and_box_check(self):
        env = storage_envelope()
        M, b = env.constraints(soft=True)
        assert len(b) == 7                            # 6 capacity limits + 1 target
        assert env.box_is_feasible([1.0] * 6, [1.0] * 6)      # 2 + 6 = 8 kWh: target met, never full
        assert not env.box_is_feasible([0.0] * 6, [1.0] * 6)  # all at 0 misses the target
        assert not env.box_is_feasible([2.0] * 6, [2.0] * 6)  # 2 + 12 > 10: overfills
        assert env.box_is_feasible([0.0] * 6, [1.0] * 6, soft=False)

    def test_power_cut(self):
        env = storage_envelope()
        env.power_cuts.append(PowerCut(3, 3.0, np.array([-0.5])))   # q_3 <= 3 - 0.5 E_3
        M, _ = env.constraints(soft=False)
        q = np.array([2.0, 2.0, 0.0, 1.0, 0.0, 0.0])
        assert M[-1] @ q == pytest.approx(q[3] + 0.5 * env.simulate(q)[3, 0] - 0.5 * env.x0[0])

    def test_validation(self):
        with pytest.raises(ValueError, match="q_lo"):
            storage_envelope(rate=-1.0)


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------

@needs_solver
class TestPlanner:
    PRICES = [0.30, 0.25, 0.05, 0.05, 0.20, 0.30]

    def test_charges_in_cheap_hours_and_meets_target(self):
        env = storage_envelope()
        plan = Planner(flexibility_weight=0.0).plan(env, self.PRICES)
        assert plan.optimal
        assert plan.q[2] + plan.q[3] == pytest.approx(4.0, abs=1e-6)   # the 4 kWh needed, at 0.05
        assert plan.y[-1] == pytest.approx(6.0, abs=1e-6)
        assert plan.q.sum() == pytest.approx(4.0, abs=1e-6)

    def test_box_is_jointly_feasible(self):
        env = storage_envelope()
        plan = Planner().plan(env, self.PRICES)
        assert np.all(plan.lo <= plan.q + 1e-9) and np.all(plan.q <= plan.hi + 1e-9)
        assert np.any(plan.hi - plan.lo > 0.1)
        assert Planner.box_is_valid(env, plan.q, plan.lo, plan.hi)
        for q in random_corners(plan.lo, plan.hi):
            y = env.outputs(q)
            assert y[-1] >= 6.0 - 1e-6 and np.all(y <= 10.0 + 1e-6)

    def test_flexibility_weight_trades_cost_for_room(self):
        env = storage_envelope()
        tight = Planner(flexibility_weight=0.0).plan(env, self.PRICES)
        roomy = Planner(flexibility_weight=0.2).plan(env, self.PRICES)
        assert np.sum(roomy.hi - roomy.lo) > np.sum(tight.hi - tight.lo)
        assert np.dot(self.PRICES, roomy.q) >= np.dot(self.PRICES, tight.q) - 1e-9

    def test_price_weight_zero_tracks_the_preference(self):
        env = storage_envelope(price_weight=0.0)
        env.y_ref = env.outputs(env.q_base)          # prefers charging at once
        plan = Planner(flexibility_weight=0.0).plan(env, self.PRICES)
        assert plan.q[0] == pytest.approx(4.0, abs=1e-6)

    def test_unreachable_target_is_soft(self):
        env = storage_envelope(target=30.0)          # more than the battery holds
        plan = Planner().plan(env, self.PRICES)
        assert plan.optimal and np.all(plan.y <= 10.0 + 1e-6)
        assert Planner.box_is_valid(env, plan.q, plan.lo, plan.hi)

    def test_market_flexibility_anchors_on_the_plan(self):
        env = storage_envelope()
        plan = Planner().plan(env, self.PRICES)
        flex = plan.market_flexibility()
        assert [f.q_base for f in flex] == pytest.approx(plan.q)
        assert [(f.q_min, f.q_max) for f in flex] == pytest.approx(list(zip(plan.lo, plan.hi)))
        assert flex[2].start == START + 2 * HOUR and plan.quantity_at(START + 2.5 * HOUR) == plan.q[2]
        assert plan.quantity_at(START + 7 * HOUR) is None

    def test_solver_failure_falls_back(self, caplog):
        env = storage_envelope()
        plan = Planner(solver="no_such_solver").plan(env, self.PRICES)
        assert not plan.optimal
        assert plan.q == pytest.approx(env.q_base) and plan.lo == pytest.approx(plan.hi)
        assert "falling back" in caplog.text

    def test_prices_must_cover_the_horizon(self):
        with pytest.raises(ValueError, match="6 intervals"):
            Planner().plan(storage_envelope(), self.PRICES[:4])


# ---------------------------------------------------------------------------
# HVAC envelope
# ---------------------------------------------------------------------------

def hvac_envelope(definition, horizon=None):
    model = HVACFlexibilityModel()
    forecasts = ForecastBundle(weather=make_weather(), house=make_house())
    flex = model.define_flexibility(make_observation(), definition, horizon or MarketHorizon.day_ahead(START),
                                    forecasts)
    return flex, model.define_envelope(flex, definition, forecasts)


def da_prices(start=START, n=48):
    hours = np.array([(start + i * HOUR).hour for i in range(n)])
    return 0.06 + 0.10 * np.exp(-((hours - 17) / 3.0) ** 2)


class TestHVACEnvelope:
    def test_baseline_reproduces_the_flexibility_model(self, definition):
        flex, env = hvac_envelope(definition)
        assert env.outputs(env.q_base) == pytest.approx([iv.baseline_end_temp for iv in flex.intervals], abs=1e-6)
        assert env.price_weight == definition.slider and env.output_unit == "degF"

    def test_matches_the_etp_model(self, definition):
        flex, env = hvac_envelope(definition)
        iv = flex.intervals[0]
        Ad, Gd = ETPModel(definition).step_matrices(1.0)
        q = 0.7 * iv.q_capacity_kw
        expected = Ad @ iv.response.x0 + Gd @ (iv.response.forcing_off + np.array(
            [iv.response.heat_per_kw * q / definition.CA, 0.0]))
        assert env.simulate([q] + [0.0] * 47)[1] == pytest.approx(expected)

    def test_soft_band_leaves_room_for_the_deadband(self, definition):
        flex, env = hvac_envelope(definition)
        band = flex.intervals[10].comfort_band
        assert env.soft_hi[10] == pytest.approx(max(band.upper - definition.deadband / 2, band.setpoint))
        assert env.y_ref[10] == band.setpoint

    def test_per_interval_ranges_are_not_jointly_feasible(self, definition):
        """The flaw the envelope fixes: every hour at its own Q_min leaves the band."""
        flex, env = hvac_envelope(definition)
        y = env.outputs(flex.q_min_kw)
        bands = [iv.comfort_band for iv in flex.intervals]
        assert max(yt - b.upper for yt, b in zip(y, bands)) > 2.0

    @needs_solver
    def test_plan_box_stays_in_band(self, definition):
        flex, env = hvac_envelope(definition)
        plan = Planner().plan(env, da_prices())
        # this house's slider leaves a narrow band, so the joint box is small but not empty
        assert plan.optimal and np.mean(plan.hi - plan.lo) > 0.0
        assert Planner.box_is_valid(env, plan.q, plan.lo, plan.hi)
        for q in random_corners(plan.lo, plan.hi):
            y = env.outputs(q)
            assert np.all(y <= np.maximum(env.soft_hi, plan.y) + 1e-4)
            assert np.all(y >= np.minimum(env.soft_lo, plan.y) - 1e-4)


# ---------------------------------------------------------------------------
# EV envelope
# ---------------------------------------------------------------------------

def ev_envelope(initial_soc=0.4, **overrides):
    agent = ev_agent(start=START, initial_soc=initial_soc)
    if overrides:
        agent.definition = EVDefinition.config(dict(EV_CONFIG, **overrides))
    flex = agent.update(START)
    return agent, flex, agent.flexibility_model.define_envelope(flex, agent.definition, ForecastBundle())


class TestEVEnvelope:
    def test_dynamics_trips_and_targets(self):
        agent, flex, env = ev_envelope()
        d = agent.definition
        departures = np.flatnonzero(np.isfinite(env.soft_lo))
        assert [START + (i + 1) * HOUR for i in departures] == [START.replace(hour=7), START.replace(hour=7) + 24 * HOUR]
        assert env.w[departures] == pytest.approx(-d.trip_kwh)
        assert env.soft_lo[departures] == pytest.approx(d.departure_target_kwh - d.trip_kwh)
        assert np.all(env.q_hi[1:12] == 0.0)        # away 07:00-18:00 (START is 06:00)
        assert env.q_hi[0] == pytest.approx(d.max_charge_kw)
        assert env.x0[0] == pytest.approx(0.4 * d.capacity_kwh)

    def test_taper_cuts_are_conservative(self):
        agent, flex, env = ev_envelope()
        d = agent.definition
        assert env.power_cuts
        # each cut alone can exceed the curve outside its own segment; together
        # with the rating they never do
        for t in sorted({c.interval for c in env.power_cuts}):
            home_h = env.q_hi[t] / d.max_charge_kw
            cuts = [c for c in env.power_cuts if c.interval == t]
            for e in np.linspace(0.0, d.e_max, 41):
                allowed = min([env.q_hi[t]] + [c.c + c.d[0] * e for c in cuts])
                deliverable = d.charge_profile.energy_after(e, home_h) - e
                assert allowed * d.charge_efficiency <= deliverable + 1e-6
                assert allowed * d.charge_efficiency >= 0.95 * deliverable - 1e-6   # and not much below

    def test_v2g_not_supported(self):
        with pytest.raises(NotImplementedError, match="V1G"):
            ev_envelope(ev_mode="V2G")

    @needs_solver
    def test_plan_charges_off_peak_and_meets_targets(self):
        agent, flex, env = ev_envelope()
        hours = np.array([(START + i * HOUR).hour for i in range(48)])
        prices = 0.06 + 0.10 * np.exp(-((hours - 19) / 3.0) ** 2)
        plan = Planner().plan(env, prices)
        assert prices @ plan.q < prices @ env.q_base
        finite = np.isfinite(env.soft_lo)
        # the 07:00 target is out of reach from 40% at 06:00: the plan charges flat out, and
        # the box can't do worse; the next day's target is met
        assert plan.q[0] == pytest.approx(env.q_hi[0]) and plan.y[finite][1] >= env.soft_lo[finite][1] - 1e-6
        for q in random_corners(plan.lo, plan.hi):
            x = env.simulate(q)
            y = x[1:, 0]
            assert np.all(y[finite] >= np.minimum(env.soft_lo, plan.y)[finite] - 1e-6)
            assert all(q[c.interval] <= c.c + c.d @ x[c.interval] + 1e-6 for c in env.power_cuts)


# ---------------------------------------------------------------------------
# Agents with a planner
# ---------------------------------------------------------------------------

@needs_solver
class TestAgentWithPlanner:
    def test_hvac_da_bids_pass_through_the_plan(self, definition):
        weather, house = make_weather(), make_house()
        stub = PhysicsStubHVACObserver(definition, weather, house, START, initial_air_temp=75.0)
        bidder = bidding.PreferenceBidder(pc.PreferenceParameters(k=0.5), bidding.BidConfig(price_cap=1.0))
        agent = HVACAgentStub("hvac_1", definition, stub, bidder=bidder,
                              forecasts=ForecastBundle(weather=weather, house=house), planner=Planner())
        prices = da_prices()
        bids = agent.formulate_bid_da(START, list(prices))
        plan = agent.da_plan
        assert plan is not None and agent.da_envelope is not None and len(bids) == 48
        for bid, f, p in zip(bids, plan.market_flexibility(), prices):
            q = bidding.bid_to_quantity(bid, p)
            assert f.q_min - 1e-6 <= q <= f.q_max + 1e-6
            if f.transactive:
                assert q == pytest.approx(f.q_base, abs=1e-3)   # (forecast price, planned quantity)
        with pytest.raises(ValueError, match="forecast prices for 48"):
            agent.formulate_bid_da(START, list(prices[:24]))

    def test_rt_bid_anchors_on_the_plan(self):
        agent = ev_agent(start=START, initial_soc=0.4)
        agent.planner = Planner()
        hours = np.array([(START + i * HOUR).hour for i in range(48)])
        prices = list(0.06 + 0.10 * np.exp(-((hours - 19) / 3.0) ** 2))
        agent.formulate_bid_da(START, prices)
        planned = agent.da_plan.quantity_at(START)
        bid = agent.formulate_bid_rt(START)
        rt = agent.rt_flexibility.intervals[0].market_flexibility()
        if rt.transactive:
            assert bidding.bid_to_quantity(bid, prices[0]) == pytest.approx(rt.clamp(planned), abs=1e-3)
