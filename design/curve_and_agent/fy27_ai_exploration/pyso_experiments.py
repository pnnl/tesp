"""PySO experiments: three small checks of claims in pyso_offload.md.

STATUS: written but NOT YET RUN (execution was blocked in the session that wrote it).
Expect to fix small things (for example Egret branch fields in E2).

Needs: the pixi environment's packages (PySO from GitLab 0.2.8) plus Egret and a solver.
    python -m venv --system-site-packages /tmp/pyso_check   # created from the pixi python
    /tmp/pyso_check/bin/python -m pip install gridx-egret    # public Egret; may differ from NAERM's
    cd /tmp && /tmp/pyso_check/bin/python -I /path/to/pyso_experiments.py
cbc must be on PATH (the pixi environment has one). Run from /tmp: PySO may write files into the working directory.
Does not touch the repo.
"""
import itertools
import sys
import traceback

import pandas as pd
from egret.data.model_data import ModelData
from pyso.engine import EnergyMarket
from pyso.marketmodels.basic_market import BasicMarket
from pyso.parsers.abstract_provider import DataProvider

# curves: (price $/kWh, quantity kW). Supply = (price, cumulative kW). Demand = price descending, qty ascending.
SUPPLY = [(0.02, 20), (0.10, 120), (0.20, 200)]
DEMAND = {"dso1": [(0.20, 50), (0.05, 100)], "dso2": [(0.20, 30), (0.05, 80)]}
INFLEX = {"dso1": 40.0, "dso2": 20.0}

ENGINE_CFG = {
    "time": {"window": 1, "lookahead": 0, "min_freq": 5},
    "simulation": {"price_model": None, "egret_model_persistence": False,
                   "constraint_monitor": {"enabled": False}},
    "solve_arguments": {"solver": "cbc", "kwargs": {"relaxed": True, "solver_tee": False}},
    "logging": {"level": "WARNING", "print_config": False},
}


def gen(bus, width, price):
    return {"generator_type": "thermal", "bus": bus, "in_service": True, "p_min": 0.0, "p_max": width,
            "p_cost": {"data_type": "cost_curve", "cost_curve_type": "piecewise",
                       "values": [(0.0, 0.0), (width, width * price)]},
            "ramp_up_60min": 1e6, "ramp_down_60min": 1e6, "min_up_time": 0, "min_down_time": 0,
            "initial_status": 1, "initial_p_output": 0.0}


def load_fixed(bus, q, n):
    return {"bus": bus, "in_service": True, "p_load": {"data_type": "time_series", "values": [q] * n}}


def load_block(bus, q, price, n):  # Egret-native price-responsive load = a demand bid block
    d = load_fixed(bus, q, n)
    d["p_price"] = {"data_type": "time_series", "values": [price] * n}
    return d


def supply_gens(bus, supply=SUPPLY):
    out, prev = {}, 0.0
    for i, (p, cum) in enumerate(sorted(supply, key=lambda x: x[0])):
        out[f"supply_{i}"] = gen(bus, cum - prev, p)
        prev = cum
    return out


def blocks(curve, k):
    """Split each linear segment of a demand curve into k blocks at their mid prices."""
    pts = sorted(curve, key=lambda p: -p[0])
    out = []
    for (hp, hq), (lp, lq) in zip(pts, pts[1:]):
        w = (lq - hq) / k
        for j in range(k):
            out.append((w, hp + (lp - hp) * (j + 0.5) / k))
    return pts[0][1], out  # (inelastic base, [(width, price)])


def md(buses, loads, gens, branches=None, n=1, ref="bus"):
    top = max([g["p_cost"]["values"][1][1] / max(g["p_max"], 1e-9) for g in gens.values()] + [1.0])
    elements = {"bus": {b: {} for b in buses}, "load": loads, "generator": gens}
    if branches:
        elements["branch"] = branches
    return ModelData({"system": {"time_keys": [f"2025-01-01 00:{5*i:02d}:00" for i in range(n)], "baseMVA": 1.0,
                                 "reference_bus": ref, "reference_bus_angle": 0.0,
                                 "load_mismatch_cost": 100.0 * top},
                      "elements": elements})


