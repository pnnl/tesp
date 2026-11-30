# Copyright (C) 2026 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
"""Tests for the redesigned DSO entities: agent_redesign/dso.py (DO),
dmo.py (MO) and lse.py (LSE).

Parity tests compare against the original DSO+T classes in dsot/dso_market.py
and dsot/retail_market.py. Their schedule-server client is replaced by a dummy
so no server is needed.
"""

import datetime as dt
import json
import math

import numpy as np
import pytest

from tesp_support.agent_redesign import bid_formulation as bidding
from tesp_support.tesp_support.agent_redesign.mo import (
    ClearingType,
    DemandCurve,
    DistributionMarketOperator,
    RetailPriceForecast,
    SupplyCurve,
    clear_curves,
)
from tesp_support.tesp_support.agent_redesign.do import (
    DistributionSystemOperator,
    PopulationModel,
    TransformerParameters,
)
from tesp_support.agent_redesign.lse import (
    InflexibleLoadEstimator,
    LoadServingEntity,
    Tariff,
    WholesalePriceForecaster,
    quadratic_wholesale_bid,
)

# ---------------------------------------------------------------- fixtures
TOC = {
    'OperatingPeriod': 24 * 60, 'timeStep': 1, 'Tamb': 30, 'delta_T_TO_init': 25, 'delta_T_W_init': 25,
    'BP': 100000, 'toc_A': 1, 'toc_B': 1, 'Base_Year': 180000 / 8760, 'P_Rated': 2.5e6,
    'NLL_rate': 0.3, 'LL_rate': 1.0, 'Sec_V': 69000, 'TOU_TOR': 1.25 * 60, 'TOU_GR': 5,
    'Oil_n': 0.8, 'Wind_m': 0.8, 'delta_T_TOR': 55, 'delta_T_ave_wind_R': 65,
}

DSO_CONFIG = {
    'bus': 1, 'windowLength': 48, 'pricecap': 1.0, 'num_samples': 1000, 'DSO_Q_max': 20000.0,
    'quadratic': False, 'transformer_degradation': False, 'distribution_charge_rate': 0.04,
    'dso_retail_scaling': 1.25, 'number_of_customers': 1000, 'number_of_gld_homes': 100,
    'RCI_customer_count_mix': {'residential': 0.8, 'commercial': 0.15, 'industrial': 0.05},
    'serverPort': 0,
}

RETAIL_CONFIG = dict(TOC, **{
    'basecase': False, 'load_flexibility': True, 'num_samples': 1000, 'pricecap': 1.29,
    'Q_max': 20000.0, 'maxPuLoading': 1.5, 'windowLength': 48, 'serverPort': 0,
})

BIDS = {
    'hvac_1': [[0.0, 0.30], [2.0, 0.12], [2.0, 0.10], [4.0, 0.02]],
    'hvac_2': [[1.0, 0.25], [3.0, 0.11], [3.0, 0.09], [5.0, 0.03]],
    'ev_1': [[0.0, 0.20], [6.6, 0.05]],
}

WEDNESDAY_NOON = dt.datetime(2016, 8, 3, 12, 0)


class _DummyClient:
    def __init__(self, port):
        self.proxy = None


@pytest.fixture
def dsot(monkeypatch):
    """The original DSO+T market classes, without a schedule server."""
    from tesp_support.dsot import dso_market, retail_market
    monkeypatch.setattr(dso_market, "DataClient", _DummyClient)
    monkeypatch.setattr(retail_market, "DataClient", _DummyClient)
    return dso_market, retail_market


def _mo(weight=1.0, **kwargs):
    mo = DistributionMarketOperator("Retail_1", RETAIL_CONFIG['pricecap'], default_weight=weight, **kwargs)
    for pid in BIDS:
        mo.register(pid)
    return mo


# ---------------------------------------------------------------- DO
def test_population_scale_and_reference_mode():
    pop = PopulationModel.from_dso_config(DSO_CONFIG)
    assert pop.has_feeders
    assert pop.scale == pytest.approx(1000 * 0.8 / 100)
    assert pop.to_modeled(pop.scale * 10.0 + 50.0, 50.0) == pytest.approx(10.0)
    assert PopulationModel(1000, 0.8, 0.0).scale == 1.0


def test_rolling_load_window_matches_dsot_length():
    do = DistributionSystemOperator("sub", 100.0, population=PopulationModel(10, 1.0, 10))
    for kw in range(1, 15):
        do.set_substation_load(f"+{kw * 1000}+0j VA")   # GridLAB-D publishes VA
        do.sample_substation_load()
    assert do.substation_load_mean_kw == pytest.approx(np.mean(range(4, 15)))   # last 11 samples


