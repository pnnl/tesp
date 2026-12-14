#!/usr/bin/env python3
"""Visualizes a device's day-ahead plan and the jointly feasible box around it.

Reads <case>/results_planner/da_plans.pkl, written by run_case.py --planner, and
writes <case>/plan_<agent>_<window>.html with three views:

  1. Power: each interval's physical range, the planner's box, the plan, the
     baseline, and the price forecast the plan was made against.
  2. State: the device output (EV stored energy, HVAC temperature) under the
     plan and baseline, the limits, and the states reachable from any schedule
     in the box versus any power in each interval's physical range.
  3. Two intervals: a slice of the jointly feasible region with the physical
     rectangle and the planner's box drawn on it.

Usage:
    python plan_explorer.py example_case                       # list agents and windows
    python plan_explorer.py example_case --agent house_1_ev --window "2016-08-10 16:00:00"
    python plan_explorer.py example_case --agent house_1_ev --window "2016-08-10 16:00:00" --pair 2 10
"""
import argparse
import datetime as dt
import html
import pickle
from pathlib import Path

import numpy as np
import plotly.graph_objects as go

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
GREY, BOX, BLUE, ORANGE, GREEN, RED, MUTED = (
    "rgba(137,135,129,0.25)", "rgba(42,120,214,0.30)", "#2a78d6", "#eb6834", "#1baf7a", "#c0392b", "#898781")


def load_plans(case_dir: Path) -> dict:
    path = case_dir / "results_planner" / "da_plans.pkl"
    if not path.is_file():
        raise SystemExit(f"{path} not found; run: python run_case.py {case_dir} --planner")
    with path.open("rb") as f:
        return pickle.load(f)


def per_interval(env, name: str, default: float) -> np.ndarray:
    """An envelope attribute as one value per interval (scalars are broadcast)."""
    value = np.asarray(getattr(env, name, default), dtype=float)
    return np.broadcast_to(value, (env.n_intervals,)).astype(float)


def finite(values) -> list:
    """Plotly-ready list: infinite and NaN values become gaps."""
    return [float(v) if np.isfinite(v) else None for v in values]


def step_xy(starts, end, values):
    """x and y for a step trace that also covers the last interval."""
    values = list(values)
    return list(starts) + [end], values + values[-1:]


def add_band(fig, x, lower, upper, name, color, shape="hv"):
    fig.add_trace(go.Scatter(x=x, y=lower, mode="lines", line=dict(width=0, shape=shape),
                             hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=x, y=upper, mode="lines", line=dict(width=0, shape=shape),
                             fill="tonexty", fillcolor=color, name=name))


def output_range(env, lo, hi):
    """Lowest and highest output at each interval end over every schedule in [lo, hi].

    The output is affine in the schedule (y = y0 + G q), so its extremes over a
    box are at corners: the worst-corner rule the planner's constraints use.
    """
    y0, G, _, _ = env.affine()
    G = np.tril(G)                     # an interval's output depends only on earlier power
    G_pos, G_neg = np.maximum(G, 0.0), np.maximum(-G, 0.0)
    return y0 + G_pos @ lo - G_neg @ hi, y0 + G_pos @ hi - G_neg @ lo


def baseline(env) -> np.ndarray:
    return np.clip(env.q_base, env.q_lo, env.q_hi)


# ---------------------------------------------------------------- figures
def power_figure(plan) -> go.Figure:
    env = plan.envelope
    iv = list(env.horizon.intervals())
    starts, end = [a for a, _ in iv], iv[-1][1]
    fig = go.Figure()
    x, q_lo = step_xy(starts, end, env.q_lo)
    _, q_hi = step_xy(starts, end, env.q_hi)
    add_band(fig, x, q_lo, q_hi, "Physical range [q_lo, q_hi]", GREY)
    _, lo = step_xy(starts, end, plan.lo)
    _, hi = step_xy(starts, end, plan.hi)
    add_band(fig, x, lo, hi, "Planner box [lo, hi]", BOX)
    _, base = step_xy(starts, end, baseline(env))
    _, q = step_xy(starts, end, plan.q)
    _, p = step_xy(starts, end, plan.prices)
    fig.add_trace(go.Scatter(x=x, y=base, name="Baseline", line=dict(color=MUTED, dash="dot", shape="hv")))
    fig.add_trace(go.Scatter(x=x, y=q, name="Plan Q_opt", line=dict(color=BLUE, width=2.5, shape="hv")))
    fig.add_trace(go.Scatter(x=x, y=p, name="Price forecast", yaxis="y2",
                             line=dict(color=ORANGE, width=1.5, shape="hv")))
    fig.update_layout(title="1. Power: the plan and the jointly feasible box", yaxis_title="kW",
                      yaxis2=dict(title="$/kWh", overlaying="y", side="right", showgrid=False),
                      hovermode="x unified", legend=dict(orientation="h", y=1.12), height=430)
    return fig


