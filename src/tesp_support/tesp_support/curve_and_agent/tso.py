# ============================================================================
# FILE: tso.py
# PURPOSE: FY27 TSO. One real-time energy market on one bus, cleared by PySO
#          every 5 minutes.
# ============================================================================
"""FY27 TSO: a PySO market that clears the DSOs' curves every 5 minutes.

The TSO only takes and gives data. It doesn't call the DSOs; whatever runs
the simulation (a loop now, HELICS federates later) does that:

  1. each DSO's curve goes in with ``submit_bid`` (the latest one counts),
  2. setting ``tso.current_time`` moves PySO's clock; each new interval it
     reaches is cleared against the generators in an Egret case,
  3. ``results`` gives each DSO its price and quantity from the latest clearing.
"""

import pandas as pd
from pyso.marketmodels.basic_market import BasicMarket

from .data_types import BidCurve, ClearingResult
from .markets.market_operator import MarketOperator

INTERVAL_MINUTES = 5

# PySO timing for one interval: "clearing" (instant) at the start, then "idle".
# PySO needs at least two states, and only runs the callbacks named here.
RT_TIMING = {
    "market_interval": INTERVAL_MINUTES,
    "time_unit": "minute",
    "timing": [
        {"name": "clearing", "start_time": 0, "on_enter": "clear_market"},
        {"name": "idle", "start_time": 0},
    ],
}


class TSO(BasicMarket):
    """Real-time energy market for FY27.

    Args:
        case: Egret case with the generators (see ``MarketOperator``).
        start_time: First interval.
        end_time: The market stops at this time.
        solver: Solver Egret should use.
    """

    def __init__(self, case, start_time, end_time, solver: str = "cbc"):
        self.mo = MarketOperator(case, INTERVAL_MINUTES, solver)
        self.last_result = ClearingResult()  # the whole market's latest result
        super().__init__("tso_rt_energy", RT_TIMING, pd.Timestamp(start_time), pd.Timestamp(end_time),
                         self.mo.em, restart_manager={"enabled": False})

    def submit_bid(self, dso_id: str, bid: BidCurve) -> None:
        """Keep the DSO's latest curve for the next clearing."""
        self.mo.submit_bid(dso_id, bid)

    @property
    def results(self) -> dict[str, ClearingResult]:
        """Each DSO's result from the latest clearing."""
        return self.mo.propagate_results()

    def clear_market(self, event) -> None:
        """PySO callback, run on entering 'clearing'."""
        self.last_result = self.mo.clear_market(self.current_time)
