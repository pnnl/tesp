# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
"""Tests for agent_redesign/dso.py: the DSO container that coordinates the
DO, MO and LSE and hosts the market participants.

Most tests use fake participants with fixed bids, so they check what the DSO
passes between the entities; the last one hosts real EV agents.
"""

import datetime as dt
import json

import pytest

from tesp_support.agent_redesign import bid_formulation as bidding
from tesp_support.agent_redesign.dso import DSO, MarketPhase
from tesp_support.agent_redesign.ev_agent_stub import EVChargeCommand

from test_abstractions import ev_agent

START = dt.datetime(2016, 8, 10, 0)   # a Wednesday
HOUR = dt.timedelta(hours=1)
RT = dt.timedelta(minutes=5)

DSO_CONFIG = {
    'pricecap': 1.0, 'DSO_Q_max': 200.0, 'quadratic': False, 'transformer_degradation': False,
    'distribution_charge_rate': 0.04, 'dso_retail_scaling': 1.25,
    'number_of_customers': 1000, 'number_of_gld_homes': 100,
    'RCI_customer_count_mix': {'residential': 0.8, 'commercial': 0.15, 'industrial': 0.05},
}
RETAIL_CONFIG = {'pricecap': 1.0, 'num_samples': 500, 'Q_max': 200.0, 'maxPuLoading': 1.5, 'windowLength': 48}
SITES = {'m1': {'participating': True}, 'm2': {'participating': True}}
SCALE = 1000 * 0.8 / 100

BID_A = [[0.0, 0.30], [2.0, 0.02]]
BID_B = [[1.0, 0.25], [3.0, 0.03]]
LOADS = {'plug_1': [1.0] * 48, 'plug_2': [2.0] * 48}
METER_OF = {'plug_1': 'm1', 'plug_2': 'm2'}


class FakeParticipant:
    """Bids the same curve every interval and records what the DSO sends."""

    def __init__(self, name, bid):
        self.name, self.bid = name, bid
        self.da_forecasts, self.da_prices, self.rt_prices, self.rt_minutes = [], [], [], []

    def formulate_bid_da(self, sim_time, price_forecast, hours=48):
        self.da_forecasts.append(list(price_forecast))
        return [self.bid] * hours

    def formulate_bid_rt(self, sim_time, minutes=5):
        self.rt_minutes.append(minutes)
        return self.bid

    def clear_da(self, prices):
        self.da_prices.append(list(prices))
        return "schedule"

    def clear_rt(self, price):
        self.rt_prices.append(price)
        return bidding.bid_to_quantity(self.bid, price)


@pytest.fixture
def dso():
    d = DSO.from_dsot_config("DSO_1", DSO_CONFIG, RETAIL_CONFIG, SITES)
    d.add_participant(FakeParticipant("a", BID_A), meter_id="m1")
    d.add_participant(FakeParticipant("b", BID_B), meter_id="m2")
    return d


def test_from_dsot_config(dso):
    assert (dso.do.name, dso.mo.name, dso.lse.name) == ("DSO_1_DO", "DSO_1_MO", "DSO_1_LSE")
    assert dso.scale == pytest.approx(SCALE) and dso.window_length == 48
    assert dso.mo.participants["a"].weight == pytest.approx(SCALE)
    assert dso.mo.participants["a"].meter_id == "m1"
    with pytest.raises(ValueError, match="already added"):
        dso.add_participant(FakeParticipant("a", BID_A))
    dso.remove_participant("b")
    assert "b" not in dso.participants and "b" not in dso.mo.participants
    with pytest.raises(ValueError, match="whole number of minutes"):
        DSO.from_dsot_config("DSO_2", DSO_CONFIG, RETAIL_CONFIG, rt_interval=dt.timedelta(seconds=90))


def test_phases_are_enforced(dso):
    with pytest.raises(RuntimeError, match=r"clear_rt\(\) needs the RT market open, but it is idle"):
        dso.clear_rt()
    with pytest.raises(RuntimeError, match="dispatch_da"):
        dso.dispatch_da()
    dso.open_rt(START)
    with pytest.raises(RuntimeError, match="open_rt"):
        dso.open_rt(START)
    dso.clear_rt()
    assert dso.rt_phase == MarketPhase.CLEARED
    with pytest.raises(RuntimeError, match="needs the RT market idle, but it is cleared"):
        dso.open_rt(START + RT)
    dso.dispatch_rt()
    assert dso.rt_phase == MarketPhase.IDLE and dso.da_phase == MarketPhase.IDLE


