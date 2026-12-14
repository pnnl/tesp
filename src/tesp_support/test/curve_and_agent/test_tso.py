# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
"""Tests for tso.py (PySO clock + MarketOperator) and dso.py.

Prices are hand-calculated from the two_generator_case fixture:
200 kW at $0.02/kWh, then 300 kW at $0.10/kWh.
"""

import pandas as pd
import pytest
from tesp_support.curve_and_agent.data_types import BidCurve, BidPoint, ClearingResult
from tesp_support.curve_and_agent.dso import DSO

START = pd.Timestamp("2025-01-01")


def minutes(m: float) -> pd.Timestamp:
    return START + pd.Timedelta(minutes=m)


def flat(kw: float):
    """An inflexible load that is the same at every time."""
    return lambda t: kw


@pytest.fixture
def make_tso(two_generator_case):
    pytest.importorskip("egret")
    from tesp_support.curve_and_agent.tso import TSO

    return lambda hours=1: TSO(two_generator_case, START, START + pd.Timedelta(hours=hours))


class TestDSO:
    """No solver needed: the DSO only adds curves and reads them back."""

    def test_bid_is_agent_curves_plus_inflexible_load(self):
        dso = DSO("d", inflexible_kw=flat(50.0))
        dso.submit_bid("a", BidCurve([BidPoint(0.20, 10.0), BidPoint(0.05, 40.0)]))
        dso.submit_bid("b", BidCurve([BidPoint(0.10, 5.0), BidPoint(0.02, 15.0)]))
        curve = dso.bid(START)
        assert curve.quantity_at(0.30) == pytest.approx(50 + 10 + 5)
        assert curve.quantity_at(0.00) == pytest.approx(50 + 40 + 15)

    def test_weight_scales_an_agents_curve(self):
        dso = DSO("d")
        dso.submit_bid("a", BidCurve([BidPoint(0.20, 10.0), BidPoint(0.05, 40.0)]), weight=100)
        assert dso.bid(START).quantity_at(0.05) == pytest.approx(4000.0)

    def test_inflexible_load_is_read_at_the_bid_time(self):
        dso = DSO("d", inflexible_kw=lambda t: 10.0 * t.hour)
        assert dso.bid(START + pd.Timedelta(hours=3)).quantity_at(0.10) == pytest.approx(30.0)

    def test_no_agents_and_no_inflexible_load_bids_nothing(self):
        assert DSO("d").bid(START).quantity_at(0.10) == 0.0

    def test_latest_bid_replaces_the_earlier_one(self):
        dso = DSO("d")
        dso.submit_bid("a", BidCurve([BidPoint(0.10, 10.0)]))
        dso.submit_bid("a", BidCurve([BidPoint(0.10, 20.0)]))
        assert dso.bid(START).quantity_at(0.10) == pytest.approx(20.0)

    def test_each_agent_gets_its_own_quantity_at_the_tso_price(self):
        dso = DSO("d")
        dso.submit_bid("a", BidCurve([BidPoint(0.20, 10.0), BidPoint(0.05, 40.0)]), weight=100)
        shares = dso.on_cleared(ClearingResult(cleared_price=0.125))
        assert shares["a"].cleared_price == 0.125
        assert shares["a"].cleared_quantity == pytest.approx(25.0)  # one device, not times the weight


class TestTSOClock:
    def test_clears_once_at_the_start_of_each_interval(self, make_tso):
        tso = make_tso()
        tso.submit_bid("d", BidCurve([BidPoint(0.0, 150.0)]))
        cleared_at = []
        clear = tso.mo.clear_market
        tso.mo.clear_market = lambda start: cleared_at.append(start) or clear(start)
        for m in range(0, 16):  # one-minute steps through three intervals
            tso.current_time = minutes(m)
        assert cleared_at == [minutes(0), minutes(5), minutes(10), minutes(15)]
        assert tso.results["d"].cleared_quantity == pytest.approx(150.0, abs=1e-3)

    def test_stops_at_the_end_time(self, make_tso):
        tso = make_tso(hours=0.25)
        tso.submit_bid("d", BidCurve([BidPoint(0.0, 150.0)]))
        tso.current_time = minutes(15)
        assert tso.state == "finalization"

    def test_each_clearing_uses_the_latest_curves(self, make_tso):
        tso = make_tso()
        tso.submit_bid("d", BidCurve([BidPoint(0.0, 150.0)]))
        tso.current_time = minutes(0)
        assert tso.last_result.cleared_price == pytest.approx(0.02, abs=1e-6)
        tso.submit_bid("d", BidCurve([BidPoint(0.0, 300.0)]))
        tso.current_time = minutes(5)
        assert tso.last_result.cleared_price == pytest.approx(0.10, abs=1e-6)


class TestTSOAndDSOs:
    def test_price_reaches_every_agent(self, make_tso):
        # dso1: 100 kW fixed. dso2: one agent, 100 kW at $0.20 rising to 600 kW at $0.05,
        # i.e. a 500 kW block priced at $0.125. Supply (500 kW) runs out, so the block sets the price.
        dso1 = DSO("dso1", inflexible_kw=flat(100.0))
        dso2 = DSO("dso2")
        dso2.submit_bid("a", BidCurve([BidPoint(0.20, 100.0), BidPoint(0.05, 600.0)]))
        tso = make_tso()

        # The order a runner loop (or federates) must follow.
        for dso in (dso1, dso2):
            tso.submit_bid(dso.dso_id, dso.bid(START))
        tso.current_time = START
        shares = dso2.on_cleared(tso.results["dso2"])

        assert tso.last_result.cleared_price == pytest.approx(0.125, abs=1e-6)
        assert tso.last_result.cleared_quantity == pytest.approx(500.0, abs=1e-3)
        assert tso.results["dso1"].cleared_quantity == pytest.approx(100.0, abs=1e-3)
        assert tso.results["dso2"].cleared_quantity == pytest.approx(400.0, abs=1e-3)
        assert shares["a"].cleared_price == pytest.approx(0.125, abs=1e-6)
        # The open issue: the agent's curve asks for 350 kW at $0.125, but the TSO gave dso2 400 kW.
        assert shares["a"].cleared_quantity == pytest.approx(350.0, abs=1e-3)