class Provider(DataProvider):
    def __init__(self, builder):
        self.builder = builder

    def get_model(self, daterange):
        return self.builder(len(daterange))


def clear(builder, cfg=ENGINE_CFG):
    em = EnergyMarket(Provider(builder), config=cfg)
    em.get_model("2025-01-01 00:00:00")
    em.solve_model()
    return em.mdl_sol


def lmp(sol, bus):
    return float(sol.data["elements"]["bus"][bus]["lmp"]["values"][0])


def supply_served(sol):
    return sum(float(g["pg"]["values"][0]) for n, g in sol.data["elements"]["generator"].items() if n.startswith("supply_"))


def analytic(k=None):
    """Reference: scan prices for the intersection of total supply and (linearly interpolated) demand."""
    def D(p):
        t = 0.0
        for d, c in DEMAND.items():
            pts = sorted(c, key=lambda x: -x[0])
            (hp, hq), (lp, lq) = pts[0], pts[1]
            q = hq if p >= hp else lq if p <= lp else hq + (lq - hq) * (hp - p) / (hp - lp)
            t += q + INFLEX[d]
        return t

    def S(p):
        return sum(cum - prev for (pp, cum), (_, prev) in zip(sorted(SUPPLY), [(0, 0)] + sorted(SUPPLY)) if pp <= p)
    best = min((abs(D(p / 10000) - S(p / 10000)), p / 10000) for p in range(1, 3000))
    return best[1], D(best[1]), S(best[1])


# ----------------------------------------------------------------------------------------------
def e1():
    print("== E1 single bus: the repo's encoding vs Egret-native demand bids")
    BUS = "bus"

    def repo_style(n):  # fixed load = largest qty + one 'curtailment generator' per segment at mid price
        gens, loads = supply_gens(BUS), {}
        for d, c in DEMAND.items():
            pts = sorted(c, key=lambda p: -p[0])
            loads[d] = load_fixed(BUS, pts[-1][1] + INFLEX[d], n)
            for i, (hi, lo) in enumerate(itertools.pairwise(pts)):
                gens[f"{d}:curtail_{i}"] = gen(BUS, lo[1] - hi[1], 0.5 * (hi[0] + lo[0]))
        return md([BUS], loads, gens, n=n, ref=BUS)

    def native(k):
        def build(n):
            gens, loads = supply_gens(BUS), {}
            for d, c in DEMAND.items():
                base, bl = blocks(c, k)
                loads[d] = load_fixed(BUS, base + INFLEX[d], n)
                for i, (w, p) in enumerate(bl):
                    loads[f"{d}:bid_{i}"] = load_block(BUS, w, p, n)
            return md([BUS], loads, gens, n=n, ref=BUS)
        return build

    p, dq, sq = analytic()
    print(f"   analytic intersection (linear demand): price={p:.4f}  qty={dq:.1f}")
    for name, b in [("repo style (curtail gens, 1 block/segment)", repo_style),
                    ("native p_price, 1 block/segment", native(1)),
                    ("native p_price, 10 blocks/segment", native(10))]:
        s = clear(b)
        print(f"   {name:46s} price={lmp(s, BUS):.4f}  supply served={supply_served(s):.1f}")
    s = clear(native(1))
    for ln, l in s.data["elements"]["load"].items():
        if ":bid" in ln:
            print(f"      load {ln}: served={float(l['p_load']['values'][0]) - float(l['p_load_shed']['values'][0]):.1f} of "
                  f"{float(l['p_load']['values'][0]):.1f}  pays={float(l['payment_revenue']['values'][0]):.4f}")