def test_congestion_adder_and_capacity_checks():
    do = DistributionSystemOperator("sub", 100.0, congestion_price=0.01)
    adder = do.network_price_adder([0.0, 100.0, 120.0])
    assert adder.tolist() == pytest.approx([0.0, 0.0, 0.2])
    checks = do.validate_schedule([90.0, 120.0, 200.0])
    assert [c.congested for c in checks] == [False, True, True]
    assert [c.within_limit for c in checks] == [True, True, False]


def test_transformer_owning_cost_matches_dsot(dsot):
    dso_market, _ = dsot
    n, max_pu = 10, 1.5
    old = dso_market.DSOMarket(DSO_CONFIG, "DSO_1")
    dollars, _ = old.generate_TOC(60, max_pu, n, TOC)
    # DSO+T evaluates sample i at loading (i + 1) * max_pu / n
    pu = (np.arange(n) + 1) * max_pu / n
    new = TransformerParameters.from_toc_dict(TOC)
    assert new.owning_cost_per_hour(pu) == pytest.approx(dollars, rel=1e-9)
    assert new.aging_factor(pu) / 24.0 == pytest.approx(old.Feqa_T, rel=1e-9)


def test_transformer_adder_is_a_valid_supply_adder():
    transformer = TransformerParameters.from_toc_dict(TOC)
    do = DistributionSystemOperator("sub", 1000.0, transformer=transformer, transformer_degradation=True)
    q = np.linspace(0.0, do.supply_limit_kw, 50)
    adder = do.network_price_adder(q)
    assert adder[0] == 0.0
    assert np.all(np.diff(adder) >= 0.0)
    # default: DSO+T average owning cost per delivered kWh (above the light-load guard)
    assert float(do.network_price_adder(1000.0)) == pytest.approx(
        do.owning_cost_per_hour(1000.0)[0] / 1000.0, rel=1e-3)
    marginal = DistributionSystemOperator("sub", 1000.0, transformer=transformer, transformer_degradation=True,
                                          transformer_pricing="marginal")
    assert float(marginal.network_price_adder(1000.0)) > float(do.network_price_adder(1000.0))


def test_do_from_dsot_config_registers_meters():
    do = DistributionSystemOperator.from_dsot_config(
        "sub", DSO_CONFIG, RETAIL_CONFIG, {"m1": {"participating": True}, "m2": {"participating": False}})
    assert do.capacity_kw == 20000.0 and do.supply_limit_kw == 30000.0
    assert do.participating_meters() == ["m1"]
    do.read_meter("m1", 2.0, hours=0.5)
    assert do.reset_energy() == {"m1": 1.0, "m2": 0.0}


# ---------------------------------------------------------------- clearing
def _flat_demand(q, n=100, hi=1.0):
    prices = np.linspace(hi, 0.0, n)
    return DemandCurve(prices, np.full(n, float(q)))


def test_vertical_demand_clears_at_supply_price():
    supply = SupplyCurve(np.array([0.0, 100.0]), np.array([0.05, 0.15]), 100.0, 0.05)
    price, qty, limited = clear_curves(_flat_demand(40.0), supply.price_at, supply.limit_kw)
    assert (price, qty, limited) == (pytest.approx(0.09), pytest.approx(40.0), False)


def test_demand_above_supply_limit_is_scarce():
    supply = SupplyCurve.flat(0.1, 100.0)
    price, qty, limited = clear_curves(_flat_demand(150.0), supply.price_at, supply.limit_kw, price_cap=0.5)
    assert (price, qty, limited) == (0.5, 100.0, True)


def test_responsive_demand_crosses_flat_supply():
    mo = _mo()
    mo.open_rt()
    for pid, bid in BIDS.items():
        mo.submit_bid_rt(pid, bid)
    result = mo.clear_rt(SupplyCurve.flat(0.10, 100.0))
    assert result.price == pytest.approx(0.10, abs=1e-6)
    expected = sum(bidding.bid_to_quantity(b, result.price) for b in BIDS.values())
    assert result.quantity == pytest.approx(expected, rel=1e-3)
    assert result.clear_type == ClearingType.UNCONGESTED


def test_supply_curve_rejects_decreasing_prices():
    with pytest.raises(ValueError):
        SupplyCurve(np.array([0.0, 1.0]), np.array([0.2, 0.1]), 1.0, 0.2)