def state_figure(plan) -> go.Figure:
    env = plan.envelope
    ends = [b for _, b in env.horizon.intervals()]
    fig = go.Figure()
    add_band(fig, ends, *output_range(env, env.q_lo, env.q_hi),
             "Reachable with any power in each physical range", GREY, shape="linear")
    add_band(fig, ends, *output_range(env, plan.lo, plan.hi),
             "Reachable with any schedule in the box", BOX, shape="linear")
    fig.add_trace(go.Scatter(x=ends, y=finite(per_interval(env, "y_ref", np.nan)),
                             name="Reference (baseline)", line=dict(color=MUTED, dash="dot")))
    fig.add_trace(go.Scatter(x=ends, y=list(plan.y), name="Plan", line=dict(color=BLUE, width=2.5)))
    for attr, default, label, color in (("soft_lo", -np.inf, "Soft lower limit", GREEN),
                                        ("soft_hi", np.inf, "Soft upper limit", GREEN),
                                        ("hard_lo", -np.inf, "Hard lower limit", RED),
                                        ("hard_hi", np.inf, "Hard upper limit", RED)):
        values = finite(per_interval(env, attr, default))
        if any(v is not None for v in values):
            fig.add_trace(go.Scatter(x=ends, y=values, name=label, mode="lines+markers",
                                     line=dict(color=color, dash="dash", width=1.2), marker=dict(size=5)))
    fig.update_layout(title=f"2. State: {getattr(env, 'output_name', 'output')} at each interval end",
                      yaxis_title=getattr(env, "output_unit", ""), hovermode="x unified",
                      legend=dict(orientation="h", y=1.15), height=430)
    return fig


def projection_figure(plan, i: int, j: int, n: int = 161) -> go.Figure:
    env = plan.envelope
    M, b = env.constraints(soft=True)
    M = np.atleast_2d(M)
    b = np.maximum(b, M @ plan.q)      # as Planner.box_is_valid: limits the plan can't meet stay at the plan
    slack = b - M @ plan.q
    qi = np.linspace(env.q_lo[i], env.q_hi[i], n)
    qj = np.linspace(env.q_lo[j], env.q_hi[j], n)
    Qi, Qj = np.meshgrid(qi, qj)
    change = np.outer(M[:, i], Qi.ravel() - plan.q[i]) + np.outer(M[:, j], Qj.ravel() - plan.q[j])
    feasible = np.all(change <= slack[:, None] + 1e-6, axis=0).reshape(Qi.shape)

    starts = [a for a, _ in env.horizon.intervals()]
    label = lambda k: f"{starts[k]:%a %H:%M} (interval {k}, {plan.prices[k]:.3f} $/kWh)"
    fig = go.Figure(go.Heatmap(x=qi, y=qj, z=feasible.astype(float), zmin=0, zmax=1, showscale=False,
                               hoverinfo="skip",
                               colorscale=[[0, "rgba(255,255,255,0)"], [1, "rgba(27,175,122,0.35)"]]))

    def rect(x0, x1, y0, y1, color, dash, name):
        fig.add_trace(go.Scatter(x=[x0, x1, x1, x0, x0], y=[y0, y0, y1, y1, y0], mode="lines",
                                 name=name, line=dict(color=color, dash=dash, width=2)))

    rect(env.q_lo[i], env.q_hi[i], env.q_lo[j], env.q_hi[j], MUTED, "dash", "Physical ranges")
    rect(plan.lo[i], plan.hi[i], plan.lo[j], plan.hi[j], BLUE, "solid", "Planner box")
    base = baseline(env)
    fig.add_trace(go.Scatter(x=[base[i]], y=[base[j]], mode="markers", name="Baseline",
                             marker=dict(color=MUTED, size=11, symbol="x")))
    fig.add_trace(go.Scatter(x=[plan.q[i]], y=[plan.q[j]], mode="markers", name="Plan",
                             marker=dict(color=BLUE, size=12)))
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Jointly feasible (others at plan)",
                             marker=dict(color="rgba(27,175,122,0.6)", size=12, symbol="square")))
    fig.update_layout(title="3. Two intervals: the feasible region and the box",
                      xaxis_title=f"kW in {label(i)}", yaxis_title=f"kW in {label(j)}",
                      height=580, width=680)
    return fig