def e2():
    print("== E2 three buses, one congested line: do DSOs see different prices?")

    def build(n):
        gens = supply_gens("gen")
        loads = {}
        for d, c in DEMAND.items():
            base, bl = blocks(c, 4)
            loads[d] = load_fixed(d, base + INFLEX[d], n)
            for i, (w, p) in enumerate(bl):
                loads[f"{d}:bid_{i}"] = load_block(d, w, p, n)

        def line(a, b, lim):
            return {"from_bus": a, "to_bus": b, "reactance": 0.1, "resistance": 0.0, "in_service": True,
                    "branch_type": "line", "rating_long_term": lim, "rating_short_term": lim,
                    "rating_emergency": lim, "angle_diff_min": -90, "angle_diff_max": 90}
        return md(["gen", "dso1", "dso2"], loads, gens,
                  {"l1": line("gen", "dso1", 500.0), "l2": line("gen", "dso2", LIM)}, n=n, ref="gen")
    for LIM_ in (500.0, 55.0):
        global LIM
        LIM = LIM_
        s = clear(build)
        print(f"   line to dso2 limit={LIM_:6.1f}:  LMP gen={lmp(s,'gen'):.4f}  dso1={lmp(s,'dso1'):.4f}  dso2={lmp(s,'dso2'):.4f}")


def e3():
    print("== E3 state machine: drive PySO's market with current_time, submit curves while 'bidding'")
    trace = []

    class CurveTSO(BasicMarket, DataProvider):
        def __init__(self):
            self.bids = {}
            timing = {"market_interval": 300, "time_unit": "second", "timing": [
                {"name": "bidding", "start_time": 0, "on_enter": "collect_bids"},
                {"name": "clearing", "start_time": 240, "on_enter": "clear_market", "on_exit": "publish_results"}]}
            em = EnergyMarket(self, config=ENGINE_CFG)
            super().__init__("rt_energy", timing, "2025-01-01", "2025-01-02", em,
                             restart_manager={"enabled": False})
            self.last = None

        def collect_bids(self, event):  # NOT PySO's default (which builds the model now, before anyone has bid)
            self.bids = {}
            trace.append((str(self.current_time.time()), "enter bidding  -> book emptied"))

        def clear_market(self, event):
            trace.append((str(self.current_time.time()), f"enter clearing -> {len(self.bids)} bids, solving"))
            self.em.get_model(self.current_time)
            self.em.solve_model()
            self.market_results = self.em.mdl_sol
            self.last = (lmp(self.em.mdl_sol, "bus"), supply_served(self.em.mdl_sol))

        def publish_results(self, event):
            trace.append((str(self.current_time.time()), "leave clearing -> publish_results"))

        def get_model(self, daterange):
            n = len(daterange)
            gens, loads = supply_gens("bus"), {}
            for d, c in self.bids.items():
                base, bl = blocks(c, 4)
                loads[d] = load_fixed("bus", base + INFLEX[d], n)
                for i, (w, p) in enumerate(bl):
                    loads[f"{d}:bid_{i}"] = load_block("bus", w, p, n)
            return md(["bus"], loads, gens, n=n, ref="bus")

    m = CurveTSO()
    t0 = m.start_time
    print(f"   created: state={m.state!r}  timing states={m.state_list}")
    for t in range(0, 601, 60):
        m.current_time = t0 + pd.Timedelta(seconds=t)
        if m.state == "bidding" and not m.bids:
            for d, c in DEMAND.items():
                m.bids[d] = c
        print(f"   t={t:3d}s  state={m.state:14s} next_state_time={(m.next_state_time - t0).total_seconds():5.0f}s"
              f"  last_result={m.last}")
    print("   callback trace:")
    for row in trace:
        print("     ", row)
    print("   history (newest first):", [(str(h['time'].time()), h['source'], h['dest']) for h in list(m.history)[:4]])


for fn in (e1, e2, e3):
    try:
        fn()
    except Exception:
        print(f"   !! {fn.__name__} failed:")
        traceback.print_exc(limit=4)