# ---------------------------------------------------------------- MO
def test_mo_requires_registration_and_open_market():
    mo = _mo()
    with pytest.raises(RuntimeError):
        mo.submit_bid_rt('hvac_1', BIDS['hvac_1'])
    mo.open_rt()
    with pytest.raises(KeyError):
        mo.submit_bid_rt('stranger', BIDS['hvac_1'])
    with pytest.raises(ValueError):
        mo.submit_bid_rt('hvac_1', [[2.0, 0.1], [1.0, 0.2]])     # quantity decreases


def test_weights_scale_participants_not_inflexible_load():
    mo = _mo(weight=10.0)
    mo.open_rt()
    mo.submit_bid_rt('hvac_1', BIDS['hvac_1'])
    mo.submit_inflexible_rt('industrial', 500.0)
    demand = mo.demand_curve_rt()
    assert demand.quantity_at(0.20) == pytest.approx(10.0 * bidding.bid_to_quantity(BIDS['hvac_1'], 0.20) + 500.0)


def test_congestion_surcharge():
    mo = _mo()
    mo.open_rt()
    mo.submit_inflexible_rt('load', 120.0)
    supply = SupplyCurve(np.array([0.0, 100.0, 150.0]), np.array([0.1, 0.1, 0.2]), 100.0, 0.1)
    result = mo.clear_rt(supply)
    assert result.clear_type == ClearingType.CONGESTED
    assert result.congestion_surcharge == pytest.approx(0.04)


def test_da_clearing_updates_price_forecast():
    mo = _mo(window_length=4)
    mo.open_da(WEDNESDAY_NOON)
    mo.submit_bids_da('hvac_1', [BIDS['hvac_1']] * 4)
    results = mo.clear_da([SupplyCurve.flat(p, 100.0) for p in (0.05, 0.10, 0.15, 0.20)])
    assert [r.start.hour for r in results] == [12, 13, 14, 15]
    assert mo.price_forecast.forecast == pytest.approx([0.10, 0.15, 0.20, 0.05], abs=1e-3)
    assert len(mo.cleared_quantities_da('hvac_1')) == 4
    assert mo.upper_price < mo.price_cap


def test_price_forecast_smoothing_matches_dsot():
    old = np.linspace(0.05, 0.10, 48)
    new = np.linspace(0.08, 0.02, 48)
    forecast = RetailPriceForecast(48, initial=old.tolist())
    # DSO+T Forecasting.set_retail_price_forecast after the first run
    alpha = 0.2 / np.flip(np.arange(1, 49)) ** 0.5
    expected = np.roll(old - alpha * (old - new), -1)
    assert forecast.update(new) == pytest.approx(expected.tolist())


def test_retail_clearing_matches_dsot(dsot):
    _, retail_market = dsot
    old = retail_market.RetailMarket(dict(RETAIL_CONFIG), "Retail_1")
    old.clean_bids_RT()
    mo = _mo()
    mo.open_rt()
    for pid, bid in BIDS.items():
        old.curve_aggregator_RT('Buyer', bid, pid)
        mo.submit_bid_rt(pid, bid)
    old.curve_aggregator_RT('Buyer', [[3.0, old.price_cap], [3.0, 0.0]], 'uncontrollable load')
    mo.submit_inflexible_rt('uncontrollable load', 3.0)

    seller = old.curve_seller_RT
    seller.quantities = np.linspace(0.0, 30.0, old.num_samples)
    seller.prices = np.full(old.num_samples, 0.10)
    _, old_price, old_qty, _ = old.clear_market(old.curve_buyer_RT, seller, False, 20.0)

    new = mo.clear_rt(SupplyCurve.flat(0.10, 30.0, 20.0))
    assert new.price == pytest.approx(old_price, abs=2e-3)
    assert new.quantity == pytest.approx(old_qty, rel=0.02)


# ---------------------------------------------------------------- LSE
def test_tariff_and_forecaster_match_dsot(dsot):
    dso_market, _ = dsot
    old = dso_market.DSOMarket(DSO_CONFIG, "DSO_1")
    tariff = Tariff(1.25, 0.04)
    assert float(tariff.retail(0.03)) == pytest.approx(old.retail_rate(0.03))
    assert float(tariff.wholesale(0.10)) == pytest.approx(old.retail_rate_inverse(0.10))
    fc = WholesalePriceForecaster.from_dsot_config(DSO_CONFIG)
    np.testing.assert_allclose(fc.curve_a, old.curve_a)
    np.testing.assert_allclose(fc.curve_b, old.curve_b)
    np.testing.assert_allclose(fc.curve_c, old.curve_c)