def default_pair(plan):
    """The most and least expensive controllable intervals: the trade the planner makes."""
    env = plan.envelope
    controllable = np.flatnonzero(env.q_hi - env.q_lo > 1e-6)
    if len(controllable) < 2:
        return None
    i = int(controllable[np.argmax(plan.prices[controllable])])
    j = int(controllable[np.argmin(plan.prices[controllable])])
    if i == j:
        j = int(next(k for k in controllable if k != i))
    return i, j


def summary_rows(plan) -> list[tuple[str, str]]:
    env = plan.envelope
    base = baseline(env)
    cost = lambda q: float(np.sum(plan.prices * q * env.dt_h))
    span = env.q_hi - env.q_lo
    controllable = span > 1e-6
    share = float(np.sum((plan.hi - plan.lo)[controllable]) / np.sum(span[controllable])) if controllable.any() else 0.0
    return [("Solve", "optimal" if plan.optimal else "fallback (see the planner log)"),
            ("Energy over the window, plan / baseline",
             f"{np.sum(plan.q * env.dt_h):.1f} / {np.sum(base * env.dt_h):.1f} kWh"),
            ("Cost at forecast prices, plan / baseline", f"${cost(plan.q):.2f} / ${cost(base):.2f}"),
            ("Box width as a share of the physical range", f"{share:.0%}"),
            ("Slider (price weight)", f"{env.price_weight:.2f}")]


NOTES = [
    "Grey: the range each interval has on its own. Blue: the planner's box. Any combination of hourly "
    "clearings inside it keeps the device within its limits. The bids are anchored on the plan, at the "
    "forecast price (right axis).",
    "Grey: states reachable if every interval could use its whole range independently. It can cross the "
    "limits, which is why per-interval ranges aren't jointly feasible. Blue: states reachable from any "
    "schedule in the box. At an EV departure the limits are shifted by the trip energy, because the state "
    "is measured after the trip.",
    "Green: power combinations in these two intervals that meet every limit, with the other intervals "
    "held at the plan. The planner's box sits inside the green region; the physical rectangle generally "
    "doesn't. The box's guarantee is stronger than this slice shows: it holds while the other intervals "
    "also vary within their boxes.",
]


def main():
    parser = argparse.ArgumentParser(description="Visualize a device's DA plan and its jointly feasible box")
    parser.add_argument("case", nargs="?", default="example_case", help="case folder")
    parser.add_argument("--agent", help="agent name, e.g. house_1_ev or house_1_hvac")
    parser.add_argument("--window", help='DA window start, "YYYY-MM-DD HH:MM:SS" (default: the first)')
    parser.add_argument("--pair", nargs=2, type=int, metavar=("I", "J"),
                        help="interval indices for the two-interval view")
    args = parser.parse_args()
    case_dir = Path(args.case)
    plans = load_plans(case_dir)

    if args.agent is None:
        for name in sorted({name for name, _ in plans}):
            windows = sorted(w for n, w in plans if n == name)
            print(f"{name}: {len(windows)} windows, {windows[0]:%Y-%m-%d %H:%M} to {windows[-1]:%Y-%m-%d %H:%M}")
        print('Pick one with --agent NAME --window "YYYY-MM-DD HH:MM:SS"')
        return

    windows = sorted(w for n, w in plans if n == args.agent)
    if not windows:
        raise SystemExit(f"No plans for {args.agent}; run without --agent to list them")
    window = dt.datetime.strptime(args.window, TIME_FORMAT) if args.window else windows[0]
    if (args.agent, window) not in plans:
        raise SystemExit(f"No plan for {args.agent} at {window}; windows run hourly from {windows[0]}")
    plan = plans[(args.agent, window)]

    pair = tuple(args.pair) if args.pair else default_pair(plan)
    figures = [power_figure(plan), state_figure(plan)]
    if pair is not None:
        figures.append(projection_figure(plan, *pair))

    title = f"DA plan for {args.agent}, window starting {window:%a %Y-%m-%d %H:%M}"
    table = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in summary_rows(plan))
    body = "".join(f"<p>{html.escape(note)}</p>" + fig.to_html(full_html=False, include_plotlyjs=(k == 0))
                   for k, (fig, note) in enumerate(zip(figures, NOTES)))
    page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title></head>"
            f"<body style='font-family:system-ui,sans-serif;max-width:1100px;margin:24px auto;color:#222'>"
            f"<h1 style='font-size:20px'>{html.escape(title)}</h1>"
            f"<table style='border-collapse:collapse;margin-bottom:12px' cellpadding='4'>{table}</table>"
            f"{body}</body></html>")
    out = case_dir / f"plan_{args.agent}_{window:%Y%m%d_%H%M}.html"
    out.write_text(page, encoding="utf-8")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()