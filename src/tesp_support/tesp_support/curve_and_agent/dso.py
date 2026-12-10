# ============================================================================
# FILE: dso.py
# PURPOSE: FY27 DSO. No retail market: it adds up its device agents' bid
#          curves for the TSO, then turns the TSO's price into each agent's
#          quantity.
# ============================================================================
"""FY27 DSO.

The DSO only takes and gives data. It doesn't call the TSO or the agents;
whatever runs the simulation (a loop now, HELICS federates later) does that:

  1. each agent's curve goes in with ``submit_bid`` (the latest one counts),
  2. ``bid(t)`` gives the DSO's one curve for the TSO,
  3. ``on_cleared(result)`` turns the TSO's result into each agent's share.
"""

from typing import Callable

import pandas as pd

from .data_types import BidCurve, ClearingResult, add_curves


class DSO:
    """Adds up device-agent curves and passes the TSO's price back down.

    Args:
        dso_id: Name the TSO knows this DSO by.
        inflexible_kw: Function of time giving the load (kW) that doesn't
            respond to price, e.g. a forecast. Default: no such load.
    """

    def __init__(self, dso_id: str, inflexible_kw: Callable[[pd.Timestamp], float] = lambda t: 0.0):
        self.dso_id = dso_id
        self.inflexible_kw = inflexible_kw
        self.agent_bids: dict[str, tuple[BidCurve, float]] = {}  # agent id -> (latest curve, weight)

    def submit_bid(self, agent_id: str, bid: BidCurve, weight: float = 1.0) -> None:
        """Keep the agent's latest curve.

        Args:
            agent_id: Who is bidding.
            bid: The agent's curve for one device.
            weight: How many devices the agent stands for (population scale).
        """
        self.agent_bids[agent_id] = (bid, weight)

    def bid(self, t: pd.Timestamp) -> BidCurve:
        """This DSO's curve for the TSO: each agent's curve times its weight,
        added up, plus the inflexible load at time ``t``."""
        curves = [curve.scaled(weight) for curve, weight in self.agent_bids.values()]
        return add_curves(curves, base_kw=self.inflexible_kw(t))

    def on_cleared(self, result: ClearingResult) -> dict[str, ClearingResult]:
        """Each agent's share of the TSO's result: the TSO's price, and the
        quantity the agent's own curve asks for at that price (one device,
        not times its weight).

        The price is the signal. The shares can add up to a little more or
        less than the TSO's quantity for this DSO; see "Open issues" in
        design/curve_and_agent/fy27_ai_exploration_12-8/README.md.
        """
        price = result.cleared_price
        return {
            agent_id: ClearingResult(cleared_price=price, cleared_quantity=curve.quantity_at(price))
            for agent_id, (curve, _) in self.agent_bids.items()
        }