def test_trial_clearing_matches_dsot(dsot):
    dso_market, _ = dsot
    old = dso_market.DSOMarket(DSO_CONFIG, "DSO_1")
    old.update_wholesale_node_curve()
    old.clean_bids_RT()
    mo = _mo(weight=50.0)
    mo.open_rt()
    for pid, bid in BIDS.items():
        mo.submit_bid_rt(pid, bid)
    mo.submit_inflexible_rt('uncontrollable load', 8000.0)
    demand = mo.demand_curve_rt()

    retail_curve = dso_market.Curve(mo.price_cap, mo.num_samples)
    retail_curve.prices, retail_curve.quantities = demand.prices.copy(), demand.quantities.copy()
    retail_curve.uncontrollable_only = False
    old.curve_aggregator_DSO_RT(retail_curve, old.DSO_Q_max)
    day, hour = WEDNESDAY_NOON.weekday(), WEDNESDAY_NOON.hour
    old.set_Pwclear_RT(hour, day)

    lse = LoadServingEntity.from_dsot_config("LSE_1", DSO_CONFIG, RETAIL_CONFIG)
    trial = lse.trial_clear_rt(demand, WEDNESDAY_NOON)
    assert trial.price == pytest.approx(old.Pwclear_RT, rel=0.01)
    assert trial.quantity == pytest.approx(old.trial_cleared_quantity_RT, rel=0.01)
    assert lse.default_lmp == trial.price


def test_trial_clearing_uses_wholesale_result_once_available():
    lse = LoadServingEntity.from_dsot_config("LSE_1", DSO_CONFIG, RETAIL_CONFIG)
    lse.set_cleared_q_rt(json.dumps(12.0))
    lse.set_lmp_rt(json.dumps([35.0]))
    trial = lse.trial_clear_rt(_flat_demand(1.0), WEDNESDAY_NOON)
    assert trial.quantity == 12000.0
    assert trial.price == pytest.approx(float(lse.forecaster.price(12000.0, 2, 12)))
    lse.price_source = "lmp"
    assert lse.trial_clear_rt(_flat_demand(1.0), WEDNESDAY_NOON).price == pytest.approx(0.035)


def test_supply_curve_adds_network_adder_and_caps_price():
    lse = LoadServingEntity("LSE_1", Tariff(1.25, 0.04), WholesalePriceForecaster.from_dsot_config(DSO_CONFIG),
                            retail_price_cap=0.5, num_samples=31)
    do = DistributionSystemOperator("sub", 100.0, congestion_price=0.01)
    supply = lse.supply_curve(0.04, do)
    assert supply.base_price == pytest.approx(0.09)
    assert supply.limit_kw == pytest.approx(150.0)
    assert float(supply.price_at(100.0)) == pytest.approx(0.09)
    assert float(supply.price_at(150.0)) == pytest.approx(0.5)      # 0.09 + 0.5 capped


def test_tou_rate_uses_tou_price():
    lse = LoadServingEntity("LSE_1", Tariff(), WholesalePriceForecaster.from_dsot_config(DSO_CONFIG), 1.0,
                            rate="TOU", tou_price=lambda t: 0.2 if t.hour >= 16 else 0.08)
    do = DistributionSystemOperator("sub", 100.0)
    assert lse.supply_curve(0.0, do, WEDNESDAY_NOON).base_price == 0.08
    with pytest.raises(ValueError):
        LoadServingEntity("x", Tariff(), lse.forecaster, 1.0, rate="TOU")


def test_inflexible_rt_interpolation_matches_dsot():
    est = InflexibleLoadEstimator(window_length=3)
    est.estimate_da(loads={"wh": [10, 22, 30], "zip": [2, 2, 2]}, generation={"pv": [0, 0, 6]},
                    meter_of={"wh": "m1", "zip": "m1", "pv": "m1"})
    assert est.hourly_kw == [12.0, 24.0, 26.0]
    assert est.by_meter_kw["m1"].tolist() == [12.0, 24.0, 26.0]
    # DSO+T: load_base starts at hour 0 and adds (h1 - h0) / 12 at every RT bid
    assert [est.next_rt() for _ in range(3)] == pytest.approx([13.0, 14.0, 15.0])


def test_reference_mode_rolls_and_applies_one_error():
    est = InflexibleLoadEstimator(window_length=4)
    est.set_reference([1.0, 2.0, 3.0, 4.0])
    assert est.estimate_from_reference(error_std=0.0) == [2.0, 3.0, 4.0, 1.0]


