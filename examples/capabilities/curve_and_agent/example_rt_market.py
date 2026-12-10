# ============================================================================
# FILE: example_rt_market.py
# PURPOSE: End-to-end FY27 example. Dummy agents -> DSOs -> TSO -> price back
#          down, one day of 5-minute intervals.
#          The TSO clears with PySO against the generators in
#          tso_case_1bus.json (PySO's tests/testdata/tiny_uc_2.json with its
#          fixed load, hourly fuel limits and time keys removed).
#          Run:  pixi run python example_rt_market.py  (about 5 minutes)
# ============================================================================

import math
from pathlib import Path

import pandas as pd

from tesp_support.curve_and_agent.data_types import BidCurve, BidPoint, ClearingResult
from tesp_support.curve_and_agent.dso import DSO
from tesp_support.curve_and_agent.tso import INTERVAL_MINUTES, TSO

CASE = str(Path(__file__).with_name("tso_case_1bus.json"))  # 3 generators, 697 MW, one bus
START = pd.Timestamp("2025-01-01")
HOURS = 24
DEVICES_PER_AGENT = 1000  # each dummy agent stands for this many devices (its weight)


class DummyAgent:
    """Sends a demand curve that follows a daily load shape and shrinks as price rises."""

    def __init__(self, agent_id: str, base_kw: float):
        self.agent_id = agent_id
        self.base_kw = base_kw
        self.setpoint_kw = 0.0

    def bid(self, t: pd.Timestamp) -> BidCurve:
        hour = t.hour + t.minute / 60
        q = self.base_kw * (1.0 - 0.4 * math.cos(2 * math.pi * hour / 24))  # lowest at midnight, highest at noon
        # Highest price first: consume 70% at $0.20/kWh, 130% at $0.02/kWh.
        return BidCurve([BidPoint(0.20, 0.7 * q), BidPoint(0.02, 1.3 * q)])

    def on_cleared(self, result: ClearingResult) -> None:
        self.setpoint_kw = result.cleared_quantity  # would command the device here


def flat(kw: float):
    """An inflexible load that is the same at every time."""
    return lambda t: kw


def main() -> None:
    dsos, agents = [], {}  # agents: dso_id -> its dummy agents
    for i, inflexible_mw in enumerate([80+60], start=1):
        dso = DSO(f"dso{i}", inflexible_kw=flat(inflexible_mw * 1000))
        agents[dso.dso_id] = [DummyAgent(f"dso{i}_a{j}", base_kw=20 + 10 * j) for j in range(3)]
        dsos.append(dso)

    tso = TSO(CASE, START, START + pd.Timedelta(hours=HOURS))

    results = []
    for k in range(HOURS * 60 // INTERVAL_MINUTES):
        t = START + pd.Timedelta(minutes=k * INTERVAL_MINUTES)
        # 1) Agents send their curves to their DSO.
        for dso in dsos:
            for agent in agents[dso.dso_id]:
                dso.submit_bid(agent.agent_id, agent.bid(t), weight=DEVICES_PER_AGENT)
        # 2) Each DSO sends its one curve to the TSO.
        for dso in dsos:
            tso.submit_bid(dso.dso_id, dso.bid(t))
        # 3) Move PySO's clock. A new interval starts, so the TSO clears.
        tso.current_time = t
        # 4) Each DSO turns its result into its agents' shares, and passes them on.
        for dso in dsos:
            shares = dso.on_cleared(tso.results[dso.dso_id])
            for agent in agents[dso.dso_id]:
                agent.on_cleared(shares[agent.agent_id])
        results.append((tso.last_result.cleared_price, tso.last_result.cleared_quantity))

    per_hour = 60 // INTERVAL_MINUTES
    print("hour  price($/kWh)  cleared(MW)")
    for h in range(HOURS):
        block = results[h * per_hour:(h + 1) * per_hour]
        price = sum(p for p, _ in block) / len(block)
        mw = sum(q for _, q in block) / len(block) / 1000
        print(f"{h:4d}  {price:11.4f}  {mw:11.1f}")


if __name__ == "__main__":
    main()