def test_day_ahead_cycle(dso):
    a = dso.participants["a"]
    estimate = dso.lse.retail_price_estimate(START, 48, 0.5 * dso.do.capacity_kw)
    da = dso.run_da(START, loads=LOADS, meter_of=METER_OF)
    assert a.da_forecasts == [estimate]            # before any clearing: the LSE's estimate
    assert len(da.results) == 48 and a.da_prices == [da.prices]
    assert da.schedules == {"a": "schedule", "b": "schedule"}
    assert da.inflexible_kw == [3.0] * 48
    assert dso.lse.inflexible.by_meter_kw["m2"].tolist() == [2.0] * 48
    assert len(da.capacity_checks) == 48 and not any(c.congested for c in da.capacity_checks)
    assert da.wholesale_bid is None and dso.last_da is da

    forecast = list(dso.mo.price_forecast.forecast)
    dso.run_da(START + HOUR, loads=LOADS)
    assert a.da_forecasts[1] == forecast           # afterwards: the MO's forecast


def test_wholesale_da_bid_only_at_ten(dso):
    da = dso.run_da(START.replace(hour=10), loads=LOADS)
    assert len(da.wholesale_bid["unresp_mw"]) == 24


def test_rt_demand_weights_bids_and_loads(dso):
    dso.lse.set_industrial_load_forecast(json.dumps([0.05] * 48))   # MW
    dso.lse.inflexible.set_hourly([3.0] * 48)
    rt = dso.open_rt(START)
    assert rt.inflexible_kw == 3.0
    # at the price cap only the must-take part of each bid clears; industrial load is not scaled
    demand = dso.mo.demand_curve_rt()
    assert demand.quantities[0] == pytest.approx(SCALE * (0.0 + 1.0) + SCALE * 3.0 + 50.0)
    assert dso.participants["a"].rt_minutes == [5]


def test_rt_cycle_and_settlement(dso):
    with pytest.raises(RuntimeError, match="no RT interval has cleared"):
        dso.settle_rt({"m1": 1.0})
    dso.run_da(START, loads=LOADS)
    rt = dso.run_rt(START)
    price = rt.result.price
    assert dso.participants["a"].rt_prices == [price]
    assert rt.commands == {"a": bidding.bid_to_quantity(BID_A, price), "b": bidding.bid_to_quantity(BID_B, price)}
    assert rt.measured_kw is None                  # nothing measured yet: no bid correction
    assert dso.lse.rt_bid_correction_kw == 0.0

    energy = dso.settle_rt({"m1": 2.0, "m2": 4.0})
    assert energy == pytest.approx({"m1": 2.0 / 12, "m2": 4.0 / 12})
    assert dso.lse.bills["m1"] == pytest.approx(2.0 / 12 * price)
    assert dso.do.substation_load_kw == pytest.approx(6.0)

    rt2 = dso.run_rt(START + RT)
    assert rt2.measured_kw == pytest.approx(6.0 * SCALE)
    assert dso.lse.rt_bid_correction_kw == pytest.approx(rt2.result.quantity - 6.0 * SCALE)


def test_hosts_device_agents():
    dso = DSO.from_dsot_config("DSO_1", DSO_CONFIG, RETAIL_CONFIG, SITES)
    agents = [ev_agent(name="ev_1", initial_soc=0.4), ev_agent(name="ev_2", initial_soc=0.7)]
    for agent, meter in zip(agents, SITES):
        dso.add_participant(agent, meter_id=meter)
    dso.run_da(START, loads=LOADS)
    assert all(len(agent.da_schedule) == 48 for agent in agents)
    rt = dso.run_rt(START)
    for agent in agents:
        command = rt.commands[agent.name]
        assert isinstance(command, EVChargeCommand) and agent.last_command is command
        assert command.cleared_kw == pytest.approx(dso.mo.cleared_quantity_rt(agent.name))