def test_quadratic_bid_matches_dsot(dsot):
    _, retail_market = dsot
    old = retail_market.RetailMarket(dict(RETAIL_CONFIG), "Retail_1")
    curve = retail_market.Curve(0.5, 100)
    curve.prices = np.linspace(0.5, 0.0, 100)
    curve.quantities = np.linspace(1000.0, 5000.0, 100)
    expected = old.convert_2_AMES_quadratic_BID(curve, 3000.0, 0.05, c_type='RT')
    bid = quadratic_wholesale_bid(np.linspace(1000.0, 5000.0, 100), np.linspace(0.5, 0.0, 100), 3000.0)
    assert list(bid.to_dict().values()) == pytest.approx(expected)
    assert quadratic_wholesale_bid([1.0] * 10, np.linspace(0.5, 0.0, 10), 3000.0).unresp_mw == 3.0


def test_rt_wholesale_bid_correction():
    lse = LoadServingEntity("LSE_1", Tariff(), WholesalePriceForecaster.from_dsot_config(DSO_CONFIG), 1.29,
                            responsive_wholesale_bids=False)
    bid = lse.wholesale_bid_rt(_flat_demand(5000.0), retail_cleared_kw=5000.0, measured_kw=4500.0,
                               industrial_kw=200.0)
    assert lse.rt_bid_correction_kw == pytest.approx(300.0)
    assert bid.unresp_mw == pytest.approx(4.7)


def test_da_wholesale_bid_selects_next_day():
    lse = LoadServingEntity("LSE_1", Tariff(), WholesalePriceForecaster.from_dsot_config(DSO_CONFIG), 1.29,
                            da_quantity_correction=lambda q, offset, day: [x + offset for x in q])
    demands = [_flat_demand(1000.0 * i) for i in range(48)]
    payload = lse.wholesale_bid_da(demands, [1000.0 * i for i in range(48)], dt.datetime(2016, 8, 3, 10, 0))
    # 10:00 window: indices 14..37 are the next day; the correction adds the offset (14)
    assert payload["unresp_mw"] == pytest.approx([i + 14.0 for i in range(14, 38)])
    assert set(payload) == {"unresp_mw", "resp_max_mw", "resp_c2", "resp_c1", "resp_c0", "resp_deg"}


def test_settlement():
    lse = LoadServingEntity("LSE_1", Tariff(), WholesalePriceForecaster.from_dsot_config(DSO_CONFIG), 1.29)
    lse.settle({"m1": 2.0}, 0.1)
    assert lse.settle({"m1": 1.0, "m2": 3.0}, 0.2) == pytest.approx({"m1": 0.4, "m2": 0.6})


# ---------------------------------------------------------------- one market cycle
def test_rt_cycle_with_all_three_entities():
    do = DistributionSystemOperator.from_dsot_config("sub", DSO_CONFIG, RETAIL_CONFIG)
    mo = DistributionMarketOperator.from_dsot_config("Retail_1", RETAIL_CONFIG, default_weight=do.population.scale)
    lse = LoadServingEntity.from_dsot_config("LSE_1", DSO_CONFIG, RETAIL_CONFIG)
    lse.inflexible.set_hourly([1000.0] * 48)
    lse.industrial_forecast_kw = np.full(48, 2000.0)
    for pid in BIDS:
        mo.register(pid)

    mo.open_rt(WEDNESDAY_NOON)
    for pid, bid in BIDS.items():
        mo.submit_bid_rt(pid, bid)
    mo.submit_inflexible_rt('inflexible', lse.inflexible.next_rt(), weight=do.population.scale)
    mo.submit_inflexible_rt('industrial', lse.industrial_rt_kw())
    demand = mo.demand_curve_rt()

    lse.trial_clear_rt(demand, WEDNESDAY_NOON, do.capacity_kw)
    result = mo.clear_rt(lse.supply_curve_rt(do, WEDNESDAY_NOON))
    assert result.clear_type == ClearingType.UNCONGESTED
    assert result.price == pytest.approx(float(lse.tariff.retail(lse.trial_rt.price)), abs=2e-3)
    for pid in BIDS:
        assert 0.0 <= mo.cleared_quantity_rt(pid) <= max(q for q, _ in BIDS[pid])
    assert do.population.to_modeled(result.quantity, lse.industrial_rt_kw()) == pytest.approx(
        1000.0 + sum(mo.cleared_quantity_rt(p) for p in BIDS), rel=1e-3)

    bid = lse.wholesale_bid_rt(demand, result.quantity, measured_kw=result.quantity - 2000.0,
                               industrial_kw=2000.0, limit_kw=do.supply_limit_kw)
    assert bid.unresp_mw > 0.0 and math.isfinite(bid.resp_c1)
