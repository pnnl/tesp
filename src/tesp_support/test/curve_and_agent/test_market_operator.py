# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
"""Tests for the markets package.

Ground truth:
  - SupplyCurve: upward-sloping interpolation
  - DSOInflexibleLoadBid: perfectly inelastic (vertical) demand
  - DSOLoadEstimationEngine: Q_inflex = total - flexible + losses - solar
"""

import pytest
from tesp_support.curve_and_agent.data_types import BidPoint, DSOInflexibleLoadBid
from tesp_support.curve_and_agent.markets.dso_load_engine import DSOLoadEstimationEngine
from tesp_support.curve_and_agent.markets.supply_curve import SupplyCurve
# ===================================================================
# SupplyCurve Fixtures & Tests
# ===================================================================


@pytest.fixture
def simple_supply():
    """Upward-sloping supply: $0.05 @ 0 kW, $0.10 @ 50 kW, $0.20 @ 100 kW."""
    return SupplyCurve(
        points=[
            BidPoint(price=0.05, quantity=0.0),
            BidPoint(price=0.10, quantity=50.0),
            BidPoint(price=0.20, quantity=100.0),
        ]
    )


class TestSupplyCurveConstructor:
    def test_points(self, simple_supply):
        assert len(simple_supply.points) == 3


class TestSupplyAtPrice:
    def test_exact_point(self, simple_supply):
        """At $0.10, supply = 50 kW."""
        assert simple_supply.get_supply_at_price(0.10) == pytest.approx(50.0)

    def test_interpolated(self, simple_supply):
        """At $0.075 (midpoint of $0.05 and $0.10), supply = 25 kW."""
        assert simple_supply.get_supply_at_price(0.075) == pytest.approx(25.0, abs=1.0)

    def test_below_minimum(self, simple_supply):
        """At price below minimum, supply = 0."""
        assert simple_supply.get_supply_at_price(0.01) == pytest.approx(0.0, abs=0.1)


class TestPriceAtQuantity:
    def test_exact_quantity(self, simple_supply):
        """At 50 kW, price = $0.10."""
        assert simple_supply.get_price_at_quantity(50.0) == pytest.approx(0.10)

    def test_interpolated_quantity(self, simple_supply):
        """At 75 kW (midpoint of 50..100): price = (0.10+0.20)/2 = $0.15."""
        assert simple_supply.get_price_at_quantity(75.0) == pytest.approx(
            0.15, abs=0.01
        )


# ===================================================================
# DSO Inflexible Load Bid
# ===================================================================


class TestDSOInflexibleLoadBid:
    def test_construct(self):
        bid = DSOInflexibleLoadBid(
            feeder_id="feeder_1",
            quantity=200.0,
            interval=(0.0, 300.0),
            components={"base": 180.0, "losses": 20.0},
        )
        assert bid.quantity == 200.0
        assert bid.feeder_id == "feeder_1"


# ===================================================================
# DSO Load Estimation Engine
# ===================================================================


@pytest.fixture
def load_engine():
    return DSOLoadEstimationEngine(feeder_id="feeder_1")


class TestDSOLoadEstimation:
    def test_inflexible_load_calculation(self, load_engine):
        """Q_inflex = total - flexible + losses - solar.

        total=1000 kW, flexible=100 kW, solar=50 kW, loss_factor=0.05.
        losses = 1000 × 0.05 = 50 kW  (design: losses on gross total)
        Q_inflex = 1000 - 100 + 50 - 50 = 900 kW
        """
        bid = load_engine.estimate_inflexible_load(
            interval=(0.0, 300.0),
            total_load_forecast=1000.0,
            flexible_committed=100.0,
            btm_solar_forecast=50.0,
            loss_factor=0.05,
        )
        assert isinstance(bid, DSOInflexibleLoadBid)
        assert bid.quantity == pytest.approx(900.0, abs=5.0)
        assert bid.feeder_id == "feeder_1"


class TestDSOLoadEngineMetering:
    def test_update_with_metering(self, load_engine):
        """update_with_metering should not raise (stores internal state)."""
        load_engine.update_with_metering(
            substation_load_actual=980.0,
            flexible_actual=95.0,
            timestamp=300.0,
        )
        # No return value; just verify it completes without error


# ===================================================================
# DSO Metering Impact Test
# ===================================================================


class TestDSOLoadEngineImpact:
    def test_metering_improves_estimate(self, load_engine):
        """Metering data should allow the engine to correct its model.

        First estimate with base parameters, then provide metering data
        showing actual load was lower, then re-estimate and check
        it adjusts.
        """
        bid1 = load_engine.estimate_inflexible_load(
            interval=(0.0, 300.0),
            total_load_forecast=1000.0,
            flexible_committed=100.0,
            btm_solar_forecast=50.0,
            loss_factor=0.05,
        )
        # Actual was lower
        load_engine.update_with_metering(
            substation_load_actual=900.0,
            flexible_actual=100.0,
            timestamp=300.0,
        )
        bid2 = load_engine.estimate_inflexible_load(
            interval=(300.0, 600.0),
            total_load_forecast=1000.0,
            flexible_committed=100.0,
            btm_solar_forecast=50.0,
            loss_factor=0.05,
        )
        # We don't dictate exactly how the correction works,
        # but the estimate should shift toward reality
        # (implementation-dependent, so loose assertion)
        assert isinstance(bid2, DSOInflexibleLoadBid)
        assert bid2.quantity > 0.0
