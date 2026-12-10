# ============================================================================
# FILE: market_operator.py
# PURPOSE: Clears demand curves against the generators in an Egret case,
#          using PySO's EnergyMarket for the solve.
# ============================================================================
"""Market Operator: demand curves in, one price and each bidder's quantity out.

The MarketOperator keeps the latest demand curve from each participant. It is
also PySO's ``DataProvider`` for the market: ``get_model`` turns the case's
generators plus the current curves into an Egret model, and PySO's
``EnergyMarket`` solves it.

Each curve becomes a stack of Egret price-responsive loads:
  * the first point's quantity is wanted at any price (a fixed load);
  * every later segment is one block, priced at the segment's middle price,
    which is served only if the market price is below that block's price.

Units: curves are kW and $/kWh. Egret works in MW and $/MWh. The conversion
happens in this file and nowhere else.

This replaces the in-house supply-curve clearing in
``legacy_market_operator.LegacyMarketOperator``, which is deprecated.
"""

import logging

import pandas as pd
from egret.data.model_data import ModelData
from pyso.engine import DataProvider, EnergyMarket

from ..abstractions.market_operator import AbstractMarketOperator
from ..data_types import BidCurve, ClearingResult

KW_PER_MW = 1000.0


class MarketOperator(AbstractMarketOperator, DataProvider):
    """Clears demand curves with PySO, one interval at a time.

    Args:
        case: Egret model data (file path, dict or ``ModelData``) holding the
            buses and generators. Its loads are ignored: demand comes from
            the bids. Every bid is placed on the case's reference bus, which
            is enough for FY27's single bus. Values must be scalars, not time
            series, because the solve interval is set here.
        interval_minutes: Length of one market interval.
        solver: Solver Egret should use.
    """

    def __init__(self, case, interval_minutes: int = 5, solver: str = "cbc"):
        self.case = ModelData(case).clone()  # our own copy; the caller's case is left alone
        self.case.data["elements"].pop("load", None)
        self.bus = self.case.data["system"]["reference_bus"]
        self.bids: dict[str, BidCurve] = {}
        self.results: dict[str, ClearingResult] = {}
        self._owner: dict[str, str] = {}  # Egret load name -> participant id
        # Egret sets its own logger to INFO and reports every model build.
        logging.getLogger("egret").setLevel(logging.WARNING)
        # PySO's defaults otherwise: a unit-commitment solve, then a pricing
        # re-solve with commitments fixed to get the price.
        self.em = EnergyMarket(self, config={
            "time": {"window": 1, "lookahead": 0, "min_freq": interval_minutes},
            "solve_arguments": {"solver": solver, "kwargs": {"solver_tee": False}},
            "logging": {"level": "WARNING", "print_config": False},
        })

    def submit_bid(self, participant_id: str, bid: BidCurve) -> None:
        self.bids[participant_id] = bid

    def clear_market(self, start: pd.Timestamp) -> ClearingResult:
        """Clear the current bids for the interval that begins at ``start``."""
        self.em.get_model(start)  # calls self.get_model
        self.em.update_initial_conditions(self.em.mdl_sol)  # generators start where the last interval left them
        self.em.solve_model()
        return self._read_results(self.em.mdl_sol)

    def propagate_results(self) -> dict[str, ClearingResult]:
        return self.results

    # --- PySO DataProvider ---
    def get_model(self, daterange: pd.DatetimeIndex) -> ModelData:
        """The case's generators plus one price-responsive load per curve block."""
        md = self.case.clone()
        md.data["system"]["time_keys"] = [str(t) for t in daterange]
        loads = md.data["elements"]["load"] = {}
        self._owner = {}
        for who, curve in self.bids.items():
            for i, (mw, price) in enumerate(_blocks(curve)):
                name = f"{who}#{i}"
                loads[name] = {"bus": self.bus, "in_service": True, "p_load": mw}
                if price is not None:
                    loads[name]["p_price"] = price
                self._owner[name] = who
        return md

    def _read_results(self, solution: ModelData) -> ClearingResult:
        elements = solution.data["elements"]
        price = _first(elements["bus"][self.bus]["lmp"]) / KW_PER_MW
        served_kw = dict.fromkeys(self.bids, 0.0)
        for name, load in elements.get("load", {}).items():
            served_mw = _first(load["p_load"]) - _first(load.get("p_load_shed", 0.0))
            served_kw[self._owner[name]] += served_mw * KW_PER_MW
        self.results = {who: ClearingResult(cleared_price=price, cleared_quantity=kw)
                        for who, kw in served_kw.items()}
        return ClearingResult(cleared_price=price, cleared_quantity=sum(served_kw.values()))


def _blocks(curve: BidCurve) -> list[tuple[float, float | None]]:
    """Split a demand curve into (MW, $/MWh) blocks. The first block has no price."""
    pts = sorted(curve.points, key=lambda p: -p.price)
    if not pts:
        return []
    blocks = [(pts[0].quantity / KW_PER_MW, None)]
    for hi, lo in zip(pts, pts[1:]):
        width = lo.quantity - hi.quantity
        if width > 0:
            blocks.append((width / KW_PER_MW, 0.5 * (hi.price + lo.price) * KW_PER_MW))
    return blocks


def _first(value) -> float:
    """First value of an Egret time series (or the value itself if it is a scalar)."""
    return float(value["values"][0]) if isinstance(value, dict) else float(value)
